import json
import logging
import ntpath
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
import config
from settings_manager import SettingsManager

logger = logging.getLogger(__name__)

class MagpieManager:
    # Magpie scaling using profile matching while it runs
    PROFILE_PREFIX = "LVNM - "
    PROCESS_NAME = "Magpie.exe"
    # Profile keys describing which window a profile is for; everything else are scaling settings copied from the base profile
    RULE_KEYS = ("name", "packaged", "pathRule", "classNameRule", "launcherPath", "autoScale", "launchParameters")
    AUTO_SCALE = {"fullscreen": 1, "windowed": 2}
    BACKUP_SUFFIX = ".lvnm-bak"

    # Serialises config writes and Magpie restarts between the pre-launch sync and the window watcher
    _lock = threading.RLock()

    # ----- Magpie location -----

    @staticmethod
    def get_exe() -> str:
        """Configured Magpie.exe, or "" when unset or missing."""
        path = str(SettingsManager().get(config.USER_CONF_MAGPIE_PATH, "") or "").strip().strip('"')
        return path if path and os.path.isfile(path) else ""

    @classmethod
    def is_configured(cls) -> bool:
        return bool(cls.get_exe())

    @classmethod
    def get_config_path(cls, exe: str = None) -> Path | None:
        """config.json next to Magpie.exe in portable mode, otherwise the one in %LOCALAPPDATA%."""
        exe = exe or cls.get_exe()
        if not exe:
            return None
        portable = Path(exe).parent / "config" / "config.json"
        if portable.is_file():
            return portable
        local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local_app_data) / "Magpie" / "config" / "v5" / "config.json"

    @classmethod
    def _load_config(cls) -> dict | None:
        path = cls.get_config_path()
        if not path or not path.is_file():
            return None
        try:
            with open(path, "r", encoding="utf-8-sig") as file:
                data = json.load(file)
        except (OSError, ValueError) as error:
            logger.error(f"Could not read Magpie config {path}: {error}")
            return None
        if not isinstance(data.get("profiles"), list) or not data["profiles"]:
            logger.error(f"Magpie config {path} has no profiles. Start Magpie once so it creates its config.")
            return None
        return data

    @classmethod
    def _write_config(cls, data: dict):
        path = cls.get_config_path()
        backup = path.with_name(path.name + cls.BACKUP_SUFFIX)
        if not backup.exists():
            shutil.copy2(path, backup)
            logger.info(f"Backed up Magpie config to {backup}")
        temp = path.with_name(path.name + ".lvnm-new")
        with open(temp, "w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=4)
        os.replace(temp, path)

    # ----- profiles -----

    @classmethod
    def profile_name(cls, game_name: str) -> str:
        return cls.PROFILE_PREFIX + game_name

    @classmethod
    def list_profiles(cls) -> list[str]:
        """Names of the user's Magpie profiles that can be copied, without the default profile and LVNM's own."""
        data = cls._load_config()
        if not data:
            return []
        names = [str(profile.get("name", "")) for profile in data["profiles"][1:]]
        return [name for name in names if name and not name.startswith(cls.PROFILE_PREFIX)]

    @classmethod
    def _build_profile(cls, profiles: list, card, window_path: str, window_class: str) -> dict:
        base = profiles[0]
        if card.magpie.base_profile:
            base = next((profile for profile in profiles[1:] if profile.get("name") == card.magpie.base_profile), None)
            if base is None:
                logger.warning(f"Magpie profile '{card.magpie.base_profile}' not found, copying Magpie's default profile for {card.name}")
                base = profiles[0]
        profile = {
            "name": cls.profile_name(card.name),
            "packaged": False,
            "pathRule": window_path,
            "classNameRule": window_class,
            "launcherPath": "",
            "autoScale": cls.AUTO_SCALE.get(card.magpie.auto_scale, 1),
            "launchParameters": "",
        }
        profile.update({key: value for key, value in base.items() if key not in cls.RULE_KEYS})
        return profile

    @classmethod
    def sync_profile(cls, card, window_path: str, window_class: str) -> bool:
        """Write the game's profile if it is missing or out of date, then make sure Magpie runs. False on failure."""
        with cls._lock:
            data = cls._load_config()
            if not data:
                return False
            profiles = data["profiles"]
            own_name = cls.profile_name(card.name)
            wanted = cls._build_profile(profiles, card, window_path, window_class)

            def stale(profile):
                # Our old copy, and LVNM profiles of other games for the same window (games sharing an emulator)
                name = str(profile.get("name", ""))
                same_window = profile.get("pathRule") == window_path and profile.get("classNameRule") == window_class
                return name == own_name or (name.startswith(cls.PROFILE_PREFIX) and same_window)

            # Magpie uses the first matching profile, so ours goes right after the default one
            new_profiles = [profiles[0], wanted] + [profile for profile in profiles[1:] if not stale(profile)]
            if new_profiles == profiles:
                logger.debug(f"Magpie profile '{own_name}' is up to date")
                return cls.ensure_running()

            logger.info(f"Writing Magpie profile '{own_name}' for {window_path} (class {window_class})")
            data["profiles"] = new_profiles
            return cls._rewrite_and_restart(data)

    @classmethod
    def remove_profile(cls, game_name: str) -> bool:
        """Remove the game's LVNM profile if there is one."""
        with cls._lock:
            data = cls._load_config()
            if not data:
                return False
            own_name = cls.profile_name(game_name)
            profiles = [profile for profile in data["profiles"] if profile.get("name") != own_name]
            if len(profiles) == len(data["profiles"]):
                return True
            logger.info(f"Removing Magpie profile '{own_name}'")
            was_running = cls.is_running()
            data["profiles"] = profiles
            return cls._rewrite_and_restart(data, start=was_running)

    @classmethod
    def _rewrite_and_restart(cls, data: dict, start: bool = True) -> bool:
        if not cls.stop():
            logger.error("Magpie could not be stopped, so its config was not changed. Is it running as administrator?")
            return False
        try:
            cls._write_config(data)
        except OSError as error:
            logger.error(f"Could not write Magpie config: {error}")
            return False
        return cls.start() if start else True

    # ----- Magpie process -----

    @classmethod
    def _magpie_pids(cls) -> list[str]:
        from timetracker.windows_system_utils import WindowsSystemUtils
        return WindowsSystemUtils.get_pids_by_name(cls.PROCESS_NAME)

    @classmethod
    def is_running(cls) -> bool:
        return bool(cls._magpie_pids())

    @classmethod
    def start(cls) -> bool:
        """Start Magpie in the tray. Run from its own folder: it looks for its portable config there."""
        exe = cls.get_exe()
        if not exe:
            return False
        env = {key: value for key, value in os.environ.items() if key != config.LAUNCH_ID_ENV}
        try:
            subprocess.Popen(
                [exe, "-t"], cwd=str(Path(exe).parent), env=env, close_fds=True,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        except OSError as error:
            logger.error(f"Could not start Magpie '{exe}': {error}")
            return False
        logger.info("Started Magpie in the tray")
        return True

    @classmethod
    def ensure_running(cls) -> bool:
        return True if cls.is_running() else cls.start()

    @classmethod
    def stop(cls, timeout: float = 5.0) -> bool:
        """Close Magpie, forcing it after a moment. True once no Magpie process is left."""
        pids = cls._magpie_pids()
        if not pids:
            return True
        logger.info("Stopping Magpie to update its config")
        flags = subprocess.CREATE_NO_WINDOW
        for pid in pids:
            subprocess.run(["taskkill", "/PID", pid], capture_output=True, creationflags=flags)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not cls._magpie_pids():
                return True
            time.sleep(0.25)
        for pid in cls._magpie_pids():
            subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True, creationflags=flags)
        time.sleep(0.5)
        return not cls._magpie_pids()

    # ----- detected windows -----

    _windows_lock = threading.Lock()

    @classmethod
    def get_detected_window(cls, game_name: str) -> tuple[str, str] | None:
        """(exe path, window class) found for the game on an earlier launch."""
        entry = cls._load_windows().get(game_name)
        if entry and entry.get("path") and entry.get("class"):
            return entry["path"], entry["class"]
        return None

    @classmethod
    def set_detected_window(cls, game_name: str, window_path: str, window_class: str):
        with cls._windows_lock:
            windows = cls._load_windows()
            windows[game_name] = {"path": window_path, "class": window_class}
            path = Path(config.MAGPIE_WINDOWS_DATA)
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as file:
                json.dump(windows, file, ensure_ascii=False, indent=4)

    @staticmethod
    def _load_windows() -> dict:
        path = Path(config.MAGPIE_WINDOWS_DATA)
        if not path.is_file():
            return {}
        try:
            with open(path, "r", encoding="utf-8") as file:
                data = json.load(file)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError) as error:
            logger.error(f"Could not read {path}: {error}")
            return {}

    # ----- launch integration -----

    @classmethod
    def apply_for_launch(cls, launcher, target_process: str, cmdline_hint: str = None):
        """
        Called by the Windows launchers once the game process started.
        Writes the profile from the window found last time right away, then watches for the game's window
        and rewrites the profile if the window turned out different.
        """
        card = launcher.game
        if not cls.is_configured():
            if card.magpie.enabled:
                logger.warning(f"Magpie is enabled for {card.name} but Magpie.exe is not set in Settings.")
            return

        if not card.magpie.enabled:
            threading.Thread(target=cls.remove_profile, args=(card.name,), daemon=True, name="magpie_remove").start()
            return

        def sync_known_window():
            known = cls.get_detected_window(card.name)
            if known:
                cls.sync_profile(card, *known)
            else:
                logger.info(f"Magpie: waiting for the window of {card.name} to create its profile")

        threading.Thread(target=sync_known_window, daemon=True, name="magpie_sync").start()

        def on_found(wid, _title):
            # Launchers and config dialogs show up first sometimes: give the game a moment and prefer whatever window of the launch is in front
            time.sleep(2)
            window = cls._pick_launch_window(launcher.launch_id, wid)
            if not window:
                logger.warning(f"Magpie: could not read the window of {card.name}")
                return
            window_path, window_class = window
            if cls.get_detected_window(card.name) != (window_path, window_class):
                logger.info(f"Magpie: detected window of {card.name}: {window_path} (class {window_class})")
                cls.set_detected_window(card.name, window_path, window_class)
                cls.sync_profile(card, window_path, window_class)

        launcher._poll_for_window_and_execute(target_process, on_found, cmdline_hint=cmdline_hint, label="magpie_window")

    @staticmethod
    def _pick_launch_window(launch_id: str, found_wid) -> tuple[str, str] | None:
        from timetracker.win32_api import Win32Api
        from timetracker.windows_system_utils import WindowsSystemUtils

        api = Win32Api()
        wid = found_wid
        foreground = api.get_foreground_window()
        launch_pids = WindowsSystemUtils.get_launch_pids(launch_id) or set()
        if foreground and api.get_window_pid(foreground) in launch_pids:
            wid = foreground
        if not wid:
            return None
        wid = int(wid)
        window_path = api.get_process_image_path(api.get_window_pid(wid))
        window_class = api.get_window_class(wid)
        if not window_path or not window_class:
            return None
        return ntpath.normpath(window_path), window_class
