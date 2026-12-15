# -*- coding: utf-8 -*-
"""Native OpenLP media-manager interface for The Table."""

import logging
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from openlp.core.common.enum import CustomSearch
from openlp.core.common.i18n import UiStrings, translate
from openlp.core.common.registry import Registry
from openlp.core.ui.icons import UiIcons
from openlp.core.lib.mediamanageritem import MediaManagerItem
from openlp.plugins.custom.lib.db import CustomSlideIndex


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
                    CustomSearch.Titles,
                    UiIcons().search,
                    translate('SongsPlugin.MediaItem', 'Titles'),
                    translate('SongsPlugin.MediaItem', 'Search Titles...')
                ),
                (
                    CustomSearch.Themes,
                    UiIcons().theme,
                    UiStrings().Themes,
                    UiStrings().SearchThemes
                ),
                (
                    CustomSearch.Slides,
                    UiIcons().search,
                    translate('SongsPlugin.MediaItem', 'Slides'),
                    translate('SongsPlugin.MediaItem', 'Search Slides...')
                )
            ])

            if self.search_text_edit.current_search_type() not in (
                CustomSearch.Titles,
                CustomSearch.Themes,
                CustomSearch.Slides
            ):
                self.search_text_edit.set_current_search_type(
                    CustomSearch.Titles
                )
        finally:
            self._initialising_search_types = False

        self._load_library()

    @QtCore.Slot()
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
                if mode == CustomSearch.Slides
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

    @QtCore.Slot(bool)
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

        if mode == CustomSearch.Slides:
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

    @QtCore.Slot(str)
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
        item.setData(
            custom_media_item.SEARCH_QUERY_ROLE,
            query
        )

        matching_slides = result.matching_slides
        if matching_slide is None:
            if not matching_slides:
                # Metadata-only result: Custom loads the complete document.
                return item, None
            matching_slide = matching_slides[0]
        source_slide_number = matching_slide.source_slide_number

        custom_manager = custom_media_item.plugin.db_manager
        custom_index = custom_manager.get_object_filtered(
            CustomSlideIndex,
            CustomSlideIndex.custom_slide_id == source_custom_slide_id,
            CustomSlideIndex.slide_number == source_slide_number
        )

        if custom_index is None:
            log.warning(
                'No CustomSlideIndex exists for Custom Slide %s, '
                'source slide number %s. The indexed result may be stale.',
                source_custom_slide_id,
                source_slide_number
            )
            return None, None

        if (
            custom_index.custom_slide_id != source_custom_slide_id
            or custom_index.slide_number != source_slide_number
        ):
            log.error(
                'Custom slide index lookup returned an unexpected record '
                'for Custom Slide %s, source slide number %s.',
                source_custom_slide_id,
                source_slide_number
            )
            return None, None


        item.setData(
            custom_media_item.SEARCH_SLIDE_NUMBER_ROLE,
            source_slide_number
        )

        return item, source_slide_number

    @staticmethod
    def _install_search_highlighter(preview_display, callback):
        """Install The Table's highlighter before rendering a search result."""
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
            '&& window.TheTableSearchHighlight.install());'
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

    @QtCore.Slot()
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

        service_item.from_plugin = True

        target_row = None
        if source_slide_number is not None:
            service_item._custom_search_query = query
            target_row = (
                custom_media_item._get_preview_row_for_search_result(
                    service_item,
                    source_slide_number,
                    query
                )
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
