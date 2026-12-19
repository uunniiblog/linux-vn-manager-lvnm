import html
import config
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidgetItem, QPushButton, QVBoxLayout
from game_manager import GameManager
from settings_manager import SettingsManager
from ui.gamepad import message_box
from ui.gamepad.hints import hint, ENV_VARS_LIST, ENV_VARS_MOVING, ENV_VARS_MOVING_ROW, ENV_VARS_ROWS
from ui.gamepad.prefixes import PrefixListItem
from ui.gamepad.scaling import px
from ui.gamepad.settings_panel import GamepadSettingsPanel

class GamepadEnvVars(GamepadSettingsPanel):
    """
    Controller version of the Manage Environment Variables dialog: the variables on the left, the selected one's fields
    on the right. Every change is saved right away. Deleting a variable or renaming a key that games use asks first. 
    X picks a variable up to reorder it with ↑/↓.
    """
    changed = Signal()
    closed = Signal()
    CATEGORY_ITEM_HEIGHT = 68
    CATEGORY_LIST_WIDTH = 460
    FILTER_KEY = "\0filter"
    ADD_KEY = "\0add"
    PREFIX_TYPES = ("", "proton", "wine")

    def __init__(self, show_global=True, subtitle="", parent=None):
        """Load the variable definitions and select the first one."""
        self.show_global = show_global
        self.subtitle = subtitle
        self.settings = SettingsManager()
        self.filter_text = ""
        self.moving = None
        self.draft = self._empty_draft()
        super().__init__("gamepadEnvVars", parent)
        self.detail_page.keyPressEvent = self._env_key_press
        self.entries = self._load_entries()
        self._rebuild_list(self._first_variable_key())

    # ----- data -----

    def _load_entries(self):
        """Read the variable definitions and their global state from the settings."""
        states = self.settings.get(config.USER_CONF_GLOBAL_VARIABLES, {})
        definitions = self.settings.get(config.USER_CONF_ENV_VARIABLE_LIST, config.ENV_VARIABLES)
        return [{"name": definition.get("name", definition.get("id", "")), "key": definition.get("key", ""), "value": definition.get("value", ""),
                 "req": definition.get("req", ""), "global": states.get(definition.get("id", ""), False)} for definition in definitions]

    def _save(self):
        """Store the list the way EnvVarManagerDialog.get_vars builds it."""
        definitions = []
        states = {}
        for entry in self.entries:
            name, key, value = entry["name"].strip(), entry["key"].strip(), entry["value"].strip()
            if not key or not value:
                continue
            safe_id = name.lower().replace(" ", "_") if name else key.lower()
            definition = {"id": safe_id, "name": name, "key": key, "value": value}
            if entry["req"]:
                definition["req"] = entry["req"]
            definitions.append(definition)
            states[safe_id] = entry["global"]
        self.settings.set(config.USER_CONF_ENV_VARIABLE_LIST, definitions)
        self.settings.set(config.USER_CONF_GLOBAL_VARIABLES, states)
        GameManager.cleanup_env_vars([definition["key"] for definition in definitions])
        self.changed.emit()

    def defined_keys(self):
        """Keys of every defined variable."""
        return {entry["key"] for entry in self.entries}

    def _games_losing(self, entry, new_key=None):
        """Games that store ``entry``'s key when no other variable keeps it defined (``new_key`` is its replacement)."""
        key = entry["key"]
        if key == new_key or any(other is not entry and other["key"] == key for other in self.entries):
            return 0
        return sum(1 for card in GameManager.list_games().values() if key in card.envvar)

    def _visible(self):
        """Indexes of the variables matching the filter."""
        query = self.filter_text.casefold()
        return [index for index, entry in enumerate(self.entries) if query in entry["name"].casefold() or query in entry["key"].casefold()]

    # ----- list -----

    def _build_header(self, root):
        """Build the back button, titles and variable count."""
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
        title = QLabel(self.tr("Environment Variables"))
        title.setObjectName("gamepadDetailTitle")
        self.subtitle_label = QLabel()
        self.subtitle_label.setObjectName("gamepadDetailSubtitle")
        titles.addWidget(title)
        titles.addWidget(self.subtitle_label)
        header.addLayout(titles, 1)
        # Variable count
        self.count_label = QLabel()
        self.count_label.setObjectName("gamepadDetailSubtitle")
        header.addWidget(self.count_label, 0, Qt.AlignBottom)
        root.addLayout(header)

    def _category_definitions(self):
        """Filter and add entries followed by one entry per visible variable."""
        categories = [(self.FILTER_KEY, "", self._filter_rows), (self.ADD_KEY, self.tr("＋  Add variable"), self._add_rows)]
        categories += [(f"var:{index}", self.entries[index]["name"], lambda index=index: self._variable_rows(index)) for index in self._visible()]
        return categories

    def _meta(self, entry):
        """Second line of a variable in the list, marking global ones."""
        text = f"{entry['key']}={entry['value']}"
        if entry["global"]:
            return f"<span style='color:#c9a4ff'>●&nbsp;{self.tr('Global')}</span>&nbsp;&nbsp;·&nbsp;&nbsp;{html.escape(text)}"
        return text

    def _rebuild_list(self, key=None):
        """Rebuild the variable list, selecting the given key or keeping the current one."""
        current = key or self._current_key()
        self.categories = self._category_definitions()
        self.category_list.blockSignals(True)
        self.category_list.clear()
        for category_key, title, _builder in self.categories:
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, px(self.CATEGORY_ITEM_HEIGHT)))
            self.category_list.addItem(item)
            # Filter, add and variable entries
            if category_key == self.FILTER_KEY:
                widget = PrefixListItem(f"🔍  {self.filter_text}" if self.filter_text else self.tr("🔍  Filter"), "")
            elif category_key == self.ADD_KEY:
                widget = PrefixListItem(title, "")
            else:
                entry = self.entries[int(category_key[4:])]
                moving = self.moving is not None and int(category_key[4:]) == self.moving[0]
                widget = PrefixListItem(f"↕  {title}" if moving else title or self.tr("(no name)"),
                                        hint(ENV_VARS_MOVING_ROW) if moving else self._meta(entry))
            self.category_list.setItemWidget(item, widget)
        keys = [category_key for category_key, _title, _builder in self.categories]
        self.category_list.setCurrentRow(keys.index(current) if current in keys else min(1, len(keys) - 1))
        self.category_list.blockSignals(False)
        self._category_changed(self.category_list.currentRow())
        shown = len(keys) - 2
        total = len(self.entries)
        self.count_label.setText(self.tr("{0} of {1}").format(shown, total) if self.filter_text else self.tr("{0} variables").format(total))
        self.subtitle_label.setText(self.subtitle or self.tr("Changes are saved right away"))

    def _current_key(self):
        """Key of the selected list entry."""
        row = self.category_list.currentRow()
        return self.categories[row][0] if 0 <= row < len(self.categories) else ""

    def _current_index(self):
        """Index of the selected variable, or None for the filter and add entries."""
        key = self._current_key()
        return int(key[4:]) if key.startswith("var:") else None

    def _first_variable_key(self):
        """Key of the first visible variable, or the add entry when none match."""
        visible = self._visible()
        return f"var:{visible[0]}" if visible else self.ADD_KEY

    # ----- rows -----

    def _filter_rows(self):
        """Rows to edit or clear the filter."""
        return [
            self._row("text", self.tr("Filter"), lambda: self.filter_text, self._edit_filter,
                      description=self.tr("Shows variables whose name or key contains this text.")),
            self._row("action", self.tr("Clear filter"), None, lambda: self._set_filter(""), enabled=lambda: bool(self.filter_text)),
        ]

    def _add_rows(self):
        """Fields of the new variable plus its save row."""
        rows = self._field_rows(self.draft, self._set_draft)
        save = self._row("action", self.tr("Save"), None, self._save_draft, enabled=lambda: bool(self.draft["key"] and self.draft["value"]))
        save.label.setProperty("save", True)
        return rows + [save]

    def _variable_rows(self, index):
        """Fields of a variable plus rows to move or delete it."""
        rows = self._field_rows(self.entries[index], lambda field, value: self._set_field(index, field, value))
        rows += [
            self._row("action", self.tr("Move up"), None, lambda: self._shift(index, -1), enabled=lambda: not self.filter_text and index > 0),
            self._row("action", self.tr("Move down"), None, lambda: self._shift(index, 1),
                      enabled=lambda: not self.filter_text and index < len(self.entries) - 1),
            self._row("action", self.tr("Delete variable"), None, lambda: self._delete(index), danger=True),
        ]
        return rows

    def _field_rows(self, entry, apply):
        """Name, Key, Value, Prefix type and (from Settings) Global of ``entry``; ``apply(field, value)`` stores a change."""
        def edit(field, title):
            return lambda: self._edit_text(title, entry[field], lambda value: apply(field, value))

        def choose_type():
            options = [(self.tr("both"), ""), ("proton", "proton"), ("wine", "wine")]
            self._show_choice(self.tr("Prefix type"), options, entry["req"], lambda value: apply("req", value))
        rows = [
            self._row("text", self.tr("Name"), lambda: entry["name"], edit("name", self.tr("Name / Description"))),
            self._row("text", self.tr("Key"), lambda: entry["key"], edit("key", self.tr("Key"))),
            self._row("text", self.tr("Value"), lambda: entry["value"], edit("value", self.tr("Value"))),
            self._row("choice", self.tr("Prefix type"), lambda: entry["req"] or self.tr("both"), choose_type,
                      description=self.tr("Offered only to games whose prefix is of this type.")),
        ]
        # Global switch, only offered from Settings
        if self.show_global:
            rows.append(self._row("toggle", self.tr("Global variable"), lambda: entry["global"], lambda: apply("global", not entry["global"]),
                                  description=self.tr("Selected automatically when adding a new game, and applied from 'Run in Prefix'.")))
        return rows

    # ----- edits -----

    def _edit_filter(self):
        """Open the text page to change the filter."""
        self._edit_text(self.tr("Filter by name or key"), self.filter_text, self._set_filter, confirm_label=self.tr("Filter"))

    def _set_filter(self, text):
        """Apply a new filter and rebuild the list."""
        self.filter_text = text
        self._rebuild_list(self._first_variable_key() if text else self.FILTER_KEY)

    @staticmethod
    def _empty_draft():
        """Blank values for a new variable."""
        return {"name": "", "key": "", "value": "", "req": "", "global": False}

    def _open_new_form(self):
        """Show the empty new-variable form and select its first field."""
        if self.moving:
            self._finish_move(False)
        self._rebuild_list(self.ADD_KEY)
        self._enter_rows()

    def _set_draft(self, field, value):
        """Store a field of the new variable."""
        self.draft[field] = value
        self._refresh_rows()

    def _save_draft(self):
        """Add the new variable to the list and save."""
        self.filter_text = ""
        self.entries.append(self.draft)
        self.draft = self._empty_draft()
        self._save()
        self._rebuild_list(f"var:{len(self.entries) - 1}")
        self._set_pane("categories")

    def _set_field(self, index, field, value):
        """Change a field of a variable, asking first when a key used by games changes."""
        entry = self.entries[index]
        if value == entry[field]:
            return
        if field in ("key", "value") and not value:
            message_box.warning(self, self.tr("Environment Variables"), self.tr("The key and the value can't be empty."))
            return
        if field == "key":
            games = self._games_losing(entry, value)
            text = f"{self._games_text(games, entry['key'])} {self.tr('Changing the key removes it from them.')}"
            if games and not message_box.question(self, self.tr("Change key"), text, self.tr("Change key"), danger=True):
                return
        entry[field] = value
        self._save()
        self._rebuild_keeping_row()

    def _shift(self, index, delta):
        """Swap a variable with its neighbour and save."""
        target = index + delta
        self.entries[index], self.entries[target] = self.entries[target], self.entries[index]
        self._save()
        row_index = self.row_index
        self._rebuild_list(f"var:{target}")
        self.row_index = row_index
        self._set_pane("rows")

    def _delete(self, index):
        """Delete a variable after confirmation and save."""
        entry = self.entries[index]
        text = self.tr("Delete \"{0}\"?").format(entry["name"])
        if entry["name"] != f"{entry['key']}={entry['value']}":
            text += f"\n{entry['key']}={entry['value']}"
        games = self._games_losing(entry)
        if games:
            text += f"\n\n{self._games_text(games, entry['key'])} {self.tr('It will be removed from them.')}"
        if not message_box.question(self, self.tr("Delete variable"), text, self.tr("Delete"), danger=True):
            return
        position = self.category_list.currentRow()
        del self.entries[index]
        self._save()
        self.categories = self._category_definitions()
        keys = [key for key, _title, _builder in self.categories]
        self._rebuild_list(keys[min(position, len(keys) - 1)])
        self._set_pane("categories")

    def _games_text(self, games, key):
        """Sentence telling how many games use a key."""
        return self.tr("1 game uses {0}.").format(key) if games == 1 else self.tr("{0} games use {1}.").format(games, key)

    def _rebuild_keeping_row(self):
        """Rebuild the list keeping the selected row and pane."""
        row_index, pane = self.row_index, self.pane
        self._rebuild_list()
        self.row_index = row_index
        self._set_pane(pane)

    # ----- moving -----

    def _set_moving(self, moving):
        """Store the move state and refresh the hints."""
        self.moving = moving
        self.hints_changed.emit()

    def _start_move(self):
        """Pick up the selected variable to reorder it."""
        index = self._current_index()
        if index is None:
            return
        if self.filter_text:
            message_box.information(self, self.tr("Move variable"), self.tr("Clear the filter to reorder variables."))
            return
        self._set_moving((index, list(self.entries)))
        self._rebuild_list()

    def _move_step(self, delta):
        """Move the picked up variable one place up or down."""
        index = self.moving[0]
        target = index + delta
        if not 0 <= target < len(self.entries):
            return
        self.entries[index], self.entries[target] = self.entries[target], self.entries[index]
        self.moving = (target, self.moving[1])
        self._rebuild_list(f"var:{target}")

    def _finish_move(self, keep):
        """Drop the picked up variable and save, or restore the original order."""
        index, original = self.moving
        self._set_moving(None)
        if keep:
            self._save()
        else:
            entry = self.entries[index]
            self.entries = original
            index = self.entries.index(entry)
        self._rebuild_list(f"var:{index}")

    # ----- controller -----

    def _close(self):
        """Cancel any move and close the page."""
        if self.moving:
            self._finish_move(False)
        self.closed.emit()

    def _leave_panel(self):
        """Close the page when B is pressed on the list."""
        self._close()

    def _handle_special_action(self, widget, action):
        """Handle moving, adding, filtering and the filter entry."""
        if widget is not self.detail_page:
            return False
        # While moving, ↑/↓ place the variable, A or X drop it and B cancels
        if self.moving:
            if action in ("navigate_up", "navigate_down"):
                self._move_step(-1 if action == "navigate_up" else 1)
            elif action in ("accept", "primary_action"):
                self._finish_move(True)
            elif action == "back":
                self._finish_move(False)
            return True
        if action == "menu":
            self._open_new_form()
        elif action == "secondary_action":
            self._edit_filter()
        elif action == "primary_action" and self.pane == "categories":
            self._start_move()
        elif action == "accept" and self.pane == "categories" and self._current_key() == self.FILTER_KEY:
            self._edit_filter()
        else:
            return False
        return True

    def _rows_hints(self):
        """Controller hints while the fields are active."""
        return hint(ENV_VARS_ROWS)

    def _categories_hints(self):
        """Controller hints while the variable list is active or moving."""
        if self.moving:
            return hint(ENV_VARS_MOVING)
        return hint(ENV_VARS_LIST)

    def _env_key_press(self, event):
        """Keyboard shortcuts for add, filter and delete."""
        if event.key() == Qt.Key_F1:
            self.handle_gamepad_action("menu")
        elif event.key() == Qt.Key_F and event.modifiers() & Qt.ControlModifier:
            self.handle_gamepad_action("secondary_action")
        elif event.key() == Qt.Key_Delete and self._current_index() is not None:
            self._delete(self._current_index())
        else:
            self._detail_key_press(event)
