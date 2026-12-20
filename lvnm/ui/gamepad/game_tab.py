import logging
import config
import shiboken6
from PySide6.QtCore import QPoint, QSettings, Qt, Signal
from PySide6.QtWidgets import QMenu, QStackedWidget, QVBoxLayout, QWidget
from game_manager import GameManager
from platform_profile import CURRENT_PLATFORM, Feature
from prefix_manager import PrefixManager
from settings_manager import SettingsManager
from timetracker.log_manager import LogManager
from ui.game_tab import GameTab
from ui.gamepad import file_browser
from ui.gamepad.category_carousel import AddGameTile, CategoryCarousel, is_add_tile
from ui.gamepad.game_actions import GamepadGameActions
from ui.gamepad.hints import hint, LIBRARY_ADD_TILE, LIBRARY_GAME
from ui.gamepad.scaling import zoom

logger = logging.getLogger(__name__)

class GamepadGameTab(QWidget):
    """Controller library: one category row at a time, with a non-modal detail page."""
    chrome_changed = Signal()
    nav_focus_requested = Signal()

    SORT_OPTIONS = (("Latest Played", "latest"), ("Total Playtime", "playtime"), ("Prefix", "prefix"), ("Name", "name"))

    def __init__(self, backend, parent=None):
        """Restore the saved sort order and build the carousel inside a page stack."""
        super().__init__(parent)
        self.setObjectName("gamepadGameTab")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.backend = backend
        self.user_settings = SettingsManager()
        saved_sort = self.user_settings.get(config.USER_CONF_SORT_BY_LIST, "latest")
        self.sort_index = next((index for index, (_text, value) in enumerate(self.SORT_OPTIONS) if value == saved_sort), 0)
        self.detail = None
        self.add_page = None
        self._sidebar_engine = None
        self.actions = GamepadGameActions(self)
        self.actions.changed.connect(self.refresh_active_tab)
        self.actions.process_manager.game_started.connect(self._running_state_changed)
        self.actions.process_manager.game_stopped.connect(self._running_state_changed)

        # Page stack holding the library and the detail or add pages
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.screen_stack = QStackedWidget()
        root.addWidget(self.screen_stack)

        # Library carousel
        self.carousel = CategoryCarousel()
        self.carousel.activated.connect(self.open_detail)
        self.carousel.context_requested.connect(self._show_card_context_menu)
        self.carousel.current_changed.connect(lambda _card: self.chrome_changed.emit())
        self.library_page = self.carousel
        self.screen_stack.addWidget(self.carousel)

    def _sort_value(self):
        """Key of the current sort order."""
        return self.SORT_OPTIONS[self.sort_index][1]

    def refresh_active_tab(self):
        """Group the games by label, sort them and reload the carousel."""
        if self.screen_stack.currentWidget() is not self.library_page:
            return
        self.carousel.zoom = zoom()
        selected_name = self.current_game_name()
        category_name = self.carousel.current_category_name()
        # Group games by label, unknown labels go to uncategorized
        cards = list(GameManager.list_games().values())
        labels = self.user_settings.get(config.USER_CONF_SAVED_LABELS, [])
        groups = {label: [] for label in labels}
        groups[""] = []
        for card in cards:
            groups[card.label if card.label in groups else ""].append(card)

        # Sort each group
        sort_value = self._sort_value()
        log_manager = LogManager() if sort_value == "playtime" else None
        for group_cards in groups.values():
            if sort_value == "name":
                group_cards.sort(key=lambda card: card.name.lower())
            elif sort_value == "prefix":
                group_cards.sort(key=lambda card: (card.prefix.lower(), card.name.lower()))
            elif sort_value == "playtime":
                group_cards.sort(key=lambda card: log_manager.get_total_app_playtime(log_manager.get_log_name_from_path(card)), reverse=True)
            else:
                group_cards.sort(key=lambda card: card.last_played or "0", reverse=True)

        uncategorized = self.tr("Uncategorized") if labels else self.tr("All games")
        ordered_labels = GameTab.get_ordered_labels(QSettings(str(config.UI_SETTINGS), QSettings.IniFormat), labels)
        # A label without games shows an "Add game" card; "Uncategorized" only when it is the only category.
        categories = [(label, groups[label] or [AddGameTile(label)]) for label in ordered_labels]
        categories.append((uncategorized, groups[""] or ([] if categories else [AddGameTile("")])))
        self.carousel.set_categories(categories, selected_name, category_name)
        self.carousel.set_running(card.name for card in cards if self.actions.process_manager.is_game_running(card.name))
        self.chrome_changed.emit()

    def _overlay(self):
        """The detail or add-game page when one is shown over the library."""
        widget = self.screen_stack.currentWidget()
        return widget if widget is not self.library_page else None

    def focus_controller(self):
        """Give focus to the open overlay page, otherwise to the carousel."""
        if self._overlay():
            self._overlay().focus_controller()
        else:
            self.carousel.setFocus(Qt.OtherFocusReason)

    def gamepad_hints(self):
        """Controller hints for the overlay page, the add tile or a game."""
        if self._overlay():
            return self._overlay().gamepad_hints()
        if is_add_tile(self.current_card()):
            return hint(LIBRARY_ADD_TILE)
        return hint(LIBRARY_GAME)

    def gamepad_status(self):
        """Show the current sort order in the bottom bar."""
        if self._overlay():
            return ""
        return self.tr("Sort: {0}").format(self.tr(self.SORT_OPTIONS[self.sort_index][0]))

    def current_card(self):
        """Card selected in the carousel."""
        return self.carousel.current_card()

    def current_game_name(self):
        """Name of the selected game, or empty."""
        card = self.current_card()
        return card.name if card else ""

    def _show_card_context_menu(self, card, global_position):
        """Show mouse-only card actions without changing controller bindings."""
        if is_add_tile(card):
            return
        menu = QMenu(self)
        menu.setObjectName("gamepadContextMenu")
        running = self.actions.process_manager.is_game_running(card.name)
        play_action = menu.addAction(self.tr("Stop") if running else self.tr("Play"))
        detail_action = menu.addAction(self.tr("Detail"))
        actions_menu = menu.addMenu(self.tr("Actions"))
        actions_menu.setObjectName("gamepadContextMenu")
        action_callbacks = {}

        def add_action(text, callback):
            action = actions_menu.addAction(text)
            action_callbacks[action] = callback

        # Actions submenu
        add_action(self.tr("Show logs"), lambda: self.actions.show_logs(card))
        add_action(self.tr("Browse files"), lambda: self.actions.browse_files(card))
        if PrefixManager.is_wine_game(card):
            add_action(self.tr("Open texthooker"), lambda: self.actions.open_texthooker(card))
        actions_menu.addSeparator()
        add_action(self.tr("Desktop shortcut"), lambda: self.actions.desktop_shortcut(card))
        if CURRENT_PLATFORM.supports(Feature.STEAM_SHORTCUTS):
            add_action(self.tr("Steam shortcut"), lambda: self.actions.steam_shortcut(card))
        add_action(self.tr("Export"), lambda: self.actions.export(card))
        add_action(self.tr("Duplicate"), lambda: self.actions.duplicate(card))
        actions_menu.addSeparator()
        add_action(self.tr("Delete"), lambda: self.actions.delete(card))

        # Run the chosen action
        selected = menu.exec(global_position)
        if selected == play_action:
            self.actions.toggle_game(card)
        elif selected == detail_action:
            self.open_detail(card)
        elif selected in action_callbacks:
            action_callbacks[selected]()

    def open_detail(self, card):
        """Open the detail page for a game, or the add page for an add tile."""
        if not card:
            return
        if is_add_tile(card):
            self.open_add_game(card.label)
            return
        # The detail page pulls in the VNDB/SteamGridDB clients; keep that off the startup path.
        from ui.gamepad.game_detail import GamepadGameDetail

        if self.detail is not None:
            self.screen_stack.removeWidget(self.detail)
            self.detail.deleteLater()
        self.detail = GamepadGameDetail(card, self.backend, self)
        self.detail.hints_changed.connect(self.chrome_changed)
        self.detail.back_requested.connect(self.close_detail)
        self.detail.reload_requested.connect(self._reload_detail)
        self.screen_stack.addWidget(self.detail)
        self.screen_stack.setCurrentWidget(self.detail)
        self.detail.focus_controller()
        self.chrome_changed.emit()

    def close_detail(self):
        """Return from the detail page to the library, keeping that game selected."""
        name = self.detail.card.name if self.detail else ""
        self.screen_stack.setCurrentWidget(self.library_page)
        self.refresh_active_tab()
        if name:
            self.carousel.select_name(name)
        self.carousel.setFocus(Qt.OtherFocusReason)
        self.chrome_changed.emit()

    # ----- adding and importing games -----

    def _show_library_menu(self):
        """Start button: library actions. The shell drives the popup with the controller like any dialog."""
        menu = QMenu(self)
        menu.setObjectName("gamepadLibraryMenu")
        add_action = menu.addAction(self.tr("＋  Add game"))
        import_action = menu.addAction(self.tr("Import game from file…"))
        menu.addSeparator()
        sort_action = menu.addAction(self.tr("Sort by…  (now: {0})").format(self.tr(self.SORT_OPTIONS[self.sort_index][0])))
        refresh_action = menu.addAction(self.tr("Refresh library"))
        selected = self._exec_menu(menu, add_action)
        if selected == add_action:
            card = self.current_card()
            self.open_add_game(card.label if card else "")
        elif selected == import_action:
            self._import_game()
        elif selected == sort_action:
            self._show_sort_menu()
        elif selected == refresh_action:
            self.refresh_active_tab()

    def _import_game(self):
        """Pick an exported game .json with the gamepad file browser, then review it on the import page, shown where the add page goes."""
        path = file_browser.get_open_file_name(self, self.tr("Import Game"), name_filter=self.tr("JSON Files (*.json)"))
        if not path:
            return
        logger.debug(f"Loaded import file: '{path}'")
        from ui.gamepad.import_game import GamepadImportGame
        self._close_add_page()
        self.add_page = GamepadImportGame(path)
        self.add_page.hints_changed.connect(self.chrome_changed)
        self.add_page.cancelled.connect(self._cancel_add_game)
        self.add_page.imported.connect(self._game_added)
        self.screen_stack.addWidget(self.add_page)
        self.screen_stack.setCurrentWidget(self.add_page)
        self.add_page.focus_controller()
        self.chrome_changed.emit()

    def _show_sort_menu(self):
        """Every sort order at once, the current one ticked and selected."""
        menu = QMenu(self)
        menu.setObjectName("gamepadLibraryMenu")
        actions = []
        for index, (text, _value) in enumerate(self.SORT_OPTIONS):
            label = self.tr(text) + ("   ✓" if index == self.sort_index else "")
            actions.append(menu.addAction(label))
        selected = self._exec_menu(menu, actions[self.sort_index])
        if selected in actions:
            self._set_sort(actions.index(selected))

    def _exec_menu(self, menu, active_action):
        """Show a menu centred on the library with active_action selected"""
        menu.setActiveAction(active_action)
        size = menu.sizeHint()
        return menu.exec(self.mapToGlobal(self.rect().center()) - QPoint(max(size.width(), 360) // 2, size.height() // 2))

    def keyPressEvent(self, event):
        """Open the library menu with F1, like Start on a controller."""
        if event.key() == Qt.Key_F1 and not self._overlay():
            self._show_library_menu()
            event.accept()
        else:
            super().keyPressEvent(event)

    def _sidebar(self):
        """Hidden desktop sidebar used to save new games; kept alive so its cover download can finish."""
        if self._sidebar_engine is None:
            from ui.game_sidebar import GameSidebar
            self._sidebar_engine = GameSidebar(self)
            self._sidebar_engine.hide()
            # Update cover after it finished DL
            self._sidebar_engine.on_metadata_updated = self._new_game_metadata_updated
        return self._sidebar_engine

    def _new_game_metadata_updated(self, name):
        """Show the cover the hidden sidebar downloaded on the open detail page, and keep its autosave from writing the old one back."""
        if self.detail is not None and shiboken6.isValid(self.detail) and self.detail.card.name == name:
            self.detail.reload_metadata()
        elif self.screen_stack.currentWidget() is self.library_page:
            self.refresh_active_tab()

    def open_add_game(self, label=""):
        """Show the add game page for the given label."""
        from ui.gamepad.add_game import GamepadAddGame
        self._close_add_page()
        self.add_page = GamepadAddGame(self._sidebar, label)
        self.add_page.hints_changed.connect(self.chrome_changed)
        self.add_page.cancelled.connect(self._cancel_add_game)
        self.add_page.added.connect(self._game_added)
        self.screen_stack.addWidget(self.add_page)
        self.screen_stack.setCurrentWidget(self.add_page)
        self.add_page.focus_controller()
        self.chrome_changed.emit()

    def _close_add_page(self):
        """Remove the add or import page if one exists."""
        if self.add_page is not None:
            self.screen_stack.removeWidget(self.add_page)
            self.add_page.deleteLater()
            self.add_page = None

    def _cancel_add_game(self):
        """Close the add or import page and return to the library."""
        self.screen_stack.setCurrentWidget(self.library_page)
        self._close_add_page()
        self.refresh_active_tab()
        self.carousel.setFocus(Qt.OtherFocusReason)
        self.chrome_changed.emit()

    def _game_added(self, name):
        """Open the new game's detail page once it has been added."""
        self._close_add_page()
        card = GameManager.get_game(name)
        if card:
            self.open_detail(card)
        else:
            self._cancel_add_game()

    def _reload_detail(self, name):
        """Recreate the detail page for a game after it was renamed or changed."""
        card = GameManager.get_game(name)
        if card:
            self.open_detail(card)

    def _run_selected(self):
        """Launch or stop the selected game."""
        card = self.current_card()
        if card and not is_add_tile(card):
            self.actions.toggle_game(card)

    def _running_state_changed(self, _name):
        """Update the running badges when a game starts or stops."""
        cards = [card for _category, cards in self.carousel.categories for card in cards]
        self.carousel.set_running(card.name for card in cards if self.actions.process_manager.is_game_running(card.name))

    def _cycle_sort(self):
        """Switch to the next sort order."""
        self._set_sort((self.sort_index + 1) % len(self.SORT_OPTIONS))

    def _set_sort(self, index):
        """Save the sort order and reload the library."""
        self.sort_index = index
        self.user_settings.set(config.USER_CONF_SORT_BY_LIST, self._sort_value())
        self.refresh_active_tab()

    def handle_gamepad_action(self, action: str):
        """Route a controller action to the overlay page or the carousel."""
        if self._overlay():
            self._overlay().handle_gamepad_action(action)
            return
        if action == "menu":
            self._show_library_menu()
            return
        if action == "navigate_left":
            self.carousel.move(-1)
        elif action == "navigate_right":
            self.carousel.move(1)
        elif action == "navigate_up":
            self.carousel.change_category(-1)
        elif action == "navigate_down":
            self.carousel.change_category(1)
        elif action in ("previous_section", "next_section"):
            page = self.carousel.page_size()
            self.carousel.move(-page if action == "previous_section" else page)
        elif action == "accept":
            self.open_detail(self.current_card())
        elif action == "primary_action":
            self._run_selected()
        elif action == "secondary_action":
            self._cycle_sort()
        elif action == "back":
            self.nav_focus_requested.emit()
