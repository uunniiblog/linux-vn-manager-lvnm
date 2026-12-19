import config
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QTreeWidget,
    QTreeWidgetItem, QStackedWidget, QSplitter, QApplication, QProgressDialog
)
from PySide6.QtCore import QEvent, Qt, QSettings, QByteArray, QTimer
from ui.game_tab import GameTab
from ui.gamepad.scaling import zoom
from ui.gamepad.shell import GamepadShell
# from ui.gamepad.toggle_switch import ToggleSwitch
from ui.theme_manager import ThemeManager
from sdl_gamepad_backend import SDLGamepadBackend
from ui.platform_ui import PlatformUi
from platform_profile import CURRENT_PLATFORM, Feature, PlatformProfile
from game_process_manager import GameProcessManager
from launchers.launcher_wine_game import umu_runtime_events

class MainWindow(QMainWindow):
    SETTINGS_FILE = config.UI_SETTINGS
    UI_MODE_KEY = "uiMode"

    def __init__(self, platform: PlatformProfile = CURRENT_PLATFORM):
        super().__init__()
        self.platform = platform
        self.platform_ui = PlatformUi(platform)
        self.setWindowTitle(f"LVNM - {config.VERSION}")
        self.resize(1200, 800)

        # Load stored UI settings
        self.settings = QSettings(str(self.SETTINGS_FILE), QSettings.IniFormat)
        saved_mode = self.settings.value(self.UI_MODE_KEY, "desktop")
        if saved_mode not in ("desktop", "gamepad", "cover_grid"):
            saved_mode = "desktop"

        self.theme_manager = ThemeManager(self.settings)

        self.gamepad_backend = SDLGamepadBackend(self)

        # Progress popup while umu downloads Steam's runtime on a game's first Proton launch
        self._runtime_progress = {}
        umu_runtime_events.setup_started.connect(self._show_runtime_progress)
        umu_runtime_events.setup_finished.connect(self._hide_runtime_progress)
        GameProcessManager.get_instance().game_stopped.connect(self._hide_runtime_progress)

        # Root stack keeps the existing desktop UI and controller UI separate
        self.ui_stack = QStackedWidget()
        self.setCentralWidget(self.ui_stack)

        self.desktop_shell = QWidget()
        layout = QHBoxLayout(self.desktop_shell)
        layout.setContentsMargins(0, 0, 0, 0)

        # Splitter
        self.splitter = QSplitter(Qt.Horizontal)

        # LEFT SIDEBAR
        sidebar_container = QWidget()
        sidebar_layout = QVBoxLayout(sidebar_container)
        sidebar_layout.setContentsMargins(0, 0, 0, 8)
        sidebar_layout.setSpacing(0)

        self.sidebar = QTreeWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setMinimumWidth(180)
        self.sidebar.setHeaderHidden(True)
        self.sidebar.setRootIsDecorated(True)
        self.sidebar.setIndentation(18)
                
        self.tab_definitions = [
            (self.tr("Games"), lambda: GameTab(platform=self.platform), None),
            (self.tr("Prefixes"), self._create_prefix_tab, Feature.PREFIXES),
            (self.tr("Runners"), self._create_runner_tab, Feature.RUNNERS),
            (self.tr("Statistics"), self._create_stats_tab, None),
            (self.tr("Settings"), self._create_settings_tab, None),
        ]
        self.tab_definitions = [
            definition for definition in self.tab_definitions
            if self.platform_ui.supported(definition[2])
        ]

        # Settings subtabs
        self.settings_subtabs = [
            (self.tr("Timetracker"), self._create_timetracker_tab),
            (self.tr("Savedata"), self._create_savedata_tab),
        ]

        if self.platform_ui.supported(Feature.EMULATION):
            self.settings_subtabs.append((self.tr("Emulation"), self._create_emulation_tab))
        self.settings_subtabs.append((self.tr("System Info"), self._create_system_info_tab))
        self.settings_subtabs.append((self.tr("About"), self._create_about_tab))

        for index, (label, _, _) in enumerate(self.tab_definitions):
            item = QTreeWidgetItem(self.sidebar, [label])
            item.setData(0, Qt.UserRole, index)
            if label == self.tr("Settings"):
                for subtab_index, (subtab_label, _) in enumerate(self.settings_subtabs, start=len(self.tab_definitions)):
                    child = QTreeWidgetItem(item, [subtab_label])
                    child.setData(0, Qt.UserRole, subtab_index)
                item.setExpanded(True)
        sidebar_layout.addWidget(self.sidebar, 1)

        # "Enable Gamepad UI" switch under the tabs
        # self.gamepad_mode_button = ToggleSwitch(self.tr("Enable Gamepad UI"))
        # self.gamepad_mode_button.setObjectName("uiModeToggle")
        # self.gamepad_mode_button.toggled.connect(self._on_desktop_mode_toggled)
        # sidebar_layout.addWidget(self.gamepad_mode_button, 0, Qt.AlignHCenter)

        # RIGHT CONTENT AREA
        self.content_stack = QStackedWidget()
        self._loaded_pages = set()
        for _ in range(len(self.tab_definitions) + len(self.settings_subtabs)):
            self.content_stack.addWidget(QWidget())

        # Add widgets to the splitter
        self.splitter.addWidget(sidebar_container)
        self.splitter.addWidget(self.content_stack)
        self.splitter.setSizes([240, 960])
        
        # Avoid full collapsed
        self.splitter.setCollapsible(0, False) # Index 0 (sidebar) won't hide
        self.splitter.setCollapsible(1, False) # Index 1 (content) won't hide

        # Add splitter to the main layout
        layout.addWidget(self.splitter)

        self.gamepad_shell = self._create_gamepad_shell()
        self.ui_stack.addWidget(self.desktop_shell)
        self.ui_stack.addWidget(self.gamepad_shell)
        # The cover grid library shell is created the first time it is shown.
        self.cover_grid_shell = None

        # Connect signals
        self.sidebar.currentItemChanged.connect(self.on_sidebar_change)
        if saved_mode == "desktop":
            self.sidebar.setCurrentItem(self.sidebar.topLevelItem(0))

        self.restore_ui_state()

        self.set_ui_mode(saved_mode)

        # Apply initial theme
        self.theme_manager.update_theme()

        # Give Qt time to present the window before SDL library/device probing.
        QTimer.singleShot(100, self.gamepad_backend.start)

    def restore_ui_state(self):
        """Restores window size and splitter positions."""
        # Restore window geometry (position and size)
        geometry = self.settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)

        # Restore Splitter state (sidebar width)
        splitter_state = self.settings.value("mainSplitter")
        if splitter_state:
            # We cast to QByteArray because QSettings sometimes returns it as a different type
            self.splitter.restoreState(QByteArray(splitter_state))

    def on_sidebar_change(self, item, previous=None):
        if item is None:
            return
        index = item.data(0, Qt.UserRole)

        # Load widget when selected
        current_widget = self.content_stack.widget(index)

        if index not in self._loaded_pages:
            if 0 <= index < len(self.tab_definitions):
                new_tab = self.tab_definitions[index][1]()
            else:
                new_tab = self.settings_subtabs[index - len(self.tab_definitions)][1]()

            if new_tab:
                # Remove the placeholder and insert the real tab
                self.content_stack.removeWidget(current_widget)
                current_widget.deleteLater()
                self.content_stack.insertWidget(index, new_tab)
                current_widget = new_tab
                self._loaded_pages.add(index)

        # Switch to new tab
        self.content_stack.setCurrentIndex(index)
        # Call refresh_active_tab method in each tab
        if hasattr(current_widget, 'refresh_active_tab'):
            current_widget.refresh_active_tab()

    def set_ui_mode(self, mode, settings_section=""):
        """Switch shells and persist the user's preferred interface."""
        is_gamepad = mode == "gamepad"
        if mode == "cover_grid":
            self._show_cover_grid(settings_section)
            return
        # self.gamepad_mode_button.blockSignals(True)
        # self.gamepad_mode_button.setChecked(is_gamepad)
        # self.gamepad_mode_button.blockSignals(False)
        # self.gamepad_mode_button.sync_visual_state()
        self.ui_stack.setCurrentWidget(self.gamepad_shell if is_gamepad else self.desktop_shell)
        self.settings.setValue(self.UI_MODE_KEY, mode)

        if is_gamepad:
            self.gamepad_shell.activate()
            if settings_section:
                self.gamepad_shell.open_settings(settings_section)
        else:
            if settings_section:
                self._select_settings_item()
            if self.sidebar.currentItem() is None:
                self.sidebar.setCurrentItem(self.sidebar.topLevelItem(0))
            self.sidebar.setFocus(Qt.OtherFocusReason)
            current_widget = self.content_stack.currentWidget()
            if hasattr(current_widget, 'refresh_active_tab'):
                current_widget.refresh_active_tab()
            if settings_section:
                current_widget.show_section(settings_section)

    def _create_gamepad_shell(self):
        """Create the gamepad interface and connect its interface switches."""
        shell = GamepadShell(self.gamepad_backend)
        shell.desktop_requested.connect(lambda section: self.set_ui_mode("desktop", section))
        shell.ui_mode_requested.connect(self.set_ui_mode)
        return shell

    def changeEvent(self, event):
        """Rebuild the gamepad interface once a UI zoom change has updated the application font."""
        shell = getattr(self, "gamepad_shell", None)
        if event.type() == QEvent.FontChange and shell is not None and shell.zoom != zoom():
            # Deferred: the zoom is changed from inside the gamepad Settings page that the rebuild replaces.
            QTimer.singleShot(0, self._rebuild_gamepad_shell)
        super().changeEvent(event)

    def _rebuild_gamepad_shell(self):
        """Recreate the gamepad interface at the new UI zoom, reopening the same page and settings row."""
        old = self.gamepad_shell
        if old.zoom == zoom():
            return
        showing = self.ui_stack.currentWidget() is old
        state = old.page_state()
        old.flush_pending_changes()
        self.gamepad_shell = self._create_gamepad_shell()
        self.ui_stack.insertWidget(self.ui_stack.indexOf(old), self.gamepad_shell)
        if showing:
            self.ui_stack.setCurrentWidget(self.gamepad_shell)
        self.ui_stack.removeWidget(old)
        old.deleteLater()
        if showing:
            self.gamepad_shell.restore_page_state(state)

    def _show_cover_grid(self, settings_section=""):
        if self.cover_grid_shell is None:
            from ui.cover_grid.shell import CoverGridShell
            self.cover_grid_shell = CoverGridShell(self.gamepad_backend, self.theme_manager, self.platform)
            self.ui_stack.addWidget(self.cover_grid_shell)
        self.ui_stack.setCurrentWidget(self.cover_grid_shell)
        self.settings.setValue(self.UI_MODE_KEY, "cover_grid")
        self.cover_grid_shell.activate()
        if settings_section:
            self.cover_grid_shell.open_settings(settings_section)

    def _select_settings_item(self):
        settings_index = next(index for index, definition in enumerate(self.tab_definitions) if definition[1] == self._create_settings_tab)
        for index in range(self.sidebar.topLevelItemCount()):
            item = self.sidebar.topLevelItem(index)
            if item.data(0, Qt.UserRole) == settings_index:
                self.sidebar.setCurrentItem(item)

    # def _on_desktop_mode_toggled(self, checked):
    #     if checked:
    #         self.set_ui_mode("gamepad")

    @staticmethod
    def _create_prefix_tab():
        from ui.prefix_tab import PrefixTab
        return PrefixTab()

    @staticmethod
    def _create_runner_tab():
        from ui.runner_tab import RunnerTab
        return RunnerTab()

    def _create_stats_tab(self):
        from ui.stats_tab import StatsTab
        return StatsTab(self.theme_manager)

    def _create_settings_tab(self):
        from ui.settings_tab import SettingsTab
        return SettingsTab(self.theme_manager, platform=self.platform)

    def _create_timetracker_tab(self):
        from ui.timetracker_tab import TimetrackerTab
        return TimetrackerTab(platform=self.platform)

    def _create_savedata_tab(self):
        from ui.savedata_tab import SavedataTab
        return SavedataTab(platform=self.platform)

    def _create_emulation_tab(self):
        from ui.emulation_tab import EmulationTab
        return EmulationTab()

    def _create_system_info_tab(self):
        from ui.system_info_tab import SystemInfoTab
        return SystemInfoTab(platform=self.platform)

    def _create_about_tab(self):
        from ui.about_tab import AboutTab
        return AboutTab(platform=self.platform)

    def _show_runtime_progress(self, name):
        if name in self._runtime_progress:
            return
        dialog = QProgressDialog(self.tr("Downloading and setting up Steam Runtime..."), "", 0, 0, self)
        dialog.setWindowTitle(self.tr("Preparing game runtime"))
        dialog.setCancelButton(None)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setWindowModality(Qt.NonModal)
        self._runtime_progress[name] = dialog
        dialog.show()

    def _hide_runtime_progress(self, name):
        dialog = self._runtime_progress.pop(name, None)
        if dialog is not None:
            dialog.close()
            dialog.deleteLater()

    def closeEvent(self, event):
        """
        Triggered when the user closes the window.
        Save the state before exiting
        """
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("mainSplitter", self.splitter.saveState())
        self.gamepad_backend.stop()

        super().closeEvent(event)

    def update_sidebar_font(self):
        app_font = QApplication.instance().font()
        app_font.setPointSizeF(app_font.pointSizeF() * 1.5)
        self.sidebar.setFont(app_font)

        subtab_font = self.sidebar.font()
        subtab_font.setPointSizeF(subtab_font.pointSizeF() * 0.88)
        for index in range(self.sidebar.topLevelItemCount()):
            item = self.sidebar.topLevelItem(index)
            for child_index in range(item.childCount()):
                item.child(child_index).setFont(0, subtab_font)
