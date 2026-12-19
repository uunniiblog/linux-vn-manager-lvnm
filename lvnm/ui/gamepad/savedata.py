import copy
import html
import logging
import uuid
from pathlib import Path
from PySide6.QtCore import QCoreApplication, QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidgetItem, QPushButton, QVBoxLayout
from game_manager import GameManager
from platform_profile import CURRENT_PLATFORM, Feature
from pregame_sync_pipeline import ManualSyncPipeline, SavedataSyncStep, TrackingSyncStep
from prefix_manager import PrefixManager
from savedata_manager import SavedataManager
from ui.gamepad import file_browser, message_box
from ui.gamepad.hints import hint, SAVEDATA_CONFIG_LIST, SAVEDATA_CONFIG_ROWS, SAVEDATA_MANAGER_LIST, SAVEDATA_MANAGER_ROWS
from ui.gamepad.prefixes import PrefixListItem
from ui.gamepad.scaling import px
from ui.gamepad.settings_panel import GamepadSettingsPanel
from ui.platform_ui import PlatformUi
from ui.savedata_conflict_prompt import describe_conflicts

logger = logging.getLogger(__name__)

def _translate(text):
    """Translate text in the GamepadSavedata context."""
    return QCoreApplication.translate("GamepadSavedata", text)

def prompt_savedata_conflict(parent, game_name, conflicts):
    """Gamepad version of ui.savedata_conflict_prompt.prompt_savedata_conflict, with the same return values."""
    buttons = [
        (_translate("Keep This Device's Save"), "prefer_local", "primary"),
        (_translate("Keep Cloud Save"), "prefer_remote", "danger"),
        (_translate("Sync Without These"), "defer", "secondary"),
        (_translate("Cancel"), "cancel", "secondary"),
    ]
    text = describe_conflicts(game_name, conflicts)
    return message_box.ask(parent, _translate("Save Conflict Detected"), text, buttons, "warning", cancel_value="cancel")

def savedata_summary(game_data):
    """Same text as the desktop Manage Savedata table."""
    savedata_config = SavedataManager.get_savedata_config(game_data)
    if savedata_config.get("mode") == "files":
        count = sum(len(group.get("files", [])) for group in savedata_config.get("file_groups", []))
        return _translate("{0} selected files").format(count) if count else ""
    folders = savedata_config.get("folders", [])
    excluded = sum(len(folder.get("excluded", [])) for folder in folders)
    if not folders:
        return ""
    if len(folders) == 1 and excluded == 0:
        return folders[0].get("path", "")
    if len(folders) == 1:
        return _translate("1 folder ({0} excluded)").format(excluded)
    return _translate("{0} folders ({1} excluded)").format(len(folders), excluded)

class _ListPanel(GamepadSettingsPanel):
    """Settings panel whose left list shows two-line items (title and a smaller line under it) and has a back header."""
    closed = Signal()
    CATEGORY_ITEM_HEIGHT = 68
    CATEGORY_LIST_WIDTH = 460

    def _build_header(self, root):
        """Build the back button, titles and count label."""
        header = QHBoxLayout()
        header.setSpacing(px(18))
        # Back button
        back = QPushButton("←")
        back.setObjectName("gamepadBackButton")
        back.setFocusPolicy(Qt.NoFocus)
        back.clicked.connect(self._close)
        header.addWidget(back, 0, Qt.AlignVCenter)
        # Title and subtitle
        titles = QVBoxLayout()
        titles.setSpacing(px(2))
        self.title_label = QLabel()
        self.title_label.setObjectName("gamepadDetailTitle")
        self.subtitle_label = QLabel()
        self.subtitle_label.setObjectName("gamepadDetailSubtitle")
        titles.addWidget(self.title_label)
        titles.addWidget(self.subtitle_label)
        header.addLayout(titles, 1)
        # Item count
        self.count_label = QLabel()
        self.count_label.setObjectName("gamepadDetailSubtitle")
        header.addWidget(self.count_label, 0, Qt.AlignBottom)
        root.addLayout(header)

    def _item_meta(self, key):
        """Second line of a list entry; subclasses fill it in."""
        return ""

    def _rebuild_list(self, key=None):
        """Rebuild the list with two-line entries, selecting the given key or keeping the current one."""
        current = key or self._current_key()
        self.categories = self._category_definitions()
        self.category_list.blockSignals(True)
        self.category_list.clear()
        for category_key, title, _builder in self.categories:
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, px(self.CATEGORY_ITEM_HEIGHT)))
            self.category_list.addItem(item)
            self.category_list.setItemWidget(item, PrefixListItem(title, self._item_meta(category_key)))
        keys = [category_key for category_key, _title, _builder in self.categories]
        self.category_list.setCurrentRow(keys.index(current) if current in keys else 0)
        self.category_list.blockSignals(False)
        self._category_changed(self.category_list.currentRow())

    def _rebuild_keeping_row(self, key=None):
        """Rebuild the list keeping the selected row and pane."""
        row_index, pane = self.row_index, self.pane
        self._rebuild_list(key)
        self.row_index = min(row_index, max(0, len(self.rows) - 1))
        self._set_pane(pane)

    def _current_key(self):
        """Key of the selected list entry."""
        row = self.category_list.currentRow()
        return self.categories[row][0] if 0 <= row < len(self.categories) else ""

    def _close(self):
        """Close the panel."""
        self.closed.emit()

    def _leave_panel(self):
        """Close the panel when B is pressed on the list."""
        self._close()

class GamepadSavedataConfig(_ListPanel):
    """
    Controller version of the Configure Savedata dialog. The left list has the mode and Save, the savedata folders
    (with their excluded files) or the selected files grouped by folder, then an add entry. Changes stay a draft until
    Saved.
    """
    saved = Signal(dict)
    OVERVIEW_KEY = "\0overview"
    ADD_KEY = "\0add"

    def __init__(self, game_name, game_data, parent=None):
        """Copy the game's savedata config into an editable draft."""
        self.game_name = game_name
        self.game_data = game_data
        self.original = copy.deepcopy(SavedataManager.get_savedata_config(game_data))
        self.mode = self.original.get("mode", "folders")
        self.folders = copy.deepcopy(self.original.get("folders", []))
        self.files = [str(Path(group.get("root", "")) / relative) for group in self.original.get("file_groups", []) for relative in group.get("files", [])]
        self.dirty = False
        super().__init__("gamepadSavedataConfig", parent)
        self.title_label.setText(self.tr("Save data locations"))
        self._rebuild_list(self.OVERVIEW_KEY)

    # ----- result -----

    def result_config(self):
        """Same structure as SavedataConfigDialog.result_config."""
        # Folders mode keeps folders, files mode keeps file groups
        if self.mode == "folders":
            return {"version": 1, "mode": "folders", "folders": copy.deepcopy(self.folders), "file_groups": []}
        previous_ids = {group.get("root", ""): group.get("source_id", "primary") for group in self.original.get("file_groups", [])}
        groups = []
        for index, (root, files) in enumerate(self._file_groups().items()):
            source_id = previous_ids.get(root, "primary" if index == 0 else uuid.uuid4().hex)
            groups.append({"root": root, "files": sorted(set(files)), "source_id": source_id})
        return {"version": 1, "mode": "files", "folders": [], "file_groups": groups}

    def _file_groups(self):
        """Selected files grouped by their folder."""
        grouped = {}
        for path in self.files:
            grouped.setdefault(str(Path(path).parent), []).append(Path(path).name)
        return grouped

    def _save(self):
        """Emit the new config and mark the draft as saved."""
        config_data = self.result_config()
        self.original = copy.deepcopy(config_data) if self.mode == "files" else {**self.original, "mode": "folders"}
        self.dirty = False
        self.saved.emit(config_data)
        self._rebuild_keeping_row()

    def _changed(self, key=None):
        """Mark the draft as changed and rebuild the list."""
        self.dirty = True
        self._rebuild_keeping_row(key)

    # ----- list -----

    def _category_definitions(self):
        """Overview entry, then the folders or file groups, then the add entry."""
        categories = [(self.OVERVIEW_KEY, self.tr("Save data"), self._overview_rows)]
        if self.mode == "folders":
            categories += [(f"folder:{index}", Path(folder.get("path", "")).name or folder.get("path", ""), lambda index=index: self._folder_rows(index))
                           for index, folder in enumerate(self.folders)]
            categories.append((self.ADD_KEY, self.tr("＋  Add folder"), self._add_folder_rows))
        else:
            categories += [(f"group:{root}", Path(root).name or root, lambda root=root: self._group_rows(root)) for root in self._file_groups()]
            categories.append((self.ADD_KEY, self.tr("＋  Add files"), self._add_files_rows))
        return categories

    def _item_meta(self, key):
        """Second line of an entry: mode, excluded count or file count."""
        if key == self.OVERVIEW_KEY:
            mode = self.tr("Folders") if self.mode == "folders" else self.tr("Specific files")
            return f"{mode}  ·  {self.tr('Unsaved changes')}" if self.dirty else mode
        if key.startswith("folder:"):
            folder = self.folders[int(key[7:])]
            return self.tr("{0} excluded  ·  {1}").format(len(folder.get("excluded", [])), folder.get("path", ""))
        if key.startswith("group:"):
            root = key[6:]
            count = len(self._file_groups().get(root, []))
            return self.tr("1 file  ·  {0}").format(root) if count == 1 else self.tr("{0} files  ·  {1}").format(count, root)
        return ""

    def _rebuild_list(self, key=None):
        """Rebuild the list and update the subtitle and count."""
        super()._rebuild_list(key)
        name = self.game_name
        self.subtitle_label.setText(self.tr("For {0}  ·  Unsaved changes").format(name) if self.dirty else self.tr("For {0}").format(name))
        count = len(self.folders) if self.mode == "folders" else len(self.files)
        if self.mode == "folders":
            self.count_label.setText(self.tr("1 folder") if count == 1 else self.tr("{0} folders").format(count))
        else:
            self.count_label.setText(self.tr("1 file") if count == 1 else self.tr("{0} files").format(count))

    # ----- rows -----

    def _overview_rows(self):
        """Mode and save rows."""
        mode = self._row("choice", self.tr("Mode"), lambda: self.tr("Folders") if self.mode == "folders" else self.tr("Specific files"), self._choose_mode,
                         description=self.tr("Sync whole folders, with optional excluded files, or only the files you pick."))
        save = self._row("action", self.tr("Save"), None, self._save, enabled=lambda: self.dirty)
        save.label.setProperty("save", True)
        return [mode, save]

    def _add_folder_rows(self):
        """Rows to browse or type a new folder."""
        return [
            self._row("action", self.tr("Browse folders…"), None, self._browse_folder),
            self._row("action", self.tr("Type a folder path"), None,
                      lambda: self._edit_text(self.tr("Savedata folder"), self._initial_directory(), self._add_folder)),
        ]

    def _folder_rows(self, index):
        """Folder path, its excluded files and remove rows."""
        folder = self.folders[index]
        rows = [
            self._row("path", self.tr("Folder"), lambda: folder.get("path", ""), lambda: self._choose_folder_path(index), wrap=True),
            self.tr("Excluded files"),
        ]
        excluded = folder.get("excluded", [])
        if not excluded:
            rows.append(self._note(self.tr("No excluded files. Everything in the folder is synced.")))
        for relative in excluded:
            rows.append(self._row("action", relative, lambda: self.tr("Remove"), lambda relative=relative: self._remove_exclusion(index, relative)))
        rows += [
            self._row("action", self.tr("Add excluded files"), None, lambda: self._add_exclusions(index)),
            self._row("action", self.tr("Remove folder"), None, lambda: self._remove_folder(index), danger=True),
        ]
        return rows

    def _add_files_rows(self):
        """Rows to browse or type new files."""
        return [
            self._row("action", self.tr("Browse files…"), None, self._browse_files),
            self._row("action", self.tr("Type a file path"), None,
                      lambda: self._edit_text(self.tr("Savedata file"), self._initial_directory(), self._add_typed_file)),
        ]

    def _group_rows(self, root):
        """Files of a folder group with rows to remove them."""
        rows = [self._row("action", name, lambda: self.tr("Remove"), lambda name=name: self._remove_file(str(Path(root) / name)))
                for name in self._file_groups().get(root, [])]
        rows.append(self._row("action", self.tr("Remove all files in this folder"), None, lambda: self._remove_group(root), danger=True))
        return rows

    # ----- edits -----

    def _initial_directory(self):
        """Folder of the game executable, where browsing starts."""
        game_path = self.game_data.get("path", "")
        return str(Path(game_path).parent) if game_path else ""

    def _choose_mode(self):
        """Switch between folders and specific files."""
        def chosen(mode):
            if mode != self.mode:
                self.mode = mode
                self._changed(self.OVERVIEW_KEY)
        options = [(self.tr("Folders"), "folders"), (self.tr("Specific files"), "files")]
        self._show_choice(self.tr("Mode"), options, self.mode, chosen)

    def _browse_folder(self):
        """Pick a folder with the file browser and add it."""
        path = file_browser.get_existing_directory(self, self.tr("Select Savedata Folder"), self._initial_directory())
        if path:
            self._add_folder(path)

    def _add_folder(self, path):
        """Add a folder unless it is already in the list."""
        if not path:
            return
        if path in {folder.get("path") for folder in self.folders}:
            message_box.information(self, self.tr("Add folder"), self.tr("This folder is already in the list."))
            return
        source_id = "primary" if not self.folders else uuid.uuid4().hex
        self.folders.append({"path": path, "excluded": [], "source_id": source_id})
        self._changed(f"folder:{len(self.folders) - 1}")
        self._set_pane("categories")

    def _choose_folder_path(self, index):
        """Change the path of a folder."""
        def apply(path):
            if path:
                self.folders[index]["path"] = path
                self._changed()
        self._choose_path(self.tr("Folder"), self.folders[index].get("path", ""), apply, self.tr("Select Savedata Folder"), folder=True)

    def _add_exclusions(self, index):
        """Browse or type files to exclude from a folder."""
        def chosen(value):
            if value == "browse":
                paths = file_browser.get_open_file_names(self, self.tr("Select Files to Exclude"), self.folders[index].get("path", ""))
                self._exclude(index, paths)
            elif value == "edit":
                self._edit_text(self.tr("File to exclude, relative to the folder"), "", lambda value: self._exclude(index, [value], relative=True))
        options = [(self.tr("Browse files…"), "browse"), (self.tr("Type a relative path"), "edit")]
        self._show_choice(self.tr("Add excluded files"), options, "browse", chosen)

    def _exclude(self, index, paths, relative=False):
        """Add files to a folder's exclusions, rejecting ones outside it."""
        folder = self.folders[index]
        root = Path(folder.get("path", ""))
        excluded = set(folder.get("excluded", []))
        before = len(excluded)
        for selected in filter(None, paths):
            if relative:
                excluded.add(Path(selected).as_posix().strip("/"))
                continue
            try:
                excluded.add(Path(selected).resolve().relative_to(root.resolve()).as_posix())
            except ValueError:
                message_box.warning(self, self.tr("Invalid File"), self.tr("Excluded files must be inside the selected folder."))
        if len(excluded) != before:
            folder["excluded"] = sorted(excluded)
            self._changed()

    def _remove_exclusion(self, index, relative):
        """Remove a file from a folder's exclusions."""
        self.folders[index]["excluded"] = [path for path in self.folders[index].get("excluded", []) if path != relative]
        self._changed()

    def _remove_folder(self, index):
        """Remove a folder after confirmation."""
        text = self.tr("Remove {0} from the save data folders?").format(self.folders[index].get("path", ""))
        if not message_box.question(self, self.tr("Remove folder"), text, self.tr("Remove"), danger=True):
            return
        position = self.category_list.currentRow()
        del self.folders[index]
        self.dirty = True
        keys = [key for key, _title, _builder in self._category_definitions()]
        self._rebuild_list(keys[min(position, len(keys) - 1)])
        self._set_pane("categories")

    def _browse_files(self):
        """Pick files with the file browser and add them."""
        paths = file_browser.get_open_file_names(self, self.tr("Select Savedata Files"), self._initial_directory())
        self._add_files(paths)

    def _add_typed_file(self, path):
        """Add a file typed on the text page."""
        self._add_files([path])

    def _add_files(self, paths):
        """Add files that are not in the list yet."""
        added = [path for path in dict.fromkeys(filter(None, paths)) if path not in self.files]
        if not added:
            return
        self.files += added
        self._changed(f"group:{Path(added[-1]).parent}")
        self._set_pane("categories")

    def _remove_file(self, path):
        """Remove a file, dropping its group when it was the last one."""
        self.files.remove(path)
        root = str(Path(path).parent)
        if root in self._file_groups():
            self._changed()
        else:
            self._after_group_removed()

    def _remove_group(self, root):
        """Remove every file of a folder group after confirmation."""
        names = self._file_groups().get(root, [])
        text = self.tr("Remove the {0} selected files in {1}?").format(len(names), root)
        if not message_box.question(self, self.tr("Remove files"), text, self.tr("Remove"), danger=True):
            return
        self.files = [path for path in self.files if str(Path(path).parent) != root]
        self._after_group_removed()

    def _after_group_removed(self):
        """Rebuild the list after a group disappeared, selecting a neighbour."""
        position = self.category_list.currentRow()
        self.dirty = True
        keys = [key for key, _title, _builder in self._category_definitions()]
        self._rebuild_list(keys[min(position, len(keys) - 1)])
        self._set_pane("categories")

    # ----- controller -----

    def _close(self):
        """Ask to save or discard unsaved changes, then close."""
        if self.dirty:
            buttons = [(self.tr("Keep editing"), "edit", "secondary"), (self.tr("Discard"), "discard", "danger"), (self.tr("Save"), "save", "primary")]
            choice = message_box.ask(self, self.tr("Unsaved changes"), self.tr("Save the changes to the save data locations?"), buttons, "question",
                                     default=2, cancel_value="edit")
            if choice == "edit":
                return
            if choice == "save":
                self._save()
        self.closed.emit()

    def _handle_special_action(self, widget, action):
        """Save with the menu button when there are changes."""
        if widget is self.detail_page and action == "menu" and self.dirty:
            self._save()
            return True
        return False

    def _rows_hints(self):
        """Controller hints while the rows are active."""
        return hint(SAVEDATA_CONFIG_ROWS)

    def _categories_hints(self):
        """Controller hints while the list is active."""
        return hint(SAVEDATA_CONFIG_LIST)

class GamepadSavedataManager(_ListPanel):
    """
    Controller version of the Manage Savedata files dialog: games on the left (most recently played first, with a filter),
    and the selected game's save data locations, auto detect, prefix copy and Google Drive sync on the right.
    Every change is saved right away, as in the dialog.
    """
    FILTER_KEY = "\0filter"

    def __init__(self, platform=CURRENT_PLATFORM, parent=None):
        """Load the games, most recently played first, and select the first one."""
        self.has_prefix_copy = PlatformUi(platform).supported(Feature.PREFIXES)
        self.filter_text = ""
        self._pipeline = None
        games = GameManager._load_data()
        self.games = {data.get("name", name): data for name, data in sorted(games.items(), key=lambda item: item[1].get("last_played", ""), reverse=True)}
        super().__init__("gamepadSavedataManager", parent)
        self.title_label.setText(self.tr("Manage save data"))
        self.subtitle_label.setText(self.tr("Changes are saved right away"))
        visible = self._visible()
        self._rebuild_list(f"game:{visible[0]}" if visible else self.FILTER_KEY)

    def _visible(self):
        """Names of the games matching the filter."""
        query = self.filter_text.casefold()
        return [name for name in self.games if query in name.casefold()]

    # ----- list -----

    def _category_definitions(self):
        """Filter entry followed by one entry per visible game."""
        categories = [(self.FILTER_KEY, f"🔍  {self.filter_text}" if self.filter_text else self.tr("🔍  Filter"), self._filter_rows)]
        categories += [(f"game:{name}", name, lambda name=name: self._game_rows(name)) for name in self._visible()]
        return categories

    def _item_meta(self, key):
        """Second line of a game: Drive state and save data summary."""
        if not key.startswith("game:"):
            return ""
        game_data = self.games[key[5:]]
        summary = html.escape(savedata_summary(game_data)) or self.tr("No save data set")
        if game_data.get("gdrive", False):
            return f"<span style='color:#c9a4ff'>☁&nbsp;{self.tr('Drive')}</span>&nbsp;&nbsp;·&nbsp;&nbsp;{summary}"
        return summary

    def _rebuild_list(self, key=None):
        """Rebuild the list and update the game count."""
        super()._rebuild_list(key)
        shown = len(self.categories) - 1
        self.count_label.setText(self.tr("{0} of {1}").format(shown, len(self.games)) if self.filter_text else self.tr("{0} games").format(len(self.games)))

    # ----- rows -----

    def _filter_rows(self):
        """Filter rows plus help notes."""
        info = self.tr("Add one or more savedata folders, with optional file exclusions, or select the individual files the game uses.")
        if self.has_prefix_copy:
            info += " " + self.tr("Sources inside the game's prefix can also be copied to another prefix.")
            info2 = self.tr("Enable Gdrive sync individually per game. Before changing a prefix or savedata source, copy the saves "
                            "to the new prefix to avoid sync conflicts.")
        else:
            info2 = self.tr("Enable Gdrive sync individually per game. Cloud location information translates Windows user folders "
                            "and Wine prefix folders between operating systems.")
        return [
            self._row("text", self.tr("Filter"), lambda: self.filter_text, self._edit_filter,
                      description=self.tr("Shows games whose name contains this text.")),
            self._row("action", self.tr("Clear filter"), None, lambda: self._set_filter(""), enabled=lambda: bool(self.filter_text)),
            self._note(info),
            self._note(info2),
        ]

    def _game_rows(self, name):
        """Save data, prefix copy and Google Drive rows for a game."""
        game_data = self.games[name]
        rows = [
            self._row("action", self.tr("Save data locations"), lambda: savedata_summary(game_data) or self.tr("Not set"), lambda: self._configure(name)),
            self._row("action", self.tr("Auto detect"), None, lambda: self._auto_detect(name), sub=True,
                      description=self.tr("Attempts to find the savedata folder automatically.")),
        ]
        # Prefix copy, only on platforms with prefixes
        if self.has_prefix_copy:
            rows += [
                self._row("info", self.tr("Prefix"), lambda: game_data.get("prefix", "") or self.tr("None")),
                self._row("action", self.tr("Copy saves to another prefix"), None, lambda: self._copy_to_prefix(name), sub=True,
                          enabled=lambda: SavedataManager.is_savedata_inside_prefix(game_data),
                          description=self.tr("Available when the save data is inside the game's prefix.")),
            ]
        rows += [
            # Google Drive sync
            self._row("toggle", self.tr("Sync with Google Drive"), lambda: bool(game_data.get("gdrive", False)), lambda: self._toggle_gdrive(name)),
            self._row("action", self.tr("Sync now"), None, lambda: self._sync(name), sub=True, enabled=lambda: bool(game_data.get("gdrive", False))),
        ]
        return rows

    # ----- edits -----

    def _edit_filter(self):
        """Open the text page to change the filter."""
        self._edit_text(self.tr("Filter games"), self.filter_text, self._set_filter, confirm_label=self.tr("Filter"))

    def _set_filter(self, text):
        """Apply a new filter and rebuild the list."""
        self.filter_text = text
        visible = self._visible()
        self._rebuild_list(f"game:{visible[0]}" if text and visible else self.FILTER_KEY)

    def _set_savedata(self, name, savedata_config):
        """Save a game's new savedata config."""
        game_data = self.games[name]
        game_data["savedata"] = savedata_config
        sources = SavedataManager._active_sources(savedata_config)
        game_data["savedata_path"] = SavedataManager._source_root(sources[0], savedata_config.get("mode")) if sources else ""
        GameManager.update_game(name, {"savedata": savedata_config})
        self._rebuild_keeping_row()

    def _configure(self, name):
        """Open the save data locations page for a game."""
        page = GamepadSavedataConfig(name, self.games[name])
        page.saved.connect(lambda config_data: self._set_savedata(name, config_data))
        page.closed.connect(lambda: self._close_subpage(self.tr("Save data locations")))
        self._open_subpage(page)

    def _auto_detect(self, name):
        """Detect a game's savedata folder and save it."""
        detected_path = SavedataManager.auto_detect_savedata_folder(self.games[name])
        if not detected_path:
            message_box.warning(self, self.tr("Savedata Not Found"),
                                self.tr("Couldn't auto-detect the savedata folder for '{0}'. Fill it in manually.").format(name))
            return
        folders = [{"path": detected_path, "excluded": [], "source_id": "primary"}]
        self._set_savedata(name, {"version": 1, "mode": "folders", "folders": folders, "file_groups": []})
        message_box.information(self, self.tr("Auto detect"), self.tr("Found {0}").format(detected_path))

    def _copy_to_prefix(self, name):
        """Pick a prefix to copy a game's saves to."""
        prefixes = sorted(PrefixManager.get_prefix_json())
        game_data = self.games[name]
        self._show_choice(self.tr("Copy saves of {0} to").format(name), [(prefix, prefix) for prefix in prefixes], game_data.get("prefix", ""),
                          lambda prefix: self._try_copy(game_data, prefix, overwrite=False))

    def _try_copy(self, game_data, prefix, overwrite):
        """Copy the saves, asking before overwriting existing ones."""
        try:
            SavedataManager.copy_savedata_to_prefix(game_data, prefix, overwrite=overwrite)
            message_box.information(self, self.tr("Copy saves"), self.tr("Copied the save data to {0}.").format(prefix))
        except FileExistsError:
            text = self.tr("Savedata for '{0}' already exists in prefix '{1}'.\n\nOverwrite it?").format(game_data.get("name", ""), prefix)
            if message_box.question(self, self.tr("Savedata Already Exists"), text, self.tr("Overwrite"), danger=True):
                self._try_copy(game_data, prefix, overwrite=True)
        except Exception as error:
            logger.error(f"Copy to prefix failed: {error}")
            message_box.critical(self, self.tr("Error"), str(error))

    def _toggle_gdrive(self, name):
        """Turn Google Drive sync on or off for a game."""
        game_data = self.games[name]
        game_data["gdrive"] = not game_data.get("gdrive", False)
        GameManager.update_game(name, {"gdrive": game_data["gdrive"]})
        self._rebuild_keeping_row()

    def _sync(self, name):
        """Sync a game's save data and time tracking with Google Drive now."""
        game_data = self.games[name]
        try:
            steps = [
                SavedataSyncStep(name, game_data, self.tr("Syncing save data with Google Drive..."),
                                 conflict_prompt=lambda conflicts: prompt_savedata_conflict(self, name, conflicts)),
                TrackingSyncStep(game_data["path"], self.tr("Syncing time tracking data...")),
            ]
            self._pipeline = ManualSyncPipeline(self, steps)
            self._pipeline.finished.connect(lambda _proceed: self._sync_finished(name))
            self._pipeline.start()
        except Exception as error:
            logger.error(f"Gdrive sync failed for '{name}': {error}", exc_info=True)
            message_box.critical(self, self.tr("Gdrive Sync Failed"), str(error))

    def _sync_finished(self, name):
        """Reload the game after a sync and refresh the rows."""
        self._pipeline = None
        updated = GameManager.get_game(name)
        if updated:
            self.games[name].clear()
            self.games[name].update(updated.to_dict())
            self._rebuild_keeping_row()

    # ----- controller -----

    def _handle_special_action(self, widget, action):
        """Open the filter with Y or from the filter entry."""
        if widget is self.detail_page and action == "secondary_action":
            self._edit_filter()
            return True
        if widget is self.detail_page and action == "accept" and self.pane == "categories" and self._current_key() == self.FILTER_KEY:
            self._edit_filter()
            return True
        return False

    def _rows_hints(self):
        """Controller hints while the rows are active."""
        return hint(SAVEDATA_MANAGER_ROWS)

    def _categories_hints(self):
        """Controller hints while the list is active."""
        return hint(SAVEDATA_MANAGER_LIST)
