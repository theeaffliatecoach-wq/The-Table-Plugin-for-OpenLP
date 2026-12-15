# -*- coding: utf-8 -*-
"""Independent Custom Slide document indexing service for The Table."""

from datetime import datetime, timezone

from sqlalchemy import delete, select

from contrib.plugins.thetable.lib.db import (
    TheTableDocument,
    TheTableIndexState,
    TheTableSlide
)
from contrib.plugins.thetable.lib.normalization import normalize_text


class TheTableIndexer:
    """
    Maintain The Table's independent representation of Custom Slides.

    The source adapter is read-only. All writes are confined to the
    database manager supplied to this indexer.
    """

    def __init__(self, db_manager, source):
        """
        Initialise the indexer.

        :param db_manager: The Table's independent DBManager.
        :param source: A CustomSlideSource-compatible adapter.
        """
        if db_manager is None or db_manager.session is None:
            raise ValueError('A valid The Table database manager is required')

        if source is None:
            raise ValueError('A Custom Slide source adapter is required')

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
        self.source = source

    def _get_source_fingerprint(self):
        """Return the current source fingerprint when supported."""
        fingerprint_method = getattr(self.source, 'fingerprint', None)
        if not callable(fingerprint_method):
            return None
        return fingerprint_method()

    def is_index_current(self):
        """Check whether a complete index represents the current source."""
        fingerprint = self._get_source_fingerprint()
        if not fingerprint:
            return False

        with self.session_factory() as session:
            state = session.get(TheTableIndexState, 1)
            return bool(
                state is not None
                and state.is_complete
                and state.schema_version == 1
                and state.source_fingerprint == fingerprint
            )

    @staticmethod
    def _normalise_document_text(document):
        """Build the combined searchable text for document metadata/slides."""
        parts = [
            document.title,
            document.theme_name,
            document.category,
            document.reference,
            document.credits
        ]

        for slide in document.slides:
            parts.extend([
                slide.label,
                slide.verse_type,
                slide.content
            ])

        return normalize_text(' '.join(
            str(part) for part in parts if part
        ))

    @staticmethod
    def _get_or_create_index_state(session):
        """Return the singleton index-state row, creating it if necessary."""
        state = session.get(TheTableIndexState, 1)

        if state is None:
            state = TheTableIndexState(
                id=1,
                schema_version=1,
                index_version=0,
                fts_version=0,
                is_complete=False
            )
            session.add(state)
            session.flush()

        return state

    @classmethod
    def _upsert_document(cls, session, document):
        """Insert or replace one document and all its indexed slides."""
        existing = session.execute(
            select(TheTableDocument).where(
                TheTableDocument.source_custom_slide_id
                == document.source_custom_slide_id
            )
        ).scalar_one_or_none()

        if existing is None:
            existing = TheTableDocument(
                source_custom_slide_id=document.source_custom_slide_id,
                title=document.title
            )
            session.add(existing)

        existing.title = document.title
        existing.theme_name = document.theme_name or None
        existing.category = document.category or ''
        existing.reference = document.reference or ''
        existing.credits = document.credits or None
        existing.normalized_search_text = (
            cls._normalise_document_text(document)
        )

        # Flush to obtain the document primary key before inserting slides.
        session.flush()

        session.execute(
            delete(TheTableSlide).where(
                TheTableSlide.document_id == existing.id
            )
        )

        session.add_all([
            TheTableSlide(
                document_id=existing.id,
                source_slide_number=slide.source_slide_number,
                label=slide.label,
                verse_type=slide.verse_type,
                content=slide.content,
                normalized_content=normalize_text(slide.content)
            )
            for slide in document.slides
        ])

        session.flush()

    def index_custom_slide(self, custom_slide_id):
        """
        Insert or refresh one source Custom Slide.

        If the source record no longer exists, its indexed representation
        is removed. The return value indicates whether a document existed.
        """
        document = self.source.get_document(custom_slide_id)

        if document is None:
            return self.delete_custom_slide(custom_slide_id)

        fingerprint = self._get_source_fingerprint()

        with self.session_factory.begin() as session:
            self._upsert_document(session, document)
            state = self._get_or_create_index_state(session)
            state.index_version += 1
            state.source_fingerprint = fingerprint

        return True

    def delete_custom_slide(self, custom_slide_id):
        """
        Remove one source document from the independent index.

        Dependent slide rows are removed through the database foreign key.
        """
        if not isinstance(custom_slide_id, int) or custom_slide_id <= 0:
            raise ValueError('custom_slide_id must be a positive integer')

        fingerprint = self._get_source_fingerprint()
        deleted = False

        with self.session_factory.begin() as session:
            document = session.execute(
                select(TheTableDocument).where(
                    TheTableDocument.source_custom_slide_id
                    == custom_slide_id
                )
            ).scalar_one_or_none()

            state = self._get_or_create_index_state(session)
            state.source_fingerprint = fingerprint

            if document is not None:
                session.delete(document)
                state.index_version += 1
                deleted = True

        return deleted

    def full_sync(self):
        """
        Reconcile the independent index against all source Custom Slides.

        All document upserts, stale-record removal, and completion-state
        changes occur in one Table-database transaction.

        :return: Counts of indexed and deleted documents.
        :raises: Source, parsing, or database exceptions after rollback.
        """
        fingerprint_before = self._get_source_fingerprint()
        documents = self.source.get_all_documents()
        fingerprint_after = self._get_source_fingerprint()

        if fingerprint_before != fingerprint_after:
            raise RuntimeError(
                'Custom Slides changed during The Table full reconciliation'
            )

        source_fingerprint = fingerprint_after

        source_ids = {
            document.source_custom_slide_id
            for document in documents
        }

        deleted_count = 0

        with self.session_factory.begin() as session:
            for document in documents:
                self._upsert_document(session, document)

            indexed_ids = set(session.execute(
                select(TheTableDocument.source_custom_slide_id)
            ).scalars().all())

            stale_ids = indexed_ids - source_ids

            if stale_ids:
                stale_documents = session.execute(
                    select(TheTableDocument).where(
                        TheTableDocument.source_custom_slide_id.in_(stale_ids)
                    )
                ).scalars().all()

                deleted_count = len(stale_documents)

                for stale_document in stale_documents:
                    session.delete(stale_document)

            state = self._get_or_create_index_state(session)
            state.index_version += 1
            state.is_complete = True
            state.source_fingerprint = source_fingerprint
            state.last_full_sync_at = (
                datetime.now(timezone.utc).replace(tzinfo=None)
            )

        return {
            'indexed': len(documents),
            'deleted': deleted_count
        }
