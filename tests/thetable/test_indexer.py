# -*- coding: utf-8 -*-
"""Tests for The Table's independent Custom Slide indexer."""

import hashlib
import os
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from openlp.core.common.settings import Settings
from openlp.core.db.manager import DBManager
from contrib.plugins.thetable.lib.db import (
    TheTableDocument,
    TheTableIndexState,
    TheTableSlide,
    init_schema
)
from contrib.plugins.thetable.lib.indexer import TheTableIndexer
from contrib.plugins.thetable.lib.source import (
    CustomSlideDocument,
    CustomSlideStage
)


class FakeDocumentSource:
    """Provide extracted source documents without a source database."""

    def __init__(self, documents=None):
        self.documents = {
            document.source_custom_slide_id: document
            for document in (documents or [])
        }

    def get_document(self, source_id):
        return self.documents.get(source_id)

    def get_all_documents(self):
        return sorted(
            self.documents.values(),
            key=lambda document: document.source_custom_slide_id
        )

    def fingerprint(self):
        """Return a deterministic fingerprint of the fake source data."""
        payload = repr(self.get_all_documents()).encode('utf-8')
        return hashlib.sha256(payload).hexdigest()


@pytest.fixture
def indexer_environment(settings, tmp_path):
    """Create an indexer backed by a temporary independent database."""
    Settings.extend_default_settings({'thetable/db type': 'sqlite'})
    settings.setValue('thetable/db type', 'sqlite')

    database_path = os.fspath(tmp_path / 'indexer_test.sqlite')
    manager = DBManager(
        'thetable',
        init_schema,
        db_file_path=database_path
    )
    source = FakeDocumentSource()
    indexer = TheTableIndexer(manager, source)

    yield manager, source, indexer

    engine = manager.session.get_bind()
    manager.session.remove()
    engine.dispose()


def test_indexing_does_not_rollback_another_session(
    indexer_environment
):
    """An index operation must preserve pending work in the scoped session."""
    manager, source, indexer = indexer_environment

    pending_session = manager.session()
    pending_document = TheTableDocument(
        source_custom_slide_id=999,
        title='Uncommitted document'
    )
    pending_session.add(pending_document)

    source.documents[100] = make_document(source_id=100)

    assert pending_session.in_transaction()
    assert indexer.index_custom_slide(100) is True

    assert pending_document in pending_session.new
    assert pending_session.in_transaction()

    pending_session.rollback()


def make_document(
    source_id=100,
    title='Café Song',
    content='Café in the morning',
    label='Verse 1',
    verse_type='verse'
):
    """Build a representative extracted document."""
    return CustomSlideDocument(
        source_custom_slide_id=source_id,
        title=title,
        theme_name='Worship',
        category='Music',
        reference='John 3:16',
        credits='Test author',
        slides=(
            CustomSlideStage(
                source_slide_number=1,
                label=label,
                verse_type=verse_type,
                content=content
            ),
            CustomSlideStage(
                source_slide_number=2,
                label='Chorus',
                verse_type='chorus',
                content='Sing together'
            )
        )
    )


def test_index_custom_slide_inserts_document_and_slides(indexer_environment):
    """A new source document is inserted into the independent index."""
    manager, source, indexer = indexer_environment
    source.documents[100] = make_document()

    assert indexer.index_custom_slide(100) is True

    session = manager.session
    document = session.execute(
        select(TheTableDocument).where(
            TheTableDocument.source_custom_slide_id == 100
        )
    ).scalar_one()

    slides = session.execute(
        select(TheTableSlide)
        .where(TheTableSlide.document_id == document.id)
        .order_by(TheTableSlide.source_slide_number)
    ).scalars().all()

    assert document.title == 'Café Song'
    assert document.theme_name == 'Worship'
    assert document.category == 'Music'
    assert document.reference == 'John 3:16'
    assert document.credits == 'Test author'
    assert document.normalized_search_text == (
        'cafe song worship music john 3 16 test author '
        'verse 1 verse cafe in the morning chorus chorus sing together'
    )

    assert len(slides) == 2
    assert slides[0].source_slide_number == 1
    assert slides[0].normalized_content == 'cafe in the morning'
    assert slides[1].source_slide_number == 2


def test_index_custom_slide_updates_existing_document(indexer_environment):
    """Re-indexing replaces metadata and slides without duplication."""
    manager, source, indexer = indexer_environment
    source.documents[100] = make_document()
    indexer.index_custom_slide(100)

    source.documents[100] = make_document(
        title='Updated title',
        content='Updated content'
    )
    indexer.index_custom_slide(100)

    session = manager.session
    documents = session.execute(
        select(func.count()).select_from(TheTableDocument)
    ).scalar_one()
    slides = session.execute(
        select(TheTableSlide).join(TheTableDocument).where(
            TheTableDocument.source_custom_slide_id == 100
        )
    ).scalars().all()

    assert documents == 1
    assert len(slides) == 2
    assert slides[0].content == 'Updated content'


def test_incremental_indexing_advances_state(indexer_environment):
    """A successful incremental update advances the index generation."""
    manager, source, indexer = indexer_environment
    source.documents[100] = make_document()

    indexer.index_custom_slide(100)
    indexer.index_custom_slide(100)

    state = manager.session.get(TheTableIndexState, 1)

    assert state.index_version == 2
    assert state.is_complete is False
    assert state.last_full_sync_at is None


def test_delete_custom_slide_removes_document_and_slides(indexer_environment):
    """Deleting a source ID removes its document and dependent slides."""
    manager, source, indexer = indexer_environment
    source.documents[100] = make_document()
    indexer.index_custom_slide(100)

    assert indexer.delete_custom_slide(100) is True
    assert indexer.delete_custom_slide(100) is False

    session = manager.session
    assert session.execute(
        select(func.count()).select_from(TheTableDocument)
    ).scalar_one() == 0
    assert session.execute(
        select(func.count()).select_from(TheTableSlide)
    ).scalar_one() == 0


def test_index_custom_slide_deletes_when_source_is_missing(indexer_environment):
    """An incremental lookup removes an obsolete indexed document."""
    manager, source, indexer = indexer_environment
    source.documents[100] = make_document()
    indexer.index_custom_slide(100)

    del source.documents[100]

    assert indexer.index_custom_slide(100) is True
    assert manager.session.execute(
        select(func.count()).select_from(TheTableDocument)
    ).scalar_one() == 0


def test_full_sync_indexes_documents_and_removes_stale_rows(indexer_environment):
    """Full reconciliation indexes current rows and removes stale rows."""
    manager, source, indexer = indexer_environment
    source.documents[100] = make_document(100)
    source.documents[200] = make_document(200)
    indexer.full_sync()

    del source.documents[200]
    source.documents[300] = make_document(300)

    result = indexer.full_sync()

    assert result == {'indexed': 2, 'deleted': 1}

    session = manager.session
    indexed_ids = set(session.execute(
        select(TheTableDocument.source_custom_slide_id)
    ).scalars().all())

    assert indexed_ids == {100, 300}

    state = session.get(TheTableIndexState, 1)
    assert state.is_complete is True
    assert state.index_version == 2
    assert state.last_full_sync_at is not None


def test_full_sync_empty_source_clears_index(indexer_environment):
    """An empty source is a valid complete reconciliation."""
    manager, source, indexer = indexer_environment
    source.documents[100] = make_document()
    indexer.full_sync()

    source.documents.clear()
    result = indexer.full_sync()

    assert result == {'indexed': 0, 'deleted': 1}
    assert manager.session.execute(
        select(func.count()).select_from(TheTableDocument)
    ).scalar_one() == 0

    state = manager.session.get(TheTableIndexState, 1)
    assert state.is_complete is True


def test_failed_upsert_rolls_back_previous_document(indexer_environment):
    """A failed replacement leaves the previous indexed version intact."""
    manager, source, indexer = indexer_environment
    source.documents[100] = make_document()
    indexer.index_custom_slide(100)

    invalid_document = CustomSlideDocument(
        source_custom_slide_id=100,
        title='Broken replacement',
        theme_name='',
        category='',
        reference='',
        credits='',
        slides=(
            CustomSlideStage(1, 'First', 'verse', 'First content'),
            CustomSlideStage(1, 'Duplicate', 'verse', 'Duplicate content')
        )
    )
    source.documents[100] = invalid_document

    with pytest.raises(IntegrityError):
        indexer.index_custom_slide(100)

    session = manager.session
    document = session.execute(
        select(TheTableDocument).where(
            TheTableDocument.source_custom_slide_id == 100
        )
    ).scalar_one()

    assert document.title == 'Café Song'
    assert session.execute(
        select(func.count()).select_from(TheTableSlide)
    ).scalar_one() == 2

    state = session.get(TheTableIndexState, 1)
    assert state.index_version == 1


def test_failed_full_sync_does_not_mark_index_complete(indexer_environment):
    """A failed reconciliation rolls back document and state changes."""
    manager, source, indexer = indexer_environment
    source.documents[100] = make_document()
    indexer.full_sync()

    original_generation = manager.session.get(
        TheTableIndexState, 1
    ).index_version

    source.documents[100] = make_document(title='Should roll back')
    source.documents[200] = CustomSlideDocument(
        source_custom_slide_id=200,
        title='Invalid document',
        theme_name='',
        category='',
        reference='',
        credits='',
        slides=(
            CustomSlideStage(1, 'One', 'verse', 'First'),
            CustomSlideStage(1, 'Duplicate', 'verse', 'Second')
        )
    )

    with pytest.raises(IntegrityError):
        indexer.full_sync()

    session = manager.session
    document = session.execute(
        select(TheTableDocument).where(
            TheTableDocument.source_custom_slide_id == 100
        )
    ).scalar_one()
    state = session.get(TheTableIndexState, 1)

    assert document.title == 'Café Song'
    assert session.execute(
        select(func.count()).select_from(TheTableDocument)
    ).scalar_one() == 1
    assert state.index_version == original_generation
    assert state.is_complete is True


def test_indexer_rejects_missing_dependencies():
    """The indexer requires both its own database and a source adapter."""
    with pytest.raises(ValueError):
        TheTableIndexer(None, FakeDocumentSource())


def test_full_sync_persists_fingerprint_and_detects_source_changes(
    indexer_environment
):
    """A complete index is current only while its source is unchanged."""
    manager, source, indexer = indexer_environment
    source.documents[100] = make_document()

    indexer.full_sync()

    state = manager.session.get(TheTableIndexState, 1)
    assert state.source_fingerprint == source.fingerprint()
    assert indexer.is_index_current() is True

    source.documents[100] = make_document(
        title='Changed after full sync'
    )

    assert indexer.is_index_current() is False


def test_incremental_update_refreshes_fingerprint(indexer_environment):
    """An incremental update stores the matching source fingerprint."""
    manager, source, indexer = indexer_environment
    source.documents[100] = make_document()
    indexer.full_sync()

    source.documents[100] = make_document(title='Updated document')
    indexer.index_custom_slide(100)

    state = manager.session.get(TheTableIndexState, 1)

    assert state.is_complete is True
    assert state.source_fingerprint == source.fingerprint()
    assert indexer.is_index_current() is True
