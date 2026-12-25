# -*- coding: utf-8 -*-
"""Read-only adapter for OpenLP Custom Slide records."""

from dataclasses import dataclass
import hashlib
import json

from sqlalchemy import select

from openlp.plugins.custom.lib.customxmlhandler import CustomXML
from openlp.plugins.custom.lib.db import CustomSlide


@dataclass(frozen=True)
class CustomSlideStage:
    """Extracted data for one presentation stage."""

    source_slide_number: int
    label: str
    verse_type: str
    content: str


@dataclass(frozen=True)
class CustomSlideDocument:
    """Extracted, persistence-independent Custom Slide document."""

    source_custom_slide_id: int
    title: str
    theme_name: str
    category: str
    reference: str
    credits: str
    slides: tuple


class CustomSlideSource:
    """
    Read Custom Slide records without modifying the source database.

    The adapter converts OpenLP ORM records and CustomXML into simple
    immutable data objects. It does not access or modify Custom's own
    search-index tables.
    """

    def __init__(
        self,
        source_manager,
        custom_slide_class=CustomSlide,
        xml_parser=CustomXML
    ):
        """
        Initialise the adapter.

        :param source_manager: OpenLP's existing Custom DBManager.
        :param custom_slide_class: Source ORM model, injectable for tests.
        :param xml_parser: Custom XML parser, injectable for tests.
        """
        if source_manager is None:
            raise ValueError('A Custom Slide source manager is required')

        self.source_manager = source_manager
        self.custom_slide_class = custom_slide_class
        self.xml_parser = xml_parser

    def get_document(self, custom_slide_id):
        """
        Fetch and extract one Custom Slide.

        :param int custom_slide_id: Source Custom Slide primary key.
        :return: Extracted document, or None if the source record is absent.
        """
        if not isinstance(custom_slide_id, int) or custom_slide_id <= 0:
            raise ValueError('custom_slide_id must be a positive integer')

        custom_slide = self.source_manager.get_object(
            self.custom_slide_class,
            custom_slide_id
        )

        if custom_slide is None:
            return None

        return self.extract_document(custom_slide)

    def get_all_documents(self):
        """
        Fetch and extract all Custom Slides in stable ID order.

        :return: A list of extracted documents.
        """
        custom_slides = self.source_manager.get_all_objects(
            self.custom_slide_class
        )

        return [
            self.extract_document(custom_slide)
            for custom_slide in sorted(
                custom_slides,
                key=lambda item: item.id
            )
        ]

    def fingerprint(self):
        """
        Calculate a stable fingerprint of the source Custom Slide records.

        Only source metadata and XML columns are selected. XML is not parsed,
        and no Custom search-index tables are accessed.
        """
        model = self.custom_slide_class
        available = {
            column.key: getattr(model, column.key)
            for column in model.__table__.columns
        }

        field_names = (
            'id',
            'title',
            'text',
            'theme_name',
            'category',
            'reference',
            'credits'
        )
        columns = [
            available[name]
            for name in field_names
            if name in available
        ]

        query = select(*columns).order_by(available['id'])
        rows = self.source_manager.session.execute(query).all()
        digest = hashlib.sha256()

        for row in rows:
            payload = json.dumps(
                tuple(row),
                ensure_ascii=False,
                separators=(',', ':')
            ).encode('utf-8')
            digest.update(len(payload).to_bytes(8, byteorder='big'))
            digest.update(payload)

        return digest.hexdigest()

    def extract_document(self, custom_slide):
        """
        Convert one source ORM record into independent document data.

        Slide positions are one-based and follow the order returned by
        CustomXML.get_verses().
        """
        if custom_slide is None or not getattr(custom_slide, 'id', None):
            raise ValueError('A persisted Custom Slide record is required')

        verses = self.xml_parser(custom_slide.text).get_verses()
        slides = []

        for slide_number, verse in enumerate(verses, start=1):
            if not isinstance(verse, (list, tuple)) or len(verse) != 2:
                raise ValueError(
                    f'Invalid Custom Slide XML stage at position {slide_number}'
                )

            attributes, content = verse

            if not callable(getattr(attributes, 'get', None)):
                raise ValueError(
                    f'Invalid attributes for Custom Slide stage {slide_number}'
                )

            label = attributes.get('label') or str(slide_number)
            verse_type = attributes.get('type') or ''

            slides.append(CustomSlideStage(
                source_slide_number=slide_number,
                label=str(label),
                verse_type=str(verse_type),
                content=str(content or '')
            ))

        return CustomSlideDocument(
            source_custom_slide_id=custom_slide.id,
            title=str(getattr(custom_slide, 'title', '') or ''),
            theme_name=str(getattr(custom_slide, 'theme_name', '') or ''),
            category=str(getattr(custom_slide, 'category', '') or ''),
            reference=str(getattr(custom_slide, 'reference', '') or ''),
            credits=str(getattr(custom_slide, 'credits', '') or ''),
            slides=tuple(slides)
        )
