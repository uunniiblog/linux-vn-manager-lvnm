import subprocess
import os
import re
import ntpath
import shutil
import time
import config
import logging
from pathlib import Path
from system_utils import SystemUtils as MainSystemUtils

logger = logging.getLogger(__name__)

class LinuxSystemUtils:
    _afk_process = None
    _runtime_type = MainSystemUtils.get_runtime_type()
    # Processes that open windows with the game's environment but are never the game
    HELPER_PROCESSES = {"zenity", "yad", "kdialog", "conhost.exe", "cmd.exe", "start.exe", "wineconsole", "wineconsole.exe"}

    @staticmethod
    def is_wine_or_proton(pid):
        try:
            if LinuxSystemUtils._runtime_type == "flatpak":
                result = subprocess.run(
                    ["flatpak-spawn", "--host", "readlink", "-f", f"/proc/{pid}/exe"],
                    capture_output=True,
                    text=True,
                    timeout=2,
                )
                exe_path = result.stdout.strip()
            else:
                exe_path = os.readlink(f"/proc/{pid}/exe")

            logger.debug(exe_path)
            exe_name = os.path.basename(exe_path).lower()
            return "wine" in exe_name
        except Exception as e:
            logger.error(f"[ERROR] is_wine_or_proton failed: {e}")
            return False

    @staticmethod
    def get_window_list(utils, only_show_wine=False):
        """Returns a list of tuples: (title, window_id) using the detected DE utils."""
        if not utils: return []

        window_list = []
        try:
            window_ids = utils.get_all_window_ids()

            for wid in window_ids:
                try:
                    title = utils.get_window_name(wid)
                    if not title:
                        continue
                    
                    #logger.debug(f"get_window_list title {title}")
                    if only_show_wine:
                        pid_str = str(utils.get_window_pid(wid) or "")
                        if pid_str.isdigit() and LinuxSystemUtils.is_wine_or_proton(int(pid_str)):
                            window_list.append((title, wid))
                    else:
                        window_list.append((title, wid))
                except Exception:
                    continue
        except Exception:
            pass

        return window_list

    @staticmethod
    def get_process_environ(pid):
        """Gets environment variables using ps eww {pid} command"""
        try:
            result = subprocess.check_output(
                ["ps", "eww", str(pid)], 
                stderr=subprocess.DEVNULL, 
                text=True
            )
            return result
        except Exception:
            return ""

    @staticmethod
    def get_pid_by_name(process_name):
        """
        Extracts the filename and searches the process list.
        Matches the logic needed for Wine/Proton backslashes.
        """
        filename = os.path.basename(process_name).lower()
        my_pid = str(os.getpid()) # Get the PID of the tracker itself
        logger.debug(f"get_pid_by_name process: {process_name}")
        
        try:
            # -f: search full command line -i: ignore case, LC_ALL avoid mojibake errors
            output = subprocess.check_output(["pgrep", "-f", "-i", filename], text=True, env={**os.environ, "LC_ALL": "C.UTF-8"})
            pids = output.strip().splitlines()
            
            # Filter out our own PID so we don't track ourselves
            valid_pids = [p for p in pids if p != my_pid]
            
            if not valid_pids:
                return None

            # Look for the process
            for pid in reversed(valid_pids):
                try:
                    cmdline = LinuxSystemUtils.get_full_cmdline(pid)
                    logger.debug(f"cmdline {cmdline}, filename {filename}")
                    if rf"\{filename}" in cmdline.lower() or rf"/{filename}" in cmdline.lower():
                        logger.debug(f"Matched game PID: {pid} using cmdline: {cmdline[:60]}...")
                        return pid
                except: continue

            # Return the newest process
            logger.info(f"Fallback to newest PID: {valid_pids[-1]}")
            return valid_pids[-1]
        except subprocess.CalledProcessError:
            logger.error(f"pgrep failed for {filename}.")
            return None
        except Exception as e:
            logger.error(f"Error finding PID for {process_name}: {e}")
            return None

    @staticmethod
    def get_full_cmdline(pid):
        """Gets the full command line for a PID. Reads as bytes to handle non-UTF-8 Wine cmdlines."""
        # cmdline args are null-separated; decode with surrogateescape so no crash on bad bytes
        return LinuxSystemUtils._read_cmdline(pid).replace(b'\x00', b' ').decode('utf-8', errors='surrogateescape')

    @staticmethod
    def get_program(pid):
        """Gets the program a PID runs (argv[0]): a Linux path, or the Windows path for Wine processes. Keeps spaces in paths."""
        return LinuxSystemUtils._read_cmdline(pid).split(b'\x00')[0].decode('utf-8', errors='surrogateescape')

    @staticmethod
    def _read_cmdline(pid):
        """Reads /proc/<pid>/cmdline as bytes, on the host when running as a Flatpak."""
        try:
            if LinuxSystemUtils._runtime_type == "flatpak":
                result = subprocess.run(["flatpak-spawn", "--host", "cat", f"/proc/{pid}/cmdline"], capture_output=True, timeout=2)
                return result.stdout if result.returncode == 0 else b""
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                return f.read()
        except Exception:
            return b""

    @staticmethod
    def get_pids_with_env(pids, key, value):
        """Returns the PIDs whose environment contains key=value."""
        entry = f"{key}={value}"
        if not pids:
            # grep without files would read stdin
            return set()
        if LinuxSystemUtils._runtime_type == "flatpak":
            # One host call for every PID: -z splits environ on NUL, -x matches the whole entry
            files = [f"/proc/{pid}/environ" for pid in pids]
            result = subprocess.run(["flatpak-spawn", "--host", "grep", "-lsxzF", "--", entry, *files], capture_output=True, text=True, timeout=5)
            return {line.split("/")[2] for line in result.stdout.splitlines()}

        matches = set()
        for pid in pids:
            try:
                with open(f"/proc/{pid}/environ", "rb") as f:
                    if entry.encode() in f.read().split(b"\0"):
                        matches.add(pid)
            except OSError:
                continue
        return matches

    @staticmethod
    def is_helper_process(pid):
        """Checks the program name (Linux path or Windows path under Wine) against HELPER_PROCESSES."""
        program = LinuxSystemUtils.get_program(pid)
        is_helper = ntpath.basename(program).lower() in LinuxSystemUtils.HELPER_PROCESSES
        if is_helper:
            logger.debug(f"Skipping helper window process {pid}: {program}")
        return is_helper

    @staticmethod
    def get_all_pids_with_env(key, value):
        """Returns every running PID whose environment contains key=value."""
        if LinuxSystemUtils._runtime_type == "flatpak":
            # The sandbox can't list host PIDs, so let the host shell expand them
            script = 'grep -lsxzF -- "$1" /proc/[0-9]*/environ'
            result = subprocess.run(["flatpak-spawn", "--host", "sh", "-c", script, "sh", f"{key}={value}"], capture_output=True, text=True, timeout=5)
            return {line.split("/")[2] for line in result.stdout.splitlines()}

        return LinuxSystemUtils.get_pids_with_env([pid for pid in os.listdir("/proc") if pid.isdigit()], key, value)

    @staticmethod
    def _game_process_rank(pid):
        """Ranks a launch's processes for a gamescope session: Windows exe outside C:\\windows, then native programs, then Wine services."""
        program = LinuxSystemUtils.get_program(pid)
        name = ntpath.basename(program).lower()
        if not program or name in LinuxSystemUtils.HELPER_PROCESSES:
            return None
        if name.endswith(".exe"):
            return 0 if "\\windows\\" in program.lower() else 2
        return 1

    @staticmethod
    def find_process_by_env(key, value):
        """Gamescope session: there is no window list, so pick the launch's game process (its PID is used as the window ID)."""
        ranked = []
        for pid in LinuxSystemUtils.get_all_pids_with_env(key, value):
            rank = LinuxSystemUtils._game_process_rank(pid)
            if rank is not None:
                ranked.append((rank, int(pid)))
        if not ranked:
            return None

        rank, pid = max(ranked)
        logger.debug(f"find_process_by_env: {len(ranked)} process(es) with {key}, picked PID {pid} (rank {rank})")
        return str(pid)

    @staticmethod
    def find_window_by_env(utils, key, value, _process_name, _cmdline_hint=None):
        """Finds the newest window owned by a process launched with key=value, whatever its executable is called."""
        if not utils.has_window_list:
            pid = LinuxSystemUtils.find_process_by_env(key, value)
            return (pid, utils.get_window_name(pid)) if pid else (None, None)

        window_pids = {}
        for wid in utils.get_all_window_ids():
            pid = str(utils.get_window_pid(wid) or "")
            if pid.isdigit() and pid != "0":
                window_pids[wid] = pid

        marked_pids = LinuxSystemUtils.get_pids_with_env(set(window_pids.values()), key, value)
        candidates = [(int(pid), wid) for wid, pid in window_pids.items() if pid in marked_pids and not LinuxSystemUtils.is_helper_process(pid)]
        if not candidates:
            return None, None

        # Several windows from the launch (control bars, second windows): prefer the focused one, else the newest
        active = str(utils.get_active_window_id())
        pid, wid = next((c for c in candidates if str(c[1]) == active), max(candidates))
        logger.debug(f"find_window_by_env: {len(candidates)} window(s) with {key}, picked PID {pid} WID {wid}")
        return wid, utils.get_window_name(wid)

    @staticmethod
    def get_pids_by_name(process_name, cmdline_hint=None):
        """Returns ALL pids matching the search pattern"""
        filename = os.path.basename(process_name).lower()
        my_pid = str(os.getpid())
        pattern = cmdline_hint.lower() if cmdline_hint else filename
        pattern = re.escape(pattern)
        logger.debug(f"get_pids_by_name pattern: {pattern} (hint={cmdline_hint}, filename={filename})")

        cmd = ["pgrep", "-f", "-i", pattern]
        if LinuxSystemUtils._runtime_type == "flatpak":
            cmd = ["flatpak-spawn", "--host"] + cmd

        try:
            output = subprocess.check_output(cmd, text=True, env={**os.environ, "LC_ALL": "C.UTF-8"})
            pids = output.strip().splitlines()
            valid_pids = [p for p in pids if p != my_pid]
            return valid_pids
        except subprocess.CalledProcessError:
            logger.error(f"pgrep failed for {pattern}.")
            return []
        except Exception as e:
            logger.error(f"Error finding PIDs for {pattern}: {e}")
            return []

    @staticmethod
    def get_app_name_from_pid(pid):
        """Returns the executable name from a PID."""
        is_wine = LinuxSystemUtils.is_wine_or_proton(pid)
        
        name = ""
        if is_wine:
            name = LinuxSystemUtils.get_wine_process_name(pid)
        else:
            name = LinuxSystemUtils.get_process_name(pid)
            
        # Stip paths
        logger.debug(f"get_app_name_from_pid {name}")
        return ntpath.basename(name)

    @staticmethod
    def get_process_name(pid):
        """Returns the executable name from a PID for native applications."""
        try:
            # /proc/{pid}/exe is a symlink to the actual binary
            exe_path = os.readlink(f"/proc/{pid}/exe")
            return os.path.basename(exe_path)
        except (FileNotFoundError, PermissionError, OSError):
            pass

        try:
            # Fallback to reading the command line (cmdline)
            with open(f"/proc/{pid}/cmdline", "r") as f:
                # cmdline is null-separated, take the first part
                cmd = f.read().split('\0')[0]
                return os.path.basename(cmd)
        except Exception:
            pass

        return "Unknown"

    @staticmethod
    def get_wine_process_name(pid):
        """Extracts the Windows executable name from a Wine/Proton PID."""
        try:
            with open(f"/proc/{pid}/cmdline", "r") as f:
                # cmdline is separated by null bytes
                cmd_parts = f.read().split('\0')
            
            for part in cmd_parts:
                # Filter out empty strings and look for .exe
                clean_part = part.strip()
                if clean_part.lower().endswith(".exe"):
                    return clean_part
            
            # Fallback to the first argument if no .exe found
            return cmd_parts[0] if cmd_parts else "Unknown"
        except Exception:
            return "Unknown"

    @staticmethod
    def is_swayidle_installed():
        return shutil.which("swayidle") is not None

    @staticmethod
    def start_afk_daemon(timeout_seconds):
        """Launches the swayidle observer in the background."""
        if not LinuxSystemUtils.is_swayidle_installed():
            logger.error("[AFK] swayidle not found. AFK detection disabled.")
            return None

        # Clean up any leftover files
        if config.AFK_FILE.exists():
            config.AFK_FILE.unlink()

        cmd = [
            "swayidle", "-w",
            "timeout", str(timeout_seconds), f"date +%s > {config.AFK_FILE}",
            "resume", f"rm -f {config.AFK_FILE}"
        ]

        try:
            # We use Popen so it runs non-blocking in the background
            LinuxSystemUtils._afk_process = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            logger.info(f"AFK Observer started at Threshold: {timeout_seconds}s")
            return LinuxSystemUtils._afk_process
        except Exception as e:
            logger.error(f"[AFK] Failed to start swayidle: {e}")
            return None

    @staticmethod
    def stop_afk_daemon():
        """Kills the background swayidle process."""
        if LinuxSystemUtils._afk_process:
            LinuxSystemUtils._afk_process.terminate()
            LinuxSystemUtils._afk_process.wait()
            LinuxSystemUtils._afk_process = None
        
        if config.AFK_FILE.exists():
            config.AFK_FILE.unlink()

    @staticmethod
    def get_afk_status():
        """
        Returns (is_afk, idle_duration_seconds).
        duration is 0 if not AFK.
        """
        if not config.AFK_FILE.exists():
            return False, 0

        try:
            start_time = int(config.AFK_FILE.read_text().strip())
            return True, int(time.time() - start_time)
        except:
            return False, 0

    @staticmethod
    def get_gnome_extension_installer_path() -> Path:
        """Return the bundled GNOME Shell extension installer path."""
        return config.BASE_DIR / "assets" / "gnome_extension" / "install.sh"

    @staticmethod
    def install_gnome_shell_extension() -> str:
        """Install or update LVNM's user GNOME Shell extension."""
        if not MainSystemUtils.is_gnome_desktop():
            raise RuntimeError("The GNOME Shell extension can only be installed from a GNOME session.")

        installer = LinuxSystemUtils.get_gnome_extension_installer_path()
        if not installer.is_file():
            raise RuntimeError(f"GNOME Shell extension installer was not found: {installer}")

        try:
            result = subprocess.run(
                ["sh", str(installer)],
                capture_output=True,
                text=True,
                env=MainSystemUtils.get_clean_env(),
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(f"Could not run the GNOME Shell extension installer: {error}") from error

        if result.returncode != 0:
            details = (result.stderr or result.stdout).strip()
            raise RuntimeError(details or "The GNOME Shell extension installer failed.")

        logger.info(f"Installed GNOME Shell extension {config.GNOME_EXTENSION_UUID}")
        return result.stdout.strip()
