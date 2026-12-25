# -*- coding: utf-8 -*-
"""Tests for the read-only Custom Slide source adapter."""

from types import SimpleNamespace

from lxml import etree
import pytest
from sqlalchemy import Column, Integer, Unicode, UnicodeText, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from contrib.plugins.thetable.lib.source import CustomSlideSource


class FakeCustomXML:
    """Deterministic stand-in for the OpenLP CustomXML parser."""

    def __init__(self, xml):
        self.xml = xml

    def get_verses(self):
        return [
            [{'label': 'Opening', 'type': 'verse'}, 'Café opening'],
            [{'type': 'chorus'}, 'Second stage'],
            [{}, 'Final stage']
        ]


class FakeSourceManager:
    """Provide source records through the DBManager read interface."""

    def __init__(self, records):
        self.records = records

    def get_object(self, model, record_id):
        return self.records.get(record_id)

    def get_all_objects(self, model):
        return list(self.records.values())


@pytest.fixture
def source_record():
    """Provide a representative source Custom Slide."""
    return SimpleNamespace(
        id=12,
        title='A Test Song',
        text='<custom/>',
        theme_name='Worship',
        category='Music',
        reference='John 3:16',
        credits='Test author'
    )


def test_extract_document_metadata_and_slides(source_record):
    """The adapter preserves source metadata and extracts ordered stages."""
    manager = FakeSourceManager({12: source_record})
    source = CustomSlideSource(
        manager,
        custom_slide_class=SimpleNamespace,
        xml_parser=FakeCustomXML
    )

    document = source.get_document(12)

    assert document.source_custom_slide_id == 12
    assert document.title == 'A Test Song'
    assert document.theme_name == 'Worship'
    assert document.category == 'Music'
    assert document.reference == 'John 3:16'
    assert document.credits == 'Test author'

    assert len(document.slides) == 3
    assert document.slides[0].source_slide_number == 1
    assert document.slides[0].label == 'Opening'
    assert document.slides[0].verse_type == 'verse'
    assert document.slides[0].content == 'Café opening'

    assert document.slides[1].source_slide_number == 2
    assert document.slides[1].label == '2'
    assert document.slides[1].verse_type == 'chorus'

    assert document.slides[2].source_slide_number == 3
    assert document.slides[2].label == '3'


def test_get_document_returns_none_for_missing_source_record():
    """A missing source record is represented by None."""
    source = CustomSlideSource(
        FakeSourceManager({}),
        custom_slide_class=SimpleNamespace,
        xml_parser=FakeCustomXML
    )

    assert source.get_document(42) is None


def test_get_document_rejects_invalid_source_ids():
    """Source lookups require a positive integer identifier."""
    source = CustomSlideSource(
        FakeSourceManager({}),
        custom_slide_class=SimpleNamespace,
        xml_parser=FakeCustomXML
    )

    for invalid_id in (0, -1, '12', None):
        with pytest.raises(ValueError):
            source.get_document(invalid_id)


def test_get_all_documents_returns_stable_id_order(source_record):
    """Full extraction is ordered by source primary key."""
    second_record = SimpleNamespace(
        id=4,
        title='Earlier ID',
        text='<custom/>',
        theme_name=None,
        category='',
        reference='',
        credits=None
    )
    manager = FakeSourceManager({
        source_record.id: source_record,
        second_record.id: second_record
    })
    source = CustomSlideSource(
        manager,
        custom_slide_class=SimpleNamespace,
        xml_parser=FakeCustomXML
    )

    documents = source.get_all_documents()

    assert [item.source_custom_slide_id for item in documents] == [4, 12]

def test_extract_document_accepts_lxml_attribute_mapping(source_record):
    """OpenLP 3.1.7 returns lxml attribute mappings, not dictionaries."""
    attributes = etree.Element(
        'verse',
        label='Opening',
        type='verse'
    ).attrib

    class LxmlXML:
        def __init__(self, xml):
            pass

        def get_verses(self):
            return [[attributes, 'Opening content']]

    source = CustomSlideSource(
        FakeSourceManager({12: source_record}),
        custom_slide_class=SimpleNamespace,
        xml_parser=LxmlXML
    )

    document = source.get_document(12)

    assert len(document.slides) == 1
    assert document.slides[0].label == 'Opening'
    assert document.slides[0].verse_type == 'verse'
    assert document.slides[0].content == 'Opening content'

def test_extract_document_rejects_invalid_parser_output(source_record):
    """Malformed parser output must not silently enter the search index."""

    class InvalidXML:
        def __init__(self, xml):
            pass

        def get_verses(self):
            return [['not-an-attribute-dictionary', 'Text']]

    source = CustomSlideSource(
        FakeSourceManager({12: source_record}),
        custom_slide_class=SimpleNamespace,
        xml_parser=InvalidXML
    )

    with pytest.raises(ValueError, match='Invalid attributes'):
        source.get_document(12)


FingerprintBase = declarative_base()


class FingerprintRecord(FingerprintBase):
    """Minimal SQLAlchemy model for testing source fingerprinting."""

    __tablename__ = 'fingerprint_record'

    id = Column(Integer, primary_key=True)
    title = Column(Unicode(255))
    text = Column(UnicodeText)
    theme_name = Column(Unicode(128))
    category = Column(Unicode(128))
    reference = Column(Unicode(255))
    credits = Column(UnicodeText)

class LegacyFingerprintRecord(FingerprintBase):
    """Runtime model without newer optional Custom Slide columns."""

    __tablename__ = 'legacy_fingerprint_record'

    id = Column(Integer, primary_key=True)
    title = Column(Unicode(255))
    text = Column(UnicodeText)
    theme_name = Column(Unicode(128))

def test_fingerprint_is_stable_and_detects_source_changes(tmp_path):
    """Fingerprinting is deterministic and detects changes to source data."""
    database_path = tmp_path / 'fingerprint_test.sqlite'
    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    FingerprintBase.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()

    try:
        session.add_all([
            FingerprintRecord(
                id=12,
                title='Second document',
                text='<custom><verse>Second</verse></custom>',
                theme_name='Worship',
                category='Music',
                reference='John 3:16',
                credits='Author B'
            ),
            FingerprintRecord(
                id=4,
                title='First document',
                text='<custom><verse>First</verse></custom>',
                theme_name='General',
                category='',
                reference='',
                credits=None
            )
        ])
        session.commit()

        source = CustomSlideSource(
            SimpleNamespace(session=session),
            custom_slide_class=FingerprintRecord
        )

        first_fingerprint = source.fingerprint()
        second_fingerprint = source.fingerprint()

        assert first_fingerprint == second_fingerprint
        assert len(first_fingerprint) == 64

        record = session.get(FingerprintRecord, 12)
        record.text = '<custom><verse>Changed content</verse></custom>'
        session.commit()

        changed_fingerprint = source.fingerprint()

        assert changed_fingerprint != first_fingerprint
    finally:
        session.close()
        engine.dispose()

def test_fingerprint_supports_models_without_optional_columns(tmp_path):
    """Fingerprinting works when runtime models omit optional columns."""
    database_path = tmp_path / 'legacy_fingerprint_test.sqlite'
    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    LegacyFingerprintRecord.__table__.create(engine)
    session = sessionmaker(bind=engine)()

    try:
        session.add(
            LegacyFingerprintRecord(
                id=12,
                title='Legacy document',
                text='<custom><verse>Content</verse></custom>',
                theme_name='General'
            )
        )
        session.commit()

        source = CustomSlideSource(
            SimpleNamespace(session=session),
            custom_slide_class=LegacyFingerprintRecord
        )

        first = source.fingerprint()
        second = source.fingerprint()

        assert first == second
        assert len(first) == 64
    finally:
        session.close()
        engine.dispose()

def test_extract_document_handles_missing_optional_metadata():
    """Missing optional Custom Slide metadata must not prevent extraction."""

    class MinimalCustomSlide:
        id = 12
        title = 'Minimal document'
        text = '<custom><verse>Opening content</verse></custom>'
        theme_name = 'Worship'

    source = CustomSlideSource(
        SimpleNamespace(),
        custom_slide_class=MinimalCustomSlide,
        xml_parser=FakeCustomXML
    )

    document = source.extract_document(MinimalCustomSlide())

    assert document.title == 'Minimal document'
    assert document.theme_name == 'Worship'
    assert document.category == ''
    assert document.reference == ''
    assert document.credits == ''
    assert len(document.slides) == 3
