import os
import config
from PySide6.QtCore import QCoreApplication, QSize, QT_TRANSLATE_NOOP, Qt, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QPushButton, QSizePolicy
from settings_manager import SettingsManager
from ui.gamepad.hints import hint, KEYBOARD_ALTERNATIVE, KEYBOARD_CANCEL, KEYBOARD_CONFIRM, KEYBOARD_NUMBERS, KEYBOARD_TYPING, SEPARATOR
from ui.gamepad.scaling import px, scale_style

# Special keys; every other key types its own text
BACKSPACE, SHIFT, LAYOUT, SPACE, LEFT, RIGHT, ENTER = "backspace", "shift", "layout", "space", "left", "right", "enter"

# Rows are 12 units wide: (key, width in units); a plain string is a 1 unit key
LETTER_ROWS = [
    ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0", (BACKSPACE, 2)],
    ["q", "w", "e", "r", "t", "y", "u", "i", "o", "p", "-", "/"],
    ["a", "s", "d", "f", "g", "h", "j", "k", "l", ":", "'", "~"],
    [(SHIFT, 2), "z", "x", "c", "v", "b", "n", "m", ",", ".", "?"],
    [(LAYOUT, 2), (LEFT, 1), (SPACE, 6), (RIGHT, 1), (ENTER, 2)]
]
SYMBOL_ROWS = [
    ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0", (BACKSPACE, 2)],
    ["!", "@", "#", "$", "%", "^", "&", "*", "(", ")", "_", "="],
    ["`", "~", "|", "\\", "{", "}", "[", "]", "<", ">", "\"", "+"],
    [";", ":", "'", ",", ".", "?", "/", "-", "€", "£", "¥", "°"],
    [(LAYOUT, 2), (LEFT, 1), (SPACE, 6), (RIGHT, 1), (ENTER, 2)]
]
# Number pad for numeric fields, 3 units wide
NUMBER_ROWS = [["1", "2", "3"], ["4", "5", "6"], ["7", "8", "9"], [BACKSPACE, "0", ENTER]]
# What a letter row key types with Shift; letters type their capital
SHIFTED = {
    "1": "!", "2": "@", "3": "#", "4": "$", "5": "%", "6": "^", "7": "&", "8": "*", "9": "(", "0": ")",
    "-": "_", "/": "\\", ":": ";", "'": "\"", "~": "`", ",": "<", ".": ">", "?": "|"
}
LABELS = {
    BACKSPACE: QT_TRANSLATE_NOOP("GamepadKeyboard", "⌫  Delete"), SPACE: QT_TRANSLATE_NOOP("GamepadKeyboard", "Space"),
    SHIFT: QT_TRANSLATE_NOOP("GamepadKeyboard", "⇧  Shift"), LEFT: "←", RIGHT: "→"
}
ENTER_LABEL = QT_TRANSLATE_NOOP("GamepadKeyboard", "Enter")
CAPS_LABEL = QT_TRANSLATE_NOOP("GamepadKeyboard", "⇪  Caps")
# Largest key row height and keyboard widths, unscaled: the keys grow into free space up to these so they're easy to hit with a touchpad
MAX_KEY_HEIGHT = 96
MAX_WIDTH = 1800
MAX_NUMBERS_WIDTH = 840

# Label font sizes per pixel of key row height (20px and 17px on 64px rows), never smaller than at 64px rows
KEY_FONT_RATIO = 20 / 64
SPECIAL_FONT_RATIO = 17 / 64

# Steam sets these when it runs LVNM on a Steam Deck or in its Big Picture/Gaming Mode session, where Steam + X opens its own keyboard
STEAM_KEYBOARD_VARIABLES = ("SteamDeck", "SteamGamepadUI")

STYLE = """
    QFrame#gamepadKeyboard { background: #1d1b21; border-radius: 14px; }
    QPushButton#gamepadKey {
        min-width: 0; min-height: 30px; padding: 0 6px; border-radius: 8px; border: 2px solid transparent; font-weight: 400;
        background: #2b2731; color: #f3eef7; font-size: KEY_FONT;
    }
    QPushButton#gamepadKey[special="true"] { background: #232027; color: #cfc6d8; font-size: SPECIAL_FONT; }
    QPushButton#gamepadKey[active="true"] { color: #c9a4ff; }
    QPushButton#gamepadKey[enter="true"] { background: #2d7d38; color: white; font-weight: 700; }
    QPushButton#gamepadKey[current="true"] { border-color: #bd8cff; background: #3a3342; color: white; }
    QPushButton#gamepadKey[current="true"][enter="true"] { background: #36a046; }
"""

def _translate(text):
    """Translate keyboard labels in the GamepadKeyboard context."""
    return QCoreApplication.translate("GamepadKeyboard", text)

def keyboard_mode():
    """The on-screen keyboard setting: "auto", "always" or "off"."""
    mode = SettingsManager().get(config.USER_CONF_GAMEPAD_KEYBOARD, "auto")
    return mode if mode in ("auto", "always", "off") else "auto"

def steam_keyboard_available():
    """Whether Steam's own controller keyboard is at hand: on a Steam Deck or in Steam's Big Picture/Gaming Mode."""
    return any(os.environ.get(name, "0") not in ("", "0") for name in STEAM_KEYBOARD_VARIABLES)

def keyboard_enabled():
    """Whether the gamepad screens show the built-in on-screen keyboard while typing."""
    mode = keyboard_mode()
    return mode == "always" or mode == "auto" and not steam_keyboard_available()

class GamepadKeyboard(QFrame):
    """On-screen keyboard for the gamepad screens. It sits in the page layout below the field."""
    # Emitted by the Enter key
    enter_pressed = Signal()

    def __init__(self, parent=None):
        """Build an empty keyboard."""
        super().__init__(parent)
        self.setObjectName("gamepadKeyboard")
        self._font_size = 0
        self._apply_font_size(px(20))
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.target = None
        self.layout_name = "letters"
        # 0 off, 1 for the next key, 2 caps lock
        self.shift = 0
        self.enter_label = ""
        self.keys = []
        self.current = 0
        self._column = 0.0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(px(12), px(12), px(12), px(12))
        self.grid.setSpacing(px(8))

    # ----- target field -----

    def attach(self, line_edit, numeric=False, enter_label=""):
        """Type into ``line_edit`` from now on, with the number pad for numeric fields and ``enter_label`` on the Enter key."""
        self.target = line_edit
        self.enter_label = enter_label
        self.shift = 0
        self._build("numbers" if numeric else "letters")

    def set_enter_label(self, text):
        """Change the text on the Enter key."""
        self.enter_label = text
        self._refresh_labels()

    def hints(self, confirm_label, alternative_label="", cancel=KEYBOARD_CANCEL):
        """Controller hints for typing, then ☰ to confirm, ⧉ for the alternative button when there is one, and ``cancel``."""
        parts = [hint(KEYBOARD_NUMBERS if self.layout_name == "numbers" else KEYBOARD_TYPING), hint(KEYBOARD_CONFIRM, confirm_label)]
        if alternative_label:
            parts.append(hint(KEYBOARD_ALTERNATIVE, alternative_label))
        parts.append(hint(cancel))
        return SEPARATOR.join(parts)

    def sizeHint(self):
        """As wide as allowed, with comfortable keys: 56px rows at 100% zoom."""
        return QSize(self.maximumWidth(), self._height_for(56))

    def minimumSizeHint(self):
        """Smallest usable keys: 30px rows at 100% zoom."""
        return QSize(px(240), self._height_for(30))

    def resizeEvent(self, event):
        """Grow the key labels with the keys."""
        super().resizeEvent(event)
        rows = self.keys[-1][0] + 1 if self.keys else 5
        margins = self.grid.contentsMargins()
        row_height = (self.height() - margins.top() - margins.bottom() - (rows - 1) * self.grid.spacing()) / rows
        self._apply_font_size(max(px(20), round(row_height * KEY_FONT_RATIO)))

    def _apply_font_size(self, size):
        """Restyle the keys with ``size`` pixel labels, and special keys a bit smaller, when it changed."""
        if size == self._font_size:
            return
        self._font_size = size
        special = round(size * SPECIAL_FONT_RATIO / KEY_FONT_RATIO)
        self.setStyleSheet(scale_style(STYLE).replace("KEY_FONT", f"{size}px").replace("SPECIAL_FONT", f"{special}px"))

    def _height_for(self, key_height):
        """Keyboard height for rows of keys of the given unscaled height."""
        rows = self.keys[-1][0] + 1 if self.keys else 5
        margins = self.grid.contentsMargins()
        return rows * px(key_height) + (rows - 1) * self.grid.spacing() + margins.top() + margins.bottom()

    # ----- controller input -----

    def handle_gamepad_action(self, action):
        """Move, press or edit for a controller action; return False for the actions the page handles itself."""
        if action in ("navigate_left", "navigate_right"):
            self._move_horizontal(-1 if action == "navigate_left" else 1)
        elif action in ("navigate_up", "navigate_down"):
            self._move_vertical(-1 if action == "navigate_up" else 1)
        elif action == "accept":
            self._press(self.current)
        elif action == "primary_action":
            self._press_special(BACKSPACE)
        elif action == "secondary_action":
            self._press_special(SPACE)
        elif action in ("previous_tab", "next_tab"):
            self._press_special(LEFT if action == "previous_tab" else RIGHT)
        elif action == "previous_section":
            self._press_special(SHIFT)
        elif action == "next_section":
            self._press_special(LAYOUT)
        else:
            return False
        return True

    # ----- building the keys -----

    def _build(self, layout_name):
        """Replace the keys with the rows of a layout and select its first key."""
        self.layout_name = layout_name
        for _row, _column, _width, _key, button in self.keys:
            self.grid.removeWidget(button)
            button.setParent(None)
            button.deleteLater()
        self.keys = []
        rows = {"letters": LETTER_ROWS, "symbols": SYMBOL_ROWS, "numbers": NUMBER_ROWS}[layout_name]
        for row_index, row in enumerate(rows):
            column = 0
            for spec in row:
                key, width = spec if isinstance(spec, tuple) else (spec, 1)
                button = QPushButton()
                button.setObjectName("gamepadKey")
                button.setFocusPolicy(Qt.NoFocus)
                # Width ignores the label so every unit column is the same width
                button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
                button.setMaximumHeight(px(MAX_KEY_HEIGHT))
                button.setProperty("special", len(key) > 1)
                button.setProperty("enter", key == ENTER)
                index = len(self.keys)
                button.clicked.connect(lambda _checked=False, index=index: self._clicked(index))
                self.grid.addWidget(button, row_index, column, 1, width)
                self.keys.append((row_index, column, width, key, button))
                column += width
        # The grid keeps the columns of a wider layout it showed before, so only the used ones stretch
        used = sum(spec[1] if isinstance(spec, tuple) else 1 for spec in rows[0])
        for column in range(self.grid.columnCount()):
            self.grid.setColumnStretch(column, 1 if column < used else 0)
        self.current = 0
        self._column = 0.5
        self._refresh_labels()
        # Keys stop growing at MAX_KEY_HEIGHT rows, and the keyboard with them so the rows stay together; the number pad stays narrow
        self.setMaximumSize(px(MAX_NUMBERS_WIDTH) if layout_name == "numbers" else px(MAX_WIDTH), self._height_for(MAX_KEY_HEIGHT))
        self.updateGeometry()

    def _label(self, key):
        """Text shown on a key for the current Shift state and layout."""
        if key == ENTER:
            return self.enter_label or _translate(ENTER_LABEL)
        if key == LAYOUT:
            return "ABC" if self.layout_name == "symbols" else "&&123"
        if key == SHIFT and self.shift == 2:
            return _translate(CAPS_LABEL)
        if key in LABELS:
            return _translate(LABELS[key])
        # A lone & would underline the next letter as a shortcut
        return self._typed(key).replace("&", "&&")

    def _typed(self, key):
        """Text a character key types for the current Shift state."""
        if not self.shift or self.layout_name != "letters":
            return key
        return SHIFTED.get(key, key.upper())

    def _refresh_labels(self):
        """Update key labels, the Shift highlight and the selected key."""
        for index, (_row, _column, _width, key, button) in enumerate(self.keys):
            button.setText(self._label(key))
            button.setProperty("active", key == SHIFT and self.shift > 0)
            button.setProperty("current", index == self.current)
            button.style().unpolish(button)
            button.style().polish(button)

    # ----- moving between keys -----

    def _select(self, index):
        """Select a key and remember its centre for moving up and down."""
        row, column, width, _key, _button = self.keys[index]
        self.current = index
        self._column = column + width / 2
        self._refresh_labels()

    def _move_horizontal(self, delta):
        """Select the next key left or right in the row, wrapping around."""
        row = self.keys[self.current][0]
        indexes = [index for index, key in enumerate(self.keys) if key[0] == row]
        position = indexes.index(self.current)
        self._select(indexes[(position + delta) % len(indexes)])

    def _move_vertical(self, delta):
        """Select the key above or below that is closest to the column the selection started in, wrapping around."""
        row_count = self.keys[-1][0] + 1
        row = (self.keys[self.current][0] + delta) % row_count
        target = self._column
        candidates = [index for index, key in enumerate(self.keys) if key[0] == row]
        index = min(candidates, key=lambda index: abs(self.keys[index][1] + self.keys[index][2] / 2 - target))
        self.current = index
        self._refresh_labels()

    # ----- typing -----

    def _clicked(self, index):
        """Press a key clicked with the mouse, keeping focus in the field."""
        self._select(index)
        self._press(index)

    def _press(self, index):
        """Type the key's text or run its special action."""
        key = self.keys[index][3]
        if len(key) > 1:
            self._press_special(key)
            return
        if self.target is None:
            return
        self.target.insert(self._typed(key))
        if self.shift == 1:
            self.shift = 0
            self._refresh_labels()

    def _press_special(self, key):
        """Delete, add a space, move the cursor, change Shift or the layout, or confirm."""
        if key == ENTER:
            self.enter_pressed.emit()
            return
        if key == SHIFT:
            if self.layout_name == "letters":
                self.shift = (self.shift + 1) % 3
                self._refresh_labels()
            return
        if key == LAYOUT:
            if self.layout_name != "numbers":
                self.shift = 0
                self._build("symbols" if self.layout_name == "letters" else "letters")
            return
        if self.target is None:
            return
        if key == BACKSPACE:
            self.target.backspace()
        elif key == SPACE:
            if self.layout_name != "numbers":
                self.target.insert(" ")
        elif key == LEFT:
            self.target.cursorBackward(False)
        elif key == RIGHT:
            self.target.cursorForward(False)
