# -*- coding: utf-8 -*-
"""Independent SQLite FTS5 infrastructure for The Table."""

import logging


log = logging.getLogger(__name__)


class TheTableFTS:
    """Create and maintain The Table's independent FTS5 indexes."""

    FTS_VERSION = 1

    DOCUMENT_TABLE = 'thetable_document_fts'
    SLIDE_TABLE = 'thetable_slide_fts'

    DOCUMENT_TRIGGERS = {
        'trg_thetable_document_fts_insert',
        'trg_thetable_document_fts_update',
        'trg_thetable_document_fts_delete'
    }

    SLIDE_TRIGGERS = {
        'trg_thetable_slide_fts_insert',
        'trg_thetable_slide_fts_update',
        'trg_thetable_slide_fts_delete'
    }

    def __init__(self):
        self.available = False

    def initialize(self, engine):
        """
        Initialise both FTS5 indexes and their synchronization triggers.

        Return False when SQLite FTS5 or its required tokenizer is
        unavailable. Callers can then use the parameterised LIKE fallback.
        """
        self.available = False

        if engine.dialect.name != 'sqlite':
            log.warning(
                'The Table FTS5 is unavailable: database is not SQLite'
            )
            return False

        try:
            with engine.begin() as connection:
                state_exists = connection.exec_driver_sql("""
                    SELECT 1
                    FROM sqlite_master
                    WHERE type = 'table'
                      AND name = 'thetable_index_state'
                """).first()

                if not state_exists:
                    raise RuntimeError(
                        'The Table index-state table does not exist'
                    )

                current_version_row = connection.exec_driver_sql("""
                    SELECT fts_version
                    FROM thetable_index_state
                    WHERE id = 1
                """).first()

                current_version = (
                    current_version_row[0]
                    if current_version_row else None
                )

                objects = connection.exec_driver_sql("""
                    SELECT type, name
                    FROM sqlite_master
                    WHERE type IN ('table', 'trigger')
                """).all()

                existing_tables = {
                    name for object_type, name in objects
                    if object_type == 'table'
                }

                existing_triggers = {
                    name for object_type, name in objects
                    if object_type == 'trigger'
                }

                document_complete = (
                    self.DOCUMENT_TABLE in existing_tables
                    and self.DOCUMENT_TRIGGERS.issubset(existing_triggers)
                )

                slide_complete = (
                    self.SLIDE_TABLE in existing_tables
                    and self.SLIDE_TRIGGERS.issubset(existing_triggers)
                )

                rebuild = (
                    current_version != self.FTS_VERSION
                    or not document_complete
                    or not slide_complete
                )

                connection.exec_driver_sql("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS thetable_document_fts
                    USING fts5(
                        normalized_search_text,
                        content='thetable_document',
                        content_rowid='id',
                        tokenize='trigram remove_diacritics 1'
                    )
                """)

                connection.exec_driver_sql("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS thetable_slide_fts
                    USING fts5(
                        normalized_content,
                        content='thetable_slide',
                        content_rowid='id',
                        tokenize='trigram remove_diacritics 1'
                    )
                """)

                trigger_statements = (
                    """
                    CREATE TRIGGER IF NOT EXISTS
                    trg_thetable_document_fts_insert
                    AFTER INSERT ON thetable_document
                    BEGIN
                        INSERT INTO thetable_document_fts(
                            rowid, normalized_search_text
                        )
                        VALUES (
                            new.id, coalesce(new.normalized_search_text, '')
                        );
                    END
                    """,
                    """
                    CREATE TRIGGER IF NOT EXISTS
                    trg_thetable_document_fts_delete
                    AFTER DELETE ON thetable_document
                    BEGIN
                        INSERT INTO thetable_document_fts(
                            thetable_document_fts,
                            rowid,
                            normalized_search_text
                        )
                        VALUES (
                            'delete',
                            old.id,
                            coalesce(old.normalized_search_text, '')
                        );
                    END
                    """,
                    """
                    CREATE TRIGGER IF NOT EXISTS
                    trg_thetable_document_fts_update
                    AFTER UPDATE ON thetable_document
                    BEGIN
                        INSERT INTO thetable_document_fts(
                            thetable_document_fts,
                            rowid,
                            normalized_search_text
                        )
                        VALUES (
                            'delete',
                            old.id,
                            coalesce(old.normalized_search_text, '')
                        );

                        INSERT INTO thetable_document_fts(
                            rowid, normalized_search_text
                        )
                        VALUES (
                            new.id, coalesce(new.normalized_search_text, '')
                        );
                    END
                    """,
                    """
                    CREATE TRIGGER IF NOT EXISTS
                    trg_thetable_slide_fts_insert
                    AFTER INSERT ON thetable_slide
                    BEGIN
                        INSERT INTO thetable_slide_fts(
                            rowid, normalized_content
                        )
                        VALUES (
                            new.id, coalesce(new.normalized_content, '')
                        );
                    END
                    """,
                    """
                    CREATE TRIGGER IF NOT EXISTS
                    trg_thetable_slide_fts_delete
                    AFTER DELETE ON thetable_slide
                    BEGIN
                        INSERT INTO thetable_slide_fts(
                            thetable_slide_fts,
                            rowid,
                            normalized_content
                        )
                        VALUES (
                            'delete',
                            old.id,
                            coalesce(old.normalized_content, '')
                        );
                    END
                    """,
                    """
                    CREATE TRIGGER IF NOT EXISTS
                    trg_thetable_slide_fts_update
                    AFTER UPDATE ON thetable_slide
                    BEGIN
                        INSERT INTO thetable_slide_fts(
                            thetable_slide_fts,
                            rowid,
                            normalized_content
                        )
                        VALUES (
                            'delete',
                            old.id,
                            coalesce(old.normalized_content, '')
                        );

                        INSERT INTO thetable_slide_fts(
                            rowid, normalized_content
                        )
                        VALUES (
                            new.id, coalesce(new.normalized_content, '')
                        );
                    END
                    """
                )

                for statement in trigger_statements:
                    connection.exec_driver_sql(statement)

                if rebuild:
                    log.info('Rebuilding The Table FTS5 indexes')

                    connection.exec_driver_sql("""
                        INSERT INTO thetable_document_fts(
                            thetable_document_fts
                        )
                        VALUES ('rebuild')
                    """)

                    connection.exec_driver_sql("""
                        INSERT INTO thetable_slide_fts(
                            thetable_slide_fts
                        )
                        VALUES ('rebuild')
                    """)

                connection.exec_driver_sql("""
                    INSERT INTO thetable_index_state(
                        id,
                        schema_version,
                        index_version,
                        fts_version,
                        is_complete,
                        last_full_sync_at
                    )
                    VALUES (1, 1, 0, ?, 0, NULL)
                    ON CONFLICT(id)
                    DO UPDATE SET fts_version = excluded.fts_version
                """, (self.FTS_VERSION,))

            self.available = True
            log.info('The Table FTS5 indexes initialized successfully')
            return True

        except Exception:
            log.exception(
                'Unable to initialize The Table FTS5 indexes; '
                'falling back to LIKE search'
            )
            return False