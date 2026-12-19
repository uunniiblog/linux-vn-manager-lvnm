import os
import logging
import config
from PySide6.QtCore import QObject, QTimer, Signal
from timetracker.system_utils import SystemUtils
from timetracker.tracker_service import TrackerService

logger = logging.getLogger(__name__)

class TrackingController(QObject):
    stats_received = Signal(dict)

    def __init__(self, main_window, process_path, save_interval=3, afk_timer=0, emulator_hint=None, log_name=None, launch_id=None):
        super().__init__()
        self.window = main_window # TODO: maybe raise visual error if tracking failed
        self.tracker = TrackerService()
        self.auto_timer = None
        self.target_process = os.path.basename(process_path)
        self.save_interval = save_interval
        self.afk_timer = afk_timer
        self.launch_attemps = 0
        # For emulated games, process path points to the emulator's binary
        self.emulator_hint = emulator_hint
        # Marker set in the game's launch environment, inherited by processes started by launcher exes
        self.launch_id = launch_id

        # For windows games use the process + file size
        # For emulated games platform + entry name
        if log_name:
            self.log_file_name = log_name
        else:
            self.log_file_name = f"{os.path.basename(process_path)}_{os.path.getsize(process_path)}"


    def start_auto_tracking(self):
        """Game launched by LVNM so find window through the launch id in its environment."""
        self._start_polling(self._attempt_auto_launch)

    def start_headless_tracking(self):
        """Game launched through headless cli. There is no launch id, so find its window by process name."""
        self._start_polling(self._attempt_headless_launch)

    def _start_polling(self, attempt):
        logger.info(f"Auto-tracking enabled for: {self.target_process}")
        self.launch_attemps = 0

        self.auto_timer = QTimer(self)
        self.auto_timer.timeout.connect(attempt)
        self.auto_timer.start(2000)

    def _next_attempt(self):
        """Counts an attempt; False once the 20 attempts are used up."""
        if self.launch_attemps > 20:
            logger.error(f"Could not find {self.target_process} after 20 attempts. Timetracker DISABLED")
            self.auto_timer.stop()
            return False

        self.launch_attemps += 1
        logger.debug(f"Looking for {self.target_process} window {self.launch_attemps}/20...")
        return True

    def _attempt_auto_launch(self):
        if not self._next_attempt():
            return

        # Matches any window whose process carries this launch's marker, so launcher exes that start the game under another name work too
        wid, title = SystemUtils.find_window_by_env(self.tracker.desktop_utils, config.LAUNCH_ID_ENV, self.launch_id, self.target_process, self.emulator_hint)
        self._start_if_found(wid, title)

    def _attempt_headless_launch(self):
        if not self._next_attempt():
            return

        pids = SystemUtils.get_pids_by_name(self.target_process, cmdline_hint=self.emulator_hint)
        if not pids:
            logger.warning(f"PID not found. Attempt {self.launch_attemps}/20...")
            return

        logger.debug(f"Detected PIDs: {pids}. Looking for Window ID...")
        wid, title = self.tracker.desktop_utils.find_window_by_pid(pids, self.target_process)
        self._start_if_found(wid, title)

    def _start_if_found(self, wid, title):
        logger.debug(f"wid {wid}, title {title}")
        if title and wid:
            self.auto_timer.stop()
            logger.info(f"Success! Found Window: {title}")
            self.tracker.start_tracking(wid, title, self.target_process, log_file=self.log_file_name, save_interval=self.save_interval, afk_timer=self.afk_timer, launch_id=self.launch_id)
            if self.tracker.worker:
                self.tracker.worker.stats_updated.connect(self.stats_received.emit)

    def stop_tracking(self):
        logger.info(f"Stopping tracking for {self.target_process}")
        
        # Stop timer
        if self.auto_timer:
            self.auto_timer.stop()
            self.auto_timer.deleteLater()
            self.auto_timer = None
        
        if self.tracker and self.tracker.worker:
            try:
                self.tracker.worker.stats_updated.disconnect()
            except (TypeError, RuntimeError):
                pass

        self.tracker.stop_tracking()

    def start_manual_tracking(self, wid, title):
        logger.info(f"Start Manual tracking for {wid}")
        # self.tracker = TrackerService()
        self.tracker.start_tracking(wid, title, None, log_file=self.log_file_name, save_interval=self.save_interval, afk_timer=self.afk_timer)
        if self.tracker.worker:
            self.tracker.worker.stats_updated.connect(self.stats_received.emit)
