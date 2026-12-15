# -*- coding: utf-8 -*-
"""Tests for The Table's independent FTS5 infrastructure."""

from types import SimpleNamespace

import pytest

from sqlalchemy import select

from contrib.plugins.thetable.lib.db import (
    TheTableDocument,
    TheTableSlide
)
from contrib.plugins.thetable.lib.fts import TheTableFTS


def fts_matches(engine, table_name, column_name, query):
    """Return matching FTS row IDs for a parameterised query."""
    with engine.connect() as connection:
        return connection.exec_driver_sql(
            f"""
            SELECT rowid
            FROM {table_name}
            WHERE {table_name} MATCH ?
            """,
            (query,)
        ).scalars().all()


def test_initialize_creates_fts_tables_triggers_and_version(
        thetable_manager):
    """Both FTS tables, all triggers, and the version are created."""
    engine = thetable_manager.session.get_bind()
    fts = TheTableFTS()

    assert fts.initialize(engine) is True
    assert fts.available is True

    with engine.connect() as connection:
        objects = connection.exec_driver_sql("""
            SELECT type, name
            FROM sqlite_master
            WHERE type IN ('table', 'trigger')
        """).all()

        tables = {
            name for object_type, name in objects
            if object_type == 'table'
        }
        triggers = {
            name for object_type, name in objects
            if object_type == 'trigger'
        }

        version = connection.exec_driver_sql("""
            SELECT fts_version
            FROM thetable_index_state
            WHERE id = 1
        """).scalar_one()

    assert TheTableFTS.DOCUMENT_TABLE in tables
    assert TheTableFTS.SLIDE_TABLE in tables

    assert TheTableFTS.DOCUMENT_TRIGGERS.issubset(triggers)
    assert TheTableFTS.SLIDE_TRIGGERS.issubset(triggers)
    assert version == TheTableFTS.FTS_VERSION


def test_initialize_is_idempotent(thetable_manager):
    """Repeated initialization preserves indexed content."""
    session = thetable_manager.session
    engine = session.get_bind()
    fts = TheTableFTS()

    assert fts.initialize(engine) is True

    document = TheTableDocument(
        source_custom_slide_id=101,
        title='Grace',
        normalized_search_text='amazing grace'
    )
    session.add(document)
    session.commit()

    assert fts.initialize(engine) is True

    matches = fts_matches(
        engine,
        'thetable_document_fts',
        'normalized_search_text',
        '"amazing grace"'
    )

    assert matches == [document.id]


def test_document_triggers_track_insert_update_and_delete(
        thetable_manager):
    """Document FTS content follows source document changes."""
    session = thetable_manager.session
    engine = session.get_bind()
    fts = TheTableFTS()

    assert fts.initialize(engine) is True

    document = TheTableDocument(
        source_custom_slide_id=102,
        title='First',
        normalized_search_text='amazing grace'
    )
    session.add(document)
    session.commit()

    old_matches = fts_matches(
        engine,
        'thetable_document_fts',
        'normalized_search_text',
        '"amazing grace"'
    )
    assert document.id in old_matches

    document.normalized_search_text = 'how sweet the sound'
    session.commit()

    old_matches = fts_matches(
        engine,
        'thetable_document_fts',
        'normalized_search_text',
        '"amazing grace"'
    )
    new_matches = fts_matches(
        engine,
        'thetable_document_fts',
        'normalized_search_text',
        '"sweet the sound"'
    )

    assert document.id not in old_matches
    assert document.id in new_matches

    document_id = document.id
    session.delete(document)
    session.commit()

    deleted_matches = fts_matches(
        engine,
        'thetable_document_fts',
        'normalized_search_text',
        '"sweet the sound"'
    )
    assert document_id not in deleted_matches


def test_slide_triggers_track_insert_update_and_delete(thetable_manager):
    """Slide FTS content follows source slide changes."""
    session = thetable_manager.session
    engine = session.get_bind()
    fts = TheTableFTS()

    assert fts.initialize(engine) is True

    document = TheTableDocument(
        source_custom_slide_id=103,
        title='Test document'
    )
    session.add(document)
    session.flush()

    slide = TheTableSlide(
        document_id=document.id,
        source_slide_number=0,
        content='Amazing grace',
        normalized_content='amazing grace'
    )
    session.add(slide)
    session.commit()

    old_matches = fts_matches(
        engine,
        'thetable_slide_fts',
        'normalized_content',
        '"amazing grace"'
    )
    assert slide.id in old_matches

    slide.normalized_content = 'sweet the sound'
    session.commit()

    old_matches = fts_matches(
        engine,
        'thetable_slide_fts',
        'normalized_content',
        '"amazing grace"'
    )
    new_matches = fts_matches(
        engine,
        'thetable_slide_fts',
        'normalized_content',
        '"sweet the sound"'
    )

    assert slide.id not in old_matches
    assert slide.id in new_matches

    slide_id = slide.id
    session.delete(slide)
    session.commit()

    deleted_matches = fts_matches(
        engine,
        'thetable_slide_fts',
        'normalized_content',
        '"sweet the sound"'
    )
    assert slide_id not in deleted_matches


def test_initialize_repairs_missing_trigger(thetable_manager):
    """A missing synchronization trigger is recreated."""
    engine = thetable_manager.session.get_bind()
    fts = TheTableFTS()

    assert fts.initialize(engine) is True

    with engine.begin() as connection:
        connection.exec_driver_sql("""
            DROP TRIGGER trg_thetable_document_fts_insert
        """)

    assert fts.initialize(engine) is True

    with engine.connect() as connection:
        trigger = connection.exec_driver_sql("""
            SELECT name
            FROM sqlite_master
            WHERE type = 'trigger'
              AND name = 'trg_thetable_document_fts_insert'
        """).first()

    assert trigger is not None


def test_initialize_rebuilds_outdated_fts_version(thetable_manager):
    """An outdated FTS version causes both indexes to rebuild."""
    session = thetable_manager.session
    engine = session.get_bind()
    fts = TheTableFTS()

    assert fts.initialize(engine) is True

    document = TheTableDocument(
        source_custom_slide_id=104,
        title='Rebuild test',
        normalized_search_text='amazing grace'
    )
    session.add(document)
    session.commit()

    with engine.begin() as connection:
        connection.exec_driver_sql("""
            UPDATE thetable_index_state
            SET fts_version = 0
            WHERE id = 1
        """)
        connection.exec_driver_sql("""
            INSERT INTO thetable_document_fts(thetable_document_fts)
            VALUES ('delete-all')
        """)

    assert fts.initialize(engine) is True

    matches = fts_matches(
        engine,
        'thetable_document_fts',
        'normalized_search_text',
        '"amazing grace"'
    )

    assert document.id in matches


def test_non_sqlite_backend_uses_fallback():
    """A non-SQLite backend does not attempt FTS initialization."""
    fts = TheTableFTS()
    engine = SimpleNamespace(
        dialect=SimpleNamespace(name='postgresql')
    )

    assert fts.initialize(engine) is False
    assert fts.available is False

@pytest.fixture
def thetable_manager(settings, tmp_path):
    """Provide an isolated The Table database for each FTS test."""
    import os

    from openlp.core.common.settings import Settings
    from openlp.core.db.manager import DBManager

    from contrib.plugins.thetable.lib.db import init_schema

    Settings.extend_default_settings({'thetable/db type': 'sqlite'})
    settings.setValue('thetable/db type', 'sqlite')

    database_path = os.fspath(tmp_path / 'thetable_fts_test.sqlite')
    manager = DBManager(
        'thetable',
        init_schema,
        db_file_path=database_path
    )

    yield manager

    engine = manager.session.get_bind()
    manager.session.remove()
    engine.dispose()

def test_second_initialization_performs_no_fts_rebuild(thetable_manager):
    """A healthy second initialization must not rebuild either FTS index."""
    from sqlalchemy import event
    from contrib.plugins.thetable.lib.fts import TheTableFTS

    engine = thetable_manager.session.get_bind()
    fts = TheTableFTS()

    assert fts.initialize(engine) is True

    rebuild_statements = []

    def record_rebuilds(
        connection, cursor, statement, parameters, context, executemany
    ):
        normalized = ' '.join(statement.lower().split())
        if "values ('rebuild')" in normalized:
            rebuild_statements.append(statement)

    event.listen(engine, 'before_cursor_execute', record_rebuilds)
    try:
        assert fts.initialize(engine) is True
    finally:
        event.remove(engine, 'before_cursor_execute', record_rebuilds)

    assert rebuild_statements == []


def test_initialization_failure_state_and_recovery(
    thetable_manager
):
    """
    Record SQLite's actual DDL rollback behaviour after an injected failure,
    then verify that a later initialization repairs the FTS infrastructure.
    """
    from sqlalchemy import event
    from contrib.plugins.thetable.lib.fts import TheTableFTS

    engine = thetable_manager.session.get_bind()
    fts = TheTableFTS()
    injected_failure = {'raised': False}

    def fail_during_trigger_creation(
        connection, cursor, statement, parameters, context, executemany
    ):
        normalized = ' '.join(statement.lower().split())

        if (
            not injected_failure['raised']
            and 'create trigger' in normalized
            and 'trg_thetable_slide_fts_update' in normalized
        ):
            injected_failure['raised'] = True
            raise RuntimeError('Injected FTS initialization failure')

    event.listen(
        engine,
        'before_cursor_execute',
        fail_during_trigger_creation
    )
    try:
        result = fts.initialize(engine)
    finally:
        event.remove(
            engine,
            'before_cursor_execute',
            fail_during_trigger_creation
        )

    assert injected_failure['raised'] is True
    assert result is False

    with engine.connect() as connection:
        objects = connection.exec_driver_sql("""
            SELECT type, name
            FROM sqlite_master
            WHERE name LIKE 'thetable_%'
               OR name LIKE 'trg_thetable_%'
            ORDER BY type, name
        """).all()

        state = connection.exec_driver_sql("""
            SELECT schema_version, index_version, fts_version,
                   is_complete, last_full_sync_at
            FROM thetable_index_state
            WHERE id = 1
        """).first()

    print('\nSQLite objects remaining after injected failure:')
    for object_type, name in objects:
        print(f'  {object_type}: {name}')

    print('\nIndex-state row after injected failure:')
    print(f'  {state!r}')

    # Assert the actual partial-DDL state observed on this SQLite runtime.
    remaining_names = {name for _, name in objects}
    remaining_triggers = {
        name for object_type, name in objects
        if object_type == 'trigger'
    }

    assert {
        'thetable_document_fts',
        'thetable_slide_fts'
    }.issubset(remaining_names)

    assert remaining_triggers == {
        'trg_thetable_document_fts_insert',
        'trg_thetable_document_fts_update',
        'trg_thetable_document_fts_delete',
        'trg_thetable_slide_fts_insert',
        'trg_thetable_slide_fts_delete'
    }

    assert state is None

    # Retry using the same database after removing the failure injection.
    assert fts.initialize(engine) is True

    with engine.connect() as connection:
        final_objects = connection.exec_driver_sql("""
            SELECT type, name
            FROM sqlite_master
            WHERE type = 'trigger'
              AND name LIKE 'trg_thetable_%'
        """).all()

        final_state = connection.exec_driver_sql("""
            SELECT schema_version, index_version, fts_version,
                   is_complete, last_full_sync_at
            FROM thetable_index_state
            WHERE id = 1
        """).first()

        fts_tables = connection.exec_driver_sql("""
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
              AND name IN (
                  'thetable_document_fts',
                  'thetable_slide_fts'
              )
        """).all()

    assert len(final_objects) == 6
    assert len(fts_tables) == 2
    assert final_state is not None
    assert final_state[2] == TheTableFTS.FTS_VERSION
