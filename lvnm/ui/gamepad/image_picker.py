import logging
from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QKeyEvent, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem, QPushButton, QStackedWidget, QVBoxLayout, QWidget
from steamgrid_manager import SteamGridDbImagesWorker, SteamGridDbManager
from system_utils import SystemUtils
from ui.sgdb_autocomplete import SgdbAutocompleteWorker
from vndb_manager import VndbReleaseImagesWorker, VndbSearchWorker
from ui.gamepad.hints import hint, IMAGE_PICKER_IMAGES, IMAGE_PICKER_RESULTS
from ui.gamepad.scaling import px
from ui.gamepad.spinner import LoadingSpinner

logger = logging.getLogger(__name__)

class GamepadImagePicker(QWidget):
    """Full-page, controller-driven cover/layout picker: search results first, then an image grid for the chosen game."""
    finished = Signal(dict)
    cancelled = Signal()
    search_edit_requested = Signal(str)
    hints_changed = Signal()

    ROLE_VERTICAL = "vertical"
    ROLE_HORIZONTAL = "horizontal"
    KEYS = {"navigate_up": Qt.Key_Up, "navigate_down": Qt.Key_Down, "navigate_left": Qt.Key_Left, "navigate_right": Qt.Key_Right}

    def __init__(self, parent=None):
        """Build the header, status line and the results and image grid pages."""
        super().__init__(parent)
        self.setObjectName("gamepadImagePicker")
        self.role = self.ROLE_VERTICAL
        self.source = "vndb"
        self.term = ""
        self._workers = []
        self._request = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(px(60), px(24), px(60), px(12))
        layout.setSpacing(px(12))
        # Title and search button
        header = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("gamepadDetailTitle")
        header.addWidget(self.title, 1)
        self.search_button = QPushButton()
        self.search_button.setObjectName("gamepadSecondaryButton")
        self.search_button.setFocusPolicy(Qt.NoFocus)
        self.search_button.clicked.connect(lambda: self.search_edit_requested.emit(self.term))
        header.addWidget(self.search_button)
        layout.addLayout(header)
        # Status line with a loading spinner while searching, fetching or saving
        status_row = QHBoxLayout()
        status_row.setSpacing(px(10))
        self.spinner = LoadingSpinner(20)
        status_row.addWidget(self.spinner, 0, Qt.AlignVCenter)
        self.status = QLabel()
        self.status.setObjectName("gamepadRowHelp")
        self.status.setWordWrap(True)
        status_row.addWidget(self.status, 1)
        layout.addLayout(status_row)

        # Results list and image grid pages
        self.stack = QStackedWidget()
        self.results_list = QListWidget()
        self.results_list.setObjectName("gamepadChoiceList")
        self.results_list.setIconSize(QSize(px(56), px(80)))
        self.results_list.itemActivated.connect(self._open_result)
        self.images_list = QListWidget()
        self.images_list.setObjectName("gamepadImageGrid")
        self.images_list.setViewMode(QListView.IconMode)
        self.images_list.setMovement(QListView.Static)
        self.images_list.setResizeMode(QListView.Adjust)
        self.images_list.setUniformItemSizes(True)
        self.images_list.setSpacing(px(10))
        self.images_list.itemActivated.connect(self._choose_image)
        self.stack.addWidget(self.results_list)
        self.stack.addWidget(self.images_list)
        layout.addWidget(self.stack, 1)

        # Escape and Backspace go back from any of them
        for widget in (self, self.results_list, self.images_list):
            widget.installEventFilter(self)

    def start(self, role, source, term):
        """Configure the picker for a cover or layout from a source and search for the term."""
        self.role = role
        self.source = source
        role_name = self.tr("Vertical cover") if role == self.ROLE_VERTICAL else self.tr("Horizontal layout")
        source_name = "VNDB" if source == "vndb" else "SteamGridDB"
        self.title.setText(f"{role_name} · {source_name}")
        if role == self.ROLE_VERTICAL:
            self.images_list.setIconSize(QSize(px(180), px(270)))
            self.images_list.setGridSize(QSize(px(204), px(294)))
        else:
            self.images_list.setIconSize(QSize(px(400), px(188)))
            self.images_list.setGridSize(QSize(px(424), px(212)))
        self.search(term)

    def search(self, term):
        """Search the source for games matching the term in the background."""
        self.term = term
        self.search_button.setText(self.tr("Search: {0}").format(term))
        self._cancel_workers()
        self.results_list.clear()
        self.images_list.clear()
        self.stack.setCurrentWidget(self.results_list)
        self.results_list.setFocus(Qt.OtherFocusReason)
        self.hints_changed.emit()
        # SteamGridDB needs an API key
        if self.source == "sgdb" and not SteamGridDbManager._get_api_key():
            self._set_status(self.tr("No SteamGridDB API key is set. Add your key in Settings to search SteamGridDB."))
            return
        self._set_status(self.tr("Searching…"), busy=True)
        request = self._next_request()
        if self.source == "vndb":
            worker = VndbSearchWorker(term)
            worker.results_ready.connect(lambda _term, results, _more: self._show_results(request, results))
        else:
            worker = SgdbAutocompleteWorker(term)
            worker.results_ready.connect(lambda _term, results: self._show_results(request, results))
        self._start_worker(worker)

    def _show_results(self, request, results):
        """List the matching games, unless a newer request replaced them."""
        if request != self._request:
            return
        self.results_list.clear()
        for result in results:
            title = result.get("title") or result.get("name") or self.tr("Unknown")
            item = QListWidgetItem(f"{title}\n{result.get('id', '')}")
            item.setData(Qt.UserRole, result)
            item.setSizeHint(QSize(0, px(96)))
            pixmap = QPixmap(result.get("local_temp_path", ""))
            if not pixmap.isNull():
                item.setIcon(QIcon(pixmap))
            self.results_list.addItem(item)
        if results:
            self.results_list.setCurrentRow(0)
            self._set_status(self.tr("Choose the matching game."))
        else:
            self._set_status(self.tr("No results. Press Y to change the search."))

    def _open_result(self, item):
        """Fetch the images of the chosen game and show the image grid."""
        if item is None:
            return
        result = item.data(Qt.UserRole)
        self.images_list.clear()
        self.stack.setCurrentWidget(self.images_list)
        self.images_list.setFocus(Qt.OtherFocusReason)
        self.hints_changed.emit()
        self._set_status(self.tr("Fetching images…"), busy=True)
        request = self._next_request()
        if self.source == "vndb":
            main_cover = (result.get("image") or {}).get("url")
            worker = VndbReleaseImagesWorker(result["id"], main_cover)
            worker.images_ready.connect(lambda images: self._show_images(request, result["id"], [dict(image, source_url=image.get("url", "")) for image in images]))
        else:
            worker = SteamGridDbImagesWorker(result["id"], result.get("name", ""), SteamGridDbManager._get_api_key())
            worker.images_ready.connect(lambda grids, heroes: self._show_images(request, result["id"], [dict(image, source_url=image.get("full_url", "")) for image in (grids if self.role == self.ROLE_VERTICAL else heroes)]))
        self._start_worker(worker)

    def _show_images(self, request, game_id, images):
        """Fill the image grid, unless a newer request replaced it."""
        if request != self._request:
            return
        icon_size = self.images_list.iconSize()
        self.images_list.clear()
        for image in images:
            pixmap = QPixmap(image.get("local_path", ""))
            if pixmap.isNull():
                continue
            item = QListWidgetItem(QIcon(pixmap.scaled(icon_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)), "")
            item.setData(Qt.UserRole, dict(image, game_id=game_id))
            self.images_list.addItem(item)
        if self.images_list.count():
            self.images_list.setCurrentRow(0)
            self._set_status(self.tr("Choose an image. A sets it as the {0}.").format(self.title.text().split(" · ")[0].lower()))
        else:
            self._set_status(self.tr("No images found for this game."))

    def _choose_image(self, item):
        """Save the chosen image into the covers folder and report its path."""
        if item is None:
            return
        image = item.data(Qt.UserRole)
        self._set_status(self.tr("Saving…"), busy=True)
        QApplication.processEvents()
        if self.source == "vndb":
            saved = SystemUtils.save_image_to_covers(image["local_path"], image["game_id"], self.role)
        else:
            game_id = f"sgdb{image['game_id']}"
            full_url = image.get("full_url", "")
            saved = SteamGridDbManager.download_full_image(full_url, game_id, self.role) if full_url else ""
            saved = saved or SystemUtils.save_image_to_covers(image["local_path"], game_id, self.role)
        if not saved:
            self._set_status(self.tr("Could not save the image. Please try another one."))
            return
        self._cancel_workers()
        if self.role == self.ROLE_VERTICAL:
            self.finished.emit({"cover_path": saved, "cover_source_url": image["source_url"]})
        else:
            self.finished.emit({"layout_path": saved, "layout_source_url": image["source_url"]})

    def back(self):
        """Return from the image grid to the results, or cancel the picker."""
        if self.stack.currentWidget() is self.images_list:
            self._next_request()
            self.stack.setCurrentWidget(self.results_list)
            self.results_list.setFocus(Qt.OtherFocusReason)
            self._set_status(self.tr("Choose the matching game."))
            self.hints_changed.emit()
        else:
            self._cancel_workers()
            self.cancelled.emit()

    def gamepad_hints(self):
        """Controller hints for the results or the image grid."""
        if self.stack.currentWidget() is self.images_list:
            return hint(IMAGE_PICKER_IMAGES)
        return hint(IMAGE_PICKER_RESULTS)

    def handle_gamepad_action(self, action):
        """Navigate the visible list, pick an item, go back or change the search."""
        current = self.stack.currentWidget()
        count = current.count() if isinstance(current, QListWidget) else 0
        if current is self.results_list and count and action in ("navigate_up", "navigate_down"):
            # The result list wraps from the bottom to the top and back.
            self.results_list.setCurrentRow((self.results_list.currentRow() + (-1 if action == "navigate_up" else 1)) % count)
        elif action in self.KEYS:
            QApplication.sendEvent(current, QKeyEvent(QEvent.KeyPress, self.KEYS[action], Qt.NoModifier))
        elif action == "accept" and current.currentItem():
            current.itemActivated.emit(current.currentItem())
        elif action == "back":
            self.back()
        elif action == "secondary_action":
            self.search_edit_requested.emit(self.term)

    def eventFilter(self, watched, event):
        """Go back with Escape or Backspace."""
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Escape, Qt.Key_Backspace):
            self.back()
            return True
        return super().eventFilter(watched, event)

    def _set_status(self, text, busy=False):
        """Show a status message above the list, with the spinner while busy."""
        self.status.setText(text)
        self.spinner.set_running(busy)

    def _next_request(self):
        """Start a new request id so older results are ignored."""
        self._request += 1
        return self._request

    def _start_worker(self, worker):
        """Run a worker owned by the application so it outlives this page."""
        worker.setParent(QApplication.instance())
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(lambda: self._workers.remove(worker) if worker in self._workers else None)
        self._workers.append(worker)
        worker.start()

    def _cancel_workers(self):
        """Ignore pending results and cancel every running worker."""
        self._next_request()
        self.spinner.stop()
        for worker in self._workers:
            worker.cancel()
