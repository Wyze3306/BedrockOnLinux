"""bol.virtual_desktop — Minecraft inside Wine's virtual desktop.

"Keep the mouse inside the window" (``confine_cursor``, or
BOL_CONFINE_CURSOR=1) runs the game in a Wine virtual desktop, where cursor
clipping is reliable because Wine owns the one X window (#26). That desktop
is as large as the screen and fullscreen, so it has no title bar of the
window manager's; the game's title bar is one Wine draws inside it. The
minimize button there minimizes the game *inside* the desktop: the game
shrinks to a small bar in the desktop's corner, and the desktop stays where
it was, over everything, still showing the game's last frame (#189).

src/desktop-bridge.c reports from inside Wine when the game is minimized.
The launcher then minimizes the desktop's X window, as the window manager's
own button would, and once that window is back on screen -- from the taskbar,
like any other -- restores the game in it. Measured on Xvfb with openbox:
the screen is the desktop's again while the game is minimized, and the game
comes back maximized and drawing.

The game draws through Vulkan into an X window of its own, inside the one
Wine made for the game's window. Wine places it at the client area when it
creates it, below the title bar Wine draws, and after that only resizes it:
the engine's winex11 keeps that window's position in client coordinates
(third_party/winegdk-native5/0005, for #78), which is (0, 0) for the game's
own window, so the move a frame change calls for is never sent. Switching to
fullscreen takes the title bar away, and the picture stayed where it was:
a band of the window's white background along the top, and the bottom of
the picture, the hotbar with it, below the screen (#202). Resizing the
window does not help, since Wine then sends the new size alone. The bridge
also reports where the client area starts inside the game's X window, and
the launcher moves the X windows in it there. Measured in a headless
gamescope at 1600x900: after F11 the game's window is 1606x906 at -3,-3,
with a 3-pixel frame, and its picture's X window moves from 4,30 to 3,3.

Wine makes the desktop's X window at the screen's top-left corner, the size
of the primary monitor, and fullscreen. The window manager fullscreens it on
the monitor it overlaps most, which on a layout whose primary monitor is not
the one at the top-left corner is another monitor: the game played there,
at that monitor's size (#503). The launcher asks the window manager for the
primary monitor instead, and, should it not take that request, moves the
desktop onto that monitor and makes it fullscreen again. Measured with
Muffin as a nested Wayland compositor, its own Xwayland and two monitors,
the primary one on the right: the desktop went fullscreen on the left one,
and was on the primary one as soon as the window manager was asked.
"""
# SPDX-License-Identifier: MIT

import hashlib
import os
import queue
import re
import struct
import subprocess
import tempfile
import threading
import time
import zlib
from pathlib import Path

from . import storeart, winehelper, x11
from .config import APP, DATA, LOGS, XDG_DATA_HOME
from .prefix import _mc_running
from .util import env_flag, load_settings

EXE = "desktop-bridge.exe"
# The class Wine gives the virtual desktop's X window ("Wine Desktop").
DESKTOP_CLASS = "explorer.exe"
# EWMH _NET_WM_ICON sizes: exact integer multiples of the 8x8 launcher blocks
# so pixel art stays sharp on both 1x and 2x docks.
_ICON_SIZES = (48, 128)
# Leave ~10% transparent margin on each side (~80% content size) to match
# GNOME HIG / freedesktop dock icon optical proportions.
_ICON_FILL = 0.8
_PIXEL_ICON_EDITIONS = frozenset(
    {"release", "preview", "dungeons", "dungeons2", "legends", "uwp"})
_EDITION_TITLES = {
    "release": "Minecraft",
    "preview": "Minecraft Preview",
    "education": "Minecraft Education",
    "uwp": "Minecraft",
    "dungeons": "Minecraft Dungeons",
    "dungeons2": "Minecraft Dungeons II",
    "legends": "Minecraft Legends",
}

# The launch starts xodus-cli and the Steam runtime first; the game's own
# process follows them by several seconds.
_PROCESS_CEILING = 120.0
_POLL = 0.5
# How long a window manager may take to act on a minimize request before the
# launcher stops waiting for the desktop to leave the screen.
_ICONIFY_GRACE = 5.0
# How long a reported client area waits for the X window the game draws in:
# the game makes its swap chain after its window, behind its loading screen.
_PLACE_GRACE = 60.0
# How long the launcher looks for a fullscreen desktop to put on the primary
# monitor: one the size of another monitor never is fullscreen.
_DESKTOP_GRACE = 30.0
# How long a window manager may take to move the desktop when asked.
_MONITOR_GRACE = 2.0


def requested(settings=None, environ=None):
    """Whether this launch runs the game in a Wine virtual desktop."""
    source = os.environ if environ is None else environ
    if env_flag(source.get("BOL_CONFINE_CURSOR")):
        return True
    settings = load_settings() if settings is None else settings
    return bool(settings.get("confine_cursor", False))


def _log(message):
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        with open(LOGS / "virtual-desktop.log", "a") as log:
            log.write(f"{time.strftime('%F %T')} {message}\n")
    except OSError:
        pass


def _pump(stream, lines):
    for line in stream:
        lines.put(line.strip())
    lines.put(None)


def _client_area(line):
    """(X window, x, y) from a bridge's "client" line, or None."""
    fields = line.split()
    if len(fields) != 4 or fields[0] != "client":
        return None
    try:
        window, x, y = int(fields[1], 0), int(fields[2]), int(fields[3])
    except ValueError:
        return None
    if window <= 0 or not (0 <= x < 4096 and 0 <= y < 4096):
        return None
    return window, x, y


def _place(placement, display):
    """Put the game's picture at its client area; True once that is done."""
    window, x, y = placement
    moved = x11.place_child_windows(window, x, y, display)
    if moved is None:
        return False
    if moved:
        _log(f"client area at {x},{y} in the game's window: moved the "
             f"picture there")
    return True


class _Monitor:
    """Puts a fullscreen virtual desktop on the primary monitor (#503)."""

    def __init__(self, display):
        self._display = display
        self._target = x11.primary_monitor(display)
        # None, then "asked" (EWMH), then "moved" (fullscreen off and on).
        self._stage = None
        self._since = time.monotonic()

    def step(self):
        """One look at the desktop; False once there is nothing left to do."""
        if self._target is None:
            return False
        index, rect = self._target
        away = x11.fullscreen_away_from(DESKTOP_CLASS, rect, self._display)
        waited = time.monotonic() - self._since
        if away is None:
            # Not on screen yet, or not fullscreen: Wine makes it so only
            # when it is exactly the primary monitor's size. Being moved,
            # it may be neither for a moment.
            if self._stage is None:
                return waited < _DESKTOP_GRACE
            return waited < _MONITOR_GRACE
        if not away:
            if self._stage is not None:
                _log("virtual desktop on the primary monitor now")
            return False
        where = "%dx%d at %d,%d" % (rect[2], rect[3], rect[0], rect[1])
        if self._stage is None:
            x11.fullscreen_on_monitor(DESKTOP_CLASS, index, rect,
                                      self._display)
            _log(f"virtual desktop fullscreen on another monitor: asked the "
                 f"window manager for the primary one ({where}, monitor "
                 f"{index})")
            self._stage, self._since = "asked", time.monotonic()
            return True
        if waited < _MONITOR_GRACE:
            return True
        if self._stage == "asked":
            x11.fullscreen_on_monitor(DESKTOP_CLASS, index, rect,
                                      self._display, move=True)
            _log("the window manager left the virtual desktop where it "
                 "was: moved it to the primary monitor and made it "
                 "fullscreen again")
            self._stage, self._since = "moved", time.monotonic()
            return True
        _log("the window manager kept the virtual desktop on another "
             "monitor")
        return False


def _edition_title(edition=None):
    """Display title for the virtual desktop window of `edition`."""
    eid = str((edition or {}).get("id") or "release").strip().lower()
    if eid in _EDITION_TITLES:
        return _EDITION_TITLES[eid]
    return str((edition or {}).get("name") or "").strip() or "Minecraft"


def _matrix_to_cardinals(matrix, sizes=_ICON_SIZES, fill=_ICON_FILL):
    """Scale a square hex-colour pixel matrix to EWMH _NET_WM_ICON cardinals,
    centered with transparent dock padding (``fill`` of the canvas)."""
    rows = len(matrix)
    if not rows:
        return None
    cols = len(matrix[0])
    if not cols:
        return None
    grid = [
        [0xFF000000 | int(str(color).lstrip("#"), 16) for color in row]
        for row in matrix
    ]
    out = []
    for size in sizes:
        # Snap inner size to an exact multiple of the grid so every pixel edge
        # stays razor-sharp with no sub-pixel distortion.
        inner_w = min(size, max(cols, round(size * fill / cols) * cols))
        inner_h = min(size, max(rows, round(size * fill / rows) * rows))
        pad_x = (size - inner_w) // 2
        pad_y = (size - inner_h) // 2
        out.append(size)
        out.append(size)
        for y in range(size):
            if pad_y <= y < pad_y + inner_h:
                src_row = grid[((y - pad_y) * rows) // inner_h]
                for x in range(size):
                    if pad_x <= x < pad_x + inner_w:
                        out.append(src_row[((x - pad_x) * cols) // inner_w])
                    else:
                        out.append(0)
            else:
                out.extend((0,) * size)
    return tuple(out)


def _image_to_cardinals(source, sizes=_ICON_SIZES, fill=_ICON_FILL):
    """Decode a PNG/JPEG file or bytes into EWMH _NET_WM_ICON cardinals,
    centered with transparent dock padding (``fill`` of the canvas)."""
    try:
        from PySide6.QtCore import Qt  # noqa: PLC0415
        from PySide6.QtGui import QImage, QPainter  # noqa: PLC0415
    except ImportError:
        return None
    image = QImage()
    if isinstance(source, (Path, str)):
        if not image.load(str(source)):
            return None
    else:
        if not image.loadFromData(source):
            return None
    if image.isNull():
        return None
    image = image.convertToFormat(QImage.Format_ARGB32)
    out = []
    for size in sizes:
        inner = max(1, min(size, int(round(size * fill))))
        scaled = image.scaled(
            inner, inner, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        canvas = QImage(size, size, QImage.Format_ARGB32)
        canvas.fill(0)
        painter = QPainter(canvas)
        painter.drawImage(
            (size - scaled.width()) // 2,
            (size - scaled.height()) // 2,
            scaled)
        painter.end()
        canvas = canvas.convertToFormat(QImage.Format_ARGB32)
        raw = bytes(canvas.constBits())
        bpl = canvas.bytesPerLine()
        row_fmt = f"={size}I"
        row_bytes = size * 4
        out.append(size)
        out.append(size)
        for y in range(size):
            start = y * bpl
            out.extend(struct.unpack(row_fmt, raw[start:start + row_bytes]))
    return tuple(out)


def _edition_icon(edition=None, sizes=_ICON_SIZES):
    """EWMH _NET_WM_ICON cardinals matching the launcher's logo for `edition`."""
    eid = str((edition or {}).get("id") or "release").strip().lower()
    product = (edition or {}).get("product")
    try:
        from . import mc_style  # noqa: PLC0415
    except ImportError:
        return None
    icon_file = mc_style._EDITION_ICON_FILES.get(eid)
    if icon_file:
        path = mc_style._ASSETS_DIR / icon_file
        if path.is_file():
            cardinals = _image_to_cardinals(path, sizes)
            if cardinals:
                return cardinals
    if eid not in _PIXEL_ICON_EDITIONS and product:
        cached = storeart.ART_CACHE / f"{product}.img"
        if cached.is_file():
            cardinals = _image_to_cardinals(cached, sizes)
            if cardinals:
                return cardinals
    if eid == "release":
        matrix = mc_style._BE_GRASS_8X8
    elif eid == "preview":
        matrix = mc_style._BE_PREVIEW_8X8
    else:
        matrix = (mc_style._EDITION_FALLBACK_MATRICES.get(eid)
                  or mc_style._BE_GRASS_8X8)
    return _matrix_to_cardinals(matrix, sizes)


def _largest_icon_frame(cardinals):
    """Return (width, height, argb_pixels) of the largest frame in `cardinals`."""
    if not cardinals:
        return None
    best = None
    total = len(cardinals)
    index = 0
    while index + 2 <= total:
        width, height = int(cardinals[index]), int(cardinals[index + 1])
        step = 2 + width * height
        if width <= 0 or height <= 0 or index + step > total:
            return best
        if best is None or width * height > best[0] * best[1]:
            best = (width, height, cardinals[index + 2:index + step])
        index += step
    return best


def _encode_png_rgba(width, height, argb_pixels):
    """Encode ARGB32 (0xAARRGGBB) pixels as a standard RGBA PNG byte string."""
    def chunk(kind, data):
        body = kind + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))

    rows = bytearray()
    for y in range(height):
        rows.append(0)  # filter type 0 (None)
        start = y * width
        for px in argb_pixels[start:start + width]:
            rows.append((px >> 16) & 0xFF)  # R
            rows.append((px >> 8) & 0xFF)   # G
            rows.append(px & 0xFF)          # B
            rows.append((px >> 24) & 0xFF)  # A
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(rows), 6)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", idat)
            + chunk(b"IEND", b""))


def _write_if_changed(path, data):
    """Atomically write `data` (bytes) to `path` only when it differs; return
    True if the file was updated."""
    try:
        if path.is_file() and path.read_bytes() == data:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, staged = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.chmod(staged, 0o644)
        os.replace(staged, path)
    except Exception:
        try:
            os.unlink(staged)
        except OSError:
            pass
        raise
    return True


def _in_flatpak(environ=None, flatpak_info=Path("/.flatpak-info")):
    source = os.environ if environ is None else environ
    return bool(source.get("FLATPAK_ID")) or Path(flatpak_info).is_file()


def _launcher_exec():
    """The Exec value that opens the launcher, as its shortcuts start it."""
    try:
        from .shortcuts import launcher_exec_line  # noqa: PLC0415
        return launcher_exec_line()
    except Exception:                                     # noqa: BLE001
        return "true"


def _ensure_desktop_entry(edition, title, icon, *, data_dir=None,
                          apps_dir=None, exec_line=None, environ=None,
                          flatpak_info=Path("/.flatpak-info")):
    """Write a hidden NoDisplay=true .desktop entry and PNG icon so GNOME
    Shell, which finds an XWayland window's app through the entry its
    _GTK_APPLICATION_ID names rather than through _NET_WM_ICON, shows the
    edition's logo and name; return the entry's ID, or None.

    The entry opens the launcher, so that the game pinned to the dock from
    its running window starts something. Nothing is written from Flatpak:
    the entry would land in the sandbox's own data directory, which the
    desktop never reads, and GNOME Shell shows a sandboxed window as the
    Flatpak's own app anyway.
    """
    if _in_flatpak(environ, flatpak_info):
        return None
    eid = re.sub(
        r"[^a-z0-9-]+", "-",
        str((edition or {}).get("id") or "release").strip().lower()
    ).strip("-") or "release"
    app_id = f"{APP}-desktop-{eid}"
    frame = _largest_icon_frame(icon)
    if frame is None:
        return None
    icons_dir = (Path(data_dir) if data_dir is not None else DATA) / "icons"
    apps_root = (Path(apps_dir) if apps_dir is not None
                 else XDG_DATA_HOME / "applications")
    desktop_path = apps_root / f"{app_id}.desktop"
    try:
        png = _encode_png_rgba(*frame)
        digest = hashlib.sha256(png).hexdigest()[:8]
        # Content-hashed icon filename busts GNOME Shell's StTextureCache
        # (which caches GFileIcon textures by path for the whole session).
        icon_path = icons_dir / f"{app_id}-{digest}.png"
        _write_if_changed(icon_path, png)
        # "-" ends the ID: "dungeons*" would take Dungeons II's icon too.
        for stale in icons_dir.glob(f"{app_id}-*.png"):
            if stale != icon_path:
                try:
                    stale.unlink()
                except OSError:
                    pass
        command = _launcher_exec() if exec_line is None else exec_line
        entry = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={title}\n"
            f"Exec={command}\n"
            f"Icon={icon_path}\n"
            "Terminal=false\n"
            "Categories=Game;\n"
            "NoDisplay=true\n"
        ).encode("utf-8")
        _write_if_changed(desktop_path, entry)
    except OSError:
        return None
    return app_id


class _Identity:
    """Gives the virtual desktop's X window the launched edition's name and
    logo so GNOME Dock and taskbars show the game instead of explorer.exe."""

    def __init__(self, display, edition=None):
        self._display = display
        self._title = _edition_title(edition)
        self._icon = _edition_icon(edition)
        self._app_id = _ensure_desktop_entry(edition, self._title, self._icon)
        self._stamped = set()
        self._since = time.monotonic()

    def step(self):
        """Stamp the desktop window once on screen; False when done."""
        stamped = x11.set_window_identity(
            DESKTOP_CLASS, title=self._title, app_id=self._app_id,
            icon=self._icon, display=self._display, skip=self._stamped)
        if stamped:
            self._stamped.update(stamped)
            _log(f"virtual desktop identity set: {self._title!r}"
                 + (f" ({self._app_id})" if self._app_id else ""))
            return False
        return time.monotonic() - self._since < _DESKTOP_GRACE


def _follow(proc, display, monitor=None, identity=None):
    """Mirror the game's window onto the desktop's X windows."""
    lines = queue.Queue()
    threading.Thread(target=_pump, args=(proc.stdout, lines),
                     name="desktop-bridge-output", daemon=True).start()
    # None: nothing to undo. "asked": the window manager was asked to
    # minimize the desktop. "hidden": it did, and the desktop coming back
    # on screen means the player wants the game back.
    state, asked_at = None, 0.0
    # Where the game's picture belongs, until it is there.
    placement, reported_at = None, 0.0
    while _mc_running() and proc.poll() is None:
        if monitor is not None and not monitor.step():
            monitor = None
        if identity is not None and not identity.step():
            identity = None
        try:
            line = lines.get(timeout=_POLL)
        except queue.Empty:
            line = ""
        if line is None:
            return
        reported = _client_area(line)
        if reported is not None:
            placement, reported_at = reported, time.monotonic()
        if placement is not None:
            if _place(placement, display):
                placement = None
            elif time.monotonic() - reported_at > _PLACE_GRACE:
                _log("no X window to move inside the game's window")
                placement = None
        if line == "iconic":
            if x11.iconify_windows(DESKTOP_CLASS, display):
                state, asked_at = "asked", time.monotonic()
                _log("game minimized: minimizing the virtual desktop")
            else:
                _log("game minimized, but no virtual desktop window to "
                     "minimize")
            continue
        if line == "normal":
            state = None
            continue
        if state is None:
            continue
        shown = x11.find_presentable_window(DESKTOP_CLASS, display)
        if state == "asked":
            if not shown:
                state = "hidden"
            elif time.monotonic() - asked_at > _ICONIFY_GRACE:
                _log("the window manager did not minimize the desktop")
                state = None
        elif shown:
            _log("virtual desktop back on screen: restoring the game")
            proc.stdin.write("restore\n")
            proc.stdin.flush()
            state = None


def _watch(display, edition=None):
    """Run the bridge for this session; never raises."""
    proc = None
    try:
        started = time.monotonic()
        while not _mc_running():
            if time.monotonic() - started >= _PROCESS_CEILING:
                return
            time.sleep(_POLL)
        monitor = _Monitor(display)
        identity = _Identity(display, edition)
        prepared = winehelper.command(EXE)
        if prepared is None:
            while _mc_running() and (monitor is not None
                                     or identity is not None):
                if monitor is not None and not monitor.step():
                    monitor = None
                if identity is not None and not identity.step():
                    identity = None
                if monitor is not None or identity is not None:
                    time.sleep(_POLL)
            return
        argv, env = prepared
        proc = subprocess.Popen(argv, env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True,
                                errors="replace")
        _follow(proc, display, monitor, identity)
    except Exception as exc:                              # noqa: BLE001
        _log(f"failed: {type(exc).__name__}: {exc}")
    finally:
        if proc is not None:
            # Closing its input is what ends the bridge.
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()


def start(settings, environ=None, display=None, edition=None):
    """Bridge this launch's virtual desktop, if it has one; the thread."""
    if not display or not requested(settings, environ):
        return None
    watcher = threading.Thread(target=_watch, args=(display, edition),
                               name="desktop-bridge", daemon=True)
    watcher.start()
    return watcher
