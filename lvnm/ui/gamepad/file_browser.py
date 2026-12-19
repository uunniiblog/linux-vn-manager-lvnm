import config
import fnmatch
import os
import re
import xml.etree.ElementTree as ElementTree
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QRectF, QSize, QStandardPaths, QStorageInfo, Qt, QUrl
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QStyle, QStyledItemDelegate, QVBoxLayout
from ui.gamepad import message_box
from ui.gamepad.hints import (
    hint, FILE_BROWSER_ACCEPT, FILE_BROWSER_CANCEL, FILE_BROWSER_CONFIRM, FILE_BROWSER_FILE_TYPE, FILE_BROWSER_HIDDEN, FILE_BROWSER_KEYBOARD_STOP,
    FILE_BROWSER_NAME_AND_SAVE, FILE_BROWSER_PARENT, FILE_BROWSER_PLACES, FILE_BROWSER_SORT, FILE_BROWSER_TO_PLACES, FILE_BROWSER_TYPE_PATH,
    FILE_BROWSER_TYPING_NAME, FILE_BROWSER_TYPING_PATH, SEPARATOR
)
from ui.gamepad.keyboard import GamepadKeyboard, keyboard_enabled
from ui.gamepad.overlay import GamepadOverlay
from ui.gamepad.scaling import px, scale_style
from ui.gamepad.scroll_hint import ScrollHint

PATH_ROLE = Qt.UserRole
KIND_ROLE = Qt.UserRole + 1
META_ROLE = Qt.UserRole + 2
MARKED_ROLE = Qt.UserRole + 3
EXECUTABLE_SUFFIXES = {".exe", ".bat", ".sh", ".appimage", ".lnk", ".cmd", ".msi"}

STYLE = """
    QFrame#gamepadBrowserCard { background: #19181c; border: 1px solid #36333b; border-radius: 18px; }
    QFrame#gamepadBrowserCard QLabel { background: transparent; color: #f3f0f5; }
    QFrame#gamepadBrowserDivider { background: #36333b; border: none; }
    QFrame#gamepadBrowserCard QLabel#gamepadBrowserTitle { color: white; font-size: 28px; font-weight: 800; }
    QFrame#gamepadBrowserCard QLabel#gamepadBrowserCount { color: #8c8792; font-size: 15px; }
    QFrame#gamepadBrowserCard QLabel#gamepadBrowserChip { color: #c9a4ff; background: #2b2731; font-size: 15px; padding: 5px 16px; border-radius: 15px; }
    QFrame#gamepadBrowserCard QLabel#gamepadBrowserStatus { color: #aaa5ae; font-size: 16px; }
    QFrame#gamepadBrowserCard QLabel#gamepadBrowserStatus[error="true"] { color: #ff8a8a; }
    QFrame#gamepadBrowserCard QLabel#gamepadBrowserEmpty { color: #8c8792; font-size: 18px; }
    QFrame#gamepadBrowserCard QLabel#gamepadBrowserHints { color: #9a94a2; font-size: 15px; }
    QFrame#gamepadBrowserCard QLabel#gamepadBrowserNameLabel { color: #9e98a4; font-size: 16px; }
    QPushButton#gamepadBrowserHeader { min-width: 0; min-height: 0; padding: 2px 6px; border-radius: 6px; font-size: 15px; font-weight: 600;
                                       background: transparent; color: #8c8792; }
    QPushButton#gamepadBrowserHeader:hover { background: #26232b; color: #e5e0e8; }
    QPushButton#gamepadBrowserHeader[active="true"] { color: #c9a4ff; }
    QLineEdit { min-height: 44px; font-size: 18px; padding: 0 14px; border-radius: 8px; color: #e5e0e8;
                background: #232127; border: 2px solid #2b2731; selection-background-color: #6b4fa0; }
    QLineEdit[editing="true"] { background: #2b2731; border: 3px solid #bd8cff; color: white; }
    QListWidget { background: transparent; border: none; outline: none; }
    QPushButton { min-width: 140px; min-height: 48px; padding: 0 24px; border-radius: 10px; font-size: 18px; font-weight: 700;
                  background: #2b2731; color: white; border: none; outline: none; }
    QPushButton#gamepadBrowserConfirm { background: #2d7d38; }
    QPushButton#gamepadBrowserConfirm:disabled { background: #24502b; color: #8fae93; }
"""

_last_directory = ""
# Kept between openings like the last folder: "name" or "modified", and whether it runs backwards.
_sort_key = "name"
_sort_descending = False

def _translate(text):
    """Translate text in the GamepadFileBrowser context."""
    return QCoreApplication.translate("GamepadFileBrowser", text)

def _natural_key(name):
    """Sort key that orders numbers inside names numerically."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name.lower())]

def _human_size(size):
    """Format a byte count as B, KB, MB or GB."""
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024

def _parse_filters(name_filter):
    """``"Executables (*.exe);;All Files (*)"`` → [("Executables", ["*.exe"]), ("All Files", ["*"])]."""
    filters = []
    for part in filter(None, (name_filter or "").split(";;")):
        match = re.search(r"\(([^)]*)\)", part)
        patterns = match.group(1).split() if match else part.split()
        label = part[:match.start()].strip() if match else part.strip()
        filters.append((label or " ".join(patterns), patterns or ["*"]))
    return filters or [(_translate("All files"), ["*"])]

class GamepadFileBrowser(GamepadOverlay):
    """Controller file and folder picker shown over the gamepad UI, replacing QFileDialog there."""

    def __init__(self, parent, title, start="", mode="file", name_filter=""):
        """Build the browser card and open the start folder."""
        super().__init__(parent, title)
        self.setStyleSheet(scale_style(STYLE))
        self.setFocusPolicy(Qt.StrongFocus)
        self.mode = mode
        self.filters = _parse_filters(name_filter)
        self.filter_index = 0
        self.show_hidden = False
        self.directory = ""
        self.pane = "files"
        self.editing = None
        self.name_edit = None
        self.marked = []
        self.result_paths = []
        self.hidden_count = 0
        self.other_files = 0

        # Browser card
        outer = QVBoxLayout(self)
        outer.setContentsMargins(px(48), px(36), px(48), px(36))
        card = QFrame()
        card.setObjectName("gamepadBrowserCard")
        outer.addWidget(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(px(30), px(24), px(30), px(16))
        layout.setSpacing(px(12))

        # Title with filter and hidden files chips
        heading = QHBoxLayout()
        heading.setSpacing(px(10))
        title_label = QLabel(title)
        title_label.setObjectName("gamepadBrowserTitle")
        heading.addWidget(title_label, 1)
        self.filter_chip = QLabel()
        self.filter_chip.setObjectName("gamepadBrowserChip")
        heading.addWidget(self.filter_chip)
        self.hidden_chip = QLabel(_translate("Hidden files shown"))
        self.hidden_chip.setObjectName("gamepadBrowserChip")
        heading.addWidget(self.hidden_chip)
        layout.addLayout(heading)

        # Current path and entry count
        path_line = QHBoxLayout()
        path_line.setSpacing(px(14))
        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        self.path_edit.setFocusPolicy(Qt.ClickFocus)
        self.path_edit.installEventFilter(self)
        path_line.addWidget(self.path_edit, 1)
        self.count_label = QLabel()
        self.count_label.setObjectName("gamepadBrowserCount")
        path_line.addWidget(self.count_label)
        layout.addLayout(path_line)
        layout.addWidget(self._divider())

        # Places list
        body = QHBoxLayout()
        body.setSpacing(0)
        self.places_list = QListWidget()
        self.places_list.setFixedWidth(px(300))
        self.places_list.setFocusPolicy(Qt.NoFocus)
        self.places_list.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.places_list.setItemDelegate(EntryDelegate(self.places_list, lambda: self.pane == "places" and not self.editing, self))
        self.places_list.itemClicked.connect(self._place_clicked)
        body.addWidget(self.places_list)
        separator = self._divider()
        separator.setFixedWidth(px(1))
        separator.setMaximumHeight(16777215)
        body.addWidget(separator)
        body.addSpacing(px(16))
        column = QVBoxLayout()
        column.setSpacing(px(4))
        # Sortable column headers
        self.header_row = QHBoxLayout()
        # Lined up with the row painting: names start 66px in, the date ends 28px before the list's right edge.
        self.header_row.setContentsMargins(px(58), 0, px(20), 0)
        self.name_header = QPushButton()
        self.modified_header = QPushButton()
        name_tip, modified_tip = _translate("Sort by name (Ctrl+1)"), _translate("Sort by date modified (Ctrl+2)")
        headers = ((self.name_header, "name", name_tip), (self.modified_header, "modified", modified_tip))
        for button, key, tooltip in headers:
            button.setObjectName("gamepadBrowserHeader")
            button.setToolTip(tooltip)
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, key=key: self._set_sort(key))
        self.header_row.addWidget(self.name_header)
        self.header_row.addStretch(1)
        self.header_row.addWidget(self.modified_header)
        column.addLayout(self.header_row)
        # Entries of the open folder
        self.entries_list = QListWidget()
        self.entries_list.setFocusPolicy(Qt.NoFocus)
        self.entries_list.setUniformItemSizes(True)
        self.entries_list.setItemDelegate(EntryDelegate(self.entries_list, lambda: self.pane == "files" and not self.editing, self))
        self.entries_list.itemClicked.connect(self._entry_clicked)
        self.entries_list.itemDoubleClicked.connect(lambda _item: self._activate_entry())
        self.entries_list.currentRowChanged.connect(self._entry_changed)
        column.addWidget(self.entries_list, 1)
        self.empty_label = QLabel()
        self.empty_label.setObjectName("gamepadBrowserEmpty")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.hide()
        column.addWidget(self.empty_label, 1)
        body.addLayout(column, 1)
        layout.addLayout(body, 1)
        for widget in (self.places_list, self.entries_list):
            ScrollHint(widget, "up", align_right=True)
            ScrollHint(widget, "down", align_right=True)
        layout.addWidget(self._divider())

        # Footer with status, file name, cancel and confirm
        footer = QHBoxLayout()
        footer.setSpacing(px(12))
        self.status_label = QLabel()
        self.status_label.setObjectName("gamepadBrowserStatus")
        footer.addWidget(self.status_label, 1)
        # File name field, only when saving
        if mode == "save":
            name_label = QLabel(_translate("File name"))
            name_label.setObjectName("gamepadBrowserNameLabel")
            footer.addWidget(name_label)
            self.name_edit = QLineEdit()
            self.name_edit.setReadOnly(True)
            self.name_edit.setFocusPolicy(Qt.ClickFocus)
            self.name_edit.setMinimumWidth(px(380))
            self.name_edit.installEventFilter(self)
            footer.addWidget(self.name_edit, 2)
        cancel = QPushButton(_translate("Cancel"))
        cancel.setFocusPolicy(Qt.NoFocus)
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        self.confirm_button = QPushButton()
        self.confirm_button.setObjectName("gamepadBrowserConfirm")
        self.confirm_button.setFocusPolicy(Qt.NoFocus)
        self.confirm_button.clicked.connect(self._confirm)
        footer.addWidget(self.confirm_button)
        layout.addLayout(footer)
        # On-screen keyboard while typing
        self.keyboard = GamepadKeyboard()
        self.keyboard.enter_pressed.connect(self._confirm_edit)
        self.keyboard.hide()
        layout.addWidget(self.keyboard, 0, Qt.AlignHCenter)
        # Controller hints
        self.hints = QLabel()
        self.hints.setObjectName("gamepadBrowserHints")
        self.hints.setAlignment(Qt.AlignRight)
        layout.addWidget(self.hints)

        # Fill the places and open the start folder
        self.places = self._places()
        for label, path, kind in self.places:
            item = QListWidgetItem(label)
            item.setData(PATH_ROLE, path)
            item.setData(KIND_ROLE, kind)
            self.places_list.addItem(item)
        directory, name = self._start_location(start)
        if self.name_edit:
            self.name_edit.setText(name)
        self._open_directory(directory, name)
        self._update_chips()

    @staticmethod
    def _divider():
        """Thin horizontal divider line."""
        divider = QFrame()
        divider.setObjectName("gamepadBrowserDivider")
        divider.setFixedHeight(px(1))
        return divider

    # ----- places and locations -----

    def _places(self):
        """KDE places or the standard folders, then the LVNM data folder, mounted drives and the file system root."""
        places = self._kde_places() or self._standard_places()
        paths = {path for _label, path, _kind in places}
        # LVNM data folder
        if config.DATA_DIR.is_dir() and str(config.DATA_DIR) not in paths:
            places.append((_translate("LVNM data"), str(config.DATA_DIR), "place"))
        # Mounted removable drives
        for volume in QStorageInfo.mountedVolumes():
            root = volume.rootPath()
            if volume.isValid() and volume.isReady() and root.startswith(("/run/media/", "/media/", "/mnt/")) and root not in paths:
                name = volume.displayName()
                places.append((Path(root).name if name == root else name, root, "drive"))
        places.append((_translate("File system"), "/", "drive"))
        return places

    @staticmethod
    def _kde_places():
        """
        Local folders from KDE's places file, shared by Dolphin and the KDE file dialogs, in the user's order with their titles.
        Read from the real home: inside Flatpak the XDG data location points at the app's own folder instead.
        """
        places_file = Path.home() / ".local" / "share" / "user-places.xbel"
        try:
            root = ElementTree.parse(places_file).getroot()
        except (OSError, ElementTree.ParseError):
            return []
        home = str(Path.home())
        places = []
        for bookmark in root.findall("bookmark"):
            url = QUrl(bookmark.get("href", ""))
            hidden = any(element.text == "true" for element in bookmark.iter("IsHidden"))
            if not url.isLocalFile() or hidden:
                continue
            path = url.toLocalFile().rstrip("/") or "/"
            if not Path(path).is_dir():
                continue
            title = bookmark.findtext("title") or Path(path).name or path
            places.append((title, path, "home" if path == home else "place"))
        return places

    @staticmethod
    def _standard_places():
        """Home plus the standard desktop, documents and downloads folders."""
        home = Path.home()
        places = [(_translate("Home"), str(home), "home")]
        standard = [
            (QStandardPaths.DesktopLocation, _translate("Desktop")),
            (QStandardPaths.DocumentsLocation, _translate("Documents")),
            (QStandardPaths.DownloadLocation, _translate("Downloads")),
        ]
        for location, label in standard:
            path = QStandardPaths.writableLocation(location)
            if path and Path(path).is_dir() and Path(path) != home:
                places.append((label, path, "place"))
        return places

    @staticmethod
    def _start_location(start):
        """The folder to open and the entry name to select (or prefill as the save name) for ``start``."""
        path = Path(os.path.expanduser(start)) if start else None
        if path and path.is_dir():
            return str(path), ""
        name = path.name if path else ""
        folder = path.parent if path and path.parent != Path(".") else Path(_last_directory or Path.home())
        while not folder.is_dir() and folder != folder.parent:
            folder = folder.parent
        return str(folder if folder.is_dir() else Path.home()), name

    def _matches(self, name):
        """Whether a file name matches the active filter."""
        lower = name.lower()
        return any(fnmatch.fnmatch(lower, pattern.lower()) for pattern in self.filters[self.filter_index][1])

    def _scan(self, directory):
        """List the folders and matching files of a directory, sorted, counting hidden and other files."""
        folders, files = [], []
        self.hidden_count = 0
        self.other_files = 0
        with os.scandir(directory) as iterator:
            for entry in iterator:
                if entry.name.startswith(".") and not self.show_hidden:
                    self.hidden_count += 1
                    continue
                try:
                    is_dir = entry.is_dir()
                    stat = entry.stat()
                except OSError:
                    continue
                if is_dir:
                    folders.append((entry.name, stat))
                elif self.mode == "folder" or not self._matches(entry.name):
                    self.other_files += 1
                else:
                    files.append((entry.name, stat))
        if _sort_key == "modified":
            key = lambda entry: entry[1].st_mtime
        else:
            key = lambda entry: _natural_key(entry[0])
        folders.sort(key=key, reverse=_sort_descending)
        files.sort(key=key, reverse=_sort_descending)
        return folders, files

    def _set_sort(self, key):
        """Sort by a column, newest first for dates; choosing the active column again flips its direction."""
        self._apply_sort(key, not _sort_descending if key == _sort_key else key == "modified")

    def _cycle_sort(self):
        """Step through name A→Z, name Z→A, newest first and oldest first."""
        orders = [("name", False), ("name", True), ("modified", True), ("modified", False)]
        self._apply_sort(*orders[(orders.index((_sort_key, _sort_descending)) + 1) % len(orders)])

    def _apply_sort(self, key, descending):
        """Store the sort order and reload the directory, keeping the selected entry."""
        global _sort_key, _sort_descending
        _sort_key = key
        _sort_descending = descending
        path, _is_dir = self._current_entry()
        self._open_directory(self.directory, Path(path).name if path else "")

    def _update_headers(self):
        """Mark the active sort column and its direction."""
        arrow = " ↓" if _sort_descending else " ↑"
        for button, key, label in ((self.name_header, "name", _translate("Name")), (self.modified_header, "modified", _translate("Modified"))):
            # Restyle before setting the text, so the button is sized with the style's font.
            button.setProperty("active", key == _sort_key)
            button.style().unpolish(button)
            button.style().polish(button)
            button.setText(label + (arrow if key == _sort_key else ""))

    def _open_directory(self, directory, select_name=""):
        """Show a directory's entries, selecting a name, and remember it for next time."""
        global _last_directory
        try:
            folders, files = self._scan(directory)
        except OSError as exc:
            self._set_status(_translate("Can't open {0}: {1}").format(directory, exc.strerror or exc), error=True)
            if self.directory:
                return
            directory = str(Path.home())
            folders, files = self._scan(directory)
        self.directory = directory
        _last_directory = directory
        self.entries_list.clear()
        selected_row = 0
        for row, (name, stat) in enumerate(folders + files):
            is_dir = row < len(folders)
            path = os.path.join(directory, name)
            item = QListWidgetItem(name)
            item.setData(PATH_ROLE, path)
            if is_dir:
                item.setData(KIND_ROLE, "folder")
            else:
                item.setData(KIND_ROLE, "program" if Path(name).suffix.lower() in EXECUTABLE_SUFFIXES else "file")
            modified = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            item.setData(META_ROLE, modified if is_dir else f"{_human_size(stat.st_size)}   {modified}")
            item.setData(MARKED_ROLE, path in self.marked)
            self.entries_list.addItem(item)
            if name == select_name:
                selected_row = row
        if self.entries_list.count():
            self.entries_list.setCurrentRow(selected_row)
            self.entries_list.scrollToItem(self.entries_list.currentItem(), QListWidget.PositionAtCenter)
        self.path_edit.setText(directory)
        self._update_count(len(folders), len(files))
        self._update_headers()
        self._update_empty()
        self._highlight_place()
        self._update_footer()
        self._update_hints()

    def _update_count(self, folder_count, file_count):
        """Show how many folders and files are in the open directory."""
        parts = [_translate("1 folder") if folder_count == 1 else _translate("{0} folders").format(folder_count)]
        if self.mode != "folder":
            parts.append(_translate("1 file") if file_count == 1 else _translate("{0} files").format(file_count))
        if self.other_files and self.mode == "folder":
            parts.append(_translate("1 file not shown") if self.other_files == 1 else _translate("{0} files not shown").format(self.other_files))
        elif self.other_files:
            parts.append(_translate("1 file of another type") if self.other_files == 1 else _translate("{0} files of other types").format(self.other_files))
        if self.hidden_count:
            parts.append(_translate("{0} hidden").format(self.hidden_count))
        self.count_label.setText("  ·  ".join(parts))

    def _update_empty(self):
        """Show the empty message instead of the list when there are no entries."""
        empty = self.entries_list.count() == 0
        if empty:
            self.empty_label.setText(_translate("No folders here") if self.mode == "folder" else _translate("This folder is empty"))
        self.empty_label.setVisible(empty)
        self.entries_list.setVisible(not empty)
        self.name_header.setVisible(not empty)
        self.modified_header.setVisible(not empty)

    def _highlight_place(self):
        """Select the place that contains the open folder, the deepest one when several do."""
        best, best_length = -1, -1
        for row, (_label, path, _kind) in enumerate(self.places):
            inside = self.directory == path or self.directory.startswith(path.rstrip("/") + "/")
            if inside and len(path) > best_length:
                best, best_length = row, len(path)
        self.places_list.setCurrentRow(best)

    def _update_chips(self):
        """Show the filter and hidden files chips when they apply."""
        label, patterns = self.filters[self.filter_index]
        self.filter_chip.setText(f"{label} ({' '.join(patterns)})")
        self.filter_chip.setVisible(self.mode != "folder" and (len(self.filters) > 1 or patterns != ["*"]))
        self.hidden_chip.setVisible(self.show_hidden)

    def _set_status(self, text, error=False):
        """Show a status message, red for errors."""
        self.status_label.setText(text)
        self.status_label.setProperty("error", error)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)

    def _current_entry(self):
        """Path of the selected entry and whether it is a folder."""
        item = self.entries_list.currentItem()
        return (item.data(PATH_ROLE), item.data(KIND_ROLE) == "folder") if item else ("", False)

    def _entry_changed(self, _row):
        """Update the footer and hints when the selection changes."""
        self._update_footer()
        self._update_hints()

    def _update_footer(self):
        """Update the confirm button and status for the mode and selection."""
        path, is_dir = self._current_entry()
        if self.mode == "folder":
            self.confirm_button.setText(_translate("Select this folder"))
            self.confirm_button.setEnabled(True)
            self._set_status(_translate("Selects {0}").format(self.directory))
        elif self.mode == "files":
            count = len(self.marked) or (0 if is_dir or not path else 1)
            self.confirm_button.setText(_translate("Add 1 file") if count == 1 else _translate("Add {0} files").format(count))
            self.confirm_button.setEnabled(count > 0)
            if self.marked:
                self._set_status(_translate("1 file selected") if len(self.marked) == 1 else _translate("{0} files selected").format(len(self.marked)))
            else:
                self._set_status(_translate("Press A on files to select several"))
        elif self.mode == "save":
            self.confirm_button.setText(_translate("Save"))
            self.confirm_button.setEnabled(True)
            self._set_status("")
        else:
            self.confirm_button.setText(_translate("Open"))
            self.confirm_button.setEnabled(bool(path) and not is_dir)
            self._set_status(Path(path).name if path and not is_dir else _translate("Choose a file"))

    # ----- actions -----

    def _move(self, widget, delta, wrap=True):
        """Move the selection of a list, wrapping or stopping at the ends."""
        count = widget.count()
        if not count:
            return
        row = widget.currentRow() + delta
        row = row % count if wrap else max(0, min(row, count - 1))
        widget.setCurrentRow(row)
        widget.scrollToItem(widget.currentItem())

    def _set_pane(self, pane):
        """Switch controller focus between places and files."""
        self.pane = pane
        self.places_list.viewport().update()
        self.entries_list.viewport().update()
        self._update_hints()

    def _open_place(self):
        """Open the selected place and move to the files."""
        item = self.places_list.currentItem()
        if item:
            self._open_directory(item.data(PATH_ROLE))
            self._set_pane("files")

    def _go_up(self):
        """Open the parent folder, selecting the folder we came from."""
        current = Path(self.directory)
        if current.parent != current:
            self._open_directory(str(current.parent), current.name)

    def _activate_entry(self):
        """Open a folder, or choose, mark or name a file depending on the mode."""
        path, is_dir = self._current_entry()
        if not path:
            return
        if is_dir:
            self._open_directory(path)
        elif self.mode == "file":
            self._finish([path])
        elif self.mode == "files":
            self._toggle_mark(path)
        elif self.mode == "save":
            self.name_edit.setText(Path(path).name)
            self._start_edit(self.name_edit)

    def _toggle_mark(self, path):
        """Mark or unmark a file in multi-file mode."""
        if path in self.marked:
            self.marked.remove(path)
        else:
            self.marked.append(path)
        self.entries_list.currentItem().setData(MARKED_ROLE, path in self.marked)
        self._update_footer()
        self._update_hints()

    def _confirm(self):
        """☰ or the green button: finish with the open folder, the selected files, or the file name to save."""
        path, is_dir = self._current_entry()
        if self.mode == "folder":
            self._finish([self.directory])
        elif self.mode == "files":
            chosen = self.marked or ([path] if path and not is_dir else [])
            if chosen:
                self._finish(chosen)
        elif self.mode == "save":
            name = self.name_edit.text().strip()
            if name:
                self._finish_save(os.path.join(self.directory, name))
            else:
                self._start_edit(self.name_edit)
        elif path and not is_dir:
            self._finish([path])

    def _finish_save(self, path):
        """Finish with a save path, asking before replacing an existing file."""
        if os.path.isdir(path):
            self._set_status(_translate("{0} is a folder").format(path), error=True)
            return
        if os.path.exists(path):
            text = _translate("{0} already exists. Replace it?").format(Path(path).name)
            if not message_box.question(self, _translate("Replace file"), text, _translate("Replace"), danger=True):
                return
        self._finish([path])

    def _finish(self, paths):
        """Store the chosen paths and close."""
        self.result_paths = paths
        self.accept()

    def _toggle_hidden(self):
        """Show or hide hidden files."""
        self.show_hidden = not self.show_hidden
        path, _is_dir = self._current_entry()
        self._open_directory(self.directory, Path(path).name if path else "")
        self._update_chips()

    def _cycle_filter(self, delta):
        """Switch to the previous or next file type filter."""
        if self.mode == "folder" or len(self.filters) < 2:
            return
        self.filter_index = (self.filter_index + delta) % len(self.filters)
        self._update_chips()
        self._open_directory(self.directory)

    # ----- typing a path or a file name -----

    def _start_edit(self, line_edit):
        """Start typing into the path or file name field."""
        self.editing = line_edit
        line_edit.setReadOnly(False)
        line_edit.setProperty("editing", True)
        line_edit.style().unpolish(line_edit)
        line_edit.style().polish(line_edit)
        line_edit.setFocus(Qt.OtherFocusReason)
        if line_edit is self.name_edit:
            stem = len(Path(line_edit.text()).stem)
            line_edit.setSelection(0, stem)
        else:
            line_edit.selectAll()
        if keyboard_enabled():
            self.keyboard.attach(line_edit, enter_label=self._edit_confirm_label())
            self.keyboard.show()
        self.places_list.viewport().update()
        self.entries_list.viewport().update()
        self._update_hints()

    def _edit_confirm_label(self):
        """What confirming the field being typed in does: save under that name, or go to that path."""
        return _translate("Save") if self.editing is self.name_edit else _translate("Go")

    def _stop_edit(self):
        """Stop typing and restore the field."""
        line_edit = self.editing
        self.editing = None
        line_edit.setReadOnly(True)
        line_edit.setProperty("editing", False)
        self.keyboard.hide()
        line_edit.style().unpolish(line_edit)
        line_edit.style().polish(line_edit)
        line_edit.deselect()
        if line_edit is self.path_edit:
            self.path_edit.setText(self.directory)
        self.setFocus(Qt.OtherFocusReason)
        self.places_list.viewport().update()
        self.entries_list.viewport().update()
        self._update_hints()

    def _confirm_edit(self):
        """Open, choose or save the typed path."""
        line_edit = self.editing
        text = line_edit.text().strip()
        if line_edit is self.name_edit:
            if not text:
                return
            self._stop_edit()
            self._finish_save(os.path.join(self.directory, os.path.expanduser(text)))
            return
        path = os.path.expanduser(text)
        if not os.path.isabs(path):
            path = os.path.join(self.directory, path)
        path = os.path.normpath(path)
        self._stop_edit()
        if os.path.isdir(path):
            self._open_directory(path)
            self._set_pane("files")
        elif os.path.isfile(path) and self.mode in ("file", "files"):
            self._finish([path])
        elif self.mode == "save" and os.path.isdir(os.path.dirname(path)):
            self._finish_save(path)
        elif os.path.isfile(path):
            self._set_status(_translate("{0} is not a folder").format(path), error=True)
        else:
            self._set_status(_translate("{0} does not exist").format(path), error=True)

    def eventFilter(self, watched, event):
        """Handle Escape and Enter while typing, and start typing on click."""
        if watched is self.editing and event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Escape:
                self._stop_edit()
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._confirm_edit()
                return True
        if watched in (self.path_edit, self.name_edit) and event.type() == QEvent.MouseButtonPress and not self.editing:
            self._start_edit(watched)
            return True
        return super().eventFilter(watched, event)

    # ----- input -----

    def _update_hints(self):
        """Controller hints for typing, places or files."""
        if self.editing and self.keyboard.isVisibleTo(self):
            text = self.keyboard.hints(self._edit_confirm_label(), cancel=FILE_BROWSER_KEYBOARD_STOP)
        elif self.editing and self.editing is self.name_edit:
            text = hint(FILE_BROWSER_TYPING_NAME)
        elif self.editing:
            text = hint(FILE_BROWSER_TYPING_PATH)
        elif self.pane == "places":
            text = hint(FILE_BROWSER_PLACES)
        else:
            path, is_dir = self._current_entry()
            open_label = {"file": _translate("Choose"), "files": _translate("Select"), "save": _translate("Use name")}.get(self.mode, "")
            parts = [hint(FILE_BROWSER_ACCEPT, _translate("Open") if is_dir or not open_label else open_label)] if path else []
            at_root = Path(self.directory).parent == Path(self.directory)
            parts.append(hint(FILE_BROWSER_CANCEL if at_root else FILE_BROWSER_PARENT))
            parts += [hint(FILE_BROWSER_TO_PLACES), hint(FILE_BROWSER_TYPE_PATH), hint(FILE_BROWSER_HIDDEN), hint(FILE_BROWSER_SORT)]
            if self.mode != "folder" and len(self.filters) > 1:
                parts.append(hint(FILE_BROWSER_FILE_TYPE))
            if self.mode == "save":
                parts.append(hint(FILE_BROWSER_NAME_AND_SAVE))
            elif self.mode != "file":
                parts.append(hint(FILE_BROWSER_CONFIRM, self.confirm_button.text()))
            text = SEPARATOR.join(parts)
        self.hints.setText(text)

    def handle_gamepad_action(self, action):
        """Route a controller action to typing, places or files."""
        # While typing, A confirms and B stops; with the on-screen keyboard A types and ☰ confirms
        if self.editing:
            keyboard = self.keyboard.isVisibleTo(self)
            if keyboard and self.keyboard.handle_gamepad_action(action):
                return
            if action == ("menu" if keyboard else "accept"):
                self._confirm_edit()
            elif action == "back":
                self._stop_edit()
            return
        if action == "menu" and self.mode == "save":
            self._start_edit(self.name_edit)
        elif action == "menu":
            self._confirm()
        elif action == "primary_action":
            self._start_edit(self.path_edit)
        elif action == "secondary_action":
            self._toggle_hidden()
        elif action == "view":
            self._cycle_sort()
        elif action in ("previous_tab", "next_tab"):
            self._cycle_filter(-1 if action == "previous_tab" else 1)
        elif action in ("previous_section", "next_section"):
            widget = self.places_list if self.pane == "places" else self.entries_list
            page = max(1, widget.viewport().height() // 58 - 1)
            self._move(widget, -page if action == "previous_section" else page, wrap=False)
        # Places pane
        elif self.pane == "places":
            if action in ("navigate_up", "navigate_down"):
                self._move(self.places_list, -1 if action == "navigate_up" else 1)
            elif action in ("navigate_right", "accept"):
                self._open_place()
            elif action == "back":
                self.reject()
        # Files pane
        elif action in ("navigate_up", "navigate_down"):
            self._move(self.entries_list, -1 if action == "navigate_up" else 1)
        elif action == "navigate_left":
            self._set_pane("places")
        elif action == "navigate_right":
            path, is_dir = self._current_entry()
            if is_dir:
                self._open_directory(path)
        elif action == "accept":
            self._activate_entry()
        elif action == "back":
            if Path(self.directory).parent == Path(self.directory):
                self.reject()
            else:
                self._go_up()

    def keyPressEvent(self, event: QKeyEvent):
        """Keyboard shortcuts, navigation keys and type-to-search."""
        control = event.modifiers() & Qt.ControlModifier
        if control and event.key() == Qt.Key_L:
            self.handle_gamepad_action("primary_action")
            return
        if control and event.key() == Qt.Key_H:
            self.handle_gamepad_action("secondary_action")
            return
        if control and event.key() in (Qt.Key_1, Qt.Key_2):
            self._set_sort("name" if event.key() == Qt.Key_1 else "modified")
            return
        if control and event.key() in (Qt.Key_Return, Qt.Key_Enter) or event.key() == Qt.Key_F1:
            self.handle_gamepad_action("menu")
            return
        if event.key() == Qt.Key_Escape:
            self.reject()
            return
        actions = {
            Qt.Key_Up: "navigate_up", Qt.Key_Down: "navigate_down", Qt.Key_Left: "navigate_left", Qt.Key_Right: "navigate_right",
            Qt.Key_Return: "accept", Qt.Key_Enter: "accept", Qt.Key_Backspace: "back",
            Qt.Key_PageUp: "previous_section", Qt.Key_PageDown: "next_section",
        }
        action = actions.get(event.key())
        if action:
            self.handle_gamepad_action(action)
        elif event.text().strip() and self.pane == "files":
            self.entries_list.keyboardSearch(event.text())
        else:
            super().keyPressEvent(event)

    def _place_clicked(self, item):
        """Open a place clicked with the mouse."""
        self.places_list.setCurrentItem(item)
        self._open_place()

    def _entry_clicked(self, item):
        """Focus the files and mark a clicked file in multi-file mode."""
        self._set_pane("files")
        if self.mode == "files" and item.data(KIND_ROLE) != "folder":
            self._toggle_mark(item.data(PATH_ROLE))

    def showEvent(self, event):
        """Take keyboard focus when shown."""
        super().showEvent(event)
        self.setFocus(Qt.OtherFocusReason)

    def run(self):
        """Show the browser modally and return the chosen paths."""
        self.exec()
        return self.result_paths

def get_existing_directory(parent, title, start=""):
    """Folder picker; returns "" when cancelled."""
    return next(iter(GamepadFileBrowser(parent, title, start, "folder").run()), "")

def get_open_file_name(parent, title, start="", name_filter=""):
    """Single file picker; returns "" when cancelled."""
    return next(iter(GamepadFileBrowser(parent, title, start, "file", name_filter).run()), "")

def get_open_file_names(parent, title, start="", name_filter=""):
    """Several files; returns [] when cancelled."""
    return GamepadFileBrowser(parent, title, start, "files", name_filter).run()

def get_save_file_name(parent, title, start="", name_filter=""):
    """Path to save to, after confirming a replace; returns "" when cancelled."""
    return next(iter(GamepadFileBrowser(parent, title, start, "save", name_filter).run()), "")

class EntryDelegate(QStyledItemDelegate):
    """Paints a browser row: icon, name and right-aligned details, with the same controller highlight as the settings lists."""

    def __init__(self, list_widget, active, parent=None):
        """Keep the list and a callback telling whether its pane is active."""
        super().__init__(parent)
        self.list_widget = list_widget
        self.active = active

    def sizeHint(self, option, index):
        """Fixed row height."""
        return QSize(0, px(58))

    def paint(self, painter, option, index):
        """Paint the selection, icon, name, details and mark of a row."""
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(option.rect).adjusted(2, 2, -10, -2)
        selected = bool(option.state & QStyle.State_Selected)
        marked = bool(index.data(MARKED_ROLE))
        # Selection highlight, or marked background
        if selected and self.active():
            painter.setPen(QPen(QColor("#bd8cff"), 3))
            painter.setBrush(QColor("#332e39"))
            painter.drawRoundedRect(rect.adjusted(1.5, 1.5, -1.5, -1.5), 8, 8)
        elif selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#26232b"))
            painter.drawRoundedRect(rect, 8, 8)
            painter.setBrush(QColor("#bd8cff"))
            painter.drawRoundedRect(QRectF(rect.left(), rect.top() + 8, 4, rect.height() - 16), 2, 2)
        elif marked:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#22302a"))
            painter.drawRoundedRect(rect, 8, 8)

        # Icon
        kind = index.data(KIND_ROLE)
        self._paint_icon(painter, kind, rect.left() + 18, rect.center().y())
        font = QFont(option.font)
        font.setPixelSize(px(19))
        # Right-aligned size and date
        meta = index.data(META_ROLE) or ""
        meta_width = 0
        if meta:
            meta_font = QFont(option.font)
            meta_font.setPixelSize(px(15))
            painter.setFont(meta_font)
            painter.setPen(QColor("#8c8792"))
            meta_width = painter.fontMetrics().horizontalAdvance(meta) + 24
            painter.drawText(rect.adjusted(0, 0, -18, 0), Qt.AlignRight | Qt.AlignVCenter, meta)
        # Check mark for marked files
        if marked:
            center = QPointF(rect.right() - 18 - meta_width - 14, rect.center().y())
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#2d7d38"))
            painter.drawEllipse(center, 13, 13)
            painter.setPen(QPen(QColor("white"), 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPolyline([center + QPointF(-6, 0), center + QPointF(-2, 5), center + QPointF(6, -5)])
            meta_width += 40
        # Name, elided to the remaining space
        painter.setFont(font)
        painter.setPen(QColor("#7fd88b") if marked else QColor("white") if selected else QColor("#e5e0e8"))
        text_rect = rect.adjusted(64, 0, -(18 + meta_width), 0)
        name = painter.fontMetrics().elidedText(index.data(Qt.DisplayRole), Qt.ElideMiddle, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, name)
        painter.restore()

    @staticmethod
    def _paint_icon(painter, kind, x, middle):
        """Paint a folder, home, drive or file icon."""
        top = middle - 12
        if kind in ("folder", "place"):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#8f6ad6"))
            painter.drawRoundedRect(QRectF(x, top + 1, 13, 8), 2, 2)
            painter.setBrush(QColor("#bd8cff"))
            painter.drawRoundedRect(QRectF(x, top + 5, 30, 20), 3, 3)
        elif kind == "home":
            path = QPainterPath()
            path.moveTo(x + 15, top)
            path.lineTo(x + 30, top + 12)
            path.lineTo(x + 26, top + 12)
            path.lineTo(x + 26, top + 25)
            path.lineTo(x + 4, top + 25)
            path.lineTo(x + 4, top + 12)
            path.lineTo(x, top + 12)
            path.closeSubpath()
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#bd8cff"))
            painter.drawPath(path)
            painter.setBrush(QColor("#19181c"))
            painter.drawRect(QRectF(x + 12, top + 16, 6, 9))
        elif kind == "drive":
            painter.setPen(QPen(QColor("#bd8cff"), 2.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(x + 1, top + 6, 28, 16), 4, 4)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#7fd88b"))
            painter.drawEllipse(QPointF(x + 23, top + 14), 2.5, 2.5)
        else:
            color = QColor("#7fd88b") if kind == "program" else QColor("#b5afbb")
            path = QPainterPath()
            path.moveTo(x + 5, top)
            path.lineTo(x + 18, top)
            path.lineTo(x + 25, top + 7)
            path.lineTo(x + 25, top + 25)
            path.lineTo(x + 5, top + 25)
            path.closeSubpath()
            painter.setPen(QPen(color, 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
            painter.drawPolyline([QPointF(x + 18, top), QPointF(x + 18, top + 7), QPointF(x + 25, top + 7)])
