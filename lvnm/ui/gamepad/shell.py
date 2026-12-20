import time
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget
from game_manager import GameManager
from platform_profile import CURRENT_PLATFORM, Feature
from ui.gamepad.game_tab import GamepadGameTab
from ui.gamepad.hints import hint, SHELL_DEFAULT, SHELL_MENU
from ui.gamepad.scaling import px, scale_style, zoom

class GamepadShell(QWidget):
    """Controller oriented shell: pages on top, then the section menu, with controller status and button hints at the bottom."""
    # Carries the settings section to open in the desktop interface, or "" to keep its current page.
    desktop_requested = Signal(str)
    # Carries the interface to switch to and the settings section to open there.
    ui_mode_requested = Signal(str, str)
    # Seconds within which a key press or click mirrored by Steam Input counts as the same controller action and is dropped.
    MIRROR_WINDOW = 0.1
    LIBRARY_PAGE = 0
    PREFIXES_PAGE = 1
    RUNNERS_PAGE = 2
    SETTINGS_PAGE = 4

    def __init__(self, backend, parent=None):
        """Build the page stack and bottom bar, apply the gamepad style and listen to the controller backend."""
        super().__init__(parent)
        self.setObjectName("gamepadShell")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.backend = backend
        # The UI zoom this shell was built with; the main window rebuilds the shell when it changes.
        self.zoom = zoom()
        self.current_index = -1
        self.nav_focused = False
        self.nav_cursor = 0
        self.mirrored_keys = set()
        self._last_action_time = 0.0
        self._last_key = None
        self._last_key_time = 0.0
        self._mouse_press_time = None
        self._drop_mouse_release = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Page stack, filled with placeholders until each page is first opened
        self.content_stack = QStackedWidget()
        for _ in range(5):
            self.content_stack.addWidget(QWidget())
        root.addWidget(self.content_stack, 1)

        # Bottom bar
        bottom_bar = QWidget()
        bottom_bar.setObjectName("gamepadBottomBar")
        bottom_layout = QVBoxLayout(bottom_bar)
        bottom_layout.setContentsMargins(px(24), px(8), px(24), px(6))
        bottom_layout.setSpacing(px(2))
        # Section menu
        nav_row = QHBoxLayout()
        nav_row.setSpacing(px(8))
        nav_row.addStretch()
        self.nav_buttons = []
        for index, text in enumerate((self.tr("Games"), self.tr("Prefixes"), self.tr("Runners"), self.tr("Statistics"), self.tr("Settings"))):
            button = QPushButton(text)
            button.setObjectName("gamepadNavButton")
            button.setCheckable(True)
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(lambda _checked=False, target=index: self.set_page(target))
            nav_row.addWidget(button)
            self.nav_buttons.append(button)
        self.nav_buttons[self.PREFIXES_PAGE].setHidden(not CURRENT_PLATFORM.supports(Feature.PREFIXES))
        self.nav_buttons[self.RUNNERS_PAGE].setHidden(not CURRENT_PLATFORM.supports(Feature.RUNNERS))
        nav_row.addStretch()
        bottom_layout.addLayout(nav_row)
        # Controller status, page status and button hints
        info_row = QHBoxLayout()
        info_row.setSpacing(px(24))
        self.connection_label = QLabel()
        self.connection_label.setObjectName("gamepadConnection")
        info_row.addWidget(self.connection_label)
        self.status_label = QLabel()
        self.status_label.setObjectName("gamepadStatus")
        info_row.addWidget(self.status_label)
        info_row.addStretch()
        self.hints_label = QLabel()
        self.hints_label.setObjectName("gamepadHints")
        self.hints_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        info_row.addWidget(self.hints_label)
        bottom_layout.addLayout(info_row)
        root.addWidget(bottom_bar)

        # Shared style for every gamepad page
        self.setStyleSheet(scale_style("""
            QWidget#gamepadShell { background: #171619; color: #f3f0f5; }
            QWidget#gamepadGameTab { background: #171619; color: #f3f0f5; }
            QWidget#gamepadGameDetail, QWidget#gamepadSettings, QWidget#gamepadRunners, QWidget#gamepadPrefixes,
            QWidget#gamepadStatistics, QWidget#gamepadLogEntries, QWidget#gamepadEnvVars,
            QWidget#gamepadSavedataConfig, QWidget#gamepadSavedataManager { background: #171619; color: #f3f0f5; }
            QWidget#gamepadStatistics QLabel { background: transparent; }
            QWidget#gamepadStatistics QLabel#gamepadSegmentItem[on="true"] { background: #bd8cff; color: #171619; }
            QFrame#gamepadStatCard { background: #1f1d23; border-radius: 14px; }
            QLabel#gamepadStatValue { color: #f3f0f5; font-size: 30px; font-weight: 700; }
            QLabel#gamepadStatCaption { color: #9d97a3; font-size: 15px; }
            QLabel#gamepadSelectorArrow { color: #c9a4ff; font-size: 30px; font-weight: 700; padding: 0 6px; }
            QLabel#gamepadSelectorValue { color: #f3f0f5; font-size: 20px; font-weight: 700; }
            QWidget#gamepadGameDetail QLabel, QWidget#gamepadSettings QLabel, QWidget#gamepadRunners QLabel, QWidget#gamepadPrefixes QLabel,
            QWidget#gamepadEnvVars QLabel, QWidget#gamepadSavedataConfig QLabel, QWidget#gamepadSavedataManager QLabel { background: transparent; }
            QLabel#gamepadDetailTitle { color: white; font-size: 28px; font-weight: 800; }
            QLabel#gamepadDetailSubtitle { color: #aaa5ae; font-size: 16px; }
            QLabel#gamepadDetailCover { border-radius: 6px; background: #2b2731; }
            QFrame#gamepadDivider { background: #36333b; border: none; }
            QPushButton#gamepadBackButton {
                min-width: 44px; min-height: 44px; border-radius: 22px;
                background: #2b2731; color: white; font-size: 20px; border: none;
            }
            QPushButton#gamepadPlayButton {
                min-height: 48px; padding: 4px 28px; border-radius: 24px; border: none;
                background: #2d7d38; color: white; font-size: 18px; font-weight: 700;
            }
            QPushButton#gamepadPlayButton[running="true"] { background: #b33232; }
            QPushButton#gamepadPlayButton:disabled { background: #24502b; color: #b9d6bd; }
            QListWidget#gamepadCategoryList {
                background: transparent; border: none; outline: none; font-size: 19px; padding-top: 8px;
            }
            QListWidget#gamepadCategoryList::item {
                color: #e5e0e8; padding-left: 22px; margin: 2px 14px 2px 0; border-radius: 8px; border-left: 4px solid transparent;
            }
            QListWidget#gamepadCategoryList::item:selected {
                color: #c9a4ff; background: #26232b; border-left: 4px solid #bd8cff;
            }
            QListWidget#gamepadCategoryList[paneActive="true"]::item:selected {
                background: #332e39; border: 3px solid #bd8cff; border-left: 6px solid #bd8cff;
            }
            QScrollArea#gamepadRowsScroll, QWidget#gamepadRowsContent { background: transparent; border: none; }
            QFrame#gamepadRow {
                background: transparent; border: none; border-bottom: 1px solid #36333b; min-height: 44px;
            }
            QFrame#gamepadRow[controllerSelected="true"] {
                background: #2b2731; border: 3px solid #bd8cff; border-radius: 8px;
            }
            QFrame#gamepadRow[subRow="true"] { margin-left: 36px; }
            QFrame#gamepadRow[subRow="true"] QLabel#gamepadRowLabel, QFrame#gamepadRow[subRow="true"] QLabel#gamepadRowValue { font-size: 16px; }
            QLabel#gamepadRowBranch { color: #8c8792; font-size: 18px; }
            QLabel#gamepadRowLabel { color: #f3f0f5; font-size: 19px; }
            QLabel#gamepadRowLabel[danger="true"] { color: #ff7b7b; }
            QLabel#gamepadRowLabel[success="true"] { color: #4cc35a; }
            QLabel#gamepadRowLabel:disabled, QLabel#gamepadRowValue:disabled { color: #6f6a75; }
            QLabel#gamepadConnection { background: transparent; color: #bd8cff; font-weight: 600; }
            QPushButton#gamepadAltButton {
                min-height: 44px; padding: 2px 26px; border-radius: 24px; border: 2px solid #2d7d38;
                background: transparent; color: #7fd88b; font-size: 18px; font-weight: 700;
            }
            QPushButton#gamepadAltButton:disabled { border-color: #24502b; color: #4f7a55; }
            QPushButton#gamepadSecondaryButton {
                min-height: 48px; padding: 4px 28px; border-radius: 24px; border: none;
                background: #2b2731; color: white; font-size: 18px;
            }
            QWidget#gamepadGameDetail QScrollBar:vertical, QWidget#gamepadSettings QScrollBar:vertical,
            QWidget#gamepadRunners QScrollBar:vertical, QWidget#gamepadPrefixes QScrollBar:vertical,
            QWidget#gamepadAddGame QScrollBar:vertical, QWidget#gamepadStatistics QScrollBar:vertical { background: transparent; width: 8px; margin: 0; }
            QWidget#gamepadGameDetail QScrollBar::handle:vertical, QWidget#gamepadSettings QScrollBar::handle:vertical,
            QWidget#gamepadRunners QScrollBar::handle:vertical, QWidget#gamepadPrefixes QScrollBar::handle:vertical,
            QWidget#gamepadAddGame QScrollBar::handle:vertical, QWidget#gamepadStatistics QScrollBar::handle:vertical {
                background: #4a4650; border-radius: 4px; min-height: 40px;
            }
            QWidget#gamepadGameDetail QScrollBar::add-line, QWidget#gamepadGameDetail QScrollBar::sub-line,
            QWidget#gamepadSettings QScrollBar::add-line, QWidget#gamepadSettings QScrollBar::sub-line,
            QWidget#gamepadRunners QScrollBar::add-line, QWidget#gamepadRunners QScrollBar::sub-line,
            QWidget#gamepadPrefixes QScrollBar::add-line, QWidget#gamepadPrefixes QScrollBar::sub-line,
            QWidget#gamepadAddGame QScrollBar::add-line, QWidget#gamepadAddGame QScrollBar::sub-line,
            QWidget#gamepadStatistics QScrollBar::add-line, QWidget#gamepadStatistics QScrollBar::sub-line { height: 0; }
            QWidget#gamepadGameDetail QScrollBar::add-page, QWidget#gamepadGameDetail QScrollBar::sub-page,
            QWidget#gamepadSettings QScrollBar::add-page, QWidget#gamepadSettings QScrollBar::sub-page,
            QWidget#gamepadRunners QScrollBar::add-page, QWidget#gamepadRunners QScrollBar::sub-page,
            QWidget#gamepadPrefixes QScrollBar::add-page, QWidget#gamepadPrefixes QScrollBar::sub-page,
            QWidget#gamepadAddGame QScrollBar::add-page, QWidget#gamepadAddGame QScrollBar::sub-page,
            QWidget#gamepadStatistics QScrollBar::add-page, QWidget#gamepadStatistics QScrollBar::sub-page { background: transparent; }
            QLabel#gamepadRowValue { color: #c9a4ff; font-size: 18px; }
            QLabel#gamepadRowHelp { color: #9e98a4; font-size: 14px; }
            QLabel#gamepadRowLabel[accent="true"] { color: #c9a4ff; }
            QLabel#gamepadRowLabel[save="true"] { color: #4cc35a; font-weight: 700; }
            QLabel#gamepadRowLabel[save="true"]:disabled { color: #3e6b44; }
            QMenu#gamepadLibraryMenu { background: #211f25; color: #f3f0f5; border: 1px solid #36333b; border-radius: 10px; padding: 8px; font-size: 19px; }
            QMenu#gamepadLibraryMenu::item { padding: 12px 36px 12px 22px; border-radius: 8px; min-width: 300px; }
            QMenu#gamepadLibraryMenu::item:selected { background: #332e39; color: #c9a4ff; }
            QMenu#gamepadLibraryMenu::separator { height: 1px; background: #36333b; margin: 6px 10px; }
            QMenu#gamepadContextMenu::item { padding: 6px 32px 6px 16px; }
            QWidget#gamepadAddGame { background: #171619; color: #f3f0f5; }
            QWidget#gamepadAddGame QLabel { background: transparent; }
            QLabel#gamepadPrefixName { color: #f3f0f5; font-size: 19px; }
            QLabel#gamepadPrefixMeta { color: #8c8792; font-size: 13px; }
            QLabel#gamepadRunnerVersion { color: #c9a4ff; font-size: 19px; font-weight: 800; }
            QLabel#gamepadRunnerCount { color: #8c8792; font-size: 14px; }
            QLabel#gamepadRunnerInstalled { color: #7fd49a; font-size: 14px; }
            QLabel#gamepadRunnerTitle { color: white; font-size: 44px; font-weight: 800; }
            QLabel#gamepadTriggerTag { color: #8c8792; font-size: 12px; border: 1px solid #4a4650; border-radius: 5px; padding: 1px 6px; margin: 0 14px; }
            QFrame#gamepadSegment { background: #121114; border-radius: 22px; }
            QLabel#gamepadSegmentItem { color: #aaa5ae; font-size: 17px; font-weight: 600; padding: 7px 26px; border-radius: 18px; }
            QWidget#gamepadRunners QLabel#gamepadSegmentItem[on="true"] { background: #bd8cff; color: #171619; }
            QWidget#gamepadRunners QLabel#gamepadPill { color: #c9a4ff; background: #2b2731; font-size: 15px; padding: 5px 18px; border-radius: 15px; }
            QWidget#gamepadRunners QLabel#gamepadPill[on="true"] { background: #bd8cff; color: #171619; font-weight: 700; }
            QLabel#gamepadRowHeader {
                color: #9e98a4; font-size: 14px; font-weight: 700; padding: 22px 20px 6px 20px;
            }
            QListWidget#gamepadChoiceList {
                background: #1d1c20; border: 1px solid #36333b; border-radius: 10px; outline: none; font-size: 19px; padding: 8px;
            }
            QListWidget#gamepadChoiceList::item { color: #e5e0e8; padding-left: 18px; border-radius: 8px; }
            QListWidget#gamepadChoiceList::item:selected { color: white; background: #332e39; border: 3px solid #bd8cff; }
            QWidget#gamepadImagePicker { background: #171619; }
            QWidget#gamepadGameDetail QLabel#gamepadImagePreview { background: #26232b; border-radius: 8px; color: #6f6a75; }
            QListWidget#gamepadImageGrid { background: transparent; border: none; outline: none; }
            QListWidget#gamepadImageGrid::item { border-radius: 8px; padding: 4px; }
            QListWidget#gamepadImageGrid::item:selected { background: #332e39; border: 4px solid #bd8cff; }
            QLineEdit#gamepadTextEntry {
                min-height: 56px; font-size: 22px; padding: 0 14px; border-radius: 8px;
                background: #26232b; color: white; border: 3px solid #bd8cff;
            }
            QLabel#gamepadHints {
                background: transparent;
                color: #aaa5ae;
                padding: 4px;
            }
            QWidget#gamepadBottomBar { background: #121114; }
            QLabel#gamepadStatus { background: transparent; color: #d8d2dd; font-size: 15px; }
            QPushButton#gamepadNavButton {
                min-width: 120px;
                min-height: 40px;
                padding: 6px 20px;
                border: none;
                border-radius: 20px;
                background: transparent;
                color: #aaa5ae;
                font-size: 17px;
                font-weight: 600;
            }
            QPushButton#gamepadNavButton:checked {
                color: white;
                background: #2b2731;
            }
            QPushButton#gamepadNavButton[controllerSelected="true"] {
                color: white;
                background: #514660;
                border: 2px solid #bd8cff;
            }
        """))

        # Controller backend
        backend.action_pressed.connect(self._on_gamepad_action)
        backend.connection_changed.connect(self._update_connection_status)
        backend.error_changed.connect(self._update_connection_status)
        self._update_connection_status()
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, watched, event):
        """Drop mouse clicks and key presses that Steam Input mirrors from controller actions."""
        if not event.spontaneous():
            return super().eventFilter(watched, event)
        if event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease) and self.isVisible():
            return self._filter_mouse(event)
        if event.type() in (QEvent.KeyPress, QEvent.KeyRelease) and self.isVisible() and self.backend.connected:
            key = event.key()
            if key in self.mirrored_keys:
                return True
            if event.type() == QEvent.KeyPress and not event.isAutoRepeat():
                now = time.monotonic()
                if now - self._last_action_time < self.MIRROR_WINDOW:
                    self.mirrored_keys.add(key)
                    return True
                self._last_key, self._last_key_time = key, now
        return super().eventFilter(watched, event)

    def _filter_mouse(self, event) -> bool:
        """Drop a mouse click that overlaps a controller action, including its release."""
        if event.type() == QEvent.MouseButtonRelease:
            self._mouse_press_time = None
            drop, self._drop_mouse_release = self._drop_mouse_release, False
            return drop
        if self._drop_mouse_release:
            return True
        now = time.monotonic()
        if self.backend.connected and now - self._last_action_time < self.MIRROR_WINDOW:
            self._drop_mouse_release = True
            return True
        self._mouse_press_time = now
        return False

    def _is_mirrored_action(self) -> bool:
        """Whether this controller action duplicates a key press that just arrived, remembering that key."""
        now = time.monotonic()
        self._last_action_time = now
        if self._mouse_press_time is not None and now - self._mouse_press_time < self.MIRROR_WINDOW:
            self._drop_mouse_release = True
        if self._last_key is not None and now - self._last_key_time < self.MIRROR_WINDOW:
            self.mirrored_keys.add(self._last_key)
            self._last_key = None
            return True
        return False

    def _send_to_dialog(self, dialog, action):
        """Drive dialogs and menus opened from the gamepad UI with the controller by sending them the matching keys."""
        popup = dialog is QApplication.activePopupWidget()
        if popup:
            # A menu or dropdown keeps the keyboard focus on the page behind it, so send the keys to the popup itself.
            target = dialog.focusWidget() or dialog
        else:
            target = QApplication.focusWidget() or dialog
        on_button = isinstance(target, QAbstractButton)
        keys = {
            "navigate_up": Qt.Key_Backtab if on_button else Qt.Key_Up,
            "navigate_down": Qt.Key_Tab if on_button else Qt.Key_Down,
            "navigate_left": Qt.Key_Left,
            "navigate_right": Qt.Key_Right,
            "previous_tab": Qt.Key_Backtab,
            "next_tab": Qt.Key_Tab,
            "accept": Qt.Key_Space if on_button else Qt.Key_Return,
            "back": Qt.Key_Escape,
        }
        key = keys.get(action)
        if key is None:
            return
        QApplication.sendEvent(target, QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))
        release_target = target if popup else QApplication.focusWidget() or target
        QApplication.sendEvent(release_target, QKeyEvent(QEvent.KeyRelease, key, Qt.NoModifier))

    def activate(self):
        """Show the last page, or the library on first use, and focus it."""
        self.set_page(max(0, self.current_index))
        self._focus_content()

    def open_settings(self, section):
        """Show the Settings page at ``section`` (used when switching here from the desktop settings)."""
        self.set_page(self.SETTINGS_PAGE)
        self.content_stack.currentWidget().show_section(section)
        self._refresh_chrome()

    def page_state(self):
        """The open page and, on a settings panel, its category and selected row, to reopen after a rebuild."""
        widget = self.content_stack.widget(self.current_index) if self.current_index >= 0 else None
        if not getattr(widget, "categories", None) or not hasattr(widget, "show_category"):
            return self.current_index, "", None
        key = widget.categories[widget.category_list.currentRow()][0]
        row_label = widget.rows[widget.row_index].label.text() if widget.pane == "rows" and widget.rows else None
        return self.current_index, key, row_label

    def restore_page_state(self, state):
        """Open the page, category and row saved by page_state."""
        index, key, row_label = state
        self.current_index = index
        self.activate()
        if key:
            self.content_stack.currentWidget().show_category(key, row_label)
            self._refresh_chrome()

    def flush_pending_changes(self):
        """Save a game detail page that still has an autosave pending, before this shell is replaced."""
        for index in range(self.content_stack.count()):
            overlay = getattr(self.content_stack.widget(index), "_overlay", None)
            page = overlay() if overlay else None
            if hasattr(page, "_flush_autosave"):
                page._flush_autosave()

    def set_page(self, index):
        """Switch to a page, creating it on first visit, and refresh the hints."""
        if index < 0:
            return
        self._set_nav_focus(False)
        current_widget = self.content_stack.widget(index)
        if type(current_widget) is QWidget:
            new_tab = self._create_tab(index)
            if new_tab is not None:
                self.content_stack.removeWidget(current_widget)
                current_widget.deleteLater()
                self.content_stack.insertWidget(index, new_tab)
                current_widget = new_tab
                if hasattr(new_tab, "chrome_changed"):
                    new_tab.chrome_changed.connect(self._refresh_chrome)
                if hasattr(new_tab, "nav_focus_requested"):
                    new_tab.nav_focus_requested.connect(lambda: self._set_nav_focus(True))
                if hasattr(new_tab, "prefix_requested"):
                    new_tab.prefix_requested.connect(self.show_prefix)
                if hasattr(new_tab, "game_requested"):
                    new_tab.game_requested.connect(self.show_game)

        self.current_index = index
        self.nav_cursor = index
        for button_index, button in enumerate(self.nav_buttons):
            button.setChecked(button_index == index)
        self.content_stack.setCurrentIndex(index)
        if hasattr(current_widget, "refresh_active_tab"):
            current_widget.refresh_active_tab()
        self._focus_content()
        self._refresh_chrome()

    def show_prefix(self, name):
        """Switch to the Prefixes page with prefix ``name`` selected in its list."""
        self.set_page(self.PREFIXES_PAGE)
        prefixes = self.content_stack.currentWidget()
        prefixes.show_category(name)
        prefixes._set_pane("categories")
        self._refresh_chrome()

    def show_game(self, name):
        """Switch to the library and open the detail page of game ``name``."""
        card = GameManager.get_game(name)
        if card is None:
            return
        self.set_page(self.LIBRARY_PAGE)
        self.content_stack.currentWidget().open_detail(card)
        self._refresh_chrome()

    def _create_tab(self, index):
        """Create the page widget for a section index."""
        # Library and settings have controller-specific pages; the others reuse the desktop implementations.
        if index == 0:
            return GamepadGameTab(self.backend)
        if index == 1:
            from ui.gamepad.prefixes import GamepadPrefixes
            return GamepadPrefixes()
        if index == 2:
            from ui.gamepad.runners import GamepadRunners
            return GamepadRunners()
        if index == 3:
            from ui.gamepad.statistics import GamepadStatistics
            return GamepadStatistics()
        if index == self.SETTINGS_PAGE:
            from ui.gamepad.settings import GamepadSettings
            settings = GamepadSettings(self.window().theme_manager)
            settings.ui_mode_requested.connect(self.ui_mode_requested)
            return settings
        return None

    def _focus_content(self):
        """Give controller focus to the current page."""
        focus_controller = getattr(self.content_stack.currentWidget(), "focus_controller", None)
        if focus_controller:
            focus_controller()

    def _set_nav_focus(self, focused):
        """Move controller focus between the section menu and the page."""
        self.nav_focused = focused
        self.nav_cursor = self.current_index
        self._update_nav_cursor()
        if not focused:
            self._focus_content()
        self._refresh_chrome()

    def _step_page(self, index, offset):
        """Next section index in the offset direction, skipping the hidden sections."""
        index = (index + offset) % len(self.nav_buttons)
        while self.nav_buttons[index].isHidden():
            index = (index + offset) % len(self.nav_buttons)
        return index

    def _update_nav_cursor(self):
        """Highlight the section button under the controller cursor."""
        for index, button in enumerate(self.nav_buttons):
            selected = self.nav_focused and index == self.nav_cursor
            if button.property("controllerSelected") != selected:
                button.setProperty("controllerSelected", selected)
                button.style().unpolish(button)
                button.style().polish(button)

    def _refresh_chrome(self):
        """Update the bottom bar hints and status from the current page."""
        widget = self.content_stack.currentWidget()
        if self.nav_focused:
            hints = hint(SHELL_MENU)
        else:
            hints_provider = getattr(widget, "gamepad_hints", None)
            hints = hints_provider() if hints_provider else hint(SHELL_DEFAULT)
        status_provider = getattr(widget, "gamepad_status", None)
        self.hints_label.setText(hints)
        self.status_label.setText(status_provider() if status_provider else "")

    def _update_connection_status(self, *_args):
        """Show the connected controller name or why none is available."""
        if not self.backend.connected:
            self.mirrored_keys.clear()
        if self.backend.connected:
            self.connection_label.setText(self.tr("🎮 {0}").format(self.backend.gamepad_name))
        elif self.backend.error:
            self.connection_label.setText(self.tr("Controller unavailable: {0}").format(self.backend.error))
        else:
            self.connection_label.setText(self.tr("🎮 No controller found"))

    def _on_gamepad_action(self, action: str):
        """Route a controller action to an open dialog, the section menu or the current page."""
        if not self.isVisible() or self._is_mirrored_action():
            return
        dialog = QApplication.activePopupWidget() or QApplication.activeModalWidget()
        if dialog is not None and dialog is not self.window():
            handler = getattr(dialog, "handle_gamepad_action", None)
            if handler:
                handler(action)
            else:
                self._send_to_dialog(dialog, action)
            return
        # LB/RB cycle through the sections
        if action in ("previous_tab", "next_tab"):
            offset = -1 if action == "previous_tab" else 1
            self.set_page(self._step_page(self.current_index, offset))
            return
        # While the section menu has focus, move along it, open a section or return to the page
        if self.nav_focused:
            if action in ("navigate_left", "navigate_right"):
                offset = -1 if action == "navigate_left" else 1
                self.nav_cursor = self._step_page(self.nav_cursor, offset)
                self._update_nav_cursor()
            elif action == "accept":
                self.set_page(self.nav_cursor)
            elif action in ("navigate_up", "back"):
                self._set_nav_focus(False)
            return

        # Let the page handle it, or move down into the section menu
        handler = getattr(self.content_stack.currentWidget(), "handle_gamepad_action", None)
        if handler:
            handler(action)
        elif action == "navigate_down":
            self._set_nav_focus(True)
