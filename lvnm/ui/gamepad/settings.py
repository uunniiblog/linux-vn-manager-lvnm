import config
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QLabel, QVBoxLayout
from game_process_manager import GameProcessManager
from platform_profile import CURRENT_PLATFORM, IS_WINDOWS, Feature, PlatformProfile
from prefix_manager import PrefixManager
from settings_manager import SettingsManager
from system_utils import SystemUtils
from ui.gamepad import message_box, upscaler_options
from ui.gamepad.env_vars import GamepadEnvVars
from ui.gamepad.hints import hint, SETTINGS_CATEGORIES
from ui.gamepad.keyboard import keyboard_mode
from ui.gamepad.savedata import GamepadSavedataManager
from ui.gamepad.scaling import px
from ui.gamepad.settings_panel import GamepadSettingsPanel

class GamepadSettings(GamepadSettingsPanel):
    """Controller version of the Settings section and all its sub tabs, in the same two panel layout as the game detail."""
    chrome_changed = Signal()
    nav_focus_requested = Signal()
    # Carries the interface to switch to and the settings section to open there.
    ui_mode_requested = Signal(str, str)
    CATEGORY_ITEM_HEIGHT = 56
    SECRET_MASK = "••••••••"

    def __init__(self, theme_manager, platform: PlatformProfile = CURRENT_PLATFORM, parent=None):
        """Keep the theme manager and refresh the rows when games start or stop."""
        super().__init__("gamepadSettings", parent)
        self.theme_manager = theme_manager
        self.platform = platform
        self.settings = SettingsManager()
        self._engines = {}
        self.update_tag = ""
        self.update_url = ""
        self.hints_changed.connect(self.chrome_changed)
        process_manager = GameProcessManager.get_instance()
        process_manager.game_started.connect(self._refresh_later)
        process_manager.game_stopped.connect(self._refresh_later)
        self._rebuild_categories()

    # ----- panel hooks -----

    def _build_header(self, root):
        """Build the title and version subtitle."""
        titles = QVBoxLayout()
        titles.setSpacing(px(2))
        title = QLabel(self.tr("Settings"))
        title.setObjectName("gamepadDetailTitle")
        subtitle = QLabel(self.tr("LVNM {0}  ·  Changes are saved automatically").format(config.VERSION))
        subtitle.setObjectName("gamepadDetailSubtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        root.addLayout(titles)

    def _leave_panel(self):
        """Move focus to the section menu when B is pressed on the categories."""
        self.nav_focus_requested.emit()

    def _categories_hints(self):
        """Controller hints while the category list is active."""
        return hint(SETTINGS_CATEGORIES)

    def _category_definitions(self):
        """Settings categories available on this platform."""
        wine = self.platform.supports(Feature.WINE_CONFIGURATION)
        categories = [("general", self.tr("General"), self._general_rows), ("appearance", self.tr("Appearance"), self._appearance_rows)]
        if wine:
            categories.append(("environment", self.tr("Environment Variables"), self._environment_rows))
        if any(self.platform.supports(feature) for feature in (Feature.GAMESCOPE, Feature.RT_UPSCALER, Feature.MAGPIE)):
            categories.append(("upscaling", self.tr("Upscaling"), self._upscaling_rows))
        if wine:
            categories.append(("texthooker", self.tr("Texthooker"), self._texthooker_rows))
        categories += [
            ("directories", self.tr("Directories"), self._directories_rows),
            ("timetracker", self.tr("Timetracker"), self._timetracker_rows),
            ("savedata", self.tr("Save Data"), self._savedata_rows),
            ("gdrive", self.tr("Google Drive"), self._gdrive_rows),
        ]
        if self.platform.supports(Feature.EMULATION):
            categories.append(("emulation", self.tr("Emulation"), self._emulation_rows))
        categories += [("system", self.tr("System Info"), self._system_rows), ("about", self.tr("About"), self._about_rows)]
        return categories

    def show_section(self, section):
        """Open a settings section; for appearance the Interface row is selected, as after switching interfaces."""
        self.show_category(section, self.tr("Interface") if section == "appearance" else None)

    def refresh_active_tab(self):
        """Refresh the hidden desktop pages and the rows when the page is shown."""
        for engine in self._engines.values():
            refresh = getattr(engine, "refresh_active_tab", None)
            if refresh:
                refresh()
        self._refresh_rows()

    # ----- engines -----

    def _engine(self, name):
        """Create the hidden desktop page behind a category the first time it is shown."""
        if name in self._engines:
            return self._engines[name]
        if name == "general":
            from ui.settings_tab import SettingsTab
            engine = SettingsTab(self.theme_manager, platform=self.platform)
        elif name == "timetracker":
            from ui.timetracker_tab import TimetrackerTab
            engine = TimetrackerTab(platform=self.platform)
        elif name == "savedata":
            from ui.savedata_tab import SavedataTab
            engine = SavedataTab(platform=self.platform)
        elif name == "emulation":
            from ui.emulation_tab import EmulationTab
            engine = EmulationTab()
        elif name == "system":
            from ui.system_info_tab import SystemInfoTab
            engine = SystemInfoTab(platform=self.platform)
            engine._system_info_worker.results_ready.connect(self._refresh_later)
        else:
            from ui.about_tab import AboutTab
            engine = AboutTab(platform=self.platform)
            engine._update_check_worker.results_ready.connect(self._on_update_found)
        engine.setParent(self)
        engine.hide()
        self._engines[name] = engine
        return engine

    def _refresh_later(self, *_args):
        """Refresh the rows on the next event loop pass."""
        # Let the engines react to the same signal first.
        QTimer.singleShot(0, self._refresh_rows)

    # ----- row helpers -----

    def _toggle_row(self, label, checkbox, description="", enabled=None):
        """Toggle row backed by a desktop checkbox."""
        def toggle():
            checkbox.setChecked(not checkbox.isChecked())
            self._refresh_rows()
        return self._row("toggle", label, checkbox.isChecked, toggle, description=description, enabled=enabled or checkbox.isEnabled)

    def _text_row(self, engine, label, line_edit, description="", numeric=False, secret=False, suffix="", enabled=None):
        """Text row backed by a desktop line edit, optionally masked or with a suffix."""
        def getter():
            text = line_edit.text()
            if secret and text:
                return self.SECRET_MASK
            return f"{text} {suffix}" if text and suffix else text

        def edit():
            self._edit_text(label, line_edit.text(), lambda value: self._set_text(engine, line_edit, value), numeric=numeric, secret=secret)
        return self._row("text", label, getter, edit, description=description, enabled=enabled or line_edit.isEnabled)

    def _path_row(self, engine, label, line_edit, folder=False, name_filter="", description="", apply=None):
        """Path row backed by a desktop line edit."""
        def choose():
            self._choose_path(label, line_edit.text(), apply or (lambda value: self._set_text(engine, line_edit, value)), label, folder, name_filter)
        return self._row("path", label, line_edit.text, choose, description=description, enabled=line_edit.isEnabled)

    def _combo_row(self, label, combo, description=""):
        """Choice row backed by a desktop combo box."""
        return self._row("choice", label, combo.currentText, lambda: self._choose_combo(label, combo), description=description, enabled=combo.isEnabled)

    def _link_row(self, label, url, sub=False):
        """Action row that opens a URL."""
        return self._row("action", label, lambda: url, lambda: SystemUtils.open_url(url), sub=sub)

    def _set_text(self, engine, line_edit, value):
        """Set a desktop line edit and save it right away."""
        line_edit.setText(value)
        engine.flush_pending_text_settings()
        self._refresh_rows()

    def _change_data_folder(self, engine, line_edit, key, new_path):
        """Like the desktop folder setting: offer to move the data into the new folder before switching to it."""
        old_path = line_edit.text()
        if not new_path or new_path == old_path:
            return
        text = self.tr("Move your data from:\n{0}\n\nto:\n{1}?\n\nNot moving the data will reset all the data for the new folder.").format(old_path, new_path)
        buttons = [(self.tr("Cancel"), None, "secondary"), (self.tr("Don't move"), False, "secondary"), (self.tr("Move data"), True, "primary")]
        move = message_box.ask(self, self.tr("Move files?"), text, buttons, default=2)
        if move is None:
            return
        if move:
            if SystemUtils.move_directory_contents(old_path, new_path):
                if key in (config.USER_CONF_WINE_RUNNERS_PATH, config.USER_CONF_PROTON_RUNNERS_PATH, config.USER_CONF_PREFIXES_PATH):
                    PrefixManager.relocate_metadata_paths(old_path, new_path)
            else:
                message_box.warning(self, self.tr("Error"), self.tr("Failed to move some files. Check logs."))
        self._set_text(engine, line_edit, new_path)

    def _run(self, callback):
        """Run an engine action that may open a dialog, then show its result."""
        def run():
            callback()
            self._refresh_rows()
        return run

    # ----- categories -----

    def _general_rows(self):
        """Name autocomplete, SteamGridDB, Wine and logging rows."""
        engine = self._engine("general")
        sources = (("VNDB", "vndb"), ("SteamGridDB", "sgdb"), (self.tr("None"), "none"))

        def autocomplete_text():
            return next((label for label, source in sources if engine.name_autocomplete_buttons[source].isChecked()), "VNDB")

        def choose_autocomplete():
            current = next((source for _label, source in sources if engine.name_autocomplete_buttons[source].isChecked()), "vndb")
            self._show_choice(self.tr("Name autocomplete"), list(sources), current, lambda source: engine.name_autocomplete_buttons[source].setChecked(True))

        # Name autocomplete and SteamGridDB key
        sgdb_url = "https://www.steamgriddb.com/profile/preferences/api"
        rows = [
            self._row("choice", self.tr("Name autocomplete"), autocomplete_text, choose_autocomplete,
                      description=self.tr("Source used to suggest names when adding or editing a game.")),
            self._text_row(engine, self.tr("SteamGridDB API key"), engine.sgdb_key_edit, secret=True,
                           description=self.tr("Needed to search covers on SteamGridDB.")),
            self._link_row(self.tr("Get a SteamGridDB API key"), sgdb_url, sub=True),
        ]
        # Wine options
        if self.platform.supports(Feature.WINE_CONFIGURATION):
            rows += [
                self.tr("Wine"),
                self._path_row(engine, self.tr("Font folder"), engine.font_edit, folder=True,
                               description=self.tr("Fonts in this folder are symlinked into the prefixes.")),
                self._toggle_row(self.tr("Wine tools auto DPI"), engine.auto_dpi_checkbox,
                                 description=self.tr("Launching Wine Utilities tools will automatically increase prefix's DPI in high resolution monitors for better visibility")),
            ]
        rows += [
            self.tr("Logging"),
            self._combo_row(self.tr("Log level"), engine.log_level_combo),
            self._toggle_row(self.tr("Write logging to file"), engine.log_to_file_checkbox, description=self.tr("Requires an app restart to take effect.")),
            self._toggle_row(self.tr("Show game logs in application logs"), engine.log_wine_traces,
                             description=self.tr("Regardless of this setting, logs for any game can be opened from its page.")),
        ]
        return rows

    def _appearance_rows(self):
        """Language, theme, zoom and interface rows."""
        engine = self._engine("general")

        def language_text():
            code = self.settings.get(config.USER_CONF_LANGUAGE, "")
            return next((language["name"] for language in config.LANGUAGES if language["code"] == code), "")

        def set_language(code):
            # Saved directly: the desktop combo would open a restart message box.
            self.settings.set(config.USER_CONF_LANGUAGE, code)
            engine.language_combo.blockSignals(True)
            engine.language_combo.setCurrentIndex(max(0, engine.language_combo.findData(code)))
            engine.language_combo.blockSignals(False)
            self._refresh_rows()

        # Interface switch
        ui_modes = [(self.tr("Sidebar"), "desktop"), (self.tr("Gamepad"), "gamepad"), (self.tr("Grid"), "cover_grid")]

        def set_ui_mode(mode):
            if mode != "gamepad":
                self.ui_mode_requested.emit(mode, "appearance")

        def choose_ui_mode():
            self._show_choice(self.tr("Interface"), ui_modes, "gamepad", set_ui_mode)

        def choose_language():
            options = [(language["name"], language["code"]) for language in config.LANGUAGES]
            self._show_choice(self.tr("Language"), options, self.settings.get(config.USER_CONF_LANGUAGE, ""), set_language)

        # On-screen keyboard
        keyboard_modes = [(self.tr("Automatic"), "auto"), (self.tr("Always"), "always"), (self.tr("Off"), "off")]

        def keyboard_text():
            return next(label for label, value in keyboard_modes if value == keyboard_mode())

        def set_keyboard_mode(mode):
            self.settings.set(config.USER_CONF_GAMEPAD_KEYBOARD, mode)
            self._refresh_rows()

        def choose_keyboard_mode():
            self._show_choice(self.tr("On-screen keyboard"), keyboard_modes, keyboard_mode(), set_keyboard_mode)

        return [
            self._row("choice", self.tr("Language"), language_text, choose_language, description=self.tr("Takes effect after restarting LVNM.")),
            self._combo_row(self.tr("Theme"), engine.theme_combo, description=self.tr("Used by the desktop interface.")),
            self._combo_row(self.tr("UI zoom"), engine.zoom_combo),
            self._row("choice", self.tr("Interface"), lambda: self.tr("Gamepad"), choose_ui_mode,
                      description=self.tr("Sidebar: the desktop interface. Grid: the library as a grid of covers.")),
            self._row("choice", self.tr("On-screen keyboard"), keyboard_text, choose_keyboard_mode,
                      description=self.tr("Shown below text fields while typing with the controller. "
                                          "Automatic leaves it off on Steam Deck and in Steam's Gaming Mode, where Steam + X opens Steam's keyboard.")),
        ]

    def _environment_rows(self):
        """A global toggle per environment variable plus the manager row."""
        engine = self._engine("general")
        global_states = self.settings.get(config.USER_CONF_GLOBAL_VARIABLES, {})
        rows = [self._note(self.tr("Variables turned on here are enabled by default in newly added games."))]
        for definition in engine.get_env_variables_list():
            var_id = definition["id"]

            def toggle(var_id=var_id):
                states = self.settings.get(config.USER_CONF_GLOBAL_VARIABLES, {})
                engine.save_nested_setting(config.USER_CONF_GLOBAL_VARIABLES, var_id, not states.get(var_id, False))
                self._refresh_rows()
            rows.append(self._row("toggle", definition.get("name") or var_id,
                                  lambda var_id=var_id: self.settings.get(config.USER_CONF_GLOBAL_VARIABLES, global_states).get(var_id, False),
                                  toggle, description=f"{definition['key']}={definition['value']}"))
        rows.append(self._row("action", self.tr("Manage environment variables"), None, self._manage_environment))
        return rows

    def _manage_environment(self):
        """Open the environment variable manager as a subpage."""
        page = GamepadEnvVars()
        page.closed.connect(lambda: self._close_subpage(self.tr("Manage environment variables")))
        self._open_subpage(page)

    def _upscaling_rows(self):
        """Default Gamescope and linux-rt-upscaler rows."""
        engine = self._engine("general")
        rows = []
        # Gamescope defaults
        if self.platform.supports(Feature.GAMESCOPE):
            rows += [
                self.tr("Gamescope"),
                self._toggle_row(self.tr("Gamescope"), engine.gs_checkbox,
                                 description="" if config.GAMESCOPE_INSTALLED else self.tr("Gamescope is not installed.")),
                self._text_row(engine, self.tr("Gamescope parameters"), engine.gs_params, description=self.tr("e.g. -W 1920 -H 1080")),
            ]
        # linux-rt-upscaler defaults
        if self.platform.supports(Feature.RT_UPSCALER):
            rows += [
                self.tr("linux-rt-upscaler"),
                self._toggle_row(self.tr("linux-rt-upscaler"), engine.upscaler_checkbox,
                                 description="" if config.RT_UPSCALING_INSTALLED else self.tr("linux-rt-upscaler is not installed.")),
                self._text_row(engine, self.tr("Upscaler parameters"), engine.upscaler_params,
                               description=self.tr("Full parameter line. Profile and crop top below write into it.")),
                self._row("choice", self.tr("Profile"), lambda: upscaler_options.parse_common(engine.upscaler_params.text())[0] or self.tr("Automatic / none"),
                          lambda: self._choose_upscaler_profile(engine), enabled=engine.upscaler_params.isEnabled, sub=True),
                self._row("text", self.tr("Crop top"), lambda: self._crop_top_text(engine), lambda: self._edit_crop_top(engine),
                          enabled=engine.upscaler_params.isEnabled,
                          description=self.tr("Pixels to cut from the top of the game window, e.g. a title bar."), sub=True),
                self._row("action", self.tr("Open linux-rt-upscaler GUI"), None, engine._open_upscaler_gui, enabled=engine.upscaler_gui_btn.isEnabled),
            ]
        # Magpie
        if self.platform.supports(Feature.MAGPIE):
            rows += [
                self.tr("Magpie"),
                self._path_row(engine, self.tr("Magpie executable"), engine.magpie_edit, name_filter=self.tr("Executables (*.exe)"),
                               description=self.tr("Games with Magpie enabled get an auto-scale profile in Magpie, and Magpie is started in the tray when they launch.")),
                self._row("action", self.tr("Open Magpie"), None, engine._open_magpie),
            ]
        return rows

    def _choose_upscaler_profile(self, engine):
        """Offer the profiles found in the upscaler config."""
        parameters = engine.upscaler_params.text()
        current = upscaler_options.parse_common(parameters)[0]
        profiles = upscaler_options.load_profiles(parameters)
        if current and current not in profiles:
            profiles.append(current)
        options = [(self.tr("Automatic / none"), "")] + [(profile, profile) for profile in profiles]
        def apply(value):
            self._set_text(engine, engine.upscaler_params, upscaler_options.with_common(engine.upscaler_params.text(), profile=value))
        self._show_choice(self.tr("Upscaler profile"), options, current, apply)

    def _crop_top_text(self, engine):
        """Text for the default crop top value."""
        crop_top = upscaler_options.parse_common(engine.upscaler_params.text())[1]
        return self.tr("{0} px").format(crop_top) if crop_top else self.tr("None")

    def _edit_crop_top(self, engine):
        """Edit the crop top inside the default upscaler parameters."""
        crop_top = upscaler_options.parse_common(engine.upscaler_params.text())[1]
        def apply(value):
            parameters = upscaler_options.with_common(engine.upscaler_params.text(), crop_top=int(value) if value else 0)
            self._set_text(engine, engine.upscaler_params, parameters)
        self._edit_text(self.tr("Crop top (px)"), str(crop_top or ""), apply, numeric=True)

    def _texthooker_rows(self):
        """Texthooker enable and executable rows."""
        engine = self._engine("general")
        return [
            self._toggle_row(self.tr("Enable texthooking"), engine.texthooker_enable),
            self._path_row(engine, self.tr("Texthooker executable"), engine.texthooker_edit, name_filter=self.tr("Executables (*.exe);;All Files (*)"),
                           description=self.tr("e.g. Textractor.exe")),
        ]

    def _directories_rows(self):
        """Data folder rows plus deleting all covers."""
        engine = self._engine("general")
        labels = {
            config.USER_CONF_PREFIXES_PATH: self.tr("Prefixes"),
            config.USER_CONF_WINE_RUNNERS_PATH: self.tr("Wine runners"),
            config.USER_CONF_PROTON_RUNNERS_PATH: self.tr("Proton runners"),
            config.USER_CONF_COVERS_PATH: self.tr("Covers"),
            config.USER_CONF_LOGS_PATH: self.tr("Timetrack logs"),
        }
        rows = [self._note(engine.folder_label.text())]
        for key, line_edit, _button in engine.folder_inputs:
            apply = lambda value, key=key, line_edit=line_edit: self._change_data_folder(engine, line_edit, key, value)
            rows.append(self._path_row(engine, labels.get(key, key), line_edit, folder=True, apply=apply))
            if key == config.USER_CONF_COVERS_PATH:
                rows.append(self._row("action", self.tr("Delete all covers in this folder"), None, lambda: self._delete_covers(engine),
                                      danger=True, enabled=engine.covers_delete_btn.isEnabled, sub=True))
        return rows

    def _delete_covers(self, engine):
        """Ask with the controller message box, then delete the .jpg and .png files in the covers folder."""
        folder = engine.covers_edit.text().strip()
        if not folder:
            message_box.warning(self, self.tr("No folder"), self.tr("No covers folder is currently set."))
            return
        text = self.tr("Permanently delete all .jpg and .png files in:\n{0}\n\nThis can't be undone.").format(folder)
        if message_box.question(self, self.tr("Delete covers"), text, self.tr("Delete"), danger=True):
            try:
                SystemUtils.delete_covers_in_folder(folder, ["*.jpg", "*.png", "*.JPG", "*.PNG"])
            except RuntimeError as error:
                message_box.critical(self, self.tr("Error"), str(error))
        self.detail_page.setFocus(Qt.OtherFocusReason)
        self._refresh_rows()

    def _timetracker_rows(self):
        """Time tracking rows, with the GNOME extension installer when needed."""
        engine = self._engine("timetracker")
        rows = []
        if hasattr(engine, "tt_warning_label"):
            rows.append(self._note(engine.tt_warning_label.text()))
        if hasattr(engine, "gnome_extension_install_btn"):
            rows.append(self._row("action", self.tr("Install / update GNOME extension"), None, engine._install_gnome_extension,
                                  description=engine.gnome_extension_message.text(), enabled=engine.gnome_extension_install_btn.isEnabled))
        rows += [
            self._toggle_row(self.tr("Time tracking"), engine.timetracking_enable),
            self._text_row(engine, self.tr("AFK idle timer"), engine.afk_timer_edit, numeric=True, suffix=self.tr("min"),
                           description="" if self.platform.name == "windows" else self.tr("Requires swayidle.")),
            self._text_row(engine, self.tr("Periodic save interval"), engine.save_interval_edit, numeric=True, suffix=self.tr("min")),
            self._toggle_row(self.tr("Start tracking automatically when a game launches"), engine.timetracking_autostart),
            self._toggle_row(self.tr("Sync timetracker files with Google Drive"), engine.timetracking_sync,
                             description=self.tr("For games with Google Drive save data sync. Requires signing in under Google Drive.")),
        ]
        return rows

    def _savedata_rows(self):
        """Save data management rows."""
        engine = self._engine("savedata")
        return [
            self._toggle_row(self.tr("Save data management"), engine.savedata_enable),
            self._toggle_row(self.tr("Auto-detect save folder"), engine.auto_detect_save,
                             description=self.tr("Automatically tries to auto detect the save data folder for the game after closing the game if it hasn't been set")),
            self._row("action", self.tr("Manage save data"), None, self._manage_savedata, enabled=engine.manage_savedata_btn.isEnabled),
        ]

    def _manage_savedata(self):
        """Open the save data manager as a subpage."""
        page = GamepadSavedataManager(platform=self.platform)
        page.closed.connect(lambda: self._close_subpage(self.tr("Manage save data")))
        self._open_subpage(page)

    def _gdrive_rows(self):
        """Google Drive credentials, sign in and sync rows."""
        engine = self._engine("savedata")
        return [
            self._note(self.tr("Google Drive sync needs save data management turned on and your own Google Cloud client ID and secret.")),
            self._text_row(engine, self.tr("Client ID"), engine.gdrive_client_id_edit, secret=True),
            self._text_row(engine, self.tr("Client secret"), engine.gdrive_client_secret_edit, secret=True),
            self._row("action", engine.gdrive_auth_btn.text, engine.gdrive_status_text.text, self._run(engine._on_gdrive_auth_clicked),
                      enabled=engine.gdrive_auth_btn.isEnabled),
            self._toggle_row(self.tr("Enable sync for all new games"), engine.all_gdrive_ckbox,
                             description=self.tr("Recommended on secondary devices: fetches and creates the save data folder and avoids conflicts.")),
            self._link_row(self.tr("Google Cloud setup guide"), config.GDRIVE_SETUP_GUIDE),
        ]

    def _emulation_rows(self):
        """Emulator path and config rows plus the PC-98 options."""
        engine = self._engine("emulation")
        widgets = engine.emulation_widgets
        programs = self.tr("Executables (*.exe);;All Files (*)") if IS_WINDOWS else self.tr("Executables (*.AppImage);;All Files (*)")
        cores = self.tr("Libretro cores (*.dll);;All Files (*)") if IS_WINDOWS else self.tr("Libretro cores (*.so);;All Files (*)")
        rows = [self._note(self.tr("Once an emulator is enabled a new virtual prefix with the platform name will be added to the sidebar."))]
        # One block per emulator
        for display_name, path_key, cli_key, _placeholder in engine.emulator_definitions:
            path_edit = widgets[path_key]
            rows += [
                display_name,
                self._path_row(engine, self.tr("Path or command"), path_edit, name_filter=programs),
                self._text_row(engine, self.tr("Config"), widgets[cli_key], description=self.tr("e.g. -fullscreen -batch")),
            ]
        # PC-98 emulation
        pc98_path = widgets[config.USER_CONF_EMULATION_PC98_PATH]
        pc98_core = widgets[config.USER_CONF_EMULATION_PC98_CORE_PATH]
        pc98_system = widgets[config.USER_CONF_EMULATION_PC98_SYSTEM_PATH]
        rows += [
            self.tr("PC-98 (NP2kai)"),
            self._note(engine.pc98_note.text()),
            self._toggle_row(self.tr("Use the flatpak bundled RetroArch and NP2kai core"), engine.pc98_use_bundled),
            self._path_row(engine, self.tr("Custom RetroArch"), pc98_path, name_filter=programs),
            self._path_row(engine, self.tr("Custom NP2kai core"), pc98_core, name_filter=cores),
            self._path_row(engine, self.tr("BIOS/font system folder"), pc98_system, folder=True),
            self._text_row(engine, self.tr("Extra arguments"), widgets[config.USER_CONF_EMULATION_PC98_CONFIG]),
        ]
        return rows

    def _system_rows(self):
        """Read-only system information grouped into system, software and GStreamer."""
        engine = self._engine("system")
        titles = {
            "app_version": self.tr("LVNM version"),
            "os": self.tr("OS"),
            "kernel": self.tr("Kernel"),
            "desktop": self.tr("Desktop"),
            "cpu": self.tr("CPU"),
            "gpu": self.tr("GPU"),
            "vulkan_support": self.tr("Vulkan support"),
            "gamescope": self.tr("Gamescope"),
            "upscale": self.tr("linux-rt-upscaler"),
            "umu_run": self.tr("umu-run"),
            "winetricks": self.tr("Winetricks"),
        }
        rows = [self.tr("System")]
        # Add the Software and GStreamer headers before their first value
        software_header = gstreamer_header = False
        for key, label in engine._sysinfo_values.items():
            if key.startswith("gstreamer:"):
                if not gstreamer_header:
                    rows.append(self.tr("GStreamer"))
                    gstreamer_header = True
            elif key not in ("app_version", "os", "kernel", "desktop", "cpu", "gpu") and not software_header:
                rows.append(self.tr("Software"))
                software_header = True
            rows.append(self._row("info", titles.get(key, key.partition(":")[2] or key), label.text))
        return rows

    def _about_rows(self):
        """Version, update and link rows."""
        self._engine("about")
        rows = [self._row("info", self.tr("LVNM version"), lambda: config.VERSION)]
        # Update link once a newer version was found
        if self.update_tag:
            rows.append(self._row("action", self.tr("Newest version available"), lambda: self.update_tag, lambda: SystemUtils.open_url(self.update_url)))
        rows += [self.tr("Links"), self._link_row(self.tr("GitHub"), config.GIT_URL), self._link_row(self.tr("GitHub wiki"), config.GIT_WIKI_URL)]
        if self.platform.supports(Feature.WINE_CONFIGURATION):
            rows.append(self._link_row(self.tr("Wineprefixes guide"), config.WINEPREFIX_URL))
        return rows

    def _on_update_found(self, tag, url):
        """Show a newer version in the About category when one is found."""
        if tag.lstrip("v") == config.VERSION.lstrip("v"):
            return
        self.update_tag = tag
        self.update_url = url
        if self.categories[self.category_list.currentRow()][0] == "about":
            self._rebuild_current_category()
