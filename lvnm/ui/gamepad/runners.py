import logging
import re
import threading
from pathlib import Path
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget
from prefix_manager import PrefixManager
from runner_manager import RunnerManagerInterface
from system_utils import SystemUtils
from ui.gamepad import message_box
from ui.gamepad.hints import (
    hint, RUNNERS_DETAIL, RUNNERS_DOWNLOAD_ROW, RUNNERS_INSTALLED, RUNNERS_PAGER_NEWER, 
    RUNNERS_PAGER_OLDER, RUNNERS_RELEASES, RUNNERS_RELEASES_WITH_BUILDS
)
from ui.gamepad.scaling import px
from ui.gamepad.scroll_hint import ScrollHint
from ui.gamepad.settings_panel import SettingsRow

logger = logging.getLogger(__name__)

class GamepadRunners(QWidget):
    """
    Controller version of the Runners section: Wine/Proton switch on top, installed runners on the left and the
    selected runner's details and actions on the right, plus a full-page release picker for downloads.
    """
    chrome_changed = Signal()
    nav_focus_requested = Signal()
    # Carries the name of a prefix picked under "Used by", for the shell to open on the Prefixes page
    prefix_requested = Signal(str)
    releases_loaded = Signal(int, object)
    KINDS = ("wine", "proton")

    def __init__(self, parent=None):
        """Set up the list and download pages and load the Wine runners."""
        super().__init__(parent)
        self.setObjectName("gamepadRunners")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.kind = "wine"
        self.pane = "list"
        self.row_index = 0
        self.action_index = 0
        self.entries = []
        self.rows = []
        self.actions = []
        self._engines = {}
        self.release_page = 1
        self.releases = []
        self.release_rows = []
        self.release_index = 0
        self.build_index = 0
        self._fetch_token = 0
        self.releases_loaded.connect(self._on_releases_loaded)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.view_stack = QStackedWidget()
        outer.addWidget(self.view_stack)
        self.list_page = self._build_list_page()
        self.download_page = self._build_download_page()
        self.view_stack.addWidget(self.list_page)
        self.view_stack.addWidget(self.download_page)
        self._reload()

    # ----- construction -----

    def _build_list_page(self):
        """Build the title with the Wine/Proton switch, the runner list and the detail pane."""
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(px(28), px(32), px(28), px(10))
        root.setSpacing(px(14))

        # Title row: "Runners" with the Wine/Proton switch right next to it, sort order underneath.
        header = QVBoxLayout()
        header.setSpacing(px(2))
        title_row = QHBoxLayout()
        title_row.setSpacing(0)
        title = QLabel(self.tr("Runners"))
        title.setObjectName("gamepadDetailTitle")
        title_row.addWidget(title, 0, Qt.AlignVCenter)
        title_row.addSpacing(px(64))
        title_row.addWidget(self._trigger_tag("L2"), 0, Qt.AlignVCenter)
        # Wine/Proton switch between its trigger tags
        segment = QFrame()
        segment.setObjectName("gamepadSegment")
        segment_layout = QHBoxLayout(segment)
        segment_layout.setContentsMargins(px(4), px(4), px(4), px(4))
        segment_layout.setSpacing(0)
        self.kind_labels = {}
        for kind in self.KINDS:
            label = QLabel()
            label.setObjectName("gamepadSegmentItem")
            label.setAlignment(Qt.AlignCenter)
            label.setCursor(Qt.PointingHandCursor)
            label.mouseReleaseEvent = lambda _event, target=kind: self._set_kind(target)
            segment_layout.addWidget(label)
            self.kind_labels[kind] = label
        title_row.addWidget(segment, 0, Qt.AlignVCenter)
        title_row.addWidget(self._trigger_tag("R2"), 0, Qt.AlignVCenter)
        title_row.addStretch()
        header.addLayout(title_row)
        # Sort order
        self.sort_label = QLabel()
        self.sort_label.setObjectName("gamepadDetailSubtitle")
        header.addWidget(self.sort_label)
        root.addLayout(header)

        # Divider under the header
        divider = QFrame()
        divider.setObjectName("gamepadDivider")
        divider.setFixedHeight(px(1))
        root.addWidget(divider)

        # Runner list
        body = QHBoxLayout()
        body.setSpacing(0)
        self.rows_scroll, self.rows_layout = self._scroll_column("gamepadRowsScroll", (0, 4, 18, 16))
        body.addWidget(self.rows_scroll, 5)
        separator = QFrame()
        separator.setObjectName("gamepadDivider")
        separator.setFixedWidth(px(1))
        body.addWidget(separator)

        # Detail pane of the selected runner
        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(px(36), px(4), px(36), px(16))
        detail_layout.setSpacing(px(4))
        self.detail_title = QLabel()
        self.detail_title.setObjectName("gamepadRunnerTitle")
        self.detail_subtitle = QLabel()
        self.detail_subtitle.setObjectName("gamepadDetailSubtitle")
        self.detail_subtitle.setWordWrap(True)
        detail_layout.addWidget(self.detail_title)
        detail_layout.addWidget(self.detail_subtitle)
        detail_layout.addSpacing(px(14))
        # Info and action rows scroll when a runner is used by many prefixes
        self.detail_scroll, self.detail_rows_layout = self._scroll_column("gamepadRowsScroll", (0, 0, 0, 0))
        detail_layout.addWidget(self.detail_scroll, 1)
        body.addWidget(detail, 6)
        root.addLayout(body, 1)
        return page

    def _build_download_page(self):
        """Build the release picker with its status line and pager."""
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(px(80), px(30), px(80), px(14))
        root.setSpacing(px(6))
        # Title and subtitle
        self.download_title = QLabel()
        self.download_title.setObjectName("gamepadDetailTitle")
        root.addWidget(self.download_title)
        self.download_subtitle = QLabel()
        self.download_subtitle.setObjectName("gamepadDetailSubtitle")
        root.addWidget(self.download_subtitle)
        root.addSpacing(px(10))
        # Loading or error status
        self.download_status = QLabel()
        self.download_status.setObjectName("gamepadDetailSubtitle")
        self.download_status.setAlignment(Qt.AlignCenter)
        root.addWidget(self.download_status)
        # Release list
        self.release_scroll, self.release_layout = self._scroll_column("gamepadRowsScroll", (0, 0, 0, 0))
        root.addWidget(self.release_scroll, 1)
        # Pager
        pager = QHBoxLayout()
        self.newer_label = QLabel(hint(RUNNERS_PAGER_NEWER))
        self.page_label = QLabel()
        self.page_label.setAlignment(Qt.AlignCenter)
        self.older_label = QLabel(hint(RUNNERS_PAGER_OLDER))
        self.older_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        for label in (self.newer_label, self.page_label, self.older_label):
            label.setObjectName("gamepadRunnerCount")
            pager.addWidget(label, 1)
        root.addLayout(pager)
        return page

    def _scroll_column(self, object_name, margins):
        """Create a scroll area with a top aligned vertical layout and scroll hints."""
        scroll = QScrollArea()
        scroll.setObjectName(object_name)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setFocusPolicy(Qt.NoFocus)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("gamepadRowsContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(*margins)
        layout.setSpacing(0)
        layout.setAlignment(Qt.AlignTop)
        scroll.setWidget(content)
        ScrollHint(scroll, "up")
        ScrollHint(scroll, "down")
        return scroll, layout

    @staticmethod
    def _trigger_tag(text):
        """Small tag showing a trigger button name."""
        label = QLabel(text)
        label.setObjectName("gamepadTriggerTag")
        return label

    # ----- data -----

    def _engine(self, kind=None):
        """Hidden desktop RunnerSubTab for a runner kind, created on first use."""
        kind = kind or self.kind
        if kind not in self._engines:
            from runner_manager_kron4ek import RunnerManagerKron4ek
            from runner_manager_protonge import RunnerManagerProtonGE
            from ui.runner_tab import RunnerSubTab
            if kind == "wine":
                manager = RunnerManagerKron4ek()
                engine = RunnerSubTab(manager, manager.WINE_RUNNERS_PATH, "wine")
            else:
                manager = RunnerManagerProtonGE()
                engine = RunnerSubTab(manager, manager.PROTON_RUNNER_DIR, "proton")
            engine.setParent(self)
            engine.hide()
            self._engines[kind] = engine
        return self._engines[kind]

    def _load_entries(self, kind):
        """Installed runners of ``kind`` in the desktop tab's sort order, with the prefixes that use each one."""
        engine = self._engine(kind)
        engine.refresh_list()
        usage = {}
        for prefix_name, info in PrefixManager.get_prefix_json().items():
            if info.get("runner"):
                usage.setdefault(Path(info["runner"]).name, []).append(prefix_name)
        entries = []
        for index in range(engine.list_widget.count()):
            folder = engine.list_widget.item(index).text().split(" (")[0]
            entries.append({"folder": folder, "version": self._short_version(folder), "prefixes": usage.get(folder, [])})
        return entries

    @staticmethod
    def _short_version(folder):
        """Version shown in the list, e.g. 11.20 or 10-25; a trailing build date such as 20261015 is left out."""
        match = re.search(r"\d+(?:[._-]\d+)*", folder)
        if not match:
            return ""
        version = match.group()
        date = re.search(r"[._-]\d{6,}", version)
        return version[:date.start()] if date else version

    def _reload(self):
        """Reload the runners of the current kind and update the switch and sort label."""
        self.entries = self._load_entries(self.kind)
        for kind, label in self.kind_labels.items():
            label.setText(self._kind_name(kind))
            label.setProperty("on", kind == self.kind)
            label.style().unpolish(label)
            label.style().polish(label)
        self.sort_label.setText(self._engine().sort_combo.currentText())
        self._rebuild_rows()

    def _kind_name(self, kind=None):
        """Readable name of a runner kind."""
        return self.tr("Wine") if (kind or self.kind) == "wine" else self.tr("Proton")

    def _prefix_count_text(self, count):
        """Text telling how many prefixes use a runner."""
        if not count:
            return "—"
        return self.tr("1 prefix") if count == 1 else self.tr("{0} prefixes").format(count)

    # ----- list pane -----

    def _rebuild_rows(self):
        """Rebuild the runner list with the download entry first."""
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.rows = [RunnerRow("＋", self.tr("Download new runner…"), accent=True)]
        for entry in self.entries:
            self.rows.append(RunnerRow(entry["version"] or "—", entry["folder"], self._prefix_count_text(len(entry["prefixes"]))))
        for row in self.rows:
            row.clicked.connect(self._row_clicked)
            self.rows_layout.addWidget(row)
        if not self.entries:
            empty = QLabel(self.tr("No {0} runners installed yet.").format(self._kind_name()))
            empty.setObjectName("gamepadRowHelp")
            empty.setContentsMargins(px(18), px(14), px(18), 0)
            self.rows_layout.addWidget(empty)
        self.row_index = max(0, min(self.row_index, len(self.rows) - 1))
        self._update_detail()
        self._update_selection()

    def _current_entry(self):
        """Selected runner, or None on the download entry."""
        return self.entries[self.row_index - 1] if self.row_index > 0 else None

    def _update_detail(self):
        """Show the selected runner's details and actions, or the download info."""
        while self.detail_rows_layout.count():
            item = self.detail_rows_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.actions = []
        entry = self._current_entry()
        if entry is None:
            self.detail_title.setText(self.tr("Download"))
            source = "Kron4ek" if self.kind == "wine" else "GE-Proton"
            subtitle = self.tr("Install a new {0} runner from the {1} releases on GitHub.").format(self._kind_name(), source)
            missing = self._engine().missing_dir_message()
            if missing:
                subtitle += "\n\n⚠ " + missing
            self.detail_subtitle.setText(subtitle)
            return
        self.detail_title.setText(f"{self._kind_name()} {entry['version']}" if entry["version"] else entry["folder"])
        self.detail_subtitle.setText(entry["folder"])
        # Wine builds are wow64 or amd64
        if self.kind == "wine":
            build = "wow64" if "wow64" in entry["folder"] else "amd64" if "amd64" in entry["folder"] else ""
            if build:
                self.detail_rows_layout.addWidget(SettingsRow("info", self.tr("Build"), lambda: build))
        # Used by, then one row per prefix that opens it on the Prefixes page
        prefixes = entry["prefixes"]
        used_by = self._prefix_count_text(len(prefixes)) if prefixes else self.tr("No prefixes")
        self.detail_rows_layout.addWidget(SettingsRow("info", self.tr("Used by"), lambda: used_by))
        prefix_rows = [SettingsRow("action", name, None, lambda name=name: self.prefix_requested.emit(name), sub=True) for name in prefixes]
        for row in prefix_rows:
            self.detail_rows_layout.addWidget(row)
        spacer = QWidget()
        spacer.setFixedHeight(px(18))
        self.detail_rows_layout.addWidget(spacer)
        # Action rows
        self.actions = prefix_rows + [
            SettingsRow("action", self.tr("Open folder"), None, self._open_folder),
            SettingsRow("action", self.tr("Delete runner"), None, self._delete_current, danger=True,
                        description=self.tr("Prefixes using it will need another runner.") if prefixes else "")
        ]
        for index, row in enumerate(self.actions):
            row.clicked.connect(lambda _row, target=index: self._action_clicked(target))
            if index >= len(prefix_rows):
                self.detail_rows_layout.addWidget(row)

    def _update_selection(self):
        """Highlight the selected runner and action and refresh the hints."""
        if self.pane == "detail" and not self.actions:
            self.pane = "list"
        self.action_index = max(0, min(self.action_index, len(self.actions) - 1))
        for index, row in enumerate(self.rows):
            row.set_selected(index == self.row_index)
        for index, row in enumerate(self.actions):
            row.set_selected(self.pane == "detail" and index == self.action_index)
        if self.rows:
            self.rows_scroll.ensureWidgetVisible(self.rows[self.row_index], 0, px(40))
        if self.pane == "detail" and self.actions:
            self.detail_scroll.ensureWidgetVisible(self.actions[self.action_index], 0, px(40))
        self.chrome_changed.emit()

    def _move_row(self, delta):
        """Move through the runner list, wrapping from the bottom to the top and back."""
        if not self.rows:
            return
        self.row_index = (self.row_index + delta) % len(self.rows)
        self._update_detail()
        self._update_selection()
        if self.row_index == 0:
            self.rows_scroll.verticalScrollBar().setValue(0)

    def _row_clicked(self, row):
        """Select and activate a runner clicked with the mouse."""
        self.row_index = self.rows.index(row)
        self.pane = "list"
        self._update_detail()
        self._activate_row()

    def _action_clicked(self, index):
        """Run an action clicked with the mouse."""
        self.pane = "detail"
        self.action_index = index
        self._update_selection()
        self.actions[index].callback()

    def _activate_row(self):
        """Open the download page, or move into the runner's actions."""
        if self.row_index == 0:
            missing = self._engine().missing_dir_message()
            if missing:
                message_box.warning(self, self.tr("Folder not found"), missing)
                self.setFocus(Qt.OtherFocusReason)
                return
            self._open_download()
        else:
            self.pane = "detail"
            self.action_index = 0
            self._update_selection()

    def _set_kind(self, kind):
        """Switch between Wine and Proton runners."""
        if kind == self.kind:
            return
        self.kind = kind
        self.pane = "list"
        self.row_index = 0
        self._reload()

    def _toggle_sort(self):
        """Switch the sort order, keeping the selected runner."""
        combo = self._engine().sort_combo
        combo.setCurrentIndex(1 - combo.currentIndex())
        folder = self._current_entry()["folder"] if self._current_entry() else None
        self._reload()
        if folder:
            self.row_index = next((index + 1 for index, entry in enumerate(self.entries) if entry["folder"] == folder), 0)
            self._update_detail()
            self._update_selection()

    def _open_folder(self):
        """Open the selected runner's folder."""
        SystemUtils.browse_files(str(Path(self._engine().base_dir) / self._current_entry()["folder"]))

    def _delete_current(self):
        """Ask with the controller message box, then delete the selected runner and refresh the desktop list too."""
        engine = self._engine()
        entry = self._current_entry()
        text = self.tr("Delete runner \"{0}\"? Its folder is removed from disk.").format(entry["folder"])
        if entry["prefixes"]:
            text += "\n\n" + self.tr("Used by: {0}. Those prefixes need another runner afterwards.").format(", ".join(entry["prefixes"]))
        if not message_box.question(self, self.tr("Delete runner"), text, self.tr("Delete"), danger=True):
            self.setFocus(Qt.OtherFocusReason)
            return
        try:
            RunnerManagerInterface.delete_runner(engine.base_dir, entry["folder"])
        except RuntimeError as error:
            message_box.critical(self, self.tr("Error"), str(error))
        engine.refresh_list()
        self.pane = "list"
        self._reload()
        self.setFocus(Qt.OtherFocusReason)

    # ----- download page -----

    def _open_download(self):
        """Show the download page and fetch the first page of releases."""
        self.release_page = 1
        self.download_title.setText(self.tr("Download {0} runner").format(self._kind_name()))
        if self.kind == "wine":
            self.download_subtitle.setText(self.tr("Pick a version and its build. It downloads and installs with a progress window."))
        else:
            self.download_subtitle.setText(self.tr("Pick a version. It downloads and installs with a progress window."))
        self.view_stack.setCurrentWidget(self.download_page)
        self._fetch_releases()

    def _close_download(self):
        """Return to the runner list, ignoring any pending fetch."""
        self._fetch_token += 1
        self.view_stack.setCurrentWidget(self.list_page)
        self.setFocus(Qt.OtherFocusReason)
        self.chrome_changed.emit()

    def _fetch_releases(self):
        """Fetch a page of releases in a background thread."""
        self._fetch_token += 1
        token = self._fetch_token
        manager = self._engine().manager
        page = self.release_page
        self.releases = []
        self._rebuild_release_rows()
        self.download_status.setText(self.tr("Loading releases…"))
        self.download_status.show()
        self.page_label.setText(self.tr("Page {0}").format(page))
        self.chrome_changed.emit()

        def worker():
            try:
                releases = manager.get_runner_all_releases(page=page)
            except Exception as e:
                logger.error(f"Failed to fetch runner releases: {e}")
                releases = None
            self.releases_loaded.emit(token, releases)
        threading.Thread(target=worker, daemon=True).start()

    def _on_releases_loaded(self, token, releases):
        """Show fetched releases, unless a newer fetch replaced them."""
        if token != self._fetch_token:
            return
        self.releases = releases or []
        if releases is None:
            self.download_status.setText(self.tr("Could not load releases. Check the connection and try again."))
        elif not releases:
            self.download_status.setText(self.tr("No more releases found."))
        else:
            self.download_status.hide()
        self.release_index = 0
        self.build_index = 0
        self._rebuild_release_rows()
        self.chrome_changed.emit()

    def _release_builds(self, release):
        """Builds offered by a Wine release, none for Proton."""
        if self.kind != "wine":
            return []
        return [build for build in ("amd64", "wow64") if release.get(f"has_{build}")]

    def _installed_text(self, release):
        """Text telling which builds of a release are already installed."""
        folders = [entry["folder"] for entry in self.entries]
        if self.kind != "wine":
            return self.tr("✓ installed") if release["tag"] in folders else ""
        version = self._version_tuple(release["tag"])
        builds = sorted({"wow64" if "wow64" in folder else "amd64" for folder in folders if self._version_tuple(folder) == version})
        return self.tr("✓ {0} installed").format(" + ".join(builds)) if version and builds else ""

    @staticmethod
    def _version_tuple(name):
        """Numeric version parts found in a name."""
        match = re.search(r"\d+(?:[._-]\d+)*", name)
        return tuple(int(part) for part in re.split(r"[._-]", match.group())) if match else ()

    def _rebuild_release_rows(self):
        """Rebuild the release rows and pager labels."""
        while self.release_layout.count():
            item = self.release_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.release_rows = []
        for release in self.releases:
            row = ReleaseRow(release["tag"], self._release_builds(release), self._installed_text(release))
            row.clicked.connect(self._release_clicked)
            self.release_layout.addWidget(row)
            self.release_rows.append(row)
        self.newer_label.setVisible(self.release_page > 1)
        self.older_label.setVisible(bool(self.releases))
        self._update_release_selection()

    def _update_release_selection(self):
        """Highlight the selected release and build."""
        for index, row in enumerate(self.release_rows):
            row.set_selected(index == self.release_index, self.build_index)
        if self.release_rows:
            self.release_scroll.ensureWidgetVisible(self.release_rows[self.release_index], 0, px(40))

    def _move_release(self, delta):
        """Move to the previous or next release, wrapping around."""
        if not self.release_rows:
            return
        target = (self.release_index + delta) % len(self.release_rows)
        if target != self.release_index:
            self.release_index = target
            builds = self._release_builds(self.releases[target])
            self.build_index = min(self.build_index, max(0, len(builds) - 1))
            self._update_release_selection()

    def _move_build(self, delta):
        """Switch between the selected release's builds."""
        if not self.releases:
            return
        builds = self._release_builds(self.releases[self.release_index])
        if builds:
            self.build_index = (self.build_index + delta) % len(builds)
            self._update_release_selection()

    def _change_release_page(self, delta):
        """Load newer or older releases."""
        if delta < 0 and self.release_page == 1 or delta > 0 and not self.releases:
            return
        self.release_page += delta
        self._fetch_releases()

    def _release_clicked(self, row):
        """Install a release clicked with the mouse."""
        self.release_index = self.release_rows.index(row)
        self._update_release_selection()
        self._install_selected()

    def _install_selected(self):
        """Install the selected release and build, then refresh what is installed."""
        if not self.releases:
            return
        release = self.releases[self.release_index]
        builds = self._release_builds(release)
        arch = builds[self.build_index] if builds else None
        self._engine().install_release(release, arch)
        # Reload the list behind this page, then mark what is now installed.
        self._reload()
        self._rebuild_release_rows()
        self.setFocus(Qt.OtherFocusReason)

    # ----- controller -----

    def focus_controller(self):
        """Take keyboard focus."""
        self.setFocus(Qt.OtherFocusReason)

    def refresh_active_tab(self):
        """Reload the runners when the list page is shown."""
        if self.view_stack.currentWidget() is self.list_page:
            self._reload()

    def gamepad_hints(self):
        """Controller hints for the download page, actions or list."""
        if self.view_stack.currentWidget() is self.download_page:
            return hint(RUNNERS_RELEASES_WITH_BUILDS) if self.kind == "wine" else hint(RUNNERS_RELEASES)
        if self.pane == "detail":
            return hint(RUNNERS_DETAIL)
        if self.row_index == 0:
            return hint(RUNNERS_DOWNLOAD_ROW)
        return hint(RUNNERS_INSTALLED)

    def handle_gamepad_action(self, action):
        """Route a controller action to the download page, the actions or the list."""
        # Download page
        if self.view_stack.currentWidget() is self.download_page:
            if action in ("navigate_up", "navigate_down"):
                self._move_release(-1 if action == "navigate_up" else 1)
            elif action in ("navigate_left", "navigate_right"):
                self._move_build(-1 if action == "navigate_left" else 1)
            elif action in ("previous_section", "next_section"):
                self._change_release_page(-1 if action == "previous_section" else 1)
            elif action == "accept":
                self._install_selected()
            elif action == "back":
                self._close_download()
            return
        # List and detail panes
        if action in ("previous_section", "next_section"):
            self._set_kind("wine" if action == "previous_section" else "proton")
        elif action == "secondary_action":
            self._toggle_sort()
        elif self.pane == "detail":
            if action in ("navigate_up", "navigate_down"):
                self.action_index = (self.action_index + (-1 if action == "navigate_up" else 1)) % len(self.actions)
                self._update_selection()
            elif action == "accept":
                self.actions[self.action_index].callback()
            elif action in ("navigate_left", "back"):
                self.pane = "list"
                self._update_selection()
        else:
            if action in ("navigate_up", "navigate_down"):
                self._move_row(-1 if action == "navigate_up" else 1)
            elif action == "accept" or action == "navigate_right" and self.row_index > 0:
                self._activate_row()
            elif action == "primary_action" and self.row_index > 0:
                self._delete_current()
            elif action == "back":
                self.nav_focus_requested.emit()

    def keyPressEvent(self, event):
        """Map keyboard keys to controller actions."""
        actions = {
            Qt.Key_Up: "navigate_up", Qt.Key_Down: "navigate_down", Qt.Key_Left: "navigate_left", Qt.Key_Right: "navigate_right",
            Qt.Key_Return: "accept", Qt.Key_Enter: "accept", Qt.Key_Space: "accept", Qt.Key_Escape: "back", Qt.Key_Backspace: "back",
            Qt.Key_Delete: "primary_action", Qt.Key_PageUp: "previous_section", Qt.Key_PageDown: "next_section"
        }
        action = actions.get(event.key())
        if action:
            self.handle_gamepad_action(action)
            event.accept()
        else:
            super().keyPressEvent(event)

class RunnerRow(QFrame):
    """One line of the runner list: short version, folder name and how many prefixes use it."""
    clicked = Signal(object)

    def __init__(self, version, name, count="", accent=False, parent=None):
        """Build the version, name and prefix count labels."""
        super().__init__(parent)
        self.setObjectName("gamepadRow")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(px(18), px(10), px(18), px(10))
        layout.setSpacing(px(14))
        self.version = QLabel(version)
        self.version.setObjectName("gamepadRunnerVersion")
        self.version.setFixedWidth(px(86))
        self.name = QLabel(name)
        self.name.setObjectName("gamepadRowLabel")
        self.name.setProperty("accent", accent)
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.full_name = name
        self.count = QLabel(count)
        self.count.setObjectName("gamepadRunnerCount")
        layout.addWidget(self.version)
        layout.addWidget(self.name, 1)
        layout.addWidget(self.count)

    def set_selected(self, selected):
        """Show or hide the controller selection frame."""
        if self.property("controllerSelected") != selected:
            self.setProperty("controllerSelected", selected)
            self.style().unpolish(self)
            self.style().polish(self)

    def resizeEvent(self, event):
        """Elide the name to the available width."""
        super().resizeEvent(event)
        self.name.setText(self.name.fontMetrics().elidedText(self.full_name, Qt.ElideRight, max(60, self.name.width())))

    def mouseReleaseEvent(self, event):
        """Emit clicked when the row is clicked with the mouse."""
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self)
        super().mouseReleaseEvent(event)

class ReleaseRow(QFrame):
    """One downloadable release with its available builds as pills."""
    clicked = Signal(object)

    def __init__(self, tag, builds, installed_text="", parent=None):
        """Build the tag, installed text and build pills."""
        super().__init__(parent)
        self.setObjectName("gamepadRow")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(px(22), px(10), px(22), px(10))
        layout.setSpacing(px(12))
        label = QLabel(tag)
        label.setObjectName("gamepadRowLabel")
        layout.addWidget(label)
        installed = QLabel(installed_text)
        installed.setObjectName("gamepadRunnerInstalled")
        layout.addWidget(installed)
        layout.addStretch()
        self.pills = []
        for build in builds:
            pill = QLabel(build)
            pill.setObjectName("gamepadPill")
            pill.setAlignment(Qt.AlignCenter)
            layout.addWidget(pill)
            self.pills.append(pill)

    def set_selected(self, selected, build_index=0):
        """Show the selection frame and highlight the selected build pill."""
        self.setProperty("controllerSelected", selected)
        self.style().unpolish(self)
        self.style().polish(self)
        for index, pill in enumerate(self.pills):
            pill.setProperty("on", selected and index == build_index)
            pill.style().unpolish(pill)
            pill.style().polish(pill)

    def mouseReleaseEvent(self, event):
        """Emit clicked when the row is clicked with the mouse."""
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self)
        super().mouseReleaseEvent(event)
