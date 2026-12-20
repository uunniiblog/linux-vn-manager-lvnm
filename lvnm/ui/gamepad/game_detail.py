import logging
import config
import shiboken6
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
from game_manager import GameManager
from platform_profile import CURRENT_PLATFORM, Feature
from prefix_manager import PrefixManager
from savedata_manager import SavedataManager
from settings_manager import SettingsManager
from system_utils import SystemUtils
from ui.advanced_settings_dialog import AdvancedSettingsDialog
from model.game_card import SavedataConfig
from timetracker.system_utils import SystemUtils as TimetrackerSystemUtils
from ui.gamepad import message_box, upscaler_options
from ui.gamepad.env_vars import GamepadEnvVars
from ui.gamepad.game_actions import GamepadGameActions
from ui.gamepad.hints import hint, GAME_DETAIL_CATEGORIES, GAME_DETAIL_ROWS
from ui.gamepad.image_picker import GamepadImagePicker
from ui.gamepad.metadata_search import MetadataSearchMixin, running_workers
from ui.gamepad.savedata import GamepadSavedataConfig, savedata_summary
from ui.gamepad.scaling import px
from ui.gamepad.settings_panel import GamepadSettingsPanel

logger = logging.getLogger(__name__)

class GamepadGameDetail(MetadataSearchMixin, GamepadSettingsPanel):
    """Game settings in a two-pane, controller-first layout: categories on the left, rows on the right."""
    back_requested = Signal()
    game_changed = Signal(str)
    reload_requested = Signal(str)

    def __init__(self, card, backend, parent=None):
        """Load the game's state, connect to process and sync signals and build the categories."""
        super().__init__("gamepadGameDetail", parent)
        self.card = card
        self.original_name = card.name
        self.tracking_stats = {}
        self.backend = backend
        self.settings = SettingsManager()
        self._init_metadata_search()
        self.actions = GamepadGameActions(self)
        self.actions.changed.connect(self._action_changed)
        self.actions.deleted.connect(self.back_requested.emit)
        self.actions.process_manager.game_started.connect(self._running_state_changed)
        self.actions.process_manager.game_stopped.connect(self._running_state_changed)
        self.actions.process_manager.tracking_updated.connect(self._tracking_updated)
        SavedataManager.get_instance().gdrive_sync_succeeded.connect(self._savedata_synced)
        self.prefixes = PrefixManager.get_all_prefixes()
        self.advanced_engine = self._create_engine()
        profile, crop_top = upscaler_options.parse_common(card.rtUpscaler.parameters)
        self.upscaler_profile = profile
        self.upscaler_crop_top = crop_top
        self.upscaler_extra = upscaler_options.strip_common(card.rtUpscaler.parameters)
        # Autosave shortly after the last change
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.setInterval(500)
        self._autosave_timer.timeout.connect(self._perform_autosave)

        # Prefix creator and image picker pages shown in place of the rows
        self.prefix_creator = None
        self.image_picker = GamepadImagePicker()
        self.image_picker.finished.connect(self._apply_images)
        self.image_picker.cancelled.connect(self._close_overlay)
        self.image_picker.search_edit_requested.connect(self._edit_image_search)
        self.image_picker.hints_changed.connect(self.hints_changed)
        self.view_stack.addWidget(self.image_picker)

        self._rebuild_categories()
        self._update_header()

    # ----- construction -----

    def _create_engine(self):
        """The hidden advanced-settings dialog stays the model for launch options so its saving rules are reused."""
        engine = AdvancedSettingsDialog(self._prefix_type(), self.card, self)
        engine.hide()
        return engine

    def _build_header(self, root):
        """Build the back button, cover, title, subtitle and play button."""
        header = QHBoxLayout()
        header.setSpacing(px(18))
        # Back button
        self.back_button = QPushButton(self.tr("←"))
        self.back_button.setObjectName("gamepadBackButton")
        self.back_button.setFocusPolicy(Qt.NoFocus)
        self.back_button.clicked.connect(self._leave_detail)
        header.addWidget(self.back_button, 0, Qt.AlignTop)
        # Cover thumbnail
        self.cover = QLabel()
        self.cover.setObjectName("gamepadDetailCover")
        self.cover.setFixedSize(px(72), px(108))
        self.cover.setAlignment(Qt.AlignCenter)
        header.addWidget(self.cover)
        # Title and subtitle
        titles = QVBoxLayout()
        titles.setSpacing(px(4))
        self.title = QLabel()
        self.title.setObjectName("gamepadDetailTitle")
        self.subtitle = QLabel()
        self.subtitle.setObjectName("gamepadDetailSubtitle")
        titles.addStretch()
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        titles.addStretch()
        header.addLayout(titles, 1)
        # Play / Stop button
        self.play_button = QPushButton()
        self.play_button.setObjectName("gamepadPlayButton")
        self.play_button.setFocusPolicy(Qt.NoFocus)
        self.play_button.clicked.connect(lambda: self.actions.toggle_game(self.card))
        header.addWidget(self.play_button, 0, Qt.AlignVCenter)
        root.addLayout(header)

    # ----- categories and rows -----

    def _category_definitions(self):
        """Categories shown on the left, with Wine Tools only for Wine and Proton games."""
        categories = [("actions", self.tr("Play & Actions"), self._actions_rows), ("general", self.tr("General"), self._general_rows)]
        if CURRENT_PLATFORM.supports(Feature.WINE_CONFIGURATION):
            categories.append(("environment", self.tr("Environment Variables"), self._environment_rows))
        if any(CURRENT_PLATFORM.supports(feature) for feature in (Feature.GAMESCOPE, Feature.RT_UPSCALER, Feature.MAGPIE)):
            categories.append(("display", self.tr("Upscaling"), self._display_rows))
        categories += [("launch", self.tr("Advanced Settings"), self._launch_rows), ("images", self.tr("Images"), self._images_rows)]
        if self._prefix_type() in ("wine", "proton"):
            categories.append(("wine", self.tr("Wine Tools"), self._wine_rows))
        return categories

    def _actions_rows(self):
        """Rows to play the game, open its logs and files, and manage the entry."""
        is_wine = self._prefix_type() in ("wine", "proton")
        rows = [
            self._row("action", lambda: self.tr("■ Stop") if self._is_running() else self.tr("▶ Play"), None, lambda: self.actions.toggle_game(self.card)),
            self._row("action", self.tr("Show logs"), None, lambda: self.actions.show_logs(self.card)),
            self._row("action", self.tr("Browse files"), None, lambda: self.actions.browse_files(self.card)),
        ]
        if is_wine:
            rows.append(self._row("action", self.tr("Open texthooker"), None, lambda: self.actions.open_texthooker(self.card)))
        rows += self._tracking_rows()
        rows += [
            self.tr("Shortcuts"),
            self._row("action", self.tr("Create desktop shortcut"), None, lambda: self._create_shortcut(self.actions.desktop_shortcut)),
        ]
        if CURRENT_PLATFORM.supports(Feature.STEAM_SHORTCUTS):
            rows.append(self._row("action", self.tr("Add to Steam"), None, lambda: self._create_shortcut(self.actions.steam_shortcut)))
        rows += [
            self.tr("Manage"),
            self._row("action", self.tr("Export"), None, lambda: self.actions.export(self.card)),
            self._row("action", self.tr("Duplicate"), None, lambda: self.actions.duplicate(self.card)),
            self._row("action", self.tr("Delete"), None, lambda: self.actions.delete(self.card), danger=True),
        ]
        return rows

    def _general_rows(self):
        """Rows for the name, executable, prefix, label, metadata and save data."""
        rows = [
            self._row("text", self.tr("Name"), lambda: self.card.name, lambda: self._edit_text(self.tr("Name"), self.card.name, self._set_name)),
            self._row("path", self.tr("Executable"), lambda: self.card.path,
                      lambda: self._choose_path(self.tr("Executable"), self.card.path, self._set_card_attr("path"), self.tr("Select Game Executable"))),
            self._row("choice", self.tr("Prefix"), lambda: self.card.prefix, self._choose_prefix),
        ]
        if CURRENT_PLATFORM.supports(Feature.PREFIXES):
            rows.append(self._row("action", self.tr("Create new prefix"), None, self._add_prefix, sub=True))
        return rows + [
            self._row("choice", self.tr("Label"), lambda: self.card.label or self.tr("No label"), self._choose_label),
            self._row("action", self.tr("Create new label"), None, self._add_label, sub=True),
            self._metadata_row(),
            self.tr("Save data"),
            self._row("action", self.tr("Save data locations"), self._savedata_summary, self._configure_savedata),
            self._row("toggle", self.tr("Sync save data to Google Drive"), lambda: bool(self.card.gdrive), lambda: self._toggle_card_attr("gdrive")),
        ]

    def _environment_rows(self):
        """A toggle per environment variable that applies to this prefix type."""
        rows = []
        definitions = self.settings.get(config.USER_CONF_ENV_VARIABLE_LIST, config.ENV_VARIABLES)
        prefix_type = self._prefix_type()
        for definition in definitions:
            required = definition.get("req")
            if required and required != prefix_type:
                continue
            rows.append(self._row("toggle", definition.get("name") or definition["id"],
                                  lambda d=definition: self.card.envvar.get(d["key"]) == d["value"],
                                  lambda d=definition: self._toggle_env(d),
                                  description=f"{definition['key']}={definition['value']}"))
        rows.append(self._row("action", self.tr("Manage environment variables"), None, self._manage_environment))
        return rows

    def _display_rows(self):
        """Gamescope and linux-rt-upscaler rows."""
        gamescope_available = config.GAMESCOPE_INSTALLED
        rows = []
        if CURRENT_PLATFORM.supports(Feature.GAMESCOPE):
            rows += [
                self.tr("Gamescope"),
                self._row("toggle", self.tr("Gamescope"), lambda: self.card.gamescope.enabled == "true", self._toggle_gamescope, enabled=gamescope_available,
                          description="" if gamescope_available else self.tr("Gamescope is not installed.")),
                self._row("text", self.tr("Gamescope parameters"), lambda: self.card.gamescope.parameters,
                          lambda: self._edit_text(self.tr("Gamescope parameters"), self.card.gamescope.parameters, self._set_gamescope_parameters),
                          enabled=gamescope_available),
            ]
        # linux-rt-upscaler, only where supported
        if CURRENT_PLATFORM.supports(Feature.RT_UPSCALER):
            upscaler_available = config.RT_UPSCALING_INSTALLED
            rows += [
                self.tr("linux-rt-upscaler"),
                self._row("toggle", self.tr("linux-rt-upscaler"), lambda: self.card.rtUpscaler.enabled == "true", self._toggle_upscaler, enabled=upscaler_available,
                          description="" if upscaler_available else self.tr("linux-rt-upscaler is not installed.")),
                self._row("choice", self.tr("Profile"), lambda: self.upscaler_profile or self.tr("Automatic / none"), self._choose_upscaler_profile,
                          enabled=upscaler_available),
                self._row("text", self.tr("Crop top"), lambda: self.tr("{0} px").format(self.upscaler_crop_top) if self.upscaler_crop_top else self.tr("None"),
                          lambda: self._edit_text(self.tr("Crop top (px)"), str(self.upscaler_crop_top or ""), self._set_crop_top, numeric=True),
                          enabled=upscaler_available, description=self.tr("Pixels to cut from the top of the game window, e.g. a title bar.")),
                self._row("text", self.tr("Extra parameters"), lambda: self.upscaler_extra,
                          lambda: self._edit_text(self.tr("Upscaler parameters"), self.upscaler_extra, self._set_upscaler_extra), enabled=upscaler_available),
            ]
        # Magpie, Windows only
        if CURRENT_PLATFORM.supports(Feature.MAGPIE):
            from magpie_manager import MagpieManager
            magpie_available = MagpieManager.is_configured()
            magpie_enabled = lambda: magpie_available and self.card.magpie.enabled
            rows += [
                self.tr("Magpie"),
                self._row("toggle", self.tr("Magpie"), magpie_enabled, self._toggle_magpie, enabled=lambda: magpie_available,
                          description=self._magpie_description(magpie_available)),
                self._row("choice", self.tr("Copy settings from"), lambda: self.card.magpie.base_profile or self.tr("Default profile"),
                          self._choose_magpie_profile, enabled=magpie_enabled, sub=True),
                self._row("choice", self.tr("Auto scale"), lambda: self._magpie_auto_scale_options()[self.card.magpie.auto_scale],
                          self._choose_magpie_auto_scale, enabled=magpie_enabled, sub=True),
            ]
        return rows

    def _magpie_description(self, available):
        """Explain the Magpie toggle, with the window found on an earlier launch."""
        from magpie_manager import MagpieManager
        if not available:
            return self.tr("Set the path to Magpie.exe in Settings → Upscaling.")
        window = MagpieManager.get_detected_window(self.card.name)
        if window:
            return self.tr("Scales {0} (window class {1}) with the Magpie profile \"{2}\".").format(
                window[0], window[1], MagpieManager.profile_name(self.card.name))
        return self.tr("The Magpie profile is created when the game window appears on the next launch.")

    def _magpie_auto_scale_options(self):
        return {"fullscreen": self.tr("Fullscreen"), "windowed": self.tr("Windowed")}

    def _toggle_magpie(self):
        """Turn Magpie on or off for the game."""
        self.card.magpie.enabled = not self.card.magpie.enabled
        self._changed()

    def _choose_magpie_profile(self):
        """Offer Magpie's profiles to copy the scaling settings from."""
        from magpie_manager import MagpieManager
        profiles = MagpieManager.list_profiles()
        current = self.card.magpie.base_profile
        if current and current not in profiles:
            profiles.append(current)
        options = [(self.tr("Default profile"), "")] + [(profile, profile) for profile in profiles]

        def chosen(value):
            self.card.magpie.base_profile = value
            self._changed()
        self._show_choice(self.tr("Copy settings from"), options, current, chosen)

    def _choose_magpie_auto_scale(self):
        """Fullscreen or windowed auto scaling."""
        options = [(text, value) for value, text in self._magpie_auto_scale_options().items()]

        def chosen(value):
            self.card.magpie.auto_scale = value
            self._changed()
        self._show_choice(self.tr("Auto scale"), options, self.card.magpie.auto_scale, chosen)

    def _launch_rows(self):
        """Advanced launch rows backed by the hidden advanced settings dialog."""
        engine = self.advanced_engine
        prefix_type = self._prefix_type()
        is_wine = prefix_type in ("wine", "proton")
        rows = []
        # UMU settings only apply to Proton
        if prefix_type == "proton":
            rows += [self._engine_text_row(self.tr("UMU store"), engine.edit_umu_store), self._engine_text_row(self.tr("UMU ID"), engine.edit_umu_id)]
        rows += [
            self._engine_text_row(self.tr("Pre-launch command"), engine.edit_pre_args),
            self._engine_text_row(self.tr("Game arguments"), engine.edit_arguments),
            self.tr("Scripts"),
            self._engine_path_row(self.tr("Pre-launch script"), engine.edit_pre_script),
            self._row("toggle", self.tr("Wait for the game before running the script"), engine.chk_pre_script_wait.isChecked,
                      lambda: self._toggle_engine_checkbox(engine.chk_pre_script_wait)),
            self._engine_path_row(self.tr("Exit script"), engine.edit_exit_script),
        ]
        # Time tracking autostart
        if engine.timetracking_enabled:
            rows += [self.tr("Time tracking"), self._row("choice", self.tr("Start tracking automatically"), self._autostart_text, self._choose_autostart)]
        # Network isolation for Wine games
        if is_wine and engine.platform.supports(Feature.NETWORK_ISOLATION):
            available = engine.chk_disable_network.isEnabled()
            rows += [self.tr("Network"),
                     self._row("toggle", self.tr("Disable network"), engine.chk_disable_network.isChecked,
                               lambda: self._toggle_engine_checkbox(engine.chk_disable_network), enabled=available,
                               description=engine.lbl_disable_network_help.text())]
        # PC-98 compatibility options
        if engine.pc98_combos:
            rows.append(self.tr("PC-98 compatibility"))
            for field_name, combo in engine.pc98_combos.items():
                rows.append(self._row("choice", self._pc98_label(field_name), combo.currentText, lambda c=combo, f=field_name: self._choose_combo(self._pc98_label(f), c, self._changed)))
        return rows

    def _images_rows(self):
        """Image previews plus rows to change the cover and layout."""
        has_cover = bool(SystemUtils.get_cover_path(self.card.cover_path, self.card.vndb))
        has_layout = bool(self.card.layout_path and Path(self.card.layout_path).expanduser().is_file())
        return [
            self._images_preview(),
            self._row("choice", self.tr("Vertical cover"), lambda: self.tr("Change") if has_cover else self.tr("Not set"),
                      lambda: self._choose_image_source(GamepadImagePicker.ROLE_VERTICAL)),
            self._row("choice", self.tr("Horizontal layout"), lambda: self.tr("Change") if has_layout else self.tr("Not set"),
                      lambda: self._choose_image_source(GamepadImagePicker.ROLE_HORIZONTAL),
                      description=self.tr("Wide artwork shown behind the library and on this page.")),
        ]

    def _images_preview(self):
        """Widget showing the current cover and layout side by side."""
        preview = QWidget()
        layout = QHBoxLayout(preview)
        layout.setContentsMargins(px(20), px(12), px(20), px(16))
        layout.setSpacing(px(24))
        for caption, path, width in ((self.tr("Vertical cover"), SystemUtils.get_cover_path(self.card.cover_path, self.card.vndb), 120),
                                     (self.tr("Horizontal layout"), self.card.layout_path, 380)):
            column = QVBoxLayout()
            column.setSpacing(px(6))
            title = QLabel(caption)
            title.setObjectName("gamepadRowHelp")
            image = QLabel(self.tr("None"))
            image.setObjectName("gamepadImagePreview")
            image.setAlignment(Qt.AlignCenter)
            image.setFixedSize(width, px(180))
            pixmap = QPixmap(str(Path(path).expanduser())) if path else QPixmap()
            if not pixmap.isNull():
                image.setPixmap(pixmap.scaled(image.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
            column.addWidget(title)
            column.addWidget(image)
            layout.addLayout(column)
        layout.addStretch()
        return preview

    def _choose_image_source(self, role):
        """Offer VNDB, SteamGridDB or removal for the cover or layout."""
        is_cover = role == GamepadImagePicker.ROLE_VERTICAL
        title = self.tr("Vertical cover") if is_cover else self.tr("Horizontal layout")
        options = [(self.tr("Search VNDB"), "vndb"), (self.tr("Search SteamGridDB"), "sgdb")]
        if (self.card.cover_path if is_cover else self.card.layout_path):
            options.append((self.tr("Remove"), "remove"))

        def chosen(value):
            if value == "remove":
                self._apply_images({"cover_path": "", "cover_source_url": ""} if is_cover else {"layout_path": "", "layout_source_url": ""})
                return
            self.view_stack.setCurrentWidget(self.image_picker)
            self.image_picker.start(role, value, self.card.name)
            self.hints_changed.emit()
        self._show_choice(title, options, "vndb", chosen)

    def _apply_images(self, updates):
        """Store the picked images and save right away."""
        for field, value in updates.items():
            setattr(self.card, field, value)
        self._close_overlay()
        self._category_changed(self.category_list.currentRow())
        self._set_pane("rows")
        self._changed()
        self._flush_autosave()

    def _edit_image_search(self, term):
        """Open the text page to change the image search term."""
        self._edit_text(self.tr("Search"), term, lambda value: value and self.image_picker.search(value), return_page=self.image_picker)

    def _wine_rows(self):
        """Wine utility rows plus the registry tools when supported."""
        engine = self.advanced_engine
        rows = [
            self._row("action", self.tr("Registry editor"), None, lambda: self.actions.run_wine_utility(self.card, "regedit")),
            self._row("action", self.tr("Wine configuration"), None, lambda: self.actions.run_wine_utility(self.card, "winecfg")),
            self._row("action", self.tr("File manager"), None, lambda: self.actions.run_wine_utility(self.card, "winefile")),
            self._row("action", self.tr("Windows command prompt"), None, lambda: self.actions.run_wine_utility(self.card, "wineconsole")),
            self._row("action", self.tr("Bash terminal"), None, lambda: self.actions.open_bash(self.card)),
        ]
        # Registry tools
        if engine.platform.supports(Feature.REGISTRY_MANAGEMENT):
            rows += [
                self.tr("Registry"),
                self._engine_text_row(self.tr("Registry path"), engine.edit_registry_path),
                self._row("action", self.tr("Auto-detect registry path"), None, self._detect_registry),
                self._row("action", self.tr("Copy registry data to another prefix"), None, self._copy_registry),
            ]
        return rows

    # ----- time tracking -----

    def _tracking_enabled(self):
        """Whether time tracking is enabled in the settings."""
        return self.settings.get(config.USER_CONF_TIMETRACKER, {}).get("timetracking", False)

    def _tracking_rows(self):
        """Live session numbers, only while the game runs with time tracking on, like the desktop sidebar's Time Tracking box."""
        if not (self._is_running() and self._tracking_enabled()):
            return []
        stat = lambda key: lambda: self.tracking_stats.get(key, "00:00:00")
        return [
            self.tr("Time tracking"),
            self._row("info", self.tr("Session length"), stat("session_length")),
            self._row("info", self.tr("Session playtime"), stat("session_playtime")),
            self._row("info", self.tr("Total playtime"), stat("total_playtime")),
            self._row("action", self.tr("Choose the tracking window"), None, self._choose_tracking_window,
                      description=self.tr("Use it when the game's window isn't picked up on its own.")),
        ]

    def _tracking_updated(self, name, stats):
        """Store the live tracking numbers for this game and refresh the rows."""
        if name == self.card.name:
            self.tracking_stats = stats
            self._refresh_rows()

    def _choose_tracking_window(self):
        """Controller version of the desktop's Manual Tracking Selection: the open windows, plus stopping the current tracking."""
        name = self.card.name
        manager = self.actions.process_manager
        tracker = manager.get_tracker(name)
        if not tracker or not tracker.tracker:
            logger.warning(f"No active tracker found for {name}. Creating one.")
            tracker = manager.start_timetracker(name, self.card, self.settings.get(config.USER_CONF_TIMETRACKER, {}))
        windows = [(title, wid) for title, wid in TimetrackerSystemUtils.get_window_list(tracker.tracker.desktop_utils) if title]
        # Stop goes last so a quick A press doesn't stop tracking.
        options = [(title, (title, wid)) for title, wid in windows] + [(self.tr("Stop current tracking"), None)]

        def chosen(value):
            if value is None:
                manager.stop_tracking(name)
                self.tracking_stats = {}
                self._refresh_rows()
            else:
                manager.start_manual_tracking(name, value[1], value[0])
        self._show_choice(self.tr("Tracking window"), options, "", chosen)

    def _rebuild_actions_keeping_row(self):
        """Rebuild Play & Actions when rows come or go (time tracking), keeping the selected row."""
        if not self.categories or self.categories[self.category_list.currentRow()][0] != "actions":
            return
        label = self.rows[self.row_index].label.text() if self.rows else ""
        self._rebuild_current_category()
        labels = [row.label.text() for row in self.rows]
        self.row_index = labels.index(label) if label in labels else 0
        self._update_selection()

    def _engine_text_row(self, label, line_edit):
        """Text row that edits a line edit of the advanced settings dialog."""
        return self._row("text", label, line_edit.text, lambda: self._edit_text(label, line_edit.text(), lambda value: self._set_engine_text(line_edit, value)))

    def _engine_path_row(self, label, line_edit):
        """Path row that edits a script line edit of the advanced settings dialog."""
        return self._row("path", label, line_edit.text,
                         lambda: self._choose_path(label, line_edit.text(), lambda value: self._set_engine_text(line_edit, value), self.tr("Select Script File")))

    def _pc98_label(self, field_name):
        """Readable label for a PC-98 compatibility field."""
        labels = {
            "model": self.tr("Machine model"),
            "base_clock": self.tr("CPU base clock"),
            "cpu_multiplier": self.tr("CPU clock multiplier"),
            "ram_size": self.tr("RAM size (MB)"),
            "sound_board": self.tr("Sound board"),
            "gdc": self.tr("GDC"),
        }
        return labels.get(field_name, field_name)

    # ----- panel hooks -----

    def _leave_panel(self):
        """Leave the detail page when B is pressed on the categories."""
        self._leave_detail()

    def _handle_special_action(self, widget, action):
        """Forward actions to the prefix creator or image picker, and X to play."""
        if self.prefix_creator and widget is self.prefix_creator:
            self.prefix_creator.handle_gamepad_action(action)
            return True
        if action == "primary_action" and widget is not self.text_page:
            self.actions.toggle_game(self.card)
            return True
        if widget is self.image_picker:
            self.image_picker.handle_gamepad_action(action)
            return True
        return False

    def _rows_hints(self):
        """Controller hints while the rows pane is active."""
        return hint(GAME_DETAIL_ROWS)

    def _categories_hints(self):
        """Controller hints while the category list is active."""
        return hint(GAME_DETAIL_CATEGORIES)

    def focus_controller(self):
        """Give focus to the image picker, the prefix creator or the panel."""
        if self.view_stack.currentWidget() is self.image_picker:
            self.image_picker.stack.currentWidget().setFocus(Qt.OtherFocusReason)
        elif self.prefix_creator and self.view_stack.currentWidget() is self.prefix_creator:
            self.prefix_creator.focus_controller()
        else:
            super().focus_controller()

    def gamepad_hints(self):
        """Hints for the image picker, prefix creator, a running search or the panel."""
        if self.view_stack.currentWidget() is self.image_picker:
            return self.image_picker.gamepad_hints()
        if self.prefix_creator and self.view_stack.currentWidget() is self.prefix_creator:
            return self.prefix_creator.gamepad_hints()
        return self._search_hints() or super().gamepad_hints()

    def _create_shortcut(self, create):
        """Run a shortcut action and flash its row green when it succeeds."""
        row = self.rows[self.row_index]
        if create(self.card):
            row.flash_success()

    # ----- value setters -----

    def _changed(self):
        """Refresh the page and schedule an autosave."""
        self._refresh_rows()
        self._update_header()
        self._autosave_timer.start()

    def _set_card_attr(self, attribute):
        """Return a setter that stores a value on the card and schedules an autosave."""
        def apply(value):
            setattr(self.card, attribute, value)
            self._changed()
        return apply

    def _metadata_chosen(self, _title, metadata_id):
        """Store a new metadata ID and download its cover."""
        metadata_id = metadata_id.strip()
        if metadata_id == self.card.vndb:
            return
        self._set_card_attr("vndb")(metadata_id)
        self._fetch_metadata()

    def _fetch_metadata(self):
        """Download the cover (and the original title from VNDB) for a new ID, like the desktop sidebar does."""
        metadata_id = self.card.vndb.lower()
        name = self.card.name
        # SteamGridDB: download the cover
        if metadata_id.startswith("sgdb"):
            from steamgrid_manager import SteamGridDbCoverWorker, SteamGridDbManager
            numeric_id = metadata_id[4:].lstrip(":")
            api_key = SteamGridDbManager._get_api_key()
            if not numeric_id.isdigit():
                logger.warning(f"Invalid SteamGridDB ID: {self.card.vndb}")
                return
            if not api_key:
                message = self.tr("No SteamGridDB API key is set, so the cover was not downloaded. Add your key in Settings → General.")
                self._show_choice(message, [(self.tr("OK"), None)], None, lambda _value: None)
                return
            worker = SteamGridDbCoverWorker(name, int(numeric_id), api_key)

            def cover_ready(game_name, cover_path, source_url):
                if not cover_path:
                    logger.warning(f"No SteamGridDB cover was downloaded for {game_name}.")
                self._metadata_ready(worker, game_name, {"cover_path": cover_path, "cover_source_url": source_url} if cover_path else {})
            worker.cover_ready.connect(cover_ready)
        # VNDB: download the cover and original title
        elif metadata_id:
            from vndb_manager import VndbManager, VndbWorker
            worker = VndbWorker(name, self.card.vndb, self.card.cover_path)

            def vndb_ready(game_name, results):
                values = {}
                if results:
                    cover_path = SystemUtils.get_cover_path(cover_path=results[0].get("target_path"), vndb_id=results[0].get("id"))
                    values = {"ogtitle": VndbManager.get_original_title(results[0]), "cover_path": cover_path}
                self._metadata_ready(worker, game_name, values)
            worker.finished.connect(vndb_ready)
        else:
            return
        running_workers.add(worker)
        worker.start()

    def _metadata_ready(self, worker, game_name, values):
        """Apply downloaded metadata to the open page, or straight to the saved game if it was closed."""
        worker.wait()
        running_workers.discard(worker)
        if not values:
            return
        if shiboken6.isValid(self) and self.card.name == game_name:
            # Through the open page, so its pending autosave does not write the old cover back.
            for attribute, value in values.items():
                setattr(self.card, attribute, value)
            self._changed()
            return
        card = GameManager.get_game(game_name)
        if card:
            for attribute, value in values.items():
                setattr(card, attribute, value)
            GameManager.update_game(game_name, card.to_dict())

    def reload_metadata(self):
        saved = GameManager.get_game(self.card.name)
        if not saved:
            return
        for attribute in ("cover_path", "cover_source_url", "ogtitle"):
            setattr(self.card, attribute, getattr(saved, attribute))
        self._refresh_rows()
        self._update_header()

    def _toggle_card_attr(self, attribute):
        """Flip a boolean card attribute."""
        setattr(self.card, attribute, not getattr(self.card, attribute))
        self._changed()

    def _set_name(self, value):
        """Rename the game when the new name is not empty."""
        if value:
            self.card.name = value
            self._changed()

    def _set_engine_text(self, line_edit, value):
        """Set a line edit of the advanced settings dialog."""
        line_edit.setText(value)
        self._changed()

    def _toggle_engine_checkbox(self, checkbox):
        """Flip a checkbox of the advanced settings dialog."""
        checkbox.setChecked(not checkbox.isChecked())
        self._changed()

    def _toggle_env(self, definition):
        """Add or remove an environment variable from the game."""
        envvar = dict(self.card.envvar)
        if envvar.get(definition["key"]) == definition["value"]:
            envvar.pop(definition["key"], None)
        else:
            envvar[definition["key"]] = definition["value"]
        self.card.envvar = envvar
        self._changed()

    def _toggle_gamescope(self):
        """Turn Gamescope on or off for the game."""
        self.card.gamescope.enabled = "false" if self.card.gamescope.enabled == "true" else "true"
        self._changed()

    def _set_gamescope_parameters(self, value):
        """Store the Gamescope parameters."""
        self.card.gamescope.parameters = value
        self._changed()

    def _toggle_upscaler(self):
        """Turn linux-rt-upscaler on or off for the game."""
        self.card.rtUpscaler.enabled = "false" if self.card.rtUpscaler.enabled == "true" else "true"
        self._changed()

    def _choose_upscaler_profile(self):
        """Offer the profiles found in the upscaler config."""
        options = [(self.tr("Automatic / none"), "")]
        profiles = upscaler_options.load_profiles(self.card.rtUpscaler.parameters)
        if self.upscaler_profile and self.upscaler_profile not in profiles:
            profiles.append(self.upscaler_profile)
        options += [(profile, profile) for profile in profiles]

        def chosen(value):
            self.upscaler_profile = value
            self._sync_upscaler_parameters()
        self._show_choice(self.tr("Upscaler profile"), options, self.upscaler_profile, chosen)

    def _set_crop_top(self, value):
        """Store the crop top value in pixels."""
        self.upscaler_crop_top = int(value) if value else 0
        self._sync_upscaler_parameters()

    def _set_upscaler_extra(self, value):
        """Store the extra upscaler parameters without the common options."""
        self.upscaler_extra = upscaler_options.strip_common(value)
        self._sync_upscaler_parameters()

    def _sync_upscaler_parameters(self):
        """Rebuild the upscaler parameter string from its parts."""
        self.card.rtUpscaler.parameters = upscaler_options.build(self.upscaler_extra, self.upscaler_profile, self.upscaler_crop_top)
        self._changed()

    def _autostart_text(self):
        """Text for the time tracking autostart setting."""
        engine = self.advanced_engine
        if engine.chk_use_global_timetracker_autostart.isChecked():
            return self.tr("Use global setting")
        return self.tr("Always") if engine.chk_timetracker_autostart.isChecked() else self.tr("Never")

    def _choose_autostart(self):
        """Choose between the global, always or never autostart setting."""
        engine = self.advanced_engine
        current = "global" if engine.chk_use_global_timetracker_autostart.isChecked() else ("always" if engine.chk_timetracker_autostart.isChecked() else "never")

        def chosen(value):
            engine.chk_use_global_timetracker_autostart.setChecked(value == "global")
            engine.chk_timetracker_autostart.setChecked(value == "always")
            self._changed()
        options = [(self.tr("Use global setting"), "global"), (self.tr("Always"), "always"), (self.tr("Never"), "never")]
        self._show_choice(self.tr("Start tracking automatically"), options, current, chosen)

    def _choose_prefix(self):
        """Pick another prefix and rebuild the rows that depend on its type."""
        def chosen(value):
            if value == self.card.prefix:
                return
            self.advanced_engine.accept()
            self.card.prefix = value
            self.advanced_engine = self._create_engine()
            self._rebuild_categories()
            self._changed()
        self._show_choice(self.tr("Prefix"), [(name, name) for name in self.prefixes], self.card.prefix, chosen)

    def _choose_label(self):
        """Pick one of the saved labels."""
        labels = self.settings.get(config.USER_CONF_SAVED_LABELS, [])
        options = [(self.tr("No label"), "")] + [(label, label) for label in labels]
        self._show_choice(self.tr("Label"), options, self.card.label, self._set_card_attr("label"))

    def _add_label(self):
        """Ask for the name of a new label."""
        self._edit_text(self.tr("New label"), "", self._create_label)

    def _create_label(self, label):
        """Save a new label and assign it to the game."""
        label = label.strip()
        if not label:
            return
        labels = self.settings.get(config.USER_CONF_SAVED_LABELS, [])
        if label not in labels:
            labels.append(label)
            self.settings.set(config.USER_CONF_SAVED_LABELS, labels)
        self.card.label = label
        self._changed()

    def _add_prefix(self):
        """Open the controller create-prefix form over this screen; B or its back button returns here."""
        from ui.gamepad.prefixes import GamepadPrefixes
        subtitle = self.tr("For {0}  ·  It is selected for this game once created").format(self.card.name)
        self.prefix_creator = GamepadPrefixes(create_only=True, subtitle=subtitle)
        self.prefix_creator.created.connect(self._prefix_created)
        self.prefix_creator.cancelled.connect(self._close_prefix_creator)
        self.prefix_creator.chrome_changed.connect(self.hints_changed)
        self.view_stack.addWidget(self.prefix_creator)
        self.view_stack.setCurrentWidget(self.prefix_creator)
        self.prefix_creator.focus_controller()
        self.hints_changed.emit()

    def _close_prefix_creator(self):
        """Remove the prefix creation page and return to the rows."""
        creator = self.prefix_creator
        self.prefix_creator = None
        self.view_stack.setCurrentWidget(self.detail_page)
        self.view_stack.removeWidget(creator)
        creator.deleteLater()
        self.detail_page.setFocus(Qt.OtherFocusReason)
        self.hints_changed.emit()

    def _prefix_created(self, created):
        """Assign the newly created prefix and rebuild the rows."""
        self._close_prefix_creator()
        self.prefixes = PrefixManager.get_all_prefixes()
        self.advanced_engine.accept()
        self.card.prefix = created
        self.advanced_engine = self._create_engine()
        self._rebuild_categories()
        self._changed()

    def _manage_environment(self):
        """Open the environment variable manager as a subpage."""
        page = GamepadEnvVars(show_global=False, subtitle=self.tr("For {0}  ·  Changes are saved right away").format(self.card.name))
        page.changed.connect(lambda: self._env_definitions_changed(page))
        page.closed.connect(lambda: self._close_subpage(self.tr("Manage environment variables")))
        self._open_subpage(page)

    def _env_definitions_changed(self, page):
        """Drop this game's values for keys that are no longer defined, like GameManager.cleanup_env_vars did on disk."""
        keys = page.defined_keys()
        if any(key not in keys for key in self.card.envvar):
            self.card.envvar = {key: value for key, value in self.card.envvar.items() if key in keys}
            self._changed()

    def _configure_savedata(self):
        """Open the save data locations page as a subpage."""
        page = GamepadSavedataConfig(self.card.name, self.card.to_dict())
        page.saved.connect(self._savedata_saved)
        page.closed.connect(lambda: self._close_subpage(self.tr("Save data locations")))
        self._open_subpage(page)

    def _savedata_saved(self, savedata_config):
        """Store the new save data locations."""
        self.card.savedata = SavedataConfig.from_dict(savedata_config)
        self.card.savedata_path = self.card.savedata.primary_path()
        self._changed()

    def _savedata_synced(self, name, result):
        """A sync with no locations set recovers them from the Drive hint and saves them; show them here and keep autosave from writing the old ones back."""
        restored = result.get("restored_savedata_config")
        if name != self.card.name or not restored:
            return
        self.card.savedata = SavedataConfig.from_dict(restored)
        self.card.savedata_path = self.card.savedata.primary_path()
        self._refresh_rows()

    def _savedata_summary(self):
        """Short text describing the save data locations."""
        return savedata_summary(self.card.to_dict()) or self.tr("Not set")

    def _detect_registry(self):
        """Auto-detect the registry path in the advanced settings dialog."""
        self.advanced_engine._auto_detect_registry_path()
        self._changed()

    def _copy_registry(self):
        """Pick a target prefix to copy the registry data to."""
        engine = self.advanced_engine
        if not engine.edit_registry_path.text().strip():
            message_box.warning(self, self.tr("Registry Path Required"), self.tr("Enter or auto-detect a registry path first."))
            return
        targets = engine.registry_copy_targets()
        if not targets:
            message_box.information(self, self.tr("No Target Prefix"), self.tr("There are no other Wine or Proton prefixes available."))
            return
        self._show_choice(self.tr("Copy registry data to"), [(name, name) for name in targets], None, self._run_registry_copy)

    def _run_registry_copy(self, target_prefix):
        """Copy the registry data and report any failure."""
        try:
            self.advanced_engine.copy_registry_to(target_prefix, self)
        except Exception as error:
            logger.exception("Registry copy failed")
            message_box.critical(self, self.tr("Registry Copy Failed"), str(error))

    # ----- saving and header -----

    def _flush_autosave(self):
        """Save now if an autosave is pending."""
        if self._autosave_timer.isActive():
            self._autosave_timer.stop()
            self._perform_autosave()

    def _perform_autosave(self):
        """Write the advanced settings and the card to the games file."""
        self.advanced_engine.accept()
        try:
            GameManager.update_game(self.original_name, self.card.to_dict())
        except RuntimeError:
            logger.exception(f"Could not autosave game {self.original_name}")
            return
        self.original_name = self.card.name
        self._update_header()
        self.game_changed.emit(self.card.name)

    def save(self):
        """Compatibility entry point; gamepad editing is autosaved."""
        self._flush_autosave()

    def _leave_detail(self):
        """Stop image downloads, save and return to the library."""
        self.image_picker._cancel_workers()
        self._flush_autosave()
        self.back_requested.emit()

    def _update_header(self):
        """Update the header title, subtitle, play button and cover."""
        self.title.setText(self.card.name)
        parts = [self.card.prefix]
        if self.card.label:
            parts.append(self.card.label)
        date = self.card.last_played.split(" ")[0] if self.card.last_played else ""
        parts.append(self.tr("Last played {0}").format(date) if date else self.tr("Never played"))
        self.subtitle.setText("  ·  ".join(part for part in parts if part))
        self._update_play_button()
        path = SystemUtils.get_cover_path(self.card.cover_path, self.card.vndb)
        pixmap = QPixmap(path) if path else QPixmap()
        if pixmap.isNull():
            self.cover.clear()
            return
        scaled = pixmap.scaled(self.cover.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        x = max(0, (scaled.width() - self.cover.width()) // 2)
        y = max(0, (scaled.height() - self.cover.height()) // 2)
        self.cover.setPixmap(scaled.copy(x, y, self.cover.width(), self.cover.height()))

    def _is_running(self):
        """Whether this game is running."""
        return self.actions.process_manager.is_game_running(self.card.name)

    def _update_play_button(self):
        """Show Play or Stop depending on whether the game runs."""
        running = self._is_running()
        self.play_button.setText(self.tr("■ Stop") if running else self.tr("▶ Play"))
        self.play_button.setProperty("running", running)
        self.play_button.style().unpolish(self.play_button)
        self.play_button.style().polish(self.play_button)

    def _action_changed(self):
        """Report that an action changed the game."""
        self.game_changed.emit(self.card.name)

    def _running_state_changed(self, name):
        """Update the play button and tracking rows when this game starts or stops."""
        if name == self.card.name:
            if not self._is_running():
                self.tracking_stats = {}
            self._update_play_button()
            self._rebuild_actions_keeping_row()

    def _prefix_type(self):
        """Type of the game's prefix, wine by default."""
        return self.prefixes.get(self.card.prefix, {}).get("type", "wine")

    def closeEvent(self, event):
        """Stop image downloads and save before closing."""
        self.image_picker._cancel_workers()
        self._flush_autosave()
        super().closeEvent(event)
