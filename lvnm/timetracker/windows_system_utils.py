"""Native Windows process discovery and idle detection for time tracking."""
import logging
import ntpath
import os
import threading
from timetracker.win32_api import Win32Api

logger = logging.getLogger(__name__)

class WindowsSystemUtils:
    _api = None
    _afk_timeout_seconds = 0
    _launches = {}
    _launches_lock = threading.Lock()

    @classmethod
    def _get_api(cls):
        if cls._api is None:
            cls._api = Win32Api()
        return cls._api

    @staticmethod
    def is_wine_or_proton(_pid):
        return False

    @staticmethod
    def get_window_list(utils, only_show_wine=False):
        if not utils or only_show_wine:
            return []

        windows = []
        for wid in utils.get_all_window_ids():
            try:
                title = utils.get_window_name(wid)
                if title:
                    windows.append((title, wid))
            except OSError:
                continue
        return windows

    @classmethod
    def get_pids_by_name(cls, process_name, cmdline_hint=None):
        target_name = ntpath.basename(str(process_name)).casefold()
        if not target_name:
            return []

        target_path = cls._normalise_path(cmdline_hint) if cmdline_hint else ""
        matches = []
        try:
            processes = cls._get_api().enum_processes()
        except OSError as error:
            logger.error(f"Could not enumerate Windows processes: {error}")
            return []

        for process in processes:
            if str(process.get("name", "")).casefold() != target_name:
                continue
            pid = int(process.get("pid") or 0)
            if not pid or pid == os.getpid():
                continue
            if target_path:
                image_path = cls._normalise_path(
                    cls._get_api().get_process_image_path(pid)
                )
                if image_path and image_path != target_path:
                    continue
            matches.append(str(pid))
        return matches

    @classmethod
    def get_pid_by_name(cls, process_name):
        pids = cls.get_pids_by_name(process_name)
        return pids[-1] if pids else None

    @classmethod
    def get_process_name(cls, pid):
        numeric_pid = int(pid)
        image_path = cls._get_api().get_process_image_path(numeric_pid)
        if image_path:
            return ntpath.basename(image_path)

        try:
            for process in cls._get_api().enum_processes():
                if int(process.get("pid") or 0) == numeric_pid:
                    return str(process.get("name") or "Unknown")
        except OSError:
            pass
        return "Unknown"

    @classmethod
    def get_app_name_from_pid(cls, pid):
        return ntpath.basename(cls.get_process_name(pid))

    @classmethod
    def get_full_cmdline(cls, pid):
        return cls._get_api().get_process_image_path(int(pid))

    @staticmethod
    def get_process_environ(_pid):
        return ""

    # ----- launch tracking -----
    # Windows can't read another process's environment, so the launch id can't be found in the game's
    # processes like on Linux. Instead LVNM registers the process it started under the launch id and
    # every process it starts is counted as part of the launch: through a job object, and through
    # parent PIDs for processes that escape the job.

    @classmethod
    def register_launch(cls, launch_id, pid):
        """Remember the process LVNM started for a launch, so launcher exes can be followed to the game."""
        if not launch_id or not pid:
            return
        job = None
        try:
            job = cls._get_api().create_job_for_process(int(pid))
        except OSError as error:
            logger.debug(f"Could not create a job object for PID {pid}: {error}")
        if job is None:
            logger.debug(f"PID {pid} could not be added to a job object, following it through parent PIDs only")
        with cls._launches_lock:
            cls._launches[launch_id] = {"job": job, "pids": {int(pid)}}
        logger.debug(f"Registered launch {launch_id} with PID {pid}")

    @classmethod
    def unregister_launch(cls, launch_id):
        with cls._launches_lock:
            launch = cls._launches.pop(launch_id, None)
        if launch and launch["job"]:
            cls._get_api().close_handle(launch["job"])

    @classmethod
    def get_launch_pids(cls, launch_id):
        """Live PIDs of every process started by a launch: the job's processes plus descendants of known PIDs."""
        with cls._launches_lock:
            launch = cls._launches.get(launch_id)
            if not launch:
                return None
            try:
                processes = cls._get_api().enum_processes()
            except OSError as error:
                logger.error(f"Could not enumerate Windows processes: {error}")
                return set(launch["pids"])

            known = set(launch["pids"])
            if launch["job"]:
                try:
                    known.update(cls._get_api().get_job_pids(launch["job"]))
                except OSError as error:
                    logger.debug(f"Could not read job processes for launch {launch_id}: {error}")

            # Adopt children of known PIDs until nothing new is found. A child keeps its parent's PID
            # after the parent exits, so a launcher that quits right away still leads to the game.
            alive = {process["pid"]: process["parent_pid"] for process in processes}
            changed = True
            while changed:
                changed = False
                for pid, parent_pid in alive.items():
                    if pid not in known and parent_pid in known:
                        known.add(pid)
                        changed = True

            # Forget exited processes so their PIDs can't be reused by unrelated programs
            launch["pids"] = {pid for pid in known if pid in alive}
            return set(launch["pids"])

    @classmethod
    def get_pids_with_env(cls, pids, _key, value):
        """PIDs among pids that belong to the launch registered under value."""
        launch_pids = cls.get_launch_pids(value)
        if not launch_pids:
            return set()
        return {str(pid) for pid in pids if str(pid).isdigit() and int(pid) in launch_pids}

    @classmethod
    def find_window_by_env(cls, utils, _key, value, process_name, cmdline_hint=None):
        """Find a window of any process of the launch, falling back to the process name for unregistered launches."""
        launch_pids = cls.get_launch_pids(value) if value else None
        if launch_pids:
            wid, title = utils.find_window_by_pid([str(pid) for pid in launch_pids], process_name)
            if wid:
                return wid, title
        if launch_pids is None:
            pids = cls.get_pids_by_name(process_name, cmdline_hint=cmdline_hint)
            return utils.find_window_by_pid(pids, process_name) if pids else (None, None)
        return None, None

    @staticmethod
    def is_swayidle_installed():
        return False

    @classmethod
    def start_afk_daemon(cls, timeout_seconds):
        cls._afk_timeout_seconds = max(0, int(timeout_seconds))
        return None

    @classmethod
    def stop_afk_daemon(cls):
        cls._afk_timeout_seconds = 0

    @classmethod
    def get_afk_status(cls):
        if cls._afk_timeout_seconds <= 0:
            return False, 0
        try:
            idle_seconds = int(cls._get_api().get_idle_seconds())
        except OSError as error:
            logger.error(f"Could not query Windows idle time: {error}")
            return False, 0
        if idle_seconds < cls._afk_timeout_seconds:
            return False, 0
        return True, idle_seconds

    @staticmethod
    def _normalise_path(path):
        if not path:
            return ""
        return ntpath.normcase(ntpath.normpath(str(path)))
