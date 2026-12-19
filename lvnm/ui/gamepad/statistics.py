from datetime import datetime, timedelta
from PySide6.QtCharts import QBarCategoryAxis, QBarSeries, QBarSet, QChart, QChartView, QValueAxis
from PySide6.QtCore import QMargins, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget
from game_process_manager import GameProcessManager
from timetracker.log_manager import LogManager
from ui.gamepad.hints import hint, CHOICE_LIST, LOG_ENTRIES_DAYS, LOG_ENTRIES_ROWS, STATISTICS_GAMES, STATISTICS_TIMEFRAMES
from ui.gamepad.prefixes import PrefixListItem
from ui.gamepad.scaling import px
from ui.gamepad.scroll_hint import ScrollHint
from ui.gamepad.settings_panel import GamepadSettingsPanel, choice_header
from ui.tracking_entries_tab import TrackingEntriesTab, build_tracking_session, validate_tracking_row

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

def app_entries(log_manager):
    """(label, app) for every tracked app, most recently played first, like the desktop Log files list."""
    tracked = set(log_manager.get_all_tracked_apps())
    entries = []
    seen = set()
    for label in log_manager.get_apps_sorted_by_latest():
        app = log_manager._extract_process(label)
        if app in tracked and app not in seen:
            entries.append((label, app))
            seen.add(app)
    entries += [(app, app) for app in sorted(tracked - seen, key=str.casefold)]
    return entries

def hours_text(seconds):
    """Format seconds as hours and minutes."""
    return f"{int(seconds // 3600)}h {int(seconds % 3600 // 60)}m"

class GamepadStatistics(QWidget):
    """Controller version of Statistics: Game Summary and Log"""
    chrome_changed = Signal()
    nav_focus_requested = Signal()
    TIMEFRAMES = (("Today", "Today"), ("Last 7 Days", "Last 7 Days"), ("Last 30 Days", "Last 30 Days"), ("Current Year", "Current Year"),
                  ("All Time", "All Time"))
    MAX_DAYS = 30

    def __init__(self, parent=None):
        """Build the header, the Game, Summary and Log entries views and the choice page."""
        super().__init__(parent)
        self.setObjectName("gamepadStatistics")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.log_manager = LogManager()
        self.entries = []
        self.app = None
        self.new_app = None
        self.timeframe_index = 1
        self.view_index = 0
        self._choice_apply = None
        self._log_dirty = True

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # Main page and choice page
        self.page_stack = QStackedWidget()
        outer.addWidget(self.page_stack)
        main = QWidget()
        root = QVBoxLayout(main)
        root.setContentsMargins(px(28), px(32), px(28), px(10))
        root.setSpacing(px(14))
        # Header and divider
        root.addLayout(self._build_header())
        divider = QFrame()
        divider.setObjectName("gamepadDivider")
        divider.setFixedHeight(px(1))
        root.addWidget(divider)
        # Game, Summary and Log entries views
        self.view_stack = QStackedWidget()
        self.view_stack.addWidget(self._build_game_view())
        self.view_stack.addWidget(self._build_summary_view())
        self.log_panel = LogEntriesPanel(self)
        self.log_panel.hints_changed.connect(self.chrome_changed)
        self.view_stack.addWidget(self.log_panel)
        root.addWidget(self.view_stack, 1)
        self.page_stack.addWidget(main)
        self.page_stack.addWidget(self._build_choice_page())
        self.refresh_data()
        self._show_view(0)

    # Construction
    def _build_header(self):
        """Build the title with the view switch between its trigger tags."""
        row = QHBoxLayout()
        row.setSpacing(0)
        title = QLabel(self.tr("Statistics"))
        title.setObjectName("gamepadDetailTitle")
        row.addWidget(title, 0, Qt.AlignVCenter)
        row.addSpacing(px(64))
        row.addWidget(self._trigger_tag("L2"), 0, Qt.AlignVCenter)
        # View switch between its trigger tags
        segment = QFrame()
        segment.setObjectName("gamepadSegment")
        segment_layout = QHBoxLayout(segment)
        segment_layout.setContentsMargins(px(4), px(4), px(4), px(4))
        segment_layout.setSpacing(0)
        self.view_labels = []
        for index, text in enumerate((self.tr("Game"), self.tr("Summary"), self.tr("Log entries"))):
            label = QLabel(text)
            label.setObjectName("gamepadSegmentItem")
            label.setAlignment(Qt.AlignCenter)
            label.setCursor(Qt.PointingHandCursor)
            label.mouseReleaseEvent = lambda _event, target=index: self._show_view(target)
            segment_layout.addWidget(label)
            self.view_labels.append(label)
        row.addWidget(segment, 0, Qt.AlignVCenter)
        row.addWidget(self._trigger_tag("R2"), 0, Qt.AlignVCenter)
        row.addStretch()
        return row

    def _trigger_tag(self, text):
        """Small tag showing a trigger button name."""
        tag = QLabel(text)
        tag.setObjectName("gamepadTriggerTag")
        return tag

    def _build_game_view(self):
        """Build the game selector, stat cards and daily playtime chart."""
        view = QWidget()
        layout = QVBoxLayout(view)
        layout.setContentsMargins(px(8), px(6), px(8), 0)
        layout.setSpacing(px(14))
        # Game selector
        self.game_selector = SelectorBar(self.tr("Game"))
        self.game_selector.mouseReleaseEvent = lambda _event: self._choose_app()
        layout.addWidget(self.game_selector)
        # Stat cards
        cards = QHBoxLayout()
        cards.setSpacing(px(14))
        self.total_card = StatCard(self.tr("Total playtime"))
        self.days_card = StatCard(self.tr("Days played"))
        self.last_card = StatCard(self.tr("Last played"))
        for card in (self.total_card, self.days_card, self.last_card):
            cards.addWidget(card, 1)
        layout.addLayout(cards)
        # Daily playtime chart
        self.game_chart_caption = QLabel()
        self.game_chart_caption.setObjectName("gamepadDetailSubtitle")
        layout.addWidget(self.game_chart_caption)
        self.game_chart = BarChart("#b48cff")
        layout.addWidget(self.game_chart, 1)
        return view

    def _build_summary_view(self):
        """Build the timeframe selector, stat cards and top games ranking."""
        view = QWidget()
        layout = QVBoxLayout(view)
        layout.setContentsMargins(px(8), px(6), px(8), 0)
        layout.setSpacing(px(14))
        # Timeframe selector
        self.timeframe_selector = SelectorBar(self.tr("Timeframe"))
        self.timeframe_selector.mouseReleaseEvent = lambda _event: self._choose_timeframe()
        layout.addWidget(self.timeframe_selector)
        # Stat cards
        cards = QHBoxLayout()
        cards.setSpacing(px(14))
        self.period_card = StatCard(self.tr("Total time in period"))
        self.games_card = StatCard(self.tr("Games played"))
        self.top_card = StatCard(self.tr("Most played"))
        for card in (self.period_card, self.games_card, self.top_card):
            cards.addWidget(card, 1)
        layout.addLayout(cards)
        # Top games ranking
        caption = QLabel(self.tr("Top 15 games in the period"))
        caption.setObjectName("gamepadDetailSubtitle")
        layout.addWidget(caption)
        self.summary_chart = RankingBars("#7fc8ff")
        layout.addWidget(self.summary_chart, 1)
        return view

    def _build_choice_page(self):
        """Build the list used to pick a game or timeframe."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(px(80), px(40), px(80), px(20))
        layout.setSpacing(px(16))
        self.choice_title = QLabel()
        self.choice_title.setObjectName("gamepadDetailTitle")
        layout.addLayout(choice_header(self.choice_title, self._close_choice))
        self.choice_list = QListWidget()
        self.choice_list.setObjectName("gamepadChoiceList")
        self.choice_list.itemActivated.connect(self._choose_item)
        layout.addWidget(self.choice_list, 1)
        ScrollHint(self.choice_list, "up")
        ScrollHint(self.choice_list, "down")
        return page

    # Shared state
    def app_label(self):
        """Log label of the selected game."""
        return next((label for label, app in self.entries if app == self.app), self.app or "")

    def set_app(self, app):
        """Select a game and reload the views that depend on it."""
        self.app = app or (self.entries[0][1] if self.entries else None)
        self.log_panel._reset_draft()
        self._update_game_view()
        self.log_panel.reload("game")
        self.chrome_changed.emit()

    def data_changed(self):
        """Refresh the game list and charts"""
        self.entries = app_entries(self.log_manager)
        if all(app != self.app for _label, app in self.entries) and self.app != self.new_app:
            self.app = self.entries[0][1] if self.entries else None
        self._update_game_view()
        self._update_summary()

    def refresh_data(self):
        """Reload the tracked games, both charts and the log entries."""
        self.entries = app_entries(self.log_manager)
        if not any(app == self.app for _label, app in self.entries):
            self.app = self.entries[0][1] if self.entries else None
        self._update_game_view()
        self._update_summary()
        self.log_panel.reload()

    # Views
    def change_view(self, delta):
        """Switch to the previous or next view, wrapping around."""
        self._show_view((self.view_index + delta) % self.view_stack.count())

    def _show_view(self, index):
        """Show a view, highlight its switch label and move focus to it."""
        self.view_index = index
        self.view_stack.setCurrentIndex(index)
        for position, label in enumerate(self.view_labels):
            label.setProperty("on", position == index)
            label.style().unpolish(label)
            label.style().polish(label)
        if index == 2:
            self.log_panel.focus_controller()
        else:
            self.setFocus(Qt.OtherFocusReason)
        self.chrome_changed.emit()

    def _update_game_view(self):
        """Update the game cards and daily playtime chart."""
        label = self.app_label()
        self.game_selector.set_value(label or self.tr("No tracked games yet"))
        total_seconds, daily = self.log_manager.get_stats_for_app(label) if self.app else (0, {})
        self.total_card.value.setText(hours_text(total_seconds))
        self.days_card.value.setText(str(len(daily)))
        self.last_card.value.setText(max(daily).strftime("%Y-%m-%d") if daily else "–")
        dates = sorted(daily)
        shown = dates[-self.MAX_DAYS:]
        caption = self.tr("Hours per day played")
        if shown:
            # Bars are labelled with the day of the month so they stay readable; the caption gives the range.
            caption += f"  ·  {shown[0]:%Y-%m-%d} – {shown[-1]:%Y-%m-%d}"
        if len(dates) > self.MAX_DAYS:
            caption += self.tr("  ·  last {0} of {1} days played").format(self.MAX_DAYS, len(dates))
        self.game_chart_caption.setText(caption)
        # Category labels must be unique
        labels = []
        for date in shown:
            label = str(date.day)
            while label in labels:
                label += "\u200b"
            labels.append(label)
        self.game_chart.set_data(labels, [daily[date] for date in shown], self.tr("No data available"))

    def _update_summary(self):
        """Update the summary cards and ranking for the timeframe."""
        text, timeframe = self.TIMEFRAMES[self.timeframe_index]
        self.timeframe_selector.set_value(self.tr(text))
        data = self.log_manager.get_global_summary(timeframe)
        self.period_card.value.setText(hours_text(sum(item[1] for item in data)))
        self.games_card.value.setText(str(len(data)))
        top = data[0] if data else None
        self.top_card.value.setText(self._short_title(top[2], top[0], 22) if top else "–")
        labels, hours = [], []
        for app, seconds, title in data[:15]:
            labels.append(self._short_title(title, app, 60))
            hours.append(seconds / 3600)
        self.summary_chart.set_data(labels, hours, self.tr("No data available"))

    @staticmethod
    def _short_title(title, app, limit):
        """Window title without its suffix, cut to the limit."""
        clean = (title.split(" — ")[0] if " — " in title else title) or app
        return clean if len(clean) <= limit else clean[:limit - 1] + "…"

    def _step_app(self, delta):
        """Select the previous or next tracked game."""
        if not self.entries:
            return
        apps = [app for _label, app in self.entries]
        index = apps.index(self.app) if self.app in apps else 0
        self.set_app(apps[(index + delta) % len(apps)])

    def _step_timeframe(self, delta):
        """Select the previous or next timeframe."""
        self.timeframe_index = (self.timeframe_index + delta) % len(self.TIMEFRAMES)
        self._update_summary()

    # Choice overlay

    def _show_choice(self, title, options, current, apply_callback):
        """Show the choice page with options, selecting the current value."""
        self.choice_title.setText(title)
        self.choice_list.clear()
        for row, (label, value) in enumerate(options):
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, value)
            item.setSizeHint(QSize(0, px(60)))
            self.choice_list.addItem(item)
            if value == current:
                self.choice_list.setCurrentRow(row)
        if self.choice_list.currentRow() < 0 and self.choice_list.count():
            self.choice_list.setCurrentRow(0)
        self._choice_apply = apply_callback
        self.page_stack.setCurrentIndex(1)
        self.choice_list.setFocus(Qt.OtherFocusReason)
        self.chrome_changed.emit()

    def _close_choice(self):
        """Return from the choice page to the current view."""
        self._choice_apply = None
        self.page_stack.setCurrentIndex(0)
        self._show_view(self.view_index)

    def _choose_item(self, item):
        """Close the choice page and apply the picked value."""
        callback = self._choice_apply
        self._close_choice()
        if callback and item is not None:
            callback(item.data(Qt.UserRole))

    def _choose_app(self):
        """Pick a game from the tracked games."""
        if self.entries:
            self._show_choice(self.tr("Game"), list(self.entries), self.app, self.set_app)

    def _choose_timeframe(self):
        """Pick a timeframe for the summary."""
        options = [(self.tr(text), index) for index, (text, _value) in enumerate(self.TIMEFRAMES)]

        def chosen(index):
            self.timeframe_index = index
            self._update_summary()
        self._show_choice(self.tr("Timeframe"), options, self.timeframe_index, chosen)

    # Shell integration

    def focus_controller(self):
        """Give focus to the choice list, the log entries or the page."""
        if self.page_stack.currentIndex() == 1:
            self.choice_list.setFocus(Qt.OtherFocusReason)
        elif self.view_index == 2:
            self.log_panel.focus_controller()
        else:
            self.setFocus(Qt.OtherFocusReason)

    def refresh_active_tab(self):
        """Reload the data when the page is shown and nothing is being edited."""
        if self.page_stack.currentIndex() == 0 and self.log_panel.view_stack.currentWidget() is self.log_panel.detail_page:
            self.refresh_data()

    def gamepad_hints(self):
        """Controller hints for the choice page or the current view."""
        if self.page_stack.currentIndex() == 1:
            return hint(CHOICE_LIST)
        if self.view_index == 2:
            return self.log_panel.gamepad_hints()
        if self.view_index == 0:
            return hint(STATISTICS_GAMES)
        return hint(STATISTICS_TIMEFRAMES)

    def handle_gamepad_action(self, action):
        """Route a controller action to the choice page, log entries or selectors."""
        # Choice page
        if self.page_stack.currentIndex() == 1:
            if action in ("navigate_up", "navigate_down") and self.choice_list.count():
                delta = -1 if action == "navigate_up" else 1
                self.choice_list.setCurrentRow((self.choice_list.currentRow() + delta) % self.choice_list.count())
            elif action == "accept":
                self._choose_item(self.choice_list.currentItem())
            elif action == "back":
                self._close_choice()
            return
        if self.view_index == 2:
            self.log_panel.handle_gamepad_action(action)
            return
        # Game and Summary views
        if action in ("previous_section", "next_section"):
            self.change_view(-1 if action == "previous_section" else 1)
        elif action in ("navigate_left", "navigate_right"):
            delta = -1 if action == "navigate_left" else 1
            if self.view_index == 0:
                self._step_app(delta)
            else:
                self._step_timeframe(delta)
        elif action == "accept":
            if self.view_index == 0:
                self._choose_app()
            else:
                self._choose_timeframe()
        elif action in ("back", "navigate_up"):
            self.nav_focus_requested.emit()

    def keyPressEvent(self, event):
        """Map keyboard keys to controller actions."""
        actions = {
            Qt.Key_Up: "navigate_up", Qt.Key_Down: "navigate_down", Qt.Key_Left: "navigate_left", Qt.Key_Right: "navigate_right",
            Qt.Key_Return: "accept", Qt.Key_Enter: "accept", Qt.Key_Space: "accept", Qt.Key_Escape: "back", Qt.Key_Backspace: "back",
            Qt.Key_PageUp: "previous_section", Qt.Key_PageDown: "next_section"
        }
        action = actions.get(event.key())
        if action:
            self.handle_gamepad_action(action)
        else:
            super().keyPressEvent(event)

class LogEntriesPanel(GamepadSettingsPanel):
    """Log entries view: the selected game's tracking sessions grouped by day, editable while no game runs."""
    CATEGORY_ITEM_HEIGHT = 68
    FIELDS = (("Timestamp_Start", "Start"), ("Timestamp_End", "End"), ("Duration", "Duration"), ("ActiveTime", "Active time"),
              ("Title", "Title"), ("Status", "Status"), ("Tags", "Tags"))

    def __init__(self, owner, parent=None):
        """Follow running games and drop the panel header the Statistics page already shows."""
        self.owner = owner
        super().__init__("gamepadLogEntries", parent)
        self.log_manager = owner.log_manager
        self.process_manager = GameProcessManager.get_instance()
        self.process_manager.game_started.connect(self._running_changed)
        self.process_manager.game_stopped.connect(self._running_changed)
        self.sessions = []
        self.draft = {}
        self._reset_draft()
        # The Statistics page already has the header and divider; drop the panel's own spacing and divider.
        root = self.detail_page.layout()
        root.setContentsMargins(0, px(6), 0, 0)
        root.itemAt(0).widget().hide()

    # data
    def _running(self):
        """Whether any game is running."""
        return bool(self.process_manager.active_runners)

    def _editable(self):
        """Entries can only change while no game is running."""
        return not self._running()

    def _running_changed(self, _name=None):
        """Rebuild the rows when a game starts or stops, keeping the selected row."""
        if self.view_stack.currentWidget() is self.detail_page and self.categories:
            row_index = self.row_index
            self._rebuild_current_category()
            self.row_index = min(row_index, max(0, len(self.rows) - 1))
            self._update_selection()

    def _reset_draft(self):
        """Fill the new entry form with the last hour."""
        now = datetime.now().replace(microsecond=0)
        self.draft = {"start": (now - timedelta(hours=1)).strftime(TIME_FORMAT), "end": now.strftime(TIME_FORMAT), "active": "1:00:00",
                      "title": self._default_title(), "tags": ""}

    def _default_title(self):
        """Default title for a new entry, from the game's log label."""
        label = self.owner.app_label()
        app = self.owner.app or ""
        return label.rsplit(" - ", 1)[0] if " - " in label and label != app else app

    def reload(self, select_key=None, row_index=None):
        """Re-read the log of the selected game and rebuild the day categories."""
        app = self.owner.app
        try:
            self.sessions = self.log_manager.get_sessions(app) if app else []
        except RuntimeError as error:
            self.sessions = []
            self._message(str(error))
        position = max(0, self.category_list.currentRow())
        current = self.categories[position][0] if self.categories else ""
        keys = [key for key, _title, _builder in self._category_definitions()]
        # A day whose last entry was deleted disappears: stay at the same place in the list instead.
        target = select_key if select_key in keys else (current if current in keys else keys[min(position, len(keys) - 1)])
        self.categories = []
        self._rebuild_categories_to(target)
        if row_index is not None and self.rows:
            self.row_index = max(0, min(row_index, len(self.rows) - 1))
            self._set_pane("rows")

    def _rebuild_categories_to(self, key):
        """Rebuild the day list with two-line entries and select a key."""
        self.categories = self._category_definitions()
        self.category_list.blockSignals(True)
        self.category_list.clear()
        for category_key, title, _builder in self.categories:
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, px(self.CATEGORY_ITEM_HEIGHT)))
            self.category_list.addItem(item)
            self.category_list.setItemWidget(item, PrefixListItem(title, self._category_meta(category_key)))
        keys = [category_key for category_key, _title, _builder in self.categories]
        self.category_list.setCurrentRow(keys.index(key) if key in keys else 0)
        self.category_list.blockSignals(False)
        self._category_changed(self.category_list.currentRow())

    def _days(self):
        """Sessions grouped by day, newest first."""
        days = {}
        for row_index, row in sorted(enumerate(self.sessions), key=lambda entry: entry[1].get("Timestamp_Start") or "", reverse=True):
            day = (row.get("Timestamp_Start") or "").split(" ")[0] or self.tr("Unknown date")
            days.setdefault(day, []).append((row_index, row))
        return days

    def _category_meta(self, key):
        """Second line of a list entry: game, new entry help or day totals."""
        if key == "game":
            return self.owner.app_label() or self.tr("No game selected")
        if key == "new":
            return self.tr("Add a session by hand")
        entries = self._days().get(key[4:], [])
        total = sum(self.log_manager._duration_to_seconds(row.get("ActiveTime")) for _index, row in entries)
        count = self.tr("1 entry") if len(entries) == 1 else self.tr("{0} entries").format(len(entries))
        return self.tr("{0}  ·  {1} active").format(count, self.log_manager.format_duration(total))

    # Panel hooks
    def _category_definitions(self):
        """Game entry, new entry and one entry per day."""
        categories = [("game", self.tr("Game"), self._game_rows)]
        if self.owner.app:
            categories.append(("new", self.tr("＋ New entry"), self._new_rows))
        for day, entries in self._days().items():
            categories.append((f"day:{day}", day, lambda entries=entries: self._day_rows(entries)))
        return categories

    def _leave_panel(self):
        """Move focus to the section menu when B is pressed on the list."""
        self.owner.nav_focus_requested.emit()

    def _handle_special_action(self, widget, action):
        """Let L2/R2 switch the Statistics view."""
        if widget is self.detail_page and action in ("previous_section", "next_section"):
            self.owner.change_view(-1 if action == "previous_section" else 1)
            return True
        return False

    def _rows_hints(self):
        """Controller hints while the rows are active."""
        return hint(LOG_ENTRIES_ROWS)

    def _categories_hints(self):
        """Controller hints while the day list is active."""
        return hint(LOG_ENTRIES_DAYS)

    # Rows
    def _locked_note(self):
        """Note shown while a running game locks the entries."""
        return [self._note(self.tr("A game is running. Stop it to add, change or delete entries."))] if self._running() else []

    def _game_rows(self):
        """Game selector and log file rows."""
        rows = self._locked_note()
        rows += [
            self._row("choice", self.tr("Game"), lambda: self.owner.app_label() or self.tr("None"), self._choose_app,
                      description=self.tr("Log of the game whose sessions are listed here. Also used by the Game tab.")),
        ]
        # Log file rows once a game is selected
        if self.owner.app:
            log_file = self.log_manager.get_app_file(self.owner.app)
            rows += [
                self._row("info", self.tr("Log file"), lambda: log_file.name if log_file.is_file() else self.tr("Not created yet")),
                self._row("action", self.tr("Delete log file"), None, self._delete_log_file, danger=True,
                          enabled=lambda: self._editable() and log_file.is_file(),
                          description=self.tr("Deletes every entry of this game.")),
            ]
        return rows

    def _new_rows(self):
        """Fields of a new entry plus its save row."""
        rows = self._locked_note()
        rows.append(self.tr("New entry for {0}").format(self._default_title()))
        for key, label in (("start", self.tr("Start")), ("end", self.tr("End")), ("active", self.tr("Active time")), ("title", self.tr("Title")),
                           ("tags", self.tr("Tags"))):
            rows.append(self._row("text", label, lambda key=key: self.draft[key], lambda key=key, label=label: self._edit_draft(key, label),
                                  enabled=self._editable))
        rows.append(self._note(self.tr("Times use YYYY-MM-DD HH:MM:SS and active time H:MM:SS.")))
        save = self._row("action", self.tr("Save"), None, self._save_new, enabled=self._editable)
        save.label.setProperty("save", True)
        rows.append(save)
        return rows

    def _day_rows(self, entries):
        """Every field of each session of a day, with delete rows."""
        rows = self._locked_note()
        # One header and a field row per session field
        for row_index, original in entries:
            start = (original.get("Timestamp_Start") or "").split(" ")[-1]
            end = (original.get("Timestamp_End") or "").split(" ")[-1]
            rows.append(f"{start} – {end}   ·   {original.get('Title') or original.get('App', '')}")
            for key, label in self.FIELDS:
                def edit(key=key, label=label, row_index=row_index, original=original):
                    self._edit_field(row_index, original, key, label)
                def value(key=key, original=original):
                    return original.get(key) or ""
                rows.append(self._row("text", self.tr(label), value, edit, enabled=self._editable, sub=True))
            def delete(row_index=row_index, original=original):
                self._delete_entry(row_index, original)
            rows.append(self._row("action", self.tr("Delete entry"), None, delete, danger=True, enabled=self._editable, sub=True))
        return rows

    # Editing

    def _message(self, text):
        """Show a message with an OK option."""
        self._show_choice(text, [(self.tr("OK"), None)], None, lambda _value: None)

    def _confirm(self, question, action):
        """Ask before running a destructive action."""
        def chosen(value):
            if value:
                action()
        self._show_choice(question, [(self.tr("Cancel"), False), (self.tr("Delete"), True)], False, chosen)

    def _edit_field(self, row_index, original, key, label):
        """Edit one field of a session and save it."""
        def apply(value):
            updated = {column: original.get(column) or "" for column in TrackingEntriesTab.COLUMNS}
            updated[key] = value
            if key in ("Timestamp_Start", "Timestamp_End"):
                self._sync_duration(updated)
            if updated == {column: original.get(column) or "" for column in updated}:
                return
            self._save_row(row_index, original, updated)
        self._edit_text(self.tr(label), original.get(key) or "", apply)

    def _sync_duration(self, row):
        """Keep Duration equal to End - Start after a time edit, and Active time within it."""
        try:
            seconds = int((datetime.strptime(row["Timestamp_End"], TIME_FORMAT) - datetime.strptime(row["Timestamp_Start"], TIME_FORMAT)).total_seconds())
        except ValueError:
            return
        if seconds < 0:
            return
        row["Duration"] = self.log_manager.format_duration(seconds)
        if self.log_manager._duration_to_seconds(row["ActiveTime"]) > seconds:
            row["ActiveTime"] = row["Duration"]

    def _save_row(self, row_index, original, updated):
        """Validate and save an edited session, then reload the day."""
        if self._running():
            return
        app = self.owner.app
        try:
            validate_tracking_row(self.log_manager, updated, app)
            self.log_manager.update_sessions(app, [(row_index, original, updated)])
        except (RuntimeError, ValueError) as error:
            self._message(self.tr("Not saved: {0}").format(error))
            return
        day = updated["Timestamp_Start"].split(" ")[0]
        self.reload(f"day:{day}", self.row_index)
        self.owner.data_changed()

    def _edit_draft(self, key, label):
        """Edit a field of the new entry."""
        def apply(value):
            self.draft[key] = value
            self._refresh_rows()
        self._edit_text(label, self.draft[key], apply)

    def _save_new(self):
        """Validate and save the new entry."""
        if self._running():
            return
        try:
            start = datetime.strptime(self.draft["start"], TIME_FORMAT)
            end = datetime.strptime(self.draft["end"], TIME_FORMAT)
        except ValueError:
            self._message(self.tr("Start and End must use YYYY-MM-DD HH:MM:SS."))
            return
        try:
            session = build_tracking_session(self.log_manager, self.owner.app, start, end, self.draft["active"], self.draft["title"], self.draft["tags"])
        except ValueError as error:
            self._message(str(error))
            return
        if self.log_manager.save_session(session) is None:
            self._message(self.tr("Could not save the tracking entry."))
            return
        self._reset_draft()
        self.owner.data_changed()
        self.reload(f"day:{start.strftime('%Y-%m-%d')}")

    def _delete_entry(self, row_index, original):
        """Delete a session after confirmation."""
        def delete():
            if self._running():
                return
            try:
                self.log_manager.delete_session(self.owner.app, row_index, original)
            except (RuntimeError, ValueError) as error:
                self._message(str(error))
                return
            self.reload(None, max(0, self.row_index - len(self.FIELDS) - 1))
            self.owner.data_changed()
        self._confirm(self.tr("Delete this tracking entry?"), delete)

    def _delete_log_file(self):
        """Delete the game's whole log file after confirmation."""
        app = self.owner.app

        def delete():
            if self._running():
                return
            try:
                self.log_manager.delete_log_file(app)
            except (RuntimeError, ValueError) as error:
                self._message(str(error))
                return
            self.owner.new_app = None
            self.owner.app = None
            self.owner.data_changed()
            self.owner.set_app(self.owner.app)
        self._confirm(self.tr("Delete the entire log file of {0} and all its entries?").format(app), delete)

    def _choose_app(self):
        """Pick a tracked game, or start a log for a new app name."""
        options = [(label, app) for label, app in self.owner.entries] + [(self.tr("New app…"), "\0new")]

        def chosen(value):
            if value == "\0new":
                self._edit_text(self.tr("New app name"), "", self._new_app)
            elif value:
                self.owner.set_app(value)
        self._show_choice(self.tr("Game"), options, self.owner.app, chosen)

    def _new_app(self, name):
        """Select a new app name to add entries for."""
        name = name.strip()
        if not name:
            return
        if any(character in name for character in ";\r\n"):
            self._message(self.tr("Enter an app name without semicolons or line breaks."))
            return
        self.owner.new_app = name
        self.owner.set_app(name)
        self.reload("new")

class SelectorBar(QFrame):
    """Controller values with arrows: ←/→ steps through the options, A opens the full list."""

    def __init__(self, caption, parent=None):
        """Build the caption, arrows and value labels."""
        super().__init__(parent)
        self.setObjectName("gamepadRow")
        self.setProperty("controllerSelected", True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(px(22), px(12), px(22), px(12))
        layout.setSpacing(px(16))
        caption_label = QLabel(caption)
        caption_label.setObjectName("gamepadRowLabel")
        layout.addWidget(caption_label)
        layout.addStretch()
        self.left = QLabel("‹")
        self.value = QLabel()
        self.right = QLabel("›")
        for label in (self.left, self.right):
            label.setObjectName("gamepadSelectorArrow")
        self.value.setObjectName("gamepadSelectorValue")
        self.value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.value.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.left)
        layout.addWidget(self.value, 4)
        layout.addWidget(self.right)
        self._text = ""

    def set_value(self, text):
        """Show a new value, elided to fit."""
        self._text = text
        self._elide()

    def resizeEvent(self, event):
        """Re-elide the value when the width changes."""
        super().resizeEvent(event)
        self._elide()

    def _elide(self):
        """Elide the value to the available width."""
        self.value.setText(self.value.fontMetrics().elidedText(self._text, Qt.ElideRight, max(60, self.value.width())))

class StatCard(QFrame):
    """Big number with a caption underneath."""

    def __init__(self, caption, parent=None):
        """Build the value and caption labels."""
        super().__init__(parent)
        self.setObjectName("gamepadStatCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(px(22), px(14), px(22), px(14))
        layout.setSpacing(px(2))
        self.value = QLabel("–")
        self.value.setObjectName("gamepadStatValue")
        caption_label = QLabel(caption)
        caption_label.setObjectName("gamepadStatCaption")
        layout.addWidget(self.value)
        layout.addWidget(caption_label)

class BarChart(QChartView):
    """Vertical bar chart styled for the gamepad UI."""
    TEXT = QColor("#cfc9d4")
    GRID = QColor("#2a2730")
    AXIS = QColor("#4a4650")

    def __init__(self, color, parent=None):
        """Create a transparent chart without legend."""
        self.chart_ = QChart()
        super().__init__(self.chart_, parent)
        self.color = QColor(color)
        self.setRenderHint(QPainter.Antialiasing)
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet("background: transparent; border: none;")
        self.chart_.setBackgroundVisible(False)
        self.chart_.setPlotAreaBackgroundVisible(False)
        self.chart_.legend().setVisible(False)
        self.chart_.setMargins(QMargins(px(6), px(6), px(6), px(6)))
        title_font = QFont()
        title_font.setPointSize(px(13))
        self.chart_.setTitleFont(title_font)
        self.chart_.setTitleBrush(self.TEXT)

    def _style_axis(self, axis):
        """Apply the gamepad colors and font to an axis."""
        axis.setLabelsBrush(self.TEXT)
        axis.setLinePen(self.AXIS)
        axis.setGridLinePen(self.GRID)
        font = QFont()
        font.setPointSize(px(11))
        axis.setLabelsFont(font)

    def set_data(self, categories, hours, empty_text):
        """Replace the bars with hours per category, or show the empty text."""
        chart = self.chart_
        chart.removeAllSeries()
        for axis in chart.axes():
            chart.removeAxis(axis)
        chart.setTitle("" if categories else empty_text)
        if not categories:
            return
        bar_set = QBarSet("")
        bar_set.setColor(self.color)
        bar_set.setBorderColor(self.color)
        for value in hours:
            bar_set.append(value)
        series = QBarSeries()
        series.append(bar_set)
        series.setBarWidth(0.6)
        chart.addSeries(series)
        category_axis = QBarCategoryAxis()
        category_axis.append(categories)
        value_axis = QValueAxis()
        value_axis.setRange(0, max(hours) * 1.15 or 1)
        value_axis.setLabelFormat("%.1fh")
        for axis in (category_axis, value_axis):
            self._style_axis(axis)
        chart.addAxis(category_axis, Qt.AlignBottom)
        chart.addAxis(value_axis, Qt.AlignLeft)
        series.attachAxis(category_axis)
        series.attachAxis(value_axis)

class RankingBars(QWidget):
    """Horizontal ranking bars painted by hand, one row per game."""
    TEXT = QColor("#e5e0e8")
    MUTED = QColor("#9d97a3")
    TRACK = QColor("#211f25")

    def __init__(self, color, parent=None):
        """Start empty with the given bar color."""
        super().__init__(parent)
        self.color = QColor(color)
        self.items = []
        self.empty_text = ""
        self.setMinimumHeight(px(120))

    def set_data(self, names, hours, empty_text):
        """``names`` and ``hours`` from the top entry down."""
        self.items = list(zip(names, hours))
        self.empty_text = empty_text
        self.update()

    def paintEvent(self, _event):
        """Paint each name, its bar and its hours, or the empty text."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(6, 4, -6, -4)
        if not self.items:
            painter.setPen(self.MUTED)
            font = QFont(self.font())
            font.setPixelSize(px(20))
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignCenter, self.empty_text)
            return
        pitch = min(54.0, rect.height() / len(self.items))
        bar_height = pitch * 0.62
        font = QFont(self.font())
        font.setPixelSize(max(11, min(19, round(pitch * 0.48))))
        painter.setFont(font)
        metrics = painter.fontMetrics()
        name_width = min(rect.width() * 0.32, max(metrics.horizontalAdvance(name) for name, _hours in self.items) + 4)
        value_width = metrics.horizontalAdvance("0000.0h") + 12
        bar_left = rect.left() + name_width + 16
        bar_space = max(10.0, rect.right() - value_width - bar_left)
        top_hours = max(hours for _name, hours in self.items) or 1
        for index, (name, hours) in enumerate(self.items):
            y = rect.top() + index * pitch
            text_rect = QRectF(rect.left(), y, name_width, pitch)
            painter.setPen(self.TEXT)
            painter.drawText(text_rect, Qt.AlignRight | Qt.AlignVCenter, metrics.elidedText(name, Qt.ElideRight, round(name_width)))
            bar_y = y + (pitch - bar_height) / 2
            painter.setPen(Qt.NoPen)
            painter.setBrush(self.TRACK)
            painter.drawRoundedRect(QRectF(bar_left, bar_y, bar_space, bar_height), 4, 4)
            painter.setBrush(self.color)
            width = max(3.0, bar_space * hours / top_hours)
            painter.drawRoundedRect(QRectF(bar_left, bar_y, width, bar_height), 4, 4)
            painter.setPen(self.MUTED)
            painter.drawText(QRectF(bar_left + width + 10, y, value_width, pitch), Qt.AlignLeft | Qt.AlignVCenter, f"{hours:.1f}h")
