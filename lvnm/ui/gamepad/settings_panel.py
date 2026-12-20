from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QIntValidator, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget
)
from ui.gamepad import file_browser
from ui.gamepad.hints import hint, CHOICE_LIST, PANEL_CATEGORIES, PANEL_ROWS, TEXT_ENTRY, TEXT_ENTRY_WITH_ALTERNATIVE
from ui.gamepad.keyboard import GamepadKeyboard, keyboard_enabled
from ui.gamepad.scaling import px
from ui.gamepad.scroll_hint import ScrollHint
from ui.gamepad.spinner import LoadingSpinner

class GamepadSettingsPanel(QWidget):
    """Two panel, controller settings layout: categories on the left, rows on the right."""
    hints_changed = Signal()
    CATEGORY_ITEM_HEIGHT = 64
    CATEGORY_LIST_WIDTH = 300

    def __init__(self, object_name, parent=None):
        """Build the detail, choice and text pages inside a view stack."""
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.categories = []
        self.rows = []
        self.row_index = 0
        self.pane = "categories"
        self._choice_apply = None
        self._text_apply = None
        self._text_alt_apply = None
        self._keep_text_open = False
        self._keyboard_on = False
        self._return_page = None
        self.subpage = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.view_stack = QStackedWidget()
        outer.addWidget(self.view_stack)
        self.detail_page = self._build_detail_page()
        self.choice_page = self._build_choice_page()
        self.text_page = self._build_text_page()
        for page in (self.detail_page, self.choice_page, self.text_page):
            self.view_stack.addWidget(page)

    # ----- hooks for subclasses -----

    def _build_header(self, root):
        """Add header widgets above the two panes."""

    def _category_definitions(self):
        """Return (key, title, rows_builder) tuples."""
        return []

    def _leave_panel(self):
        """B pressed while the category list is active."""

    def _handle_special_action(self, widget, action):
        """Return True when the subclass consumed the action."""
        return False

    def _rows_hints(self):
        """Controller hints while the rows pane is active."""
        return hint(PANEL_ROWS)

    def _categories_hints(self):
        """Controller hints while the category list is active."""
        return hint(PANEL_CATEGORIES)

    # ----- construction -----

    def _build_detail_page(self):
        """Build the page with the header, the category list and the scrollable rows."""
        page = QWidget()
        page.setFocusPolicy(Qt.StrongFocus)
        page.keyPressEvent = self._detail_key_press
        root = QVBoxLayout(page)
        root.setContentsMargins(px(28), px(18), px(28), px(10))
        root.setSpacing(px(14))
        self._build_header(root)

        # Divider under the header
        divider = QFrame()
        divider.setObjectName("gamepadDivider")
        divider.setFixedHeight(px(1))
        root.addWidget(divider)

        # Category list
        body = QHBoxLayout()
        body.setSpacing(0)
        self.category_list = QListWidget()
        self.category_list.setObjectName("gamepadCategoryList")
        self.category_list.setFocusPolicy(Qt.NoFocus)
        self.category_list.setFixedWidth(px(self.CATEGORY_LIST_WIDTH))
        self.category_list.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.category_list.currentRowChanged.connect(self._category_changed)
        self.category_list.itemClicked.connect(lambda _item: self._set_pane("categories"))
        body.addWidget(self.category_list)
        self.category_separator = QFrame()
        self.category_separator.setObjectName("gamepadDivider")
        self.category_separator.setFixedWidth(px(1))
        body.addWidget(self.category_separator)

        # Scrollable rows pane
        self.rows_scroll = QScrollArea()
        self.rows_scroll.setObjectName("gamepadRowsScroll")
        self.rows_scroll.setWidgetResizable(True)
        self.rows_scroll.setFrameShape(QFrame.NoFrame)
        self.rows_scroll.setFocusPolicy(Qt.NoFocus)
        self.rows_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        rows_content = QWidget()
        rows_content.setObjectName("gamepadRowsContent")
        self.rows_layout = QVBoxLayout(rows_content)
        self.rows_layout.setContentsMargins(px(36), px(8), px(36), px(24))
        self.rows_layout.setSpacing(0)
        self.rows_layout.setAlignment(Qt.AlignTop)
        self.rows_scroll.setWidget(rows_content)
        body.addWidget(self.rows_scroll, 1)
        root.addLayout(body, 1)
        # Scroll hints on both panes
        for direction in ("up", "down"):
            ScrollHint(self.category_list, direction, align_right=True)
            ScrollHint(self.rows_scroll, direction)
        return page

    def _build_choice_page(self):
        """Build the full-page list used to pick one option."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(px(80), px(30), px(80), px(20))
        layout.setSpacing(px(16))
        # Title with back arrow
        self.choice_title = QLabel()
        self.choice_title.setObjectName("gamepadDetailTitle")
        layout.addLayout(choice_header(self.choice_title, self._close_overlay))
        # Options list
        self.choice_list = QListWidget()
        self.choice_list.setObjectName("gamepadChoiceList")
        self.choice_list.itemActivated.connect(self._choose_item)
        layout.addWidget(self.choice_list, 1)
        ScrollHint(self.choice_list, "up")
        ScrollHint(self.choice_list, "down")
        return page

    def _build_text_page(self):
        """Build the full-page text entry with Cancel, Save and an optional third button."""
        page = QWidget()
        page.keyPressEvent = self._text_key_press
        layout = QVBoxLayout(page)
        layout.setContentsMargins(px(80), px(40), px(80), px(20))
        layout.setSpacing(px(16))
        # Title, text entry and keyboard note
        self.text_title = QLabel()
        self.text_title.setObjectName("gamepadDetailTitle")
        layout.addWidget(self.text_title)
        self.text_edit = QLineEdit()
        self.text_edit.setObjectName("gamepadTextEntry")
        self.text_edit.returnPressed.connect(self._confirm_text)
        layout.addWidget(self.text_edit)
        self.text_note = QLabel(self.tr("Type with a keyboard or the system on-screen keyboard (Steam + X on Steam Deck)."))
        self.text_note.setObjectName("gamepadRowHelp")
        self.text_note.setWordWrap(True)
        layout.addWidget(self.text_note)
        # Loading spinner, Cancel, Save and optional third button
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.text_spinner = LoadingSpinner()
        buttons.addWidget(self.text_spinner, 0, Qt.AlignVCenter)
        cancel = QPushButton(self.tr("Cancel"))
        cancel.setObjectName("gamepadSecondaryButton")
        cancel.clicked.connect(self._close_overlay)
        save = QPushButton(self.tr("Save"))
        save.setObjectName("gamepadPlayButton")
        save.clicked.connect(self._confirm_text)
        self.text_confirm_button = save
        alt = QPushButton()
        alt.setObjectName("gamepadAltButton")
        alt.clicked.connect(self._confirm_alt_text)
        alt.hide()
        self.text_alt_button = alt
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        buttons.addWidget(alt)
        layout.addLayout(buttons)
        # On-screen keyboard below the field and buttons
        self.text_keyboard = GamepadKeyboard()
        self.text_keyboard.enter_pressed.connect(self._confirm_text)
        self.text_keyboard.hide()
        layout.addWidget(self.text_keyboard, 1, Qt.AlignHCenter)
        layout.addStretch()
        return page

    # ----- categories and rows -----

    def _rebuild_categories(self):
        """Reload the categories, keeping the current one selected when it still exists."""
        current_key = self.categories[self.category_list.currentRow()][0] if self.categories and self.category_list.currentRow() >= 0 else ""
        self.categories = self._category_definitions()
        self.category_list.blockSignals(True)
        self.category_list.clear()
        for _key, title, _builder in self.categories:
            item = QListWidgetItem(title)
            item.setSizeHint(QSize(0, px(self.CATEGORY_ITEM_HEIGHT)))
            self.category_list.addItem(item)
        keys = [key for key, _title, _builder in self.categories]
        self.category_list.setCurrentRow(keys.index(current_key) if current_key in keys else 0)
        self.category_list.blockSignals(False)
        self._category_changed(self.category_list.currentRow())

    def _rebuild_current_category(self):
        """Rebuild the rows of the selected category."""
        self._category_changed(self.category_list.currentRow())

    def _category_changed(self, index):
        """Show the rows of the selected category from the top."""
        if index < 0 or index >= len(self.categories):
            return
        self._build_rows(self.categories[index][2]())
        self.row_index = 0
        self.rows_scroll.verticalScrollBar().setValue(0)
        self._update_selection()

    def _build_rows(self, specs):
        """Replace the rows pane with headers, rows and extra widgets from the specs."""
        self.rows = []
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for spec in specs:
            if isinstance(spec, str):
                header = QLabel(spec)
                header.setObjectName("gamepadRowHeader")
                header.setWordWrap(True)
                self.rows_layout.addWidget(header)
                continue
            if not isinstance(spec, SettingsRow):
                self.rows_layout.addWidget(spec)
                continue
            spec.clicked.connect(self._row_clicked)
            self.rows.append(spec)
            self.rows_layout.addWidget(spec)

    def _refresh_rows(self):
        """Refresh the value shown on every row."""
        for row in self.rows:
            row.refresh()

    def _row(self, kind, label, getter=None, callback=None, **kwargs):
        """Create a settings row."""
        return SettingsRow(kind, label, getter, callback, **kwargs)

    def _note(self, text):
        """Help paragraph between rows."""
        label = QLabel(text)
        label.setObjectName("gamepadRowHelp")
        label.setWordWrap(True)
        label.setContentsMargins(px(20), px(10), px(20), px(6))
        return label

    # ----- selection and navigation -----

    def _set_pane(self, pane):
        """Switch the active pane between categories and rows."""
        self.pane = pane
        self._update_selection()

    def _update_selection(self):
        """Highlight the active pane and row, scrolling the row into view."""
        if self.pane == "rows" and not self.rows:
            self.pane = "categories"
        self.row_index = max(0, min(self.row_index, len(self.rows) - 1))
        self.category_list.setProperty("paneActive", self.pane == "categories")
        self.category_list.style().unpolish(self.category_list)
        self.category_list.style().polish(self.category_list)
        for index, row in enumerate(self.rows):
            row.set_selected(self.pane == "rows" and index == self.row_index)
        if self.pane == "rows" and self.rows:
            self.rows_scroll.ensureWidgetVisible(self.rows[self.row_index], 0, px(60))
        self.hints_changed.emit()

    def _move_row(self, delta):
        """Move to the next enabled row, wrapping from the last row to the first and back."""
        count = len(self.rows)
        target = self.row_index
        for _ in range(count):
            target = (target + delta) % count
            if self.rows[target].isEnabled():
                break
        else:
            return
        self.row_index = target
        self._update_selection()
        if target == self._first_enabled_row():
            # Show the section heading above the first row too.
            self.rows_scroll.verticalScrollBar().setValue(0)

    def _first_enabled_row(self):
        """Index of the first enabled row."""
        return next((index for index, row in enumerate(self.rows) if row.isEnabled()), 0)

    def _enter_rows(self):
        """Move into the rows pane on its first enabled row."""
        if not self.rows:
            return
        self.row_index = self._first_enabled_row()
        self._set_pane("rows")

    def show_category(self, key, row_label=None):
        """Open category ``key``; with ``row_label``, also select that row in the rows pane."""
        keys = [category[0] for category in self.categories]
        if key not in keys:
            return
        self.category_list.setCurrentRow(keys.index(key))
        labels = [row.label.text() for row in self.rows]
        if row_label in labels:
            self.row_index = labels.index(row_label)
            self._set_pane("rows")

    def _change_category(self, delta):
        """Select the previous or next category, wrapping around."""
        count = self.category_list.count()
        self.category_list.setCurrentRow((self.category_list.currentRow() + delta) % count)

    def _row_clicked(self, row):
        """Select and activate a row clicked with the mouse."""
        self.row_index = self.rows.index(row)
        self._set_pane("rows")
        self._activate_row()

    def _activate_row(self):
        """Run the selected row's callback when it is enabled."""
        if self.rows and self.rows[self.row_index].isEnabled() and self.rows[self.row_index].callback:
            self.rows[self.row_index].callback()

    def _open_subpage(self, page):
        """Show another controller panel over this one, e.g. a manager opened from a row; it drives itself until closed."""
        self.subpage = page
        page.hints_changed.connect(self.hints_changed)
        self.view_stack.addWidget(page)
        self.view_stack.setCurrentWidget(page)
        page.focus_controller()
        self.hints_changed.emit()

    def _close_subpage(self, select_row=""):
        """Return from the subpage, rebuilding the current category; ``select_row`` reselects the row that opened it."""
        page = self.subpage
        self.subpage = None
        self.view_stack.setCurrentWidget(self.detail_page)
        self.view_stack.removeWidget(page)
        page.deleteLater()
        self.detail_page.setFocus(Qt.OtherFocusReason)
        self._rebuild_current_category()
        labels = [row.label.text() for row in self.rows]
        if select_row in labels:
            self.row_index = labels.index(select_row)
            self._set_pane("rows")
        self.hints_changed.emit()

    def focus_controller(self):
        """Give keyboard focus to the widget of the visible page."""
        widget = self.view_stack.currentWidget()
        if self.subpage and widget is self.subpage:
            self.subpage.focus_controller()
        elif widget is self.choice_page:
            self.choice_list.setFocus(Qt.OtherFocusReason)
        elif widget is self.text_page:
            self.text_edit.setFocus(Qt.OtherFocusReason)
        else:
            self.detail_page.setFocus(Qt.OtherFocusReason)

    def gamepad_hints(self):
        """Controller hints for the visible page or pane."""
        widget = self.view_stack.currentWidget()
        if self.subpage and widget is self.subpage:
            return self.subpage.gamepad_hints()
        if widget is self.choice_page:
            return hint(CHOICE_LIST)
        if widget is self.text_page:
            if self._keyboard_on:
                alternative = self.text_alt_button.text() if self._text_alt_apply else ""
                return self.text_keyboard.hints(self.text_confirm_button.text(), alternative)
            if self._text_alt_apply:
                return hint(TEXT_ENTRY_WITH_ALTERNATIVE, self.text_confirm_button.text(), self.text_alt_button.text())
            return hint(TEXT_ENTRY, self.text_confirm_button.text())
        return self._rows_hints() if self.pane == "rows" else self._categories_hints()

    def handle_gamepad_action(self, action):
        """Route a controller action to the subpage, overlay, category list or rows."""
        widget = self.view_stack.currentWidget()
        if self.subpage and widget is self.subpage:
            self.subpage.handle_gamepad_action(action)
            return
        if self._handle_special_action(widget, action):
            return
        # Choice page
        if widget is self.choice_page:
            if action in ("navigate_up", "navigate_down"):
                count = self.choice_list.count()
                if count:
                    delta = -1 if action == "navigate_up" else 1
                    self.choice_list.setCurrentRow((self.choice_list.currentRow() + delta) % count)
            elif action == "accept":
                self._choose_item(self.choice_list.currentItem())
            elif action == "back":
                self._close_overlay()
            return
        # Text page
        if widget is self.text_page:
            if self._keyboard_on and self.text_keyboard.handle_gamepad_action(action):
                return
            if action == ("menu" if self._keyboard_on else "accept"):
                self._confirm_text()
            elif action == ("view" if self._keyboard_on else "primary_action"):
                self._confirm_alt_text()
            elif action == "back":
                self._close_overlay()
            return
        # Category list and rows
        if action in ("previous_section", "next_section"):
            self._change_category(-1 if action == "previous_section" else 1)
        elif self.pane == "categories":
            if action == "navigate_up":
                self._change_category(-1)
            elif action == "navigate_down":
                self._change_category(1)
            elif action in ("navigate_right", "accept"):
                self._enter_rows()
            elif action == "back":
                self._leave_panel()
        else:
            if action == "navigate_up":
                self._move_row(-1)
            elif action == "navigate_down":
                self._move_row(1)
            elif action in ("navigate_left", "back"):
                self._set_pane("categories")
            elif action == "accept":
                self._activate_row()

    def _detail_key_press(self, event):
        """Map keyboard keys on the detail page to controller actions."""
        actions = {
            Qt.Key_Up: "navigate_up", Qt.Key_Down: "navigate_down", Qt.Key_Left: "navigate_left", Qt.Key_Right: "navigate_right",
            Qt.Key_Return: "accept", Qt.Key_Enter: "accept", Qt.Key_Space: "accept", Qt.Key_Escape: "back", Qt.Key_Backspace: "back",
            Qt.Key_PageUp: "previous_section", Qt.Key_PageDown: "next_section",
        }
        action = actions.get(event.key())
        if action:
            self.handle_gamepad_action(action)
        else:
            QWidget.keyPressEvent(self.detail_page, event)

    def _text_key_press(self, event):
        """Handle Escape and Ctrl+Enter on the text page."""
        if event.key() == Qt.Key_Escape:
            self._close_overlay()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter) and event.modifiers() & Qt.ControlModifier and self._text_alt_apply:
            self._confirm_alt_text()
        else:
            QWidget.keyPressEvent(self.text_page, event)

    # ----- overlays -----

    def _show_choice(self, title, options, current_value, apply_callback):
        """``options`` holds (label, value) pairs, or (label, value, image path) to show a small cover; "" keeps the space empty."""
        self.choice_title.setText(title)
        self.choice_list.clear()
        with_images = any(len(option) > 2 for option in options)
        self.choice_list.setIconSize(QSize(px(72), px(80)) if with_images else QSize(px(16), px(16)))
        selected_row = 0
        for row, (label, value, *image) in enumerate(options):
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, value)
            if image:
                item.setIcon(self._cover_icon(image[0]))
            item.setSizeHint(QSize(0, 96 if with_images else 60))
            self.choice_list.addItem(item)
            if value == current_value:
                selected_row = row
        if self.choice_list.count():
            self.choice_list.setCurrentRow(selected_row)
        self._choice_apply = apply_callback
        self.view_stack.setCurrentWidget(self.choice_page)
        self.choice_list.setFocus(Qt.OtherFocusReason)
        self.hints_changed.emit()

    @staticmethod
    def _cover_icon(path):
        """A 56x80 cover thumbnail with a gap before the label, or an empty slot so labels stay aligned."""
        pixmap = QPixmap(72, 80)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.fillRect(0, 0, 56, 80, QColor("#2a2730"))
        cover = QPixmap(path) if path else QPixmap()
        if not cover.isNull():
            cover = cover.scaled(56, 80, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            painter.setClipRect(0, 0, 56, 80)
            painter.drawPixmap((56 - cover.width()) // 2, (80 - cover.height()) // 2, cover)
        painter.end()
        icon = QIcon()
        # Same pixmap when selected, so Qt does not tint the cover.
        icon.addPixmap(pixmap, QIcon.Normal)
        icon.addPixmap(pixmap, QIcon.Selected)
        return icon

    def _choose_item(self, item):
        """Close the choice page and apply the picked value."""
        if item is None:
            return
        callback = self._choice_apply
        self._close_overlay()
        if callback:
            callback(item.data(Qt.UserRole))

    def _edit_text(self, title, value, apply_callback, numeric=False, return_page=None, secret=False, confirm_label="", keep_open=False,
                   alt_label="", alt_apply=None):
        """
        ``keep_open`` leaves the page up after confirming, for callbacks that load something and then show their own page.
        ``alt_label`` / ``alt_apply`` add a third button, pressed with X or Ctrl+Enter, that confirms and closes.
        """
        self.text_title.setText(title)
        self._keep_text_open = keep_open
        self._text_alt_apply = alt_apply
        self.text_alt_button.setText(alt_label)
        self.text_alt_button.setVisible(alt_apply is not None)
        self.text_confirm_button.setText(confirm_label or self.tr("Save"))
        self.text_edit.setValidator(QIntValidator(0, 10000, self.text_edit) if numeric else None)
        self.text_edit.setEchoMode(QLineEdit.PasswordEchoOnEdit if secret else QLineEdit.Normal)
        self.text_edit.setText(value)
        self.text_edit.selectAll()
        self._keyboard_on = keyboard_enabled()
        self.text_keyboard.setVisible(self._keyboard_on)
        self.text_note.setVisible(not self._keyboard_on)
        if self._keyboard_on:
            self.text_keyboard.attach(self.text_edit, numeric, self.text_confirm_button.text())
        self._text_apply = apply_callback
        self._return_page = return_page
        self.view_stack.setCurrentWidget(self.text_page)
        self.text_edit.setFocus(Qt.OtherFocusReason)
        self.hints_changed.emit()

    def _confirm_text(self):
        """Apply the entered text, closing the page unless it should stay open."""
        callback = self._text_apply
        value = self.text_edit.text().strip()
        if not self._keep_text_open:
            self._close_overlay()
        if callback:
            callback(value)

    def _confirm_alt_text(self):
        """Close the text page and apply the text with the third button's callback."""
        callback = self._text_alt_apply
        if callback is None or not self.text_alt_button.isEnabled():
            return
        value = self.text_edit.text().strip()
        self._close_overlay()
        callback(value)

    def _close_overlay(self):
        """Close the choice or text page and return to the previous page."""
        self._choice_apply = None
        self._text_apply = None
        self._text_alt_apply = None
        self._keep_text_open = False
        self.view_stack.setCurrentWidget(self._return_page or self.detail_page)
        self._return_page = None
        self.focus_controller()
        self._refresh_rows()
        self.hints_changed.emit()

    def _choose_path(self, title, current, apply_callback, dialog_title, folder=False, name_filter=""):
        """Offer browse / edit as text / clear for a path; browsing opens the controller file browser."""
        def chosen(value):
            if value == "browse":
                if folder:
                    path = file_browser.get_existing_directory(self, dialog_title, current)
                else:
                    path = file_browser.get_open_file_name(self, dialog_title, current, name_filter)
                if path:
                    apply_callback(path)
            elif value == "edit":
                self._edit_text(title, current, apply_callback)
            elif value == "clear":
                apply_callback("")
        browse_label = self.tr("Browse folders…") if folder else self.tr("Browse files…")
        options = [(browse_label, "browse"), (self.tr("Edit as text"), "edit"), (self.tr("Clear"), "clear")]
        self._show_choice(title, options, "browse", chosen)

    def _choose_combo(self, title, combo, on_changed=None):
        """Offer the items of a combo box as a choice list."""
        options = [(combo.itemText(index), index) for index in range(combo.count())]

        def chosen(index):
            combo.setCurrentIndex(index)
            if on_changed:
                on_changed()
            self._refresh_rows()
        self._show_choice(title, options, combo.currentIndex(), chosen)

class SettingsRow(QFrame):
    """
    One full-width controller row: label on the left, value or switch on the right, optional help text below.
    Kinds: toggle, action (chevron), choice, text, path and info (read-only value). ``enabled`` may be a callable.
    ``sub`` indents the row under the one above it, for helpers that belong to that setting.
    ``wrap`` puts the value on its own lines under the label instead of eliding it, for paths that must stay readable.
    """
    clicked = Signal(object)

    def __init__(self, kind, label, getter=None, callback=None, description="", danger=False, enabled=True, sub=False, wrap=False, parent=None):
        """Build the label, value, switch or chevron and optional help text."""
        super().__init__(parent)
        self.kind = kind
        self.wrap = wrap
        self.label_source = label
        self.getter = getter
        self.callback = callback
        self.enabled_source = enabled
        self.setObjectName("gamepadRow")
        self.setProperty("subRow", sub)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(px(20), px(12), px(20), px(12))
        outer.setSpacing(px(6))
        # Label, value and indicator line
        line = QHBoxLayout()
        line.setSpacing(px(16))
        self.label = QLabel()
        self.label.setObjectName("gamepadRowLabel")
        self.label.setProperty("danger", danger)
        self.value = QLabel()
        self.value.setObjectName("gamepadRowValue")
        self.value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.toggle = ToggleIndicator() if kind == "toggle" else None
        if sub:
            branch = QLabel("↳")
            branch.setObjectName("gamepadRowBranch")
            line.addWidget(branch, 0)
            line.setSpacing(px(10))
        line.addWidget(self.label, 0)
        if wrap:
            self.value.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            self.value.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            self.value.setWordWrap(True)
            line.addStretch(1)
        else:
            line.addWidget(self.value, 1)
        if self.toggle:
            line.addWidget(self.toggle)
        if kind == "action":
            line.addWidget(ChevronIndicator())
        outer.addLayout(line)
        # Wrapped value on its own line
        if wrap:
            outer.addWidget(self.value)
            policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
            policy.setHeightForWidth(True)
            self.setSizePolicy(policy)
        # Help text
        if description:
            help_label = QLabel(description)
            help_label.setObjectName("gamepadRowHelp")
            help_label.setWordWrap(True)
            outer.addWidget(help_label)
        self.refresh()

    def refresh(self):
        """Update the enabled state, label and value from their sources."""
        self.setEnabled(bool(self.enabled_source()) if callable(self.enabled_source) else bool(self.enabled_source))
        self.label.setText(self.label_source() if callable(self.label_source) else self.label_source)
        value = self.getter() if self.getter else None
        if self.kind == "toggle":
            self.toggle.set_checked(bool(value))
            self.value.setText("")
        elif self.kind == "action" and not value:
            self.value.setText("")
        else:
            text = str(value) if value not in (None, "") else self.tr("Not set")
            if self.wrap:
                # A zero-width space after each slash lets long paths break between folders.
                self.value.setText(text.replace("/", "/\u200b"))
            else:
                self.value.setText(self.value.fontMetrics().elidedText(text, Qt.ElideMiddle, max(80, self.value.width())))
            self.value.setToolTip(str(value or ""))

    def flash_success(self, duration_ms=2000):
        """Show the label in green for a moment to confirm the row's action finished."""
        self._set_label_success(True)
        QTimer.singleShot(duration_ms, self, lambda: self._set_label_success(False))

    def _set_label_success(self, success):
        self.label.setProperty("success", success)
        self.label.style().unpolish(self.label)
        self.label.style().polish(self.label)

    def set_selected(self, selected):
        """Show or hide the controller selection frame."""
        if self.property("controllerSelected") != selected:
            self.setProperty("controllerSelected", selected)
            self.style().unpolish(self)
            self.style().polish(self)

    def resizeEvent(self, event):
        """Re-elide the value when the row width changes."""
        super().resizeEvent(event)
        if self.kind != "toggle":
            self.refresh()

    def mouseReleaseEvent(self, event):
        """Emit clicked when the row is clicked with the mouse."""
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self)
        super().mouseReleaseEvent(event)

class ToggleIndicator(QWidget):
    """Small painted on/off pill shown at the right of a toggle row."""

    def __init__(self, parent=None):
        """Create a fixed-size pill that ignores mouse events."""
        super().__init__(parent)
        self.checked = False
        self.setFixedSize(px(56), px(30))
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def set_checked(self, checked):
        """Set the on/off state and repaint."""
        self.checked = checked
        self.update()

    def paintEvent(self, event):
        """Paint the track and knob for the current state."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        track = QRectF(1, 3, self.width() - 2, self.height() - 6)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#bd8cff") if self.checked else QColor("#4a4650"))
        painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        knob = track.height() - 6
        x = track.right() - knob - 3 if self.checked else track.left() + 3
        painter.setBrush(QColor("white") if self.isEnabled() else QColor("#8a8590"))
        painter.drawEllipse(QRectF(x, track.top() + 3, knob, knob))

class ChevronIndicator(QWidget):
    """Painted right-pointing chevron marking rows that open or run something."""

    def __init__(self, parent=None):
        """Create a fixed-size chevron that ignores mouse events."""
        super().__init__(parent)
        self.setFixedSize(px(22), px(30))
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        """Paint the chevron, dimmed when disabled."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor("#c9a4ff") if self.isEnabled() else QColor("#6f6a75"), 3.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline([QPointF(6, 6), QPointF(16, 15), QPointF(6, 24)])

def choice_header(title_label, close_callback):
    """Title row of a full-page choice list, with the round back arrow the other gamepad pages use to leave it."""
    header = QHBoxLayout()
    header.setSpacing(px(18))
    back = QPushButton("←")
    back.setObjectName("gamepadBackButton")
    back.setFocusPolicy(Qt.NoFocus)
    back.clicked.connect(close_callback)
    header.addWidget(back, 0, Qt.AlignVCenter)
    header.addWidget(title_label, 1)
    return header
