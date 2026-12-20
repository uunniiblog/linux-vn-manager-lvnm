import os
import re
import glob
import sys
import platform
import subprocess
import shutil
import filecmp
import json
import config
import logging
import urllib.request
import threading
from pathlib import Path
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QUrl, QStandardPaths
from PySide6.QtGui import QDesktopServices
from steam_manager import SteamManager
from settings_manager import SettingsManager
from platform_profile import IS_WINDOWS

logger = logging.getLogger(__name__)

class SystemUtils:
    
    GSTREAMER_PACKAGES = [
        "gstreamer", 
        "gst-plugins-ugly", 
        "gst-plugins-good", 
        "gst-plugins-base-libs", 
        "gst-plugins-base", 
        "gst-plugins-bad", 
        "gst-plugins-bad-libs", 
        "gst-plugin-pipewire", 
        "gst-libav"
    ]

    @staticmethod
    def get_clean_env():
        clean_env = os.environ.copy()

        # Restore original LD_LIBRARY_PATH 
        if "LD_LIBRARY_PATH_ORIG" in clean_env:
            base_ld_path = clean_env.get("LD_LIBRARY_PATH_ORIG", "")
        else:
            base_ld_path = clean_env.get("LD_LIBRARY_PATH", "")

        # Aggressively strip out any accidental bundle leaks globally
        if base_ld_path:
            paths = base_ld_path.split(":")
            clean_paths = [p for p in paths if not any(
                seg in p for seg in ("/tmp/_MEI", "/tmp/.mount_", "_internal")
            )]
            if clean_paths:
                clean_env["LD_LIBRARY_PATH"] = ":".join(clean_paths)
            else:
                clean_env.pop("LD_LIBRARY_PATH", None)
        else:
            clean_env.pop("LD_LIBRARY_PATH", None)

        # Clear development/bootstrap tracking contexts completely
        clean_env.pop("LD_LIBRARY_PATH_ORIG", None)
        clean_env.pop("OLD_LD_LIBRARY_PATH", None)
        clean_env.pop("PYTHONHOME", None)
        clean_env.pop("PYTHONPATH", None)
        clean_env.pop("_PYI_ARCHIVE_FILE", None)
        # Qt plugin env vars leaked
        clean_env.pop("QT_PLUGIN_PATH", None)
        clean_env.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
        clean_env.pop("QT_QPA_PLATFORM", None)
        clean_env.pop("QT_QPA_FONTDIR", None)

        appdir = os.environ.get("APPDIR")
        if appdir:
            # Add tools in PATH so utilities can easily discover bundled binaries
            bundled_tools = str(Path(appdir) / "usr" / "bin" / "tools")
            clean_env["PATH"] = f"{bundled_tools}:{clean_env.get('PATH', '')}"


        return clean_env

    @staticmethod
    def get_system_info() -> dict:
        """Gathers core system, OS, and hardware information."""
        clean_env = SystemUtils.get_clean_env()

        if IS_WINDOWS:
            return {
                "app_version": getattr(config, "VERSION", "Unknown"),
                "os": platform.platform(),
                "kernel": platform.release(),
                "desktop_environment": "Windows",
                "session_type": "Windows",
                "cpu": platform.processor() or "Unknown CPU",
                "gpu": "Unknown GPU",
            }

        info = {
            "app_version": getattr(config, "VERSION", "Unknown"),
            "os": "Unknown Linux",
            "kernel": platform.release(),
            "desktop_environment": os.environ.get("XDG_CURRENT_DESKTOP", "Unknown"),
            "session_type": os.environ.get("XDG_SESSION_TYPE", "Unknown"),
            "cpu": "Unknown CPU",
            "gpu": "Unknown GPU"
        }

        # Get OS Name
        os_release_path = Path("/etc/os-release")
        host_os_release = Path("/run/host/etc/os-release")
        if SystemUtils.get_runtime_type() == "flatpak" and host_os_release.exists():
            os_release_path = host_os_release
        try:
            with os_release_path.open() as f:
                for line in f:
                    if line.startswith("PRETTY_NAME="):
                        info["os"] = line.split("=")[1].strip().strip('"')
                        break
        except FileNotFoundError:
            pass

        # Get CPU Model
        try:
            with open("/proc/cpuinfo") as f:
                for line in f:
                    if line.startswith("model name"):
                        info["cpu"] = line.split(":")[1].strip()
                        break
        except FileNotFoundError:
            pass

        # Get GPU Model (requires pciutils/lspci)
        if shutil.which("lspci"):
            try:
                result = subprocess.run(["lspci"], capture_output=True, text=True, env=clean_env)
                gpus = [
                    line.split(":")[-1].strip() 
                    for line in result.stdout.split("\n") 
                    if "VGA compatible controller" in line or "3D controller" in line
                ]
                if gpus:
                    info["gpu"] = " | ".join(gpus)
            except Exception:
                pass

        return info

    @staticmethod
    def init_software_config():
        """Fill system info"""
        if IS_WINDOWS:
            config.GAMESCOPE_INSTALLED = False
            config.VULKAN_INSTALLED = False
            config.UMU_RUN_INSTALLED = False
            config.WINETRICKS_INSTALLED = False
            config.RT_UPSCALING_INSTALLED = False
            return
        appdir = os.environ.get("APPDIR")

        if appdir:
            tools_dir = Path(appdir) / "usr" / "bin" / "tools"
            umu_available = (tools_dir / "umu-run").exists()
            winetricks_available = (tools_dir / "winetricks").exists()
        else:
            umu_available = bool(shutil.which("umu-run"))
            winetricks_available = bool(shutil.which("winetricks"))

        # Update the config module variables
        config.GAMESCOPE_INSTALLED = bool(shutil.which("gamescope"))
        config.VULKAN_INSTALLED = False
        config.UMU_RUN_INSTALLED = umu_available
        config.WINETRICKS_INSTALLED = winetricks_available
        config.RT_UPSCALING_INSTALLED = bool(SystemUtils.get_upscaler_path())

    @staticmethod
    def get_software_support() -> dict:
        """Checks for necessary binaries, tools, and libraries."""
        if IS_WINDOWS:
            return {
                "vulkan_support": False,
                "gamescope": False,
                "gamescope_version": None,
                "umu_run": False,
                "umu_run_version": None,
                "winetricks": False,
                "winetricks_version": None,
                "gstreamer_packages": {pkg: False for pkg in SystemUtils.GSTREAMER_PACKAGES},
                "upscale": False,
                "upscale_version": None,
            }
        clean_env = SystemUtils.get_clean_env()
        appdir = os.environ.get("APPDIR")

        gamescope_path = shutil.which("gamescope")
        umu_path = SystemUtils.get_tool_path("umu-run")
        winetricks_path = SystemUtils.get_tool_path("winetricks")
        upscale_path = SystemUtils.get_upscaler_path()

        # When running as AppImage, bundled tools are always available (unless build failed)
        # Fall back to system check when running from source/dev
        if appdir:
            tools_dir = Path(appdir) / "usr" / "bin" / "tools"
            umu_available = (tools_dir / "umu-run").exists()
            winetricks_available = (tools_dir / "winetricks").exists()
        else:
            umu_available = bool(shutil.which("umu-run"))
            winetricks_available = bool(shutil.which("winetricks"))

        support = {
            "vulkan_support": SystemUtils._check_vulkan(clean_env),
            "gamescope": bool(gamescope_path),
            "gamescope_version": SystemUtils._get_tool_version(gamescope_path, env=clean_env) if bool(gamescope_path) else None,
            "umu_run": umu_available,
            "umu_run_version": SystemUtils._get_tool_version(umu_path, env=clean_env) if umu_available else None,
            "winetricks": winetricks_available,
            "winetricks_version": SystemUtils._get_tool_version(winetricks_path, env=clean_env) if winetricks_available else None,
            "gstreamer_packages": {},
            "upscale": bool(upscale_path),
            "upscale_version": SystemUtils._get_tool_version(upscale_path, env=clean_env) if bool(upscale_path) else None
        }

        support["gstreamer_packages"] = SystemUtils._installed_packages(SystemUtils.GSTREAMER_PACKAGES)

        return support

    @staticmethod
    def _get_tool_version(tool_path: str, version_flag: str = "--version", env=None) -> str | None:
        """Runs `tool_path version_flag` and extracts it from the output."""
        if env is None:
            env = SystemUtils.get_clean_env()
        try:
            result = subprocess.run(
                [tool_path, version_flag],
                capture_output=True, text=True, env=env, timeout=5
            )

            output = f"{result.stdout or ''}\n{result.stderr or ''}".strip()
            if not output:
                return None
            match = re.search(r"\d+(?:\.\d+){1,3}", output)
            if match:
                return match.group(0)

            # Winetricks
            match = re.search(r"\b\d{6,8}\b", output)
            if match:
                return match.group(0)
            return output.splitlines()[0][:40]
        except Exception as e:
            logger.debug(f"Failed to get version for {tool_path}: {e}")
            return None

    @staticmethod
    def _check_vulkan(env=None) -> bool:
        if env is None:
            env = SystemUtils.get_clean_env()
        if shutil.which("vulkaninfo"):
            try:
                result = subprocess.run(["vulkaninfo"], capture_output=True, env=env)
                return result.returncode == 0
            except Exception:
                pass
        try:
            result = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True, env=env)
            return "libvulkan.so" in result.stdout
        except Exception:
            return False


    # Flatpak runtimes don't expose their packages through the host's package database: probe a representative plugin of each.
    # The KDE runtime supplies base/good/bad and the optional codecs-extra extension supplies the restricted codecs.
    GSTREAMER_FLATPAK_PLUGINS = {
        "gstreamer": "coreelements",
        "gst-plugins-base": "playback",
        "gst-plugins-base-libs": "audioconvert",
        "gst-plugins-good": "autodetect",
        "gst-plugins-bad": "videoparsersbad",
        "gst-plugins-bad-libs": "mpegtsdemux",
        "gst-plugins-ugly": "x264",
        "gst-plugin-pipewire": "pipewire",
        "gst-libav": "libav",
    }

    @staticmethod
    def _installed_packages(packages: list, env=None) -> dict:
        """Returns {package: installed} with one command for all packages: each check costs seconds on slow CPUs."""
        if env is None:
            env = SystemUtils.get_clean_env()
        try:
            if SystemUtils.get_runtime_type() == "flatpak":
                if not shutil.which("gst-inspect-1.0"):
                    return {pkg: False for pkg in packages}
                # Without arguments gst-inspect lists every plugin as "plugin:  feature: description"
                output = subprocess.run(["gst-inspect-1.0"], capture_output=True, text=True, env=env).stdout
                plugins = {line.split(":", 1)[0].strip() for line in output.splitlines() if ":" in line}
                return {pkg: SystemUtils.GSTREAMER_FLATPAK_PLUGINS.get(pkg) in plugins for pkg in packages}

            if shutil.which("pacman"):
                # Prints the installed ones; the missing ones only produce errors
                installed = set(subprocess.run(["pacman", "-Qq", *packages], capture_output=True, text=True, env=env).stdout.split())
                return {pkg: pkg in installed for pkg in packages}
            if shutil.which("dpkg-query"):
                output = subprocess.run(["dpkg-query", "-W", "-f=${Package} ${Status}\\n", *packages], capture_output=True, text=True, env=env).stdout
                installed = {line.split()[0] for line in output.splitlines() if line.endswith(" installed")}
                return {pkg: pkg in installed for pkg in packages}
            if shutil.which("rpm"):
                output = subprocess.run(["rpm", "-q", "--qf", "%{NAME}\\n", *packages], capture_output=True, text=True, env=env).stdout
                # Missing ones print "package <name> is not installed"
                installed = {line for line in output.splitlines() if " " not in line}
                return {pkg: pkg in installed for pkg in packages}
        except Exception as e:
            logger.debug(f"Package check failed: {e}")
        return {pkg: False for pkg in packages}

    @staticmethod
    def print_diagnostic_report():
        """Helper to print a nicely formatted console report."""
        # The report is only logged at debug level, and its checks run many slow commands
        if not logger.isEnabledFor(logging.DEBUG):
            return

        def run_diagnostic():
            logger.debug("="*50)
            logger.debug(" LVNM SYSTEM DIAGNOSTICS")
            logger.debug("="*50)
            sys_info = SystemUtils.get_system_info()
            logger.debug("--- System Information ---")
            logger.debug(f"App Version : {sys_info['app_version']}")
            logger.debug(f"OS          : {sys_info['os']}")
            logger.debug(f"Kernel      : {sys_info['kernel']}")
            logger.debug(f"Desktop     : {sys_info['desktop_environment']} ({sys_info['session_type']})")
            logger.debug(f"CPU         : {sys_info['cpu']}")
            logger.debug(f"GPU         : {sys_info['gpu']}")

            software = SystemUtils.get_software_support()
            config.VULKAN_INSTALLED = software["vulkan_support"]
            logger.debug("--- Software & Compatibility ---")

            gamescope_ver = f" (v{software['gamescope_version']})" if software.get('gamescope_version') else ""
            upscale_ver = f" (v{software['upscale_version']})" if software.get('upscale_version') else ""
            umu_ver = f" (v{software['umu_run_version']})" if software.get('umu_run_version') else ""
            winetricks_ver = f" (v{software['winetricks_version']})" if software.get('winetricks_version') else ""

            logger.debug(f"Vulkan Support       : {'✅ Yes' if software['vulkan_support'] else '❌ No'}")
            logger.debug(f"Gamescope            : {'✅ Installed' if software['gamescope'] else '❌ Missing'}{gamescope_ver}")
            logger.debug(f"linux-rt-upscaler    : {'✅ Installed' if software['upscale'] else '❌ Missing'}{upscale_ver}")
            logger.debug(f"Umu-run              : {'✅ Installed' if software['umu_run'] else '❌ Missing'}{umu_ver}")
            logger.debug(f"Winetricks           : {'✅ Installed' if software['winetricks'] else '❌ Missing'}{winetricks_ver}")

            logger.debug("--- GStreamer Packages ---")
            for pkg, installed in software['gstreamer_packages'].items():
                status = "✅" if installed else "❌"
                logger.debug(f"{status} {pkg}")
            logger.debug("="*50)

        threading.Thread(target=run_diagnostic, daemon=True).start()

    @staticmethod
    def get_latest_release_info() -> tuple[str, str]:
        """Fetches the latest official release tag and URL from GitHub."""
        try:
            # The /latest endpoint automatically filters out pre-releases like 'Continuous Build'
            api_url = config.LVNM_API_URL + "/latest"
            req = urllib.request.Request(api_url)
            
            with urllib.request.urlopen(req, timeout=5) as response:
                data = json.loads(response.read().decode())
                logger.debug(f"Newest LVNM version {data.get("tag_name")}")
                return data.get("tag_name"), data.get("html_url")
        except Exception as e:
            logger.error(f"Update check failed: {e}")
            return None, None

    @staticmethod
    def move_directory_contents(old_path, new_path):
        """Moves all files and folders from old_path to new_path."""
        old_dir = Path(old_path)
        new_dir = Path(new_path)

        if not old_dir.exists() or not old_dir.is_dir():
            logger.info(f"Source directory {old_dir} does not exist. Nothing to move.")
            return True

        if old_dir.resolve() == new_dir.resolve():
            logger.info("Old and new paths are the exact same. Skipping move.")
            return True

        try:
            for item in old_dir.iterdir():
                target_path = new_dir / item.name
                if target_path.exists():
                    logger.warning(f"Target {target_path} already exists. Skipping")
                    continue

                # Move the item (file or folder)
                shutil.move(str(item), str(target_path))
                logger.debug(f"Moved {str(item)} to {str(target_path)}")

            logger.info(f"Successfully moved contents from {old_dir} to {new_dir}")
            return True
        except Exception as e:
            logger.error(f"Critical error moving files from {old_dir} to {new_dir}: {e}")
            return False
    
    @staticmethod
    def move_file(old_file, target_path):
        shutil.move(str(old_file), str(target_path))

    @staticmethod
    def rename_folder(old_path, new_path) -> bool:
        try:
            if old_path.exists():
                if new_path.exists():
                    logger.error(f"Target folder {new_path} already exists on disk.")
                    return False
                
                shutil.move(str(old_path), str(new_path))
                logger.info(f"Folder renamed from {old_path} to {new_path}")
                return True
        except Exception as e:
            logger.error(f"Physical folder rename failed: {e}")
            return False

    @staticmethod
    def get_extension(filename: str) -> str:
        """Returns the extension (including dot) from a path or URL."""
        return Path(filename).suffix

    @staticmethod
    def get_runtime_type() -> str:
        """Returns the runtime environment type."""
        if IS_WINDOWS:
            return "windows"
        if os.environ.get("FLATPAK_ID") or Path("/.flatpak-info").exists():
            return "flatpak"
        if os.environ.get("APPDIR"):
            return "appimage"
        return "dev"

    @staticmethod
    def is_desktop_environment(name: str) -> bool:
        """Match a desktop session name such as GNOME, KDE or Gamescope."""
        desktop = (
            os.environ.get("XDG_CURRENT_DESKTOP")
            or os.environ.get("XDG_SESSION_DESKTOP")
            or os.environ.get("DESKTOP_SESSION")
            or ""
        )
        return name.upper() in desktop.upper()

    @staticmethod
    def is_gnome_desktop() -> bool:
        return SystemUtils.is_desktop_environment("GNOME")

    @staticmethod
    def get_firejail_path() -> str | None:
        """Returns the Firejail executable path when it is installed."""
        return shutil.which("firejail")

    @staticmethod
    def apply_ui_zoom(zoom_factor: float):
        """
        Applies a global font-based zoom to the entire application.
        1.0 = Normal, 1.2 = 20% larger, etc.
        """
        app = QApplication.instance()
        if not app:
            return

        # Fetch the current global font
        font = app.font()
        
        # Determine a reasonable base size if none is set (usually 9 or 10)
        # We use pointSizeF to allow for smooth fractional scaling
        base_size = 10 
        font.setPointSizeF(base_size * zoom_factor)
        
        # Apply it globally. All widgets will resize their layouts to fit this text.
        app.setFont(font)

        # from ui.main_window import MainWindow
        # # Then find the MainWindow instance and update sidebar
        # from ui.main_window import MainWindow
        # for widget in app.topLevelWidgets():
        #     if isinstance(widget, MainWindow):
        #         widget.update_sidebar_font()
        #         break

    @staticmethod
    def browse_files(path: str):
        if not path:
            logger.error(f"Path does not exist: {path}")
            raise ValueError(f"Path does not exist: {path}")

        # Get the directory containing the file
        if os.path.isdir(path):
            folder_path = os.path.abspath(path)
        else:
            folder_path = os.path.dirname(os.path.abspath(path))

        if os.path.exists(folder_path):
            runtime = SystemUtils.get_runtime_type()
            if runtime == "appimage":
                # running from appimage
                clean_env = SystemUtils.get_clean_env()
                clean_env.pop("LD_LIBRARY_PATH", None)
                logger.debug("browse_files using xdg-open")
                subprocess.Popen(["xdg-open", folder_path], env=clean_env)
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(folder_path))
        else:
            logger.error(f"Path does not exist: {folder_path}")
            raise ValueError(f"Path does not exist: {folder_path}")

    @staticmethod
    def open_url(url: str):
        """Open external URLs"""
        runtime = SystemUtils.get_runtime_type()
        if runtime == "appimage":
            clean_env = SystemUtils.get_clean_env()
            # Completely clear LD_LIBRARY_PATH so the host system opens the browser safely
            clean_env.pop("LD_LIBRARY_PATH", None)
            logger.debug(f"open_url using xdg-open for: {url}")
            try:
                subprocess.Popen(["xdg-open", url], env=clean_env)
            except Exception as e:
                logger.error(f"Failed to execute xdg-open: {e}")
        else:
            QDesktopServices.openUrl(QUrl(url))

    @staticmethod
    def get_cover_path(cover_path: str = "", vndb_id: str = "") -> str:
        """
        Searches for a cover image matching cover_path or the VNDB ID in the covers directory.
        Returns the absolute path as a string if found, otherwise an empty string.
        """
        if cover_path and Path(cover_path).exists():
            return cover_path

        if not vndb_id:
            return ""

        settings = SettingsManager()
        covers_dir = Path(settings.get(config.USER_CONF_COVERS_PATH, config.COVERS_DIR))
        if not covers_dir.exists():
            return ""

        # Search for any file extension matching the VNDB ID
        matches = list(covers_dir.glob(f"{vndb_id}-*_p.*"))
        if not matches:
            # SteamGridDB automatic and advanced covers use sgdb<ID>_p.<ext>.
            matches = list(covers_dir.glob(f"{vndb_id}_p.*"))
        if not matches:
            # fallback check for original naming without _p to not break current covers
            matches = list(covers_dir.glob(f"{vndb_id}.*"))
        
        if matches:
            return str(matches[0].absolute())
        
        return ""

    @staticmethod
    def save_image_to_covers(temp_path: str, vndb_id: str, role: str) -> str:
        """
        Image saving for Vertical Covers and Horizontal Layouts.
        - role "vertical" -> suffix '_p'
        - role "horizontal" -> suffix '_horizontal'
        Returns the final absolute path as a string.
        """
        if not temp_path or not vndb_id:
            return ""

        temp_file = Path(temp_path)
        if not temp_file.exists():
            logging.warning(f"Temp image not found at: {temp_path}")
            return ""

        dest_dir = Path(SettingsManager().get(config.USER_CONF_COVERS_PATH, config.COVERS_DIR))
        dest_dir.mkdir(parents=True, exist_ok=True)

        # Determine suffix based on role
        suffix = "_p" if role == "vertical" else "_horizontal"
        image_name = Path(temp_path).stem
        final_filename = f"{vndb_id}-{image_name}{suffix}{temp_file.suffix}"
        final_path = dest_dir / final_filename

        try:
            shutil.copy2(temp_path, final_path)
            return str(final_path)
        except Exception as e:
            logging.error(f"Failed to copy image to covers folder: {e}")
            return ""

    @staticmethod
    def delete_covers_in_folder(folder_path: str, extensions: dict):
        """Delete all files in folder"""
        deleted = 0
        for pattern in extensions:
            for file_path in glob.glob(os.path.join(folder_path, pattern)):
                try:
                    os.remove(file_path)
                    deleted += 1
                    logger.debug(f"Deleted cover: {file_path}")
                except Exception as e:
                    logger.error(f"Failed to delete cover {file_path}: {e}")
                    raise RuntimeError(f"Failed to delete cover {file_path}: {e}")

    @staticmethod
    def are_files_identical(path1: str, path2: str) -> bool:
        """Checks if two files are bitwise identical."""
        if not path1 or not path2:
            return False
        p1, p2 = Path(path1), Path(path2)
        if not p1.exists() or not p2.exists():
            return False
        return filecmp.cmp(p1, p2, shallow=False)

    @staticmethod
    def get_default_terminal():
        term_options = [
            "x-terminal-emulator", "gnome-terminal", "konsole", 
            "xfce4-terminal", "alacritty", "kitty", "xterm"
        ]
        for t in term_options:
            if shutil.which(t):
                return t

    @staticmethod
    def get_session_type():
        """x11 or wayland"""
        session = os.environ.get("XDG_SESSION_TYPE", "x11").lower()
        logger.debug(f"session_type {session}")
        return session

    @staticmethod
    def get_mainscreen_resolution_xrandr():
        """ Returns main screen resolution"""
        try:
            out = subprocess.check_output(
                ["xrandr", "--listmonitors"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
        except Exception:
            return None

        for line in out.splitlines():
            # 0: +*DP-1 3840/597x2160/336+3200+0  DP-1
            # 1: +DP-2 3200/597x1800/336+0+0  DP-2
            if "*" in line:
                # Extract the WIDTHxHEIGHT before the slash/mm part
                m = re.search(r"(\d+)/\d+x(\d+)/\d+", line)
                if m:
                    logger.debug(f"{int(m.group(1))}, {int(m.group(2))}")
                    return int(m.group(1)), int(m.group(2))
        
        return None

    @staticmethod
    def get_mainscreen_resolution_qt() -> tuple[int, int] | None:
        """Estimate screen pixels from Qt when the compositor mode is unavailable."""
        app = QApplication.instance()
        screen = app.primaryScreen() if app else None
        if not screen:
            return None

        size = screen.size()
        scale = screen.devicePixelRatio()
        if size.width() <= 0 or size.height() <= 0 or scale <= 0:
            return None

        resolution = round(size.width() * scale), round(size.height() * scale)
        logger.debug(f"Qt screen estimate: {size.width()}x{size.height()} at {scale}x -> {resolution[0]}x{resolution[1]}")
        return resolution

    @staticmethod
    def get_mainscreen_resolution_kscreen() -> tuple[int, int] | None:
        """Read KDE's active output mode, which is independent of desktop scaling."""
        command = ["flatpak-spawn", "--host", "kscreen-doctor", "-j"] if SystemUtils.get_runtime_type() == "flatpak" else ["kscreen-doctor", "-j"]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=5, check=True)
            outputs = json.loads(result.stdout).get("outputs", [])
        except (OSError, subprocess.SubprocessError, ValueError, TypeError) as error:
            logger.debug(f"KScreen monitor lookup unavailable: {error}")
            return None

        active = [output for output in outputs if output.get("connected") and output.get("enabled", True)]
        if not active:
            return None
        primary = min(active, key=lambda output: output.get("priority") or float("inf"))
        mode = next((mode for mode in primary.get("modes", []) if mode.get("id") == primary.get("currentModeId")), None)
        size = mode.get("size", {}) if mode else {}
        width, height = size.get("width"), size.get("height")
        if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
            return None
        logger.debug(f"KScreen primary mode: {width}x{height} at scale {primary.get('scale')}")
        return width, height

    @staticmethod
    def _parse_edid_resolution(edid_bytes: bytes) -> tuple[int, int] | None:
        """Read the preferred pixel size from EDID's first detailed timing."""
        if len(edid_bytes) < 72 or edid_bytes[:8] != b'\x00\xff\xff\xff\xff\xff\xff\x00':
            return None
        width = ((edid_bytes[58] >> 4) << 8) | edid_bytes[56]
        height = ((edid_bytes[61] >> 4) << 8) | edid_bytes[59]
        return (width, height) if width > 0 and height > 0 else None

    @staticmethod
    def get_mainscreen_resolution_flatpak_edid() -> tuple[int, int] | None:
        """Read the primary output's EDID on the host when Flatpak hides sysfs."""
        app = QApplication.instance()
        screen = app.primaryScreen() if app else None
        output_name = screen.name() if screen else ""
        if not output_name or not re.fullmatch(r"[A-Za-z0-9_.-]+", output_name):
            return None

        script = 'for file in /sys/class/drm/card*-"$1"/edid; do if [ -r "$file" ]; then cat "$file"; exit 0; fi; done; exit 1'
        try:
            result = subprocess.run(["flatpak-spawn", "--host", "sh", "-c", script, "sh", output_name], capture_output=True, timeout=5, check=True)
        except (OSError, subprocess.SubprocessError) as error:
            logger.debug(f"Host EDID lookup unavailable for {output_name}: {error}")
            return None

        resolution = SystemUtils._parse_edid_resolution(result.stdout)
        if resolution:
            logger.debug(f"Host EDID for {output_name}: {resolution[0]}x{resolution[1]}")
        return resolution

    @staticmethod
    def get_mainscreen_resolution() -> tuple[int, int]:
        """
        Return the primary monitor's pixel resolution from EDID or display tools.
        Flatpak tries KDE's active mode, host EDID, then a Qt estimate.
        """

        def _get_primary_output_name() -> str | None:
            """Use xrandr --listmonitors to find the primary output name."""
            try:
                out = subprocess.check_output(
                    ["xrandr", "--listmonitors"],
                    stderr=subprocess.DEVNULL, text=True, timeout=3
                )
            except Exception:
                return None
            for line in out.splitlines():
                if "*" in line:
                    return line.strip().split()[-1]  # last token is the output name
            return None

        def _edid_resolution(output_name: str) -> tuple[int, int] | None:
            """
            Find the EDID file for the given output name in sysfs.
            Kernel exposes EDID at: /sys/class/drm/card<N>-<output>/edid
            e.g. DP-1 → /sys/class/drm/card0-DP-1/edid
            """
            # Glob handles multiple cards (card0, card1, etc.)
            pattern = f"/sys/class/drm/card*-{output_name}/edid"
            matches = glob.glob(pattern)

            for edid_path in matches:
                try:
                    with open(edid_path, "rb") as f:
                        edid_bytes = f.read()
                    if edid_bytes:
                        result = SystemUtils._parse_edid_resolution(edid_bytes)
                        if result:
                            return result
                except OSError:
                    continue
            return None

        primary = _get_primary_output_name()
        if primary:
            result = _edid_resolution(primary)
            if result:
                return result

        if SystemUtils.get_runtime_type() == "flatpak":
            if SystemUtils.is_desktop_environment("KDE"):
                result = SystemUtils.get_mainscreen_resolution_kscreen()
                if result:
                    return result
            result = SystemUtils.get_mainscreen_resolution_flatpak_edid()
            if result:
                return result
            result = SystemUtils.get_mainscreen_resolution_qt()
            if result:
                return result

        return SystemUtils.get_mainscreen_resolution_xrandr() or SystemUtils.get_mainscreen_resolution_qt()

    @staticmethod
    def get_tool_path(tool_name: str) -> str:
        appdir = os.environ.get("APPDIR")
        if appdir:
            bundled_path = Path(appdir) / "usr" / "bin" / "tools" / tool_name
            if bundled_path.exists():
                logger.debug(f"using {tool_name} bundled {bundled_path}")
                return str(bundled_path)

        logger.debug(f"using {tool_name} from system path")
        return tool_name

    @staticmethod
    def get_upscaler_path(command: str = "upscale") -> str | None:
        """
        Locates a linux-rt-upscaler command (upscale or upscale-gui).
        The Flatpak bundles it in /app/bin; AppImage and source installs rely on the user's pipx install.
        """
        found = shutil.which(command)
        if found:
            return found
        pipx_bin = Path(os.environ.get("PIPX_BIN_DIR") or Path.home() / ".local" / "bin") / command
        return str(pipx_bin) if os.access(pipx_bin, os.X_OK) else None

    @staticmethod
    def get_launch_command(game_name: str, for_steam: bool = False):
        """
        Determines the correct executable path and arguments depending on 
        whether the app is running as an AppImage, binary, flatpak, or from source.
        """
        appimage_path = os.environ.get("APPIMAGE")
        flatpak_id = os.environ.get("FLATPAK_ID")
        
        if flatpak_id:
            logger.debug("get_launch_command - Running as a Flatpak")
            if for_steam:
                exe_cmd = "flatpak"
                # Apply a UTF-8 locale before Steam expands the executable.
                args = f'LC_ALL=C.UTF-8 %command% run {flatpak_id} -r "{game_name}"'
            else:
                exe_cmd = f"flatpak run {flatpak_id}"
                args = f'-r "{game_name}"'
        elif appimage_path:
            logger.debug("get_launch_command - Running as an AppImage")
            exe_cmd = f'"{appimage_path}"'
            args = f'-r "{game_name}"'
        elif getattr(sys, 'frozen', False):
            logger.debug("get_launch_command - Running from compiled py")
            exe_cmd = f'"{sys.executable}"'
            args = f'-r "{game_name}"'
        else:
            logger.debug("get_launch_command - Running from source")
            exe_cmd = f'"{sys.executable}"'
            app_path = os.path.abspath(sys.argv[0])
            args = f'"{app_path}" -r "{game_name}"'

        if for_steam:
            args += " --steam"

        return exe_cmd, args
    
    @staticmethod
    def create_desktop_shortcut(game, cover, target_path=None):
        """
        Generates a .desktop file on the user's desktop.
        If can't find home Desktop folder ask where to save.
        """
        if IS_WINDOWS:
            return SystemUtils._create_windows_desktop_shortcut(game, cover, target_path)

        # Define paths
        if target_path:
            shortcut_file = Path(target_path)
            if not shortcut_file.parent.is_dir():
                raise RuntimeError(f"Selected folder does not exist: {shortcut_file.parent}")
        else:
            desktop_path = Path(os.path.expanduser("~/Desktop/"))
            if not desktop_path.is_dir():
                logger.warning(f"Could not find {desktop_path} folder. Prompting for manual saving.")
                raise FileNotFoundError(str(desktop_path))
            shortcut_file = desktop_path / f"lvnm-{game}.desktop"

        try:            
            # Get the path according to current launch method
            exe_cmd, args = SystemUtils.get_launch_command(game)
            exec_cmd = f"{exe_cmd} {args}"
            
            # Get VNDB Icon if available
            icon_path = SystemUtils.get_cover_path(cover) or "applications-games"

            # Create the .desktop content
            content = [
                "[Desktop Entry]",
                "Type=Application",
                f"Name=lvnm-{game}",
                f"Exec={exec_cmd}",
                f"Icon={icon_path}",
                "Terminal=false",
                "Categories=Game;",
                f"Comment=Launch {game} via LVNM",
            ]

            # Write the file
            with open(shortcut_file, "w", encoding="utf-8") as f:
                f.write("\n".join(content))

            # Make executable
            os.chmod(shortcut_file, 0o755)
            
            logging.info(f"Shortcut created at: {shortcut_file}")
        except FileNotFoundError:
            raise
        except Exception as e:
            logging.error(f"Failed to create desktop shortcut: {e}")
            raise RuntimeError(f"Failed to create desktop shortcut: {e}")

    @staticmethod
    def _create_windows_desktop_shortcut(game, cover, target_path=None):
        """Create a simple Windows desktop launcher pending native .lnk support."""
        safe_name = "".join(character for character in game if character not in '<>:"/\\|?*').strip() or "game"
        if target_path:
            shortcut_file = Path(target_path)
        else:
            desktop = QStandardPaths.writableLocation(QStandardPaths.DesktopLocation)
            desktop_path = Path(desktop) if desktop else Path.home() / "Desktop"
            if not desktop_path.is_dir():
                raise FileNotFoundError(str(desktop_path))
            shortcut_file = desktop_path / f"LVNM-{safe_name}.cmd"

        if shortcut_file.suffix.lower() != ".cmd":
            shortcut_file = shortcut_file.with_suffix(".cmd")
        if not shortcut_file.parent.is_dir():
            raise RuntimeError(f"Selected folder does not exist: {shortcut_file.parent}")

        exe_cmd, args = SystemUtils.get_launch_command(game)
        shortcut_file.write_text(f'@echo off\r\nstart "" {exe_cmd} {args}\r\n', encoding="utf-8")
        logger.info("Windows desktop launcher created at: %s", shortcut_file)
        return shortcut_file

    @staticmethod
    def add_to_steam(game_card):
        try:
            exe_cmd, launch_options = SystemUtils.get_launch_command(game_card.name, for_steam=True)
            
            icon_path = SystemUtils.get_cover_path(game_card.cover_path, game_card.vndb) or ""
            layout_path = game_card.layout_path or ""
            game_dir = os.path.dirname(game_card.path)

            success = SteamManager.add_non_steam_game(
                name=f"LVNM: {game_card.name}",
                exe=exe_cmd,
                start_dir=game_dir,
                icon_path=icon_path,
                layout_path=layout_path,
                options=launch_options
            )
            
            if success:
                logging.info(f"Added {game_card.name} to Steam. RESTART Steam to show up.")
            return success
        except Exception as e:
            logging.error(f"Failed to add to Steam: {e}")
            raise RuntimeError(f"Failed to add to Steam:: {e}")

    @staticmethod
    def contains_japanese(text):
        # Matches Hiragana, Katakana, and CJK Kanji
        return bool(re.search(r'[\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFF]', text))
