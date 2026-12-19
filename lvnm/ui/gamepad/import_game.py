from pathlib import Path
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
from game_manager import GameManager
from model.game_card import GameCard
from platform_profile import IS_WINDOWS
from prefix_manager import PrefixManager
from runner_manager import RunnerManagerInterface
from settings_manager import SettingsManager
from ui.gamepad import message_box
from ui.gamepad.hints import hint, IMPORT_GAME_ROWS
from ui.gamepad.metadata_search import MetadataSearchMixin
from ui.gamepad.scaling import px
from ui.gamepad.settings_panel import GamepadSettingsPanel
from ui.import_game_dialog import ImportGameDialog

class GamepadImportGame(MetadataSearchMixin, GamepadSettingsPanel):
    """
    Controller version of the Import Game dialog: the name, executable and metadata ID can be changed, 
    and the game and prefix settings from the file are shown read-only.
    """
    imported = Signal(str)
    cancelled = Signal()
    KEY = "import"

    def __init__(self, import_path, parent=None):
        """Load the import file through a hidden ImportGameDialog and show the form rows."""
        super().__init__("gamepadImportGame", parent)
        self.settings = SettingsManager()
        self.engine = ImportGameDialog(import_path, self)
        self.engine.hide()
        self.game_data = self.engine.game_data
        self.prefix_data = self.engine.prefix_data
        game = self.game_data
        self.card = GameCard(name=game.get("name", ""), path=game.get("path", ""), prefix=self.prefix_data.get("name", ""), vndb=game.get("vndb", ""))
        self.subtitle.setText(self.tr("From {0}").format(Path(import_path).name))
        self._init_metadata_search()
        self._rebuild_categories()
        self.category_list.hide()
        self.category_separator.hide()
        self._enter_rows()

    # ----- panel hooks -----

    def _build_header(self, root):
        # Back button and titles
        """Build the back button, title and source file subtitle."""
        header = QHBoxLayout()
        header.setSpacing(px(18))
        back = QPushButton("←")
        back.setObjectName("gamepadBackButton")
        back.setFocusPolicy(Qt.NoFocus)
        back.clicked.connect(self.cancelled)
        header.addWidget(back, 0, Qt.AlignVCenter)
        titles = QVBoxLayout()
        titles.setSpacing(px(2))
        title = QLabel(self.tr("Import game"))
        title.setObjectName("gamepadDetailTitle")
        self.subtitle = QLabel()
        self.subtitle.setObjectName("gamepadDetailSubtitle")
        titles.addWidget(title)
        titles.addWidget(self.subtitle)
        header.addLayout(titles, 1)
        root.addLayout(header)

    def _category_definitions(self):
        """The form has a single category holding every row."""
        return [(self.KEY, self.tr("Import game"), self._rows)]

    def _handle_special_action(self, widget, action):
        """Handle back and import while the form is shown."""
        if widget is not self.detail_page:
            return False
        if action in ("back", "navigate_left"):
            self.cancelled.emit()
            return True
        if action == "primary_action":
            self._import()
            return True
        return action in ("previous_section", "next_section")

    def _rows_hints(self):
        """Controller hints shown on the form rows."""
        return hint(IMPORT_GAME_ROWS)

    def gamepad_hints(self):
        """Hints for a running search or the form."""
        return self._search_hints() or super().gamepad_hints()

    # ----- rows -----

    def _rows(self):
        """Build the editable game rows, the read-only settings and the import row."""
        card = self.card
        rows = [
            self.tr("Game"),
            self._row("text", self.tr("Name"), lambda: card.name, lambda: self._edit_text(self.tr("Name"), card.name, self._set_attr("name"))),
            self._row("path", self.tr("Executable"), lambda: card.path,
                      lambda: self._choose_path(self.tr("Executable"), card.path, self._set_attr("path"), self.tr("Select Game Executable"),
                                                name_filter=self.tr("All Files (*);;Executables (*.exe *.sh *.bin)")),
                      description=self.tr("Point it to where the game is on this computer.")),
            self._metadata_row(),
        ]
        rows += self._game_settings_rows()
        rows += self._prefix_rows()
        # Import row highlighted as the main action
        save = self._row("action", self.tr("Import"), None, self._import, enabled=lambda: bool(card.name and card.path))
        save.label.setProperty("save", True)
        rows.append(save)
        return rows

    def _info(self, label, value, description=""):
        """Build a read-only row showing a fixed value."""
        return self._row("info", label, lambda: value, description=description)

    def _game_settings_rows(self):
        """Read only rows for the game settings stored in the import file."""
        game = self.game_data
        rows = [self.tr("Game settings"), self._info(self.tr("Last updated"), game.get("update_date", ""))]
        if game.get("umu-gameid", "umu-default") != "umu-default":
            rows.append(self._info(self.tr("UMU game ID"), game["umu-gameid"]))
        if game.get("umu-store", "none") != "none":
            rows.append(self._info(self.tr("UMU store"), game["umu-store"]))
        envvars = game.get("envvar", {})
        count = self.tr("1 variable") if len(envvars) == 1 else self.tr("{0} variables").format(len(envvars)) if envvars else self.tr("None")
        rows.append(self._info(self.tr("Environment variables"), count, "  ·  ".join(f"{key}={value}" for key, value in envvars.items())))
        gamescope = game.get("gamescope", {})
        if gamescope.get("enabled") == "true":
            rows.append(self._info(self.tr("Gamescope"), self.tr("Enabled"), gamescope.get("parameters", "")))
        else:
            rows.append(self._info(self.tr("Gamescope"), self.tr("Disabled")))
        dlloverrides = game.get("dlloverride", {})
        if dlloverrides:
            rows.append(self._info(self.tr("DLL overrides"), str(len(dlloverrides)), "  ·  ".join(f"{key}={value}" for key, value in dlloverrides.items())))
        return rows

    def _prefix_rows(self):
        """Read only rows for the prefix stored in the import file."""
        if IS_WINDOWS:
            return [self.tr("Prefix"), self._note(self.tr("Imported as a native Windows game; the Wine prefix settings in the file are ignored."))]
        prefix = self.prefix_data
        yes_no = lambda key: self.tr("Yes") if prefix.get(key, False) else self.tr("No")
        prefix_name = prefix.get("name", "")
        prefix_note = self.tr("Already in your library; it is reused.") if PrefixManager.get_prefix_info(prefix_name) else self.tr("Created during the import.")
        runner_note = self.tr("Installed.") if RunnerManagerInterface.is_runner_valid(self.engine.runner_path()) else self.tr("Downloaded during the import.")
        rows = [
            self.tr("Prefix"),
            self._info(self.tr("Prefix name"), prefix_name, prefix_note),
            self._info(self.tr("Runner"), prefix.get("runner", ""), runner_note),
            self._info(self.tr("Type"), prefix.get("type", "")),
        ]
        if prefix.get("codecs", ""):
            rows.append(self._info(self.tr("Codecs"), prefix["codecs"]))
        if prefix.get("winetricks", ""):
            rows.append(self._info(self.tr("Winetricks"), prefix["winetricks"]))
        rows += [
            self._info(self.tr("Fonts"), yes_no("fonts")),
            self._info(self.tr("DPI"), yes_no("dpi")),
            self._info(self.tr("Wayland driver"), yes_no("wayland")),
            self._info(self.tr("32 bit prefix"), yes_no("threetwop")),
        ]
        return rows

    def _set_attr(self, attribute):
        """Return a setter that stores a stripped value on the card and refreshes the rows."""
        def apply(value):
            setattr(self.card, attribute, value.strip())
            self._refresh_rows()
        return apply

    def _metadata_chosen(self, title, metadata_id):
        """Store the chosen metadata ID and use its title when the name is empty."""
        self.card.vndb = metadata_id.strip()
        if not self.card.name:
            self.card.name = title
        self._refresh_rows()

    # ----- importing -----

    def _import(self):
        """Validate the form and run the import through the hidden dialog."""
        card = self.card
        if not card.name or not card.path:
            message_box.warning(self, self.tr("Import game"), self.tr("The game needs a name and an executable."))
            return
        if GameManager.get_game(card.name):
            message_box.warning(self, self.tr("Game Already Exists"), self.tr("A game named '{0}' already exists in the library.").format(card.name))
            return
        if not IS_WINDOWS and self.prefix_data.get("type", "") not in ("proton", "wine"):
            message_box.warning(self, self.tr("Import game"), self.tr("The file's prefix type '{0}' is not supported.").format(self.prefix_data.get("type", "")))
            return
        engine = self.engine
        engine.edit_name.setText(card.name)
        engine.edit_path.setText(card.path)
        engine.edit_vndb.setText(card.vndb)
        engine._on_import_clicked()
        if engine.result() == QDialog.Accepted:
            self.imported.emit(card.name)
