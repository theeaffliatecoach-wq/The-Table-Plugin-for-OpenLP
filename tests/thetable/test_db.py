# -*- coding: utf-8 -*-
"""Tests for The Table's independent database schema."""

import os
import sqlite3

import pytest
from openlp.core.common.settings import Settings
from sqlalchemy import delete, func, inspect, select
from sqlalchemy.exc import IntegrityError

from openlp.core.db.manager import DBManager
from contrib.plugins.thetable.lib.db import (
    TheTableDocument,
    TheTableIndexState,
    TheTableSlide,
    init_schema
)


@pytest.fixture
def thetable_manager(settings, tmp_path):
    """Provide an isolated The Table database for each test."""
    Settings.extend_default_settings({'thetable/db type': 'sqlite'})
    settings.setValue('thetable/db type', 'sqlite')

    database_path = os.fspath(tmp_path / 'thetable_test.sqlite')
    manager = DBManager(
        'thetable',
        init_schema,
        db_file_path=database_path
    )

    yield manager

    engine = manager.session.get_bind()
    manager.session.remove()
    engine.dispose()


def create_document(session, source_id=100, title='Test document'):
    """Create and persist a document."""
    document = TheTableDocument(
        source_custom_slide_id=source_id,
        title=title
    )
    session.add(document)
    session.flush()
    return document


def test_schema_creates_three_orm_tables(thetable_manager):
    """The initial ORM schema contains the three approved tables."""
    engine = thetable_manager.session.get_bind()
    table_names = set(inspect(engine).get_table_names())

    assert {
        'thetable_document',
        'thetable_slide',
        'thetable_index_state'
    }.issubset(table_names)


def test_document_source_id_must_be_unique(thetable_manager):
    """A source Custom Slide can have only one indexed document."""
    session = thetable_manager.session

    create_document(session, source_id=42)
    session.commit()

    session.add(TheTableDocument(
        source_custom_slide_id=42,
        title='Duplicate'
    ))

    with pytest.raises(IntegrityError):
        session.commit()

    session.rollback()


def test_slide_position_must_be_unique_per_document(thetable_manager):
    """A document cannot contain duplicate source slide positions."""
    session = thetable_manager.session
    document = create_document(session)

    session.add(TheTableSlide(
        document_id=document.id,
        source_slide_number=0,
        content='First stage'
    ))
    session.commit()

    session.add(TheTableSlide(
        document_id=document.id,
        source_slide_number=0,
        content='Duplicate position'
    ))

    with pytest.raises(IntegrityError):
        session.commit()

    session.rollback()


def test_negative_slide_position_is_rejected(thetable_manager):
    """Source slide positions cannot be negative."""
    session = thetable_manager.session
    document = create_document(session)

    session.add(TheTableSlide(
        document_id=document.id,
        source_slide_number=-1,
        content='Invalid stage'
    ))

    with pytest.raises(IntegrityError):
        session.commit()

    session.rollback()


def test_sqlite_foreign_keys_are_enabled(thetable_manager):
    """SQLite connections enforce foreign-key constraints."""
    engine = thetable_manager.session.get_bind()

    with engine.connect() as connection:
        enabled = connection.exec_driver_sql(
            'PRAGMA foreign_keys'
        ).scalar()

    assert enabled == 1


def test_deleting_document_cascades_to_its_slides(thetable_manager):
    """Deleting a document removes its dependent slide rows."""
    session = thetable_manager.session
    document = create_document(session)

    session.add_all([
        TheTableSlide(
            document_id=document.id,
            source_slide_number=0,
            content='First stage'
        ),
        TheTableSlide(
            document_id=document.id,
            source_slide_number=1,
            content='Second stage'
        )
    ])
    session.commit()

    session.execute(
        delete(TheTableDocument).where(
            TheTableDocument.id == document.id
        )
    )
    session.commit()

    remaining = session.execute(
        select(func.count()).select_from(TheTableSlide)
    ).scalar()

    assert remaining == 0


def test_index_state_is_a_singleton(thetable_manager):
    """The state table permits only the designated singleton row."""
    session = thetable_manager.session

    session.add(TheTableIndexState(
        id=1,
        schema_version=1,
        index_version=0,
        fts_version=0,
        is_complete=False
    ))
    session.commit()

    session.add(TheTableIndexState(
        id=2,
        schema_version=1,
        index_version=0,
        fts_version=0,
        is_complete=False
    ))

    with pytest.raises(IntegrityError):
        session.commit()

    session.rollback()


def test_init_schema_adds_fingerprint_to_existing_database(tmp_path):
    """The additive migration preserves an existing index-state row."""
    database_path = tmp_path / 'legacy_thetable.sqlite'

    connection = sqlite3.connect(database_path)
    try:
        connection.execute("""
            CREATE TABLE thetable_index_state (
                id INTEGER PRIMARY KEY,
                schema_version INTEGER NOT NULL,
                index_version INTEGER NOT NULL,
                fts_version INTEGER NOT NULL,
                is_complete BOOLEAN NOT NULL,
                last_full_sync_at DATETIME
            )
        """)
        connection.execute("""
            INSERT INTO thetable_index_state (
                id, schema_version, index_version, fts_version,
                is_complete, last_full_sync_at
            )
            VALUES (1, 1, 27, 1, 1, '2026-12-02 10:45:09')
        """)
        connection.commit()
    finally:
        connection.close()

    url = f"sqlite:///{database_path.as_posix()}"
    session_factory = init_schema(url)
    session = session_factory()
    engine = session.get_bind()

    try:
        columns = {
            column['name']
            for column in inspect(engine).get_columns(
                'thetable_index_state'
            )
        }

        assert 'source_fingerprint' in columns

        state = session.execute(
            select(TheTableIndexState).where(
                TheTableIndexState.id == 1
            )
        ).scalar_one()

        assert state.schema_version == 1
        assert state.index_version == 27
        assert state.fts_version == 1
        assert state.is_complete is True
        assert state.source_fingerprint is None
    finally:
        session_factory.remove()
        engine.dispose()
