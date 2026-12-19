from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget
from ui.gamepad.scaling import px

class ScrollHint(QWidget):
    """
    Painted chevron badge floating over the edge of a scroll area, shown while there is more content in that direction.
    ``direction`` is ``"down"`` (bottom edge) or ``"up"`` (top edge); ``align_right`` keeps it clear of left-aligned text.
    """

    def __init__(self, area, direction="down", align_right=False):
        """Attach the badge to a scroll area and follow its scroll bar and size changes."""
        super().__init__(area)
        self.area = area
        self.direction = direction
        self.align_right = align_right
        self.setFixedSize(px(52), px(26))
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        bar = area.verticalScrollBar()
        bar.rangeChanged.connect(self._update_state)
        bar.valueChanged.connect(self._update_state)
        area.installEventFilter(self)
        self._update_state()

    def eventFilter(self, watched, event):
        """Reposition the badge when the scroll area is resized or shown."""
        if event.type() in (QEvent.Resize, QEvent.Show):
            self._update_state()
        return False

    def _update_state(self):
        """Move the badge to its edge and show it only while more content lies in that direction."""
        bar = self.area.verticalScrollBar()
        more = bar.value() < bar.maximum() if self.direction == "down" else bar.value() > bar.minimum()
        viewport = self.area.viewport().geometry()
        y = viewport.bottom() - self.height() - 4 if self.direction == "down" else viewport.top() + 4
        x = viewport.right() - self.width() - 8 if self.align_right else viewport.center().x() - self.width() // 2
        self.move(x, y)
        self.setVisible(more)
        self.raise_()

    def paintEvent(self, event):
        """Paint the rounded badge with an up or down chevron."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(43, 39, 49, 230))
        painter.drawRoundedRect(QRectF(self.rect()), self.height() / 2, self.height() / 2)
        painter.setPen(QPen(QColor("#c9a4ff"), 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        middle = self.width() / 2
        top, bottom = (9, 17) if self.direction == "down" else (17, 9)
        painter.drawPolyline([QPointF(middle - 9, top), QPointF(middle, bottom), QPointF(middle + 9, top)])
