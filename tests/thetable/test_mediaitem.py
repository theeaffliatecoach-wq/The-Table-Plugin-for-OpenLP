from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import contrib.plugins.thetable.lib.mediaitem as mediaitem_module
from contrib.plugins.thetable.lib.mediaitem import TheTableMediaItem


class FakeListWidgetItem:
    """Minimal QListWidgetItem replacement for non-GUI tests."""

    def __init__(self, text):
        self.text = text
        self.data_values = {}
        self.tooltip = None

    def setData(self, role, value):
        self.data_values[role] = value

    def data(self, role):
        return self.data_values.get(role)

    def setToolTip(self, value):
        self.tooltip = value


class FakeCustomMediaItem:
    """Minimal Custom media item for result-mapping tests."""

    def __init__(self, manager):
        self.plugin = SimpleNamespace(db_manager=manager)


def make_result(matching_slides=()):
    return SimpleNamespace(
        title="Test Custom Slide",
        source_custom_slide_id=42,
        matching_slides=matching_slides
    )


def test_build_custom_search_item_preserves_full_document_for_matching_paragraph(monkeypatch):
    monkeypatch.setattr(
        mediaitem_module.QtWidgets,
        "QListWidgetItem",
        FakeListWidgetItem
    )

    manager = MagicMock()
    manager.get_object.return_value = SimpleNamespace(
        text=(
            '<song version="1.0"><lyrics language="en">'
            '<verse type="custom" label="1">First paragraph</verse>'
            '<verse type="custom" label="2">Second paragraph</verse>'
            '<verse type="custom" label="3">Matching paragraph</verse>'
            '</lyrics></song>'
        )
    )
    custom_media_item = FakeCustomMediaItem(manager)

    result = make_result([
        SimpleNamespace(
            source_slide_number=3,
            content="Matching paragraph"
        )
    ])

    item, slide_number = TheTableMediaItem._build_custom_search_item(
        None, result, custom_media_item, "matching phrase"
    )

    assert slide_number == 3
    assert item.data(
        int(mediaitem_module.QtCore.Qt.ItemDataRole.UserRole)
    ) == 42
    manager.get_object.assert_called_once()


def test_build_custom_search_item_metadata_result_uses_full_document(monkeypatch):
    monkeypatch.setattr(
        mediaitem_module.QtWidgets,
        "QListWidgetItem",
        FakeListWidgetItem
    )

    manager = MagicMock()
    custom_media_item = FakeCustomMediaItem(manager)
    result = make_result()

    item, slide_number = TheTableMediaItem._build_custom_search_item(
        None, result, custom_media_item, "document title"
    )

    assert item.data(
        int(mediaitem_module.QtCore.Qt.ItemDataRole.UserRole)
    ) == 42
    assert slide_number is None
    manager.get_object.assert_not_called()


def test_build_custom_search_item_rejects_stale_source_index(monkeypatch):
    monkeypatch.setattr(
        mediaitem_module.QtWidgets,
        "QListWidgetItem",
        FakeListWidgetItem
    )

    manager = MagicMock()
    manager.get_object.return_value = None
    custom_media_item = FakeCustomMediaItem(manager)
    result = make_result([
        SimpleNamespace(
            source_slide_number=3,
            content="Matching paragraph"
        )
    ])

    item, slide_number = TheTableMediaItem._build_custom_search_item(
        None, result, custom_media_item, "matching phrase"
    )

    assert item is None
    assert slide_number is None


def test_build_custom_search_item_rejects_changed_source_content(monkeypatch):
    monkeypatch.setattr(
        mediaitem_module.QtWidgets,
        "QListWidgetItem",
        FakeListWidgetItem
    )

    manager = MagicMock()
    manager.get_object.return_value = SimpleNamespace(
        text=(
            '<song version="1.0"><lyrics language="en">'
            '<verse type="custom" label="1">First paragraph</verse>'
            '<verse type="custom" label="2">Second paragraph</verse>'
            '<verse type="custom" label="3">Updated paragraph</verse>'
            '</lyrics></song>'
        )
    )
    custom_media_item = FakeCustomMediaItem(manager)
    result = make_result([
        SimpleNamespace(
            source_slide_number=3,
            content="Matching paragraph"
        )
    ])

    item, slide_number = TheTableMediaItem._build_custom_search_item(
        None, result, custom_media_item, "matching phrase"
    )

    assert item is None
    assert slide_number is None
    manager.get_object.assert_called_once()


def test_preview_selects_matching_custom_rendered_row(monkeypatch):
    result = make_result([
        SimpleNamespace(source_slide_number=3)
    ])

    current_item = FakeListWidgetItem("Test Custom Slide")
    current_item.setData(TheTableMediaItem.RESULT_ROLE, result)

    synthetic_item = FakeListWidgetItem("Test Custom Slide")
    service_item = SimpleNamespace(from_plugin=False)

    row_mapper = MagicMock(return_value=2)

    preview_controller = MagicMock()
    custom_media_item = MagicMock()
    custom_media_item.build_service_item.return_value = service_item
    custom_media_item.preview_controller = preview_controller

    registry = MagicMock()
    registry.get.return_value = custom_media_item
    monkeypatch.setattr(
        mediaitem_module,
        "Registry",
        lambda: registry
    )

    fake_self = SimpleNamespace(
        RESULT_ROLE=TheTableMediaItem.RESULT_ROLE,
        list_view=SimpleNamespace(currentItem=lambda: current_item),
        search_text_edit=SimpleNamespace(text=lambda: "matching phrase"),
        _build_custom_search_item=lambda result, custom, query: (
            synthetic_item, 3
        ),
        _get_preview_row_for_search_result=row_mapper,
        _install_search_highlighter=lambda display, query, callback: callback(),
        _show_preview_item=TheTableMediaItem._show_preview_item
    )

    TheTableMediaItem.on_preview_click(fake_self)

    custom_media_item.build_service_item.assert_called_once_with(
        item=synthetic_item
    )
    row_mapper.assert_called_once_with(
        service_item, 3, "matching phrase"
    )
    preview_controller.add_service_manager_item.assert_called_once_with(
        service_item, 2
    )
    preview_controller.preview_widget.selectRow.assert_called_once_with(2)
    preview_controller.slide_selected.assert_called_once()
    preview_controller.preview_widget.setFocus.assert_called_once()
    assert service_item.from_plugin is True
    registry.set_flag.assert_called_once_with(
        "has doubleclick added item to service", False
    )


def test_install_search_highlighter_waits_for_javascript_callback():
    callback = MagicMock()
    javascript_callbacks = []

    page = SimpleNamespace(
        runJavaScript=lambda script, finished: javascript_callbacks.append(
            (script, finished)
        )
    )
    preview_display = SimpleNamespace(
        webview=SimpleNamespace(page=lambda: page)
    )

    TheTableMediaItem._install_search_highlighter(
        preview_display, "grace and truth", callback
    )

    assert callback.call_count == 0
    assert len(javascript_callbacks) == 1
    script, finished = javascript_callbacks[0]
    assert "window.TheTableSearchHighlight" in script
    assert '.setQuery("grace and truth")' in script
    assert script.index(".install()") < script.index(".setQuery(")

    finished(True)

    callback.assert_called_once_with()


def test_install_search_highlighter_continues_if_injection_fails():
    callback = MagicMock()
    page = SimpleNamespace(
        runJavaScript=MagicMock(side_effect=RuntimeError("injection failed"))
    )
    preview_display = SimpleNamespace(
        webview=SimpleNamespace(page=lambda: page)
    )

    TheTableMediaItem._install_search_highlighter(
        preview_display, "grace and truth", callback
    )

    callback.assert_called_once_with()


def test_install_search_highlighter_continues_if_script_is_missing(monkeypatch):
    callback = MagicMock()

    def raise_missing_file(*args, **kwargs):
        raise FileNotFoundError("search_highlight.js")

    monkeypatch.setattr(
        mediaitem_module.Path,
        "read_text",
        raise_missing_file
    )

    preview_display = SimpleNamespace()

    TheTableMediaItem._install_search_highlighter(
        preview_display, "grace and truth", callback
    )

    callback.assert_called_once_with()


class FakeListWidget:
    """Minimal list widget for library-population tests."""

    def __init__(self):
        self.items = []

    def clear(self):
        self.items.clear()

    def addItem(self, item):
        self.items.append(item)

    def count(self):
        return len(self.items)


def make_library_result(title, source_id):
    return SimpleNamespace(
        title=title,
        source_custom_slide_id=source_id,
        category="Worship",
        theme_name="General",
        reference="",
        credits="",
        match_type="library",
        matched_fields=(),
        matching_slides=()
    )

def test_initialise_configures_search_modes_and_loads_library(monkeypatch):
    """Initialisation configures all modes and defaults to Titles."""
    monkeypatch.setattr(
        mediaitem_module,
        "UiIcons",
        lambda: SimpleNamespace(search="search-icon", theme="theme-icon")
    )
    monkeypatch.setattr(
        mediaitem_module,
        "UiStrings",
        lambda: SimpleNamespace(Themes="Themes", SearchThemes="Search Themes")
    )
    monkeypatch.setattr(
        mediaitem_module,
        "translate",
        lambda context, text: text
    )

    load_library = MagicMock()
    search_edit = SimpleNamespace(
        set_search_types=MagicMock(),
        current_search_type=MagicMock(return_value=-1),
        set_current_search_type=MagicMock()
    )
    fake_self = SimpleNamespace(
        plugin=SimpleNamespace(search_service=object()),
        search_text_edit=search_edit,
        _load_library=load_library
    )

    TheTableMediaItem.initialise(fake_self)

    search_edit.set_search_types.assert_called_once()
    configured_modes = [
        item[0] for item in search_edit.set_search_types.call_args.args[0]
    ]
    assert configured_modes == [
        mediaitem_module.TheTableSearchMode.Titles,
        mediaitem_module.TheTableSearchMode.Themes,
        mediaitem_module.TheTableSearchMode.Slides
    ]
    search_edit.set_current_search_type.assert_called_once_with(
        mediaitem_module.TheTableSearchMode.Titles
    )
    assert fake_self._initialising_search_types is False
    load_library.assert_called_once_with()

def test_on_focus_loads_library_when_search_is_empty():
    """Selecting the tab restores the complete library."""
    load_library = MagicMock()
    fake_self = SimpleNamespace(
        search_text_edit=SimpleNamespace(text=lambda: ""),
        _load_library=load_library
    )

    TheTableMediaItem.on_focus(fake_self)

    load_library.assert_called_once_with()


def test_on_focus_preserves_active_search():
    """Selecting the tab must not replace active search results."""
    load_library = MagicMock()
    fake_self = SimpleNamespace(
        search_text_edit=SimpleNamespace(text=lambda: "grace"),
        _load_library=load_library
    )

    TheTableMediaItem.on_focus(fake_self)

    load_library.assert_not_called()


def test_clearing_search_restores_library():
    """Clearing the search field restores the unfiltered document list."""
    load_library = MagicMock()
    fake_self = SimpleNamespace(_load_library=load_library)

    TheTableMediaItem.on_search_text_edit_changed(fake_self, "  ")

    load_library.assert_called_once_with()


def test_nonempty_search_text_does_not_reload_library():
    """Typing a query must leave the current list untouched until Search."""
    load_library = MagicMock()
    fake_self = SimpleNamespace(_load_library=load_library)

    TheTableMediaItem.on_search_text_edit_changed(fake_self, "grace")

    load_library.assert_not_called()


def test_load_library_uses_hydrated_search_service():
    """The UI listing must use list_documents, never hydrate the library."""
    results = [
        make_library_result("Amazing Grace", 301),
        make_library_result("Morning Worship", 302)
    ]
    service = SimpleNamespace(
        list_documents=MagicMock(return_value=results),
        load_library=MagicMock()
    )
    populate = MagicMock()
    fake_self = SimpleNamespace(
        plugin=SimpleNamespace(search_service=service),
        _populate_results=populate
    )

    TheTableMediaItem._load_library(fake_self)

    service.list_documents.assert_called_once_with()
    service.load_library.assert_not_called()
    populate.assert_called_once_with(results)


def test_populate_results_renders_document_metadata(monkeypatch):
    """Each library document is represented by a previewable list item."""
    monkeypatch.setattr(
        mediaitem_module.QtWidgets,
        "QListWidgetItem",
        FakeListWidgetItem
    )
    results = [
        make_library_result("Amazing Grace", 301),
        make_library_result("Morning Worship", 302)
    ]
    list_view = FakeListWidget()
    fake_self = SimpleNamespace(
        RESULT_ROLE=TheTableMediaItem.RESULT_ROLE,
        list_view=list_view
    )

    TheTableMediaItem._populate_results(fake_self, results)

    assert list_view.count() == 2
    assert [item.text for item in list_view.items] == [
        "Amazing Grace",
        "Morning Worship"
    ]
    assert [
        item.data(int(mediaitem_module.QtCore.Qt.ItemDataRole.UserRole))
        for item in list_view.items
    ] == [301, 302]
    assert all(
        item.data(TheTableMediaItem.RESULT_ROLE) is result
        for item, result in zip(list_view.items, results)
    )



def test_populate_results_renders_matching_stage_locations(monkeypatch):
    """Slides mode creates a separately selectable row for each matching stage."""
    monkeypatch.setattr(
        mediaitem_module.QtWidgets,
        "QListWidgetItem",
        FakeListWidgetItem
    )

    result = make_library_result("Amazing Grace", 301)
    first_stage = SimpleNamespace(
        source_slide_number=29,
        label="Par 23",
        content="The first matching paragraph."
    )
    second_stage = SimpleNamespace(
        source_slide_number=30,
        label="Par 24",
        content="The second matching paragraph."
    )
    result.matching_slides = (first_stage, second_stage)

    list_view = FakeListWidget()
    fake_self = SimpleNamespace(
        RESULT_ROLE=TheTableMediaItem.RESULT_ROLE,
        list_view=list_view
    )

    TheTableMediaItem._populate_results(
        fake_self,
        [result],
        mode=mediaitem_module.TheTableSearchMode.Slides
    )

    assert list_view.count() == 2
    assert [item.text for item in list_view.items] == [
        "Amazing Grace ? Slide 29 ? Par 23",
        "Amazing Grace ? Slide 30 ? Par 24"
    ]
    assert [
        item.data(TheTableMediaItem.LOCATION_ROLE)
        for item in list_view.items
    ] == [first_stage, second_stage]
    assert all(
        item.data(TheTableMediaItem.RESULT_ROLE) is result
        for item in list_view.items
    )
    assert "The first matching paragraph." in list_view.items[0].tooltip
    assert "The second matching paragraph." in list_view.items[1].tooltip


def test_search_updates_result_count_and_populates_results():
    """The count label reports all matching stages and documents."""
    results = [make_library_result("Amazing Grace", 301)]
    service = SimpleNamespace(
        search_with_count=MagicMock(return_value=(results, 2, 5))
    )
    label = SimpleNamespace(
        setText=MagicMock(),
        show=MagicMock(),
        hide=MagicMock()
    )
    populate = MagicMock()
    search_edit = SimpleNamespace(
        text=lambda: "grace",
        current_search_type=lambda: mediaitem_module.TheTableSearchMode.Slides
    )
    fake_self = SimpleNamespace(
        _initialising_search_types=False,
        search_text_edit=search_edit,
        plugin=SimpleNamespace(search_service=service),
        search_result_count_label=label,
        _populate_results=populate
    )

    TheTableMediaItem.on_search_text_button_clicked(fake_self)

    service.search_with_count.assert_called_once_with(
        "grace",
        limit=50,
        offset=0,
        mode=mediaitem_module.TheTableSearchMode.Slides
    )
    label.setText.assert_called_once_with(
        '5 matching stages across 2 documents for "grace"'
    )
    label.show.assert_called_once_with()
    populate.assert_called_once_with(
        results,
        mode=mediaitem_module.TheTableSearchMode.Slides
    )


def test_clearing_search_hides_result_count():
    """Clearing the query hides the previous count and restores the library."""
    label = SimpleNamespace(hide=MagicMock())
    load_library = MagicMock()
    fake_self = SimpleNamespace(
        search_result_count_label=label,
        _load_library=load_library
    )

    TheTableMediaItem.on_search_text_edit_changed(fake_self, "  ")

    label.hide.assert_called_once_with()
    load_library.assert_called_once_with()


def test_preview_uses_the_selected_matching_stage(monkeypatch):
    """Preview mapping receives the exact stage attached to the selected row."""
    result = make_result()
    matching_stage = SimpleNamespace(source_slide_number=29)

    current_item = FakeListWidgetItem("Test Custom Slide ? Slide 29")
    current_item.setData(TheTableMediaItem.RESULT_ROLE, result)
    current_item.setData(TheTableMediaItem.LOCATION_ROLE, matching_stage)

    synthetic_item = FakeListWidgetItem("Test Custom Slide")
    service_item = SimpleNamespace(from_plugin=False)

    preview_controller = MagicMock()
    custom_media_item = MagicMock()
    custom_media_item.build_service_item.return_value = service_item
    custom_media_item.preview_controller = preview_controller

    registry = MagicMock()
    registry.get.return_value = custom_media_item
    monkeypatch.setattr(
        mediaitem_module,
        "Registry",
        lambda: registry
    )

    build_item = MagicMock(return_value=(synthetic_item, 29))
    row_mapper = MagicMock(return_value=2)
    fake_self = SimpleNamespace(
        RESULT_ROLE=TheTableMediaItem.RESULT_ROLE,
        list_view=SimpleNamespace(currentItem=lambda: current_item),
        search_text_edit=SimpleNamespace(text=lambda: "matching phrase"),
        _build_custom_search_item=build_item,
        _install_search_highlighter=lambda display, query, callback: callback(),
        _get_preview_row_for_search_result=row_mapper,
        _show_preview_item=TheTableMediaItem._show_preview_item
    )

    TheTableMediaItem.on_preview_click(fake_self)

    build_item.assert_called_once_with(
        result,
        custom_media_item,
        "matching phrase",
        matching_stage
    )
    custom_media_item.build_service_item.assert_called_once_with(
        item=synthetic_item
    )
    row_mapper.assert_called_once_with(
        service_item, 29, "matching phrase"
    )
    preview_controller.add_service_manager_item.assert_called_once_with(
        service_item, 2
    )


def test_qt_modules_are_imported_from_openlp_host():
    """The Table must use the Qt binding selected by the OpenLP host."""
    from openlp.core.lib import mediamanageritem as host_media_manager

    assert mediaitem_module.QtCore is host_media_manager.QtCore
    assert mediaitem_module.QtWidgets is host_media_manager.QtWidgets
    assert mediaitem_module.QtSlot is (
        getattr(host_media_manager.QtCore, 'Slot', None)
        or getattr(host_media_manager.QtCore, 'pyqtSlot')
    )
    assert issubclass(
        TheTableMediaItem,
        host_media_manager.MediaManagerItem
    )
    assert (
        TheTableMediaItem.staticMetaObject.indexOfSlot(
            'on_search_text_button_clicked()'
        ) >= 0
    )
