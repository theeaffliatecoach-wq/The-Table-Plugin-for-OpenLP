# -*- coding: utf-8 -*-

import threading

from contrib.plugins.thetable.lib.search_mode import TheTableSearchMode
from openlp.core.common.registry import Registry
from openlp.core.lib.plugin import Plugin, PluginStatus
from openlp.core.state import State
from contrib.plugins.thetable.thetableplugin import ThetablePlugin


def test_plugin_foundation(settings, state):
    """
    Test that The Table registers correctly with OpenLP's plugin infrastructure.
    """
    # GIVEN: OpenLP's settings and state fixtures

    # WHEN: The plugin is instantiated
    plugin = ThetablePlugin()

    # THEN: It is a directly discoverable OpenLP plugin
    assert ThetablePlugin in Plugin.__subclasses__()

    # AND: Its identity and translated names are configured
    assert plugin.name == 'thetable'
    assert plugin.name_strings['singular'] == 'Custom Slide'
    assert plugin.name_strings['plural'] == 'Custom Slides'

    # AND: RegistryBase registered it under the expected key
    assert Registry().get('thetable_plugin') is plugin

    # AND: Its State module was registered with passing preconditions
    assert 'thetable' in State().modules
    assert State().modules['thetable'].pass_preconditions is True

    # AND: Its default status is active
    assert settings.value('thetable/status') == PluginStatus.Active
    assert plugin.status == PluginStatus.Active
    assert settings.value('thetable/last used search type') == TheTableSearchMode.Titles

from unittest.mock import MagicMock

import contrib.plugins.thetable.thetableplugin as thetableplugin_module


def prepare_plugin_lifecycle(settings, state, registry, monkeypatch):
    """Prepare an isolated plugin lifecycle with mocked dependencies."""
    plugin = ThetablePlugin()

    custom_manager = MagicMock(name='custom_manager')
    registry.register('custom_manager', custom_manager)

    engine = MagicMock(name='thetable_engine')
    manager = MagicMock(name='thetable_db_manager')
    manager.session.get_bind.return_value = engine

    fts = MagicMock(name='thetable_fts')
    fts.initialize.return_value = False

    source = MagicMock(name='custom_slide_source')

    indexer = MagicMock(name='thetable_indexer')
    indexer.is_index_current.return_value = False
    indexer.full_sync.return_value = {
        'indexed': 4,
        'deleted': 2
    }

    monkeypatch.setattr(
        thetableplugin_module,
        'DBManager',
        MagicMock(return_value=manager)
    )
    monkeypatch.setattr(
        thetableplugin_module,
        'TheTableFTS',
        MagicMock(return_value=fts)
    )
    monkeypatch.setattr(
        thetableplugin_module,
        'CustomSlideSource',
        MagicMock(return_value=source)
    )
    monkeypatch.setattr(
        thetableplugin_module,
        'TheTableIndexer',
        MagicMock(return_value=indexer)
    )

    search_service = MagicMock(name='thetable_search_service')
    search_service.load_library.return_value = {
        'documents': 4,
        'slides': 12,
        'fts_available': True
    }
    search_service.virtual_library.is_ready = True

    monkeypatch.setattr(
        thetableplugin_module,
        'TheTableSearch',
        MagicMock(return_value=search_service)
    )

    return (
        plugin,
        manager,
        engine,
        fts,
        source,
        indexer,
        search_service
    )


def test_plugin_initialise_events_and_finalise(
        settings, state, registry, monkeypatch):
    """
    Test initialization, event subscriptions, fallback, and cleanup.
    """
    (
        plugin,
        manager,
        engine,
        fts,
        source,
        indexer,
        search_service
    ) = prepare_plugin_lifecycle(
        settings,
        state,
        registry,
        monkeypatch
    )

    # WHEN: The plugin is initialized
    plugin.initialise()

    search_service.load_library.assert_called_once_with()

    # THEN: Its independent database and index components are initialized
    thetableplugin_module.DBManager.assert_called_once_with(
        'thetable',
        thetableplugin_module.init_schema
    )
    fts.initialize.assert_called_once_with(engine)
    thetableplugin_module.CustomSlideSource.assert_called_once_with(
        registry.get('custom_manager')
    )
    thetableplugin_module.TheTableIndexer.assert_called_once_with(
        manager,
        source
    )
    indexer.full_sync.assert_called_once_with()
    assert plugin._initialized is True
    assert plugin._virtual_library_consistent is True
    assert plugin._snapshot_dirty is True

    # AND: Unavailable FTS5 does not prevent initialization
    assert plugin._fts is fts

    # AND: Both Custom Slide events are subscribed
    assert plugin.on_custom_changed in registry.functions_list['custom_changed']
    assert plugin.on_custom_deleted in registry.functions_list['custom_deleted']

    # WHEN: Custom Slide events are dispatched
    registry.execute('custom_changed', 17)
    registry.execute('custom_deleted', 23)

    # THEN: The independent indexer receives the corresponding operations
    indexer.index_custom_slide.assert_called_once_with(17)
    indexer.delete_custom_slide.assert_called_once_with(23)

    # WHEN: Initialization is requested a second time
    plugin.initialise()

    search_service.load_library.assert_called_once_with()

    # THEN: Resources are not initialized twice
    indexer.full_sync.assert_called_once_with()
    thetableplugin_module.DBManager.assert_called_once()

    # WHEN: The plugin is finalized
    plugin.finalise()

    # THEN: Its callbacks and resources are released
    assert plugin.on_custom_changed not in registry.functions_list.get(
        'custom_changed', []
    )
    assert plugin.on_custom_deleted not in registry.functions_list.get(
        'custom_deleted', []
    )

    search_service.refresh_document.assert_any_call(17)
    search_service.refresh_document.assert_any_call(23)
    assert search_service.refresh_document.call_count == 2
    manager.session.remove.assert_called_once_with()
    engine.dispose.assert_called_once_with()
    assert plugin._initialized is False

    # AND: Repeated finalization is safe
    plugin.finalise()
    search_service.close.assert_called_once_with()
    manager.session.remove.assert_called_once_with()
    engine.dispose.assert_called_once_with()


def test_plugin_initialise_skips_sync_when_index_is_current(
        settings, state, registry, monkeypatch):
    """
    Test startup reuses a complete index when its source is unchanged.
    """
    (
        plugin,
        manager,
        engine,
        fts,
        source,
        indexer,
        search_service
    ) = prepare_plugin_lifecycle(
        settings,
        state,
        registry,
        monkeypatch
    )

    # GIVEN: The existing index matches the current Custom Slide source
    indexer.is_index_current.return_value = True

    # WHEN: The plugin is initialized
    plugin.initialise()

    # THEN: The index is reused without a full reconciliation
    indexer.is_index_current.assert_called_once_with()
    indexer.full_sync.assert_not_called()
    assert plugin._initialized is True

    # AND: The normal plugin initialization still completes
    assert plugin._fts is fts
    assert plugin._indexer is indexer

    plugin.finalise()

    search_service.load_library.assert_called_once_with()
    manager.session.remove.assert_called_once_with()
    engine.dispose.assert_called_once_with()

def test_plugin_initialise_restores_snapshot_without_hydration(
        settings, state, registry, monkeypatch):
    """Reuse a valid snapshot without hydrating the virtual library."""
    (
        plugin,
        manager,
        engine,
        fts,
        source,
        indexer,
        search_service
    ) = prepare_plugin_lifecycle(
        settings,
        state,
        registry,
        monkeypatch
    )

    metadata = {
        'schema_version': 1,
        'index_version': 5,
        'fts_version': 1,
        'source_fingerprint': 'test-fingerprint',
        'is_complete': True
    }

    monkeypatch.setattr(
        plugin,
        '_get_snapshot_metadata',
        lambda: metadata
    )
    search_service.virtual_library.restore_snapshot.return_value = True
    search_service.virtual_library.document_count = 4
    search_service.virtual_library.slide_count = 12
    search_service.virtual_library.fts_available = True

    plugin.initialise()

    search_service.virtual_library.restore_snapshot.assert_called_once()
    search_service.load_library.assert_not_called()
    assert plugin._initialized is True
    assert plugin._virtual_library_consistent is True
    assert plugin._snapshot_dirty is False

    plugin.finalise()

def test_plugin_initialise_hydrates_when_snapshot_is_rejected(
        settings, state, registry, monkeypatch):
    """Hydrate the virtual library when snapshot restoration fails."""
    (
        plugin,
        manager,
        engine,
        fts,
        source,
        indexer,
        search_service
    ) = prepare_plugin_lifecycle(
        settings,
        state,
        registry,
        monkeypatch
    )

    metadata = {
        'schema_version': 1,
        'index_version': 5,
        'fts_version': 1,
        'source_fingerprint': 'test-fingerprint',
        'is_complete': True
    }

    monkeypatch.setattr(
        plugin,
        '_get_snapshot_metadata',
        lambda: metadata
    )
    search_service.virtual_library.restore_snapshot.return_value = False

    plugin.initialise()

    search_service.virtual_library.restore_snapshot.assert_called_once()
    search_service.load_library.assert_called_once_with()
    assert plugin._initialized is True
    assert plugin._virtual_library_consistent is True
    assert plugin._snapshot_dirty is True

    plugin.finalise()

def test_plugin_buffers_events_during_hydration(
        settings, state, registry, monkeypatch):
    """Apply source events received during hydration after hydration."""
    (
        plugin,
        manager,
        engine,
        fts,
        source,
        indexer,
        search_service
    ) = prepare_plugin_lifecycle(
        settings,
        state,
        registry,
        monkeypatch
    )

    operations = []

    indexer.index_custom_slide.side_effect = (
        lambda slide_id: operations.append(('index', slide_id))
    )
    indexer.delete_custom_slide.side_effect = (
        lambda slide_id: operations.append(('delete', slide_id))
    )
    search_service.refresh_document.side_effect = (
        lambda slide_id: operations.append(('refresh', slide_id))
    )

    def hydrate_with_events():
        plugin.on_custom_changed(17)
        plugin.on_custom_deleted(23)
        plugin.on_custom_changed(31)

        assert operations == []

        return {
            'documents': 4,
            'slides': 12,
            'fts_available': True
        }

    search_service.load_library.side_effect = hydrate_with_events

    plugin.initialise()

    assert operations == [
        ('index', 17),
        ('refresh', 17),
        ('delete', 23),
        ('refresh', 23),
        ('index', 31),
        ('refresh', 31)
    ]
    assert plugin._startup_events_buffering is False
    assert len(plugin._startup_events) == 0
    assert plugin._virtual_library_consistent is True
    assert plugin._snapshot_dirty is True

    plugin.finalise()

def test_plugin_drains_events_received_during_event_processing(
        settings, state, registry, monkeypatch):
    """Events arriving during draining are processed before startup ends."""
    (
        plugin,
        manager,
        engine,
        fts,
        source,
        indexer,
        search_service
    ) = prepare_plugin_lifecycle(
        settings,
        state,
        registry,
        monkeypatch
    )

    processed = []

    def process_first_event(slide_id):
        processed.append(slide_id)

        if slide_id == 17:
            plugin.on_custom_deleted(23)

    indexer.index_custom_slide.side_effect = process_first_event
    indexer.delete_custom_slide.side_effect = (
        lambda slide_id: processed.append(slide_id)
    )

    plugin.initialise()

    # The first event is injected after startup has hydrated the library,
    # but before the queue is drained.
    with plugin._startup_events_lock:
        plugin._startup_events_buffering = True
        plugin._startup_events.append(('changed', 17))

    plugin._drain_startup_events()

    assert processed == [17, 23]
    assert plugin._startup_events_buffering is False
    assert len(plugin._startup_events) == 0

    plugin.finalise()

def test_plugin_event_refresh_failure_invalidates_virtual_library(
        settings, state, registry, monkeypatch):
    """
    A failed virtual-library refresh must prevent snapshot persistence.
    """
    (
        plugin,
        manager,
        engine,
        fts,
        source,
        indexer,
        search_service
    ) = prepare_plugin_lifecycle(
        settings,
        state,
        registry,
        monkeypatch
    )

    plugin.initialise()

    assert plugin._virtual_library_consistent is True

    # The persistent index update succeeds, but the virtual-library
    # refresh fails.
    search_service.refresh_document.side_effect = RuntimeError(
        'Simulated virtual-library refresh failure'
    )

    plugin.on_custom_changed(17)

    assert indexer.index_custom_slide.call_count == 1
    search_service.refresh_document.assert_called_once_with(17)

    assert plugin._virtual_library_consistent is False

    plugin.finalise()

def test_plugin_cleanup_waits_for_inflight_custom_event(
        settings, state, registry, monkeypatch):
    """Cleanup must wait until an active Custom Slide callback finishes."""
    (
        plugin,
        manager,
        engine,
        fts,
        source,
        indexer,
        search_service
    ) = prepare_plugin_lifecycle(
        settings,
        state,
        registry,
        monkeypatch
    )

    plugin.initialise()

    event_started = threading.Event()
    allow_event_to_finish = threading.Event()
    cleanup_finished = threading.Event()

    def block_index_update(slide_id):
        event_started.set()
        assert allow_event_to_finish.wait(timeout=5)

    indexer.index_custom_slide.side_effect = block_index_update

    callback_thread = threading.Thread(
        target=plugin.on_custom_changed,
        args=(17,)
    )

    def cleanup():
        plugin._release_resources()
        cleanup_finished.set()

    cleanup_thread = threading.Thread(target=cleanup)

    callback_thread.start()
    assert event_started.wait(timeout=5)

    cleanup_thread.start()

    try:
        # Cleanup must not close the service while the callback is active.
        assert not cleanup_finished.wait(timeout=0.2)
        search_service.close.assert_not_called()
    finally:
        allow_event_to_finish.set()
        callback_thread.join(timeout=5)
        cleanup_thread.join(timeout=5)

    assert not callback_thread.is_alive()
    assert not cleanup_thread.is_alive()
    assert cleanup_finished.is_set()

    search_service.refresh_document.assert_called_once_with(17)
    search_service.close.assert_called_once_with()


def test_plugin_rejects_callback_waiting_during_cleanup(
        settings, state, registry, monkeypatch):
    """A dispatched callback waiting behind cleanup must be rejected."""
    (
        plugin,
        manager,
        engine,
        fts,
        source,
        indexer,
        search_service
    ) = prepare_plugin_lifecycle(
        settings,
        state,
        registry,
        monkeypatch
    )

    plugin.initialise()

    callback_started = threading.Event()
    callback_finished = threading.Event()

    original_handler = plugin.on_custom_changed

    def invoke_callback():
        callback_started.set()
        original_handler(17)
        callback_finished.set()

    # Hold the lock so the callback is dispatched but cannot enter its handler.
    with plugin._event_lock:
        callback_thread = threading.Thread(target=invoke_callback)
        callback_thread.start()

        assert callback_started.wait(timeout=5)

        # This is the event gate operation performed by cleanup.
        plugin._accepting_events = False

    callback_thread.join(timeout=5)

    assert not callback_thread.is_alive()
    assert callback_finished.is_set()

    indexer.index_custom_slide.assert_not_called()
    search_service.refresh_document.assert_not_called()

    plugin._release_resources()

def test_plugin_initialise_failure_releases_resources(
        settings, state, registry, monkeypatch):
    """
    Test startup reconciliation failure releases owned resources.
    """
    (
        plugin,
        manager,
        engine,
        fts,
        source,
        indexer,
        search_service
    ) = prepare_plugin_lifecycle(
        settings,
        state,
        registry,
        monkeypatch
    )

    indexer.full_sync.side_effect = RuntimeError(
        'Simulated reconciliation failure'
    )

    # WHEN: Startup reconciliation fails
    with pytest.raises(
            RuntimeError,
            match='Simulated reconciliation failure'):
        plugin.initialise()

    # THEN: The plugin does not remain initialized
    assert plugin._initialized is False
    assert plugin._indexer is None
    assert plugin._source is None
    assert plugin._fts is None

    # AND: Both event subscriptions are removed
    assert plugin.on_custom_changed not in registry.functions_list.get(
        'custom_changed', []
    )
    assert plugin.on_custom_deleted not in registry.functions_list.get(
        'custom_deleted', []
    )

    # AND: Only The Table's database resources are released
    search_service.close.assert_called_once_with()
    manager.session.remove.assert_called_once_with()
    engine.dispose.assert_called_once_with()

    # AND: The Custom manager is not closed
    registry.get('custom_manager')
    assert registry.get('custom_manager') is not None

def test_shutdown_saves_dirty_consistent_snapshot(
        settings, state, registry, monkeypatch, tmp_path):
    """Save a snapshot when the virtual library is dirty and consistent."""
    (
        plugin, manager, engine, fts, source, indexer, search_service
    ) = prepare_plugin_lifecycle(settings, state, registry, monkeypatch)

    metadata = {
        'schema_version': 1,
        'index_version': 12,
        'fts_version': 1,
        'source_fingerprint': 'test-fingerprint',
        'is_complete': True
    }

    monkeypatch.setattr(
        plugin, '_get_snapshot_metadata', lambda: metadata
    )
    monkeypatch.setattr(
        thetableplugin_module.AppLocation,
        'get_section_data_path',
        lambda section: str(tmp_path)
    )

    plugin._snapshot_dirty = True
    plugin._virtual_library_consistent = True

    plugin._save_snapshot_on_shutdown(search_service)

    search_service.virtual_library.save_snapshot.assert_called_once_with(
        str(tmp_path / 'virtual-library-snapshot.sqlite'),
        metadata
    )
    assert plugin._snapshot_dirty is False

    plugin._release_resources()


def test_shutdown_skips_clean_snapshot(
        settings, state, registry, monkeypatch):
    """Do not rewrite an unchanged snapshot."""
    (
        plugin, manager, engine, fts, source, indexer, search_service
    ) = prepare_plugin_lifecycle(settings, state, registry, monkeypatch)

    plugin._snapshot_dirty = False
    plugin._virtual_library_consistent = True

    plugin._save_snapshot_on_shutdown(search_service)

    search_service.virtual_library.save_snapshot.assert_not_called()
    plugin._release_resources()


def test_shutdown_skips_inconsistent_virtual_library(
        settings, state, registry, monkeypatch):
    """Never save a snapshot after a failed virtual-library update."""
    (
        plugin, manager, engine, fts, source, indexer, search_service
    ) = prepare_plugin_lifecycle(settings, state, registry, monkeypatch)

    plugin._snapshot_dirty = True
    plugin._virtual_library_consistent = False

    plugin._save_snapshot_on_shutdown(search_service)

    search_service.virtual_library.save_snapshot.assert_not_called()
    plugin._release_resources()


def test_shutdown_snapshot_failure_does_not_block_cleanup(
        settings, state, registry, monkeypatch, tmp_path):
    """A failed snapshot write must not prevent resource cleanup."""
    (
        plugin, manager, engine, fts, source, indexer, search_service
    ) = prepare_plugin_lifecycle(settings, state, registry, monkeypatch)

    metadata = {
        'schema_version': 1,
        'index_version': 12,
        'fts_version': 1,
        'source_fingerprint': 'test-fingerprint',
        'is_complete': True
    }

    monkeypatch.setattr(
        plugin, '_get_snapshot_metadata', lambda: metadata
    )
    monkeypatch.setattr(
        thetableplugin_module.AppLocation,
        'get_section_data_path',
        lambda section: str(tmp_path)
    )

    search_service.virtual_library.save_snapshot.side_effect = (
        OSError('Simulated snapshot failure')
    )

    plugin._snapshot_dirty = True
    plugin._virtual_library_consistent = True

    plugin.search_service = search_service
    plugin._db_manager = manager
    plugin._engine = engine

    plugin._release_resources()

    search_service.virtual_library.save_snapshot.assert_called_once()
    search_service.close.assert_called_once_with()
    manager.session.remove.assert_called_once_with()
    engine.dispose.assert_called_once_with()
    assert plugin._snapshot_dirty is False

import pytest

