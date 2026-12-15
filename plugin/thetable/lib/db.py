# -*- coding: utf-8 -*-
"""Independent database schema for The Table."""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Unicode,
    UnicodeText,
    UniqueConstraint,
    create_engine,
    event
)
from sqlalchemy import inspect
from sqlalchemy.orm import declarative_base, scoped_session, sessionmaker


Base = declarative_base()


class TheTableDocument(Base):
    """An independently indexed representation of an OpenLP Custom Slide."""

    __tablename__ = 'thetable_document'

    id = Column(Integer, primary_key=True)
    source_custom_slide_id = Column(Integer, nullable=False, unique=True)
    title = Column(Unicode(255), nullable=False)
    theme_name = Column(Unicode(128))
    category = Column(Unicode(128), nullable=False, default='')
    reference = Column(Unicode(255), nullable=False, default='')
    credits = Column(UnicodeText)
    normalized_search_text = Column(UnicodeText, nullable=False, default='')


class TheTableSlide(Base):
    """One searchable presentation stage belonging to a document."""

    __tablename__ = 'thetable_slide'

    id = Column(Integer, primary_key=True)
    document_id = Column(
        Integer,
        ForeignKey('thetable_document.id', ondelete='CASCADE'),
        nullable=False
    )
    source_slide_number = Column(Integer, nullable=False)
    label = Column(Unicode(128), nullable=False, default='')
    verse_type = Column(Unicode(64), nullable=False, default='')
    content = Column(UnicodeText, nullable=False)
    normalized_content = Column(UnicodeText, nullable=False, default='')

    __table_args__ = (
        Index('ix_thetable_slide_document_id', 'document_id'),
        UniqueConstraint(
            'document_id',
            'source_slide_number',
            name='uq_thetable_slide_document_position'
        ),
        CheckConstraint(
            'source_slide_number >= 0',
            name='ck_thetable_slide_number_nonnegative'
        ),
    )


class TheTableIndexState(Base):
    """Tracks schema, logical index, and FTS5 synchronization state."""

    __tablename__ = 'thetable_index_state'

    id = Column(Integer, primary_key=True)
    schema_version = Column(Integer, nullable=False, default=1)
    index_version = Column(Integer, nullable=False, default=0)
    fts_version = Column(Integer, nullable=False, default=0)
    is_complete = Column(Boolean, nullable=False, default=False)
    last_full_sync_at = Column(DateTime, nullable=True)
    source_fingerprint = Column(Unicode(64), nullable=True)

    __table_args__ = (
        CheckConstraint('id = 1', name='ck_thetable_index_state_singleton'),
        CheckConstraint(
            'schema_version >= 1',
            name='ck_thetable_schema_version_positive'
        ),
        CheckConstraint(
            'index_version >= 0',
            name='ck_thetable_index_version_nonnegative'
        ),
        CheckConstraint(
            'fts_version >= 0',
            name='ck_thetable_fts_version_nonnegative'
        ),
    )


def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
    """Enable SQLite foreign-key enforcement on each DB-API connection."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute('PRAGMA foreign_keys=ON')
    finally:
        cursor.close()


def init_schema(url):
    """
    Initialise The Table's independent database schema.

    FTS5 virtual tables are deliberately managed by a later stage.
    """
    engine = create_engine(url)

    if engine.dialect.name == 'sqlite':
        event.listen(engine, 'connect', _enable_sqlite_foreign_keys)

    Base.metadata.create_all(bind=engine, checkfirst=True)

    # create_all() does not add columns to existing tables. Apply this
    # additive migration without rebuilding or replacing existing data.
    if engine.dialect.name == 'sqlite':
        with engine.begin() as connection:
            columns = {
                column['name']
                for column in inspect(connection).get_columns(
                    'thetable_index_state'
                )
            }
            if 'source_fingerprint' not in columns:
                connection.exec_driver_sql(
                    'ALTER TABLE thetable_index_state '
                    'ADD COLUMN source_fingerprint VARCHAR(64)'
                )

    session_factory = sessionmaker(bind=engine)
    return scoped_session(session_factory)
