# -*- coding: utf-8 -*-
"""In-memory search library for The Table."""

import json
import logging
import os
import sqlite3
import tempfile
import threading
import time

from sqlalchemy import select

from contrib.plugins.thetable.lib.db import (
    TheTableDocument,
    TheTableSlide
)
from contrib.plugins.thetable.lib.normalization import normalize_text


class TheTableVirtualLibrary:
    """
    An in-memory copy of The Table's persistent search index.

    The persistent database remains the durable source of truth. This
    component hydrates the searchable document and slide data once, then
    provides an isolated SQLite database for subsequent search operations.
    """

    BATCH_SIZE = 1000
    SNAPSHOT_FORMAT_VERSION = 1
    VIRTUAL_FTS_VERSION = 1
    SNAPSHOT_METADATA_TABLE = 'thetable_virtual_snapshot_metadata'

    DOCUMENT_TABLE = 'thetable_virtual_document'
    SLIDE_TABLE = 'thetable_virtual_slide'
    SLIDE_DOCUMENT_MAP_TABLE = (
        'thetable_virtual_slide_document_map'
    )

    DOCUMENT_FTS_TABLE = 'thetable_virtual_document_fts'
    SLIDE_FTS_TABLE = 'thetable_virtual_slide_fts'

    def __init__(self):
        """Create the private in-memory database."""
        self._connection = sqlite3.connect(
            ':memory:',
            check_same_thread=False
        )
        self._connection.execute('PRAGMA foreign_keys=ON')

        self._lock = threading.RLock()
        self.is_ready = False
        self.fts_available = False
        self.document_count = 0
        self.slide_count = 0

        self._create_schema()
        self._create_fts_schema()

    def _create_schema(self):
        """Create ordinary in-memory document and slide tables."""
        self._connection.executescript(
            """
            CREATE TABLE thetable_virtual_document (
                id INTEGER PRIMARY KEY,
                source_custom_slide_id INTEGER NOT NULL UNIQUE,
                title TEXT NOT NULL,
                theme_name TEXT,
                category TEXT NOT NULL DEFAULT '',
                reference TEXT NOT NULL DEFAULT '',
                credits TEXT,
                normalized_search_text TEXT NOT NULL DEFAULT '',
                normalized_title TEXT NOT NULL DEFAULT '',
                normalized_theme TEXT NOT NULL DEFAULT '',
                normalized_category TEXT NOT NULL DEFAULT '',
                normalized_reference TEXT NOT NULL DEFAULT '',
                normalized_credits TEXT NOT NULL DEFAULT '',
                normalized_metadata_text TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE thetable_virtual_slide (
                id INTEGER PRIMARY KEY,
                document_id INTEGER NOT NULL,
                source_slide_number INTEGER NOT NULL,
                label TEXT NOT NULL DEFAULT '',
                verse_type TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL,
                normalized_content TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(document_id)
                    REFERENCES thetable_virtual_document(id)
                    ON DELETE CASCADE,
                UNIQUE(document_id, source_slide_number),
                CHECK(source_slide_number >= 0)
            );

            CREATE TABLE thetable_virtual_slide_document_map (
                slide_id INTEGER PRIMARY KEY,
                document_id INTEGER NOT NULL,
                FOREIGN KEY(slide_id)
                    REFERENCES thetable_virtual_slide(id)
                    ON DELETE CASCADE
            );

            CREATE INDEX ix_thetable_virtual_slide_document_id
                ON thetable_virtual_slide(document_id);

            CREATE INDEX ix_thetable_virtual_document_source_id
                ON thetable_virtual_document(source_custom_slide_id);

            CREATE INDEX ix_thetable_virtual_document_category
                ON thetable_virtual_document(category);

            CREATE INDEX ix_thetable_virtual_document_theme
                ON thetable_virtual_document(theme_name);
            """
        )

    def _create_fts_schema(self):
        """Create the in-memory slide FTS index when supported."""
        try:
            self._connection.execute(
                """
                CREATE VIRTUAL TABLE thetable_virtual_slide_fts
                USING fts5(
                    normalized_content,
                    content='thetable_virtual_slide',
                    content_rowid='id',
                    tokenize='trigram',
                    detail=none
                )
                """
            )
        except sqlite3.OperationalError:
            self._connection.execute(
                'DROP TABLE IF EXISTS thetable_virtual_slide_fts'
            )
            self.fts_available = False
        else:
            self.fts_available = True

    def _drop_fts_triggers(self):
        """Remove current and legacy FTS synchronization triggers."""
        for trigger_name in (
            'thetable_virtual_document_ai',
            'thetable_virtual_document_ad',
            'thetable_virtual_document_au',
            'thetable_virtual_slide_ai',
            'thetable_virtual_slide_ad',
            'thetable_virtual_slide_au'
        ):
            self._connection.execute(
                f'DROP TRIGGER IF EXISTS {trigger_name}'
            )

    def _create_fts_triggers(self):
        """Keep the in-memory slide FTS index synchronized."""
        if not self.fts_available:
            return

        statements = (
            """
            CREATE TRIGGER thetable_virtual_slide_ai
            AFTER INSERT ON thetable_virtual_slide BEGIN
                INSERT INTO thetable_virtual_slide_fts(
                    rowid, normalized_content
                )
                VALUES (new.id, new.normalized_content);
            END
            """,
            """
            CREATE TRIGGER thetable_virtual_slide_ad
            AFTER DELETE ON thetable_virtual_slide BEGIN
                INSERT INTO thetable_virtual_slide_fts(
                    thetable_virtual_slide_fts, rowid,
                    normalized_content
                )
                VALUES (
                    'delete', old.id, old.normalized_content
                );
            END
            """,
            """
            CREATE TRIGGER thetable_virtual_slide_au
            AFTER UPDATE ON thetable_virtual_slide BEGIN
                INSERT INTO thetable_virtual_slide_fts(
                    thetable_virtual_slide_fts, rowid,
                    normalized_content
                )
                VALUES (
                    'delete', old.id, old.normalized_content
                );

                INSERT INTO thetable_virtual_slide_fts(
                    rowid, normalized_content
                )
                VALUES (new.id, new.normalized_content);
            END
            """
        )

        for statement in statements:
            self._connection.execute(statement)

    def _copy_table(self, session, model, columns, insert_sql, transform=None):
        """
        Stream one persistent table into the in-memory database.

        Only one bounded batch of source rows is held in Python at a time.
        """
        logger = logging.getLogger(__name__)
        copy_started = time.perf_counter()

        phase_started = time.perf_counter()
        statement = select(*columns).execution_options(stream_results=True)
        result = session.connection().execute(statement)
        query_seconds = time.perf_counter() - phase_started

        copied = 0
        batches = 0
        fetch_seconds = 0.0
        transform_seconds = 0.0
        insert_seconds = 0.0

        while True:
            phase_started = time.perf_counter()
            batch = result.fetchmany(self.BATCH_SIZE)
            fetch_seconds += time.perf_counter() - phase_started

            if not batch:
                break

            phase_started = time.perf_counter()
            values = [
                transform(row) if transform else tuple(row)
                for row in batch
            ]
            transform_seconds += time.perf_counter() - phase_started

            phase_started = time.perf_counter()
            self._connection.executemany(insert_sql, values)
            insert_seconds += time.perf_counter() - phase_started

            copied += len(values)
            batches += 1

        logger.info(
            'The Table copy profile: model=%s rows=%d batches=%d '
            'query=%.3f s fetch=%.3f s transform=%.3f s '
            'insert=%.3f s total=%.3f s',
            model.__name__,
            copied,
            batches,
            query_seconds,
            fetch_seconds,
            transform_seconds,
            insert_seconds,
            time.perf_counter() - copy_started
        )

        return copied

    def hydrate(self, session_factory):
        """
        Load the persistent index into memory.

        The in-memory tables are replaced transactionally. The library is
        marked ready only after both tables and their FTS indexes are built.
        """
        if session_factory is None:
            raise ValueError('A persistent session factory is required.')

        logger = logging.getLogger(__name__)

        document_insert = """
            INSERT INTO thetable_virtual_document (
                id,
                source_custom_slide_id,
                title,
                theme_name,
                category,
                reference,
                credits,
                normalized_search_text,
                normalized_title,
                normalized_theme,
                normalized_category,
                normalized_reference,
                normalized_credits,
                normalized_metadata_text
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """

        slide_insert = """
            INSERT INTO thetable_virtual_slide (
                id,
                document_id,
                source_slide_number,
                label,
                verse_type,
                content,
                normalized_content
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """

        with self._lock:
            self.is_ready = False
            hydration_started = time.perf_counter()

            try:
                phase_started = time.perf_counter()
                self._connection.execute('BEGIN')
                self._drop_fts_triggers()

                self._connection.execute(
                    'DELETE FROM thetable_virtual_slide'
                )
                self._connection.execute(
                    'DELETE FROM thetable_virtual_document'
                )
                logger.info(
                    'The Table hydration timing: table reset %.3f s',
                    time.perf_counter() - phase_started
                )

                with session_factory() as session:
                    phase_started = time.perf_counter()
                    self.document_count = self._copy_table(
                        session,
                        TheTableDocument,
                        (
                            TheTableDocument.id,
                            TheTableDocument.source_custom_slide_id,
                            TheTableDocument.title,
                            TheTableDocument.theme_name,
                            TheTableDocument.category,
                            TheTableDocument.reference,
                            TheTableDocument.credits,
                            TheTableDocument.normalized_search_text
                        ),
                        document_insert,
                        transform=self._document_values
                    )
                    logger.info(
                        'The Table hydration timing: document copy %.3f s',
                        time.perf_counter() - phase_started
                    )

                    phase_started = time.perf_counter()
                    self.slide_count = self._copy_table(
                        session,
                        TheTableSlide,
                        (
                            TheTableSlide.id,
                            TheTableSlide.document_id,
                            TheTableSlide.source_slide_number,
                            TheTableSlide.label,
                            TheTableSlide.verse_type,
                            TheTableSlide.content,
                            TheTableSlide.normalized_content
                        ),
                        slide_insert
                    )
                    logger.info(
                        'The Table hydration timing: slide copy %.3f s',
                        time.perf_counter() - phase_started
                    )

                phase_started = time.perf_counter()
                self._connection.execute(
                    """
                    INSERT INTO thetable_virtual_slide_document_map (
                        slide_id,
                        document_id
                    )
                    SELECT id, document_id
                    FROM thetable_virtual_slide
                    """
                )
                logger.info(
                    'The Table hydration timing: document map %.3f s',
                    time.perf_counter() - phase_started
                )

                if self.fts_available:
                    phase_started = time.perf_counter()
                    self._connection.execute(
                        "INSERT INTO thetable_virtual_slide_fts("
                        "thetable_virtual_slide_fts"
                        ") VALUES ('rebuild')"
                    )
                    logger.info(
                        'The Table hydration timing: FTS rebuild %.3f s',
                        time.perf_counter() - phase_started
                    )

                phase_started = time.perf_counter()
                self._create_fts_triggers()
                logger.info(
                    'The Table hydration timing: trigger creation %.3f s',
                    time.perf_counter() - phase_started
                )

                phase_started = time.perf_counter()
                self._connection.commit()
                logger.info(
                    'The Table hydration timing: commit %.3f s',
                    time.perf_counter() - phase_started
                )
                logger.info(
                    'The Table hydration timing: total %.3f s',
                    time.perf_counter() - hydration_started
                )

            except Exception:
                self._connection.rollback()
                self.document_count = 0
                self.slide_count = 0
                raise

            self.is_ready = True

        return {
            'documents': self.document_count,
            'slides': self.slide_count,
            'fts_available': self.fts_available
        }

    @staticmethod
    def _document_values(document):
        """
        Add normalized metadata fields to a persistent document row.
        """
        values = tuple(document)

        normalized_title = normalize_text(values[2])
        normalized_theme = normalize_text(values[3])
        normalized_category = normalize_text(values[4])
        normalized_reference = normalize_text(values[5])
        normalized_credits = normalize_text(values[6])

        normalized_metadata_text = ' '.join(
            value
            for value in (
                normalized_title,
                normalized_theme,
                normalized_category,
                normalized_reference,
                normalized_credits
            )
            if value
        )

        return values + (
            normalized_title,
            normalized_theme,
            normalized_category,
            normalized_reference,
            normalized_credits,
            normalized_metadata_text
        )

    def list_documents(self):
        """
        Return all document metadata from the hydrated in-memory library.

        Slides are deliberately not loaded by this operation. The returned
        rows are ordered by title and then source ID for stable presentation.
        """
        with self._lock:
            if not self.is_ready or self._connection is None:
                raise RuntimeError(
                    'The virtual library must be hydrated before listing.'
                )

            return self._connection.execute(
                """
                SELECT
                    id,
                    source_custom_slide_id,
                    title,
                    theme_name,
                    category,
                    reference,
                    credits
                FROM thetable_virtual_document
                ORDER BY title COLLATE NOCASE, source_custom_slide_id
                """
            ).fetchall()

    def refresh_document(self, session_factory, source_custom_slide_id):
        """
        Refresh one document and its slides from the persistent index.

        The persistent database is read first. The in-memory replacement is
        then applied atomically, with FTS synchronization handled by triggers.
        If the persistent document no longer exists, its cached representation
        is removed.
        """
        if session_factory is None:
            raise ValueError("A persistent session factory is required.")

        if (
            not isinstance(source_custom_slide_id, int)
            or isinstance(source_custom_slide_id, bool)
            or source_custom_slide_id <= 0
        ):
            raise ValueError(
                "source_custom_slide_id must be a positive integer."
            )

        document_columns = (
            TheTableDocument.id,
            TheTableDocument.source_custom_slide_id,
            TheTableDocument.title,
            TheTableDocument.theme_name,
            TheTableDocument.category,
            TheTableDocument.reference,
            TheTableDocument.credits,
            TheTableDocument.normalized_search_text
        )

        slide_columns = (
            TheTableSlide.id,
            TheTableSlide.document_id,
            TheTableSlide.source_slide_number,
            TheTableSlide.label,
            TheTableSlide.verse_type,
            TheTableSlide.content,
            TheTableSlide.normalized_content
        )

        with session_factory() as session:
            document = session.execute(
                select(*document_columns).where(
                    TheTableDocument.source_custom_slide_id
                    == source_custom_slide_id
                )
            ).first()

            slides = []
            if document is not None:
                slides = session.execute(
                    select(*slide_columns).where(
                        TheTableSlide.document_id == document.id
                    ).order_by(TheTableSlide.source_slide_number)
                ).all()

        with self._lock:
            if not self.is_ready or self._connection is None:
                raise RuntimeError(
                    "The virtual library must be hydrated before refresh."
                )

            connection = self._connection

            try:
                connection.execute("BEGIN")

                existing = connection.execute(
                    """
                    SELECT id
                    FROM thetable_virtual_document
                    WHERE source_custom_slide_id = ?
                    """,
                    (source_custom_slide_id,)
                ).fetchone()

                removed_slides = 0
                if existing is not None:
                    removed_slides = connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM thetable_virtual_slide
                        WHERE document_id = ?
                        """,
                        (existing[0],)
                    ).fetchone()[0]

                    connection.execute(
                        """
                        DELETE FROM thetable_virtual_document
                        WHERE source_custom_slide_id = ?
                        """,
                        (source_custom_slide_id,)
                    )

                if document is not None:
                    connection.execute(
                        """
                        INSERT INTO thetable_virtual_document (
                            id,
                            source_custom_slide_id,
                            title,
                            theme_name,
                            category,
                            reference,
                            credits,
                            normalized_search_text,
                            normalized_title,
                            normalized_theme,
                            normalized_category,
                            normalized_reference,
                            normalized_credits,
                            normalized_metadata_text
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        self._document_values(document)
                    )

                    connection.executemany(
                        """
                        INSERT INTO thetable_virtual_slide (
                            id,
                            document_id,
                            source_slide_number,
                            label,
                            verse_type,
                            content,
                            normalized_content
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        [tuple(slide) for slide in slides]
                    )

                    connection.execute(
                        """
                        INSERT INTO thetable_virtual_slide_document_map (
                            slide_id,
                            document_id
                        )
                        SELECT id, document_id
                        FROM thetable_virtual_slide
                        WHERE document_id = ?
                        """,
                        (document.id,)
                    )

                connection.commit()

            except Exception:
                connection.rollback()
                raise

            self.document_count += (
                (1 if document is not None else 0)
                - (1 if existing is not None else 0)
            )
            self.slide_count += len(slides) - removed_slides

        return document is not None

    @staticmethod
    def _read_snapshot_metadata(connection):
        """Read snapshot metadata stored in the snapshot database."""
        rows = connection.execute(
            """
            SELECT metadata_key, metadata_value
            FROM thetable_virtual_snapshot_metadata
            """
        ).fetchall()

        return {
            key: json.loads(value)
            for key, value in rows
        }

    def _validate_snapshot(
        self,
        connection,
        expected_metadata=None,
        check_fts_integrity=False
    ):
        """
        Validate the snapshot schema, metadata, row counts and FTS index.

        This deliberately avoids a full database integrity scan on startup.
        """
        required_tables = {
            self.DOCUMENT_TABLE,
            self.SLIDE_TABLE,
            self.SLIDE_DOCUMENT_MAP_TABLE,
            self.SNAPSHOT_METADATA_TABLE
        }

        existing_tables = {
            row[0]
            for row in connection.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type IN ('table', 'view')
                """
            )
        }

        if not required_tables.issubset(existing_tables):
            raise ValueError('Snapshot is missing required tables.')

        foreign_key_errors = connection.execute(
            'PRAGMA foreign_key_check'
        ).fetchall()

        if foreign_key_errors:
            raise ValueError(
                'Snapshot contains foreign-key violations: '
                f'{len(foreign_key_errors)}.'
            )

        metadata = self._read_snapshot_metadata(connection)

        if metadata.get('snapshot_format_version') != (
            self.SNAPSHOT_FORMAT_VERSION
        ):
            raise ValueError('Unsupported snapshot format version.')

        if metadata.get('virtual_fts_version') != (
            self.VIRTUAL_FTS_VERSION
        ):
            raise ValueError('Unsupported virtual FTS version.')

        if expected_metadata is not None:
            for key, expected_value in expected_metadata.items():
                if metadata.get(key) != expected_value:
                    raise ValueError(
                        f'Snapshot metadata mismatch: {key}.'
                    )

        document_count = connection.execute(
            f'SELECT COUNT(*) FROM {self.DOCUMENT_TABLE}'
        ).fetchone()[0]

        slide_count = connection.execute(
            f'SELECT COUNT(*) FROM {self.SLIDE_TABLE}'
        ).fetchone()[0]

        map_count = connection.execute(
            f'SELECT COUNT(*) FROM {self.SLIDE_DOCUMENT_MAP_TABLE}'
        ).fetchone()[0]

        if document_count != metadata.get('document_count'):
            raise ValueError('Snapshot document count mismatch.')

        if slide_count != metadata.get('slide_count'):
            raise ValueError('Snapshot slide count mismatch.')

        if map_count != slide_count:
            raise ValueError('Snapshot slide mapping count mismatch.')

        invalid_mappings = connection.execute(
            f"""
            SELECT COUNT(*)
            FROM (
                SELECT s.id
                FROM {self.SLIDE_TABLE} AS s
                LEFT JOIN {self.SLIDE_DOCUMENT_MAP_TABLE} AS m
                    ON m.slide_id = s.id
                GROUP BY s.id
                HAVING COUNT(m.slide_id) != 1
                    OR MIN(m.document_id) != s.document_id
                    OR MAX(m.document_id) != s.document_id
            )
            """
        ).fetchone()[0]

        orphaned_mappings = connection.execute(
            f"""
            SELECT COUNT(*)
            FROM {self.SLIDE_DOCUMENT_MAP_TABLE} AS m
            LEFT JOIN {self.SLIDE_TABLE} AS s
                ON s.id = m.slide_id
            LEFT JOIN {self.DOCUMENT_TABLE} AS d
                ON d.id = m.document_id
            WHERE s.id IS NULL OR d.id IS NULL
            """
        ).fetchone()[0]

        if invalid_mappings or orphaned_mappings:
            raise ValueError(
                'Snapshot contains invalid slide-to-document mappings: '
                f'{invalid_mappings} invalid slides, '
                f'{orphaned_mappings} orphaned mappings.'
            )

        fts_available = metadata.get('fts_available')

        if not isinstance(fts_available, bool):
            raise ValueError('Invalid snapshot FTS availability metadata.')

        if fts_available:
            if self.SLIDE_FTS_TABLE not in existing_tables:
                raise ValueError('Snapshot FTS table is missing.')

            trigger_names = {
                row[0]
                for row in connection.execute(
                    """
                    SELECT name
                    FROM sqlite_master
                    WHERE type = 'trigger'
                    """
                )
            }

            required_triggers = {
                'thetable_virtual_slide_ai',
                'thetable_virtual_slide_ad',
                'thetable_virtual_slide_au'
            }

            if not required_triggers.issubset(trigger_names):
                raise ValueError('Snapshot FTS triggers are incomplete.')

            # Confirm that the external-content FTS index can retrieve
            # a known indexed row.
            sample = connection.execute(
                f"""
                SELECT id, normalized_content
                FROM {self.SLIDE_TABLE}
                WHERE length(normalized_content) >= 3
                LIMIT 1
                """
            ).fetchone()

            if sample is not None:
                sample_id, content = sample
                pattern = f'%{content[:3]}%'

                match = connection.execute(
                    f"""
                    SELECT rowid
                    FROM {self.SLIDE_FTS_TABLE}
                    WHERE rowid = ?
                      AND normalized_content LIKE ?
                    """,
                    (sample_id, pattern)
                ).fetchone()

                if match is None or match[0] != sample_id:
                    raise ValueError(
                        'Snapshot FTS index failed its search probe.'
                    )

            if check_fts_integrity:
                connection.execute(
                    f"""
                    INSERT INTO {self.SLIDE_FTS_TABLE}(
                        {self.SLIDE_FTS_TABLE},
                        rank
                    )
                    VALUES ('integrity-check', 1)
                    """
                )
                connection.commit()

        elif self.SLIDE_FTS_TABLE in existing_tables:
            raise ValueError(
                'Snapshot FTS metadata conflicts with its schema.'
            )

        return metadata

    def save_snapshot(self, path, metadata):
        """
        Save the ready virtual library as an atomic SQLite snapshot.

        The destination is replaced only after the temporary database
        has been written and validated successfully.
        """
        if not path:
            raise ValueError('A snapshot path is required.')

        if not isinstance(metadata, dict):
            raise TypeError('Snapshot metadata must be a dictionary.')

        logger = logging.getLogger(__name__)

        with self._lock:
            if not self.is_ready or self._connection is None:
                raise RuntimeError(
                    'The virtual library must be ready before saving.'
                )

            directory = os.path.dirname(os.path.abspath(path))
            os.makedirs(directory, exist_ok=True)

            descriptor, temporary_path = tempfile.mkstemp(
                prefix='.thetable-snapshot-',
                suffix='.sqlite',
                dir=directory
            )
            os.close(descriptor)

            destination = None

            try:
                destination = sqlite3.connect(temporary_path)

                self._connection.backup(destination)

                snapshot_metadata = dict(metadata)
                snapshot_metadata.update({
                    'snapshot_format_version':
                        self.SNAPSHOT_FORMAT_VERSION,
                    'virtual_fts_version':
                        self.VIRTUAL_FTS_VERSION,
                    'fts_available': self.fts_available,
                    'document_count': self.document_count,
                    'slide_count': self.slide_count
                })

                destination.execute(
                    f"""
                    CREATE TABLE {self.SNAPSHOT_METADATA_TABLE} (
                        metadata_key TEXT PRIMARY KEY,
                        metadata_value TEXT NOT NULL
                    )
                    """
                )

                destination.executemany(
                    f"""
                    INSERT INTO {self.SNAPSHOT_METADATA_TABLE} (
                        metadata_key,
                        metadata_value
                    )
                    VALUES (?, ?)
                    """,
                    [
                        (key, json.dumps(value))
                        for key, value in snapshot_metadata.items()
                    ]
                )

                destination.commit()
                self._validate_snapshot(
                    destination,
                    snapshot_metadata,
                    check_fts_integrity=True
                )

                destination.close()
                destination = None

                os.replace(temporary_path, path)

                logger.info(
                    'The Table virtual-library snapshot saved: %s '
                    '(%d documents, %d slides).',
                    path,
                    self.document_count,
                    self.slide_count
                )

            finally:
                if destination is not None:
                    destination.close()

                if os.path.exists(temporary_path):
                    os.remove(temporary_path)

    def restore_snapshot(self, path, expected_metadata):
        """
        Restore a validated snapshot into a separate in-memory database.

        The current connection is replaced only after the restored
        database has passed validation.
        """
        if not path:
            return False

        if not isinstance(expected_metadata, dict):
            raise TypeError(
                'Expected snapshot metadata must be a dictionary.'
            )

        logger = logging.getLogger(__name__)
        snapshot = None
        restored = None

        with self._lock:
            try:
                if not os.path.isfile(path):
                    return False

                snapshot = sqlite3.connect(path)
                self._validate_snapshot(
                    snapshot,
                    expected_metadata,
                    check_fts_integrity=True
                )

                # Finish the FTS integrity-check transaction before backup.
                snapshot.commit()

                restored = sqlite3.connect(
                    ':memory:',
                    check_same_thread=False
                )

                snapshot.backup(restored)
                restored.execute('PRAGMA foreign_keys=ON')

                metadata = self._validate_snapshot(
                    restored,
                    expected_metadata
                )

                # Snapshot metadata is not needed by search operations.
                restored.execute(
                    f'DROP TABLE {self.SNAPSHOT_METADATA_TABLE}'
                )

                restored.commit()

                previous_connection = self._connection

                # Install the validated connection. From this point,
                # restoration has succeeded.
                self._connection = restored
                restored = None

                self.document_count = metadata['document_count']
                self.slide_count = metadata['slide_count']
                self.fts_available = metadata['fts_available']
                self.is_ready = True

                # Failure to close the old connection must not turn a
                # successful restoration into a reported failure.
                if previous_connection is not None:
                    try:
                        previous_connection.close()
                    except sqlite3.Error:
                        logger.warning(
                            'Could not close the previous virtual-library '
                            'connection after snapshot restoration.',
                            exc_info=True
                        )

                logger.info(
                    'The Table virtual-library snapshot restored: %s '
                    '(%d documents, %d slides).',
                    path,
                    self.document_count,
                    self.slide_count
                )

                return True

            except (sqlite3.Error, OSError, ValueError, TypeError):
                logger.warning(
                    'The Table virtual-library snapshot could not be '
                    'restored. Hydration will be required.',
                    exc_info=True
                )
                return False

            finally:
                if snapshot is not None:
                    try:
                        snapshot.close()
                    except sqlite3.Error:
                        logger.exception(
                            'Could not close virtual-library snapshot.'
                        )

                if restored is not None:
                    try:
                        restored.close()
                    except sqlite3.Error:
                        logger.exception(
                            'Could not close restored virtual-library '
                            'connection.'
                        )

    def close(self):
        """Release the in-memory database."""
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

            self.is_ready = False
            self.document_count = 0
            self.slide_count = 0
