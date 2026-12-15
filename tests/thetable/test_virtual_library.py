# -*- coding: utf-8 -*-
"""Tests for The Table's in-memory virtual search library."""

import os

import pytest
from sqlalchemy import delete
from openlp.core.common.settings import Settings
from openlp.core.db.manager import DBManager

from contrib.plugins.thetable.lib.db import (
    TheTableDocument,
    TheTableSlide,
    init_schema
)
from contrib.plugins.thetable.lib.normalization import normalize_text
from contrib.plugins.thetable.lib.virtual_library import (
    TheTableVirtualLibrary
)


@pytest.fixture
def virtual_library_environment(settings, tmp_path):
    """Provide an isolated persistent database and virtual library."""
    Settings.extend_default_settings({'thetable/db type': 'sqlite'})
    settings.setValue('thetable/db type', 'sqlite')

    database_path = os.fspath(tmp_path / 'virtual_library_test.sqlite')

    manager = DBManager(
        'thetable',
        init_schema,
        db_file_path=database_path
    )

    library = TheTableVirtualLibrary()
    engine = manager.session.get_bind()

    yield manager, library

    library.close()
    manager.session.remove()
    engine.dispose()


def add_persistent_document(
    manager,
    source_id,
    title,
    slide_content
):
    """Insert one document and one slide into the persistent database."""
    with manager.session.session_factory.begin() as session:
        document = TheTableDocument(
            source_custom_slide_id=source_id,
            title=title,
            theme_name='Worship',
            category='Music',
            reference='Test reference',
            credits='Test credits',
            normalized_search_text=normalize_text(
                f'{title} Worship Music Test reference Test credits '
                f'{slide_content}'
            )
        )
        session.add(document)
        session.flush()

        slide = TheTableSlide(
            document_id=document.id,
            source_slide_number=0,
            label='Chorus',
            verse_type='',
            content=slide_content,
            normalized_content=normalize_text(slide_content)
        )
        session.add(slide)
        session.flush()

        return document.id, slide.id


def test_hydration_copies_documents_and_slides(virtual_library_environment):
    """Hydration preserves document and slide identifiers and mappings."""
    manager, library = virtual_library_environment

    document_id, slide_id = add_persistent_document(
        manager,
        7001,
        'Amazing Grace',
        'Amazing grace how sweet the sound'
    )

    result = library.hydrate(manager.session.session_factory)

    assert result == {
        'documents': 1,
        'slides': 1,
        'fts_available': library.fts_available
    }
    assert library.is_ready is True
    assert library.document_count == 1
    assert library.slide_count == 1

    with library._lock:
        document = library._connection.execute(
            """
            SELECT id, source_custom_slide_id, title
            FROM thetable_virtual_document
            """
        ).fetchone()

        slide = library._connection.execute(
            """
            SELECT id, document_id, source_slide_number, label, content
            FROM thetable_virtual_slide
            """
        ).fetchone()

    assert document == (document_id, 7001, 'Amazing Grace')
    assert slide == (
        slide_id,
        document_id,
        0,
        'Chorus',
        'Amazing grace how sweet the sound'
    )

    with library._lock:
        mapping = library._connection.execute(
            """
            SELECT slide_id, document_id
            FROM thetable_virtual_slide_document_map
            """
        ).fetchall()

    assert mapping == [(slide_id, document_id)]

    with library._lock:
        normalized_document = library._connection.execute(
            """
            SELECT
                normalized_title,
                normalized_theme,
                normalized_category,
                normalized_reference,
                normalized_credits,
                normalized_metadata_text
            FROM thetable_virtual_document
            WHERE id = ?
            """,
            (document_id,)
        ).fetchone()

    assert normalized_document == (
        'amazing grace',
        'worship',
        'music',
        'test reference',
        'test credits',
        'amazing grace worship music test reference test credits'
    )

def test_hydration_builds_independent_fts_indexes(
    virtual_library_environment
):
    """Hydrated documents and slides are searchable through virtual FTS."""
    manager, library = virtual_library_environment

    add_persistent_document(
        manager,
        7002,
        'Amazing Grace',
        'Mercy found me'
    )

    library.hydrate(manager.session.session_factory)

    if not library.fts_available:
        pytest.skip('SQLite FTS5 is unavailable.')

    with library._lock:
        normalized_document = library._connection.execute(
            """
            SELECT normalized_title, normalized_theme,
                   normalized_category, normalized_reference,
                   normalized_credits, normalized_metadata_text
            FROM thetable_virtual_document
            WHERE source_custom_slide_id = ?
            """,
            (7002,)
        ).fetchone()

        slide_matches = library._connection.execute(
            """
            SELECT rowid
            FROM thetable_virtual_slide_fts
            WHERE normalized_content LIKE ?
            """,
            ('%mercy%',)
        ).fetchall()

    assert normalized_document == (
        'amazing grace',
        'worship',
        'music',
        'test reference',
        'test credits',
        'amazing grace worship music test reference test credits'
    )
    assert len(slide_matches) == 1

def test_second_hydration_replaces_existing_contents(
    virtual_library_environment
):
    """Repeated hydration replaces the virtual library without duplicates."""
    manager, library = virtual_library_environment

    add_persistent_document(
        manager,
        7003,
        'First Document',
        'First searchable content'
    )

    first_result = library.hydrate(manager.session.session_factory)

    assert first_result['documents'] == 1
    assert first_result['slides'] == 1

    add_persistent_document(
        manager,
        7004,
        'Second Document',
        'Second searchable content'
    )

    second_result = library.hydrate(manager.session.session_factory)

    assert second_result['documents'] == 2
    assert second_result['slides'] == 2
    assert library.is_ready is True

    with library._lock:
        document_count = library._connection.execute(
            'SELECT COUNT(*) FROM thetable_virtual_document'
        ).fetchone()[0]

        slide_count = library._connection.execute(
            'SELECT COUNT(*) FROM thetable_virtual_slide'
        ).fetchone()[0]

        source_ids = library._connection.execute(
            """
            SELECT source_custom_slide_id
            FROM thetable_virtual_document
            ORDER BY source_custom_slide_id
            """
        ).fetchall()

    assert document_count == 2
    assert slide_count == 2
    assert source_ids == [(7003,), (7004,)]


def test_fts_triggers_track_virtual_library_changes(
    virtual_library_environment
):
    """FTS indexes remain synchronized with in-memory table changes."""
    manager, library = virtual_library_environment

    document_id, slide_id = add_persistent_document(
        manager,
        7005,
        'Original Title',
        'Original searchable content'
    )

    library.hydrate(manager.session.session_factory)

    if not library.fts_available:
        pytest.skip('SQLite FTS5 is unavailable.')

        with library._lock:
            library._connection.execute(
                """
                UPDATE thetable_virtual_slide
                SET normalized_content = ?
                WHERE id = ?
                """,
                ('replacementcontent', slide_id)
            )

            slide_old = library._connection.execute(
                """
                SELECT rowid
                FROM thetable_virtual_slide_fts
                WHERE normalized_content LIKE ?
                """,
                ('%original%',)
            ).fetchall()

            slide_new = library._connection.execute(
                """
                SELECT rowid
                FROM thetable_virtual_slide_fts
                WHERE normalized_content LIKE ?
                """,
                ('%replacementcontent%',)
            ).fetchall()

        assert slide_old == []
        assert slide_new == [(slide_id,)]

def test_failed_hydration_rolls_back_virtual_replacement(
    virtual_library_environment,
    monkeypatch
):
    """A failed hydration does not leave partially replaced table contents."""
    manager, library = virtual_library_environment

    document_id, _ = add_persistent_document(
        manager,
        7006,
        'Original Document',
        'Original content'
    )

    library.hydrate(manager.session.session_factory)
    assert library.is_ready is True

    add_persistent_document(
        manager,
        7007,
        'Additional Document',
        'Additional content'
    )

    original_copy_table = library._copy_table

    def fail_on_slides(
        session, model, columns, insert_sql, transform=None
    ):
        if model is TheTableSlide:
            raise RuntimeError('Simulated hydration failure.')

        return original_copy_table(
            session,
            model,
            columns,
            insert_sql,
            transform=transform
        )

    monkeypatch.setattr(library, '_copy_table', fail_on_slides)

    with pytest.raises(RuntimeError, match='Simulated hydration failure'):
        library.hydrate(manager.session.session_factory)

    assert library.is_ready is False

    with library._lock:
        rows = library._connection.execute(
            """
            SELECT id, source_custom_slide_id, title
            FROM thetable_virtual_document
            """
        ).fetchall()

    assert rows == [(document_id, 7006, 'Original Document')]


def test_close_releases_virtual_library(virtual_library_environment):
    """Closing the virtual library resets its runtime state."""
    manager, library = virtual_library_environment

    add_persistent_document(
        manager,
        7008,
        'Closing Test',
        'Closing content'
    )

    library.hydrate(manager.session.session_factory)
    assert library.is_ready is True

    library.close()

    assert library.is_ready is False
    assert library.document_count == 0
    assert library.slide_count == 0
    assert library._connection is None


def test_refresh_document_updates_cached_content(
    virtual_library_environment
):
    """Refreshing replaces cached metadata and slides and updates FTS."""
    manager, library = virtual_library_environment

    document_id, slide_id = add_persistent_document(
        manager,
        7009,
        'Original Refresh Title',
        'Original refresh content'
    )

    library.hydrate(manager.session.session_factory)

    with manager.session.session_factory.begin() as session:
        document = session.get(TheTableDocument, document_id)
        document.title = 'Updated Refresh Title'
        document.normalized_search_text = normalize_text(
            'Updated Refresh Title Worship Music Updated refresh content'
        )

        slide = session.get(TheTableSlide, slide_id)
        slide.content = 'Updated refresh content'
        slide.normalized_content = normalize_text(
            'Updated refresh content'
        )

    result = library.refresh_document(
        manager.session.session_factory,
        7009
    )

    assert result is True
    assert library.document_count == 1
    assert library.slide_count == 1

    with library._lock:
        document = library._connection.execute(
            """
            SELECT title, normalized_search_text, normalized_title,
                normalized_metadata_text
            FROM thetable_virtual_document
            WHERE source_custom_slide_id = ?
            """,
            (7009,)
        ).fetchone()

        slide = library._connection.execute(
            """
            SELECT content, normalized_content
            FROM thetable_virtual_slide
            WHERE id = ?
            """,
            (slide_id,)
        ).fetchone()

    assert document == (
        'Updated Refresh Title',
        normalize_text(
            'Updated Refresh Title Worship Music Updated refresh content'
        ),
        'updated refresh title',
        normalize_text(
            'Updated Refresh Title Worship Music Test Reference Test Credits'
        )
    )
    assert slide == (
        'Updated refresh content',
        normalize_text('Updated refresh content')
    )

    with library._lock:
        mapping = library._connection.execute(
            """
            SELECT slide_id, document_id
            FROM thetable_virtual_slide_document_map
            """
        ).fetchall()

    assert mapping == [(slide_id, document_id)]

    if library.fts_available:
        with library._lock:
            old_metadata_matches = library._connection.execute(
                """
                SELECT id
                FROM thetable_virtual_document
                WHERE instr(normalized_metadata_text, ?) > 0
                """,
                ('original',)
            ).fetchall()

            updated_metadata_matches = library._connection.execute(
                """
                SELECT id
                FROM thetable_virtual_document
                WHERE instr(normalized_metadata_text, ?) > 0
                """,
            ('updated',)
        ).fetchall()

    assert old_metadata_matches == []
    assert len(updated_metadata_matches) == 1

def test_refresh_document_removes_deleted_document(
    virtual_library_environment
):
    """Refreshing a deleted source document removes its cached records."""
    manager, library = virtual_library_environment

    document_id, slide_id = add_persistent_document(
        manager,
        7010,
        'Document To Delete',
        'Content To Delete'
    )

    library.hydrate(manager.session.session_factory)

    with manager.session.session_factory.begin() as session:
        session.execute(
            delete(TheTableSlide).where(
                TheTableSlide.document_id == document_id
            )
        )
        session.execute(
            delete(TheTableDocument).where(
                TheTableDocument.id == document_id
            )
        )

    result = library.refresh_document(
        manager.session.session_factory,
        7010
    )

    assert result is False
    assert library.document_count == 0
    assert library.slide_count == 0

    with library._lock:
        documents = library._connection.execute(
            """
            SELECT id
            FROM thetable_virtual_document
            WHERE source_custom_slide_id = ?
            """,
            (7010,)
        ).fetchall()

        slides = library._connection.execute(
            """
            SELECT id
            FROM thetable_virtual_slide
            WHERE id = ?
            """,
            (slide_id,)
        ).fetchall()

        mappings = library._connection.execute(
            """
            SELECT slide_id, document_id
            FROM thetable_virtual_slide_document_map
            """
        ).fetchall()

    assert documents == []
    assert slides == []
    assert mappings == []

    if library.fts_available:
        with library._lock:
            slide_matches = library._connection.execute(
                """
                SELECT rowid
                FROM thetable_virtual_slide_fts
                WHERE normalized_content LIKE ?
                """,
                ('%content to delete%',)
            ).fetchall()

        assert slide_matches == []


def test_refresh_document_requires_hydration(
    virtual_library_environment
):
    """Incremental refresh is rejected until initial hydration completes."""
    manager, library = virtual_library_environment

    with pytest.raises(
        RuntimeError,
        match='must be hydrated'
    ):
        library.refresh_document(
            manager.session.session_factory,
            7011
        )

