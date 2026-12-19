from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QDialog

class GamepadOverlay(QDialog):
    """
    Frameless modal window covering the app window over a dimmed backdrop, the base of the gamepad message box,
    file browser and log viewer. The shell sends it controller actions through ``handle_gamepad_action``.
    """

    def __init__(self, parent, title):
        """Create a frameless translucent modal window parented to the app window."""
        super().__init__(parent.window() if parent else None)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.setWindowTitle(title)

    def showEvent(self, event):
        """Cover the whole app window when shown."""
        window = self.parentWidget()
        if window:
            self.setGeometry(window.geometry())
        super().showEvent(event)

    def paintEvent(self, event):
        """Paint the dimmed backdrop behind the overlay card."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(8, 7, 10, 190))
