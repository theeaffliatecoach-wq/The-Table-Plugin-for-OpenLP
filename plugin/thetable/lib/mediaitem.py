# -*- coding: utf-8 -*-
"""Native OpenLP media-manager interface for The Table."""

import json
import logging
from pathlib import Path
import time
import unicodedata


from contrib.plugins.thetable.lib.search_mode import TheTableSearchMode
from openlp.core.common.i18n import UiStrings, translate
from openlp.core.common.registry import Registry
from openlp.core.ui.icons import UiIcons
from openlp.core.lib.mediamanageritem import MediaManagerItem, QtCore, QtWidgets

QtSlot = getattr(QtCore, 'Slot', None) or getattr(QtCore, 'pyqtSlot')
from openlp.plugins.custom.lib.db import CustomSlide
from openlp.plugins.custom.lib.customxmlhandler import CustomXML


log = logging.getLogger(__name__)


class TheTableMediaItem(MediaManagerItem):
    """Search indexed Custom Slides through The Table."""

    RESULT_ROLE = int(QtCore.Qt.ItemDataRole.UserRole) + 10
    LOCATION_ROLE = RESULT_ROLE + 1

    def __init__(self, parent, plugin):
        self.icon_path = 'thetable/thetable'
        super().__init__(parent, plugin)

    def required_icons(self):
        """Configure actions supported by this implementation."""
        self.has_import_icon = False
        self.has_new_icon = False
        self.has_edit_icon = False
        self.has_file_icon = False
        self.has_delete_icon = False
        self.add_to_service_item = False

        self.can_preview = True
        self.can_make_live = False
        self.can_add_to_service = False

    def setup_item(self):
        """Configure media-item behavior."""
        self.has_search = True
        self.quick_preview_allowed = False
        self.single_service_item = False

    def add_end_header_bar(self):
        """Add The Table search controls to the toolbar."""
        self.add_search_to_toolbar()
        self.search_result_count_label = QtWidgets.QLabel(
            self.search_widget
        )
        self.search_result_count_label.setObjectName(
            'search_result_count_label'
        )
        self.search_result_count_label.hide()
        self.search_layout.addWidget(self.search_result_count_label)
        self.search_text_edit.searchTypeChanged.connect(
            self.on_search_text_button_clicked
        )

    def retranslate_ui(self):
        """Set translated search labels."""
        if hasattr(self, 'search_text_label'):
            self.search_text_label.setText('Search:')
        if hasattr(self, 'search_text_button'):
            self.search_text_button.setText('Search')

    def initialise(self):
        """Configure search modes and populate the document library."""
        if self.plugin.search_service is None:
            raise RuntimeError(
                'The Table search service has not been initialized.'
            )

        self._initialising_search_types = True
        try:
            self.search_text_edit.set_search_types([
                (
                    TheTableSearchMode.Titles,
                    UiIcons().search,
                    translate('SongsPlugin.MediaItem', 'Titles'),
                    translate('SongsPlugin.MediaItem', 'Search Titles...')
                ),
                (
                    TheTableSearchMode.Themes,
                    UiIcons().theme,
                    UiStrings().Themes,
                    UiStrings().SearchThemes
                ),
                (
                    TheTableSearchMode.Slides,
                    UiIcons().search,
                    translate('SongsPlugin.MediaItem', 'Slides'),
                    translate('SongsPlugin.MediaItem', 'Search Slides...')
                )
            ])

            if self.search_text_edit.current_search_type() not in (
                TheTableSearchMode.Titles,
                TheTableSearchMode.Themes,
                TheTableSearchMode.Slides
            ):
                self.search_text_edit.set_current_search_type(
                    TheTableSearchMode.Titles
                )
        finally:
            self._initialising_search_types = False

        self._load_library()

    @QtSlot()
    def on_focus(self):
        """Show the complete document library when the tab gains focus."""
        if not self.search_text_edit.text().strip():
            self._load_library()

    def _load_library(self):
        """Display documents from the already-hydrated virtual library."""
        search_service = self.plugin.search_service
        if search_service is None:
            log.error('The Table search service is unavailable.')
            return

        try:
            results = search_service.list_documents()
        except Exception:
            log.exception('Could not load The Table document library.')
            return

        self._populate_results(results)


    def _populate_results(self, results, mode=None):
        """Render document results or individual matching source stages."""
        self.list_view.clear()

        for result in results:
            matching_slides = (
                result.matching_slides
                if mode == TheTableSearchMode.Slides
                else ()
            )
            locations = matching_slides or (None,)

            for location in locations:
                if location is None:
                    display_text = result.title
                else:
                    display_text = '{} ? Slide {}'.format(
                        result.title,
                        location.source_slide_number
                    )
                    if location.label:
                        display_text += ' ? {}'.format(location.label)

                item = QtWidgets.QListWidgetItem(display_text)
                item.setData(
                    QtCore.Qt.ItemDataRole.UserRole,
                    result.source_custom_slide_id
                )
                item.setData(self.RESULT_ROLE, result)
                item.setData(TheTableMediaItem.LOCATION_ROLE, location)

                metadata = [
                    value for value in (
                        result.category,
                        result.theme_name,
                        result.reference
                    ) if value
                ]

                tooltip_lines = []
                details = '  |  '.join(metadata)
                if details:
                    tooltip_lines.append(details)

                tooltip_lines.append('Match: {}'.format(result.match_type))
                if result.matched_fields:
                    tooltip_lines.append(
                        'Fields: {}'.format(', '.join(result.matched_fields))
                    )

                if location is not None:
                    excerpt = ' '.join(location.content.split())
                    if len(excerpt) > 280:
                        excerpt = excerpt[:277].rstrip() + '...'
                    if excerpt:
                        tooltip_lines.append(
                            'Matched stage: {}'.format(excerpt)
                        )

                item.setToolTip('\n'.join(tooltip_lines))
                self.list_view.addItem(item)

    @QtSlot()
    def on_search_text_button_clicked(self, checked=False):
        """Search the library using the selected search mode."""
        if getattr(self, '_initialising_search_types', False):
            return

        query = self.search_text_edit.text().strip()

        if not query:
            self.search_result_count_label.hide()
            self._load_library()
            return

        search_service = self.plugin.search_service
        if search_service is None:
            log.error('The Table search service is unavailable.')
            return

        mode = self.search_text_edit.current_search_type()

        try:
            results, document_count, slide_count = (
                search_service.search_with_count(
                    query,
                    limit=50,
                    offset=0,
                    mode=mode
                )
            )
        except Exception:
            log.exception('The Table search failed.')
            return

        if mode == TheTableSearchMode.Slides:
            count_text = (
                '{} matching stages across {} documents for "{}"'
            ).format(slide_count, document_count, query)
        else:
            count_text = '{} matching documents for "{}"'.format(
                document_count,
                query
            )

        self.search_result_count_label.setText(count_text)
        self.search_result_count_label.show()
        self._populate_results(results, mode=mode)

    @QtSlot(str)
    def on_search_text_edit_changed(self, text):
        """Restore the complete document list when the search is cleared."""
        if not text.strip():
            if hasattr(self, 'search_result_count_label'):
                self.search_result_count_label.hide()
            self._load_library()

    def _build_custom_search_item(
        self,
        result,
        custom_media_item,
        query,
        matching_slide=None
    ):
        """
        Build a temporary list item understood by the Custom Media Item.

        The Table's slide ID is deliberately not used as a Custom index ID.
        """
        source_custom_slide_id = result.source_custom_slide_id

        item = QtWidgets.QListWidgetItem(result.title)
        item.setData(
            QtCore.Qt.ItemDataRole.UserRole,
            source_custom_slide_id
        )

        matching_slides = result.matching_slides
        if matching_slide is None:
            if not matching_slides:
                # Metadata-only result: Custom loads the complete document.
                return item, None
            matching_slide = matching_slides[0]
        source_slide_number = matching_slide.source_slide_number

        custom_manager = custom_media_item.plugin.db_manager
        custom_slide = custom_manager.get_object(
            CustomSlide,
            source_custom_slide_id
        )

        if custom_slide is None:
            log.warning(
                'Custom Slide %s no longer exists. The indexed result is stale.',
                source_custom_slide_id
            )
            return None, None

        verses = CustomXML(custom_slide.text).get_verses()

        if source_slide_number < 1 or source_slide_number > len(verses):
            log.warning(
                'Custom Slide %s has no slide at position %s. '
                'The indexed result is stale.',
                source_custom_slide_id,
                source_slide_number
            )
            return None, None

        source_content = str(verses[source_slide_number - 1][1] or '')
        indexed_content = str(matching_slide.content or '')

        if source_content != indexed_content:
            log.warning(
                'Custom Slide %s has changed at slide position %s. '
                'The indexed result is stale.',
                source_custom_slide_id,
                source_slide_number
            )
            return None, None

        return item, source_slide_number

    @staticmethod
    def _install_search_highlighter(preview_display, query, callback):
        """Install The Table's highlighter before rendering a search result."""
        started = time.perf_counter()
        script_path = (
            Path(__file__).resolve().parents[1]
            / 'display'
            / 'search_highlight.js'
        )

        try:
            script = script_path.read_text(encoding='utf-8')
        except OSError:
            log.exception(
                'Could not read The Table search-highlighting extension.'
            )
            callback()
            return

        script += (
            '\n;Boolean('
            'window.TheTableSearchHighlight '
            '&& window.TheTableSearchHighlight.install() '
            '&& window.TheTableSearchHighlight.setQuery('
            + json.dumps(query)
            +'));'
        )

        completed = False

        def finish(installed=None):
            nonlocal completed
            if completed:
                return
            completed = True

            if not installed:
                log.warning(
                    'The Table search-highlighting extension '
                    'could not be confirmed in the Preview display.'
                )

            log.info(
                'The Table Preview timing: custom highlighter %.3f s',
                time.perf_counter() - started
            )
            callback()

        try:
            preview_display.webview.page().runJavaScript(
                script,
                finish
            )
        except Exception:
            log.exception(
                'Could not inject The Table search-highlighting extension.'
            )
            finish()

    @staticmethod
    def _show_preview_item(
        preview_controller,
        service_item,
        target_row,
        keep_focus
    ):
        """Display the prepared service item in the Preview controller."""
        started = time.perf_counter()
        if target_row is None:
            preview_controller.add_service_item(service_item)
        else:
            preview_controller.add_service_manager_item(
                service_item,
                target_row
            )
            preview_controller.preview_widget.selectRow(target_row)
            preview_controller.slide_selected()

        if not keep_focus:
            preview_controller.preview_widget.setFocus()
        log.info(
            'The Table Preview timing: controller handoff %.3f s',
            time.perf_counter() - started
        )

    @QtSlot()
    def on_preview_click(self, keep_focus=False):
        """Preview the Custom Slide represented by the selected result."""
        current_item = self.list_view.currentItem()
        if current_item is None:
            return

        result = current_item.data(self.RESULT_ROLE)
        if result is None:
            log.error('The selected The Table result has no search data.')
            return

        custom_media_item = Registry().get('custom')
        if custom_media_item is None:
            log.error('The Custom Media Item is not available.')
            return

        query = self.search_text_edit.text().strip()
        matching_slide = current_item.data(TheTableMediaItem.LOCATION_ROLE)

        try:
            if matching_slide is None:
                custom_item, source_slide_number = (
                    self._build_custom_search_item(
                        result,
                        custom_media_item,
                        query
                    )
                )
            else:
                custom_item, source_slide_number = (
                    self._build_custom_search_item(
                        result,
                        custom_media_item,
                        query,
                        matching_slide
                    )
                )
        except Exception:
            log.exception(
                'Could not map The Table result to its Custom Slide.'
            )
            return

        if custom_item is None:
            return

        Registry().set_flag(
            'has doubleclick added item to service',
            False
        )

        build_started = time.perf_counter()
        try:
            service_item = custom_media_item.build_service_item(
                item=custom_item
            )
        except Exception:
            log.exception(
                'The Custom Media Item could not build the Preview item.'
            )
            return

        if not service_item:
            log.error(
                'The Custom Media Item returned no Preview service item.'
            )
            return
        log.info(
            'The Table Preview timing: Custom build_service_item %.3f s',
            time.perf_counter() - build_started
        )

        service_item.from_plugin = True

        target_row = None
        if source_slide_number is not None:
            service_item._custom_search_query = query
            target_row = self._get_preview_row_for_search_result(
                service_item,
                source_slide_number,
                query
            )

        preview_controller = custom_media_item.preview_controller

        def show_preview():
            self._show_preview_item(
                preview_controller,
                service_item,
                target_row,
                keep_focus
            )

        if source_slide_number is None:
            show_preview()
        else:
            self._install_search_highlighter(
                preview_controller.preview_display,
                query,
                show_preview
            )

    def generate_slide_data(
        self,
        service_item,
        *,
        item=None,
        remote=False,
        context=None,
        file_path=None
    ):
        """Presentation generation is delegated to the Custom Media Item."""
        raise NotImplementedError(
            'The Table uses the Custom Media Item presentation pipeline.'
        )

    @staticmethod
    def _normalize_preview_text(text):
        """Normalize text using the Custom Slide search normalization rules."""
        if not text:
            return ''

        text = unicodedata.normalize('NFKD', str(text))
        text = ''.join(
            character
            for character in text
            if not unicodedata.combining(character)
        )
        text = text.casefold()
        text = ''.join(
            character
            if character.isalnum() or character.isspace()
            else ' '
            for character in text
        )
        return ' '.join(text.split())

    @classmethod
    def _get_preview_row_for_search_result(
            cls, service_item, slide_number, search_text):
        """Find the rendered Preview row for an indexed source slide."""
        source_tag = str(slide_number)
        normalized_query = cls._normalize_preview_text(search_text)
        matching_rows = []

        for row_number, display_slide in enumerate(
                service_item.display_slides):
            if str(display_slide.get('verse', '')) == source_tag:
                matching_rows.append((row_number, display_slide))

        for row_number, display_slide in matching_rows:
            display_text = cls._normalize_preview_text(
                display_slide.get('text', '')
            )
            if normalized_query and normalized_query in display_text:
                return row_number

        if matching_rows:
            return matching_rows[0][0]

        log.warning(
            'Could not locate Preview row for source slide %s.',
            slide_number
        )
        return None
