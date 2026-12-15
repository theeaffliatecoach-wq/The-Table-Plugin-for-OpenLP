# -*- coding: utf-8 -*-
"""In-memory search library for The Table."""

import sqlite3
import threading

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
        statement = select(*columns).execution_options(stream_results=True)
        result = session.execute(statement)

        copied = 0

        while True:
            batch = result.fetchmany(self.BATCH_SIZE)
            if not batch:
                break

            values = [
                transform(row) if transform else tuple(row)
                for row in batch
            ]

            self._connection.executemany(insert_sql, values)
            copied += len(values)

        return copied

    def hydrate(self, session_factory):
        """
        Load the persistent index into memory.

        The in-memory tables are replaced transactionally. The library is
        marked ready only after both tables and their FTS indexes are built.
        """
        if session_factory is None:
            raise ValueError('A persistent session factory is required.')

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

            try:
                self._connection.execute('BEGIN')
                self._drop_fts_triggers()

                self._connection.execute(
                    'DELETE FROM thetable_virtual_slide'
                )
                self._connection.execute(
                    'DELETE FROM thetable_virtual_document'
                )

                with session_factory() as session:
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

                if self.fts_available:
                    self._connection.execute(
                        "INSERT INTO thetable_virtual_slide_fts("
                        "thetable_virtual_slide_fts"
                        ") VALUES ('rebuild')"
                    )

                self._create_fts_triggers()
                self._connection.commit()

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

    def close(self):
        """Release the in-memory database."""
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

            self.is_ready = False
            self.document_count = 0
            self.slide_count = 0
