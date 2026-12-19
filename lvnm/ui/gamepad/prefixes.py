import config
from pathlib import Path
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget
from prefix_manager import PrefixManager
from runner_manager import RunnerManagerInterface
from settings_manager import SettingsManager
from ui.gamepad import message_box
from ui.gamepad.hints import hint, PREFIXES_CATEGORIES, PREFIXES_CREATE_ONLY, PREFIXES_ROWS, PREFIXES_ROWS_NEW, PREFIXES_ROWS_UNSAVED
from ui.gamepad.scaling import px
from ui.gamepad.settings_panel import GamepadSettingsPanel

class GamepadPrefixes(GamepadSettingsPanel):
    """
    Controller version of the Prefixes section: prefixes on the left, the selected prefix's edit form, Wine tools and
    management actions on the right. "Create new prefix" opens the same fields as an empty form.
    Edits are kept as a draft per prefix until saved.
    """
    chrome_changed = Signal()
    nav_focus_requested = Signal()
    created = Signal(str)
    # Carries the name of a game picked under "Used by", for the shell to open its detail page
    game_requested = Signal(str)
    cancelled = Signal()
    CATEGORY_ITEM_HEIGHT = 68
    CATEGORY_LIST_WIDTH = 400
    CREATE_KEY = "\0create"

    def __init__(self, parent=None, create_only=False, subtitle=""):
        """Load the prefixes through a hidden desktop PrefixTab and build the list."""
        self.create_only = create_only
        self.subtitle = subtitle
        super().__init__("gamepadPrefixes", parent)
        from ui.prefix_tab import PrefixTab
        self.engine = PrefixTab()
        self.engine.setParent(self)
        self.engine.hide()
        self.settings = SettingsManager()
        self.drafts = {}
        self.create_draft = self._new_create_draft()
        self.hints_changed.connect(self.chrome_changed)
        self._rebuild_categories()
        if create_only:
            self.category_list.hide()
            self.category_separator.hide()
            self._enter_rows()

    # ----- panel hooks -----

    def _build_header(self, root):
        """Build the optional back button, title and sort subtitle."""
        header = QHBoxLayout()
        header.setSpacing(px(18))
        # Back button only when embedded in another screen
        if self.create_only:
            back = QPushButton("←")
            back.setObjectName("gamepadBackButton")
            back.setFocusPolicy(Qt.NoFocus)
            back.clicked.connect(self.cancelled)
            header.addWidget(back, 0, Qt.AlignVCenter)
        # Title and subtitle
        titles = QVBoxLayout()
        titles.setSpacing(px(2))
        title = QLabel(self.tr("Create new prefix") if self.create_only else self.tr("Prefixes"))
        title.setObjectName("gamepadDetailTitle")
        self.sort_label = QLabel()
        self.sort_label.setObjectName("gamepadDetailSubtitle")
        titles.addWidget(title)
        titles.addWidget(self.sort_label)
        header.addLayout(titles, 1)
        root.addLayout(header)

    def _category_definitions(self):
        """Create entry followed by one entry per prefix, unless only creating."""
        engine = self.engine
        names = [engine.prefixes_list.item(index).data(Qt.UserRole) for index in range(engine.prefixes_list.count())]
        categories = [(self.CREATE_KEY, self.tr("＋  Create new prefix"), self._create_rows)]
        if self.create_only:
            return categories
        categories += [(name, name, lambda target=name: self._prefix_rows(target)) for name in names]
        return categories

    def _rebuild_categories(self):
        """Rebuild the list with two line prefix entries and update the subtitle."""
        if self.create_only:
            self.sort_label.setText(self.subtitle)
        else:
            self.sort_label.setText(self.tr("{0}  ·  Changes are applied when you save").format(self.engine.sort_combo.currentText()))
        super()._rebuild_categories()
        for index, (key, _title, _builder) in enumerate(self.categories):
            if key == self.CREATE_KEY:
                continue
            item = self.category_list.item(index)
            item.setText("")
            self.category_list.setItemWidget(item, PrefixListItem(key, self._list_meta(key)))

    def _leave_panel(self):
        """Move focus to the section menu when B is pressed on the list."""
        self.nav_focus_requested.emit()

    def _handle_special_action(self, widget, action):
        """Handle back in create-only mode, sorting, and saving or creating with X."""
        if widget is not self.detail_page:
            return False
        if self.create_only and action in ("back", "navigate_left", "previous_section", "next_section"):
            if action in ("back", "navigate_left"):
                self.cancelled.emit()
            return True
        if action == "secondary_action":
            self._toggle_sort()
            return True
        if action == "primary_action" and self.pane == "rows":
            if self._current_key() == self.CREATE_KEY:
                self._create()
            elif self._change_count(self._current_key()):
                self._save(self._current_key())
            return True
        return False

    def _categories_hints(self):
        """Controller hints while the prefix list is active."""
        return hint(PREFIXES_CATEGORIES)

    def _rows_hints(self):
        """Controller hints while the form rows are active."""
        key = self._current_key()
        if self.create_only:
            return hint(PREFIXES_CREATE_ONLY)
        if key == self.CREATE_KEY:
            return hint(PREFIXES_ROWS_NEW)
        return hint(PREFIXES_ROWS_UNSAVED) if key and self._change_count(key) else hint(PREFIXES_ROWS)

    # ----- data helpers -----

    def _current_key(self):
        """Key of the selected list entry."""
        row = self.category_list.currentRow()
        return self.categories[row][0] if 0 <= row < len(self.categories) else None

    def _font_folder(self):
        """Font folder set in the settings."""
        return self.settings.get(config.USER_CONF_FONT_FOLDER, "").strip()

    def _list_meta(self, name):
        """Second line of a prefix entry: type, game count and unsaved state."""
        info = self.engine.prefixes_data.get(name, {})
        games = len(self.engine._prefix_usage.get(name, []))
        parts = [(info.get("type") or "wine").capitalize()]
        parts.append(self.tr("1 game") if games == 1 else self.tr("{0} games").format(games) if games else self.tr("No games"))
        if self._change_count(name):
            parts.append(self.tr("unsaved"))
        return "  ·  ".join(parts)

    def _refresh_list_meta(self):
        """Update the second line of the selected prefix entry."""
        index = self.category_list.currentRow()
        key = self._current_key()
        widget = self.category_list.itemWidget(self.category_list.item(index)) if index >= 0 else None
        if widget and key != self.CREATE_KEY:
            widget.meta.setText(self._list_meta(key))

    def _draft(self, name):
        """Pending edits for a prefix, created from its current state on first use."""
        if name not in self.drafts:
            manager = PrefixManager(name)
            self.drafts[name] = {
                "manager": manager, "name": name, "fonts": bool(manager.fonts), "dpi": bool(manager.dpi), "wayland": bool(manager.wayland_driver),
                "installed_codecs": manager.codecs.split(), "installed_tricks": (manager.winetricks or "").split(),
                "codecs": set(), "tricks": set(), "custom": ""
            }
        return self.drafts[name]

    def _new_create_draft(self):
        """Blank values for the create form."""
        return {"name": "", "runner": "", "fonts": bool(self._font_folder()), "dpi": False, "wayland": False, "32bit": False,
                "codecs": set(), "tricks": set(), "custom": ""}

    def _change_count(self, name):
        """Number of unsaved changes in a prefix's draft."""
        if name not in self.drafts:
            return 0
        draft = self.drafts[name]
        manager = draft["manager"]
        count = len(draft["codecs"]) + len(draft["tricks"]) + len(draft["custom"].split())
        count += int(draft["name"] != name) + int(draft["fonts"] and not manager.fonts)
        count += int(draft["dpi"] != bool(manager.dpi)) + int(draft["wayland"] != bool(manager.wayland_driver))
        return count

    def _changed(self):
        """Refresh the rows, list entry and hints after an edit."""
        self._refresh_rows()
        self._refresh_list_meta()
        self.hints_changed.emit()

    def _set_draft(self, draft, key, value):
        """Store a draft value and refresh."""
        draft[key] = value
        self._changed()

    def _toggle_in(self, values, item):
        """Add or remove an item from a draft set and refresh."""
        values.symmetric_difference_update({item})
        self._changed()

    def _trick_list(self, installed):
        """Known winetricks followed by any other installed ones."""
        known = [item["id"] for item in config.WINETRICKS_LIST]
        return known + [trick for trick in installed if trick not in known]

    def _codec_and_trick_rows(self, draft, installed_codecs, installed_tricks):
        """Codec and winetricks toggles, with installed ones locked on."""
        rows = [self.tr("Codecs")]
        # Codecs
        for codec in [item["id"] for item in config.CODEC_LIST]:
            if codec in installed_codecs:
                rows.append(self._row("toggle", codec, lambda: True, None, enabled=False, description=self.tr("Installed")))
            else:
                rows.append(self._row("toggle", codec, lambda target=codec: target in draft["codecs"],
                                      lambda target=codec: self._toggle_in(draft["codecs"], target)))
        # Winetricks
        rows.append(self.tr("Winetricks"))
        for trick in self._trick_list(installed_tricks):
            if trick in installed_tricks:
                rows.append(self._row("toggle", trick, lambda: True, None, enabled=False, description=self.tr("Installed")))
            else:
                rows.append(self._row("toggle", trick, lambda target=trick: target in draft["tricks"],
                                      lambda target=trick: self._toggle_in(draft["tricks"], target)))
        # Custom winetricks
        def set_custom(value):
            self._set_draft(draft, "custom", value.strip())
        rows.append(self._row("text", self.tr("Custom winetricks"), lambda: draft["custom"],
                              lambda: self._edit_text(self.tr("Custom winetricks"), draft["custom"], set_custom),
                              description=self.tr("Space separated, e.g. vcrun2015 dotnet45")))
        return rows

    def _ordered(self, selected, all_ids):
        """Selected items in the order of the full list."""
        return [item for item in all_ids if item in selected]

    # ----- edit form -----

    def _prefix_rows(self, name):
        """Edit form, Wine tools and management rows for a prefix."""
        draft = self._draft(name)
        manager = draft["manager"]
        games = self.engine._prefix_usage.get(name, [])
        font_folder = self._font_folder()
        # Font option help text
        if manager.fonts:
            font_help = self.tr("Already linked.")
        elif not font_folder:
            font_help = self.tr("Set a font folder in Settings first.")
        else:
            font_help = ""

        def rename(value):
            self._set_draft(draft, "name", value.strip() or draft["name"])

        rows = [
            self.tr("Prefix"),
            self._row("text", self.tr("Name"), lambda: draft["name"], lambda: self._edit_text(self.tr("Prefix name"), draft["name"], rename)),
            self._row("info", self.tr("Path"), lambda: str(Path(manager.prefix_path).parent / draft["name"])),
            self._row("info", self.tr("Runner"), lambda: Path(manager.runner_path).name if manager.runner_path else "",
                      description=str(manager.runner_path or "")),
            self._row("info", self.tr("Type"), lambda: (manager.type or "").capitalize()),
            self._row("info", self.tr("Last updated"), lambda: getattr(manager.card, "update_date", "") or self.tr("Never")),
            self._row("info", self.tr("Used by"), lambda: self.tr("{0} games").format(len(games)) if len(games) != 1 else self.tr("1 game")),
        ]
        # One row per game using the prefix, opening its detail page
        rows += [self._row("action", game, None, lambda game=game: self.game_requested.emit(game), sub=True) for game in games]
        rows += [
            self.tr("Options"),
            self._row("toggle", self.tr("Symlink fonts into prefix"), lambda: draft["fonts"], lambda: self._set_draft(draft, "fonts", not draft["fonts"]),
                      enabled=bool(font_folder) and not manager.fonts, description=font_help),
            self._row("toggle", self.tr("Scale DPI to the monitor resolution"), lambda: draft["dpi"], lambda: self._set_draft(draft, "dpi", not draft["dpi"])),
            self._row("toggle", self.tr("Wayland driver"), lambda: draft["wayland"], lambda: self._set_draft(draft, "wayland", not draft["wayland"]),
                      description=self.tr("Not recommended.")),
        ]
        # 32 bit prefixes can't be converted, only shown
        if manager.threetwop:
            rows.append(self._row("info", self.tr("32 bit prefix"), lambda: self.tr("Yes")))
        rows += self._codec_and_trick_rows(draft, draft["installed_codecs"], draft["installed_tricks"])
        rows += [
            # Save, Wine tools and manage rows
            self._row("action", self.tr("Save changes"), lambda: self.tr("{0} pending").format(self._change_count(name)) if self._change_count(name) else "",
                      lambda: self._save(name), enabled=lambda: self._change_count(name) > 0,
                      description=self.tr("Installs run in a progress window.")),
            self.tr("Wine tools"),
            self._row("action", self.tr("Regedit"), None, lambda: self.engine.run_utility("regedit", name)),
            self._row("action", self.tr("Winecfg"), None, lambda: self.engine.run_utility("winecfg", name)),
            self._row("action", self.tr("Winefile"), None, lambda: self.engine.run_utility("winefile", name)),
            self._row("action", self.tr("wineboot cmd"), None, lambda: self.engine.run_utility("wineconsole", name)),
            self._row("action", self.tr("Bash"), None, lambda: self.engine.run_bash_utility(name)),
            self.tr("Manage"),
            self._row("action", self.tr("Open folder"), None, lambda: self.engine.browse_files(name)),
            self._row("action", self.tr("Delete prefix"), None, lambda: self._delete(name), danger=True,
                      description=self.tr("Games using it will need another prefix.") if games else ""),
        ]
        return rows

    def _save(self, name):
        """Apply a prefix's draft with the desktop PrefixTab logic."""
        from ui.prefix_tab import PrefixTab
        draft = self._draft(name)
        tricks = self._ordered(draft["tricks"], self._trick_list(draft["installed_tricks"])) + draft["custom"].split()
        data = {
            "name": draft["name"],
            "codecs": " ".join(self._ordered(draft["codecs"], [item["id"] for item in config.CODEC_LIST])),
            "winetricks": " ".join(tricks),
            "dpi": draft["dpi"],
            "wayland": draft["wayland"]
        }
        if draft["fonts"]:
            data["fonts"] = self._font_folder()
        if not PrefixTab.apply_prefix_edit(self, draft["manager"], data):
            return
        self.drafts.pop(name, None)
        self._reload(draft["name"])

    def _delete(self, name):
        """Ask with the controller message box, then delete the prefix and reload."""
        text = self.tr("Delete prefix \"{0}\"? Its folder is removed from disk.").format(name)
        games = self.engine._prefix_usage.get(name, [])
        if games:
            text += "\n\n" + self.tr("Used by: {0}. Those games need another prefix afterwards.").format(", ".join(games))
        if not message_box.question(self, self.tr("Delete prefix"), text, self.tr("Delete"), danger=True):
            self.detail_page.setFocus(Qt.OtherFocusReason)
            return
        try:
            PrefixManager(name).delete_prefix()
        except RuntimeError as error:
            message_box.critical(self, self.tr("Error"), str(error))
        if name not in PrefixManager.get_prefix_json():
            self.drafts.pop(name, None)
            self._reload(None)
            self._set_pane("categories")
        else:
            self._reload(name)

    def _toggle_sort(self):
        """Switch between the two sort orders."""
        combo = self.engine.sort_combo
        combo.setCurrentIndex(1 - combo.currentIndex())
        self._rebuild_categories()

    def _reload(self, select_key):
        """Reload prefixes from disk; select ``select_key`` and keep the rows pane when given."""
        self.engine.refresh_list()
        self._rebuild_categories()
        if select_key:
            self.show_category(select_key)
            self._set_pane("rows")
        self.detail_page.setFocus(Qt.OtherFocusReason)

    # ----- create form -----

    def _create_rows(self):
        """Fields of the create form."""
        draft = self.create_draft
        runners = RunnerManagerInterface.get_all_installed_runners()
        if draft["runner"] not in runners:
            draft["runner"] = next(iter(runners), "")
        prefixes_dir = Path(self.settings.get(config.USER_CONF_PREFIXES_PATH, config.PREFIXES_DIR))
        font_folder = self._font_folder()
        runner_lower = draft["runner"].lower()
        supports_32bit = bool(runner_lower) and "proton" not in runner_lower and "wow64" not in runner_lower
        # Proton and WoW64 runners can't make 32 bit prefixes
        if not supports_32bit:
            draft["32bit"] = False

        def choose_runner():
            def chosen(value):
                draft["runner"] = value
                self._rebuild_keep_row()
            self._show_choice(self.tr("Runner"), [(runner, runner) for runner in runners], draft["runner"], chosen)

        rows = [
            self.tr("New prefix"),
            self._row("text", self.tr("Name"), lambda: draft["name"],
                      lambda: self._edit_text(self.tr("Prefix name"), draft["name"], lambda value: self._set_draft(draft, "name", value.strip()))),
            self._row("info", self.tr("Path"), lambda: str(prefixes_dir / (draft["name"] or "..."))),
            self._row("choice", self.tr("Runner"), lambda: draft["runner"], choose_runner, enabled=bool(runners),
                      description="" if runners else self.tr("Install a runner in the Runners section first.")),
            self.tr("Options"),
            self._row("toggle", self.tr("Symlink fonts into prefix"), lambda: draft["fonts"], lambda: self._set_draft(draft, "fonts", not draft["fonts"]),
                      enabled=bool(font_folder), description="" if font_folder else self.tr("Set a font folder in Settings first.")),
            self._row("toggle", self.tr("Scale DPI to the monitor resolution"), lambda: draft["dpi"], lambda: self._set_draft(draft, "dpi", not draft["dpi"])),
            self._row("toggle", self.tr("Wayland driver"), lambda: draft["wayland"], lambda: self._set_draft(draft, "wayland", not draft["wayland"]),
                      description=self.tr("Not recommended.")),
        ]
        # 32 bit option only for runners that support it
        if supports_32bit:
            rows.append(self._row("toggle", self.tr("Make 32 bit prefix"), lambda: draft["32bit"], lambda: self._set_draft(draft, "32bit", not draft["32bit"])))
        rows += self._codec_and_trick_rows(draft, [], [])
        rows.append(self._row("action", self.tr("Create prefix"), None, self._create, enabled=lambda: bool(draft["name"] and draft["runner"]),
                              description=self.tr("Needs a name and a runner. Setup runs in a progress window.")))
        return rows

    def _rebuild_keep_row(self):
        """Rebuild the current form keeping the selected row."""
        row_index = self.row_index
        self._rebuild_current_category()
        self.row_index = row_index
        self._set_pane("rows")

    def _create(self):
        """Create the prefix with the desktop PrefixTab logic."""
        from ui.prefix_tab import PrefixTab
        draft = self.create_draft
        runners = RunnerManagerInterface.get_all_installed_runners()
        if not draft["name"] or draft["runner"] not in runners:
            return
        tricks = self._ordered(draft["tricks"], self._trick_list([])) + draft["custom"].split()
        data = {
            "name": draft["name"],
            "runner_path": runners[draft["runner"]],
            "codecs": " ".join(self._ordered(draft["codecs"], [item["id"] for item in config.CODEC_LIST])),
            "winetricks": " ".join(tricks),
            "dpi": draft["dpi"],
            "wayland": draft["wayland"],
            "32bit": draft["32bit"]
        }
        if draft["fonts"]:
            data["fonts"] = self._font_folder()
        created = PrefixTab.create_prefix(self, data)
        if created and self.create_only:
            self.created.emit(created)
        elif created:
            self.create_draft = self._new_create_draft()
            self._reload(created)

    # ----- page hooks -----

    def refresh_active_tab(self):
        """Reload the prefixes when the page is shown."""
        if self.view_stack.currentWidget() is self.detail_page:
            self.engine.refresh_list()
            self._rebuild_categories()

class PrefixListItem(QWidget):
    """Two line entry of the prefix list: name, then type and how many games use it."""

    def __init__(self, name, meta, parent=None):
        """Build the name and meta labels."""
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(px(26), px(6), px(10), px(6))
        layout.setSpacing(0)
        self.name = QLabel(name)
        self.name.setObjectName("gamepadPrefixName")
        self.meta = QLabel(meta)
        self.meta.setObjectName("gamepadPrefixMeta")
        layout.addWidget(self.name)
        layout.addWidget(self.meta)
        self.meta.setVisible(bool(meta))
        self.full_name = name
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.name.setToolTip(name)

    def resizeEvent(self, event):
        """Elide the name to the available width."""
        super().resizeEvent(event)
        self.name.setText(self.name.fontMetrics().elidedText(self.full_name, Qt.ElideRight, max(40, self.name.width())))
