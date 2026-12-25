# -*- coding: utf-8 -*-

##########################################################################
# OpenLP - Open Source Lyrics Projection                                 #
# ---------------------------------------------------------------------- #
# The Table - Standalone Custom Slide Search Plugin                     #
##########################################################################
"""
The :mod:`thetableplugin` module contains the The Table plugin class.
"""
import os

import logging
import time
import threading

from collections import deque
from contrib.plugins.thetable.lib.search_mode import TheTableSearchMode
from openlp.core.common.applocation import AppLocation
from openlp.core.common.i18n import translate
from openlp.core.common.registry import Registry
from openlp.core.db.manager import DBManager
from openlp.core.state import State
from openlp.core.lib import build_icon
from openlp.core.ui.icons import UiIcons
from openlp.core.lib.plugin import Plugin, PluginStatus, StringContent

from contrib.plugins.thetable.lib.db import TheTableIndexState, init_schema
from contrib.plugins.thetable.lib.fts import TheTableFTS
from contrib.plugins.thetable.lib.indexer import TheTableIndexer
from contrib.plugins.thetable.lib.source import CustomSlideSource
from contrib.plugins.thetable.lib.search import TheTableSearch
from contrib.plugins.thetable.lib.mediaitem import TheTableMediaItem


log = logging.getLogger(__name__)


class ThetablePlugin(Plugin):
    """
    The Table provides independent search and indexing for Custom Slides.

    OpenLP's RegistryBase converts this class name to ``thetable_plugin``.
    That key must match the plugin name used by State and Plugin.
    """

    def __init__(self):
        super().__init__('thetable', TheTableMediaItem)

        self.icon_path = UiIcons().custom
        self.icon = build_icon(self.icon_path)

        self.weight = 0

        self.settings.extend_default_settings({
            'thetable/db type': 'sqlite',
            'thetable/last used search type': TheTableSearchMode.Titles,
            'thetable/status': PluginStatus.Active,
            'shortcuts/listViewThetablePreviewItem': [],
        })

        self._registry = Registry()
        self._db_manager = None
        self._engine = None
        self._fts = None
        self._source = None
        self._indexer = None
        self.search_service = None
        self._changed_registered = False
        self._deleted_registered = False
        self._initialized = False
        self._startup_events_lock = threading.Lock()
        self._startup_events_buffering = False
        self._startup_events = deque()
        self._event_lock = threading.RLock()
        self._accepting_events = True
        self._virtual_library_consistent = False
        self._snapshot_dirty = False

        State().add_service(self.name, self.weight, is_plugin=True)
        State().update_pre_conditions(self.name, self.check_pre_conditions())

        log.info('The Table plugin loaded')

    def _get_snapshot_metadata(self):
        """
        Return persistent-index metadata for virtual-library snapshots.

        Return None when the durable index is not complete enough to
        validate a snapshot.
        """
        if self._indexer is None:
            return None

        with self._indexer.session_factory() as session:
            state = session.get(TheTableIndexState, 1)

            if (
                state is None
                or not state.is_complete
                or not state.source_fingerprint
            ):
                return None

            return {
                'schema_version': state.schema_version,
                'index_version': state.index_version,
                'fts_version': state.fts_version,
                'source_fingerprint': state.source_fingerprint,
                'is_complete': state.is_complete,
            }

    def _save_snapshot_on_shutdown(self, search_service):
        """
        Persist the virtual library when it is ready, consistent and dirty.

        Snapshot failures must not prevent OpenLP from shutting down.
        """
        if (
            not self._snapshot_dirty
            or not self._virtual_library_consistent
            or search_service is None
        ):
            return

        virtual_library = search_service.virtual_library

        if not virtual_library.is_ready:
            log.warning(
                'The Table skipped snapshot saving because '
                'the virtual library is not ready.'
            )
            return

        try:
            metadata = self._get_snapshot_metadata()

            if metadata is None:
                log.warning(
                    'The Table skipped snapshot saving because '
                    'persistent index metadata is incomplete.'
                )
                return

            snapshot_path = os.path.join(
                str(AppLocation.get_section_data_path('thetable')),
                'virtual-library-snapshot.sqlite'
            )

            virtual_library.save_snapshot(snapshot_path, metadata)
            self._snapshot_dirty = False

        except Exception:
            log.exception(
                'The Table could not save its virtual-library snapshot.'
            )

    def initialise(self):
        """
        Initialise the independent database and Custom Slide index.

        The Custom plugin registers its manager during construction.
        Plugin initialization occurs after plugin construction, so the
        manager is resolved here rather than in __init__.
        """
        if self._initialized:
            return

        if not self._registry.has('custom_manager'):
            raise RuntimeError(
                'The Custom Slides manager is not registered. '
                'The Table requires the Custom Slides plugin.'
            )

        custom_manager = self._registry.get('custom_manager')
        if custom_manager is None:
            raise RuntimeError(
                'The registered Custom Slides manager is unavailable.'
            )

        try:
            phase_started = time.perf_counter()
            self._db_manager = DBManager('thetable', init_schema)
            log.info(
                'The Table startup timing: database setup %.3f s',
                time.perf_counter() - phase_started
            )

            if self._db_manager.session is None:
                raise RuntimeError(
                    'The Table database session could not be initialized.'
                )

            self._engine = self._db_manager.session.get_bind()

            phase_started = time.perf_counter()
            self._fts = TheTableFTS()
            fts_available = self._fts.initialize(self._engine)
            log.info(
                'The Table startup timing: FTS initialization %.3f s',
                time.perf_counter() - phase_started
            )
            if not fts_available:
                log.warning(
                    'The Table is using its LIKE search fallback because '
                    'SQLite FTS5 is unavailable.'
                )

            phase_started = time.perf_counter()
            self._source = CustomSlideSource(custom_manager)
            self._indexer = TheTableIndexer(
                self._db_manager,
                self._source
            )
            self.search_service = TheTableSearch(
                self._db_manager,
                self._fts
            )
            log.info(
                'The Table startup timing: service construction %.3f s',
                time.perf_counter() - phase_started
            )

            with self._event_lock:
                self._accepting_events = True

            # Buffer source events until the persistent index and virtual
            # library have both been reconciled.
            with self._startup_events_lock:
                self._startup_events.clear()
                self._startup_events_buffering = True

            # Subscribe before reconciliation so subsequent source changes
            # are reflected in the independent index.
            self._registry.register_function(
                'custom_changed',
                self.on_custom_changed
            )
            self._changed_registered = True

            self._registry.register_function(
                'custom_deleted',
                self.on_custom_deleted
            )
            self._deleted_registered = True

            phase_started = time.perf_counter()
            index_is_current = self._indexer.is_index_current()
            log.info(
                'The Table startup timing: index-current check %.3f s',
                time.perf_counter() - phase_started
            )

            if index_is_current:
                log.info(
                    'The Table index is current; skipping full reconciliation.'
                )
            else:
                phase_started = time.perf_counter()
                sync_result = self._indexer.full_sync()
                log.info(
                    'The Table startup timing: full reconciliation %.3f s',
                    time.perf_counter() - phase_started
                )
                log.info(
                    'The Table startup reconciliation completed: '
                    '%s indexed, %s stale records removed.',
                    sync_result['indexed'],
                    sync_result['deleted']
                )

            # Restore the virtual library only after the persistent index
            # has been reconciled with the Custom Slides source.
            snapshot_metadata = self._get_snapshot_metadata()
            snapshot_path = os.path.join(
                str(AppLocation.get_section_data_path('thetable')),
                'virtual-library-snapshot.sqlite'
            )

            snapshot_restored = False

            if snapshot_metadata is not None:
                phase_started = time.perf_counter()

                try:
                    snapshot_restored = (
                        self.search_service.virtual_library.restore_snapshot(
                            snapshot_path,
                            snapshot_metadata
                        ) is True
                    )
                except Exception:
                    log.exception(
                        'The Table could not restore its virtual-library '
                        'snapshot; falling back to hydration.'
                    )

                log.info(
                    'The Table startup timing: snapshot restoration %.3f s '
                    '(restored: %s)',
                    time.perf_counter() - phase_started,
                    snapshot_restored
                )
            else:
                log.warning(
                    'The Table skipped snapshot restoration because '
                    'persistent index metadata is incomplete.'
                )

            if snapshot_restored:
                virtual_library = self.search_service.virtual_library

                library_result = {
                    'documents': virtual_library.document_count,
                    'slides': virtual_library.slide_count,
                    'fts_available': virtual_library.fts_available
                }
            else:
                phase_started = time.perf_counter()
                library_result = self.search_service.load_library()

                log.info(
                    'The Table startup timing: library hydration %.3f s',
                    time.perf_counter() - phase_started
                )

            # Hydration creates a new cache that should be persisted.
            # A restored snapshot is already validated and initially clean.
            self._snapshot_dirty = not snapshot_restored

            # Apply all source changes received while the library was loading.
            phase_started = time.perf_counter()
            self._drain_startup_events()

            log.info(
                'The Table startup timing: buffered events %.3f s',
                time.perf_counter() - phase_started
            )

            log.info(
                'The Table virtual library ready: '
                '%s documents, %s slides, FTS5 available: %s.',
                library_result['documents'],
                library_result['slides'],
                library_result['fts_available']
            )

            super().initialise()
            self._initialized = True

            log.info('The Table plugin initialised')

        except Exception:
            log.exception('The Table plugin could not be initialised')
            self._release_resources()
            raise

    def _queue_startup_event(self, event_type, custom_slide_id):
        """
        Queue a Custom Slide event while startup is loading the library.

        Return True when the event was queued, otherwise False.
        """
        with self._startup_events_lock:
            if not self._startup_events_buffering:
                return False

            self._startup_events.append((event_type, custom_slide_id))
            return True

    def _apply_custom_event(self, event_type, custom_slide_id):
        """
        Apply one Custom Slide event to the persistent and virtual indexes.
        """
        try:
            if event_type == 'changed':
                self._indexer.index_custom_slide(custom_slide_id)
            elif event_type == 'deleted':
                self._indexer.delete_custom_slide(custom_slide_id)
            else:
                raise ValueError(
                    'Unsupported Custom Slide event: {!r}'.format(event_type)
                )

            if (
                self.search_service is None
                or not self.search_service.virtual_library.is_ready
            ):
                raise RuntimeError(
                    'The virtual library is unavailable while applying '
                    'a Custom Slide event.'
                )

            self.search_service.refresh_document(custom_slide_id)

        except Exception:
            self._virtual_library_consistent = False
            raise

        self._snapshot_dirty = True

    def _drain_startup_events(self):
        """
        Apply buffered source events in arrival order.

        Buffering is disabled atomically when the queue becomes empty.
        Exceptions propagate so startup cannot complete with a potentially
        inconsistent virtual library.
        """
        while True:
            with self._startup_events_lock:
                if not self._startup_events:
                    self._startup_events_buffering = False
                    self._virtual_library_consistent = True
                    return

                event_type, custom_slide_id = (
                    self._startup_events.popleft()
                )

            self._apply_custom_event(event_type, custom_slide_id)

    def on_custom_changed(self, custom_slide_id):
        """
        Refresh one indexed document after a Custom Slide is saved.
        """
        with self._event_lock:
            if not self._accepting_events or self._indexer is None:
                return

            if self._queue_startup_event('changed', custom_slide_id):
                return

            try:
                self._apply_custom_event('changed', custom_slide_id)
            except Exception:
                log.exception(
                    'The Table could not update Custom Slide %r',
                    custom_slide_id
                )

    def on_custom_deleted(self, custom_slide_id):
        """
        Remove a deleted Custom Slide from both The Table libraries.
        """
        with self._event_lock:
            if not self._accepting_events or self._indexer is None:
                return

            if self._queue_startup_event('deleted', custom_slide_id):
                return

            try:
                self._apply_custom_event('deleted', custom_slide_id)
            except Exception:
                log.exception(
                    'The Table could not remove deleted Custom Slide %r '
                    'from its index and virtual library',
                    custom_slide_id
                )

    def finalise(self):
        """
        Unsubscribe from Custom Slide events and release database resources.
        """
        try:
            super().finalise()
        finally:
            self._release_resources()

        log.info('The Table plugin finalised')

    def _release_resources(self):
        """
        Release only resources owned by The Table.

        The Custom manager and its database are never closed here.
        """
        with self._event_lock:
            self._accepting_events = False

        if self._changed_registered:
            self._registry.remove_function(
                'custom_changed',
                self.on_custom_changed
            )
            self._changed_registered = False

        if self._deleted_registered:
            self._registry.remove_function(
                'custom_deleted',
                self.on_custom_deleted
            )
            self._deleted_registered = False

        search_service = self.search_service
        self._save_snapshot_on_shutdown(search_service)

        manager = self._db_manager
        engine = self._engine

        self._initialized = False

        with self._startup_events_lock:
            self._startup_events_buffering = False
            self._startup_events.clear()

        self._virtual_library_consistent = False
        self._snapshot_dirty = False

        # Close the in-memory SQLite database before disposing the
        # persistent database resources.
        if search_service is not None:
            try:
                search_service.close()
            except Exception:
                log.exception(
                    'The Table could not close its virtual search library'
                )

        self._indexer = None
        self.search_service = None
        self._source = None
        self._fts = None
        self._db_manager = None
        self._engine = None

        if manager is not None and manager.session is not None:
            try:
                manager.session.remove()
            except Exception:
                log.exception(
                    'The Table could not remove its scoped database session'
                )

        if engine is not None:
            try:
                engine.dispose()
            except Exception:
                log.exception(
                    'The Table could not dispose its database engine'
                )

    def set_plugin_text_strings(self):
        """
        Define the translatable names and UI action strings used by OpenLP.
        """
        self.text_strings[StringContent.Name] = {
            'singular': translate(
                'TheTablePlugin',
                'Custom Slide',
                'name singular'
            ),
            'plural': translate(
                'TheTablePlugin',
                'Custom Slides',
                'name plural'
            )
        }

        self.text_strings[StringContent.VisibleName] = {
            'title': translate(
                'TheTablePlugin',
                'The Table',
                'container title'
            )
        }

        tooltips = {
            'load': translate(
                'TheTablePlugin',
                'Load a Custom Slide.'
            ),
            'import': translate(
                'TheTablePlugin',
                'Import Custom Slides.'
            ),
            'new': translate(
                'TheTablePlugin',
                'Create a new Custom Slide.'
            ),
            'edit': translate(
                'TheTablePlugin',
                'Edit the selected Custom Slide.'
            ),
            'delete': translate(
                'TheTablePlugin',
                'Delete the selected Custom Slide.'
            ),
            'preview': translate(
                'TheTablePlugin',
                'Preview the selected Custom Slide.'
            ),
            'live': translate(
                'TheTablePlugin',
                'Send the selected Custom Slide live.'
            ),
            'service': translate(
                'TheTablePlugin',
                'Add the selected Custom Slide to the service.'
            )
        }

        self.set_plugin_ui_text_strings(tooltips)
