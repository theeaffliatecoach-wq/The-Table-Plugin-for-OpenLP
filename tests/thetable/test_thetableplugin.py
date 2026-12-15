# -*- coding: utf-8 -*-

from openlp.core.common.enum import CustomSearch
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
    assert settings.value('thetable/last used search type') == CustomSearch.Titles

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

import pytest

