"""X11 helpers: RandR monitor geometry, and the Steam identity of a window."""
# SPDX-License-Identifier: MIT
import ctypes
import os
import re
import shutil
import subprocess
from contextlib import contextmanager

from .deps import have


def _monitors_via_xlib(display=None):
    if not have("Xlib"):
        return None
    try:
        from Xlib import display as xdisplay
        from Xlib import error as xerror
    except ImportError:
        return None
    connection_errors = (xerror.DisplayError, xerror.ConnectionClosedError,
                         OSError)
    try:
        d = xdisplay.Display(display) if display else xdisplay.Display()
    except connection_errors:
        return None
    try:
        root = d.screen().root
        get_monitors = getattr(root, "xrandr_get_monitors", None)
        if get_monitors is None:
            return None  # server predates RandR 1.5
        monitors = get_monitors(is_active=True).monitors
        if not monitors:
            return None
        return tuple(
            (
                int(monitor.x), int(monitor.y),
                int(monitor.width_in_pixels),
                int(monitor.height_in_pixels),
                bool(monitor.primary),
            )
            for monitor in monitors
        )
    except (
            xerror.XError, *connection_errors, AttributeError, IndexError,
            TypeError, ValueError):
        return None
    finally:
        try:
            d.close()
        except Exception:
            pass


def _primary_via_xlib():
    """Primary monitor size via RandR GetMonitors, or None."""
    monitors = _monitors_via_xlib()
    if not monitors:
        return None
    primary = next(
        (monitor for monitor in monitors if monitor[4]), monitors[0])
    return str(primary[2]), str(primary[3])


def _refresh_via_xlib():
    """Fastest active mode's refresh rate in Hz via RandR, or None.

    RandR describes a mode by its pixel clock and its total (including blanking)
    line and frame sizes, so the refresh rate is the one divided by the other.
    """
    if not have("Xlib"):
        return None
    try:
        from Xlib import display as xdisplay
        from Xlib import error as xerror
    except ImportError:
        return None
    connection_errors = (xerror.DisplayError, xerror.ConnectionClosedError,
                         OSError)
    try:
        d = xdisplay.Display()
    except connection_errors:
        return None
    try:
        resources = d.screen().root.xrandr_get_screen_resources_current()
        modes = {mode.id: mode for mode in resources.modes}
        rates = []
        for crtc in resources.crtcs:
            info = d.xrandr_get_crtc_info(crtc, resources.config_timestamp)
            mode = modes.get(info.mode)
            if mode is None:
                continue  # a disconnected or disabled CRTC drives no mode
            total = mode.h_total * mode.v_total
            if total > 0:
                rates.append(mode.dot_clock / float(total))
        return max(rates) if rates else None
    except (
            xerror.XError, *connection_errors, AttributeError, IndexError,
            TypeError, ValueError, ZeroDivisionError):
        return None
    finally:
        try:
            d.close()
        except Exception:
            pass


# xrandr marks the mode an output is currently driving with a trailing '*',
# and may append '+' to the preferred one: "1920x1080  143.85*+  60.00".
_ACTIVE_MODE_RATE = re.compile(r"(\d+(?:\.\d+)?)\*")


def _refresh_via_xrandr_cli(runner=None):
    """Fallback: fastest rate xrandr marks as current, or None."""
    run = _xrandr_runner(runner)
    if run is None:
        return None
    result = run([])
    if result is None or getattr(result, "returncode", 1) != 0:
        return None
    rates = [float(rate) for rate
             in _ACTIVE_MODE_RATE.findall(getattr(result, "stdout", ""))]
    rates = [rate for rate in rates if rate > 0]
    return max(rates) if rates else None


def primary_output_refresh_hz(runner=None):
    """Fastest refresh rate any active output is driving, or None.

    The fastest rather than the primary one: nothing here can tell which
    monitor the game window ended up on, and the only use for this number is
    an upper bound on useful frames. Taking the fastest can never put that
    bound below what a display the player is actually looking at can show.

    Tries python-xlib's structured RandR reply first and falls back to parsing
    xrandr CLI text, exactly as `primary_output_size` does; `runner` only
    affects the CLI fallback.
    """
    return _refresh_via_xlib() or _refresh_via_xrandr_cli(runner)


_LIST_MONITOR = re.compile(
    r"^\s*\d+:\s+\+(\*)?\S+\s+"
    r"(\d+)/\d+x(\d+)/\d+([+-]\d+)([+-]\d+)")
_CONNECTED_MONITOR = re.compile(
    r"^\S+\s+connected(?:\s+(primary))?\s+"
    r"(\d+)x(\d+)([+-]\d+)([+-]\d+)")


def _parse_list_monitors(output):
    monitors = []
    for line in output.splitlines():
        match = _LIST_MONITOR.search(line)
        if match:
            monitors.append((
                int(match.group(4)), int(match.group(5)),
                int(match.group(2)), int(match.group(3)),
                bool(match.group(1)),
            ))
    return tuple(monitors)


def _parse_connected_monitors(output):
    monitors = []
    for line in output.splitlines():
        match = _CONNECTED_MONITOR.search(line)
        if match:
            monitors.append((
                int(match.group(4)), int(match.group(5)),
                int(match.group(2)), int(match.group(3)),
                bool(match.group(1)),
            ))
    return tuple(monitors)


def _xrandr_runner(runner=None):
    binary = shutil.which("xrandr")
    if not binary and runner is not None:
        binary = "xrandr"
    if not binary:
        return None
    runner = runner or subprocess.run

    def run(args):
        try:
            return runner([binary] + args, capture_output=True, text=True,
                          errors="replace", timeout=5, check=False)
        except (OSError, subprocess.SubprocessError):
            return None

    return run


def _primary_via_xrandr_cli(runner=None):
    """Fallback: shell out to `xrandr` and parse its text output."""
    run = _xrandr_runner(runner)
    if run is None:
        return None
    result = run(["--listmonitors"])
    if result is not None and getattr(result, "returncode", 1) == 0:
        monitors = _parse_list_monitors(getattr(result, "stdout", ""))
        if monitors:
            primary = next(
                (monitor for monitor in monitors if monitor[4]), monitors[0])
            return str(primary[2]), str(primary[3])

    result = run([])
    if result is None:
        return None
    output = getattr(result, "stdout", "")
    monitors = _parse_connected_monitors(output)
    if monitors:
        primary = next(
            (monitor for monitor in monitors if monitor[4]), monitors[0])
        return str(primary[2]), str(primary[3])
    m = re.search(r"current\s+(\d+)\s+x\s+(\d+)", output)
    return (m.group(1), m.group(2)) if m else None


def primary_output_size(runner=None):
    """Primary monitor's (width, height) as strings, or None.

    Tries python-xlib's structured RandR GetMonitors reply first; falls back
    to parsing xrandr CLI text when python-xlib is missing, the X server
    predates RandR 1.5, or the connection fails. `runner` only affects the
    CLI fallback.
    """
    return _primary_via_xlib() or _primary_via_xrandr_cli(runner)


def _xinerama_via_xlib(display=None):
    """The monitors' rectangles in the order Xinerama lists them, or None."""
    if not have("Xlib"):
        return None
    try:
        from Xlib import display as xdisplay
        from Xlib import error as xerror
    except ImportError:
        return None
    connection_errors = (xerror.DisplayError, xerror.ConnectionClosedError,
                         OSError)
    try:
        d = xdisplay.Display(display) if display else xdisplay.Display()
    except connection_errors:
        return None
    try:
        # python-xlib only adds these when the server has the extension.
        is_active = getattr(d, "xinerama_is_active", None)
        query = getattr(d, "xinerama_query_screens", None)
        if is_active is None or query is None or not is_active():
            return None
        screens = tuple(
            (int(screen.x), int(screen.y), int(screen.width),
             int(screen.height))
            for screen in query().screens)
        return screens or None
    except (
            xerror.XError, *connection_errors, AttributeError, IndexError,
            TypeError, ValueError):
        return None
    finally:
        try:
            d.close()
        except Exception:
            pass


def _monitors_via_xrandr_cli(display=None, runner=None):
    """Fallback: the monitors `xrandr --listmonitors` lists, or None."""
    run = _xrandr_runner(runner)
    if run is None:
        return None
    args = ["--listmonitors"]
    if display:
        args = ["--display", str(display)] + args
    result = run(args)
    if result is None or getattr(result, "returncode", 1) != 0:
        return None
    return _parse_list_monitors(getattr(result, "stdout", "")) or None


def primary_monitor(display=None, runner=None):
    """The primary monitor as window managers number it, or None.

    (index, (x, y, width, height)): the index is the one EWMH's
    _NET_WM_FULLSCREEN_MONITORS takes, which is the monitor's place in
    Xinerama's list. The window managers that take it, mutter among them,
    look a monitor up there by its rectangle, and RandR's own Xinerama
    lists the monitors RandR GetMonitors does, in the same order, which
    stands in for it when Xinerama cannot be asked.
    """
    monitors = (_monitors_via_xlib(display)
                or _monitors_via_xrandr_cli(display, runner))
    if not monitors:
        return None
    index = next((number for number, monitor in enumerate(monitors)
                  if monitor[4]), 0)
    rect = tuple(int(value) for value in monitors[index][:4])
    listed = _xinerama_via_xlib(display)
    if listed and rect in listed:
        index = listed.index(rect)
    return index, rect


# ---------------------------------------------------------------------------
# The Steam application ID a window belongs to
# ---------------------------------------------------------------------------
#
# Gamescope attributes every window to a Steam application, and Game Mode only
# presents windows it could attribute to the application Steam launched. It
# reads that identity from the window's ``STEAM_GAME`` property and follows it
# live, so stamping the property on a window that is already mapped is enough
# to make it focusable.

_STEAM_GAME_PROPERTY = "STEAM_GAME"
_XA_CARDINAL = 6                # Xatom.h
_XA_STRING = 31                 # Xatom.h
_PROP_MODE_REPLACE = 0          # X.h
_IS_VIEWABLE = 2                # X.h, XWindowAttributes.map_state
# One level for a plain compositing manager such as gamescope's, which leaves
# toplevels as children of the root, and one more for a desktop window manager
# that reparents each of them into a frame. The budget bounds the walk on a
# session whose tree is neither.
_WINDOW_SEARCH_DEPTH = 3
_WINDOW_SEARCH_BUDGET = 512
# GNOME / Mutter reparents decorated XWayland windows inside a helper client
# window that carries its own WM_CLASS ("mutter-x11-frames"). Descend into
# those frames the same way we descend into class-less WM frames.
_WM_FRAME_CLASSES = frozenset({"mutter-x11-frames"})


def _is_wm_frame(names):
    return not names or all(name in _WM_FRAME_CLASSES for name in names)


class _XClassHint(ctypes.Structure):
    """XClassHint, with both strings as raw pointers so both can be freed."""

    _fields_ = [("res_name", ctypes.c_void_p),
                ("res_class", ctypes.c_void_p)]


class _XWindowAttributes(ctypes.Structure):
    """XWindowAttributes, in full: Xlib fills the whole struct."""

    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int),
                ("width", ctypes.c_int), ("height", ctypes.c_int),
                ("border_width", ctypes.c_int), ("depth", ctypes.c_int),
                ("visual", ctypes.c_void_p), ("root", ctypes.c_ulong),
                ("class", ctypes.c_int), ("bit_gravity", ctypes.c_int),
                ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int),
                ("backing_planes", ctypes.c_ulong),
                ("backing_pixel", ctypes.c_ulong),
                ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong),
                ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int),
                ("all_event_masks", ctypes.c_long),
                ("your_event_mask", ctypes.c_long),
                ("do_not_propagate_mask", ctypes.c_long),
                ("override_redirect", ctypes.c_int),
                ("screen", ctypes.c_void_p)]


_X_ERROR_HANDLER = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


def _ignore_x_error(_display, _error):
    """Xlib's default error handler exits the process; this one must not.

    Every window here belongs to another client and may be destroyed between
    the moment the tree is read and the moment the property is set, which is
    an ordinary BadWindow and never a reason to take the launcher down.
    """
    return 0


# Xlib stores the pointer, so this object has to outlive every call using it.
_IGNORE_X_ERROR = _X_ERROR_HANDLER(_ignore_x_error)


def _load_xlib():
    """libX11 with the entry points the window tagger uses, or None."""
    try:
        xlib = ctypes.cdll.LoadLibrary("libX11.so.6")
        xlib.XOpenDisplay.restype = ctypes.c_void_p
        xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
        xlib.XSetErrorHandler.restype = ctypes.c_void_p
        xlib.XSetErrorHandler.argtypes = [ctypes.c_void_p]
        xlib.XDefaultRootWindow.restype = ctypes.c_ulong
        xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        xlib.XInternAtom.restype = ctypes.c_ulong
        xlib.XInternAtom.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        xlib.XQueryTree.restype = ctypes.c_int
        xlib.XQueryTree.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
            ctypes.POINTER(ctypes.c_uint)]
        xlib.XGetClassHint.restype = ctypes.c_int
        xlib.XGetClassHint.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XClassHint)]
        xlib.XGetWindowAttributes.restype = ctypes.c_int
        xlib.XGetWindowAttributes.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong,
            ctypes.POINTER(_XWindowAttributes)]
        xlib.XChangeProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
            ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
        xlib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        xlib.XFree.argtypes = [ctypes.c_void_p]
        xlib.XDefaultScreen.restype = ctypes.c_int
        xlib.XDefaultScreen.argtypes = [ctypes.c_void_p]
        xlib.XIconifyWindow.restype = ctypes.c_int
        xlib.XIconifyWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int]
        xlib.XMoveWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int]
        return xlib
    except (OSError, AttributeError):
        return None


class _XlibWindows:
    """The few X operations the window tagger needs, over libX11.

    Kept behind this handful of methods so the walk that uses them stays
    ordinary Python: the ctypes marshalling is the part no test can drive.
    """

    def __init__(self, lib, display):
        self._lib = lib
        self._display = display
        self._atoms = {}

    def root(self):
        return int(self._lib.XDefaultRootWindow(self._display))

    def children(self, window):
        root = ctypes.c_ulong()
        parent = ctypes.c_ulong()
        children = ctypes.POINTER(ctypes.c_ulong)()
        count = ctypes.c_uint()
        if not self._lib.XQueryTree(
                self._display, ctypes.c_ulong(window), ctypes.byref(root),
                ctypes.byref(parent), ctypes.byref(children),
                ctypes.byref(count)):
            return ()
        if not children:
            return ()
        try:
            return tuple(int(children[i]) for i in range(count.value))
        finally:
            self._lib.XFree(ctypes.cast(children, ctypes.c_void_p))

    def wm_classes(self, window):
        """Lowercased WM_CLASS instance and class names of `window`."""
        hint = _XClassHint()
        if not self._lib.XGetClassHint(
                self._display, ctypes.c_ulong(window), ctypes.byref(hint)):
            return ()
        names = []
        for pointer in (hint.res_name, hint.res_class):
            if not pointer:
                continue
            try:
                names.append(ctypes.string_at(pointer)
                             .decode("utf-8", "replace").lower())
            finally:
                self._lib.XFree(ctypes.c_void_p(pointer))
        return tuple(names)

    def is_presentable(self, window):
        """Whether `window` is one a compositor could actually present."""
        attributes = _XWindowAttributes()
        if not self._lib.XGetWindowAttributes(
                self._display, ctypes.c_ulong(window),
                ctypes.byref(attributes)):
            return False
        return (attributes.map_state == _IS_VIEWABLE
                and not attributes.override_redirect)

    def _atom(self, name):
        atom = self._atoms.get(name)
        if atom is None:
            atom = int(self._lib.XInternAtom(
                self._display, name.encode(), False))
            self._atoms[name] = atom
        return atom

    def set_cardinal(self, window, name, value):
        return self.set_cardinals(window, name, (value,))

    def set_cardinals(self, window, name, values):
        atom = self._atom(name)
        if not atom or not values:
            return False
        payload = (ctypes.c_ulong * len(values))(*values)
        self._lib.XChangeProperty(
            self._display, ctypes.c_ulong(window), ctypes.c_ulong(atom),
            ctypes.c_ulong(_XA_CARDINAL), 32, _PROP_MODE_REPLACE,
            ctypes.cast(payload, ctypes.c_void_p), len(values))
        return True

    def set_bytes(self, window, name, prop_type, data):
        atom = self._atom(name)
        type_atom = (prop_type if isinstance(prop_type, int)
                     else self._atom(prop_type))
        if not atom or not type_atom or not data:
            return False
        raw = bytes(data)
        buf = ctypes.create_string_buffer(raw, len(raw))
        self._lib.XChangeProperty(
            self._display, ctypes.c_ulong(window), ctypes.c_ulong(atom),
            ctypes.c_ulong(type_atom), 8, _PROP_MODE_REPLACE,
            ctypes.cast(buf, ctypes.c_void_p), len(raw))
        return True

    def iconify(self, window):
        """Ask the window manager to minimize `window` (ICCCM 4.1.4)."""
        return bool(self._lib.XIconifyWindow(
            self._display, ctypes.c_ulong(window),
            self._lib.XDefaultScreen(self._display)))

    def position(self, window):
        """Where `window` sits inside its parent, as (x, y); or None."""
        attributes = _XWindowAttributes()
        if not self._lib.XGetWindowAttributes(
                self._display, ctypes.c_ulong(window),
                ctypes.byref(attributes)):
            return None
        return attributes.x, attributes.y

    def move(self, window, x, y):
        """Move `window` to (x, y) inside its parent."""
        self._lib.XMoveWindow(self._display, ctypes.c_ulong(window), x, y)

    def flush(self):
        self._lib.XSync(self._display, False)


@contextmanager
def _x_windows(display):
    """Open `display` for the window tagger, or yield None when it cannot be.

    Xlib's error handler is process-wide and the launcher's own Tk shares it,
    so it is swapped only for the length of the walk and restored afterwards.
    """
    lib = _load_xlib()
    handle = None
    if lib is not None and display:
        handle = lib.XOpenDisplay(str(display).encode())
    if not handle:
        yield None
        return
    handle = ctypes.c_void_p(handle)
    previous = lib.XSetErrorHandler(_IGNORE_X_ERROR)
    try:
        yield _XlibWindows(lib, handle)
    finally:
        try:
            lib.XSetErrorHandler(previous)
        finally:
            lib.XCloseDisplay(handle)


def _tag_windows(windows, wm_class, value, skip=(),
                 depth=_WINDOW_SEARCH_DEPTH, budget=_WINDOW_SEARCH_BUDGET):
    """Stamp STEAM_GAME on each unstamped `wm_class` toplevel; return them.

    WM_CLASS is a toplevel's property, so a window that has one is somebody's
    toplevel and is never looked inside — that keeps the walk out of the
    client-area children Wine creates within the game's own window, and leaves
    only the frames a reparenting window manager inserts to descend through.

    A matching window still has to be one a compositor could present. Wine
    gives its 1x1 override-redirect helpers — the default IME window and the
    message window — the same class as the game, and an identity would make
    those candidates to be shown instead of it.

    Windows in `skip` were stamped by an earlier pass. Writing the property
    again would change nothing and cost gamescope a focus recomputation each
    time, so a window is stamped once and then only watched.
    """
    tagged = []
    pending = [(windows.root(), 0)]
    while pending and budget > 0:
        window, level = pending.pop(0)
        budget -= 1
        names = ()
        if level:
            names = tuple(str(name).lower()
                          for name in windows.wm_classes(window))
            if wm_class in names:
                if (window not in skip and windows.is_presentable(window)
                        and windows.set_cardinal(
                            window, _STEAM_GAME_PROPERTY, value)):
                    tagged.append(window)
                continue
        if _is_wm_frame(names) and level < depth:
            pending.extend(
                (child, level + 1) for child in windows.children(window))
    if tagged:
        windows.flush()
    return tuple(tagged)


def tag_steam_game_windows(app_id, wm_class, display=None, windows=None,
                           skip=()):
    """Give every `wm_class` toplevel the Steam application ID `app_id`.

    Returns the IDs of the windows stamped by this call, which is empty when
    the display cannot be opened, when libX11 is unavailable, when no such
    window exists yet, or when every one of them is already in `skip` — all
    ordinary states a caller keeps watching from rather than errors.
    """
    try:
        value = int(app_id)
    except (TypeError, ValueError):
        return ()
    if not 0 < value < 2 ** 32:         # a 32-bit CARDINAL, or nothing
        return ()
    wanted = str(wm_class or "").strip().lower()
    if not wanted:
        return ()
    if windows is not None:
        return _tag_windows(windows, wanted, value, skip)
    target = str(display if display is not None
                 else os.environ.get("DISPLAY", "")).strip()
    if not target:
        return ()
    with _x_windows(target) as opened:
        if opened is None:
            return ()
        return _tag_windows(opened, wanted, value, skip)


def find_presentable_window(wm_class, display=None):
    wanted = str(wm_class or "").strip().lower()
    if not wanted:
        return False
    target = str(display if display is not None
                 else os.environ.get("DISPLAY", "")).strip()
    if not target:
        return False
    try:
        with _x_windows(target) as opened:
            if opened is None:
                return False
            pending = [(opened.root(), 0)]
            depth = _WINDOW_SEARCH_DEPTH
            budget = _WINDOW_SEARCH_BUDGET
            while pending and budget > 0:
                window, level = pending.pop(0)
                budget -= 1
                names = ()
                if level:
                    names = tuple(str(name).lower()
                                  for name in opened.wm_classes(window))
                    if wanted in names:
                        if opened.is_presentable(window):
                            return True
                        continue
                if _is_wm_frame(names) and level < depth:
                    pending.extend(
                        (child, level + 1) for child in opened.children(window))
    except Exception:
        pass
    return False


def _presentable_toplevels(windows, wanted, depth=_WINDOW_SEARCH_DEPTH,
                           budget=_WINDOW_SEARCH_BUDGET):
    """The on-screen `wanted` toplevels, looking inside WM frames only."""
    found = []
    pending = [(windows.root(), 0)]
    while pending and budget > 0:
        window, level = pending.pop(0)
        budget -= 1
        names = ()
        if level:
            names = tuple(str(name).lower()
                          for name in windows.wm_classes(window))
            if wanted in names:
                if windows.is_presentable(window):
                    found.append(window)
                continue
        if _is_wm_frame(names) and level < depth:
            pending.extend(
                (child, level + 1) for child in windows.children(window))
    return found


def iconify_windows(wm_class, display=None, windows=None):
    """Minimize every on-screen `wm_class` toplevel; how many were asked.

    Zero, never an error, when the display or libX11 is not there.
    """
    wanted = str(wm_class or "").strip().lower()
    if not wanted:
        return 0
    if windows is not None:
        found = _presentable_toplevels(windows, wanted)
        asked = sum(1 for window in found if windows.iconify(window))
        windows.flush()
        return asked
    target = str(display if display is not None
                 else os.environ.get("DISPLAY", "")).strip()
    if not target:
        return 0
    try:
        with _x_windows(target) as opened:
            if opened is None:
                return 0
            return iconify_windows(wanted, windows=opened)
    except Exception:
        return 0


def _valid_icon_cardinals(icon):
    """Whether `icon` is a non-empty sequence of valid EWMH _NET_WM_ICON
    frames ([width, height, argb...], repeated)."""
    if not icon:
        return False
    total = len(icon)
    index = 0
    while index < total:
        if index + 2 > total:
            return False
        width, height = int(icon[index]), int(icon[index + 1])
        if width <= 0 or height <= 0:
            return False
        step = 2 + width * height
        if index + step > total:
            return False
        index += step
    return True


def set_window_identity(wm_class, *, title=None, app_id=None, icon=None,
                        display=None, windows=None, skip=()):
    """Give every unstamped `wm_class` toplevel an icon, a title and an app ID.

    Returns the IDs of the windows updated by this call, or () when the
    display or libX11 is unavailable, no matching window is on screen yet, or
    every match is in `skip`.

    ``_GTK_APPLICATION_ID`` names the desktop entry a shell should show the
    window as: GNOME Shell looks the window's app up again whenever Mutter
    reports that property changed (GNOME 42 onwards), so writing it on a
    window already on screen is enough. WM_CLASS is left as Wine set it.
    ICCCM lets a client change it only while the window is withdrawn, and
    it is what window rules (KWin, i3, Sway), OBS's window capture and tools
    such as xdotool match the game by, as well as the launcher's own lookups.
    """
    wanted = str(wm_class or "").strip().lower()
    if not wanted:
        return ()
    clean_title = str(title or "").strip()
    clean_app_id = str(app_id or "").strip()
    valid_icon = tuple(icon) if _valid_icon_cardinals(icon) else ()
    if not (clean_title or clean_app_id or valid_icon):
        return ()
    if windows is not None:
        stamped = []
        for window in _presentable_toplevels(windows, wanted):
            if window in skip:
                continue
            changed = False
            if valid_icon:
                changed |= bool(windows.set_cardinals(
                    window, "_NET_WM_ICON", valid_icon))
            if clean_title:
                utf8 = clean_title.encode("utf-8")
                latin1 = clean_title.encode("latin-1", "replace")
                changed |= bool(windows.set_bytes(
                    window, "_NET_WM_NAME", "UTF8_STRING", utf8))
                windows.set_bytes(
                    window, "_NET_WM_ICON_NAME", "UTF8_STRING", utf8)
                windows.set_bytes(window, "WM_NAME", _XA_STRING, latin1)
                windows.set_bytes(window, "WM_ICON_NAME", _XA_STRING, latin1)
            if clean_app_id:
                changed |= bool(windows.set_bytes(
                    window, "_GTK_APPLICATION_ID", "UTF8_STRING",
                    clean_app_id.encode("utf-8")))
            if changed:
                stamped.append(window)
        if stamped:
            windows.flush()
        return tuple(stamped)
    target = str(display if display is not None
                 else os.environ.get("DISPLAY", "")).strip()
    if not target:
        return ()
    try:
        with _x_windows(target) as opened:
            if opened is None:
                return ()
            return set_window_identity(
                wanted, title=clean_title, app_id=clean_app_id,
                icon=valid_icon, windows=opened, skip=skip)
    except Exception:
        return ()


def place_child_windows(window, x, y, display=None, windows=None):
    """Put the class-less X windows inside `window` at (x, y); how many moved.

    Those are the windows Wine draws a client area into: they carry no
    WM_CLASS, which every toplevel has. None, rather than 0, when there is
    nothing to place yet -- no such window, no display or no libX11 -- so a
    caller can tell "already in place" from "try again later".
    """
    if windows is not None:
        children = [child for child in windows.children(window)
                    if not windows.wm_classes(child)]
        if not children:
            return None
        moved = 0
        for child in children:
            at = windows.position(child)
            if at is not None and at != (x, y):
                windows.move(child, x, y)
                moved += 1
        if moved:
            windows.flush()
        return moved
    target = str(display if display is not None
                 else os.environ.get("DISPLAY", "")).strip()
    if not target:
        return None
    try:
        with _x_windows(target) as opened:
            if opened is None:
                return None
            return place_child_windows(window, x, y, windows=opened)
    except Exception:
        return None


# --- per-instance window control ------------------------------------------
#
# Several profiles can run Minecraft at once, and each of those games can be
# kept off the screen: its window is withdrawn (ICCCM 4.1.4), which takes it
# off the desktop, the taskbar and the window switcher while the game keeps
# running and drawing. Every window withdrawn here is stamped, so that
# showing an instance again maps the windows this hid and never the ones
# Wine keeps unmapped for its own reasons.

HIDDEN_PROPERTY = "_BOL_HIDDEN"
_ANY_PROPERTY_TYPE = 0          # X.h, AnyPropertyType
_CLIENT_MESSAGE = 33            # X.h
_NO_EVENT_MASK = 0
# X.h: what a client message to the root window has to select for the
# window manager to receive it (EWMH, "Root Window Messages").
_SUBSTRUCTURE_NOTIFY_MASK = 1 << 19
_SUBSTRUCTURE_REDIRECT_MASK = 1 << 20
# ICCCM 4.1.3.1, WM_STATE: what the window manager made of a window.
_NORMAL_STATE = 1
_ICONIC_STATE = 3
# EWMH _NET_ACTIVE_WINDOW source indication: a pager, or another tool acting
# for the user, which window managers do not hold back as focus stealing.
_SOURCE_PAGER = 2
# EWMH source indication of a request made for the window's own program.
_SOURCE_APPLICATION = 1
# EWMH _NET_WM_STATE actions.
_NET_WM_STATE_REMOVE = 0
_NET_WM_STATE_ADD = 1
_XA_ATOM = 4                    # Xatom.h


class _XClientMessage(ctypes.Structure):
    """XClientMessageEvent with 32-bit data, padded to an XEvent's size."""

    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong),
                ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),
                ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
                ("format", ctypes.c_int), ("data", ctypes.c_long * 5),
                ("pad", ctypes.c_long * 24)]


class _XlibWindowControl(_XlibWindows):
    """The X operations hiding, showing and closing a game window need."""

    def __init__(self, lib, display):
        super().__init__(lib, display)
        lib.XGetWindowProperty.restype = ctypes.c_int
        lib.XGetWindowProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long,
            ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_void_p)]
        lib.XDeleteProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
        lib.XWithdrawWindow.restype = ctypes.c_int
        lib.XWithdrawWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int]
        lib.XMapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XSendEvent.restype = ctypes.c_int
        lib.XSendEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long,
            ctypes.c_void_p]
        lib.XTranslateCoordinates.restype = ctypes.c_int
        lib.XTranslateCoordinates.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int,
            ctypes.c_int, ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong)]
        lib.XMoveResizeWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint, ctypes.c_uint]

    def cardinal(self, window, name):
        """The first 32-bit value of property `name` on `window`, or None."""
        atom = self._atom(name)
        if not atom:
            return None
        actual_type = ctypes.c_ulong()
        actual_format = ctypes.c_int()
        count = ctypes.c_ulong()
        remaining = ctypes.c_ulong()
        data = ctypes.c_void_p()
        status = self._lib.XGetWindowProperty(
            self._display, ctypes.c_ulong(window), ctypes.c_ulong(atom),
            0, 1, False, ctypes.c_ulong(_ANY_PROPERTY_TYPE),
            ctypes.byref(actual_type), ctypes.byref(actual_format),
            ctypes.byref(count), ctypes.byref(remaining), ctypes.byref(data))
        if status != 0 or not data:
            return None
        try:
            if actual_format.value != 32 or count.value < 1:
                return None
            # Xlib hands 32-bit items back as C longs.
            return int(ctypes.cast(
                data, ctypes.POINTER(ctypes.c_ulong))[0]) & 0xFFFFFFFF
        finally:
            self._lib.XFree(data)

    def pid(self, window):
        return self.cardinal(window, "_NET_WM_PID")

    def is_override_redirect(self, window):
        attributes = _XWindowAttributes()
        if not self._lib.XGetWindowAttributes(
                self._display, ctypes.c_ulong(window),
                ctypes.byref(attributes)):
            return True
        return bool(attributes.override_redirect)

    def is_mapped(self, window):
        attributes = _XWindowAttributes()
        if not self._lib.XGetWindowAttributes(
                self._display, ctypes.c_ulong(window),
                ctypes.byref(attributes)):
            return False
        return attributes.map_state != 0

    def delete_property(self, window, name):
        atom = self._atom(name)
        if atom:
            self._lib.XDeleteProperty(
                self._display, ctypes.c_ulong(window), ctypes.c_ulong(atom))

    def withdraw(self, window):
        return bool(self._lib.XWithdrawWindow(
            self._display, ctypes.c_ulong(window),
            self._lib.XDefaultScreen(self._display)))

    def map(self, window):
        self._lib.XMapWindow(self._display, ctypes.c_ulong(window))

    def ask_to_close(self, window):
        """Send WM_DELETE_WINDOW, as a window manager's close button does."""
        protocols = self._atom("WM_PROTOCOLS")
        delete = self._atom("WM_DELETE_WINDOW")
        if not protocols or not delete:
            return False
        event = _XClientMessage()
        event.type = _CLIENT_MESSAGE
        event.send_event = 1
        event.window = window
        event.message_type = protocols
        event.format = 32
        event.data[0] = delete
        event.data[1] = 0           # CurrentTime
        return bool(self._lib.XSendEvent(
            self._display, ctypes.c_ulong(window), False, _NO_EVENT_MASK,
            ctypes.byref(event)))

    def is_on_desktop(self, window):
        """Whether `window` is one the desktop shows the player: on screen,
        or minimized or on another workspace, where the window manager
        keeps it unmapped but still manages it."""
        if self.is_presentable(window):
            return True
        return self.cardinal(window, "WM_STATE") in (
            _NORMAL_STATE, _ICONIC_STATE)

    def activate(self, window):
        """Ask the window manager to raise and focus `window`, bringing
        it back from minimized or from another workspace (EWMH)."""
        active = self._atom("_NET_ACTIVE_WINDOW")
        if not active:
            return False
        event = _XClientMessage()
        event.type = _CLIENT_MESSAGE
        event.send_event = 1
        event.window = window
        event.message_type = active
        event.format = 32
        event.data[0] = _SOURCE_PAGER
        event.data[1] = 0           # CurrentTime
        return bool(self._lib.XSendEvent(
            self._display, ctypes.c_ulong(self.root()), False,
            _SUBSTRUCTURE_NOTIFY_MASK | _SUBSTRUCTURE_REDIRECT_MASK,
            ctypes.byref(event)))

    def _ask_window_manager(self, window, name, values):
        """Send the EWMH root-window message `name` about `window`."""
        message = self._atom(name)
        if not message:
            return False
        event = _XClientMessage()
        event.type = _CLIENT_MESSAGE
        event.send_event = 1
        event.window = window
        event.message_type = message
        event.format = 32
        for slot, value in enumerate(values):
            event.data[slot] = value
        return bool(self._lib.XSendEvent(
            self._display, ctypes.c_ulong(self.root()), False,
            _SUBSTRUCTURE_NOTIFY_MASK | _SUBSTRUCTURE_REDIRECT_MASK,
            ctypes.byref(event)))

    def is_fullscreen(self, window):
        """Whether _NET_WM_STATE of `window` holds _NET_WM_STATE_FULLSCREEN."""
        state = self._atom("_NET_WM_STATE")
        fullscreen = self._atom("_NET_WM_STATE_FULLSCREEN")
        if not state or not fullscreen:
            return False
        actual_type = ctypes.c_ulong()
        actual_format = ctypes.c_int()
        count = ctypes.c_ulong()
        remaining = ctypes.c_ulong()
        data = ctypes.c_void_p()
        status = self._lib.XGetWindowProperty(
            self._display, ctypes.c_ulong(window), ctypes.c_ulong(state),
            0, 64, False, ctypes.c_ulong(_XA_ATOM),
            ctypes.byref(actual_type), ctypes.byref(actual_format),
            ctypes.byref(count), ctypes.byref(remaining), ctypes.byref(data))
        if status != 0 or not data:
            return False
        try:
            if actual_format.value != 32:
                return False
            atoms = ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))
            return any(int(atoms[i]) == fullscreen
                       for i in range(count.value))
        finally:
            self._lib.XFree(data)

    def geometry(self, window):
        """(x, y, width, height) of `window` on the screen; or None."""
        attributes = _XWindowAttributes()
        if not self._lib.XGetWindowAttributes(
                self._display, ctypes.c_ulong(window),
                ctypes.byref(attributes)):
            return None
        x, y = ctypes.c_int(), ctypes.c_int()
        child = ctypes.c_ulong()
        if not self._lib.XTranslateCoordinates(
                self._display, ctypes.c_ulong(window),
                ctypes.c_ulong(self.root()), 0, 0, ctypes.byref(x),
                ctypes.byref(y), ctypes.byref(child)):
            return None
        return x.value, y.value, attributes.width, attributes.height

    def fullscreen_on(self, window, monitor):
        """Ask for `window` to be fullscreen on Xinerama monitor `monitor`
        alone (EWMH _NET_WM_FULLSCREEN_MONITORS)."""
        return self._ask_window_manager(
            window, "_NET_WM_FULLSCREEN_MONITORS",
            (monitor, monitor, monitor, monitor, _SOURCE_APPLICATION))

    def set_fullscreen(self, window, on):
        """Ask the window manager to make `window` fullscreen or not."""
        fullscreen = self._atom("_NET_WM_STATE_FULLSCREEN")
        if not fullscreen:
            return False
        return self._ask_window_manager(
            window, "_NET_WM_STATE",
            (_NET_WM_STATE_ADD if on else _NET_WM_STATE_REMOVE, fullscreen,
             0, _SOURCE_APPLICATION))

    def move_resize(self, window, x, y, width, height):
        self._lib.XMoveResizeWindow(
            self._display, ctypes.c_ulong(window), x, y, width, height)


@contextmanager
def _x_window_control(display):
    """Like _x_windows, with the window-control operations; or None."""
    lib = _load_xlib()
    handle = None
    if lib is not None and display:
        handle = lib.XOpenDisplay(str(display).encode())
    if not handle:
        yield None
        return
    handle = ctypes.c_void_p(handle)
    previous = lib.XSetErrorHandler(_IGNORE_X_ERROR)
    try:
        try:
            control = _XlibWindowControl(lib, handle)
        except AttributeError:
            control = None
        yield control
    finally:
        try:
            lib.XSetErrorHandler(previous)
        finally:
            lib.XCloseDisplay(handle)


def _class_toplevels(windows, wanted, depth=_WINDOW_SEARCH_DEPTH,
                     budget=_WINDOW_SEARCH_BUDGET):
    """Every `wanted` toplevel, mapped or not, looking inside WM frames."""
    found = []
    pending = [(windows.root(), 0)]
    while pending and budget > 0:
        window, level = pending.pop(0)
        budget -= 1
        names = ()
        if level:
            names = tuple(str(name).lower()
                          for name in windows.wm_classes(window))
            if wanted in names:
                if not windows.is_override_redirect(window):
                    found.append(window)
                continue
        if _is_wm_frame(names) and level < depth:
            pending.extend(
                (child, level + 1) for child in windows.children(window))
    return found


def _instance_windows(windows, wm_class, pids):
    """The `wm_class` toplevels owned by one of `pids` (any, when None)."""
    wanted = str(wm_class or "").strip().lower()
    if not wanted:
        return []
    found = _class_toplevels(windows, wanted)
    if pids is None:
        return found
    owned = {int(pid) for pid in pids}
    return [window for window in found if windows.pid(window) in owned]


def _virtual_desktops(windows, desktop_class, pids):
    """The windows of Wine's virtual desktops that are one of `pids`'.

    "Keep the mouse inside the window" puts the game in one: the window on
    the player's desktop is then explorer.exe's. Any Wine program may have
    one, so none is taken without the PIDs that say whose it is.
    """
    return _instance_windows(windows, desktop_class, pids) if pids else []


def _inside(windows, desktop, wm_class):
    """The game's own windows in a virtual desktop, mapped or not: its
    direct children, which no window manager looks after."""
    wanted = str(wm_class or "").strip().lower()
    return [child for child in windows.children(desktop)
            if wanted in (str(name).lower()
                          for name in windows.wm_classes(child))]


def _with_window_control(display, windows, action, default=0):
    """Run `action(windows)` on an open display; `default` when there is
    none."""
    if windows is not None:
        return action(windows)
    target = str(display if display is not None
                 else os.environ.get("DISPLAY", "")).strip()
    if not target:
        return default
    try:
        with _x_window_control(target) as opened:
            if opened is None:
                return default
            return action(opened)
    except Exception:
        return default


def count_instance_windows(wm_class, pids=None, display=None, windows=None):
    """How many `wm_class` toplevels belong to `pids`, mapped or not."""
    return _with_window_control(
        display, windows,
        lambda opened: len(_instance_windows(opened, wm_class, pids)))


def hide_instance_windows(wm_class, pids=None, display=None, windows=None,
                          desktop_class=""):
    """Withdraw every on-screen window of one game; how many were.

    Zero, never an error, when the display or libX11 is not there.
    """
    def action(opened):
        hidden = 0
        for window in _instance_windows(opened, wm_class, pids) \
                + _virtual_desktops(opened, desktop_class, pids):
            if not opened.is_presentable(window):
                continue
            # The window manager forgets a withdrawn window was fullscreen.
            opened.set_cardinal(window, HIDDEN_PROPERTY,
                                2 if opened.is_fullscreen(window) else 1)
            if opened.withdraw(window):
                hidden += 1
        opened.flush()
        return hidden

    return _with_window_control(display, windows, action)


def show_instance_windows(wm_class, pids=None, display=None, windows=None,
                          desktop_class=""):
    """Map back the windows hide_instance_windows withdrew; how many."""
    def action(opened):
        shown = 0
        for window in _instance_windows(opened, wm_class, pids) \
                + _virtual_desktops(opened, desktop_class, pids):
            hidden = opened.cardinal(window, HIDDEN_PROPERTY)
            if not hidden:
                continue
            opened.delete_property(window, HIDDEN_PROPERTY)
            if not opened.is_mapped(window):
                opened.map(window)
            if hidden == 2:
                opened.set_fullscreen(window, True)
            shown += 1
        opened.flush()
        return shown

    return _with_window_control(display, windows, action)


def close_instance_windows(wm_class, pids=None, display=None, windows=None,
                           desktop_class=""):
    """Ask one game's windows to close, hidden ones included; how many.

    In a virtual desktop it is the game's window that is asked, as without
    one. Wine answers for the desktop by ending every program in it, which
    leaves the game no time to save the open world.
    """
    def action(opened):
        asked = 0
        for desktop in _virtual_desktops(opened, desktop_class, pids):
            asked += sum(bool(opened.ask_to_close(window))
                         for window in _inside(opened, desktop, wm_class)
                         if opened.is_mapped(window))
        for window in _instance_windows(opened, wm_class, pids):
            mapped = opened.is_presentable(window)
            if not mapped and not opened.cardinal(window, HIDDEN_PROPERTY):
                # One of the windows Wine keeps unmapped for itself.
                continue
            if opened.ask_to_close(window):
                asked += 1
        opened.flush()
        return asked

    return _with_window_control(display, windows, action)


def bring_instance_windows_forward(wm_class, pids=None, display=None,
                                   windows=None, desktop_class=""):
    """Raise and focus one game's windows; how many it has on the desktop.

    Zero when it has none -- only the windows Wine keeps unmapped for
    itself, or none at all -- and when the display or libX11 is not there.
    A virtual desktop is there before the game is: it counts once the game
    has a window in it, one that is minimized there included.
    """
    def action(opened):
        shown = 0
        for window in _instance_windows(opened, wm_class, pids) + [
                desktop for desktop in _virtual_desktops(
                    opened, desktop_class, pids)
                if _inside(opened, desktop, wm_class)]:
            if not opened.is_on_desktop(window):
                continue
            opened.activate(window)
            shown += 1
        opened.flush()
        return shown

    return _with_window_control(display, windows, action)


# --- the monitor a fullscreen window is on (#503) --------------------------
#
# Wine makes its virtual desktop's X window at the top-left corner of the
# screen, as large as the primary monitor, and fullscreen when it is exactly
# that size (winex11 desktop.c, is_desktop_fullscreen; the monitor list it
# gives the window manager for other fullscreen windows is never sent for
# that one). The window manager then fullscreens it on the monitor it
# overlaps most, which is the one at the top-left corner: on a layout whose
# primary monitor is somewhere else, the game plays on another monitor, at
# that monitor's size.


def _centre_inside(geometry, rect):
    x, y, width, height = geometry
    left, top, monitor_width, monitor_height = rect
    centre_x, centre_y = x + width // 2, y + height // 2
    return (left <= centre_x < left + monitor_width
            and top <= centre_y < top + monitor_height)


def _fullscreen_toplevels(windows, wm_class, rect):
    """(on-screen fullscreen `wm_class` toplevels, those not on `rect`)."""
    wanted = str(wm_class or "").strip().lower()
    if not wanted:
        return [], []
    fullscreen = [window for window in _presentable_toplevels(windows, wanted)
                  if windows.is_fullscreen(window)]
    away = []
    for window in fullscreen:
        geometry = windows.geometry(window)
        if geometry is not None and not _centre_inside(geometry, rect):
            away.append(window)
    return fullscreen, away


def fullscreen_away_from(wm_class, rect, display=None, windows=None):
    """How many fullscreen `wm_class` toplevels are on another monitor than
    the one at `rect` = (x, y, width, height).

    None while there is no fullscreen one on screen, the display or libX11
    included: nothing to place yet, or ever.
    """
    def action(opened):
        fullscreen, away = _fullscreen_toplevels(opened, wm_class, rect)
        return len(away) if fullscreen else None

    return _with_window_control(display, windows, action, default=None)


def fullscreen_on_monitor(wm_class, monitor, rect, display=None,
                          windows=None, move=False):
    """Ask for each fullscreen `wm_class` toplevel away from `rect` to be
    fullscreen on that monitor, number `monitor`; how many were asked.

    Through EWMH's _NET_WM_FULLSCREEN_MONITORS, which mutter and its forks
    take. With `move`, for a window manager that does not: fullscreen off,
    the window moved onto `rect`, and fullscreen on again, which a window
    manager does on the monitor the window is on. Zero, never an error,
    when the display or libX11 is not there.
    """
    def action(opened):
        _, away = _fullscreen_toplevels(opened, wm_class, rect)
        for window in away:
            if move:
                opened.set_fullscreen(window, False)
                opened.move_resize(window, *rect)
                opened.set_fullscreen(window, True)
            else:
                opened.fullscreen_on(window, monitor)
        if away:
            opened.flush()
        return len(away)

    return _with_window_control(display, windows, action)
