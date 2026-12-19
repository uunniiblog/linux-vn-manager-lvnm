import re
from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QKeyEvent, QSyntaxHighlighter, QTextCharFormat, QTextCursor, QTextOption
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout
from ui.game_list_item import GameLogFeed
from ui.gamepad import file_browser, message_box
from ui.gamepad.hints import hint, join, LOG_CLOSE, LOG_OLDEST_NEWEST, LOG_PAGE, LOG_PAUSED, LOG_SAVE, LOG_SCROLL, LOG_SIDEWAYS, LOG_UNWRAP, LOG_WRAP
from ui.gamepad.overlay import GamepadOverlay
from ui.gamepad.scaling import px, scale_style

STYLE = """
    QFrame#gamepadLogCard { background: #19181c; border: 1px solid #36333b; border-radius: 18px; }
    QFrame#gamepadLogCard QLabel { background: transparent; color: #f3f0f5; }
    QFrame#gamepadLogCard QLabel#gamepadLogTitle { color: white; font-size: 28px; font-weight: 800; }
    QFrame#gamepadLogCard QLabel#gamepadLogCaption { color: #8c8792; font-size: 16px; }
    QFrame#gamepadLogCard QLabel#gamepadLogPill {
        font-size: 15px; font-weight: 700; padding: 5px 16px; border-radius: 15px; color: #aaa5ae; background: #2b2731;
    }
    QFrame#gamepadLogCard QLabel#gamepadLogPill[state="running"] { color: #7fd88b; background: #1f3324; }
    QFrame#gamepadLogCard QLabel#gamepadLogPill[state="closed"] { color: #c9a4ff; background: #2b2731; }
    QFrame#gamepadLogCard QLabel#gamepadLogStatus { color: #aaa5ae; font-size: 16px; }
    QFrame#gamepadLogCard QLabel#gamepadLogStatus[paused="true"] { color: #e0b45a; }
    QFrame#gamepadLogCard QLabel#gamepadLogEmpty { color: #8c8792; font-size: 19px; }
    QFrame#gamepadLogCard QLabel#gamepadLogHints { color: #9a94a2; font-size: 15px; }
    QFrame#gamepadLogDivider { background: #36333b; border: none; }
    QPlainTextEdit { background: #121114; color: #d8d2dd; border: 1px solid #2b2731; border-radius: 10px; padding: 10px 6px;
                     selection-background-color: #6b4fa0; }
    QScrollBar:vertical { background: transparent; width: 10px; margin: 4px 2px; }
    QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px 4px; }
    QScrollBar::handle { background: #4a4650; border-radius: 3px; min-width: 40px; min-height: 40px; }
    QScrollBar::handle:hover { background: #bd8cff; }
    QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
    QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
    QPushButton { min-width: 140px; min-height: 48px; padding: 0 24px; border-radius: 10px; font-size: 18px; font-weight: 700;
                  background: #2b2731; color: white; border: none; outline: none; }
"""

TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d - ")
SEVERITY = [
    (re.compile(r"\berr:|\bERROR\b|Traceback|Exception\b"), "#ff8a8a"),
    (re.compile(r"\bwarn:|\bWARNING\b"), "#e0b45a"),
    (re.compile(r"\bfixme:|\btrace:"), "#6f6a75"),
]
INSTANCE_MARK = "--- New Instance Started ---"

def _translate(text):
    """Translate text in the GamepadLogViewer context."""
    return QCoreApplication.translate("GamepadLogViewer", text)

def _format(color, bold=False):
    """Text format with the given color and weight."""
    text_format = QTextCharFormat()
    text_format.setForeground(QColor(color))
    if bold:
        text_format.setFontWeight(QFont.Bold)
    return text_format

class GamepadLogViewer(GamepadOverlay):
    """
    Controller version of the execution log window: the game's log for this session, updated every second.
    It follows new lines while scrolled to the bottom and pauses when scrolled up.
    """
    SCROLL_LINES = 3

    def __init__(self, name, parent=None):
        """Build the log card and refresh it every second."""
        super().__init__(parent, _translate("Logs: {0}").format(name))
        self.setStyleSheet(scale_style(STYLE))
        self.setFocusPolicy(Qt.StrongFocus)
        self.name = name
        self.feed = GameLogFeed(name)
        self.shown_text = ""
        self.following = True
        self.wrap = False
        self._moving = False

        # Log card
        outer = QVBoxLayout(self)
        outer.setContentsMargins(px(48), px(36), px(48), px(36))
        card = QFrame()
        card.setObjectName("gamepadLogCard")
        outer.addWidget(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(px(30), px(24), px(30), px(16))
        layout.setSpacing(px(12))

        # Title, line count and state pill
        heading = QHBoxLayout()
        heading.setSpacing(px(14))
        titles = QVBoxLayout()
        titles.setSpacing(px(2))
        title = QLabel(name)
        title.setObjectName("gamepadLogTitle")
        titles.addWidget(title)
        caption = QLabel(_translate("Execution logs"))
        caption.setObjectName("gamepadLogCaption")
        titles.addWidget(caption)
        heading.addLayout(titles, 1)
        self.count_label = QLabel()
        self.count_label.setObjectName("gamepadLogCaption")
        heading.addWidget(self.count_label, 0, Qt.AlignVCenter)
        self.pill = QLabel()
        self.pill.setObjectName("gamepadLogPill")
        heading.addWidget(self.pill, 0, Qt.AlignVCenter)
        layout.addLayout(heading)

        # Log text
        self.text_area = QPlainTextEdit()
        self.text_area.setReadOnly(True)
        self.text_area.setFocusPolicy(Qt.ClickFocus)
        self.text_area.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text_area.setWordWrapMode(QTextOption.WrapAnywhere)
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setPixelSize(px(16))
        self.text_area.setFont(font)
        self.text_area.installEventFilter(self)
        self.highlighter = LogHighlighter(self.text_area.document())
        self.text_area.verticalScrollBar().valueChanged.connect(self._scrolled)
        layout.addWidget(self.text_area, 1)
        # Shown instead of the text when there is no log yet
        self.empty_label = QLabel(_translate("No logs yet.\nLogs appear after the game is launched from LVNM in this session."))
        self.empty_label.setObjectName("gamepadLogEmpty")
        self.empty_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.empty_label, 1)

        # Footer with status, save and close
        divider = QFrame()
        divider.setObjectName("gamepadLogDivider")
        divider.setFixedHeight(px(1))
        layout.addWidget(divider)
        footer = QHBoxLayout()
        footer.setSpacing(px(12))
        self.status_label = QLabel()
        self.status_label.setObjectName("gamepadLogStatus")
        footer.addWidget(self.status_label, 1)
        self.save_button = QPushButton(_translate("Save to file"))
        self.save_button.setFocusPolicy(Qt.NoFocus)
        self.save_button.clicked.connect(self._save)
        footer.addWidget(self.save_button)
        close = QPushButton(_translate("Close"))
        close.setFocusPolicy(Qt.NoFocus)
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        layout.addLayout(footer)
        # Controller hints
        self.hints = QLabel()
        self.hints.setObjectName("gamepadLogHints")
        self.hints.setAlignment(Qt.AlignRight)
        layout.addWidget(self.hints)

        # Refresh every second
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        self.timer.start(1000)
        self._refresh()

    # ----- content -----

    def _refresh(self):
        """Reload the log and update the state pill, line count and status."""
        text = self.feed.read()
        has_log = text is not None
        self.text_area.setVisible(has_log)
        self.empty_label.setVisible(not has_log)
        self.save_button.setVisible(has_log)
        running = self.feed.is_running()
        state = "running" if running else "closed" if has_log else "empty"
        self.pill.setText({"running": _translate("● Running"), "closed": _translate("Closed")}.get(state, _translate("No logs")))
        self._set_property(self.pill, "state", state)
        if has_log and text != self.shown_text:
            self._show_text(text)
        lines = self.text_area.document().blockCount() if has_log else 0
        self.count_label.setText(_translate("1 line") if lines == 1 else _translate("{0} lines").format(lines))
        self.count_label.setVisible(has_log)
        self._update_status()

    def _show_text(self, text):
        """Append only the new part while the log grows; replace everything when it was trimmed or a new instance started."""
        bar = self.text_area.verticalScrollBar()
        position = bar.value()
        self._moving = True
        if self.shown_text and text.startswith(self.shown_text):
            cursor = QTextCursor(self.text_area.document())
            cursor.movePosition(QTextCursor.End)
            cursor.insertText(text[len(self.shown_text):])
        else:
            self.text_area.setPlainText(text)
        self.shown_text = text
        bar.setValue(bar.maximum() if self.following else position)
        self._moving = False

    def _scrolled(self, value):
        """Follow new lines only while scrolled to the bottom."""
        if self._moving:
            return
        bar = self.text_area.verticalScrollBar()
        following = value >= bar.maximum()
        if following != self.following:
            self.following = following
            self._update_status()

    def _update_status(self):
        """Show whether the view follows new lines or is paused."""
        if not self.shown_text:
            self.status_label.setText("")
        elif self.following:
            self.status_label.setText(_translate("Following new lines") if self.feed.is_running() else _translate("End of the log"))
        else:
            self.status_label.setText(hint(LOG_PAUSED))
        self._set_property(self.status_label, "paused", bool(self.shown_text) and not self.following)
        self._update_hints()

    def _update_hints(self):
        """Controller hints for the current log state."""
        if not self.shown_text:
            self.hints.setText(hint(LOG_CLOSE))
            return
        parts = [LOG_SCROLL, LOG_PAGE, LOG_OLDEST_NEWEST]
        if not self.wrap:
            parts.append(LOG_SIDEWAYS)
        parts += [LOG_UNWRAP if self.wrap else LOG_WRAP, LOG_SAVE, LOG_CLOSE]
        self.hints.setText(join(*parts))

    @staticmethod
    def _set_property(widget, name, value):
        """Set a style property and repolish the widget when it changes."""
        if widget.property(name) != value:
            widget.setProperty(name, value)
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    # ----- actions -----

    def _scroll(self, steps):
        """Scroll a few lines up or down."""
        bar = self.text_area.verticalScrollBar()
        bar.setValue(bar.value() + steps * self.SCROLL_LINES * bar.singleStep())

    def _page(self, direction):
        """Scroll a page up or down."""
        bar = self.text_area.verticalScrollBar()
        bar.setValue(bar.value() + direction * bar.pageStep())

    def _scroll_sideways(self, direction):
        """Scroll horizontally by a third of the page."""
        bar = self.text_area.horizontalScrollBar()
        bar.setValue(bar.value() + direction * bar.pageStep() // 3)

    def _jump(self, newest):
        """Jump to the oldest or newest line."""
        bar = self.text_area.verticalScrollBar()
        self._moving = True
        bar.setValue(bar.maximum() if newest else bar.minimum())
        self._moving = False
        self.following = newest
        self._update_status()

    def _toggle_wrap(self):
        """Toggle line wrapping, keeping the scroll position."""
        bar = self.text_area.verticalScrollBar()
        ratio = bar.value() / bar.maximum() if bar.maximum() else 1
        self.wrap = not self.wrap
        self._moving = True
        self.text_area.setLineWrapMode(QPlainTextEdit.WidgetWidth if self.wrap else QPlainTextEdit.NoWrap)
        bar.setValue(bar.maximum() if self.following else round(ratio * bar.maximum()))
        self._moving = False
        self._update_hints()

    def _save(self):
        """Save the shown log to a file chosen with the file browser."""
        if not self.shown_text:
            return
        path = file_browser.get_save_file_name(self, _translate("Save log"), f"{self.name}.log", _translate("Log files (*.log *.txt);;All Files (*)"))
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as output:
                output.write(self.shown_text)
        except OSError as exc:
            message_box.critical(self, _translate("Error"), _translate("Could not save the log: {0}").format(exc))
            return
        self.status_label.setText(_translate("Saved to {0}").format(path))

    def handle_gamepad_action(self, action):
        """Scroll, page, jump, wrap, save or close with the controller."""
        if action == "back":
            self.reject()
        elif not self.shown_text:
            return
        elif action in ("navigate_up", "navigate_down"):
            self._scroll(-1 if action == "navigate_up" else 1)
        elif action in ("previous_section", "next_section"):
            self._page(-1 if action == "previous_section" else 1)
        elif action in ("previous_tab", "next_tab"):
            self._jump(action == "next_tab")
        elif action in ("navigate_left", "navigate_right") and not self.wrap:
            self._scroll_sideways(-1 if action == "navigate_left" else 1)
        elif action == "secondary_action":
            self._toggle_wrap()
        elif action == "primary_action":
            self._save()

    def keyPressEvent(self, event: QKeyEvent):
        """Map keyboard keys to controller actions, plus Ctrl+S to save."""
        control = event.modifiers() & Qt.ControlModifier
        if control and event.key() == Qt.Key_S:
            self._save()
            return
        actions = {
            Qt.Key_Up: "navigate_up", Qt.Key_Down: "navigate_down", Qt.Key_Left: "navigate_left", Qt.Key_Right: "navigate_right",
            Qt.Key_PageUp: "previous_section", Qt.Key_PageDown: "next_section", Qt.Key_Home: "previous_tab", Qt.Key_End: "next_tab",
            Qt.Key_W: "secondary_action", Qt.Key_Escape: "back", Qt.Key_Backspace: "back",
        }
        action = actions.get(event.key())
        if action:
            self.handle_gamepad_action(action)
        else:
            super().keyPressEvent(event)

    def eventFilter(self, watched, event):
        """Close with Escape even while the log text has focus."""
        # The log keeps Ctrl+C and selection once clicked, while Esc still closes the window.
        if watched is self.text_area and event.type() == event.Type.KeyPress and event.key() in (Qt.Key_Escape, Qt.Key_Backspace):
            self.reject()
            return True
        return super().eventFilter(watched, event)

    def showEvent(self, event):
        """Take focus and jump to the newest line when following."""
        super().showEvent(event)
        self.setFocus(Qt.OtherFocusReason)
        if self.following:
            self._jump(True)

    def done(self, result):
        """Stop refreshing when the window closes."""
        self.timer.stop()
        super().done(result)

class LogHighlighter(QSyntaxHighlighter):
    """Dims timestamps and Wine fixme noise, and colours errors and warnings so they stand out."""

    def __init__(self, document):
        """Prepare the formats for timestamps, instance marks and severities."""
        super().__init__(document)
        self.timestamp_format = _format("#6f6a75")
        self.instance_format = _format("#c9a4ff", bold=True)
        self.severity_formats = [(pattern, _format(color)) for pattern, color in SEVERITY]

    def highlightBlock(self, text):
        """Color a log line by its timestamp and severity."""
        if text == INSTANCE_MARK:
            self.setFormat(0, len(text), self.instance_format)
            return
        stamp = TIMESTAMP.match(text)
        start = stamp.end() if stamp else 0
        if stamp:
            self.setFormat(0, start, self.timestamp_format)
        for pattern, text_format in self.severity_formats:
            if pattern.search(text, start):
                self.setFormat(start, len(text) - start, text_format)
                return
