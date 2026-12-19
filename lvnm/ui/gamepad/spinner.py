from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget
from ui.gamepad.scaling import px

class LoadingSpinner(QWidget):
    """Rotating arc shown while something loads; hidden and idle until start() is called."""

    def __init__(self, size=28, parent=None):
        """Create a hidden spinner of the given size."""
        super().__init__(parent)
        self.setFixedSize(px(size), px(size))
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._rotate)
        self.hide()

    def start(self):
        """Show the spinner and start turning."""
        self.show()
        self._timer.start()

    def stop(self):
        """Stop turning and hide the spinner."""
        self._timer.stop()
        self.hide()

    def set_running(self, running):
        """Start or stop the spinner."""
        self.start() if running else self.stop()

    def hideEvent(self, event):
        """Stop the timer while hidden, e.g. when its page is left."""
        self._timer.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        """Resume turning when shown again after start()."""
        self._timer.start()
        super().showEvent(event)

    def _rotate(self):
        """Advance the arc and repaint."""
        self._angle = (self._angle + 8) % 360
        self.update()

    def paintEvent(self, event):
        """Paint a faint ring with the accent arc on top."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width = max(2.0, self.width() / 8)
        rect = QRectF(self.rect()).adjusted(width, width, -width, -width)
        painter.setPen(QPen(QColor(255, 255, 255, 40), width))
        painter.drawEllipse(rect)
        painter.setPen(QPen(QColor("#bd8cff"), width, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(rect, -self._angle * 16, 100 * 16)
