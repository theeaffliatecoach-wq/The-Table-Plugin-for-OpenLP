
# -*- coding: utf-8 -*-
"""Independent metadata and slide search engine for The Table."""

from dataclasses import dataclass

from contrib.plugins.thetable.lib.search_mode import TheTableSearchMode
from typing import Optional, Tuple

from contrib.plugins.thetable.lib.normalization import normalize_text
from contrib.plugins.thetable.lib.virtual_library import (
    TheTableVirtualLibrary
)


@dataclass(frozen=True)
class TheTableSlideMatch:
    """A presentation slide matching a search query."""

    slide_id: int
    source_slide_number: int
    label: str
    verse_type: str
    content: str


@dataclass(frozen=True)
class TheTableSearchResult:
    """An indexed document returned by The Table search."""

    document_id: int
    source_custom_slide_id: int
    title: str
    theme_name: Optional[str]
    category: str
    reference: str
    credits: Optional[str]
    match_type: str
    matched_fields: Tuple[str, ...]
    matching_slides: Tuple[TheTableSlideMatch, ...]
    rank: int


class TheTableSearch:
    """
    Search the in-memory virtual library of indexed Custom Slides.

    Candidate matching, ranking, filtering, sorting and pagination happen
    inside SQLite. Python constructs result objects only for the requested
    page.

    Metadata terms may match different metadata fields. Slide terms must
    all match within the same slide.
    """

    MAX_LIMIT = 500

    METADATA_FIELDS = (
        ('title', 'normalized_title'),
        ('theme', 'normalized_theme'),
        ('category', 'normalized_category'),
        ('reference', 'normalized_reference'),
        ('credits', 'normalized_credits')
    )

    def __init__(self, db_manager, fts=None):
        """Initialize the search service and its private virtual library."""
        if db_manager is None or db_manager.session is None:
            raise ValueError(
                'A valid The Table database manager is required'
            )

        session_factory = getattr(
            db_manager.session,
            'session_factory',
            None
        )

        if session_factory is None:
            raise ValueError(
                'The Table database manager must expose a session factory'
            )

        self.db_manager = db_manager
        self.session_factory = session_factory

        # Retained for compatibility with existing callers.
        # Normal searches use only the virtual library.
        self.fts = fts

        self.virtual_library = TheTableVirtualLibrary()
        self.fts_available = self.virtual_library.fts_available

    @staticmethod
    def _escape_like(value):
        """Escape SQL LIKE wildcard characters in a literal query term."""
        return (
            value
            .replace('\\', '\\\\')
            .replace('%', '\\%')
            .replace('_', '\\_')
        )

    @staticmethod
    def _tokenize(query):
        """Normalize and split a query into distinct searchable terms."""
        normalized = normalize_text(query)
        return tuple(dict.fromkeys(normalized.split()))

    @staticmethod
    def _contains_all(normalized_text, terms):
        """Check whether normalized text contains every query term."""
        return bool(terms) and all(
            term in (normalized_text or '')
            for term in terms
        )

    @classmethod
    def _metadata_matches(cls, document, terms):
        """
        Return metadata fields containing at least one query term.

        This helper is retained for compatibility with existing callers.
        """
        matched_fields = []

        for field_name, column_name in cls.METADATA_FIELDS:
            value = document.get(column_name, '') or ''

            if any(term in value for term in terms):
                matched_fields.append(field_name)

        return tuple(matched_fields)

    def load_library(self):
        """Hydrate the virtual library from the persistent index."""
        result = self.virtual_library.hydrate(self.session_factory)
        self.fts_available = self.virtual_library.fts_available
        return result

    def list_documents(self):
        """Return every document in the hydrated in-memory library."""
        documents = self.virtual_library.list_documents()

        return [
            TheTableSearchResult(
                document_id=document[0],
                source_custom_slide_id=document[1],
                title=document[2],
                theme_name=document[3],
                category=document[4],
                reference=document[5],
                credits=document[6],
                match_type='library',
                matched_fields=(),
                matching_slides=(),
                rank=0
            )
            for document in documents
        ]

    def refresh_document(self, source_custom_slide_id):
        """Refresh one document after its persistent transaction commits."""
        result = self.virtual_library.refresh_document(
            self.session_factory,
            source_custom_slide_id
        )
        self.fts_available = self.virtual_library.fts_available
        return result

    def close(self):
        """Release the in-memory search library."""
        self.virtual_library.close()

    @staticmethod
    def _build_slide_conditions(terms, use_fts):
        """
        Build predicates requiring all terms to match one slide.

        FTS5 trigram LIKE is used for terms of at least three characters.
        Short terms use instr() because trigram indexing cannot accelerate
        them. When FTS5 is unavailable, all terms use instr().
        """
        conditions = []
        parameters = []

        for term in terms:
            if use_fts and len(term) >= 3:
                conditions.append(
                    'f.normalized_content LIKE ?'
                )
                parameters.append('%{}%'.format(term))
            elif use_fts:
                conditions.append(
                    'instr(f.normalized_content, ?) > 0'
                )
                parameters.append(term)
            else:
                conditions.append(
                    'instr(s.normalized_content, ?) > 0'
                )
                parameters.append(term)

        return ' AND '.join(conditions), parameters

    @staticmethod
    def _build_metadata_conditions(terms):
        """Build predicates requiring all terms in combined metadata."""
        return (
            ' AND '.join(
                'instr(d.normalized_metadata_text, ?) > 0'
                for _ in terms
            ),
            list(terms)
        )

    @staticmethod
    def _build_title_condition(terms):
        """Build predicates requiring all terms in the document title."""
        return (
            ' AND '.join(
                'instr(d.normalized_title, ?) > 0'
                for _ in terms
            ),
            list(terms)
        )

    def _fetch_matching_documents(
        self,
        connection,
        terms,
        category,
        theme,
        limit,
        offset,
        mode=None
    ):
        """
        Select one ordered page of documents for the requested search mode.

        Combined mode preserves the original metadata-plus-slide behavior.
        Titles, Themes and Slides use exclusive candidate sources.
        """
        title_condition, title_parameters = (
            self._build_title_condition(terms)
        )

        if mode == TheTableSearchMode.Titles:
            metadata_condition = title_condition
            metadata_parameters = list(title_parameters)
            candidate_source = 'SELECT id FROM metadata_matches'
            rank_expression = '0'
            match_type_expression = "'title'"
            include_slides = False
        elif mode == TheTableSearchMode.Themes:
            metadata_condition = ' AND '.join(
                'instr(d.normalized_theme, ?) > 0'
                for _ in terms
            )
            metadata_parameters = list(terms)
            candidate_source = 'SELECT id FROM metadata_matches'
            rank_expression = '0'
            match_type_expression = "'theme'"
            include_slides = False
        elif mode == TheTableSearchMode.Slides:
            metadata_condition = '0'
            metadata_parameters = []
            candidate_source = 'SELECT document_id AS id FROM slide_matches'
            rank_expression = '2'
            match_type_expression = "'slide'"
            include_slides = True
        else:
            metadata_condition, metadata_parameters = (
                self._build_metadata_conditions(terms)
            )
            candidate_source = """
                SELECT id FROM metadata_matches
                UNION
                SELECT document_id FROM slide_matches
            """
            rank_expression = """
                CASE
                    WHEN ({title_condition}) THEN 0
                    WHEN mm.id IS NOT NULL THEN 1
                    ELSE 2
                END
            """.format(title_condition=title_condition)
            match_type_expression = """
                CASE
                    WHEN ({title_condition}) THEN 'title'
                    WHEN mm.id IS NOT NULL
                         AND sm.document_id IS NOT NULL
                        THEN 'metadata_and_slide'
                    WHEN mm.id IS NOT NULL
                        THEN 'metadata'
                    ELSE 'slide'
                END
            """.format(title_condition=title_condition)
            include_slides = True

        use_fts = (
            include_slides
            and self.fts_available
            and any(len(term) >= 3 for term in terms)
        )

        if include_slides:
            slide_condition, slide_parameters = (
                self._build_slide_conditions(terms, use_fts)
            )

            if use_fts:
                slide_from = """
                    FROM thetable_virtual_slide_fts AS f
                    JOIN thetable_virtual_slide_document_map AS m
                        ON m.slide_id = f.rowid
                """
                slide_document_column = 'm.document_id'
            else:
                slide_from = """
                    FROM thetable_virtual_slide AS s
                """
                slide_document_column = 's.document_id'
        else:
            slide_condition = '0'
            slide_parameters = []
            slide_from = 'FROM thetable_virtual_slide AS s'
            slide_document_column = 's.document_id'

        sql = """
            WITH metadata_matches AS (
                SELECT d.id
                FROM thetable_virtual_document AS d
                WHERE {metadata_condition}
            ),
            slide_matches AS (
                SELECT DISTINCT {slide_document_column} AS document_id
                {slide_from}
                WHERE {slide_condition}
            ),
            candidate_matches AS (
                {candidate_source}
            )
            SELECT
                d.id,
                d.source_custom_slide_id,
                d.title,
                d.theme_name,
                d.category,
                d.reference,
                d.credits,
                d.normalized_title,
                d.normalized_theme,
                d.normalized_category,
                d.normalized_reference,
                d.normalized_credits,
                {rank_expression} AS rank,
                {match_type_expression} AS match_type
            FROM candidate_matches AS cm
            JOIN thetable_virtual_document AS d
                ON d.id = cm.id
            LEFT JOIN metadata_matches AS mm
                ON mm.id = d.id
            LEFT JOIN slide_matches AS sm
                ON sm.document_id = d.id
            WHERE 1 = 1
                {category_condition}
                {theme_condition}
            ORDER BY
                rank ASC,
                d.normalized_title ASC,
                d.source_custom_slide_id ASC
            LIMIT ?
            OFFSET ?
        """.format(
            metadata_condition=metadata_condition,
            slide_document_column=slide_document_column,
            slide_from=slide_from,
            slide_condition=slide_condition,
            candidate_source=candidate_source,
            rank_expression=rank_expression,
            match_type_expression=match_type_expression,
            category_condition=(
                'AND d.normalized_category = ?'
                if category is not None else ''
            ),
            theme_condition=(
                'AND d.normalized_theme = ?'
                if theme is not None else ''
            )
        )

        parameters = metadata_parameters + slide_parameters

        if mode is None:
            parameters.extend(title_parameters)
            parameters.extend(title_parameters)

        if category is not None:
            parameters.append(category)

        if theme is not None:
            parameters.append(theme)

        parameters.extend((limit, offset))

        return connection.execute(sql, parameters).fetchall()

    def _fetch_matching_slides(
        self,
        connection,
        document_ids,
        terms
    ):
        """
        Retrieve matching slide details for the selected document page only.
        """
        if not document_ids:
            return {}

        use_fts = (
            self.fts_available
            and any(len(term) >= 3 for term in terms)
        )

        condition, parameters = self._build_slide_conditions(
            terms,
            use_fts
        )

        placeholders = ', '.join('?' for _ in document_ids)

        if use_fts:
            slide_from = """
                FROM thetable_virtual_slide_fts AS f
                CROSS JOIN thetable_virtual_slide AS s
            """
            join_condition = "f.rowid = s.id AND"
        else:
            slide_from = """
                FROM thetable_virtual_slide AS s
            """
            join_condition = ""

        sql = """
            SELECT
                s.id,
                s.document_id,
                s.source_slide_number,
                s.label,
                s.verse_type,
                s.content

            {slide_from}

            WHERE {join_condition}
                s.document_id IN ({placeholders})
                AND {condition}

            ORDER BY
                s.document_id,
                s.source_slide_number
        """.format(
            slide_from=slide_from,
            join_condition=join_condition,
            placeholders=placeholders,
            condition=condition
        )

        rows = connection.execute(
            sql,
            tuple(document_ids) + tuple(parameters)
        ).fetchall()

        matching_slides = {}

        for row in rows:
            slide = TheTableSlideMatch(
                slide_id=row[0],
                source_slide_number=row[2],
                label=row[3],
                verse_type=row[4],
                content=row[5]
            )

            matching_slides.setdefault(row[1], []).append(slide)

        return {
            document_id: tuple(slides)
            for document_id, slides in matching_slides.items()
        }
    @classmethod
    def _get_matched_fields(cls, document, terms):
        """Determine which metadata fields contain query terms."""
        matched_fields = []

        for field_name, column_name in cls.METADATA_FIELDS:
            value = document[column_name] or ''

            if any(term in value for term in terms):
                matched_fields.append(field_name)

        return tuple(matched_fields)

    def _fetch_matching_counts(
        self,
        connection,
        terms,
        category,
        theme,
        mode=None
    ):
        """Count matching documents and source stages without pagination."""
        if mode == TheTableSearchMode.Titles:
            metadata_condition, metadata_parameters = (
                self._build_title_condition(terms)
            )
            candidate_source = "SELECT id FROM metadata_matches"
            include_slides = False
        elif mode == TheTableSearchMode.Themes:
            metadata_condition = " AND ".join(
                "instr(d.normalized_theme, ?) > 0"
                for _ in terms
            )
            metadata_parameters = list(terms)
            candidate_source = "SELECT id FROM metadata_matches"
            include_slides = False
        elif mode == TheTableSearchMode.Slides:
            metadata_condition = "0"
            metadata_parameters = []
            candidate_source = (
                "SELECT document_id AS id FROM slide_matches"
            )
            include_slides = True
        else:
            metadata_condition, metadata_parameters = (
                self._build_metadata_conditions(terms)
            )
            candidate_source = """
                SELECT id FROM metadata_matches
                UNION
                SELECT document_id FROM slide_matches
            """
            include_slides = True

        use_fts = (
            include_slides
            and self.fts_available
            and any(len(term) >= 3 for term in terms)
        )

        if use_fts:
            slide_source = """
                FROM thetable_virtual_slide_fts AS f
                JOIN thetable_virtual_slide_document_map AS m
                    ON m.slide_id = f.rowid
            """
        else:
            slide_source = """
                FROM thetable_virtual_slide AS s
            """

        if include_slides:
            slide_condition, slide_parameters = (
                self._build_slide_conditions(terms, use_fts)
            )
            slide_document_column = (
                "m.document_id" if use_fts else "s.document_id"
            )
            slide_id_column = "f.rowid" if use_fts else "s.id"
        else:
            slide_condition = "0"
            slide_parameters = []
            slide_document_column = "s.document_id"
            slide_id_column = "s.id"

        sql = """
            WITH metadata_matches AS (
                SELECT d.id
                FROM thetable_virtual_document AS d
                WHERE {metadata_condition}
            ),
            matching_slide_rows AS (
                SELECT
                    {slide_id_column} AS slide_id,
                    {slide_document_column} AS document_id
                {slide_source}
                WHERE {slide_condition}
            ),
            slide_matches AS (
                SELECT DISTINCT document_id
                FROM matching_slide_rows
            ),
            candidate_matches AS (
                {candidate_source}
            ),
            filtered_documents AS (
                SELECT d.id
                FROM candidate_matches AS cm
                JOIN thetable_virtual_document AS d
                    ON d.id = cm.id
                WHERE 1 = 1
                    {category_condition}
                    {theme_condition}
            )
            SELECT
                (
                    SELECT COUNT(*)
                    FROM filtered_documents
                ),
                (
                    SELECT COUNT(*)
                    FROM matching_slide_rows AS ms
                    JOIN filtered_documents AS fd
                        ON fd.id = ms.document_id
                )
        """.format(
            metadata_condition=metadata_condition,
            slide_id_column=slide_id_column,
            slide_document_column=slide_document_column,
            slide_source=slide_source,
            slide_condition=slide_condition,
            candidate_source=candidate_source,
            category_condition=(
                "AND d.normalized_category = ?"
                if category is not None else ""
            ),
            theme_condition=(
                "AND d.normalized_theme = ?"
                if theme is not None else ""
            )
        )

        parameters = metadata_parameters + slide_parameters
        if category is not None:
            parameters.append(category)
        if theme is not None:
            parameters.append(theme)

        row = connection.execute(sql, parameters).fetchone()
        return row[0], row[1]

    def search(
        self,
        query,
        category=None,
        theme=None,
        limit=50,
        offset=0,
        mode=None
    ):
        """Preserve the list-returning search API."""
        results, _, _ = self.search_with_count(
            query,
            category=category,
            theme=theme,
            limit=limit,
            offset=offset,
            mode=mode
        )
        return results

    def search_with_count(
        self,
        query,
        category=None,
        theme=None,
        limit=50,
        offset=0,
        mode=None
    ):
        """Search the in-memory library and return one result page."""
        if not isinstance(query, str):
            raise TypeError('query must be a string')

        if not isinstance(limit, int) or isinstance(limit, bool):
            raise TypeError('limit must be an integer')

        if not 1 <= limit <= self.MAX_LIMIT:
            raise ValueError(
                'limit must be between 1 and {}'.format(self.MAX_LIMIT)
            )

        if not isinstance(offset, int) or isinstance(offset, bool):
            raise TypeError('offset must be an integer')

        if offset < 0:
            raise ValueError('offset cannot be negative')

        if category is not None and not isinstance(category, str):
            raise TypeError('category must be a string or None')

        if theme is not None and not isinstance(theme, str):
            raise TypeError('theme must be a string or None')

        if mode is not None:
            if isinstance(mode, bool) or not isinstance(mode, int):
                raise TypeError('mode must be a TheTableSearchMode value or None')
            if mode not in (
                TheTableSearchMode.Titles,
                TheTableSearchMode.Themes,
                TheTableSearchMode.Slides
            ):
                raise ValueError('Unsupported search mode')

        terms = self._tokenize(query)

        if not terms:
            return [], 0, 0

        if not self.virtual_library.is_ready:
            self.load_library()

        normalized_category = (
            normalize_text(category)
            if category else None
        )

        normalized_theme = (
            normalize_text(theme)
            if theme else None
        )

        library = self.virtual_library

        with library._lock:
            if (
                not library.is_ready
                or library._connection is None
            ):
                raise RuntimeError(
                    'The virtual search library is not ready.'
                )

            connection = library._connection

            document_count, slide_count = self._fetch_matching_counts(
                connection,
                terms,
                normalized_category,
                normalized_theme,
                mode=mode
            )

            # First select only the requested document page.
            documents = self._fetch_matching_documents(
                connection,
                terms,
                normalized_category,
                normalized_theme,
                limit,
                offset,
                mode=mode
            )

            if not documents:
                return [], document_count, slide_count

            document_ids = [document[0] for document in documents]

            # Then retrieve slide details only for documents on that page.
            matching_slides = (
                self._fetch_matching_slides(
                    connection,
                    document_ids,
                    terms
                )
                if mode in (None, TheTableSearchMode.Slides)
                else {}
            )

            results = []

            for document in documents:
                document_data = {
                    'normalized_title': document[7],
                    'normalized_theme': document[8],
                    'normalized_category': document[9],
                    'normalized_reference': document[10],
                    'normalized_credits': document[11]
                }

                results.append(
                    TheTableSearchResult(
                        document_id=document[0],
                        source_custom_slide_id=document[1],
                        title=document[2],
                        theme_name=document[3],
                        category=document[4],
                        reference=document[5],
                        credits=document[6],
                        match_type=document[13],
                        matched_fields=(
                            self._get_matched_fields(document_data, terms)
                            if mode is None
                            else (
                                ('title',)
                                if mode == TheTableSearchMode.Titles
                                else (
                                    ('theme',)
                                    if mode == TheTableSearchMode.Themes
                                    else ()
                                )
                            )
                        ),
                        matching_slides=matching_slides.get(
                            document[0],
                            ()
                        ),
                        rank=document[12]
                    )
                )

            return results, document_count, slide_count
