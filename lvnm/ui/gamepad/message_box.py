from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout
from ui.gamepad.hints import hint, MESSAGE_BOX_CHOICE, MESSAGE_BOX_SINGLE
from ui.gamepad.overlay import GamepadOverlay
from ui.gamepad.scaling import px, scale_style

ICONS = {"critical": ("✕", "#e05555"), "warning": ("!", "#e0a43a"), "information": ("i", "#7fc8ff"), "question": ("?", "#bd8cff")}

STYLE = """
    QFrame#gamepadMessageCard { background: #211f25; border: 1px solid #36333b; border-radius: 18px; }
    QFrame#gamepadMessageCard QLabel { background: transparent; color: #f3f0f5; }
    QLabel#gamepadMessageTitle { color: white; font-size: 24px; font-weight: 800; }
    QLabel#gamepadMessageText { color: #dcd6e2; font-size: 18px; }
    QLabel#gamepadMessageHints { color: #9a94a2; font-size: 15px; }
    QLabel#gamepadMessageIcon { font-size: 26px; font-weight: 900; border-radius: 24px; }
    QPushButton { min-width: 140px; min-height: 50px; padding: 0 24px; border-radius: 10px; font-size: 18px; font-weight: 700;
                  background: #2b2731; color: white; border: 3px solid transparent; outline: none; }
    QPushButton[role="primary"] { background: #2d7d38; }
    QPushButton[role="danger"] { background: #b33232; }
    QPushButton[focused="true"] { border-color: #bd8cff; }
"""

def _translate(text):
    """Translate text in the GamepadMessageBox context."""
    return QCoreApplication.translate("GamepadMessageBox", text)

class GamepadMessageBox(GamepadOverlay):
    """
    Controller-friendly replacement for QMessageBox: a centered card over a dimmed window.
    ``buttons`` holds (label, value, role) with role "primary", "danger" or "secondary". B / Esc returns ``cancel_value``.
    The shell sends controller actions to ``handle_gamepad_action`` while it is open.
    """

    def __init__(self, parent, title, text, buttons, kind="information", default=0, cancel_value=None):
        """Build the message card with its icon, title, text, buttons and controller hints."""
        super().__init__(parent, title)
        self.setStyleSheet(scale_style(STYLE))
        self.result_value = cancel_value
        self.cancel_value = cancel_value

        # Centered message card
        outer = QVBoxLayout(self)
        outer.setAlignment(Qt.AlignCenter)
        card = QFrame()
        card.setObjectName("gamepadMessageCard")
        card.setMaximumWidth(px(980))
        card.setMinimumWidth(px(480))
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        outer.addWidget(card, 0, Qt.AlignCenter)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(px(32), px(28), px(32), px(22))
        layout.setSpacing(px(16))
        # Icon and title row
        heading = QHBoxLayout()
        heading.setSpacing(px(16))
        glyph, color = ICONS.get(kind, ICONS["information"])
        icon = QLabel(glyph)
        icon.setObjectName("gamepadMessageIcon")
        icon.setAlignment(Qt.AlignCenter)
        icon.setFixedSize(px(48), px(48))
        icon.setStyleSheet(f"color: {color}; background: {QColor(color).darker(330).name()};")
        heading.addWidget(icon)
        title_label = QLabel(title)
        title_label.setObjectName("gamepadMessageTitle")
        title_label.setWordWrap(True)
        heading.addWidget(title_label, 1)
        layout.addLayout(heading)

        # Message text
        text_label = QLabel(text)
        text_label.setObjectName("gamepadMessageText")
        text_label.setWordWrap(True)
        text_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(text_label)

        # Button row
        row = QHBoxLayout()
        row.setSpacing(px(12))
        row.addStretch()
        self.buttons = []
        for label, value, role in buttons:
            button = QPushButton(label)
            button.setProperty("role", role)
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(lambda _checked=False, value=value: self._finish(value))
            row.addWidget(button)
            self.buttons.append(button)
        layout.addLayout(row)
        # Controller hints
        self.hints = QLabel()
        self.hints.setObjectName("gamepadMessageHints")
        self.hints.setAlignment(Qt.AlignRight)
        layout.addWidget(self.hints)
        self.index = 0
        self._focus_button(default)

    def _focus_button(self, index):
        """Highlight the button at index, wrapping around, and update the hints."""
        self.index = index % len(self.buttons)
        for position, button in enumerate(self.buttons):
            button.setProperty("focused", position == self.index)
            button.style().unpolish(button)
            button.style().polish(button)
        if len(self.buttons) > 1:
            self.hints.setText(hint(MESSAGE_BOX_CHOICE, self.buttons[self.index].text()))
        else:
            self.hints.setText(hint(MESSAGE_BOX_SINGLE, self.buttons[0].text()))

    def _finish(self, value):
        """Store the chosen value and close the dialog."""
        self.result_value = value
        self.accept()

    def handle_gamepad_action(self, action):
        """Move between buttons, press the focused one or cancel."""
        if action in ("navigate_left", "navigate_up", "previous_section"):
            self._focus_button(self.index - 1)
        elif action in ("navigate_right", "navigate_down", "next_section"):
            self._focus_button(self.index + 1)
        elif action == "accept":
            self.buttons[self.index].click()
        elif action == "back":
            self._finish(self.cancel_value)

    def keyPressEvent(self, event: QKeyEvent):
        """Map keyboard keys to the same actions as the controller."""
        actions = {
            Qt.Key_Left: "navigate_left", Qt.Key_Right: "navigate_right", Qt.Key_Up: "navigate_up", Qt.Key_Down: "navigate_down",
            Qt.Key_Backtab: "navigate_left", Qt.Key_Tab: "navigate_right", Qt.Key_Return: "accept", Qt.Key_Enter: "accept",
            Qt.Key_Space: "accept", Qt.Key_Escape: "back", Qt.Key_Backspace: "back",
        }
        action = actions.get(event.key())
        if action:
            self.handle_gamepad_action(action)
        else:
            super().keyPressEvent(event)

    def reject(self):
        """Return the cancel value when the dialog is dismissed."""
        self.result_value = self.cancel_value
        super().reject()

    def run(self):
        """Show the dialog modally and return the chosen value."""
        self.exec()
        return self.result_value

def ask(parent, title, text, buttons, kind="question", default=0, cancel_value=None):
    """Show a message with custom buttons and return the chosen button's value, or ``cancel_value`` on B."""
    return GamepadMessageBox(parent, title, text, buttons, kind, default, cancel_value).run()

def _notice(kind, parent, title, text):
    """Show a single button message of the given kind."""
    ask(parent, title, text, [(_translate("OK"), True, "secondary")], kind)

def critical(parent, title, text):
    """Show an error message with an OK button."""
    _notice("critical", parent, title, text)

def warning(parent, title, text):
    """Show a warning message with an OK button."""
    _notice("warning", parent, title, text)

def information(parent, title, text):
    """Show an informational message with an OK button."""
    _notice("information", parent, title, text)

def question(parent, title, text, confirm_label="", danger=False):
    buttons = [(_translate("Cancel"), False, "secondary"), (confirm_label or _translate("Yes"), True, "danger" if danger else "primary")]
    return bool(ask(parent, title, text, buttons, "warning" if danger else "question", default=0 if danger else 1, cancel_value=False))
