import os
import re
import json
import shlex
import shutil
import logging
import config
import time
import uuid
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from datetime import datetime
from collections import deque
from model.game_card import GameCard
from execution_manager import ExecutionManager
from prefix_manager import PrefixManager
from settings_manager import SettingsManager
from system_utils import SystemUtils

logger = logging.getLogger(__name__)

class LauncherBaseGame(ABC):
    PREFIXES_DATA = Path(config.PREFIXES_DATA)
    GAME_DATA = Path(config.GAMES_DATA)

    def __init__(self, name: str, card_override: GameCard = None):
        self.name = name
        self.game: GameCard = card_override
        self.prefix_info: dict = None
        self.env: dict = {}
        self.cmd: list = []
        self.process = None
        self.launch_id = uuid.uuid4().hex
        self.logs = deque(maxlen=2000)
        self.settings = SettingsManager()

    @abstractmethod
    def run(self, is_headless: bool = False) -> bool: ...

    @abstractmethod
    def is_running(self) -> bool: ...

    @abstractmethod
    def stop(self, running_prefix_count: int = 1): ...

    def load_data(self):
        """Loads game and prefix data into the instance."""
        # Only fetch from the json if we didn't provide a card manually
        if not self.game:
            self.game = self._get_game_card(self.name)

        if not self.game:
            raise ValueError(f"Game '{self.name}' not found in registry.")

        self.prefix_info = self._get_prefix_info(self.game.prefix)
        if not self.prefix_info:
            raise ValueError(f"Prefix for {self.name} not found.")
        if not self.game.path or not os.path.isfile(self.game.path):
            raise ValueError(f"Path for {self.name} not found.")

    def _get_game_card(self, name: str):
        if not self.GAME_DATA.exists():
            return None
        with open(self.GAME_DATA, "r", encoding="utf-8") as f:
            data = json.load(f)
            if name in data:
                return GameCard.from_dict(name, data[name])
        return None

    def _get_prefix_info(self, prefix_name: str):
        return PrefixManager.resolve_prefix_info(prefix_name)

    def apply_launch_id(self):
        """Marks the launch environment so the timetracker can find windows of every process the game starts."""
        self.env[config.LAUNCH_ID_ENV] = self.launch_id

    def env_without_launch_id(self) -> dict:
        """Environment for helper processes (scripts, upscaler) that must not be mistaken for the game."""
        return {key: value for key, value in self.env.items() if key != config.LAUNCH_ID_ENV}

    def apply_gamescope(self, cmd: list) -> list:
        """Wraps a command with gamescope if enabled"""
        if self.game.gamescope.enabled.lower() == "true" and shutil.which("gamescope"):
            gs_params = self.game.gamescope.parameters.split()
            return ["gamescope"] + gs_params + ["--"] + cmd
        return cmd

    def apply_pre_launch_args(self, cmd: list) -> list:
        """Prepends pre-launch wrapper args."""
        if self.game.pre_launch_args.strip():
            pre_args = shlex.split(self.game.pre_launch_args.strip())
            return pre_args + cmd
        return cmd

    def apply_game_arguments(self, cmd: list, posix: bool = False) -> list:
        """Appends per-game arguments"""
        if self.game.arguments.strip():
            extra_args = shlex.split(self.game.arguments.strip(), posix=posix)
            return cmd + extra_args
        return cmd

    def run_external_script(self, script_path: str):
        """Executes a script in a fully detached state."""
        if not script_path or not os.path.exists(script_path.split()[0]):
            logger.error(f"run_external_script script_path: {script_path}")
            return

        logger.info(f"Executing external script: {script_path}")

        try:
            cmd = ["bash"] + shlex.split(script_path)
            logger.debug(f"run_external_script raw input : '{script_path}'")
            logger.debug(f"run_external_script shlex tokens: {shlex.split(script_path)}")
            logger.debug(f"run_external_script final cmd  : {cmd}")

            # Remove LD_PRELOAD to avoid issues with steam. Should not be needed for scripts
            env = self.env
            env.pop("LD_PRELOAD", None)

            ExecutionManager.run_detached(cmd, self.env_without_launch_id(), cwd=getattr(self, "game_dir", None), suppress_stdout=False)
        except Exception as e:
            logger.error(f"Failed to launch script {script_path}: {e}")

    def _wait_for_process_then_run_script(self, script_path: str, target_process: str, cmdline_hint: str = None):
        """Calls _poll_for_window_and_execute to poll until the game window is opened then runs the script"""
        from timetracker.x11_utils import X11Utils

        is_proton_wayland = self.env.get("PROTON_ENABLE_WAYLAND") == "1"

        def on_found(wid, title):
            if wid:
                time.sleep(0.5)
            self.run_external_script(script_path)

        # X11 window tracking can't see Proton's Wayland windows: wait for the game process instead
        fallback_check = (lambda utils: isinstance(utils, X11Utils) and self.is_running()) if is_proton_wayland else None
        self._poll_for_window_and_execute(target_process, on_found, cmdline_hint=cmdline_hint, fallback_check=fallback_check, label="pre_launch_script_wait")

    def _launch_linux_rt_upscaler(self, target_process: str, cmdline_hint: str = None):
        """Calls _poll_for_window_and_execute to poll until the game window is opened then attaches linux-rt-upscaler to it."""
        upscale_params = self.game.rtUpscaler.parameters
        upscale_path = SystemUtils.get_upscaler_path()
        if not upscale_path:
            logger.error("_launch_linux_rt_upscaler: linux-rt-upscaler not found. Install it with 'pipx install linux-rt-upscaler'.")
            return

        def on_found(wid, title):
            cmd = [upscale_path, "--target-title-regex", f"^{re.escape(title)}$"] + shlex.split(upscale_params)
            logger.info(f"_launch_linux_rt_upscaler: Launching linux-rt-upscaler: {shlex.join(cmd)}.")

            proc = ExecutionManager.run(cmd, self.env_without_launch_id(), wait=False, cwd=self.game_dir, log_callback=self._add_log_line, detached=True)
            exit_code = proc.wait()
            if exit_code != 0:
                logger.error(f"_launch_linux_rt_upscaler: linux-rt-upscaler exited with code {exit_code}, see the game log for its output.")

        self._poll_for_window_and_execute(target_process, on_found, cmdline_hint=cmdline_hint, label="launch_linux_rt_upscaler")

    def _poll_for_window_and_execute(self, target_process: str, on_found, cmdline_hint: str = None, 
            max_attempts: int = 20, poll_interval: float = 2.0, fallback_check=None, label: str = "poll"):
        """
        Spawns a background thread that polls for a window owned by target_process, then calls on_found.
        ``fallback_check(utils)`` returning True also counts as found, for windows the desktop utils can't see.
        """
        from timetracker.system_utils import SystemUtils as TimeTrackUtils
        from timetracker.utils_factory import get_desktop_utils

        def _poll():
            # Created here so connecting to the desktop doesn't delay the game launch
            utils = get_desktop_utils()
            for attempt in range(1, max_attempts + 1):
                logger.info(f"{label}: Waiting for game process... attempt {attempt}/{max_attempts}")

                if fallback_check and fallback_check(utils):
                    logger.info(f"{label}: Fallback condition met after {attempt} attempt(s).")
                    time.sleep(2)
                    on_found(None, None)
                    return

                pids = TimeTrackUtils.get_pids_by_name(target_process, cmdline_hint=cmdline_hint)
                wid, title = utils.find_window_by_pid(pids, target_process) if pids else (None, None)
                # Launcher exes start the real game under another name: match any window whose process carries this launch's marker
                if not wid:
                    wid, title = TimeTrackUtils.find_window_by_env(utils, config.LAUNCH_ID_ENV, self.launch_id, target_process, cmdline_hint)
                if wid and title:
                    logger.info(f"{label}: Window detected '{title}' (WID: {wid}) after {attempt} attempt(s).")
                    on_found(wid, title)
                    return

                time.sleep(poll_interval)

            logger.error(f"{label}: Game process not found after {max_attempts} attempts. Action NOT executed.")

        threading.Thread(target=_poll, daemon=True, name=label).start()

    def _add_log_line(self, line):
        """Callback used by ExecutionManager"""
        self.logs.append(f"{datetime.today().strftime('%Y-%m-%d %H:%M:%S')} - {line}")

    def get_full_log(self):
        """Returns the entire buffer as a single string for a UI text box"""
        return "\n".join(self.logs)

    def _run_game_process(self, cmd, env, **kwargs):
        """Launch the main game process with optional desktop integration."""
        from taskbar_audio_entry import TaskbarAudioEntry

        taskbar_audio = TaskbarAudioEntry(self)
        taskbar_audio.prepare()
        try:
            self.process = ExecutionManager.run(cmd, env, **kwargs)
        except Exception:
            taskbar_audio.launch_failed()
            raise
        taskbar_audio.started()
        return self.process
