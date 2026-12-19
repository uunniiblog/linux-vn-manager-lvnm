import config
from pathlib import Path
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout
from game_manager import GameManager
from model.game_card import GameCard
from platform_profile import IS_WINDOWS
from prefix_manager import PrefixManager
from settings_manager import SettingsManager
from ui.gamepad import message_box
from ui.gamepad.hints import hint, ADD_GAME_ROWS
from ui.gamepad.metadata_search import MetadataSearchMixin
from ui.gamepad.scaling import px
from ui.gamepad.settings_panel import GamepadSettingsPanel

class GamepadAddGame(MetadataSearchMixin, GamepadSettingsPanel):
    """
    Controller form to add a game: executable, name (with VNDB / SteamGridDB search), metadata ID, prefix and label.
    Saving goes through a hidden desktop GameSidebar in create mode, so new games get the same defaults (global
    environment variables, Gamescope / upscaler, Google Drive sync) and the same cover download as the desktop "Add Game".
    """
    added = Signal(str)
    cancelled = Signal()
    KEY = "add"

    def __init__(self, engine_provider, label="", parent=None):
        """Start a blank game card in the given label and show the form rows."""
        self.engine_provider = engine_provider
        super().__init__("gamepadAddGame", parent)
        self.settings = SettingsManager()
        self.card = GameCard(name="", path="", prefix=config.WINDOWS_PREFIX_NAME if IS_WINDOWS else "", vndb="")
        self.card.label = label
        self.prefixes = PrefixManager.get_all_prefixes()
        self.prefix_creator = None
        self._init_metadata_search()
        self._rebuild_categories()
        self.category_list.hide()
        self.category_separator.hide()
        self._enter_rows()

    # ----- panel hooks -----

    def _build_header(self, root):
        # Back button and titles
        """Build the back button, title and subtitle header."""
        header = QHBoxLayout()
        header.setSpacing(px(18))
        back = QPushButton("←")
        back.setObjectName("gamepadBackButton")
        back.setFocusPolicy(Qt.NoFocus)
        back.clicked.connect(self.cancelled)
        header.addWidget(back, 0, Qt.AlignVCenter)
        titles = QVBoxLayout()
        titles.setSpacing(px(2))
        title = QLabel(self.tr("Add game"))
        title.setObjectName("gamepadDetailTitle")
        subtitle = QLabel(self.tr("Everything else can be changed on the game's page after adding it"))
        subtitle.setObjectName("gamepadDetailSubtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles, 1)
        root.addLayout(header)

    def _category_definitions(self):
        """The form has a single category holding every row."""
        return [(self.KEY, self.tr("Add game"), self._rows)]

    def _handle_special_action(self, widget, action):
        """Forward actions to the prefix creator, or handle back and save on the form."""
        if self.prefix_creator and widget is self.prefix_creator:
            self.prefix_creator.handle_gamepad_action(action)
            return True
        if widget is not self.detail_page:
            return False
        if action in ("back", "navigate_left"):
            self.cancelled.emit()
            return True
        if action == "primary_action":
            self._add()
            return True
        return action in ("previous_section", "next_section")

    def _rows_hints(self):
        """Controller hints shown on the form rows."""
        return hint(ADD_GAME_ROWS)

    def focus_controller(self):
        """Give focus to the prefix creator while it is open, otherwise to the form."""
        if self.prefix_creator and self.view_stack.currentWidget() is self.prefix_creator:
            self.prefix_creator.focus_controller()
        else:
            super().focus_controller()

    def gamepad_hints(self):
        """Hints for the prefix creator, a running search or the form."""
        if self.prefix_creator and self.view_stack.currentWidget() is self.prefix_creator:
            return self.prefix_creator.gamepad_hints()
        return self._search_hints() or super().gamepad_hints()

    # ----- rows -----

    def _rows(self):
        """Build the executable, name, metadata, prefix, label and save rows."""
        card = self.card
        rows = [
            self.tr("Game"),
            self._row("path", self.tr("Executable"), lambda: card.path,
                      lambda: self._choose_path(self.tr("Executable"), card.path, self._set_path, self.tr("Select Game Executable")),
                      description=self.tr("The game's name is filled in from its folder when empty.")),
            self._row("text", self.tr("Name"), lambda: card.name, lambda: self._edit_text(self.tr("Name"), card.name, self._set_name)),
            self._metadata_row(),
        ]
        # Prefix rows are hidden on Windows, where games run natively
        if not IS_WINDOWS:
            rows += [
                self._row("choice", self.tr("Prefix"), lambda: card.prefix or self.tr("None"), self._choose_prefix),
                self._row("action", self.tr("Create new prefix"), None, self._create_prefix, sub=True),
            ]
        rows += [self._row("choice", self.tr("Label"), lambda: card.label or self.tr("No label"), self._choose_label)]
        # Save row highlighted as the main action
        save = self._row("action", self.tr("Save"), None, self._add, enabled=lambda: bool(card.name))
        save.label.setProperty("save", True)
        rows.append(save)
        return rows

    def _set_attr(self, attribute):
        """Return a setter that stores a stripped value on the card and refreshes the rows."""
        def apply(value):
            setattr(self.card, attribute, value.strip())
            self._refresh_rows()
        return apply

    def _set_path(self, value):
        """Store the executable and fill the name from its folder when empty."""
        self.card.path = value
        if value and not self.card.name:
            self.card.name = Path(value).parent.name
        self._refresh_rows()

    def _set_name(self, value):
        """Store the game name and refresh the rows."""
        self.card.name = value.strip()
        self._refresh_rows()

    def _choose_prefix(self):
        """Show the list of prefixes to pick from."""
        options = [(name, name) for name in self.prefixes]
        self._show_choice(self.tr("Prefix"), options, self.card.prefix, self._set_attr("prefix"))

    def _choose_label(self):
        """Show the saved labels to pick from."""
        labels = self.settings.get(config.USER_CONF_SAVED_LABELS, [])
        options = [(self.tr("No label"), "")] + [(label, label) for label in labels]
        self._show_choice(self.tr("Label"), options, self.card.label, self._set_attr("label"))

    def _metadata_chosen(self, title, metadata_id):
        """Store the chosen metadata ID and use its title when the name is empty."""
        self.card.vndb = metadata_id.strip()
        # Keep a name the user already set (e.g. "Game (DL version)"); only fill it when empty.
        if not self.card.name:
            self.card.name = title
        self._refresh_rows()

    # ----- prefix creation -----

    def _create_prefix(self):
        """Open the prefix creation page on top of the form."""
        from ui.gamepad.prefixes import GamepadPrefixes
        subtitle = self.tr("For {0}  ·  It is selected for this game once created").format(self.card.name or self.tr("the new game"))
        self.prefix_creator = GamepadPrefixes(create_only=True, subtitle=subtitle)
        self.prefix_creator.created.connect(self._prefix_created)
        self.prefix_creator.cancelled.connect(self._close_prefix_creator)
        self.prefix_creator.chrome_changed.connect(self.hints_changed)
        self.view_stack.addWidget(self.prefix_creator)
        self.view_stack.setCurrentWidget(self.prefix_creator)
        self.prefix_creator.focus_controller()
        self.hints_changed.emit()

    def _close_prefix_creator(self):
        """Remove the prefix creation page and return to the form."""
        creator = self.prefix_creator
        self.prefix_creator = None
        self.view_stack.setCurrentWidget(self.detail_page)
        self.view_stack.removeWidget(creator)
        creator.deleteLater()
        self.detail_page.setFocus(Qt.OtherFocusReason)
        self.hints_changed.emit()

    def _prefix_created(self, name):
        """Select the newly created prefix for this game."""
        self._close_prefix_creator()
        self.prefixes = PrefixManager.get_all_prefixes()
        self.card.prefix = name
        self._refresh_rows()

    # ----- saving -----

    def _add(self):
        """Save the game through the hidden desktop sidebar so it gets the same defaults."""
        if not self.card.name:
            return
        if GameManager.get_game(self.card.name):
            message_box.warning(self, self.tr("Add game"), self.tr("A game named \"{0}\" already exists.").format(self.card.name))
            return
        engine = self.engine_provider()
        engine.on_saved = self._saved
        engine.load_create_game(GameCard(name="", path="", prefix=self.card.prefix, vndb=""))
        engine.current_game.label = self.card.label
        engine.edit_name.setText(self.card.name)
        engine.edit_path.setText(self.card.path)
        engine.edit_vndb.setText(self.card.vndb)
        if self.card.prefix:
            engine.combo_prefix.setCurrentText(self.card.prefix)
        engine.save_data()

    def _saved(self, _original_name, name, _card):
        """Detach from the sidebar and report the added game."""
        self.engine_provider().on_saved = lambda *_args: None
        self.added.emit(name)
