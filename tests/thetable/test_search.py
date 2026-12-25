# -*- coding: utf-8 -*-
"""Tests for The Table's independent search engine."""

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
from contrib.plugins.thetable.lib.fts import TheTableFTS
from contrib.plugins.thetable.lib.normalization import normalize_text
from contrib.plugins.thetable.lib.search import TheTableSearch


@pytest.fixture
def search_environment(settings, tmp_path):
    """Provide an isolated database and initialized search service."""
    Settings.extend_default_settings({'thetable/db type': 'sqlite'})
    settings.setValue('thetable/db type', 'sqlite')

    database_path = os.fspath(tmp_path / 'search_test.sqlite')

    manager = DBManager(
        'thetable',
        init_schema,
        db_file_path=database_path
    )

    engine = manager.session.get_bind()
    fts = TheTableFTS()
    fts.initialize(engine)

    search = TheTableSearch(manager, fts)

    yield manager, search, fts

    search.close()
    manager.session.remove()
    engine.dispose()


def add_document(
    manager,
    source_id,
    title,
    theme='Worship',
    category='Music',
    reference='',
    credits='',
    slides=()
):
    """Insert a normalized document and its slides."""
    metadata = ' '.join(
        str(value or '')
        for value in (title, theme, category, reference, credits)
    )

    slide_text = ' '.join(
        ' '.join((
            slide.get('label', ''),
            slide.get('verse_type', ''),
            slide['content']
        ))
        for slide in slides
    )

    with manager.session.session_factory.begin() as session:
        document = TheTableDocument(
            source_custom_slide_id=source_id,
            title=title,
            theme_name=theme,
            category=category,
            reference=reference,
            credits=credits,
            normalized_search_text=normalize_text(
                metadata + ' ' + slide_text
            )
        )

        session.add(document)
        session.flush()

        for position, slide in enumerate(slides):
            session.add(
                TheTableSlide(
                    document_id=document.id,
                    source_slide_number=position,
                    label=slide.get('label', ''),
                    verse_type=slide.get('verse_type', ''),
                    content=slide['content'],
                    normalized_content=normalize_text(
                        slide['content']
                    )
                )
            )

        return document.id


def test_empty_query_returns_no_results(search_environment):
    """An empty or punctuation-only query returns an empty list."""
    manager, search, fts = search_environment

    add_document(manager, 101, 'Amazing Grace')

    assert search.search('') == []
    assert search.search('   ') == []
    assert search.search('!!!') == []


def test_metadata_terms_can_match_different_fields(search_environment):
    """All terms may match across separate metadata fields."""
    manager, search, fts = search_environment

    add_document(
        manager,
        102,
        title='Amazing Grace',
        theme='Evening Worship',
        category='Music'
    )

    results = search.search('amazing evening')

    assert len(results) == 1
    assert results[0].match_type == 'metadata'
    assert results[0].matched_fields == ('title', 'theme')


def test_metadata_search_does_not_use_slide_content(search_environment):
    """Slide content cannot satisfy missing metadata search terms."""
    manager, search, fts = search_environment

    add_document(
        manager,
        103,
        title='Morning Song',
        theme='Worship',
        slides=({'content': 'Amazing Grace'},)
    )

    results = search.search('morning amazing')

    assert results == []


def test_all_terms_must_match_the_same_slide(search_environment):
    """Terms split across different slides do not constitute a match."""
    manager, search, fts = search_environment

    add_document(
        manager,
        104,
        title='Morning Song',
        slides=(
            {'content': 'Amazing music'},
            {'content': 'Grace and mercy'}
        )
    )

    assert search.search('amazing grace') == []


def test_same_slide_matches_all_query_terms(search_environment):
    """A slide containing all query terms is returned."""
    manager, search, fts = search_environment

    add_document(
        manager,
        105,
        title='Morning Song',
        slides=(
            {'content': 'Amazing music'},
            {
                'label': 'Chorus',
                'verse_type': 'chorus',
                'content': 'Grace and amazing mercy'
            }
        )
    )

    results = search.search('amazing grace')

    assert len(results) == 1
    assert results[0].match_type == 'slide'
    assert len(results[0].matching_slides) == 1
    assert results[0].matching_slides[0].label == 'Chorus'


def test_metadata_and_slide_matches_are_merged(search_environment):
    """One document can expose metadata and slide matches together."""
    manager, search, fts = search_environment

    add_document(
        manager,
        106,
        title='Amazing Grace',
        slides=({'content': 'Amazing grace for everyone'},)
    )

    results = search.search('amazing grace')

    assert len(results) == 1
    assert results[0].match_type == 'title'
    assert len(results[0].matching_slides) == 1


def test_title_match_requires_all_terms(search_environment):
    """A partial title match cannot receive the highest ranking."""
    manager, search, fts = search_environment

    add_document(
        manager,
        107,
        title='Amazing Song',
        theme='Grace Worship'
    )

    results = search.search('amazing grace')

    assert len(results) == 1
    assert results[0].match_type == 'metadata'
    assert results[0].rank == 1


def test_results_are_ranked_deterministically(search_environment):
    """Title matches precede metadata and slide-only matches."""
    manager, search, fts = search_environment

    add_document(
        manager,
        108,
        title='Amazing Grace'
    )

    add_document(
        manager,
        109,
        title='Morning Song',
        theme='Amazing Grace'
    )

    add_document(
        manager,
        110,
        title='Evening Song',
        slides=({'content': 'Amazing Grace'},)
    )

    results = search.search('amazing grace')

    assert [result.source_custom_slide_id for result in results] == [
        108, 109, 110
    ]

    assert [result.rank for result in results] == [0, 1, 2]


def test_category_and_theme_filters(search_environment):
    """Category and theme filters are applied to search results."""
    manager, search, fts = search_environment

    add_document(
        manager, 111, 'Amazing Grace',
        category='Music', theme='Worship'
    )

    add_document(
        manager, 112, 'Amazing Grace',
        category='Scripture', theme='Evening'
    )

    assert len(search.search('amazing grace', category='music')) == 1

    assert len(search.search('amazing grace', theme='worship')) == 1

    assert len(search.search(
        'amazing grace',
        category='Music',
        theme='Evening'
    )) == 0


def test_unicode_normalization(search_environment):
    """Accented query and indexed text are matched consistently."""
    manager, search, fts = search_environment

    add_document(
        manager,
        113,
        title='Café Grâce',
        slides=({'content': 'La grâce est magnifique'},)
    )

    results = search.search('cafe grace')

    assert len(results) == 1
    assert results[0].match_type == 'title'


def test_like_fallback_matches_short_terms(search_environment):
    """Short search terms use LIKE instead of trigram FTS5."""
    manager, search, fts = search_environment

    add_document(
        manager,
        114,
        title='I Am Here'
    )

    search.fts_available = False

    results = search.search('am here')

    assert len(results) == 1
    assert results[0].match_type == 'title'


def test_like_escaping_treats_wildcards_literally(search_environment):
    """SQL LIKE wildcard characters are escaped before binding."""
    manager, search, fts = search_environment

    assert search._escape_like('50%_done\\') == '50\\%\\_done\\\\'


def test_pagination(search_environment):
    """Limit and offset operate on the deterministically ordered results."""
    manager, search, fts = search_environment

    for source_id, title in (
        (116, 'Amazing Alpha'),
        (117, 'Amazing Beta'),
        (118, 'Amazing Gamma')
    ):
        add_document(manager, source_id, title)

    first_page = search.search('amazing', limit=2)
    second_page = search.search('amazing', limit=2, offset=2)

    assert len(first_page) == 2
    assert len(second_page) == 1

    assert first_page[0].source_custom_slide_id == 116
    assert second_page[0].source_custom_slide_id == 118


@pytest.mark.parametrize('limit', [0, -1, 501])
def test_invalid_limit_is_rejected(search_environment, limit):
    """Limits outside the supported range are rejected."""
    manager, search, fts = search_environment

    with pytest.raises(ValueError):
        search.search('amazing', limit=limit)


def test_negative_offset_is_rejected(search_environment):
    """Negative pagination offsets are rejected."""
    manager, search, fts = search_environment

    with pytest.raises(ValueError):
        search.search('amazing', offset=-1)


def test_non_string_query_is_rejected(search_environment):
    """Search queries must be strings."""
    manager, search, fts = search_environment

    with pytest.raises(TypeError):
        search.search(None)

def test_search_handles_more_than_sqlite_variable_limit(search_environment):
    """Search retrieves large document and slide candidate sets in batches."""
    manager, search, fts = search_environment

    with manager.session.session_factory.begin() as session:
        documents = [
            TheTableDocument(
                source_custom_slide_id=10000 + index,
                title="Amazing Document {:04d}".format(index),
                theme_name="Worship",
                category="Music",
                reference="",
                credits="",
                normalized_search_text=normalize_text(
                    "Amazing Document {:04d} Worship Music".format(index)
                )
            )
            for index in range(1001)
        ]

        session.add_all(documents)
        session.flush()

        session.add_all([
            TheTableSlide(
                document_id=document.id,
                source_slide_number=0,
                label="",
                verse_type="",
                content="Amazing broad match",
                normalized_content=normalize_text("Amazing broad match")
            )
            for document in documents
        ])

    results = search.search("amazing", limit=50)

    assert len(results) == 50
    assert results[0].source_custom_slide_id == 10000
    assert results[-1].source_custom_slide_id == 10049
    assert all(result.matching_slides for result in results)


def test_search_does_not_access_persistent_database_after_hydration(
        search_environment):
    """Normal searches use only the hydrated virtual library."""
    manager, search, fts = search_environment

    add_document(
        manager,
        1201,
        'Amazing Grace'
    )

    # GIVEN: The virtual library has been hydrated.
    search.load_library()

    # WHEN: Persistent database access is made unavailable.
    def reject_persistent_access(*args, **kwargs):
        raise AssertionError(
            'Normal search attempted to access the persistent database'
        )

    search.session_factory = reject_persistent_access

    # THEN: Searching still succeeds using the in-memory library.
    results = search.search('amazing grace')

    assert len(results) == 1
    assert results[0].source_custom_slide_id == 1201


def test_refresh_document_updates_virtual_library(search_environment):
    """A committed persistent update is reflected in virtual searches."""
    manager, search, fts = search_environment

    document_id = add_document(
        manager,
        1202,
        'Original Grace',
        slides=({'content': 'Original slide content'},)
    )

    # GIVEN: The initial document has been loaded into memory.
    search.load_library()

    assert len(search.search('original grace')) == 1
    assert len(search.search('original slide')) == 1

    # WHEN: The persistent document and slide are updated.
    with manager.session.session_factory.begin() as session:
        document = session.get(TheTableDocument, document_id)

        document.title = 'Updated Worship'
        document.normalized_search_text = normalize_text(
            'Updated Worship Worship Music'
            ' New slide content'
        )

        slide = session.execute(
            delete(TheTableSlide).where(
                TheTableSlide.document_id == document_id
            )
        )

        session.add(
            TheTableSlide(
                document_id=document_id,
                source_slide_number=0,
                label='Updated',
                verse_type='chorus',
                content='New slide content',
                normalized_content=normalize_text(
                    'New slide content'
                )
            )
        )

    # Refresh only after the persistent transaction has committed.
    assert search.refresh_document(1202) is True

    # THEN: Searches reflect the updated document and slide.
    assert search.search('original grace') == []
    assert search.search('original slide') == []

    updated_results = search.search('updated worship')

    assert len(updated_results) == 1
    assert updated_results[0].title == 'Updated Worship'

    slide_results = search.search('new slide')

    assert len(slide_results) == 1
    assert slide_results[0].matching_slides[0].content == (
        'New slide content'
    )


def test_refresh_document_removes_deleted_virtual_document(
        search_environment):
    """A persistent deletion removes its virtual search document."""
    manager, search, fts = search_environment

    document_id = add_document(
        manager,
        1203,
        'Deleted Grace',
        slides=({'content': 'Deleted slide content'},)
    )

    # GIVEN: The document exists in the virtual library.
    search.load_library()

    assert len(search.search('deleted grace')) == 1
    assert len(search.search('deleted slide')) == 1

    # WHEN: The persistent document and its slides are deleted.
    with manager.session.session_factory.begin() as session:
        session.execute(
            delete(TheTableSlide).where(
                TheTableSlide.document_id == document_id
            )
        )

        document = session.get(TheTableDocument, document_id)
        session.delete(document)

    # Refresh after the persistent transaction commits.
    assert search.refresh_document(1203) is False

    # THEN: Neither metadata nor slide content remains searchable.
    assert search.search('deleted grace') == []
    assert search.search('deleted slide') == []
def test_fetch_matching_slides_preserves_grouping_order_and_ids(
        search_environment):
    """FTS slide retrieval preserves grouping, ordering and source IDs."""
    manager, search, fts = search_environment

    first_document_id = add_document(
        manager,
        1301,
        'First Document',
        slides=(
            {'content': 'Amazing Grace opening'},
            {'content': 'Amazing Grace closing'},
            {'content': 'Unrelated content'}
        )
    )

    second_document_id = add_document(
        manager,
        1302,
        'Second Document',
        slides=(
            {'content': 'Amazing Grace second document'},
        )
    )

    # GIVEN: The virtual library contains both documents.
    search.load_library()
    connection = search.virtual_library._connection

    document_rows = connection.execute(
        """
        SELECT id, source_custom_slide_id
        FROM thetable_virtual_document
        WHERE source_custom_slide_id IN (?, ?)
        ORDER BY source_custom_slide_id
        """,
        (1301, 1302)
    ).fetchall()

    assert len(document_rows) == 2

    virtual_ids = {
        source_id: virtual_id
        for virtual_id, source_id in document_rows
    }

    # WHEN: Matching slides are retrieved using FTS and a short instr term.
    matches = search._fetch_matching_slides(
        connection,
        [
            virtual_ids[1301],
            virtual_ids[1302]
        ],
        ('amazing', 'am')
    )

    # THEN: Both documents are grouped independently.
    assert set(matches) == {
        virtual_ids[1301],
        virtual_ids[1302]
    }

    first_matches = matches[virtual_ids[1301]]
    second_matches = matches[virtual_ids[1302]]

    assert len(first_matches) == 2
    assert len(second_matches) == 1

    # Source slide ordering remains deterministic.
    assert [
        slide.source_slide_number for slide in first_matches
    ] == [0, 1]

    assert [
        slide.source_slide_number for slide in second_matches
    ] == [0]

    # The Table slide IDs must not be confused with Custom slide numbers.
    assert all(
        slide.slide_id != slide.source_slide_number
        for slide in first_matches + second_matches
    )

    assert [slide.content for slide in first_matches] == [
        'Amazing Grace opening',
        'Amazing Grace closing'
    ]

    assert second_matches[0].content == (
        'Amazing Grace second document'
    )
def test_fetch_matching_slides_uses_instr_without_fts(search_environment):
    """Slide retrieval retains correct matching when FTS5 is unavailable."""
    manager, search, fts = search_environment

    add_document(
        manager,
        1303,
        'Fallback Document',
        slides=(
            {'content': 'Amazing Grace opening'},
            {'content': 'Amazing Grace closing'},
            {'content': 'Amazing unrelated content'}
        )
    )

    # GIVEN: The virtual library is hydrated, but FTS is unavailable.
    search.load_library()
    search.fts_available = False
    connection = search.virtual_library._connection

    document_id = connection.execute(
        """
        SELECT id
        FROM thetable_virtual_document
        WHERE source_custom_slide_id = ?
        """,
        (1303,)
    ).fetchone()[0]

    # WHEN: All query terms are matched using the instr fallback.
    matches = search._fetch_matching_slides(
        connection,
        [document_id],
        ('amazing', 'grace')
    )

    # THEN: Only slides containing both terms are returned.
    assert len(matches[document_id]) == 2
    assert [
        slide.source_slide_number for slide in matches[document_id]
    ] == [0, 1]
    assert [
        slide.content for slide in matches[document_id]
    ] == [
        'Amazing Grace opening',
        'Amazing Grace closing'
    ]

def test_list_documents_returns_all_hydrated_documents(search_environment):
    """The library listing returns every document without loading slide data."""
    manager, search, fts = search_environment

    add_document(manager, 301, 'Zebra Song')
    add_document(manager, 302, 'Amazing Grace')
    add_document(manager, 303, 'Morning Worship')

    with pytest.raises(RuntimeError, match='hydrated'):
        search.list_documents()

    hydration = search.load_library()
    results = search.list_documents()

    assert hydration['documents'] == 3
    assert len(results) == 3
    assert [result.title for result in results] == [
        'Amazing Grace',
        'Morning Worship',
        'Zebra Song'
    ]
    assert [result.source_custom_slide_id for result in results] == [
        302,
        303,
        301
    ]

    assert all(result.match_type == 'library' for result in results)
    assert all(result.matching_slides == () for result in results)
    assert all(result.matched_fields == () for result in results)

    # Listing must not trigger another hydration.
    original_hydrate = search.virtual_library.hydrate

    def reject_rehydration(*args, **kwargs):
        raise AssertionError('Listing unexpectedly triggered hydration.')

    search.virtual_library.hydrate = reject_rehydration
    try:
        assert len(search.list_documents()) == 3
    finally:
        search.virtual_library.hydrate = original_hydrate



def test_titles_mode_searches_only_document_titles(search_environment):
    """Titles mode excludes theme, other metadata, and slide-only matches."""
    from contrib.plugins.thetable.lib.search_mode import TheTableSearchMode

    manager, search, fts = search_environment

    add_document(
        manager, 1301, "Amazing Hymn",
        theme="Worship",
        slides=({"content": "Ordinary words"},)
    )
    add_document(
        manager, 1302, "Morning Hymn",
        theme="Amazing Theme",
        slides=({"content": "Ordinary words"},)
    )
    add_document(
        manager, 1303, "Morning Hymn",
        theme="Worship",
        slides=({"content": "Amazing slide"},)
    )

    results = search.search("amazing", mode=TheTableSearchMode.Titles)

    assert [result.source_custom_slide_id for result in results] == [1301]
    assert results[0].matched_fields == ("title",)
    assert results[0].matching_slides == ()


def test_themes_mode_searches_only_theme_metadata(search_environment):
    """Themes mode excludes title and slide-only matches."""
    from contrib.plugins.thetable.lib.search_mode import TheTableSearchMode

    manager, search, fts = search_environment

    add_document(
        manager, 1311, "Amazing Hymn",
        theme="Worship",
        slides=({"content": "Ordinary words"},)
    )
    add_document(
        manager, 1312, "Morning Hymn",
        theme="Amazing Theme",
        slides=({"content": "Ordinary words"},)
    )
    add_document(
        manager, 1313, "Morning Hymn",
        theme="Worship",
        slides=({"content": "Amazing slide"},)
    )

    results = search.search("amazing", mode=TheTableSearchMode.Themes)

    assert [result.source_custom_slide_id for result in results] == [1312]
    assert results[0].matched_fields == ("theme",)
    assert results[0].matching_slides == ()


def test_slides_mode_searches_only_slide_content(search_environment):
    """Slides mode excludes metadata-only matches and returns matching slides."""
    from contrib.plugins.thetable.lib.search_mode import TheTableSearchMode

    manager, search, fts = search_environment

    add_document(
        manager, 1321, "Amazing Hymn",
        theme="Worship",
        slides=({"content": "Ordinary words"},)
    )
    add_document(
        manager, 1322, "Morning Hymn",
        theme="Worship",
        slides=({"content": "Amazing Grace"},)
    )

    results = search.search("amazing grace", mode=TheTableSearchMode.Slides)

    assert [result.source_custom_slide_id for result in results] == [1322]
    assert results[0].matched_fields == ()
    assert len(results[0].matching_slides) == 1
    assert results[0].matching_slides[0].content == "Amazing Grace"


def test_default_search_mode_preserves_combined_search(search_environment):
    """Omitting a mode retains the existing metadata-and-slide behavior."""
    manager, search, fts = search_environment

    add_document(
        manager, 1331, "Amazing Hymn",
        theme="Worship",
        slides=({"content": "Ordinary words"},)
    )
    add_document(
        manager, 1332, "Morning Hymn",
        theme="Worship",
        slides=({"content": "Amazing Grace"},)
    )

    results = search.search("amazing")

    assert {
        result.source_custom_slide_id for result in results
    } == {1331, 1332}


def test_search_with_count_counts_all_matching_slide_stages(search_environment):
    """Slide counts cover all matches, not only the paginated documents."""
    from contrib.plugins.thetable.lib.search_mode import TheTableSearchMode

    manager, search, fts = search_environment

    add_document(
        manager, 1401, "Alpha Document",
        slides=(
            {"content": "Amazing Grace"},
            {"content": "Grace is sufficient"},
            {"content": "Ordinary words"},
        )
    )
    add_document(
        manager, 1402, "Beta Document",
        slides=(
            {"content": "Grace upon grace"},
            {"content": "Ordinary words"},
        )
    )

    results, document_count, slide_count = search.search_with_count(
        "grace",
        limit=1,
        offset=0,
        mode=TheTableSearchMode.Slides
    )

    assert len(results) == 1
    assert document_count == 2
    assert slide_count == 3
    assert len(results[0].matching_slides) == 2


def test_search_with_count_titles_mode_counts_documents_only(search_environment):
    """Titles mode counts matching documents and no slide stages."""
    from contrib.plugins.thetable.lib.search_mode import TheTableSearchMode

    manager, search, fts = search_environment

    add_document(
        manager, 1411, "Amazing Grace",
        slides=({"content": "Ordinary words"},)
    )
    add_document(
        manager, 1412, "Amazing Worship",
        slides=({"content": "Grace upon grace"},)
    )
    add_document(
        manager, 1413, "Morning Worship",
        slides=({"content": "Amazing Grace"},)
    )

    results, document_count, slide_count = search.search_with_count(
        "amazing",
        mode=TheTableSearchMode.Titles
    )

    assert len(results) == 2
    assert document_count == 2
    assert slide_count == 0


def test_search_with_count_empty_query_returns_zero_counts(search_environment):
    """An empty query returns no results and zero counts."""
    manager, search, fts = search_environment

    results, document_count, slide_count = search.search_with_count("   ")

    assert results == []
    assert document_count == 0
    assert slide_count == 0


def test_search_keeps_list_return_type(search_environment):
    """The existing search API remains compatible with list-based callers."""
    manager, search, fts = search_environment

    add_document(
        manager, 1421, "Amazing Grace",
        slides=({"content": "Grace upon grace"},)
    )

    results = search.search("grace")

    assert isinstance(results, list)
    assert len(results) == 1

