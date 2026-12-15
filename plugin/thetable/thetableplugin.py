# -*- coding: utf-8 -*-

##########################################################################
# OpenLP - Open Source Lyrics Projection                                 #
# ---------------------------------------------------------------------- #
# The Table - Standalone Custom Slide Search Plugin                     #
##########################################################################
"""
The :mod:`thetableplugin` module contains the The Table plugin class.
"""

import logging

from openlp.core.common.enum import CustomSearch
from openlp.core.common.i18n import translate
from openlp.core.common.registry import Registry
from openlp.core.db.manager import DBManager
from openlp.core.state import State
from openlp.core.lib import build_icon
from openlp.core.ui.icons import UiIcons
from openlp.core.lib.plugin import Plugin, PluginStatus, StringContent

from contrib.plugins.thetable.lib.db import init_schema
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
            'thetable/last used search type': CustomSearch.Titles,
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

        State().add_service(self.name, self.weight, is_plugin=True)
        State().update_pre_conditions(self.name, self.check_pre_conditions())

        log.info('The Table plugin loaded')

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
            self._db_manager = DBManager('thetable', init_schema)

            if self._db_manager.session is None:
                raise RuntimeError(
                    'The Table database session could not be initialized.'
                )

            self._engine = self._db_manager.session.get_bind()

            self._fts = TheTableFTS()
            if not self._fts.initialize(self._engine):
                log.warning(
                    'The Table is using its LIKE search fallback because '
                    'SQLite FTS5 is unavailable.'
                )

            self._source = CustomSlideSource(custom_manager)
            self._indexer = TheTableIndexer(
                self._db_manager,
                self._source
            )
            self.search_service = TheTableSearch(
                self._db_manager,
                self._fts
            )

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

            if self._indexer.is_index_current():
                log.info(
                    'The Table index is current; skipping full reconciliation.'
                )
            else:
                sync_result = self._indexer.full_sync()
                log.info(
                    'The Table startup reconciliation completed: '
                    '%s indexed, %s stale records removed.',
                    sync_result['indexed'],
                    sync_result['deleted']
                )

            # Hydrate the in-memory search library only after the persistent
            # index has been reconciled with the Custom Slides source.
            library_result = self.search_service.load_library()

            log.info(
                'The Table virtual library hydrated: '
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

    def on_custom_changed(self, custom_slide_id):
        """
        Refresh one indexed document after a Custom Slide is saved.
        """
        if self._indexer is None:
            return

        try:
            # Commit the durable index update first.
            self._indexer.index_custom_slide(custom_slide_id)

            # During startup reconciliation, the virtual library may not
            # have been hydrated yet. The subsequent hydration will include
            # this document.
            if (
                self.search_service is not None
                and self.search_service.virtual_library.is_ready
            ):
                self.search_service.refresh_document(custom_slide_id)

        except Exception:
            log.exception(
                'The Table could not update Custom Slide %r',
                custom_slide_id
            )

    def on_custom_deleted(self, custom_slide_id):
        """
        Remove a deleted Custom Slide from both The Table libraries.
        """
        if self._indexer is None:
            return

        try:
            # Commit the durable deletion first.
            self._indexer.delete_custom_slide(custom_slide_id)

            if (
                self.search_service is not None
                and self.search_service.virtual_library.is_ready
            ):
                self.search_service.refresh_document(custom_slide_id)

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

        manager = self._db_manager
        engine = self._engine
        search_service = self.search_service

        self._initialized = False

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
