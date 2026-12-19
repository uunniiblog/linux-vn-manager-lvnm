import logging
import config
from PySide6.QtCore import QRectF, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, 
    QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMenu,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, 
    QStyle, QStyledItemDelegate, QVBoxLayout, QWidget
)
from game_manager import GameManager
from model.game_card import GameCard
from platform_profile import IS_WINDOWS, Feature
from prefix_manager import PrefixManager
from settings_manager import SettingsManager
from steamgrid_manager import SteamGridDbCoverWorker, SteamGridDbManager
from system_utils import SystemUtils
from timetracker.log_manager import LogManager
from vndb_manager import VndbManager, VndbWorker
from ui.cover_grid import theme
from ui.cover_grid.game_actions import CoverGridGameActions
from ui.advanced_settings_dialog import AdvancedSettingsDialog
from ui.game_list_item import AddLabelDialog
from ui.game_tab import GameTab
from ui.image_management_dialog import ImageManagementDialog

COVER_PATH_ROLE = int(Qt.UserRole) + 1
# Marks the "Add game" card shown at the end of each label.
ADD_GAME_ROLE = int(Qt.UserRole) + 2
logger = logging.getLogger(__name__)

class CoverGridGameTab(QWidget):
    """Controller library with grouped grids and a non-modal detail page."""

    BASE_CARD_SIZE = QSize(190, 290)
    BASE_COVER_SIZE = QSize(150, 220)
    DEFAULT_CARD_SCALE = 1.4
    SORT_OPTIONS = (("Latest Played", "latest"), ("Total Playtime", "playtime"), ("Prefix", "prefix"), ("Name", "name"))

    def __init__(self, backend, parent=None):
        """Build the header with the play, sort and search controls and the scrollable label sections."""
        super().__init__(parent)
        self.setObjectName("gamepadGameTab")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.backend = backend
        self.user_settings = SettingsManager()
        self.zoom = self._read_zoom()
        self.grid_size = self._read_grid_size()
        self.sections = []
        self.selected_section = -1
        self.selected_row = -1
        self.detail = None
        self.running = set()
        # Cover and metadata downloads; kept here so leaving a detail page does not destroy a running thread.
        self._metadata_workers = []
        # Label order is shared with the desktop library.
        self.ui_settings = QSettings(str(config.UI_SETTINGS), QSettings.IniFormat)
        self.actions = CoverGridGameActions(self)
        self.actions.changed.connect(self.refresh_active_tab)
        self.actions.process_manager.game_started.connect(self._running_state_changed)
        self.actions.process_manager.game_stopped.connect(self._running_state_changed)

        # Page stack holding the library and the detail page
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.screen_stack = QStackedWidget()
        root.addWidget(self.screen_stack)

        # Library page
        self.library_page = QWidget()
        self.main_layout = QVBoxLayout(self.library_page)
        self.main_layout.setSpacing(round(14 * self.zoom))
        self.screen_stack.addWidget(self.library_page)

        # Header with title, edit, play, search and sort
        header = QHBoxLayout()
        title = QLabel(self.tr("Games"))
        title.setObjectName("gamepadTitle")
        self.open_selected = QPushButton(self.tr("Edit selected"))
        self.open_selected.setEnabled(False)
        self.open_selected.clicked.connect(lambda: self.open_detail(self.current_card()))
        self.play_selected = QPushButton(self.tr("▶ Play selected"))
        self.play_selected.setEnabled(False)
        self.play_selected.clicked.connect(self._run_selected)
        # Sort order
        self.sort_combo = QComboBox()
        for text, value in self.SORT_OPTIONS:
            self.sort_combo.addItem(self.tr(text), value)
        saved_sort = self.user_settings.get(config.USER_CONF_SORT_BY_LIST, "latest")
        self.sort_combo.setCurrentIndex(max(0, self.sort_combo.findData(saved_sort)))
        self.sort_combo.currentIndexChanged.connect(self._sort_changed)
        # Search, filtered shortly after typing stops
        self.search_bar = QLineEdit()
        self.search_bar.setPlaceholderText(self.tr("Search games..."))
        self.search_bar.setClearButtonEnabled(True)
        self.search_bar.setMinimumWidth(220)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(150)
        self.search_timer.timeout.connect(self.refresh_active_tab)
        self.search_bar.textChanged.connect(self.search_timer.start)
        self.search_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        self.search_shortcut.activated.connect(self.search_bar.setFocus)
        header.addWidget(title)
        header.addWidget(self.open_selected)
        header.addWidget(self.play_selected)
        header.addStretch()
        header.addWidget(self.search_bar, 1)
        header.addWidget(QLabel(self.tr("Sort:")))
        header.addWidget(self.sort_combo)
        self.main_layout.addLayout(header)

        # Scrollable label sections
        self.sections_scroll = QScrollArea()
        self.sections_scroll.setObjectName("gamepadSectionsScroll")
        self.sections_scroll.setWidgetResizable(True)
        self.sections_scroll.setFrameShape(QFrame.NoFrame)
        self.sections_content = QWidget()
        self.sections_layout = QVBoxLayout(self.sections_content)
        self.sections_layout.setContentsMargins(0, 0, 0, 0)
        self.sections_layout.setSpacing(max(10, round(16 * self.zoom)))
        self.sections_layout.setAlignment(Qt.AlignTop)
        self.sections_scroll.setWidget(self.sections_content)
        self.sections_content.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sections_content.customContextMenuRequested.connect(lambda position: self._show_library_context_menu(self.sections_content.mapToGlobal(position)))
        self.main_layout.addWidget(self.sections_scroll, 1)

        self._apply_zoom()

    def _read_zoom(self):
        """Saved UI zoom factor, at least 0.5."""
        try:
            return max(0.5, float(self.user_settings.get(config.USER_CONF_UI_ZOOM, 1.0)))
        except (TypeError, ValueError):
            return 1.0

    def _read_grid_size(self):
        """The Grid size setting: scales only the cover cards, on top of the UI zoom."""
        try:
            return max(0.3, float(self.user_settings.get(config.USER_CONF_COVER_GRID_SIZE, 1.0)))
        except (TypeError, ValueError):
            return 1.0

    def _scaled_size(self, base_size):
        """A base size scaled by the card scale."""
        return QSize(max(1, round(base_size.width() * self.card_scale)), max(1, round(base_size.height() * self.card_scale)))

    def _apply_zoom(self):
        """Recompute the card sizes and margins from the zoom and grid size."""
        self.card_scale = self.DEFAULT_CARD_SCALE * self.zoom * self.grid_size
        self.card_size = self._scaled_size(self.BASE_CARD_SIZE)
        self.cover_size = self._scaled_size(self.BASE_COVER_SIZE)
        self.card_gap = max(12, round(18 * self.card_scale))
        self.main_layout.setContentsMargins(round(32 * self.zoom), round(24 * self.zoom), round(32 * self.zoom), round(20 * self.zoom))
        self.main_layout.setSpacing(max(8, round(14 * self.zoom)))

    def _clear_sections(self):
        """Remove every label section."""
        self.sections.clear()
        while self.sections_layout.count():
            item = self.sections_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

    def refresh_active_tab(self):
        """Group the games by label, sort them and rebuild the sections, keeping the selection."""
        if self.screen_stack.currentWidget() is not self.library_page:
            return
        new_zoom, new_grid_size = self._read_zoom(), self._read_grid_size()
        if (new_zoom, new_grid_size) != (self.zoom, self.grid_size):
            self.zoom, self.grid_size = new_zoom, new_grid_size
            self._apply_zoom()

        selected_name = self.current_game_name()
        self.search_timer.stop()
        self.running.clear()
        self.running.update(name for name in GameManager.list_games() if self.actions.process_manager.is_game_running(name))
        query = self.search_bar.text().strip()
        # Group the matching games by label, unknown labels go to uncategorized
        cards = list(GameManager.list_games(name_query=query).values())
        labels = self.user_settings.get(config.USER_CONF_SAVED_LABELS, [])
        groups = {label: [] for label in labels}
        groups[""] = []
        for card in cards:
            groups[card.label if card.label in groups else ""].append(card)

        # Sort each group
        log_manager = LogManager()
        sort_value = self.sort_combo.currentData()
        for group_cards in groups.values():
            if sort_value == "name":
                group_cards.sort(key=lambda card: card.name.lower())
            elif sort_value == "prefix":
                group_cards.sort(key=lambda card: (card.prefix.lower(), card.name.lower()))
            elif sort_value == "playtime":
                group_cards.sort(key=lambda card: log_manager.get_total_app_playtime(log_manager.get_log_name_from_path(card)), reverse=True)
            else:
                group_cards.sort(key=lambda card: card.last_played or "0", reverse=True)

        # One section per label in the shared order, uncategorized last
        self._clear_sections()
        order = GameTab.get_ordered_labels(self.ui_settings, labels) + [""]
        show_headers = bool(labels)
        for label in order:
            group_cards = groups.get(label, [])
            # Skip empty labels while searching, and an empty Uncategorized when there are labels.
            if not group_cards and (query or (label == "" and show_headers)):
                continue
            expanded = self.user_settings.get(f"section_expanded_{label}", True)
            section = CoverGridLabelSection(self, label, group_cards, expanded if show_headers else True, add_placeholder=not query)
            if not show_headers:
                section.header.hide()
            self.sections.append(section)
            self.sections_layout.addWidget(section)
        self.sections_layout.addStretch(1)

        self.selected_section = -1
        self.selected_row = -1
        self.open_selected.setEnabled(False)
        self.play_selected.setEnabled(False)
        # Restore the selection, or select the first section
        restored = False
        for section_index, section in enumerate(self.sections):
            for row, card in enumerate(section.cards):
                if card.name == selected_name:
                    self._select_game(section, row)
                    restored = True
                    break
            if restored:
                break
        if not restored and self.sections:
            if show_headers:
                self._select_header(self.sections[0])
            elif self.sections[0].cards:
                self._select_game(self.sections[0], 0)
        QTimer.singleShot(0, self._update_section_geometry)

    def _update_section_geometry(self):
        """Recompute the grid layout of every section."""
        for section in self.sections:
            section.update_geometry()

    def _sort_changed(self, _index):
        """Save the sort order and reload the library."""
        self.user_settings.set(config.USER_CONF_SORT_BY_LIST, self.sort_combo.currentData())
        self.refresh_active_tab()

    def _select_header(self, section):
        """Select a section's label header."""
        try:
            self.selected_section = self.sections.index(section)
        except ValueError:
            return
        self.selected_row = -1
        self.open_selected.setEnabled(False)
        self.play_selected.setEnabled(False)
        self._update_play_selected()
        for other in self.sections:
            other.game_list.clearSelection()
            self._set_header_selected(other, other is section)
        section.header.setFocus(Qt.OtherFocusReason)
        self.sections_scroll.ensureWidgetVisible(section.header, 20, 20)

    def _select_game(self, section, row):
        """Select a card in a section and scroll it into view."""
        if row < 0 or row >= len(section.cards):
            return
        try:
            self.selected_section = self.sections.index(section)
        except ValueError:
            return
        self.selected_row = row
        self.open_selected.setEnabled(True)
        self.play_selected.setEnabled(True)
        self._update_play_selected()
        for other in self.sections:
            self._set_header_selected(other, False)
            if other is not section:
                other.game_list.clearSelection()
        section.game_list.blockSignals(True)
        section.game_list.setCurrentRow(row)
        section.game_list.blockSignals(False)
        section.game_list.setFocus(Qt.OtherFocusReason)
        QTimer.singleShot(0, lambda: self._scroll_to_game(section, row))

    @staticmethod
    def _set_header_selected(section, selected):
        """Show or hide the controller highlight on a label header."""
        header = section.header
        if header.property("controllerSelected") == selected:
            return
        header.setProperty("controllerSelected", selected)
        header.style().unpolish(header)
        header.style().polish(header)

    def focus_controller(self):
        """Give focus to the detail page, the selected header or the selected grid."""
        if self.screen_stack.currentWidget() is self.detail and self.detail:
            self.detail.back_button.setFocus(Qt.OtherFocusReason)
        elif self.selected_row < 0 and 0 <= self.selected_section < len(self.sections):
            self.sections[self.selected_section].header.setFocus(Qt.OtherFocusReason)
        elif 0 <= self.selected_section < len(self.sections):
            self.sections[self.selected_section].game_list.setFocus(Qt.OtherFocusReason)

    def _scroll_to_game(self, section, row):
        """Scroll the library so a card is visible."""
        if row < 0 or row >= section.game_list.count():
            return
        rect = section.game_list.visualItemRect(section.game_list.item(row))
        point = section.game_list.mapTo(self.sections_content, rect.center())
        self.sections_scroll.ensureVisible(point.x(), point.y(), 30, 40)

    def current_card(self):
        """Selected card, or None when a header is selected."""
        if 0 <= self.selected_section < len(self.sections):
            section = self.sections[self.selected_section]
            if 0 <= self.selected_row < len(section.cards):
                return section.cards[self.selected_row]
        return None

    def current_game_name(self):
        """Name of the selected game, or empty."""
        card = self.current_card()
        return card.name if card else ""

    def _activate_item(self, item):
        """Open the detail page of an activated card."""
        if item:
            self.open_detail(item.data(Qt.UserRole))

    def _show_card_context_menu(self, section, position):
        """Show mouse-only card actions without changing controller bindings."""
        item = section.game_list.itemAt(position)
        global_position = section.game_list.viewport().mapToGlobal(position)
        if item is None or item.data(ADD_GAME_ROLE):
            self._show_library_context_menu(global_position, section.label_name)
            return
        row = section.game_list.row(item)
        self._select_game(section, row)
        card = item.data(Qt.UserRole)

        menu = QMenu(section.game_list)

        def add(target_menu, text, callback):
            target_menu.addAction(text).triggered.connect(lambda _checked=False: callback())

        # Same entries and order as the desktop game list.
        platform = self.window().platform
        is_wine = PrefixManager.is_wine_game(card)
        running = self.actions.process_manager.is_game_running(card.name)
        add(menu, self.tr("Stop Game") if running else self.tr("Run Game"), lambda: self.actions.toggle_game(card))
        if is_wine and self.user_settings.get(config.USER_CONF_TEXTHOOKER, {}).get("enabled", False):
            add(menu, self.tr("Open texthooker"), lambda: self.actions.open_texthooker(card))
        add(menu, self.tr("Show Logs"), lambda: self.actions.show_logs(card))
        add(menu, self.tr("Open Detail"), lambda: self.open_detail(card))
        if platform.supports(Feature.ADVANCED_SETTINGS):
            add(menu, self.tr("Advanced Settings"), lambda: self.open_advanced_settings(card))
        add(menu, self.tr("Manage Images"), lambda: self.open_image_management(card))
        add(menu, self.tr("Browse Files"), lambda: self.actions.browse_files(card))
        add(menu, self.tr("Refresh List"), self.refresh_active_tab)

        # Label submenu
        label_menu = menu.addMenu(self.tr("Label"))
        for label in self.user_settings.get(config.USER_CONF_SAVED_LABELS, []):
            action = label_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(label == card.label)
            action.triggered.connect(lambda _checked=False, label=label: self.toggle_label(card, label))
        label_menu.addSeparator()
        add(label_menu, self.tr("Add new label..."), lambda: self.add_label_to_game(card))

        menu.addSeparator()
        # Wine tools submenu
        if is_wine:
            wine_menu = menu.addMenu(self.tr("Wine Features"))
            add(wine_menu, self.tr("Open Regedit"), lambda: self.actions.run_wine_utility(card, "regedit"))
            add(wine_menu, self.tr("Open Winecfg"), lambda: self.actions.run_wine_utility(card, "winecfg"))
            add(wine_menu, self.tr("Open Winefile"), lambda: self.actions.run_wine_utility(card, "winefile"))
            add(wine_menu, self.tr("Open windows cmd"), lambda: self.actions.run_wine_utility(card, "wineconsole"))
            add(wine_menu, self.tr("Open Bash Terminal"), lambda: self.actions.open_bash(card))
            menu.addSeparator()

        # Shortcuts and management
        add(menu, self.tr("Desktop Shortcut"), lambda: self.actions.desktop_shortcut(card))
        if platform.supports(Feature.STEAM_SHORTCUTS):
            add(menu, self.tr("Steam Shortcut"), lambda: self.actions.steam_shortcut(card))
        menu.addSeparator()
        add(menu, self.tr("Export"), lambda: self.actions.export(card))
        add(menu, self.tr("Duplicate"), lambda: self.actions.duplicate(card))
        add(menu, self.tr("Delete"), lambda: self.actions.delete(card))
        menu.addSeparator()
        add(menu, self.tr("Import game..."), self.import_game)

        menu.exec(global_position)

    def toggle_label(self, card, label):
        """Assign ``label`` to the game, or remove it when the game already has it, like the desktop label menu."""
        card.label = "" if card.label.strip() == label.strip() else label
        GameManager.update_game(card.name, card.to_dict())
        self.refresh_active_tab()

    def add_label_to_game(self, card):
        """Ask for a new label, save it and assign it to the game."""
        dialog = AddLabelDialog(self)
        if dialog.exec() != QDialog.Accepted or not dialog.get_label_name():
            return
        label = dialog.get_label_name().strip()
        saved_labels = self.user_settings.get(config.USER_CONF_SAVED_LABELS, [])
        if label not in saved_labels:
            self.user_settings.set(config.USER_CONF_SAVED_LABELS, saved_labels + [label])
        card.label = label
        GameManager.update_game(card.name, card.to_dict())
        self.refresh_active_tab()

    def open_advanced_settings(self, card):
        """Open the desktop advanced settings dialog for a game."""
        current_card = GameManager.get_game(card.name)
        prefix_type = PrefixManager.get_all_prefixes().get(current_card.prefix, {}).get("type", "wine")
        dialog = AdvancedSettingsDialog(prefix_type, current_card, self, platform=self.window().platform)
        if dialog.exec() == QDialog.Accepted:
            GameManager.update_game(card.name, current_card.to_dict())
            self.refresh_active_tab()

    def open_image_management(self, card):
        """Open the desktop image management dialog for a game."""
        dialog = ImageManagementDialog(GameManager.get_game(card.name), self)
        if dialog.exec() == QDialog.Accepted and dialog.image_updates:
            GameManager.update_game(card.name, dialog.image_updates)
            self.refresh_active_tab()

    def _show_library_context_menu(self, global_position, label=""):
        """Show the add, import and refresh menu."""
        menu = QMenu(self)
        add_action = menu.addAction(self.tr("Add game"))
        import_action = menu.addAction(self.tr("Import game..."))
        menu.addSeparator()
        refresh_action = menu.addAction(self.tr("Refresh list"))
        selected = menu.exec(global_position)
        if selected == add_action:
            self.open_add_game(label)
        elif selected == import_action:
            self.import_game()
        elif selected == refresh_action:
            self.refresh_active_tab()

    def _show_label_context_menu(self, section, global_position):
        """Reorder or delete a label, like the desktop label headers; Uncategorized only has the library actions."""
        menu = QMenu(self)
        move_up_action = move_down_action = delete_action = None
        # Reorder and delete, only for real labels
        if section.label_name:
            ordered_labels = GameTab.get_ordered_labels(self.ui_settings, self.user_settings.get(config.USER_CONF_SAVED_LABELS, []))
            position = ordered_labels.index(section.label_name)
            move_up_action = menu.addAction(self.tr("Move Up"))
            move_up_action.setEnabled(position > 0)
            move_down_action = menu.addAction(self.tr("Move Down"))
            move_down_action.setEnabled(position < len(ordered_labels) - 1)
            menu.addSeparator()
            delete_action = menu.addAction(self.tr("Delete Label: {0}").format(section.label_name))
            menu.addSeparator()
        add_action = menu.addAction(self.tr("Add game"))
        import_action = menu.addAction(self.tr("Import game..."))
        refresh_action = menu.addAction(self.tr("Refresh list"))
        selected = menu.exec(global_position)
        if selected is None:
            return
        if selected == move_up_action:
            self.move_label(section.label_name, -1)
        elif selected == move_down_action:
            self.move_label(section.label_name, 1)
        elif selected == delete_action:
            self.delete_label(section.label_name)
        elif selected == add_action:
            self.open_add_game(section.label_name)
        elif selected == import_action:
            self.import_game()
        elif selected == refresh_action:
            self.refresh_active_tab()

    def move_label(self, label_name, offset):
        """Move a label up or down in the shared label order."""
        ordered_labels = GameTab.get_ordered_labels(self.ui_settings, self.user_settings.get(config.USER_CONF_SAVED_LABELS, []))
        index = ordered_labels.index(label_name)
        ordered_labels.insert(index + offset, ordered_labels.pop(index))
        self.ui_settings.setValue(GameTab.LABEL_ORDER_SETTINGS_KEY, ordered_labels)
        self.refresh_active_tab()
        for section in self.sections:
            if section.label_name == label_name:
                self._select_header(section)

    def delete_label(self, label_name):
        """Remove the label from the saved labels and from every game that has it."""
        reply = QMessageBox.question(self, self.tr("Delete Label"), self.tr("Delete the label '{0}'? Its games move to Uncategorized.").format(label_name))
        if reply != QMessageBox.Yes:
            return
        saved_labels = [label for label in self.user_settings.get(config.USER_CONF_SAVED_LABELS, []) if label != label_name]
        self.user_settings.set(config.USER_CONF_SAVED_LABELS, saved_labels)
        GameTab.get_ordered_labels(self.ui_settings, saved_labels)
        self.user_settings.remove(f"section_expanded_{label_name}")
        for name, card in GameManager.list_games().items():
            if card.label == label_name:
                card.label = ""
                GameManager.update_game(name, card.to_dict())
        logger.info(f"Deleted label '{label_name}' and updated games.")
        self.refresh_active_tab()

    def import_game(self):
        """Pick an exported game file and import it with the desktop import dialog."""
        from ui.import_game_dialog import ImportGameDialog
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Import Game"), "", self.tr("JSON Files (*.json)"))
        if not path:
            return
        logger.debug(f"Loaded import file: '{path}'")
        dialog = ImportGameDialog(path, parent=self)
        dialog.import_finished.connect(self.refresh_active_tab)
        dialog.exec()

    def open_add_game(self, label=""):
        """Open a blank detail page that creates the game, with the desktop's new-game defaults and ``label`` already picked."""
        settings = SettingsManager()
        card = GameCard(name="", path="", prefix=config.WINDOWS_PREFIX_NAME if IS_WINDOWS else "", vndb="")
        card.label = label
        # New game defaults from the settings
        global_vars = settings.get(config.USER_CONF_GLOBAL_VARIABLES, {})
        definitions = settings.get(config.USER_CONF_ENV_VARIABLE_LIST, config.ENV_VARIABLES)
        card.envvar = {definition["key"]: definition["value"] for definition in definitions if global_vars.get(definition.get("id"))}
        gamescope_enabled = config.GAMESCOPE_INSTALLED and settings.get(config.USER_CONF_GAMESCOPE_ENABLED, False)
        card.gamescope.enabled = "true" if gamescope_enabled else "false"
        card.gamescope.parameters = settings.get(config.USER_CONF_GAMESCOPE_PARAMS, "")
        upscaler_enabled = config.RT_UPSCALING_INSTALLED and settings.get(config.USER_CONF_RT_UPSCALER_ENABLED, False)
        card.rtUpscaler.enabled = "true" if upscaler_enabled else "false"
        card.rtUpscaler.parameters = settings.get(config.USER_CONF_RT_UPSCALER_PARAMS, "")
        savedata = settings.get(config.USER_CONF_SAVEDATA, {})
        card.gdrive = savedata.get(config.USER_CONF_SAVEDATA_ENABLED, False) and savedata.get(config.USER_CONF_SAVEDATA_GDRIVE_ALL_GAMES, False)
        self.open_detail(card, creating=True)

    def _game_created(self, name):
        """Download metadata for a newly created game."""
        metadata_id = self.detail.metadata_edit.text().strip()
        if metadata_id:
            self.fetch_metadata(name, metadata_id, "")

    def _metadata_updated(self, name):
        """Copy downloaded metadata into the open detail page and reload the library."""
        card = GameManager.get_game(name)
        if card and self.detail and self.detail.card.name == name:
            # Copied into the open detail page, so its next autosave does not write the old values back.
            for field in ("cover_path", "cover_source_url", "ogtitle"):
                setattr(self.detail.card, field, getattr(card, field))
            self.detail._load_cover()
        self.refresh_active_tab()

    def fetch_metadata(self, name, metadata_id, cover_path):
        """Download the cover and metadata of a picked VNDB or SteamGridDB entry, as the desktop sidebar does after saving."""
        from ui.game_sidebar import GameSidebar
        sgdb_id = GameSidebar._get_sgdb_id(metadata_id)
        # SteamGridDB: download the cover
        if sgdb_id is not None:
            api_key = SteamGridDbManager._get_api_key()
            if not api_key:
                QMessageBox.warning(self, self.tr("No API Key"), self.tr("No SteamGridDB API key is set.\n\nPlease add your key in Settings."))
                return
            worker = SteamGridDbCoverWorker(name, sgdb_id, api_key)
            worker.cover_ready.connect(lambda game_name, path, source_url: self._sgdb_cover_ready(worker, game_name, path, source_url))
        # VNDB: download the cover and original title
        else:
            worker = VndbWorker(name, metadata_id, cover_path)
            worker.finished.connect(lambda game_name, results: self._vndb_ready(worker, game_name, results))
        self._metadata_workers.append(worker)
        worker.start()

    def _release_worker(self, worker):
        """Wait for a metadata worker to end and drop it."""
        # The result signal is sent from inside run(), so wait for the thread to end before dropping it.
        worker.wait()
        self._metadata_workers.remove(worker)

    def _vndb_ready(self, worker, name, results):
        """Store the VNDB original title and cover of a game."""
        self._release_worker(worker)
        card = GameManager.get_game(name)
        if not results or not card:
            return
        card.ogtitle = VndbManager.get_original_title(results[0])
        card.cover_path = SystemUtils.get_cover_path(cover_path=results[0].get("target_path"), vndb_id=results[0].get("id"))
        GameManager.update_game(name, card.to_dict())
        logger.info(f"Background metadata update complete for {name}")
        self._metadata_updated(name)

    def _sgdb_cover_ready(self, worker, name, cover_path, source_url):
        """Store the SteamGridDB cover of a game."""
        self._release_worker(worker)
        card = GameManager.get_game(name)
        if not cover_path or not card:
            logger.warning(f"No SteamGridDB cover was downloaded for {name}.")
            return
        card.cover_path = cover_path
        card.cover_source_url = source_url
        GameManager.update_game(name, card.to_dict())
        self._metadata_updated(name)

    def open_detail(self, card, creating=False):
        """Replace the library with the detail page of a game."""
        if not card:
            return
        # The detail page pulls in the VNDB/SteamGridDB clients; keep that off the startup path.
        from ui.cover_grid.game_detail import CoverGridGameDetail

        if self.detail is not None:
            self.screen_stack.removeWidget(self.detail)
            self.detail.deleteLater()
        self.detail = CoverGridGameDetail(card, self.backend, self, creating=creating)
        self.detail.back_requested.connect(self.close_detail)
        self.detail.game_changed.connect(self._detail_changed)
        self.detail.reload_requested.connect(self._reload_detail)
        self.detail.metadata_requested.connect(self.fetch_metadata)
        self.detail.game_created.connect(self._game_created)
        self.screen_stack.addWidget(self.detail)
        self.screen_stack.setCurrentWidget(self.detail)

    def close_detail(self):
        """Return from the detail page to the library, keeping that game selected."""
        name = self.detail.card.name if self.detail else ""
        self.screen_stack.setCurrentWidget(self.library_page)
        self.refresh_active_tab()
        if name:
            for section in self.sections:
                for row, card in enumerate(section.cards):
                    if card.name == name:
                        self._select_game(section, row)
                        return

    def _detail_changed(self, _name):
        """Nothing to do; the library reloads when the detail page closes."""
        pass

    def _reload_detail(self, name):
        """Recreate the detail page for a game after it was renamed or changed."""
        card = GameManager.get_game(name)
        if card:
            self.open_detail(card)

    def _run_selected(self):
        """Launch or stop the selected game."""
        card = self.current_card()
        if card:
            self.actions.toggle_game(card)

    def _running_state_changed(self, name):
        """Update the running badges and play button when a game starts or stops."""
        if self.actions.process_manager.is_game_running(name):
            self.running.add(name)
        else:
            self.running.discard(name)
        for section in self.sections:
            section.game_list.viewport().update()
        card = self.current_card()
        if card and card.name == name:
            self._update_play_selected()

    def _update_play_selected(self):
        """Show Play or Stop on the header button for the selected game."""
        card = self.current_card()
        running = bool(card and self.actions.process_manager.is_game_running(card.name))
        self.play_selected.setText(self.tr("■ Stop selected") if running else self.tr("▶ Play selected"))

    def _jump_section(self, delta):
        """Select the header of the previous or next section."""
        if not self.sections:
            return
        start = max(0, self.selected_section)
        target = (start + delta) % len(self.sections)
        self._select_header(self.sections[target])

    def _navigate(self, action):
        """Move the controller selection between headers and cards."""
        if not self.sections:
            return
        section = self.sections[max(0, self.selected_section)]
        # A header is selected
        if self.selected_row < 0:
            if action == "navigate_down" and section.header.isChecked() and section.cards:
                self._select_game(section, 0)
            elif action == "navigate_down" and self.selected_section + 1 < len(self.sections):
                self._select_header(self.sections[self.selected_section + 1])
            elif action == "navigate_up" and self.selected_section > 0:
                previous = self.sections[self.selected_section - 1]
                if previous.header.isChecked() and previous.cards:
                    self._select_game(previous, len(previous.cards) - 1)
                else:
                    self._select_header(previous)
            elif action in ("navigate_left", "navigate_right"):
                self._jump_section(-1 if action == "navigate_left" else 1)
            return

        # A card is selected: move within the grid, leaving it at the top or bottom
        row = self.selected_row
        columns = section.columns
        if action == "navigate_left":
            target = row - 1
        elif action == "navigate_right":
            target = row + 1
        elif action == "navigate_up":
            target = row - columns
            if target < 0:
                self._select_header(section)
                return
        else:
            target = row + columns
            if target >= len(section.cards):
                next_index = self.selected_section + 1
                if next_index < len(self.sections):
                    self._select_header(self.sections[next_index])
                return
        if 0 <= target < len(section.cards):
            self._select_game(section, target)

    def handle_gamepad_action(self, action: str):
        """Route a controller action to the detail page or the library."""
        if self.screen_stack.currentWidget() is self.detail and self.detail:
            self.detail.handle_gamepad_action(action)
            return
        if action.startswith("navigate_"):
            self._navigate(action)
        elif action == "accept":
            if self.selected_row < 0 and 0 <= self.selected_section < len(self.sections):
                section = self.sections[self.selected_section]
                section.set_expanded(not section.header.isChecked())
            else:
                self.open_detail(self.current_card())
        elif action == "primary_action":
            self._run_selected()
        elif action == "secondary_action":
            self.sort_combo.setCurrentIndex((self.sort_combo.currentIndex() + 1) % self.sort_combo.count())
        elif action == "previous_section":
            self._jump_section(-1)
        elif action == "next_section":
            self._jump_section(1)

class GameCardDelegate(QStyledItemDelegate):
    """Paint a complete cover/name/prefix card inside one scalable border."""

    def __init__(self, card_size, cover_size, card_gap, geometry_scale, text_scale, running, parent=None):
        """Store the card sizes, scales and the shared set of running games."""
        super().__init__(parent)
        # Shared with the games page, which keeps it up to date.
        self.running = running
        self.card_size = card_size
        self.cover_size = cover_size
        self.card_gap = card_gap
        self.geometry_scale = geometry_scale
        self.text_scale = text_scale
        self.cell_size = QSize(card_size.width() + card_gap, card_size.height() + card_gap)
        self._cover_cache = {}

    def sizeHint(self, option, index):
        """Size of one grid cell."""
        return self.cell_size

    def set_cell_width(self, width):
        """Change the cell width to spread the cards over the row."""
        self.cell_size.setWidth(width)

    def paint(self, painter, option, index):
        """Paint the card border, cover, running badge, name and prefix."""
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)

        selected = bool(option.state & QStyle.State_Selected)
        padding = max(7, round(10 * self.geometry_scale))
        gap = max(4, round(6 * self.geometry_scale))
        card_x = option.rect.x() + ((option.rect.width() - self.card_size.width()) / 2)
        card_y = option.rect.y() + ((option.rect.height() - self.card_size.height()) / 2)
        card_rect = QRectF(card_x, card_y, self.card_size.width(), self.card_size.height())

        colors = theme.colors
        painter.setBrush(QColor(colors["bg_sidebar_sel"] if selected else colors["bg_list"]))
        painter.setPen(QPen(
            QColor(colors["accent"] if selected else colors["border_color"]),
            max(2, round(3 * self.geometry_scale))
            if selected else max(1, round(self.geometry_scale))
        ))
        # Dashed border for the add game card
        if index.data(ADD_GAME_ROLE):
            pen = painter.pen()
            pen.setStyle(Qt.DashLine)
            painter.setPen(pen)
        painter.drawRoundedRect(card_rect, 9 * self.geometry_scale, 9 * self.geometry_scale)
        if index.data(ADD_GAME_ROLE):
            self._paint_add_game(painter, option, card_rect)
            painter.restore()
            return

        content_width = card_rect.width() - (padding * 2)
        cover_width = min(self.cover_size.width(), round(content_width))
        cover_height = self.cover_size.height()
        cover_x = card_rect.x() + ((card_rect.width() - cover_width) / 2)
        cover_y = card_rect.y() + padding
        cover_rect = QRectF(cover_x, cover_y, cover_width, cover_height)

        # Cover, cropped to fill its frame
        cover_path = index.data(COVER_PATH_ROLE)
        pixmap = self._cover_pixmap(cover_path)
        if pixmap is not None and not pixmap.isNull():
            scaled = pixmap.scaled(round(cover_width), round(cover_height), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            source_x = max(0.0, (scaled.width() - cover_width) / 2.0)
            source_y = max(0.0, (scaled.height() - cover_height) / 2.0)
            painter.drawPixmap(cover_rect, scaled, QRectF(source_x, source_y, cover_width, cover_height))

        # Running badge
        card = index.data(Qt.UserRole)
        if card and card.name in self.running:
            self._paint_running_badge(painter, option, cover_rect)
        name = card.name if card else ""
        prefix = card.prefix if card else ""
        text_x = card_rect.x() + padding
        text_width = card_rect.width() - (padding * 2)
        name_y = cover_rect.bottom() + gap

        # Game name
        name_font = QFont(option.font)
        name_font.setBold(True)
        name_font.setPointSizeF(name_font.pointSizeF() * self.text_scale)
        painter.setFont(name_font)
        painter.setPen(QColor(colors["text_highlight"]))
        name_metrics = painter.fontMetrics()
        name_text = name_metrics.elidedText(name, Qt.ElideRight, round(text_width))
        painter.drawText(QRectF(text_x, name_y, text_width, name_metrics.height()), Qt.AlignHCenter | Qt.AlignVCenter, name_text)

        # Prefix
        prefix_font = QFont(option.font)
        prefix_font.setBold(False)
        prefix_font.setPointSizeF(prefix_font.pointSizeF() * self.text_scale)
        painter.setFont(prefix_font)
        painter.setPen(QColor(colors["text_muted"]))
        prefix_metrics = painter.fontMetrics()
        prefix_text = prefix_metrics.elidedText(prefix, Qt.ElideRight, round(text_width))
        painter.drawText(QRectF(text_x, name_y + name_metrics.height(), text_width, prefix_metrics.height()), Qt.AlignHCenter | Qt.AlignVCenter, prefix_text)
        painter.restore()

    def _paint_running_badge(self, painter, option, cover_rect):
        """Green ▶ badge in the cover's corner, like the gamepad UI."""
        badge = QRectF(cover_rect.left() + 8, cover_rect.top() + 8, cover_rect.width() * 0.32, cover_rect.width() * 0.14)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#2d7d38"))
        painter.drawRoundedRect(badge, 5, 5)
        font = QFont(option.font)
        font.setBold(True)
        font.setPixelSize(max(8, round(badge.height() * 0.6)))
        painter.setFont(font)
        painter.setPen(QColor("white"))
        painter.drawText(badge, Qt.AlignCenter, "▶")

    def _paint_add_game(self, painter, option, card_rect):
        """Paint the plus sign and label of the add game card."""
        plus_font = QFont(option.font)
        plus_font.setPointSizeF(plus_font.pointSizeF() * 4 * self.text_scale)
        painter.setFont(plus_font)
        painter.setPen(QColor(theme.colors["accent"]))
        plus_rect = QRectF(card_rect.x(), card_rect.y(), card_rect.width(), card_rect.height() * 0.6)
        painter.drawText(plus_rect, Qt.AlignHCenter | Qt.AlignBottom, "+")
        text_font = QFont(option.font)
        text_font.setBold(True)
        text_font.setPointSizeF(text_font.pointSizeF() * self.text_scale)
        painter.setFont(text_font)
        painter.setPen(QColor(theme.colors["text_highlight"]))
        text_rect = QRectF(card_rect.x(), plus_rect.bottom(), card_rect.width(), painter.fontMetrics().height() * 2)
        painter.drawText(text_rect, Qt.AlignCenter, self.tr("Add game"))

    def _cover_pixmap(self, cover_path):
        """Load a cover once and cache it."""
        if not cover_path:
            return None
        if cover_path not in self._cover_cache:
            self._cover_cache[cover_path] = QPixmap(cover_path)
        return self._cover_cache[cover_path]

class CoverGridLabelSection(QFrame):
    """One full-width label header followed by its own card grid."""

    def __init__(self, owner, label_name, cards, expanded, add_placeholder=False):
        """Build the collapsible label header and the card grid with an optional add game card."""
        super().__init__(owner.sections_content)
        self.owner = owner
        self.label_name = label_name
        self.cards = cards
        self.columns = 1
        self.setObjectName("gamepadLabelSection")
        # Only as tall as the header and its grid, so short libraries do not spread the labels over the window.
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(max(6, round(8 * owner.zoom)))
        # Collapsible label header
        display_name = label_name or self.tr("Uncategorized")
        self.header = QPushButton()
        self.header.setObjectName("gamepadLabelHeader")
        self.header.setCheckable(True)
        self.header.setChecked(expanded)
        self.header.clicked.connect(self._header_clicked)
        self.header.setContextMenuPolicy(Qt.CustomContextMenu)
        self.header.customContextMenuRequested.connect(lambda position: owner._show_label_context_menu(self, self.header.mapToGlobal(position)))
        layout.addWidget(self.header)

        # Card grid
        self.game_list = QListWidget()
        self.game_list.setObjectName("gamepadGameGrid")
        self.game_list.setViewMode(QListView.IconMode)
        self.game_list.setMovement(QListView.Static)
        self.game_list.setResizeMode(QListView.Adjust)
        self.game_list.setWrapping(True)
        self.game_list.setUniformItemSizes(True)
        self.game_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.game_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.game_list.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.game_list.setSpacing(0)
        self.delegate = GameCardDelegate(
            owner.card_size,
            owner.cover_size,
            owner.card_gap,
            owner.card_scale,
            owner.DEFAULT_CARD_SCALE,
            owner.running,
            self.game_list
        )
        self.game_list.setItemDelegate(self.delegate)
        self.game_list.currentRowChanged.connect(self._current_row_changed)
        self.game_list.itemActivated.connect(self._item_activated)
        self.game_list.itemClicked.connect(self._item_clicked)
        self.game_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.game_list.customContextMenuRequested.connect(lambda position: owner._show_card_context_menu(self, position))
        layout.addWidget(self.game_list)

        # One item per game, then the add game card
        for card in cards:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, card)
            cover_path = SystemUtils.get_cover_path(card.cover_path, card.vndb)
            if cover_path:
                item.setData(COVER_PATH_ROLE, cover_path)
            self.game_list.addItem(item)
        if add_placeholder:
            item = QListWidgetItem()
            item.setData(ADD_GAME_ROLE, True)
            item.setToolTip(self.tr("Add a game to {0}").format(label_name or self.tr("Uncategorized")))
            self.game_list.addItem(item)

        self.display_name = display_name
        self.set_expanded(expanded, persist=False)

    def _header_clicked(self, checked):
        """Select the header and expand or collapse the section."""
        self.owner._select_header(self)
        self.set_expanded(checked)

    def set_expanded(self, expanded, persist=True):
        """Show or hide the grid, optionally saving the state."""
        self.header.setChecked(expanded)
        arrow = "▼" if expanded else "▶"
        self.header.setText(f"{arrow}  {self.display_name}  ({len(self.cards)})")
        self.game_list.setVisible(expanded and self.game_list.count() > 0)
        if persist:
            self.owner.user_settings.set(f"section_expanded_{self.label_name}", expanded)
        if expanded:
            self.update_geometry()

    def update_geometry(self):
        """Fit the columns and cell size to the section width and size the grid to its rows."""
        # Sized from the section width so the column count is right even before the grid is laid out
        available_width = self.contentsRect().width() - 2 * self.game_list.frameWidth()
        if available_width <= 0:
            return
        minimum_width = self.owner.card_size.width() + self.owner.card_gap
        self.columns = max(1, available_width // minimum_width)
        allowance = 4
        natural_gap = (available_width / self.columns) - self.owner.card_size.width()
        horizontal_gap = min(self.owner.card_gap * 1.5, max(self.owner.card_gap, natural_gap))
        cell_width = self.owner.card_size.width() + round(horizontal_gap)
        cell_width = min(cell_width, max(self.owner.card_size.width(), (available_width - allowance) // self.columns))
        content_width = cell_width * self.columns
        margin = max(0, (available_width - content_width - allowance) // 2)
        cell_height = self.owner.card_size.height() + self.owner.card_gap
        self.delegate.set_cell_width(cell_width)
        self.game_list.setGridSize(QSize(cell_width, cell_height))
        self.game_list.setViewportMargins(margin, 0, margin, 0)
        rows = (self.game_list.count() + self.columns - 1) // self.columns
        self.game_list.setFixedHeight(rows * cell_height + 2 if rows else 0)
        self.game_list.scheduleDelayedItemsLayout()

    def resizeEvent(self, event):
        """Recompute the grid when the width changes."""
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.update_geometry()

    def _item_activated(self, item):
        """Open the detail page, or add a game from the add card."""
        if item.data(ADD_GAME_ROLE):
            self.owner.open_add_game(self.label_name)
        else:
            self.owner._activate_item(item)

    def _item_clicked(self, item):
        """Add a game when the add card is clicked."""
        if item.data(ADD_GAME_ROLE):
            self.owner.open_add_game(self.label_name)

    def _current_row_changed(self, row):
        """Report the selected card to the games page."""
        if row >= 0:
            self.owner._select_game(self, row)
