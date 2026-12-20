import config
from PySide6.QtCore import QByteArray, QEvent, QSettings, Qt, Signal
from PySide6.QtWidgets import QApplication, QSplitter, QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget
from platform_profile import Feature
from ui.cover_grid import theme
from ui.cover_grid.game_tab import CoverGridGameTab
from ui.theme_manager import ThemeManager

# Style of the cover grid pages, filled in with the active theme palette
STYLE = """
            QWidget#gamepadShell {{ background: {bg_main}; color: {text_main}; }}
            QWidget#gamepadGameTab {{ background: {bg_main}; color: {text_main}; }}
            QWidget#gamepadGameDetail {{ background: {bg_main}; color: {text_main}; }}
            QLabel#gamepadTitle {{
                background: transparent;
                color: {text_highlight};
                font-size: 30px;
                font-weight: 800;
            }}
            QListWidget#gamepadGameGrid {{
                border: none;
                outline: none;
                background: transparent;
            }}
            QScrollArea#gamepadSectionsScroll {{
                border: none;
                background: transparent;
            }}
            QScrollArea#gamepadSectionsScroll > QWidget > QWidget {{
                background: transparent;
            }}
            QPushButton#gamepadLabelHeader {{
                min-height: 34px;
                padding: 7px 14px;
                border: 1px solid {border_color};
                border-radius: 7px;
                background: {bg_sidebar};
                color: {text_highlight};
                font-size: 16px;
                font-weight: 700;
                text-align: left;
            }}
            QPushButton#gamepadLabelHeader:focus {{
                border: 2px solid {accent};
                background: {bg_sidebar_sel};
            }}
            QPushButton#gamepadLabelHeader[controllerSelected="true"] {{
                border: 2px solid {accent};
                background: {bg_sidebar_sel};
            }}
            QLabel#gamepadDetailTitle {{
                color: {text_highlight};
                font-size: 27px;
                font-weight: 800;
            }}
            QLabel#gamepadDetailCover {{
                border: 2px solid {border_color};
                border-radius: 8px;
                background: {bg_item_cover};
                color: {text_muted};
            }}
            QLabel#gamepadDetailLayoutArt {{
                border: 2px solid {border_color};
                border-radius: 8px;
                background: {bg_item_cover};
            }}
            QPushButton#gamepadBackButton,
            QPushButton#gamepadPlayButton {{
                min-height: 38px;
                padding: 4px 18px;
                font-weight: 700;
            }}
            QPushButton#gamepadPlayButton,
            QPushButton[gamepadPlayAction="true"] {{
                background: #2d7d38;
                color: white;
            }}
            QPushButton#gamepadPlayButton[running="true"],
            QPushButton[gamepadPlayAction="true"][running="true"] {{
                background: #b33232;
                color: white;
            }}
            QPushButton#gamepadDeleteButton {{
                background: #a83232;
                color: white;
            }}
            QPushButton[gamepadAction="true"] {{
                min-height: 50px;
                font-size: 16px;
                font-weight: 600;
            }}
            QWidget#gamepadGameDetail QCheckBox {{
                min-height: 28px;
                padding: 4px 6px;
            }}
            /* The desktop theme has no spin box rules, so a disabled one fell back to a white box. */
            QWidget#gamepadGameDetail QSpinBox {{
                background-color: {bg_input};
                color: {text_main};
                border: 1px solid {border_color};
                border-radius: 4px;
                padding: 3px 6px;
            }}
            QWidget#gamepadGameDetail QSpinBox:disabled {{
                background-color: {bg_disabled};
                color: {text_disabled};
            }}
            QWidget#gamepadGameDetail QPushButton:focus,
            QWidget#gamepadGameDetail QPushButton[controllerSelected="true"] {{
                border: 3px solid {accent};
            }}
            QWidget#gamepadGameDetail QLineEdit:focus,
            QWidget#gamepadGameDetail QComboBox:focus,
            QWidget#gamepadGameDetail QSpinBox:focus,
            QWidget#gamepadGameDetail QLineEdit[controllerSelected="true"],
            QWidget#gamepadGameDetail QComboBox[controllerSelected="true"],
            QWidget#gamepadGameDetail QSpinBox[controllerSelected="true"] {{
                border: 3px solid {accent};
                background: {bg_sidebar_sel};
            }}
            QWidget#gamepadGameDetail QCheckBox:focus,
            QWidget#gamepadGameDetail QCheckBox[controllerSelected="true"] {{
                border: 2px solid {accent};
                border-radius: 5px;
                background: {bg_sidebar_sel};
            }}
            QScrollArea#gamepadActionsScroll {{
                border: none;
                background: transparent;
            }}
            QTabBar#gamepadDetailSections::tab {{
                min-width: 125px;
                min-height: 40px;
                padding: 7px 18px;
                color: {text_main};
                background: {bg_sidebar};
                border: 1px solid {border_color};
                border-bottom: 3px solid transparent;
            }}
            QTabBar#gamepadDetailSections::tab:selected {{
                color: {text_highlight};
                border-bottom-color: {accent};
                background: {bg_sidebar_sel};
            }}
"""

class CoverGridShell(QWidget):
    """Cover grid library shell: the desktop sidebar, resizable, with the cover grid games page and the desktop pages."""
    # Navigation keys Steam Input's desktop layout sends for controller buttons; typed characters (on-screen keyboard) are never dropped
    MIRRORED_KEYS = {Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape, Qt.Key_Space, Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right}
    SPLITTER_KEY = "coverGridSplitter"

    def __init__(self, backend, theme_manager, platform, parent=None):
        """Build the resizable sidebar and page stack and follow theme and controller changes."""
        super().__init__(parent)
        self.setObjectName("gamepadShell")
        self.backend = backend
        self.platform = platform
        self.theme_manager = theme_manager
        self.ui_settings = QSettings(str(config.UI_SETTINGS), QSettings.IniFormat)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        # Resizable splitter between the sidebar and the pages
        self.splitter = QSplitter(Qt.Horizontal)
        layout.addWidget(self.splitter)

        # Settings sub pages, the same ones as the sidebar interface.
        self.settings_subpages = [(self.tr("Timetracker"), self._create_timetracker_tab), (self.tr("Savedata"), self._create_savedata_tab)]
        if platform.supports(Feature.EMULATION):
            self.settings_subpages.append((self.tr("Emulation"), self._create_emulation_tab))
        self.settings_subpages.append((self.tr("System Info"), self._create_system_info_tab))
        self.settings_subpages.append((self.tr("About"), self._create_about_tab))
        # Sidebar with the main pages and the settings sub pages under Settings
        top_pages = [self.tr("Games"), self.tr("Prefixes"), self.tr("Runners"), self.tr("Statistics"), self.tr("Settings")]
        self.settings_page = top_pages.index(self.tr("Settings"))
        sidebar_pages = [(label, [sub_label for sub_label, _factory in self.settings_subpages] if index == self.settings_page else []) for index, label in enumerate(top_pages)]
        self.sidebar = SidebarTree(sidebar_pages)
        self.sidebar._items[1].setHidden(not platform.supports(Feature.PREFIXES))
        self.sidebar._items[2].setHidden(not platform.supports(Feature.RUNNERS))
        self.sidebar.currentRowChanged.connect(self.on_sidebar_change)
        self.splitter.addWidget(self.sidebar)

        # Page stack, filled with placeholders until each page is first opened
        self.content_stack = QStackedWidget()
        for _ in range(self.sidebar.count()):
            self.content_stack.addWidget(QWidget())
        self.splitter.addWidget(self.content_stack)
        self.splitter.setCollapsible(0, False)
        self.splitter.setCollapsible(1, False)
        self.splitter.setStretchFactor(1, 1)
        # Restore the saved splitter position
        splitter_state = self.ui_settings.value(self.SPLITTER_KEY)
        if splitter_state:
            self.splitter.restoreState(QByteArray(splitter_state))
        else:
            self.splitter.setSizes([240, 960])
        self.splitter.splitterMoved.connect(lambda _position, _index: self.ui_settings.setValue(self.SPLITTER_KEY, self.splitter.saveState()))

        # Theme and controller
        self.apply_theme()
        theme_manager.theme_changed.connect(self.apply_theme)
        backend.action_pressed.connect(self._on_gamepad_action)
        # Keys dropped as Steam Input mirrors of a controller button, so their releases are dropped too
        self._mirrored_keys = set()
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, watched, event):
        """
        Drop the keys Steam Input's desktop layout sends for controller buttons (A as Enter, B as Escape, the d-pad as arrows) on the Steam Deck:
        LVNM already reads the controller itself, and the key would act a second time on the focused widget.
        """
        if event.type() in (QEvent.KeyPress, QEvent.KeyRelease) and event.spontaneous() and self.isVisible() and event.key() in self.MIRRORED_KEYS:
            key = event.key()
            if event.type() == QEvent.KeyRelease:
                if key in self._mirrored_keys:
                    if not event.isAutoRepeat():
                        self._mirrored_keys.discard(key)
                    return True
            elif key in self._mirrored_keys or self.backend.input_held():
                self._mirrored_keys.add(key)
                return True
        return super().eventFilter(watched, event)

    def apply_theme(self):
        """Apply the active theme palette to the shell style and repaint the pages."""
        theme.colors = ThemeManager.PALETTES["dark" if self.theme_manager.is_dark() else "light"]
        self.setStyleSheet(STYLE.format(**theme.colors))
        self.update_sidebar_font()
        for index in range(self.content_stack.count()):
            self.content_stack.widget(index).update()

    def update_sidebar_font(self):
        """Size the sidebar fonts like the desktop sidebar."""
        # Same size as the desktop sidebar.
        font = QApplication.instance().font()
        font.setPointSizeF(font.pointSizeF() * 1.5)
        self.sidebar.setFont(font)
        # Settings sub pages a little smaller than the main entries, as in the sidebar interface.
        subpage_font = self.sidebar.font()
        subpage_font.setPointSizeF(subpage_font.pointSizeF() * 0.88)
        for index in range(self.sidebar.topLevelItemCount()):
            item = self.sidebar.topLevelItem(index)
            for child_index in range(item.childCount()):
                item.child(child_index).setFont(0, subpage_font)

    def activate(self):
        """Show the current page, or the library on first use, and focus it."""
        if self.sidebar.currentRow() < 0:
            self.sidebar.setCurrentRow(0)
        else:
            self.on_sidebar_change(self.sidebar.currentRow())
        widget = self.content_stack.currentWidget()
        focus_controller = getattr(widget, "focus_controller", None)
        if focus_controller:
            focus_controller()
        else:
            self.sidebar.setFocus(Qt.OtherFocusReason)

    def open_settings(self, section):
        """Go to appearance after changing interface type"""
        self.sidebar.setCurrentRow(self.settings_page)
        self.content_stack.currentWidget().show_section(section)

    def on_sidebar_change(self, index):
        """Switch to a page, creating it on first visit."""
        if index < 0:
            return
        current_widget = self.content_stack.widget(index)
        if type(current_widget) is QWidget:
            new_tab = self._create_desktop_tab(index)
            if new_tab is not None:
                self.content_stack.removeWidget(current_widget)
                current_widget.deleteLater()
                self.content_stack.insertWidget(index, new_tab)
                current_widget = new_tab

        self.content_stack.setCurrentIndex(index)
        if hasattr(current_widget, "refresh_active_tab"):
            current_widget.refresh_active_tab()

    def _create_desktop_tab(self, index):
        """Create the page for a sidebar index; only the library has a cover grid version."""
        if index == 0:
            return CoverGridGameTab(self.backend)
        if index == 1:
            from ui.prefix_tab import PrefixTab
            return PrefixTab()
        if index == 2:
            from ui.runner_tab import RunnerTab
            return RunnerTab()
        if index == 3:
            from ui.stats_tab import StatsTab
            return StatsTab(self.window().theme_manager)
        if index == 4:
            from ui.settings_tab import SettingsTab
            settings_tab = SettingsTab(self.window().theme_manager, platform=self.platform)
            settings_tab.set_ui_mode_home("cover_grid")
            return settings_tab
        return self.settings_subpages[index - self.sidebar.topLevelItemCount()][1]()

    def _create_timetracker_tab(self):
        """Create the desktop Timetracker settings page."""
        from ui.timetracker_tab import TimetrackerTab
        return TimetrackerTab(platform=self.platform)

    def _create_savedata_tab(self):
        """Create the desktop Savedata settings page."""
        from ui.savedata_tab import SavedataTab
        return SavedataTab(platform=self.platform)

    @staticmethod
    def _create_emulation_tab():
        """Create the desktop Emulation settings page."""
        from ui.emulation_tab import EmulationTab
        return EmulationTab()

    def _create_system_info_tab(self):
        """Create the desktop System Info page."""
        from ui.system_info_tab import SystemInfoTab
        return SystemInfoTab(platform=self.platform)

    def _create_about_tab(self):
        """Create the desktop About page."""
        from ui.about_tab import AboutTab
        return AboutTab(platform=self.platform)

    def _on_gamepad_action(self, action: str):
        """Cycle pages with LB/RB and pass other actions to the current page."""
        if not self.isVisible():
            return
        if action in ("previous_tab", "next_tab"):
            offset = -1 if action == "previous_tab" else 1
            target = (self.sidebar.currentRow() + offset) % self.sidebar.count()
            while self.sidebar._items[target].isHidden():
                target = (target + offset) % self.sidebar.count()
            self.sidebar.setCurrentRow(target)
            return

        current_widget = self.content_stack.currentWidget()
        handler = getattr(current_widget, "handle_gamepad_action", None)
        if handler:
            handler(action)

class SidebarTree(QTreeWidget):
    """The desktop sidebar (styled by the theme as QTreeWidget#sidebar). Each item holds its page index, and the "row" API works with those."""
    currentRowChanged = Signal(int)

    def __init__(self, pages, parent=None):
        """``pages`` is a list of (label, [sub page labels]); pages are numbered top level first, then the sub pages in order."""
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setMinimumWidth(180)
        self.setHeaderHidden(True)
        self.setRootIsDecorated(True)
        self.setIndentation(18)
        self._items = []
        for label, _children in pages:
            self._items.append(QTreeWidgetItem(self, [label]))
        for parent_index, (_label, children) in enumerate(pages):
            for label in children:
                self._items.append(QTreeWidgetItem(self._items[parent_index], [label]))
            self._items[parent_index].setExpanded(True)
        self.currentItemChanged.connect(lambda item, _previous: self.currentRowChanged.emit(self._items.index(item) if item else -1))

    def currentRow(self):
        """Page index of the selected item, or -1."""
        item = self.currentItem()
        return self._items.index(item) if item else -1

    def setCurrentRow(self, row):
        """Select the item of a page index."""
        self.setCurrentItem(self._items[row])

    def count(self):
        """Number of pages, sub pages included."""
        return len(self._items)
