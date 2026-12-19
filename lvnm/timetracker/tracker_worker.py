import time
import datetime
import os
import threading
import logging
import config
from PySide6.QtCore import QThread, Signal
from timetracker.system_utils import SystemUtils
from timetracker.log_manager import LogManager

logger = logging.getLogger(__name__)

class TrackerWorker(QThread):
    log_message = Signal(str)
    stats_updated = Signal(dict)

    def __init__(self, window_id, app_name, process_name, desktop_utils, log_file, refresh_interval=60, save_interval=3, afk_timer=0, gamescope_ses=False, launch_id=None):
        super().__init__()

        self.app_name = app_name
        self.utils = desktop_utils
        self.target_window_id = window_id
        self.process_name = process_name
        self.log_file_name = log_file
        self.launch_id = launch_id
        # (active window, belongs to this launch) for the last window checked in is_game_focused
        self._launch_focus = (None, False)
        # TEMPORARY: gamescope focus/overlay/input debug logging, remove after testing
        self.gamescope_debug = None
        if type(desktop_utils).__name__ == "GamescopeUtils":
            from timetracker.gamescope_debug import GamescopeDebug
            self.gamescope_debug = GamescopeDebug(launch_id)

        # Find executable
        if self.target_window_id and not self.process_name:
            logger.debug(f"Start Manually tracking for {window_id}")
            active_pid = self.utils.get_window_pid(self.target_window_id)
            logger.debug(f"Found PID {active_pid}")
            self.process_name = SystemUtils.get_app_name_from_pid(active_pid)
            logger.debug(f'Found process_name {self.process_name}')
            self.app_name = self.process_name
        
        if not self.target_window_id and not gamescope_ses:
            logger.error(f"Could not find Application window ID for: {app_name}")
            return

        # Initialize the LogManager
        self.logger = LogManager()

        self.refresh_interval = int(refresh_interval)
        self.save_interval = int(save_interval) * 60
        self.afk_timer = int(afk_timer) * 60
        self.existence_interval = 5
        
        self.running = True
        self.session_line_exists = False

        # Internal counters
        self.total_playtime = 0
        self.session_playtime = 0
        self.session_start = datetime.datetime.now()
    
    def is_window_open(self):
        """
        Checks if any open window matches the target window id.
        If not search by process name to find the new PID and WID.
        """
        try:
            # Get all IDs again
            all_ids = self.utils.get_all_window_ids()
            if str(self.target_window_id) in {str(wid) for wid in all_ids}:
                return True

            # Look for windows with env var launch_id we gave to the game
            if self.launch_id:
                new_wid, new_title = SystemUtils.find_window_by_env(self.utils, config.LAUNCH_ID_ENV, self.launch_id, self.process_name)
                if new_wid:
                    logger.info(f"New tracking window found by launch id for {self.app_name} - {self.process_name} - {new_wid}: {new_title}")
                    self.target_window_id = new_wid
                    # Save the session under the game's title rather than the launcher's
                    self.app_name = new_title
                    return True
                return False

            # Game not launched by LVNM look up new PIDs by process name
            new_pid = SystemUtils.get_pids_by_name(self.process_name)
            if new_pid:
                new_wid = self.utils.find_window_by_pid(new_pid, self.process_name)
                if new_wid and new_wid[0]:
                    logger.info(f"New tracking window found for {self.app_name} - {self.process_name} - {self.target_window_id}")
                    self.target_window_id = new_wid[0]
                    return True

            return False
        except Exception as e:
            logger.error(f"Error checking window status: {e}")
            return False

    def is_game_focused(self):
        """ Checks if target ID is focused, or another window of the same launch (control bars, second windows) """
        # TEMPORARY: gamescope focus/overlay/input debug logging, remove after testing
        if self.gamescope_debug:
            self.gamescope_debug.poll()

        target_id = self.target_window_id
        if not target_id:
            return False

        active_id = self.utils.get_active_window_id()
        if str(active_id) == str(target_id):
            return True
        if not self.launch_id or not active_id:
            return False

        # Read the active window's process environment only when the active window changes
        if self._launch_focus[0] != active_id:
            pid = str(self.utils.get_window_pid(active_id) or "")
            belongs = pid.isdigit() and pid in SystemUtils.get_pids_with_env({pid}, config.LAUNCH_ID_ENV, self.launch_id)
            self._launch_focus = (active_id, belongs)
            if belongs:
                logger.debug(f"Active window {active_id} is another window of {self.app_name}, counting it as focused")
        return self._launch_focus[1]
    
    def run(self):
        """ Main loop logic to calculate active window focus """
        # Load previous total playtime
        # Scan daily logs for this specific app's history
        self.total_playtime = self.logger.get_total_app_playtime(self.log_file_name)
        logger.debug(f"Starting tracking for: {self.app_name} - {self.process_name} - {self.target_window_id}")
        logger.debug(f"Starting playtime: {self.logger.format_duration(self.total_playtime)}")

        # Launch swayidle afk detection
        if self.afk_timer > 0:
            SystemUtils.start_afk_daemon(self.afk_timer)
        
        was_afk = False
        is_afk = False

        last_tick = time.monotonic()
        last_log_update = last_tick
        last_save_time = last_tick
        last_afk_check = 0
        last_existence_check = 0
        last_unfocused_check = 0
        window_currently_open = True

        # Accumulator for sub-second precision
        accumulator = 0.0

        while self.running:
            now = time.monotonic()
            delta = now - last_tick
            last_tick = now
            accumulator += delta

            # Afk Check (Every 4.5 seconds)
            if now - last_afk_check >= 4.5:
                # AFK check
                is_afk, idle_time = SystemUtils.get_afk_status()

                if is_afk and not was_afk:
                    logger.debug("Status: AFK (Tracking paused)")
                    was_afk = True
                elif not is_afk and was_afk:
                    logger.debug("Status: Resumed (Back from AFK)")
                    was_afk = False

                last_afk_check = now

            # Existence check (Every minute)
            if now - last_existence_check >= self.existence_interval:
                window_currently_open = self.is_window_open()
                last_existence_check = time.monotonic()
                
            # Increment timer every second if focused and not AFK
            if accumulator >= 1.0:
                seconds_passed = int(accumulator)

                if window_currently_open and not is_afk:
                    if self.is_game_focused():
                        self.total_playtime += seconds_passed
                        self.session_playtime += seconds_passed

                    # Update Data to signal
                    now_dt = datetime.datetime.now()
                    self.stats_updated.emit({
                        "session_length": self.logger.format_duration(int((now_dt - self.session_start).total_seconds())),
                        "session_playtime": self.logger.format_duration(self.session_playtime),
                        "total_playtime": self.logger.format_duration(self.total_playtime)
                    })

                # Keep the fractional remainder
                accumulator -= seconds_passed

            # UI logging
            if self.refresh_interval > 0 and (now - last_log_update) >= self.refresh_interval and window_currently_open and not is_afk:
                logger.debug(f"{self.app_name} - Session playtime: {self.logger.format_duration(self.session_playtime)}")
                logger.debug(f"{self.app_name} - Total playtime: {self.logger.format_duration(self.total_playtime)}")
                last_log_update = now

            # Periodic Save
            if self.save_interval > 0 and (now - last_save_time) >= self.save_interval and window_currently_open and not is_afk:
                self._trigger_log_save()
                last_save_time = now

            # Small sleep to reduce CPU usage
            time.sleep(0.1)

        # Stop swayidle
        SystemUtils.stop_afk_daemon()
        # Persist session on exit
        self._trigger_log_save(is_final=True)

    def _trigger_log_save(self, is_final=False):
        now = datetime.datetime.now()
        
        # Prepare the data packet for the LogManager
        session_data = {
            'start': self.session_start,
            'end': now,
            'duration': int((now - self.session_start).total_seconds()),
            'active_time': self.session_playtime,
            'app': self.log_file_name,
            'title': self.app_name,
            'status': "Manual",
            'tags': ""
        }

        # Save to file
        log_file = self.logger.save_session(session_data, is_update=self.session_line_exists)
        self.session_line_exists = True
            
        if is_final:
            session_length = int((now - self.session_start).total_seconds())
            logger.info(f"Session Length: {self.logger.format_duration(session_length)} Session Playtime: {self.logger.format_duration(self.session_playtime)} Total Playtime: {self.logger.format_duration(self.total_playtime)}")
            logger.info(f"Final session saved to {log_file.name}")
        else:
            logger.info(f"Progress autosaved to {log_file.name}")

    def stop(self):
        self.running = False

class GamescopeWorker(TrackerWorker):
    def __init__(self, target_pid, app_name, process_name, desktop_utils, log_file, refresh_interval=60, save_interval=3, afk_timer=0, launch_id=None):
        # Pass None for window_id to the parent class
        super().__init__(None, app_name, process_name, desktop_utils, log_file, refresh_interval, save_interval, afk_timer, gamescope_ses=True, launch_id=launch_id)
        self.target_pid = target_pid

    def is_window_open(self):
        """
        Just check if the PID is still alive.
        """
        try:
            if self.target_pid and os.path.exists(f"/proc/{self.target_pid}"):
                return True
            
            # If the original PID died, look for another process from the same launch, or by name when LVNM didn't launch the game
            if self.launch_id:
                new_pid, _name = SystemUtils.find_window_by_env(self.utils, config.LAUNCH_ID_ENV, self.launch_id, self.process_name)
            else:
                new_pid = SystemUtils.get_pid_by_name(self.process_name)
            if new_pid:
                self.target_pid = new_pid
                return True
                
            return False
        except Exception as e:
            logger.error(f"Error checking process status: {e}")
            return False

    def is_game_focused(self):
        """
        If the game is open, it is true
        """
        # TEMPORARY: gamescope focus/overlay/input debug logging, remove after testing
        self.gamescope_debug.poll()
        return True