import os
import glob
import logging
import threading
from Xlib import X, display
from timetracker.desktop_utils_interface import DesktopUtilsInterface
from timetracker.system_utils import SystemUtils

logger = logging.getLogger(__name__)

def open_display_with_timeout(name, timeout=3):
    """python-xlib has no timeout and a stale X socket can accept the connection without ever answering, so open it in a helper thread."""
    result = {}

    def connect():
        try:
            result["display"] = display.Display(name)
        except Exception as e:
            result["error"] = e

    thread = threading.Thread(target=connect, daemon=True, name=f"x-connect-{name}")
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        logger.debug(f"X display {name} did not answer within {timeout} seconds, skipping it")
        return None
    if "error" in result:
        logger.debug(f"Could not open X display {name}: {result['error']}")
        return None
    return result["display"]


class GamescopeUtils(DesktopUtilsInterface):
    """
    Gamescope session. Gamescope publishes on its first Xwayland's root window:
    GAMESCOPE_FOCUSABLE_WINDOWS as (window, app id, pid) triples, GAMESCOPE_FOCUSED_WINDOW, and GAMESCOPE_FOCUSED_APP (769 while Steam's UI is in front).
    Those give a normal window list and active window, so tracking pauses in the Steam menus and library.
    Without them (gamescope session without Steam), fall back to PIDs as window IDs and count every second the game runs.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self.display, self.root = self._open_gamescope_display()
        self._last_focus = None

    @property
    def has_window_list(self):
        return self.display is not None

    def _open_gamescope_display(self):
        """Finds the Xwayland gamescope writes its focus properties on (:0 on SteamOS, while games run on another display)."""
        names = [":0", os.environ.get("DISPLAY") or ""]
        names += sorted(f":{os.path.basename(socket)[1:]}" for socket in glob.glob("/tmp/.X11-unix/X*"))
        for name in dict.fromkeys(n for n in names if n):
            dpy = open_display_with_timeout(name)
            if not dpy:
                continue
            root = dpy.screen().root
            atom = dpy.intern_atom("GAMESCOPE_FOCUSABLE_WINDOWS", only_if_exists=True)
            if atom and root.get_full_property(atom, X.AnyPropertyType) is not None:
                logger.info(f"Gamescope focus properties found on X display {name}")
                return dpy, root
            dpy.close()

        logger.info("Gamescope focus properties not found: counting all the time the game runs")
        return None, None

    def _get_root_prop(self, name):
        atom = self.display.intern_atom(name, only_if_exists=True)
        prop = self.root.get_full_property(atom, X.AnyPropertyType) if atom else None
        return list(prop.value) if prop else []

    def _focusable_triples(self):
        """(window id, app id, pid) of every window gamescope can focus."""
        with self._lock:
            values = self._get_root_prop("GAMESCOPE_FOCUSABLE_WINDOWS")
        return [tuple(values[i:i + 3]) for i in range(0, len(values) - 2, 3)]

    def _focusable_windows(self):
        """{window id: pid}"""
        return {wid: pid for wid, _app, pid in self._focusable_triples()}

    def get_all_window_ids(self):
        if not self.display:
            return []
        return list(self._focusable_windows())

    def get_active_window_id(self):
        if not self.display:
            return "GAMESCOPE_ACTIVE"

        with self._lock:
            focused_app = self._get_root_prop("GAMESCOPE_FOCUSED_APP")
            focused_window = self._get_root_prop("GAMESCOPE_FOCUSED_WINDOW")
        # The focused window only counts while its app has focus: with Steam's menus or Quick Access Menu over the game,
        # the game window stays focused but the focused app is Steam's
        window_apps = {wid: app for wid, app, _pid in self._focusable_triples()}
        active = focused_window[0] if focused_window and focused_app and window_apps.get(focused_window[0]) == focused_app[0] else None

        focus = (focused_app[:1], active)
        if focus != self._last_focus:
            logger.debug(f"Gamescope focus changed: focused app {focused_app[:1]}, active window {active}")
            self._last_focus = focus
        return active

    def get_window_name(self, wid):
        # The window lives on the game's Xwayland, not the one gamescope publishes on, so name it after its process
        pid = self.get_window_pid(wid)
        return SystemUtils.get_app_name_from_pid(int(pid)) if pid else None

    def get_window_pid(self, wid):
        if not self.display:
            return wid
        return self._focusable_windows().get(int(wid))

    def find_window_by_pid(self, target_pid, target_process_path):
        if isinstance(target_pid, (list, set, tuple)):
            candidates = [str(p) for p in target_pid]
        else:
            candidates = [str(target_pid)]

        if self.display:
            for wid, pid in self._focusable_windows().items():
                if str(pid) in candidates:
                    return wid, self.get_window_name(wid)
            return None, None

        # No focus properties: the game's PID is its window ID
        for pid_str in candidates:
            if os.path.exists(f"/proc/{pid_str}"):
                logger.debug(f"{pid_str} exists")
                return pid_str, self.get_window_name(pid_str)

        return None, None
