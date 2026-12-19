import math
import zlib
from dataclasses import dataclass
from PySide6.QtCore import QEasingCurve, QPoint, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget
from system_utils import SystemUtils

class CategoryCarousel(QWidget):
    """One horizontal row of covers per category, with neighbouring categories peeking above and below."""
    current_changed = Signal(object)
    activated = Signal(object)
    context_requested = Signal(object, QPoint)
    # Space between a label's name and its covers, in multiples of focus_pad.
    TITLE_GAP = 3.5
    COVER_ASPECT = 1.5
    FOCUS_SCALE = 1.08

    def __init__(self, parent=None):
        """Set up the carousel state and the vertical and horizontal scroll animations."""
        super().__init__(parent)
        self.setObjectName("gamepadCarousel")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(False)
        self.categories = []
        self.index = 0
        self.selection = []
        self.offsets = []
        self.running = set()
        self.zoom = 1.0
        self.empty_text = self.tr("No games yet.")
        self._shift = 0.0
        self._hit_rects = []
        self._pixmaps = {}
        self._scaled = {}
        self._h_category = 0

        # Vertical slide between categories
        self._v_anim = QVariantAnimation(self)
        self._v_anim.setDuration(240)
        self._v_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._v_anim.valueChanged.connect(self._set_shift)

        # Horizontal scroll within a category
        self._h_anim = QVariantAnimation(self)
        self._h_anim.setDuration(170)
        self._h_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._h_anim.valueChanged.connect(self._set_offset)

    def set_categories(self, categories, selected_name="", category_name=""):
        """Replace the content, keeping the selection on selected_name (or category_name) when it still exists."""
        self._v_anim.stop()
        self._h_anim.stop()
        self._shift = 0.0
        self.categories = [(name, cards) for name, cards in categories if cards]
        self.selection = [0] * len(self.categories)
        self.offsets = [0.0] * len(self.categories)
        self.index = 0
        # Restore the category, then the selected card
        for category_index, (name, cards) in enumerate(self.categories):
            if name == category_name:
                self.index = category_index
        for category_index, (_name, cards) in enumerate(self.categories):
            for row, card in enumerate(cards):
                if card.name == selected_name:
                    self.index = category_index
                    self.selection[category_index] = row
        self._pixmaps.clear()
        self._scaled.clear()
        self._clamp_all_offsets()
        self.update()
        self.current_changed.emit(self.current_card())

    def current_card(self):
        """The selected card in the current category, or None when empty."""
        if not self.categories:
            return None
        cards = self.categories[self.index][1]
        return cards[self.selection[self.index]]

    def current_category_name(self):
        """Name of the current category, or empty when there are none."""
        return self.categories[self.index][0] if self.categories else ""

    def select_name(self, name):
        """Select the card with the given name in whichever category holds it."""
        for category_index, (_category, cards) in enumerate(self.categories):
            for row, card in enumerate(cards):
                if card.name == name:
                    self.index = category_index
                    self.selection[category_index] = row
                    self._clamp_all_offsets()
                    self.update()
                    self.current_changed.emit(card)
                    return

    def page_size(self):
        """Number of covers visible in one row."""
        return self._metrics().visible

    def set_running(self, names):
        """Mark which games are running and repaint."""
        self.running = set(names)
        self.update()

    def move(self, delta):
        """Move the selection sideways within the current category."""
        if not self.categories:
            return
        cards = self.categories[self.index][1]
        target = max(0, min(len(cards) - 1, self.selection[self.index] + delta))
        if target == self.selection[self.index]:
            return
        self.selection[self.index] = target
        self._scroll_to_selection(animated=True)
        self.update()
        self.current_changed.emit(self.current_card())

    def change_category(self, delta):
        """Slide to the previous or next category, wrapping around."""
        if not self.categories:
            return
        if len(self.categories) < 2:
            return
        target = (self.index + delta) % len(self.categories)
        self._finish_horizontal_animation()
        start = self._shift + delta
        self.index = target
        self._v_anim.stop()
        self._v_anim.setStartValue(float(start))
        self._v_anim.setEndValue(0.0)
        self._v_anim.start()
        self.current_changed.emit(self.current_card())

    def _set_shift(self, value):
        """Apply the vertical animation offset and repaint."""
        self._shift = float(value)
        self.update()

    def _set_offset(self, value):
        """Apply the horizontal animation offset to the animated row and repaint."""
        if 0 <= self._h_category < len(self.offsets):
            self.offsets[self._h_category] = float(value)
            self.update()

    def _finish_horizontal_animation(self):
        """Jump a running horizontal animation to its end."""
        if self._h_anim.state() == QVariantAnimation.Running:
            end = self._h_anim.endValue()
            self._h_anim.stop()
            self._set_offset(end)

    def _target_offset(self, category_index, visible):
        """First visible cover index that keeps the selection inside the row."""
        count = len(self.categories[category_index][1])
        current = round(self.offsets[category_index])
        selected = self.selection[category_index]
        if selected >= current + visible:
            current = selected - visible + 1
        if selected < current:
            current = selected
        return float(max(0, min(current, max(0, count - visible))))

    def _scroll_to_selection(self, animated):
        """Scroll the current row so the selection is visible, animated or not."""
        visible = self._metrics().visible
        target = self._target_offset(self.index, visible)
        if target == self.offsets[self.index] and self._h_anim.state() != QVariantAnimation.Running:
            return
        self._finish_horizontal_animation()
        if not animated:
            self.offsets[self.index] = target
            return
        self._h_category = self.index
        self._h_anim.setStartValue(self.offsets[self.index])
        self._h_anim.setEndValue(target)
        self._h_anim.start()

    def _clamp_all_offsets(self):
        """Recompute every row's offset for the current widget size."""
        if not self.categories:
            return
        visible = self._metrics().visible
        for category_index in range(len(self.categories)):
            self.offsets[category_index] = self._target_offset(category_index, visible)

    def _metrics(self):
        """Compute cover, text and row sizes from the widget size and zoom."""
        width = max(1, self.width())
        height = max(1, self.height())
        focus_pad = max(6.0, height * 0.012)
        peek = height * 0.07
        margin = max(48.0, width * 0.05)
        # Covers are sized as at 100% and then zoomed together with the text, instead of filling what the zoomed text leaves.
        pads = focus_pad * (3 + self.TITLE_GAP)
        text_h = self._text_sizes(height, 1.0, focus_pad)[-1] - pads
        base_cover_h = max(1.0, min(height - 2 * (peek + pads + text_h), (width - 2 * margin) / 3.3 * self.COVER_ASPECT))
        # Largest zoom that keeps the focused row with its title and text on screen, and one cover across.
        fit_zoom = min((height - 2 * pads) / (base_cover_h + 2 * text_h), (width - 2 * margin) * self.COVER_ASPECT / base_cover_h)
        zoom = max(0.1, min(self.zoom, fit_zoom))
        title_px, name_px, sub_px, title_h, name_h, sub_h, hint_h, row_gap = self._text_sizes(height, zoom, focus_pad)
        cover_h = max(60.0, base_cover_h * zoom)
        cover_w = cover_h / self.COVER_ASPECT
        gap = cover_w * 0.16
        step = cover_w + gap
        visible = max(1, int((width - 2 * margin + gap) // step))
        margin = max(margin, (width - (visible * step - gap)) / 2)
        center_top = (height - cover_h) / 2
        return CarouselMetrics(cover_w, cover_h, gap, step, margin, center_top, cover_h + row_gap, visible, focus_pad,
                               title_px, name_px, sub_px, title_h, name_h, sub_h, hint_h)

    def _text_sizes(self, height, zoom, focus_pad):
        """Font sizes, line heights and the gap between rows for the text around the covers at a zoom."""
        title_px = min(34.0, max(15.0, height * 0.032)) * zoom
        name_px = min(30.0, max(14.0, height * 0.03)) * zoom
        sub_px = min(22.0, max(11.0, height * 0.021)) * zoom
        title_h, name_h, sub_h, hint_h = title_px * 1.4, name_px * 1.4, sub_px * 1.4, sub_px * 1.5
        row_gap = focus_pad * 3 + name_h + sub_h + hint_h + title_h + focus_pad * self.TITLE_GAP
        return title_px, name_px, sub_px, title_h, name_h, sub_h, hint_h, row_gap

    def _font(self, pixel_size, bold=False):
        """Copy of the widget font at the given pixel size."""
        font = QFont(self.font())
        font.setPixelSize(max(8, round(pixel_size)))
        font.setBold(bold)
        return font

    def _pixmap(self, path):
        """Load a pixmap once and cache it."""
        if path not in self._pixmaps:
            self._pixmaps[path] = QPixmap(path)
        return self._pixmaps[path]

    def _scaled_pixmap(self, path, width, height):
        """Cover-scale and crop a cached pixmap to the given size."""
        key = (path, width, height)
        if key not in self._scaled:
            pixmap = self._pixmap(path)
            if pixmap.isNull():
                self._scaled[key] = pixmap
            else:
                scaled = pixmap.scaled(width, height, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                x = max(0, (scaled.width() - width) // 2)
                y = max(0, (scaled.height() - height) // 2)
                self._scaled[key] = scaled.copy(x, y, width, height)
        return self._scaled[key]

    def paintEvent(self, event):
        """Paint the background, the visible category rows and the neighbour hints."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor("#171619"))
        self._hit_rects = []
        if not self.categories:
            painter.setPen(QColor("#aaa5ae"))
            painter.setFont(self._font(max(16, self.height() * 0.03)))
            painter.drawText(self.rect(), Qt.AlignCenter, self.empty_text)
            return

        metrics = self._metrics()
        self._paint_background(painter)
        count = len(self.categories)
        relatives = range(-2, 3) if count > 1 else (0,)
        for relative in relatives:
            category_index = (self.index + relative) % count
            position = relative + self._shift
            top = metrics.center_top + position * metrics.pitch
            if top > self.height() + metrics.title_h or top + metrics.cover_h < -metrics.title_h:
                continue
            distance = min(1.0, abs(position))
            self._paint_row(painter, metrics, category_index, top, distance, relative == 0)
        self._paint_neighbour_hints(painter, metrics)

    def _paint_background(self, painter):
        """Paint the selected game's layout image faded behind a gradient."""
        card = self.current_card()
        path = getattr(card, "layout_path", "") if card else ""
        if not path:
            return
        pixmap = self._scaled_pixmap(path, self.width(), self.height())
        if pixmap.isNull():
            return
        painter.save()
        painter.setOpacity(0.22)
        painter.drawPixmap(0, 0, pixmap)
        painter.restore()
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0.0, QColor(23, 22, 25, 235))
        gradient.setColorAt(0.5, QColor(23, 22, 25, 120))
        gradient.setColorAt(1.0, QColor(23, 22, 25, 235))
        painter.fillRect(self.rect(), gradient)

    def _paint_row(self, painter, metrics, category_index, top, distance, is_current):
        """Paint one category's title, counter and covers."""
        name, cards = self.categories[category_index]
        emphasis = 1.0 - distance
        row_alpha = 1.0 - 0.6 * distance
        first = self.offsets[category_index]
        selected = self.selection[category_index]

        # Category title and counter, fading out on neighbouring rows
        title_alpha = max(0.0, 1.0 - 2.0 * distance)
        if title_alpha > 0:
            painter.save()
            painter.setOpacity(title_alpha)
            title_rect = QRectF(metrics.margin, top - metrics.focus_pad * self.TITLE_GAP - metrics.title_h, self.width() - 2 * metrics.margin, metrics.title_h)
            title_font = self._font(metrics.title_px, bold=True)
            painter.setFont(title_font)
            # Accent bar to the left of the label name, aligned with the text.
            font_metrics = QFontMetricsF(title_font)
            bar_height = font_metrics.capHeight() * 1.5
            bar_bottom = title_rect.bottom() - font_metrics.descent() + bar_height * 0.18
            bar_width = max(4.0, metrics.title_px * 0.16)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#b48cff"))
            bar_rect = QRectF(title_rect.left() - bar_width - metrics.title_px * 0.45, bar_bottom - bar_height, bar_width, bar_height)
            painter.drawRoundedRect(bar_rect, bar_width / 2, bar_width / 2)
            painter.setPen(QColor("#dcc6ff"))
            painter.drawText(title_rect, Qt.AlignLeft | Qt.AlignBottom, name)
            painter.setFont(self._font(metrics.sub_px))
            painter.setPen(QColor("#aaa5ae"))
            counter = self.tr("Empty") if len(cards) == 1 and is_add_tile(cards[0]) else f"{selected + 1} / {len(cards)}"
            painter.drawText(title_rect, Qt.AlignRight | Qt.AlignBottom, counter)
            painter.restore()

        # Covers, leaving the focused one to be painted last
        start = max(0, math.floor(first) - 1)
        end = min(len(cards), math.ceil(first) + metrics.visible + 1)
        focused = None
        for card_index in range(start, end):
            x = metrics.margin + (card_index - first) * metrics.step
            rect = QRectF(x, top, metrics.cover_w, metrics.cover_h)
            if rect.right() < 0 or rect.left() > self.width():
                continue
            if is_current:
                self._hit_rects.append((rect, card_index))
            if is_current and card_index == selected:
                focused = rect
                continue
            inside = x >= metrics.margin - metrics.gap * 0.5 and rect.right() <= self.width() - metrics.margin + metrics.gap * 0.5
            painter.save()
            painter.setOpacity(row_alpha * (1.0 if inside else 0.3))
            self._paint_cover(painter, cards[card_index], rect)
            painter.restore()

        if is_current:
            self._paint_arrows(painter, metrics, top, first, len(cards), emphasis)
        if focused is not None:
            self._paint_focused(painter, metrics, cards[selected], focused, emphasis)

    def _paint_focused(self, painter, metrics, card, rect, emphasis):
        """Paint the selected cover enlarged with a glow, plus its name and subtitle."""
        scale = 1.0 + (self.FOCUS_SCALE - 1.0) * emphasis
        grow_w = rect.width() * (scale - 1.0) / 2
        grow_h = rect.height() * (scale - 1.0) / 2
        focused = rect.adjusted(-grow_w, -grow_h, grow_w, grow_h)
        painter.save()
        painter.setOpacity(1.0 - 0.6 * (1.0 - emphasis))
        # Glow, cover and border
        for spread, alpha in ((14, 30), (9, 50), (5, 80)):
            painter.setPen(QPen(QColor(189, 140, 255, round(alpha * emphasis)), spread))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(focused, 10, 10)
        self._paint_cover(painter, card, focused)
        painter.setPen(QPen(QColor(189, 140, 255, round(255 * emphasis)), 3))
        painter.drawRoundedRect(focused.adjusted(-1.5, -1.5, 1.5, 1.5), 10, 10)
        painter.restore()

        painter.save()
        painter.setOpacity(emphasis)
        # Name and subtitle under the cover
        title = self.tr("Add game") if is_add_tile(card) else card.name
        if is_add_tile(card):
            subtitle = self.tr("No games in {0} yet").format(card.label) if card.label else self.tr("Your library is empty")
            subtitle_color = QColor("#bbb5bf")
        elif card.name in self.running:
            subtitle = self.tr("▶ Running")
            subtitle_color = QColor("#7ddc8a")
        else:
            date = card.last_played.split(" ")[0] if card.last_played else ""
            subtitle = self.tr("Last played {0}").format(date) if date else self.tr("Never played")
            subtitle_color = QColor("#bbb5bf")
        name_font = self._font(metrics.name_px, bold=True)
        sub_font = self._font(metrics.sub_px)
        # The block is as wide as its text, centred under the cover. it only moves sideways when a long name would leave the screen.
        max_width = max(metrics.cover_w * 2.6, 260.0)
        content = max(QFontMetricsF(name_font).horizontalAdvance(title), QFontMetricsF(sub_font).horizontalAdvance(subtitle)) + 4
        text_width = min(max_width, content)
        text_x = min(max(8.0, focused.center().x() - text_width / 2), self.width() - 8.0 - text_width)
        name_rect = QRectF(text_x, focused.bottom() + metrics.focus_pad * 1.5, text_width, metrics.name_h)
        painter.setFont(name_font)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(name_rect, Qt.AlignHCenter | Qt.AlignVCenter, painter.fontMetrics().elidedText(title, Qt.ElideRight, round(text_width)))
        painter.setPen(subtitle_color)
        painter.setFont(sub_font)
        painter.drawText(QRectF(text_x, name_rect.bottom(), text_width, metrics.sub_h), Qt.AlignHCenter | Qt.AlignVCenter, subtitle)
        painter.restore()

    def _paint_cover(self, painter, card, rect):
        """Paint a cover image, placeholder or add tile, with a running badge."""
        if is_add_tile(card):
            self._paint_add_tile(painter, rect)
            return
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        painter.save()
        painter.setClipPath(path)
        cover_path = SystemUtils.get_cover_path(card.cover_path, card.vndb)
        pixmap = self._scaled_pixmap(cover_path, round(rect.width()), round(rect.height())) if cover_path else QPixmap()
        if pixmap.isNull():
            self._paint_placeholder(painter, card, rect)
        else:
            painter.drawPixmap(rect, pixmap, QRectF(pixmap.rect()))
        # Running badge
        if card.name in self.running:
            badge = QRectF(rect.left() + 8, rect.top() + 8, rect.width() * 0.32, rect.width() * 0.14)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#2d7d38"))
            painter.drawRoundedRect(badge, 5, 5)
            painter.setPen(QColor("white"))
            painter.setFont(self._font(badge.height() * 0.6, bold=True))
            painter.drawText(badge, Qt.AlignCenter, "▶")
        painter.restore()

    def _paint_add_tile(self, painter, rect):
        """Paint the dashed add game tile."""
        painter.save()
        painter.setBrush(QColor("#1f1d23"))
        painter.setPen(QPen(QColor("#6f6a75"), 2, Qt.DashLine))
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 8, 8)
        painter.setPen(QColor("#c9a4ff"))
        painter.setFont(self._font(rect.width() * 0.32))
        painter.drawText(rect.adjusted(0, 0, 0, -rect.height() * 0.12), Qt.AlignCenter, "+")
        painter.setFont(self._font(rect.width() * 0.09, bold=True))
        painter.drawText(rect.adjusted(0, rect.height() * 0.3, 0, 0), Qt.AlignCenter, self.tr("Add game"))
        painter.restore()

    def _paint_placeholder(self, painter, card, rect):
        """Paint a colored gradient with the game name for games without a cover."""
        hue = zlib.crc32(card.name.encode()) % 360
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0.0, QColor.fromHsl(hue, 90, 70))
        gradient.setColorAt(1.0, QColor.fromHsl((hue + 40) % 360, 70, 30))
        painter.fillRect(rect, gradient)
        painter.setPen(QColor(255, 255, 255, 230))
        painter.setFont(self._font(rect.width() * 0.11, bold=True))
        painter.drawText(rect.adjusted(10, 10, -10, -10), Qt.AlignCenter | Qt.TextWordWrap, card.name)

    def _paint_arrows(self, painter, metrics, top, first, count, emphasis):
        """Paint the arrows showing more covers to the left or right."""
        painter.save()
        painter.setOpacity(emphasis)
        painter.setFont(self._font(metrics.cover_h * 0.1, bold=True))
        size = max(28.0, metrics.cover_h * 0.13)
        y = top + (metrics.cover_h - size) / 2
        centers = []
        if first > 0.01:
            centers.append((metrics.margin / 2, "‹"))
        if first + metrics.visible < count - 0.01:
            centers.append((self.width() - metrics.margin / 2, "›"))
        for center_x, arrow in centers:
            circle = QRectF(center_x - size / 2, y, size, size)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(18, 17, 20, 220))
            painter.drawEllipse(circle)
            painter.setPen(QColor("#f3f0f5"))
            painter.drawText(circle, Qt.AlignCenter, arrow)
        painter.restore()

    def _paint_neighbour_hints(self, painter, metrics):
        """Paint the names of the categories above and below."""
        alpha = max(0.0, 1.0 - abs(self._shift) * 2)
        if alpha <= 0:
            return
        painter.save()
        painter.setOpacity(alpha)
        painter.setFont(self._font(metrics.sub_px, bold=True))
        painter.setPen(QColor("#c9b6e6"))
        count = len(self.categories)
        if count > 1:
            name, cards = self.categories[(self.index - 1) % count]
            y = metrics.center_top - metrics.pitch + metrics.cover_h + metrics.focus_pad
            painter.drawText(QRectF(0, y, self.width(), metrics.hint_h), Qt.AlignCenter, f"▲  {name}  ({len(cards)})")
        if count > 1:
            name, cards = self.categories[(self.index + 1) % count]
            y = metrics.center_top + metrics.pitch - metrics.focus_pad - metrics.hint_h
            painter.drawText(QRectF(0, y, self.width(), metrics.hint_h), Qt.AlignCenter, f"▼  {name}  ({len(cards)})")
        painter.restore()

    def resizeEvent(self, event):
        """Drop scaled pixmaps and recompute the row offsets on resize."""
        super().resizeEvent(event)
        self._finish_horizontal_animation()
        self._scaled.clear()
        self._clamp_all_offsets()

    def _hit_card(self, position):
        """Index of the cover under a position in the current row, or -1."""
        for rect, card_index in self._hit_rects:
            if rect.contains(position):
                return card_index
        return -1

    def mousePressEvent(self, event):
        """Take keyboard focus when clicked."""
        self.setFocus(Qt.MouseFocusReason)

    def mouseReleaseEvent(self, event):
        """Select a clicked cover, open its menu on right click, or change category."""
        if not self.categories or not self.rect().contains(event.position().toPoint()):
            return
        position = event.position()
        card_index = self._hit_card(position)
        if card_index >= 0:
            self.move(card_index - self.selection[self.index])
            if event.button() == Qt.RightButton:
                self.context_requested.emit(self.current_card(), event.globalPosition().toPoint())
            return
        metrics = self._metrics()
        if position.y() < metrics.center_top - metrics.title_h - metrics.focus_pad * self.TITLE_GAP:
            self.change_category(-1)
        elif position.y() > metrics.center_top + metrics.pitch - metrics.hint_h - metrics.focus_pad * 2:
            self.change_category(1)

    def mouseDoubleClickEvent(self, event):
        """Activate a double-clicked cover."""
        if event.button() == Qt.LeftButton and self._hit_card(event.position()) >= 0:
            self.activated.emit(self.current_card())

    def wheelEvent(self, event):
        """Scroll horizontally between covers or vertically between categories."""
        delta = event.angleDelta()
        if abs(delta.x()) > abs(delta.y()) or event.modifiers() & Qt.ShiftModifier:
            amount = delta.x() or delta.y()
            self.move(-1 if amount > 0 else 1)
        elif delta.y():
            self.change_category(-1 if delta.y() > 0 else 1)
        event.accept()

    def keyPressEvent(self, event):
        """Navigate, activate and open the context menu with the keyboard."""
        key = event.key()
        if key == Qt.Key_Left:
            self.move(-1)
        elif key == Qt.Key_Right:
            self.move(1)
        elif key == Qt.Key_Up:
            self.change_category(-1)
        elif key == Qt.Key_Down:
            self.change_category(1)
        elif key in (Qt.Key_Return, Qt.Key_Enter) and self.categories:
            self.activated.emit(self.current_card())
        elif key == Qt.Key_Menu and self.categories:
            rect = next((rect for rect, index in self._hit_rects if index == self.selection[self.index]), QRectF())
            self.context_requested.emit(self.current_card(), self.mapToGlobal(rect.center().toPoint()))
        else:
            super().keyPressEvent(event)

@dataclass
class CarouselMetrics:
    """Sizes and positions used to lay out and paint the carousel."""
    cover_w: float
    cover_h: float
    gap: float
    step: float
    margin: float
    center_top: float
    pitch: float
    visible: int
    focus_pad: float
    title_px: float
    name_px: float
    sub_px: float
    title_h: float
    name_h: float
    sub_h: float
    hint_h: float

class AddGameTile:
    """Placeholder card shown in a label that has no games yet; activating it starts adding a game to that label."""
    is_add_tile = True

    def __init__(self, label):
        """Fill the card fields the carousel reads with empty values."""
        self.label = label
        self.name = f"\0add-game:{label}"
        self.cover_path = ""
        self.layout_path = ""
        self.vndb = ""
        self.prefix = ""
        self.last_played = ""

def is_add_tile(card):
    """Whether the card is an add game placeholder."""
    return getattr(card, "is_add_tile", False)
