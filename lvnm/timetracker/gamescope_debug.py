"""
TEMPORARY: logs gamescope's X11 focus, overlay and input properties while a game is tracked in a gamescope session,
to check whether tracking can pause on Steam menus (QAM, Steam menu, controller settings, library) and use the input counter for AFK.
Remove this file and its hook in GamescopeWorker after testing.
"""
import os
import glob
import time
import logging
import threading
import config
from Xlib import X, display
from timetracker.system_utils import SystemUtils

logger = logging.getLogger(__name__)

ROOT_ATOMS = [
    "_NET_ACTIVE_WINDOW", "_NET_CLIENT_LIST", "GAMESCOPE_FOCUSED_WINDOW", "GAMESCOPE_FOCUSED_APP", "GAMESCOPE_FOCUSED_APP_GFX",
    "GAMESCOPE_FOCUSABLE_APPS", "GAMESCOPE_FOCUSABLE_WINDOWS", "GAMESCOPECTRL_BASELAYER_APPID", "GAMESCOPECTRL_BASELAYER_WINDOW",
    "STEAM_GAMES_RUNNING"
]
WINDOW_ATOMS = ["_NET_WM_PID", "STEAM_GAME", "STEAM_OVERLAY", "STEAM_INPUT_FOCUS", "STEAM_BIGPICTURE", "GAMESCOPE_EXTERNAL_OVERLAY", "_NET_WM_WINDOW_OPACITY"]
WINDOW_ROOT_ATOMS = {"_NET_ACTIVE_WINDOW", "GAMESCOPE_FOCUSED_WINDOW", "GAMESCOPECTRL_BASELAYER_WINDOW"}
INPUT_COUNTER = "GAMESCOPE_INPUT_COUNTER"
POLL_INTERVAL = 2.0


class GamescopeDebug:
    def __init__(self, launch_id):
        self.launch_id = launch_id
        self.displays = None
        self.last_state = {}
        self.last_counter = {}
        self.last_poll = 0

    def poll(self):
        """Logs each display's state when it changes, and the input counter when it moves. Throttled to every POLL_INTERVAL seconds."""
        now = time.monotonic()
        if now - self.last_poll < POLL_INTERVAL:
            return
        self.last_poll = now

        # Opened lazily so the X connections belong to the tracker thread
        if self.displays is None:
            self.displays = self._open_displays()

        for name, dpy in self.displays.items():
            try:
                self._poll_display(name, dpy)
            except Exception as e:
                logger.debug(f"[GamescopeDebug] {name}: error reading properties: {e}")

    def _open_displays(self):
        env = {key: os.environ.get(key) for key in ("DISPLAY", "WAYLAND_DISPLAY", "GAMESCOPE_WAYLAND_DISPLAY", "XDG_CURRENT_DESKTOP", "SteamGameId", "SteamAppId")}
        logger.debug(f"[GamescopeDebug] runtime={SystemUtils._runtime_type} launch_id={self.launch_id} env={env}")

        names = {os.environ.get("DISPLAY") or ""}
        names.update(f":{os.path.basename(socket)[1:]}" for socket in glob.glob("/tmp/.X11-unix/X*"))
        opened = {}
        for name in sorted(n for n in names if n):
            dpy = self._open_display(name)
            if dpy:
                opened[name] = dpy
        return opened

    def _open_display(self, name):
        """python-xlib has no timeout and a stale X socket can accept the connection without ever answering, so open it in a helper thread."""
        result = {}

        def connect():
            try:
                result["display"] = display.Display(name)
            except Exception as e:
                result["error"] = e

        thread = threading.Thread(target=connect, daemon=True, name=f"gamescope-debug-{name}")
        thread.start()
        thread.join(3)
        if thread.is_alive():
            logger.debug(f"[GamescopeDebug] X display {name} did not answer within 3 seconds, skipping it")
            return None
        if "error" in result:
            logger.debug(f"[GamescopeDebug] Could not open X display {name}: {result['error']}")
            return None
        logger.debug(f"[GamescopeDebug] Opened X display {name}")
        return result["display"]

    def _poll_display(self, name, dpy):
        root = dpy.screen().root
        lines = []
        for atom_name in ROOT_ATOMS:
            value = self._get_prop(dpy, root, atom_name)
            lines.append(f"  root {atom_name} = {value}")
            if atom_name in WINDOW_ROOT_ATOMS and isinstance(value, list) and value:
                lines.append(f"    -> {self._describe_window(dpy, value[0])}")

        # gamescope has no window manager frames, so the root's children are the client windows
        for child in root.query_tree().children:
            try:
                if child.get_attributes().map_state != X.IsViewable:
                    continue
            except Exception:
                continue
            lines.append(f"  mapped {self._describe_window(dpy, child.id)}")

        if lines != self.last_state.get(name):
            self.last_state[name] = lines
            logger.debug(f"[GamescopeDebug] ===== {name} state changed =====\n" + "\n".join(lines))

        counter = self._get_prop(dpy, root, INPUT_COUNTER)
        if counter != self.last_counter.get(name):
            logger.debug(f"[GamescopeDebug] {name}: {INPUT_COUNTER} {self.last_counter.get(name)} -> {counter}")
            self.last_counter[name] = counter

    def _get_prop(self, dpy, window, atom_name):
        atom = dpy.intern_atom(atom_name, only_if_exists=True)
        if not atom:
            return "<atom missing>"
        prop = window.get_full_property(atom, X.AnyPropertyType)
        if prop is None:
            return "<unset>"
        if prop.format == 8:
            return prop.value.decode("utf-8", errors="replace") if isinstance(prop.value, bytes) else str(prop.value)
        return list(prop.value)

    def _describe_window(self, dpy, wid):
        if not wid:
            return "window 0"
        window = dpy.create_resource_object("window", wid)
        try:
            title = self._get_prop(dpy, window, "_NET_WM_NAME")
            if not isinstance(title, str) or title.startswith("<"):
                title = window.get_wm_name()
            wm_class = window.get_wm_class()
        except Exception as e:
            return f"window {hex(wid)} (unreadable: {e})"

        props = {atom_name: self._get_prop(dpy, window, atom_name) for atom_name in WINDOW_ATOMS}
        props = {key: value for key, value in props.items() if value not in ("<unset>", "<atom missing>")}
        pid = props.get("_NET_WM_PID")
        marker = ""
        if isinstance(pid, list) and pid:
            pid = str(pid[0])
            has_marker = bool(self.launch_id) and pid in SystemUtils.get_pids_with_env({pid}, config.LAUNCH_ID_ENV, self.launch_id)
            marker = f" program={SystemUtils.get_program(pid)!r} has_launch_id={has_marker}"
        return f"window {hex(wid)} title={title!r} class={wm_class} props={props}{marker}"
