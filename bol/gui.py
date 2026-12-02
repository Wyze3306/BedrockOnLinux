"""bol.gui — the desktop GUI (PySide6)."""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import ctypes
import html
import inspect
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import (
    QObject, QPoint, QPointF, QRect, QSize, QSocketNotifier, Qt, QThread, QTimer, Signal,
    Slot,
)
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStackedWidget,
    QStyle, QStyledItemDelegate, QTabWidget, QTextBrowser, QTextEdit,
    QVBoxLayout, QWidget,
)

from .auth import (NativeAuth, msa_logout, msa_signed_in, msa_gamertag,
                   msa_signed_out_by_update)
from .config import (
    APP, FLATPAK_APP_ID, GAMES, LOGS, PRETTY, VERSION, WINEGDK_BUILD_REV,
    get_install_location, clear_install_location, default_install_location,
    is_relocation_allowed,
)
from .relocation import migrate_data, paths_overlap, DIRS_TO_MOVE, FILES_TO_MOVE
from .content import game_content_dir, import_content
from .doctor import acknowledge_gpu_crash, gpu_crash_acknowledgement_status
from .games import (installed_builds, installed_versions, list_editions,
                    list_versions, remove_build)
from .gamesetup import setup_or_join
from . import betterrtx, discord, engine_arch, gpus
from .artwork import get_cached_artwork
from .branding import LINUX_SPLASHES
from .inject import dll_settings_dir, run_injector
from . import icons
from .gui_installations import InstallationsPage
from .gui_profiles import ProfilesPage
from .launch import (direct_launch_readiness, launch, session_notice_title,
                     single_window_session)
from . import saves
from .mc_style import (
    McAvatarBadge, McChevron, McClickableBox, McHeaderTab, McIconToggleButton,
    McPlayButton, McRailActionButton, McRailEditionButton, MinecraftStage,
    OreInputDialog, OreMessageBox, OreScrollArea, load_minecraft_font,
    make_block_pixmap, make_chest_pixmap, wrap_ore_dialog,
)
from .navigation import ControllerNav
from . import log, supervision
from .log import BolError, Cancelled, _LEVELS, desktop_notify, is_fixable, warn
from .prefix import _mc_running, kill_wine, prefix_operation_lock, reset_prefix
from .profiles import (
    create_profile, current_profile_info, current_profile_name, delete_profile,
    list_profiles, play_launch_command, profile_launch_command,
    profile_shortcuts_supported, relaunch_with_profile, open_profile_window,
    rename_profile, require_profile_shortcuts_supported,
    require_shortcuts_supported, write_play_shortcut, write_profile_shortcut,
)
from . import feed, netpolicy, rollback
from .update import check_for_update, describe_install, self_update
from .util import load_settings, save_settings, format_display_version, mc_releases, gh_releases

try:
    import shiboken6
except ImportError:  # pragma: no cover - shiboken6 ships alongside PySide6
    shiboken6 = None

# QProgressBar counts in C++ ints, so a download measured in bytes gets a
# scale of its own and the byte counts stay in Python, where they fit. Fine
# enough for a bar: one step is a tenth of a percent.
BAR_STEPS = 1000


# The only link schemes a changelog may open. The text comes off the network
# (feedback.minecraft.net articles, GitHub release notes), and a QTextBrowser
# left to open its own links hands any scheme to the desktop -- file:, smb:,
# ssh:, steam: and whatever else has a handler (#379).
_LINK_SCHEMES = ("http", "https")


def _web_link(url) -> bool:
    """True if ``url`` (a str or QUrl) is an http(s) link with a host."""
    text = url.toString() if hasattr(url, "toString") else str(url or "")
    m = re.match(r"\s*([A-Za-z][A-Za-z0-9+.-]*)://([^/?#\s]+)", text)
    return bool(m) and m.group(1).lower() in _LINK_SCHEMES


def _href(url) -> str:
    """``url`` quoted for an href attribute, or "" if it is not a web link."""
    return html.escape(str(url), quote=True) if url and _web_link(url) else ""


def _open_web_link(url) -> bool:
    """Open an http(s) ``url`` in the browser; refuse every other scheme."""
    if not _web_link(url):
        warn(f"Not opening a non-web link from the changelog: "
             f"{url.toString() if hasattr(url, 'toString') else url}")
        return False
    return bool(QDesktopServices.openUrl(url))


def _guard_links(view):
    """Route a QTextBrowser's link clicks through _open_web_link().

    setOpenLinks(False) is the half that is easy to miss: without it the
    browser follows the link itself with setSource(), which would show a
    file: URL's contents in the changelog.
    """
    view.setOpenExternalLinks(False)
    view.setOpenLinks(False)
    view.anchorClicked.connect(_open_web_link)
    return view


def _alive(widget) -> bool:
    """True if `widget`'s underlying C++ object hasn't been destroyed.

    Worker threads and QTimer.singleShot callbacks are asynchronous: they
    can still be pending when the window that owns them goes away (the
    window closed, or torn down between tests, while a background job is
    in flight). Without this guard the callback runs anyway and touches a
    widget whose C++ side is already gone, raising "libshiboken: Internal
    C++ object already deleted" from inside the Qt event loop.
    """
    if widget is None:
        return False
    if shiboken6 is None:
        return True
    return shiboken6.isValid(widget)


def _desktop_error(message: str) -> None:
    warn(message)
    desktop_notify(message)


# ======================================================================
# Stale-display (XWayland) recovery
#
# Under Wayland, $DISPLAY commonly points at an XWayland X11 socket that can
# go stale (e.g. XWayland restarts between login and launch). The old Tk GUI
# recovered by constructing CTk() and catching the resulting TclError, then
# retrying against another of the user's own X11 sockets.
#
# Qt's xcb platform plugin cannot be recovered the same way: on a failed
# server connection it logs "could not connect to display" and aborts the
# process natively, before control ever returns to Python -- there is no
# catchable exception to retry on. So this probes and repoints $DISPLAY
# *before* QApplication is ever constructed, by connecting directly to the
# candidate X11 sockets, rather than construct-and-catch.
# ======================================================================


def _owned_x11_socket_displays(socket_dir=None, uid=None):
    """Numeric-sorted (":N", ...) tuple of X11 sockets under socket_dir that
    are actually AF_UNIX sockets owned by uid (defaults to the current user
    and /tmp/.X11-unix)."""
    if socket_dir is None:
        socket_dir = Path("/tmp/.X11-unix")
    else:
        socket_dir = Path(socket_dir)
    if uid is None:
        uid = os.getuid()
    try:
        entries = list(socket_dir.iterdir())
    except OSError:
        return ()
    displays = []
    for entry in entries:
        name = entry.name
        if not name.startswith("X") or not name[1:].isdigit():
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        if not stat.S_ISSOCK(st.st_mode) or st.st_uid != uid:
            continue
        displays.append(int(name[1:]))
    return tuple(f":{n}" for n in sorted(displays))


def _x11_socket_is_live(socket_dir, display, timeout=0.5):
    """True if `display` (e.g. ':2') has a socket under socket_dir that
    actually accepts a connection -- a bound-but-unlistened or orphaned
    socket file is not enough."""
    if not display or not display.startswith(":"):
        return False
    num = display[1:].split(".", 1)[0]
    if not num.isdigit():
        return False
    path = Path(socket_dir) / f"X{num}"
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(timeout)
        probe.connect(str(path))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def _resolve_gui_display(environ=None, socket_dir=None, uid=None,
                          attempted=None):
    """Repoint environ['DISPLAY'] at a live, user-owned X11 socket before Qt
    ever tries to connect. Only probes when WAYLAND_DISPLAY is set (a pure
    X11 session has nothing more useful to recover to), and only moves off
    the current DISPLAY if it is not actually live. Returns the display
    string that should be used (also written back into environ when it
    changes); never raises."""
    if environ is None:
        environ = os.environ
    if socket_dir is None:
        socket_dir = Path("/tmp/.X11-unix")
    if uid is None:
        uid = os.getuid()
    current = environ.get("DISPLAY")
    if not environ.get("WAYLAND_DISPLAY"):
        return current
    if attempted is not None:
        attempted.append(current or "<unset>")
    if current and _x11_socket_is_live(socket_dir, current):
        return current
    for candidate in _owned_x11_socket_displays(socket_dir, uid=uid):
        if candidate == current:
            continue
        if attempted is not None:
            attempted.append(candidate)
        if _x11_socket_is_live(socket_dir, candidate):
            environ["DISPLAY"] = candidate
            return candidate
    return current


def _desktop_file_name(environ=None, flatpak_info="/.flatpak-info") -> str:
    """Desktop entry basename for Qt's Wayland app_id / desktop integration.

    Flatpak ships ``io.github.wyze3306.BedrockOnLinux.desktop``; every other
    packaging layout ships ``bedrock-on-linux.desktop``. Leaving
    ``QGuiApplication.desktopFileName`` unset makes Qt fall back to
    ``argv[0]`` (often ``python3``), breaking taskbar grouping and icons on
    Wayland desktops such as GNOME.
    """
    source = os.environ if environ is None else environ
    flatpak_id = str(source.get("FLATPAK_ID") or "").strip()
    if flatpak_id:
        return flatpak_id
    if Path(flatpak_info).is_file():
        return FLATPAK_APP_ID
    return APP


def _qt_argv(argv=None) -> list[str]:
    """Build QApplication argv with ``PRETTY`` as argv[0].

    On X11 Qt derives ``WM_CLASS`` from ``argv[0]`` during QApplication
    construction; passing ``sys.argv`` directly leaves ``WM_CLASS`` as
    ``python3`` or the script filename instead of ``BedrockOnLinux``, which
    our desktop entries advertise in ``StartupWMClass``.
    """
    args = list(sys.argv if argv is None else argv)
    return [PRETTY, *args[1:]]


def _set_process_name(name: str = PRETTY) -> bool:
    """Set the Linux process comm name (best-effort) so monitors show the app
    name instead of ``python3``."""
    if not sys.platform.startswith("linux"):
        return False
    raw = str(name or "").encode("utf-8")[:15]
    if not raw:
        return False
    try:
        libc = ctypes.CDLL(None)
        prctl = libc.prctl
        prctl.argtypes = (
            ctypes.c_int, ctypes.c_char_p,
            ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
        )
        prctl.restype = ctypes.c_int
        return prctl(15, raw, 0, 0, 0) == 0  # PR_SET_NAME
    except Exception:
        return False


def icon_candidates(module_file=None):
    """Where data/icon.png can be, in the order to try.

    Every packaging layout puts it somewhere different, and one of them has
    no copy next to bol/ at all: the Flatpak installs only the themed icon
    under /app, so dropping that path leaves the window, the title bar and
    the hero screen with no icon at all on the Flathub build.
    """
    here = Path(module_file or __file__).resolve().parent
    # A wheel puts bol/ in <prefix>/lib/pythonX.Y/site-packages and the icon
    # in that prefix's share/: a venv, ~/.local, a /gnu/store item (#306).
    wheel = ()
    if len(here.parents) > 3 and here.parent.name in ("site-packages",
                                                       "dist-packages"):
        wheel = (here.parents[3] /
                 "share/icons/hicolor/256x256/apps/bedrock-on-linux.png",)
    return (
        # source checkout, AppImage (usr/bin/data), .deb and .rpm
        # (/usr/lib/bedrock-on-linux/data)
        here.parent / "data/icon.png",
        here / "data/icon.png",
        *wheel,
        # Flatpak: the manifest installs the icon under the app-id name only
        Path("/app/share/icons/hicolor/256x256/apps/"
             "io.github.wyze3306.BedrockOnLinux.png"),
        # system icon theme, for a distribution package that ships only that
        Path("/usr/share/icons/hicolor/256x256/apps/bedrock-on-linux.png"),
    )


# ======================================================================
# Theme
# ======================================================================

def _chevron(color, up=False):
    """A chevron for drop-downs, as a file Qt style sheets can point at.

    Styling a combo box's drop-down takes its native arrow away, and a style
    sheet only reads images from files. Written once per colour into the
    cache; on any failure the arrow is simply missing, never the window.
    """
    from .config import CACHE  # noqa: PLC0415 - GUI-only helper
    name = f"chevron-{'up' if up else 'down'}-{color.lstrip('#')}.svg"
    path = CACHE / "ui" / name
    points = "2,8 6,4 10,8" if up else "2,4 6,8 10,4"
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" '
           'viewBox="0 0 12 12"><polyline points="' + points + '" fill="none" '
           f'stroke="{color}" stroke-width="1.8" stroke-linecap="round" '
           'stroke-linejoin="round"/></svg>')
    try:
        if not path.is_file() or path.read_text() != svg:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(svg)
    except OSError:
        return ""
    return path.as_posix()


@dataclass
class Theme:
    """Minecraft Launcher / Ore-UI palette used to generate the app's QSS."""
    dark: bool = True
    beta: bool = False

    def _pick(self, light, dark):
        return dark if self.dark else light

    @property
    def bg(self):        return self._pick("#e6e6e6", "#181818")
    @property
    def fg(self):        return self._pick("#161616", "#f2f2f2")
    @property
    def sub(self):       return self._pick("#525252", "#b0b0b0")
    @property
    def muted(self):     return self._pick("#737373", "#7d7d7d")
    @property
    def card(self):      return self._pick("#f5f5f5", "#242424")
    @property
    def card2(self):     return self._pick("#dedede", "#2e2e2e")
    @property
    def card3(self):     return self._pick("#cccccc", "#3a3a3a")
    @property
    def border(self):    return self._pick("#a8a8a8", "#444444")
    @property
    def rail_bg(self):   return self._pick("#dad7d2", "#312e2d")
    @property
    def rail_hov(self):  return self._pick("#e6e4e0", "#3e3a38")
    @property
    def rail_sel(self):  return self._pick("#c4c1bc", "#22201f")
    @property
    def rail_div(self):  return self._pick("#8c8983", "#080808")
    @property
    def rail_hi(self):   return self._pick("#f5f4f0", "#4d4947")
    @property
    def header_bg(self): return self._pick("#ededed", "#1a1a1a")
    @property
    def bar_bg(self):    return self._pick("#dedede", "#141414")
    @property
    def bar_box(self):   return self._pick("#ebebeb", "#202020")
    @property
    def red(self):       return "#d64237"
    @property
    def red_hov(self):   return "#be342a"
    @property
    def green(self):     return self._pick("#367d22", "#3c8527")
    @property
    def green_hov(self): return self._pick("#2e6b1d", "#4ca032")
    @property
    def green_dim(self): return self._pick("#dfeedb", "#1e301a")
    @property
    def gold(self):      return self._pick("#c28419", "#e3a832")
    @property
    def gold_hov(self):  return self._pick("#a87114", "#f2ba49")
    @property
    def gold_dim(self):  return self._pick("#f7ead0", "#332816")
    @property
    def blue(self):      return "#4a90d9"
    @property
    def accent(self):     return self.gold if self.beta else self.green
    @property
    def accent_hov(self): return self.gold_hov if self.beta else self.green_hov
    @property
    def accent_dim(self): return self.gold_dim if self.beta else self.green_dim
    @property
    def console_bg(self): return self._pick("#f3f2ee", "#0e0e0d")
    @property
    def console_fg(self): return self._pick("#277a3c", "#6ed888")

    def qss(self) -> str:
        return f"""
        QWidget {{
            background: transparent;
            color: {self.fg};
            font-family: "Noto Sans", "Segoe UI", "Inter", sans-serif;
            font-size: 13px;
        }}
        QMainWindow, #Root {{ background: {self.bg}; }}
        #Sidebar {{
            background: {self.rail_bg};
            border-right: 2px solid {self.rail_div};
        }}
        #HeaderBar {{
            background: {self.header_bg};
            border-bottom: 2px solid {self.rail_div};
        }}
        #ActionBar {{
            background: {self.bar_bg};
            border-top: 2px solid {self.rail_div};
            border-bottom: 1px solid {self.border};
        }}
        #SubPageWrap {{ background: {self.bg}; }}
        QDialog {{
            background: {self.bg};
            border: 2px solid {self.border};
            border-radius: 0px;
        }}
        QDialog QFrame#Card {{
            background: {self.card};
            border: 1px solid {self.border};
            border-radius: 0px;
        }}
        QFrame#Card {{
            background: {self.card};
            border: 1px solid {self.border};
            border-radius: 0px;
        }}
        QFrame#FeaturedSection {{
            background: transparent;
            border: none;
        }}
        QFrame#PlayBar {{
            background: {self._pick("#e0e0e0", "#1b1b1b")};
            border: none;
            border-top: 1px solid {self._pick("#b4b4b4", "#3c3c3c")};
            border-radius: 0px;
        }}
        QFrame#FeaturedBand {{
            background: {self._pick("#e6e6e6", "#1e1e1e")};
            border: none;
            border-top: 1px solid {self._pick("#ffffff", "#2c2c2c")};
            border-radius: 0px;
        }}
        QFrame#ContentHeaderBand {{
            background: {self._pick("#e8e8e8", "#1c1c1c")};
            border: none;
            border-bottom: 1px solid {self._pick("#bdbdbd", "#0e0e0e")};
            border-radius: 0px;
        }}
        QFrame#OreDialogFrame {{
            background: {self.bg};
            border: 2px solid {self._pick("#888888", "#080808")};
            border-radius: 0px;
        }}
        QFrame#OreDialogFooter {{
            background: {self.bar_bg};
            border: none;
            border-top: 1px solid {self._pick("#bdbdbd", "#0c0c0c")};
            border-radius: 0px;
        }}
        QFrame#CardFlat {{
            background: {self.card};
            border: 1px solid {self._pick("#9e9e9e", "#0e0e0e")};
            border-top: 1px solid {self._pick("#ffffff", "#3a3a3a")};
            border-radius: 0px;
        }}
        QFrame#Pill, QFrame#PillOnCard {{
            background: {self.card2};
            border: 1px solid {self.border};
            border-radius: 0px;
        }}
        QLabel#Title {{ font-size: 16px; font-weight: 700; letter-spacing: 0.2px; }}
        QLabel#Sub {{ color: {self.sub}; }}
        QLabel#Muted {{ color: {self.muted}; font-size: 11px; }}
        QLabel#Hero {{ font-size: 26px; font-weight: 700; }}
        QLabel#EditionHeader {{
            color: {self.fg};
            font-size: 11px;
            font-weight: 700;
            letter-spacing: 0.6px;
        }}
        QFrame#ProfileCard {{
            background: {self.card};
            border: 1px solid {self.border};
            border-radius: 0px;
        }}
        QFrame#ProfileCard[active="true"] {{ border: 1px solid {self.accent}; }}
        QFrame#InstanceRow {{
            background: {self.card};
            border: 1px solid {self.border};
            border-left: 3px solid {self.green};
            border-radius: 0px;
        }}
        QFrame#EmptyHint {{
            background: transparent;
            border: 1px dashed {self.card3};
            border-radius: 0px;
        }}
        QLabel#HintTitle {{ font-weight: 700; }}
        QLabel#ProfileName {{ font-size: 15px; font-weight: 700; }}
        QLabel#SectionTitle {{
            color: {self.sub}; font-size: 11px; font-weight: 700; letter-spacing: 0.6px;
        }}
        QLabel#Warn {{ color: {self.red}; padding: 0px 4px 4px 4px; }}
        QLabel#Badge {{
            color: {self.sub};
            background: {self.card2};
            border: 1px solid {self.border};
            border-radius: 0px;
            padding: 2px 8px;
            font-size: 11px;
            font-weight: 700;
        }}
        QLabel#Badge[tone="accent"] {{
            color: {self.accent}; background: {self.accent_dim}; border-color: {self.accent};
        }}
        QLabel#Badge[tone="live"] {{
            color: {self.green}; background: {self.green_dim}; border-color: {self.green};
        }}
        QPushButton#MoreBtn {{ padding: 6px 9px; }}
        QPushButton#DangerGhost {{
            background: {self.card2}; border: 1px solid {self.border}; color: {self.red}; font-weight: 600;
        }}
        QPushButton#DangerGhost:hover {{ background: {self.red}; border-color: {self.red}; color: white; }}
        QPushButton#DangerGhost:disabled {{ color: {self.muted}; background: {self.card2}; }}
        QLabel#Chip {{
            color: #f2f2f2;
            background: rgba(14, 14, 14, 215);
            border: 1px solid {self.accent};
            border-radius: 0px;
            padding: 3px 10px;
            font-size: 11px;
            font-weight: 700;
            letter-spacing: 0.5px;
        }}
        QPushButton {{
            border: 1px solid {self.border};
            border-radius: 0px;
            padding: 6px 14px;
            background: {self.card2};
            color: {self.fg};
            font-weight: 600;
        }}
        QPushButton:hover {{ background: {self.card3}; border-color: {self.sub}; }}
        QPushButton#Primary {{
            background: {self.accent};
            border: 1px solid #0a0a0a;
            border-bottom: 3px solid {self._pick("#1d4a11", "#1e4d12") if not self.beta else "#7a4b0b"};
            color: white;
            font-weight: 700;
        }}
        QPushButton#Primary:hover {{ background: {self.accent_hov}; }}
        QPushButton#Primary:disabled {{ background: {self.card3}; border-color: {self.border}; color: {self.muted}; }}
        QPushButton#Ghost:disabled, QPushButton#GhostSmall:disabled,
        QPushButton#DangerSmall:disabled {{ color: {self.muted}; }}
        QPushButton#Danger {{
            background: {self.red};
            border: 1px solid #0a0a0a;
            border-bottom: 3px solid #781b15;
            color: white;
            font-weight: 700;
        }}
        QPushButton#Danger:hover {{ background: {self.red_hov}; }}
        QPushButton#Ghost {{
            background: {self.card2};
            border: 1px solid {self.border};
            color: {self.fg};
            font-weight: 600;
        }}
        QPushButton#Ghost:hover {{ background: {self.card3}; border-color: {self.sub}; }}
        QPushButton#GhostSmall {{
            background: transparent;
            border: 1px solid transparent;
            color: {self.sub};
            font-size: 11px;
            font-weight: 600;
            padding: 4px 8px;
        }}
        QPushButton#GhostSmall:hover {{
            background: {self.card2};
            border: 1px solid {self.border};
            color: {self.fg};
        }}
        QPushButton#EditionRow {{ background: transparent; border: none; border-radius: 0px; padding: 0px; }}
        QPushButton#EditionRow:hover {{ background: {self.card2}; }}
        QPushButton#EditionRow:checked {{ background: {self.accent_dim}; }}
        QFrame#Page {{ background: transparent; border: none; }}
        QPushButton#FoldBtn {{
            background: transparent; border: none; color: {self.muted};
            padding: 0px; font-size: 16px; font-weight: 700;
        }}
        QPushButton#FoldBtn:hover {{ background: {self.card2}; color: {self.fg}; }}
        QPushButton#FoldBtn:disabled {{ color: {self.card3}; }}
        QPushButton#DangerSmall {{
            background: {self.card2}; border: 1px solid {self.border};
            color: {self.red}; font-size: 11px; padding: 4px 8px; border-radius: 0px;
        }}
        QPushButton#DangerSmall:hover {{ background: {self.red}; border-color: {self.red}; color: white; }}
        QPushButton#IconBtn {{
            background: {self.card2};
            border: 1px solid {self.border};
            border-radius: 0px;
            padding: 0px;
            font-size: 15px;
        }}
        QPushButton#IconBtn:hover {{ background: {self.card3}; }}
        QPushButton#ToolRow {{
            background: {self.card2};
            border: 1px solid {self.border};
            border-radius: 0px;
            padding: 10px 14px;
            text-align: left;
            font-size: 13px;
            font-weight: 600;
        }}
        QPushButton#ToolRow:hover {{ background: {self.card3}; border-color: {self.accent}; }}
        QPushButton#ToolRowDanger {{
            background: {self.card2};
            border: 1px solid {self.border};
            color: {self.red};
            border-radius: 0px;
            padding: 10px 14px;
            text-align: left;
            font-size: 13px;
            font-weight: 600;
        }}
        QPushButton#ToolRowDanger:hover {{ background: {self.red}; border-color: {self.red}; color: white; }}
        QFrame#Rail {{
            background: {self.rail_bg};
            border-right: 2px solid {self.rail_div};
        }}
        QLabel#PageTitle {{ font-size: 18px; font-weight: 700; }}
        QLabel#Brand {{ font-size: 14px; font-weight: 800; }}
        QFrame#Tile {{
            background: {self.card};
            border: 1px solid {self.border};
            border-radius: 0px;
        }}
        QFrame#Tile:hover {{ background: {self.card2}; border-color: {self.accent}; }}
        QPushButton#Toggle {{
            background: {self.card2};
            border: 1px solid {self.border};
            color: {self.sub};
            border-radius: 0px;
            padding: 4px 12px;
            font-weight: 700;
        }}
        QPushButton#Toggle:hover {{ background: {self.card3}; color: {self.fg}; }}
        QPushButton#Toggle:checked {{
            background: {self.accent};
            border: 1px solid #0a0a0a;
            color: white;
        }}
        QLineEdit, QPlainTextEdit {{
            background: {self.card2};
            border: 1px solid {self.border};
            border-radius: 0px;
            padding: 6px 10px;
            selection-background-color: {self.accent};
        }}
        QLineEdit:focus {{ border: 1px solid {self.accent}; }}
        QComboBox, QSpinBox {{
            background: {self.card2};
            color: {self.fg};
            border: 1px solid {self.border};
            border-radius: 0px;
            padding: 5px 30px 5px 12px;
            min-height: 20px;
        }}
        QSpinBox {{ padding-right: 22px; }}
        QComboBox:hover, QSpinBox:hover {{
            background: {self.card3};
            border: 1px solid {self.sub};
        }}
        QComboBox:focus, QSpinBox:focus, QComboBox:on {{
            border: 1px solid {self.accent};
        }}
        QComboBox:disabled, QSpinBox:disabled {{ color: {self.muted}; }}
        QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: center right;
            width: 26px;
            border: none;
            background: transparent;
        }}
        QComboBox::down-arrow {{
            image: url("{_chevron(self.sub)}");
            width: 12px; height: 12px;
        }}
        QComboBox::down-arrow:on {{ image: url("{_chevron(self.accent, up=True)}"); }}
        QSpinBox::up-button, QSpinBox::down-button {{
            subcontrol-origin: border;
            width: 20px;
            border: none;
            background: transparent;
        }}
        QSpinBox::up-button {{ subcontrol-position: top right; }}
        QSpinBox::down-button {{ subcontrol-position: bottom right; }}
        QSpinBox::up-arrow {{
            image: url("{_chevron(self.sub, up=True)}"); width: 9px; height: 9px;
        }}
        QSpinBox::down-arrow {{
            image: url("{_chevron(self.sub)}"); width: 9px; height: 9px;
        }}
        QComboBox QAbstractItemView {{
            padding: 4px;
            border-radius: 0px;
        }}
        QComboBox QAbstractItemView::item {{
            min-height: 26px;
            padding: 2px 10px;
            border-radius: 0px;
        }}
        QComboBox QAbstractItemView::item:selected,
        QComboBox QAbstractItemView::item:hover {{
            background: {self.accent_dim};
            color: {self.accent};
        }}
        QListWidget {{
            background: {self.card};
            border: 1px solid {self.border};
            border-radius: 0px;
            outline: none;
        }}
        QListWidget::item {{
            padding: 7px 10px;
            border-radius: 0px;
        }}
        QListWidget::item:selected {{
            background: {self.accent_dim};
            color: {self._pick(self.fg, "#ffffff")};
            border-left: 3px solid {self.accent};
        }}
        QListWidget::item:hover {{ background: {self.card3}; }}
        /* A combo box's list, a context menu and a tooltip are windows of
           their own. Under the transparent QWidget rule they paint no
           background, so the desktop's palette shows behind the theme's
           text: dark under dark text once the light theme is on (#332). */
        QComboBox QAbstractItemView, QMenu {{
            background: {self.card};
            color: {self.fg};
            border: 1px solid {self.border};
            outline: none;
            selection-background-color: {self.accent_dim};
            selection-color: {self.accent};
        }}
        QMenu::item {{ padding: 6px 18px; background: transparent; }}
        QMenu::item:selected {{ background: {self.accent_dim}; color: {self.accent}; }}
        QMenu::item:disabled {{ color: {self.muted}; }}
        QToolTip {{
            background: {self.card};
            color: {self.fg};
            border: 1px solid {self.border};
            padding: 4px 7px;
        }}
        QProgressBar {{
            background: {self.card2};
            border: 1px solid {self.border};
            border-radius: 0px;
            height: 6px;
            text-align: center;
            color: transparent;
        }}
        QProgressBar::chunk {{ background: {self.accent}; border-radius: 0px; }}
        QTabWidget::pane {{
            border: none;
            border-top: 1px solid {self.border};
            background: transparent;
            top: 0px;
        }}
        QTabBar {{ background: transparent; }}
        QTabBar::tab {{
            background: transparent;
            color: {self.sub};
            padding: 8px 18px;
            border: none;
            border-bottom: 3px solid transparent;
            margin: 0px 4px 0px 0px;
            font-weight: 700;
        }}
        QTabBar::tab:hover {{ color: {self.fg}; background: {self.card2}; }}
        QTabBar::tab:selected {{ color: {self.fg}; border-bottom: 3px solid {self.accent}; }}
        QScrollArea, QScrollArea > QWidget > QWidget {{ border: none; background: transparent; }}
        QScrollBar:vertical {{ width: 10px; background: transparent; }}
        QScrollBar::handle:vertical {{
            background: {self.card3}; border-radius: 0px; min-height: 24px;
        }}
        QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
        QTextBrowser {{
            background: {self.card};
            border: 1px solid {self.border};
            border-radius: 0px;
            padding: 8px;
        }}
        QCheckBox {{ color: {self.sub}; spacing: 8px; }}
        QCheckBox::indicator {{
            width: 15px; height: 15px;
            border: 1px solid {self.border};
            border-radius: 0px;
            background: {self.card2};
        }}
        QCheckBox::indicator:checked {{
            background: {self.accent};
            border-color: {self.accent};
        }}
        #ActivityLog {{
            background: {self.bar_bg};
            border-top: 1px solid {self.border};
        }}
        #ActivityLog QTextEdit {{
            background: {self.console_bg};
            color: {self.console_fg};
            border: 1px solid {self.border};
            font-family: monospace;
            border-radius: 0px;
        }}
        #Popup {{
            background: {self.card};
            border: 2px solid {self.border};
            border-radius: 0px;
        }}
        """


# ======================================================================
# Background workers
# ======================================================================

#: Workers whose window went away before they had finished. A QThread whose
#: last reference is dropped while it is still running is destroyed by the
#: C++ side mid-run, and Qt aborts the process on that -- so closing the
#: launcher during the Settings > Versions disk scan, a changelog fetch or
#: the update check took the exit down with it. The reference moves here
#: instead of dying with the window. Waiting would be the other answer and
#: is the wrong one: two of those three are network reads, and the close
#: would freeze on them.
_ORPHAN_WORKERS: list = []


def _park_worker(worker) -> None:
    """Keep `worker` alive past the window that started it."""
    if worker in _ORPHAN_WORKERS:
        return
    _ORPHAN_WORKERS.append(worker)
    worker.finished.connect(lambda: _release_worker(worker))
    # finished() may already have fired between the caller's isRunning()
    # check and this connect, in which case nothing would drop it again.
    if not worker.isRunning():
        _release_worker(worker)


def _release_worker(worker) -> None:
    try:
        _ORPHAN_WORKERS.remove(worker)
    except ValueError:
        pass


class Worker(QThread):
    """Run an arbitrary callable off the UI thread."""
    done = Signal(object)
    failed = Signal(str)
    # Byte counts, so qint64 rather than int: a Qt `int` is the C++ one, and
    # PySide6 wraps anything past 2 GiB into it with nothing but a
    # RuntimeWarning. See MainWindow.set_progress for what that cost (#216).
    progress = Signal("qint64", "qint64")

    def __init__(self, fn: Callable, *args, **kwargs):
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    def _takes_progress(self):
        """Whether the callable accepts a `progress` keyword.

        Read from the signature, not from __code__.co_varnames: co_varnames
        lists local variables as well as parameters, so a callee that merely
        assigns to a name called `progress` would be handed a keyword it
        cannot take -- and the resulting TypeError arrives through failed(),
        where it reads as a real failure of the work itself. Builtins and
        functools.partial have no __code__ at all.
        """
        try:
            parameters = inspect.signature(self._fn).parameters
        except (TypeError, ValueError):
            return False
        if "progress" in parameters:
            return True
        return any(p.kind is inspect.Parameter.VAR_KEYWORD
                   for p in parameters.values())

    def run(self):
        try:
            kwargs = dict(self._kwargs)
            if self._takes_progress():
                kwargs["progress"] = self._emit_progress
            self.done.emit(self._fn(*self._args, **kwargs))
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI
            self.failed.emit(str(exc) or type(exc).__name__)

    def _emit_progress(self, got, total):
        self.progress.emit(got, total)


class LogBridge(QObject):
    """Marshals ``log._LOG_SINK`` calls (any thread) onto the UI thread."""
    line = Signal(str)


class AuthBridge(QObject):
    """Marshals ``NativeAuth`` callbacks (raw worker thread) onto the UI
    thread.

    ``NativeAuth.start()`` is kicked off on a plain ``threading.Thread``, not
    a ``QThread``, so it has no Qt event loop of its own. Handing its
    ``on_auth``/``on_online`` callbacks straight to ``QTimer.singleShot``
    from that thread creates a timer with affinity to a thread that never
    pumps events -- the callback is queued and then simply never fires, so
    the "Sign In" dialog never appears and the account never goes green.
    A ``QObject`` created on the UI thread queues its signals onto that
    thread automatically, from any emitting thread, which is what actually
    gets the callback to run.
    """
    auth = Signal(str, str)
    online = Signal()
    refreshed = Signal()
    refused = Signal()
    window = Signal()
    failed = Signal()


# ======================================================================
# Small reusable widgets
# ======================================================================

def btn(text, cmd=None, kind="ghost", w=None, h=32, tip=None, parent=None) -> QPushButton:
    b = QPushButton(text, parent)
    b.setObjectName({
        "play": "Play", "primary": "Primary", "danger": "Danger",
        "ghost": "Ghost", "flat": "Ghost", "icon": "IconBtn",
        "ghost-small": "GhostSmall", "danger-small": "DangerSmall",
        "toolrow": "ToolRow", "toolrow-danger": "ToolRowDanger",
    }.get(kind, "Ghost"))
    if cmd:
        b.clicked.connect(cmd)
    if w:
        b.setFixedWidth(w)
    b.setFixedHeight(h)
    b.setCursor(Qt.PointingHandCursor)
    if tip:
        b.setToolTip(tip)
    return b


class ChoiceCard(QFrame):
    """One answer of a choice dialog: a title over a line of help, picked
    by a click, Space or Enter. Shown lit when it is the current pick."""

    picked = Signal()

    def __init__(self, title, help_text, badge=None, parent=None):
        super().__init__(parent)
        self.setObjectName("ChoiceCard")
        self.setProperty("checked", False)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 14)
        v.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = QLabel(title)
        self.title.setObjectName("ChoiceTitle")
        head.addWidget(self.title)
        if badge:
            tag = QLabel(badge)
            tag.setObjectName("ChoiceBadge")
            head.addWidget(tag)
        head.addStretch(1)
        v.addLayout(head)
        self.help = QLabel(help_text)
        self.help.setObjectName("Sub")
        self.help.setWordWrap(True)
        v.addWidget(self.help)
        for label in self.findChildren(QLabel):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)

    def setChecked(self, on):
        self.setProperty("checked", bool(on))
        self.style().unpolish(self)
        self.style().polish(self)

    def isChecked(self):
        return bool(self.property("checked"))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(
                event.position().toPoint()):
            self.picked.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.picked.emit()
            return
        super().keyPressEvent(event)


class NetworkChoiceDialog(QDialog):
    """First run: what the launcher contacts and how updates are checked.

    Nothing is fetched while it is open. ``chosen`` carries the mode the
    player confirmed; closing it without one only emits ``rejected``.
    """

    chosen = Signal(str)
    ORDER = ("auto", "ask", "off")

    def __init__(self, parent, theme):
        super().__init__(parent)
        self.setObjectName("Root")
        self.setModal(True)
        self.setFixedWidth(560)
        self.mode = "auto"

        _frame, _tb, outer = wrap_ore_dialog(
            self, f"{PRETTY}: updates", theme
        )
        self.setStyleSheet(theme.qss() + f"""
            QFrame#ChoiceCard {{
                background: {theme.card};
                border: 1px solid {theme.border};
                border-radius: 0px;
            }}
            QFrame#ChoiceCard:hover {{ background: {theme.card2}; }}
            QFrame#ChoiceCard:focus {{ border: 1px solid {theme.sub}; }}
            QFrame#ChoiceCard[checked="true"] {{
                background: {theme.accent_dim};
                border: 2px solid {theme.accent};
            }}
            QLabel#ChoiceTitle {{ font-size: 14px; font-weight: 700; }}
            QLabel#ChoiceBadge {{
                background: {theme.accent}; color: white;
                font-size: 10px; font-weight: 700;
                padding: 2px 8px; border-radius: 0px;
            }}
            QLabel#Privacy {{
                background: {theme.card2}; border-radius: 0px;
                padding: 10px 12px; color: {theme.sub};
            }}
        """)

        title = QLabel(f"How should {PRETTY} go online?")
        title.setObjectName("Title")
        title.setStyleSheet("font-size: 19px;")
        title.setWordWrap(True)
        outer.addWidget(title)

        fetched = ("So far only the Qt interface was downloaded (from "
                   "files.pythonhosted.org)."
                   if os.environ.get("BOL_BOOTSTRAP_FETCHED")
                   else "Nothing has been contacted yet.")
        intro = QLabel(
            f"{fetched} The launcher can check GitHub for its own updates "
            "and for a small signed data file of fixes (new Minecraft "
            "builds, incident notices). Installing Minecraft and signing in "
            "reach Microsoft and GitHub only when you use them.")
        intro.setObjectName("Sub")
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.PlainText)
        outer.addWidget(intro)
        outer.addSpacing(4)

        self.cards = {}
        # Wrapped labels in a fixed-width dialog get no height-for-width
        # pass: give each help line the height its known width needs.
        help_width = 560 - 2 * 26 - 2 * 16 - 4
        for key in self.ORDER:
            card = ChoiceCard(netpolicy.MODE_LABELS[key],
                              netpolicy.MODE_HELP[key],
                              badge="Recommended" if key == "auto" else None)
            card.help.setMinimumHeight(card.help.heightForWidth(help_width))
            card.picked.connect(lambda k=key: self._pick(k))
            self.cards[key] = card
            outer.addWidget(card)
        self._pick("auto")

        privacy = QLabel(netpolicy.NO_TELEMETRY)
        privacy.setObjectName("Privacy")
        privacy.setWordWrap(True)
        outer.addSpacing(2)
        outer.addWidget(privacy)

        self.disclosure = QLabel(netpolicy.disclosure_html())
        self.disclosure.setObjectName("Sub")
        self.disclosure.setWordWrap(True)
        self.disclosure.setTextFormat(Qt.RichText)
        self.disclosure.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.disclosure_box = QScrollArea()
        self.disclosure_box.setWidgetResizable(True)
        self.disclosure_box.setFrameShape(QFrame.NoFrame)
        self.disclosure_box.setWidget(self.disclosure)
        self.disclosure_box.setFixedHeight(200)
        self.disclosure_box.hide()
        outer.addWidget(self.disclosure_box)

        outer.addSpacing(6)
        foot = QHBoxLayout()
        self.details_btn = btn("What is contacted…", self._toggle_details,
                               kind="flat", h=36)
        foot.addWidget(self.details_btn)
        foot.addStretch(1)
        self.continue_btn = btn("Continue", self._confirm, kind="primary",
                                w=130, h=36)
        self.continue_btn.setDefault(True)
        foot.addWidget(self.continue_btn)
        outer.addLayout(foot)

    def _pick(self, mode):
        self.mode = mode
        for key, card in self.cards.items():
            card.setChecked(key == mode)

    def _toggle_details(self):
        showing = not self.disclosure_box.isVisible()
        self.disclosure_box.setVisible(showing)
        self.details_btn.setText("Hide the list" if showing
                                 else "What is contacted…")
        self._fit()

    def _fit(self):
        layout = self.layout()
        layout.activate()
        self.setFixedHeight(layout.totalHeightForWidth(self.width()))

    def showEvent(self, event):
        super().showEvent(event)
        self._fit()

    def _confirm(self):
        mode = self.mode
        self.accept()
        self.chosen.emit(mode)


class SettingComboBox(QComboBox):
    """A drop-down that a wheel turn on the way past leaves alone (#363).

    The Settings tabs scroll, and Qt hands a wheel turn to whichever combo
    box is under the pointer, focused or not, as a new choice. The graphics
    card choice is saved on every change, so scrolling the Advanced tab could
    move the game onto the processor's iGPU without anyone seeing it happen,
    and the next PLAY crawled. Unfocused, the turn goes to the page, which is
    what the player meant; clicked or tabbed into, the wheel works as before.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class SettingSpinBox(QSpinBox):
    """A number field that a wheel turn on the way past leaves alone, as
    :class:`SettingComboBox`."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


def pick_paths(parent, title, name_filter, on_chosen, multiple=True,
               folder=False, start=""):
    """Ask for files (or a folder) without blocking the launcher.

    QFileDialog's static functions run an application-modal loop: when the
    dialog never reaches the screen -- placed off-screen or behind the
    window by the compositor, as reported on KDE Plasma (#368) -- every
    window stays blocked and the launcher looks frozen until it is killed.
    This one is modeless: the launcher keeps working, and asking again
    brings the same dialog back instead of opening a second one.
    ``on_chosen`` gets a list of paths, never an empty one.
    """
    dialog = getattr(parent, "_bol_path_picker", None)
    if dialog is not None and _alive(dialog) and dialog.isVisible():
        dialog.showNormal()
        dialog.raise_()
        dialog.activateWindow()
        return dialog
    dialog = QFileDialog(parent, title, start or str(Path.home()),
                         name_filter)
    if folder:
        dialog.setFileMode(QFileDialog.FileMode.Directory)
        dialog.setOption(QFileDialog.Option.ShowDirsOnly, True)
    else:
        dialog.setFileMode(QFileDialog.FileMode.ExistingFiles if multiple
                           else QFileDialog.FileMode.ExistingFile)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowModality(Qt.WindowModality.NonModal)

    def chosen(paths):
        paths = [p for p in paths if p]
        if paths:
            on_chosen(paths)

    dialog.filesSelected.connect(chosen)
    parent._bol_path_picker = dialog
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


# Where ForceCloseOreUI and other client DLLs keep their settings (#399).
DLL_SETTINGS_TIP = (
    "Open the folder client DLLs keep their settings in, made if needed: "
    "%APPDATA%\\Minecraft Bedrock\\mods in the game's Wine prefix. "
    "ForceCloseOreUI writes ForceCloseOreUI\\config.json there the first "
    "time it runs; set a screen to true to keep its new look, then restart "
    "the game.")


def tool_row(text, cmd, tip=None, danger=False) -> QPushButton:
    """A full-width, left-aligned action row for Settings ▸ Tools."""
    return btn(text, cmd, kind="toolrow-danger" if danger else "toolrow", h=44, tip=tip)


def card_section(parent_layout, title, desc=None) -> QVBoxLayout:
    """A titled settings card, mirroring ``_settings_card`` from the Tk GUI."""
    card = QFrame()
    card.setObjectName("CardFlat")
    v = QVBoxLayout(card)
    v.setContentsMargins(16, 14, 16, 14)
    v.setSpacing(6)
    head = QLabel(title)
    head.setObjectName("Title")
    head.setStyleSheet("font-size:13px;")
    v.addWidget(head)
    if desc:
        d = QLabel(desc)
        d.setObjectName("Sub")
        d.setWordWrap(True)
        d.setStyleSheet("font-size:11px;")
        v.addWidget(d)
    body = QVBoxLayout()
    body.setSpacing(8)
    v.addLayout(body)
    parent_layout.addWidget(card)
    return body


class ToggleSwitch(QAbstractButton):
    """A blocky Ore-UI square toggle switch."""

    def __init__(self, theme: "Theme", parent=None):
        super().__init__(parent)
        self._theme = theme
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(44, 22)

    def set_theme(self, theme: "Theme"):
        self._theme = theme
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        rect = self.rect().adjusted(0, 0, -1, -1)
        on = self.isChecked()
        track = QColor(self._theme.accent if on else self._theme.card3)
        p.fillRect(rect, track)
        p.setPen(QColor("#0a0a0a"))
        p.drawRect(rect)
        knob_w = 18
        knob_h = rect.height() - 4
        x = rect.right() - knob_w - 2 if on else rect.left() + 2
        y = rect.top() + 2
        p.fillRect(x, y, knob_w, knob_h, QColor("#e6e6e6"))
        p.fillRect(x, y, knob_w, 2, QColor("#ffffff"))
        p.fillRect(x, y + knob_h - 2, knob_w, 2, QColor("#a0a0a0"))


class SwitchRow(QWidget):
    """A labelled toggle row used everywhere in Settings."""
    toggled = Signal(bool)

    def __init__(self, text, checked=False, tip=None, theme: Optional["Theme"] = None):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        label = QLabel(text)
        self.label = label
        lay.addWidget(label)
        lay.addStretch(1)
        self.switch = ToggleSwitch(theme or Theme())
        self.switch.setChecked(checked)
        self.switch.toggled.connect(self.toggled)
        lay.addWidget(self.switch)
        if tip:
            self.setToolTip(tip)
            label.setToolTip(tip)
            self.switch.setToolTip(tip)

    def isChecked(self):
        return self.switch.isChecked()


class _ChipLabel(QLabel):
    """A chip that is not drawn while it has nothing to say."""

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(str(text).strip()))


class Popup(QFrame):
    """A borderless floating panel positioned relative to an anchor widget."""

    def __init__(self, parent, width=260, height=300):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("Popup")
        self.setFixedSize(width, height)
        self.setAttribute(Qt.WA_TranslucentBackground, False)

    def _clamp_to_screen(self, anchor: QWidget, pos: QPoint) -> QPoint:
        screen = anchor.screen().availableGeometry() if anchor.screen() else None
        if screen is not None:
            x = max(screen.left() + 4, min(pos.x(), screen.right() - self.width() - 4))
            y = max(screen.top() + 4, min(pos.y(), screen.bottom() - self.height() - 4))
            return QPoint(x, y)
        return pos

    def show_below(self, anchor: QWidget, gap=0):
        pos = anchor.mapToGlobal(QPoint(0, anchor.height() + gap))
        self.move(self._clamp_to_screen(anchor, pos))
        self.show()

    def show_beside(self, anchor: QWidget, gap=8):
        """To the right of ``anchor``, bottom edges level, kept on screen:
        how a menu opens from the foot of the navigation rail."""
        self.adjustSize()
        top_left = anchor.mapToGlobal(QPoint(anchor.width() + gap,
                                             anchor.height() - self.height()))
        self.move(self._clamp_to_screen(anchor, top_left))
        self.show()

    def show_above(self, anchor: QWidget, gap=0):
        pos = anchor.mapToGlobal(QPoint(0, -self.height() - gap))
        self.move(self._clamp_to_screen(anchor, pos))
        self.show()


# ======================================================================
# Edition picker
# ======================================================================

def rounded_pixmap(source, size, radius=None):
    """``source`` scaled to fill a ``size`` square with rounded corners."""
    ratio = 2
    out = QPixmap(size * ratio, size * ratio)
    out.setDevicePixelRatio(ratio)
    out.fill(Qt.transparent)
    scaled = source.scaled(size * ratio, size * ratio,
                           Qt.KeepAspectRatioByExpanding,
                           Qt.SmoothTransformation)
    scaled.setDevicePixelRatio(ratio)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    path = QPainterPath()
    r = size * 0.22 if radius is None else radius
    path.addRoundedRect(0, 0, size, size, r, r)
    painter.setClipPath(path)
    painter.drawPixmap(QRect(0, 0, size, size), scaled)
    painter.end()
    return out


def edition_pixmap(logo, size, theme):
    """An edition's Store logo, rounded; until it is known, a quiet tile
    with a controller drawn on it."""
    if logo is not None and not logo.isNull():
        return rounded_pixmap(logo, size)
    ratio = 2
    out = QPixmap(size * ratio, size * ratio)
    out.setDevicePixelRatio(ratio)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(theme.card3))
    painter.drawRoundedRect(0, 0, size, size, size * 0.22, size * 0.22)
    glyph = icons.pixmap("game", theme.sub, int(size * 0.62))
    offset = (size - int(size * 0.62)) / 2
    painter.drawPixmap(QPointF(offset, offset), glyph)
    painter.end()
    return out


def edition_caption(entry):
    """The second line of an edition in the menu."""
    if entry.get("id") == "release":
        return "Minecraft Bedrock"
    if entry.get("id") == "preview":
        return "Minecraft Bedrock, beta builds"
    return entry.get("name") or ""


class EditionMenu(Popup):
    """The editions, one row each with its badge; opens from the dock."""

    def __init__(self, parent, editions, logo_for):
        super().__init__(parent, width=270, height=12 + 52 * len(editions))
        self._logo_for = logo_for
        self.badges = {}
        self.setObjectName("Popup")
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for entry in editions:
            b = QPushButton()
            b.setObjectName("EditionRow")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(48)
            b.setToolTip(entry["name"])
            # The row draws its own labels; this is its name for screen
            # readers (and for anything else asking what the row is).
            b.setAccessibleName(entry.get("short") or entry["name"])
            row = QHBoxLayout(b)
            row.setContentsMargins(10, 4, 10, 4)
            row.setSpacing(10)
            badge = QLabel()
            badge.setPixmap(logo_for(entry["id"], 32))
            badge.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.badges[entry["id"]] = badge
            row.addWidget(badge)
            words = QVBoxLayout()
            words.setSpacing(0)
            name = QLabel(entry.get("short") or entry["name"])
            name.setStyleSheet("font-weight:700;")
            name.setAttribute(Qt.WA_TransparentForMouseEvents)
            words.addWidget(name)
            caption = QLabel(edition_caption(entry))
            caption.setObjectName("Muted")
            caption.setAttribute(Qt.WA_TransparentForMouseEvents)
            words.addWidget(caption)
            row.addLayout(words, 1)
            self.group.addButton(b)
            self.buttons[entry["id"]] = b
            v.addWidget(b)

    def repaint_logos(self):
        for edition_id, badge in self.badges.items():
            badge.setPixmap(self._logo_for(edition_id, 32))


# ======================================================================
# Version picker
# ======================================================================

class _VersionRowDelegate(QStyledItemDelegate):
    """Official Minecraft Launcher-style 2-line installation row (no box-in-box).

    Draws a crisp 28x28 software-rendered pixel block icon on the left,
    bold title + muted version subtitle on the right, and a sharp Ore-UI
    focus/selection border on the active row.
    """
    ROLE = Qt.UserRole + 1          # bool: installed on disk (compat alias)
    ROLE_TITLE = Qt.UserRole + 2    # str: "Latest release" / "Bedrock 26.65"
    ROLE_SUBTITLE = Qt.UserRole + 3 # str: "26.65"
    ROLE_PREVIEW = Qt.UserRole + 4  # bool: preview edition

    ROW_H = 54

    def sizeHint(self, _option, _index):
        return QSize(0, self.ROW_H)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing, False)
        rect = option.rect
        theme = getattr(self.parent().window().parent(), "theme", None)
        dark = getattr(theme, "dark", True)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)

        if selected:
            bg = QColor("#454545" if dark else "#d4d4d4")
        elif hovered:
            bg = QColor("#323232" if dark else "#e5e5e5")
        else:
            bg = QColor("#222222" if dark else "#f2f2f2")
        painter.fillRect(rect, bg)

        if selected:
            accent = QColor(getattr(theme, "accent", "#3c8527"))
            painter.setPen(accent)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect.adjusted(1, 1, -2, -2))
            painter.drawRect(rect.adjusted(2, 2, -3, -3))

        is_preview = bool(index.data(self.ROLE_PREVIEW))
        pm = make_block_pixmap(28, preview=is_preview)
        ix = rect.left() + 14
        iy = rect.top() + (rect.height() - 28) // 2
        painter.drawPixmap(ix, iy, pm)

        tx = ix + 40
        installed = bool(index.data(self.ROLE))
        right_pad = 12 if installed else 92
        tw = max(40, rect.right() - tx - right_pad)

        title = str(index.data(self.ROLE_TITLE) or index.data(Qt.DisplayRole) or "")
        subtitle = str(index.data(self.ROLE_SUBTITLE) or "")

        f_title = painter.font()
        f_title.setBold(True)
        f_title.setPointSizeF(10.0)
        painter.setFont(f_title)
        painter.setPen(QColor("#ffffff" if dark else "#1a1a1a"))
        painter.drawText(QRect(tx, rect.top() + 8, tw, 20),
                         Qt.AlignLeft | Qt.AlignVCenter, title)

        f_sub = painter.font()
        f_sub.setBold(False)
        f_sub.setPointSizeF(8.5)
        painter.setFont(f_sub)
        painter.setPen(QColor(getattr(theme, "sub", "#a0a0a0")))
        painter.drawText(QRect(tx, rect.top() + 28, tw, 18),
                         Qt.AlignLeft | Qt.AlignVCenter, subtitle)

        if not installed:
            f_tag = painter.font()
            f_tag.setBold(False)
            f_tag.setPointSizeF(8.0)
            painter.setFont(f_tag)
            painter.setPen(QColor(getattr(theme, "muted", "#888888")))
            painter.drawText(rect.adjusted(0, 0, -12, 0),
                             Qt.AlignRight | Qt.AlignVCenter, "Not installed")

        painter.restore()


# Backwards-compatible alias referenced by tests/tools
_InstalledMark = _VersionRowDelegate


class VersionPicker(Popup):
    """Official Minecraft Launcher-style installed-versions dropdown (no box-in-box)."""

    picked = Signal(str)
    refresh_requested = Signal()
    new_install_requested = Signal()

    def __init__(self, parent):
        super().__init__(parent, width=280, height=220)
        self.setStyleSheet(
            "#Popup { background: #222222; border: 1px solid #484848; border-radius: 0px; }"
        )
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # Compatibility stubs (hidden; new versions & index refresh live in Installations)
        self.search = QLineEdit(self)
        self.search.hide()
        self.refresh_btn = QPushButton(self)
        self.refresh_btn.hide()

        self.list = QListWidget()
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setStyleSheet(
            "QListWidget { border: none; background: transparent; padding: 0px; margin: 0px; outline: none; }"
            "QListWidget::item { padding: 0px; border: none; }"
        )
        self.list.setItemDelegate(_VersionRowDelegate(self.list))
        self.list.itemClicked.connect(lambda it: self.picked.emit(it.text()))
        v.addWidget(self.list, 1)

        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet("background: #383838;")
        v.addWidget(div)

        self.new_install_btn = QPushButton("＋  New installation…")
        self.new_install_btn.setCursor(Qt.PointingHandCursor)
        self.new_install_btn.setFixedHeight(40)
        self.new_install_btn.setStyleSheet(
            "QPushButton { background: #1d1d1d; color: #d8d8d8; border: none;"
            " text-align: left; padding: 0px 14px; font-weight: 600; font-size: 12px; }"
            "QPushButton:hover { background: #2e2e2e; color: #ffffff; }"
            "QPushButton:pressed { background: #252525; }"
        )
        self.new_install_btn.clicked.connect(self._on_new_install)
        v.addWidget(self.new_install_btn)

    def _on_new_install(self):
        self.close()
        self.new_install_requested.emit()

    def set_labels(self, labels, current, installed=(), latest_label=None):
        """Populate installed builds in official Minecraft Launcher 2-line format."""
        installed = set(installed)
        self.list.clear()
        for idx, lab in enumerate(labels):
            it = QListWidgetItem(lab)
            is_preview = "BETA" in lab or "Preview" in lab
            ver_num = lab.split("  ")[0].strip()
            is_latest = (lab == latest_label) if latest_label is not None else (idx == 0)
            if is_latest:
                title = "Latest preview" if is_preview else "Latest release"
            else:
                title = f"Preview {ver_num}" if is_preview else f"Bedrock {ver_num}"
            it.setData(_VersionRowDelegate.ROLE, lab in installed)
            it.setData(_VersionRowDelegate.ROLE_TITLE, title)
            it.setData(_VersionRowDelegate.ROLE_SUBTITLE, ver_num)
            it.setData(_VersionRowDelegate.ROLE_PREVIEW, is_preview)
            if lab in installed:
                it.setToolTip("Installed locally — PLAY launches immediately.")
            else:
                it.setToolTip("Not installed yet — click PLAY or open Installations to download.")
            self.list.addItem(it)
            if lab == current:
                self.list.setCurrentItem(it)

        visible_rows = max(1, min(6, len(labels)))
        self.setFixedHeight(visible_rows * _VersionRowDelegate.ROW_H + 43)

    def showEvent(self, e):
        super().showEvent(e)
        self.list.setFocus(Qt.PopupFocusReason)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            current = self.list.currentItem()
            if current is not None and not current.isHidden():
                self.picked.emit(current.text())
                return
            for i in range(self.list.count()):
                it = self.list.item(i)
                if not it.isHidden():
                    self.picked.emit(it.text())
                    return
        elif e.key() == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(e)


class ProfileMenu(Popup):
    switch = Signal(object)   # profile path or None for default
    new_window = Signal(object)
    create_profile = Signal()
    manage = Signal()

    def __init__(self, parent):
        super().__init__(parent, width=260, height=260)
        self._v = QVBoxLayout(self)
        self._v.setContentsMargins(6, 6, 6, 6)
        self._v.setSpacing(2)

    def rebuild(self, profiles, active_path):
        # setParent(None) as well as deleteLater(): deleteLater only schedules
        # the destruction, so until the event loop next turns, the old rows are
        # still children of this popup -- connected to the same signals, and
        # findable. rebuild() runs immediately before show(), so detaching now
        # is what makes the menu on screen the menu that was just built.
        while self._v.count():
            item = self._v.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

        theme = getattr(self.parent(), "theme", None)
        accent = getattr(theme, "accent", "#3c8527")
        border = getattr(theme, "border", "#141414")

        def add_row(name, path, active):
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            b = btn(name, lambda: self.switch.emit(path), kind="ghost", h=30)
            b.setStyleSheet("text-align:left;" + (f"font-weight:700;color:{accent};" if active else ""))
            h.addWidget(b, 1)
            wb = btn("New window", lambda: self.new_window.emit(path),
                     kind="ghost", h=30,
                     tip=f"Open {name} in a new window")
            wb.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
            h.addWidget(wb)
            self._v.addWidget(row)

        add_row("Default", None, active_path is None)
        for p in profiles:
            path = p.get("path")
            is_active = active_path is not None and str(Path(active_path).resolve()) == str(Path(path).resolve())
            add_row(p.get("name", ""), path, is_active)

        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet(f"background:{border};")
        self._v.addWidget(div)
        self._v.addWidget(btn("+ New Profile…", lambda: self.create_profile.emit(), kind="ghost", h=30))
        self._v.addWidget(btn("Manage Profiles…", lambda: self.manage.emit(), kind="ghost", h=30))
        self._v.addStretch(1)



# ======================================================================
# Accounts menu
# ======================================================================

STORE_LINK_EXPLAINER = (
    "The Microsoft Store hands the game to the account that owns it, over a "
    "device-bound session the in-game sign-in cannot stand in for. So the "
    "launcher asks twice, once for each job. Use the same Microsoft account "
    "for both."
)

OFFLINE_PLAY_EXPLAINER = (
    "Minecraft will start, but in offline mode: no Realms, no servers, no "
    "friends, no Marketplace, and none of the skin packs your account owns, "
    "free ones included. Signing in for online play is a separate step from "
    "the sign-in that downloaded the game — the launcher never does it on "
    "its own, because playing offline is a legitimate thing to want."
)

# The same warning for a player this version signed out (#386): they were
# signed in the day before, so the warning has to say why they no longer
# are, or the skin packs gone from the Dressing Room read as lost (#396).
UPDATE_SIGNED_OUT_EXPLAINER = (
    "Xbox Live now signs in another way, so the Microsoft account an earlier "
    "version of the launcher linked has to sign in once more. Nothing it "
    "owns is lost: until it signs in, Minecraft starts in offline mode, "
    "with no Realms, no servers, no friends, no Marketplace, and none of the "
    "skin packs your account owns, free ones included."
)

# Set once the update's sign-out has been told: that warning shows even to a
# player who turned the offline one off, but only the one time.
UPDATE_SIGNOUT_TOLD = "update_signout_told"


class AccountRow(QWidget):
    """One account row inside AccountsMenu: 2-column layout so hiding/showing
    the action button never shifts text rhythm."""
    acted = Signal()

    def __init__(self, title, purpose, parent=None):
        super().__init__(parent)
        root = QHBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(12)

        meta = QVBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(3)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        self.dot = QFrame()
        self.dot.setFixedSize(8, 8)
        self.dot.setStyleSheet("background: #888888; border: none;")
        head.addWidget(self.dot, 0, Qt.AlignVCenter)
        name = QLabel(title)
        name.setStyleSheet("font-weight: 700; font-size: 13px;")
        head.addWidget(name)
        head.addStretch(1)
        meta.addLayout(head)

        self.status = QLabel("")
        self.status.setStyleSheet("font-size: 12px; font-weight: 600; padding-left: 16px;")
        meta.addWidget(self.status)

        why = QLabel(purpose)
        why.setObjectName("Muted")
        why.setWordWrap(True)
        why.setStyleSheet("font-size: 11px; padding-left: 16px;")
        meta.addWidget(why)
        root.addLayout(meta, 1)

        self.button = btn("Sign in", self.acted.emit, kind="ghost", w=88, h=30)
        root.addWidget(self.button, 0, Qt.AlignVCenter)

    def show_state(self, dot_color, status, action, danger=False):
        self.dot.setStyleSheet(f"background: {dot_color}; border: none;")
        self.status.setText(status)
        self.status.setStyleSheet(
            f"color: {dot_color}; font-size: 12px; font-weight: 600; padding-left: 16px;"
        )
        if action:
            self.button.setText(action)
            if danger:
                self.button.setObjectName("DangerSmall")
                self.button.setStyleSheet(f"background: {danger}; color: white; padding: 0px 10px;")
            elif action in ("Sign in", "Sign in again", "Verify"):
                self.button.setObjectName("Primary")
                self.button.setStyleSheet("padding: 0px 10px;")
            else:
                self.button.setObjectName("Ghost")
                self.button.setStyleSheet("padding: 0px 10px;")
            self.button.style().unpolish(self.button)
            self.button.style().polish(self.button)
            self.button.show()
        else:
            self.button.hide()


class AccountsMenu(Popup):
    """Unified Play online sign-in + Microsoft Store ownership status."""
    xbox = Signal()
    store = Signal()

    def __init__(self, parent):
        super().__init__(parent, width=360, height=156)
        self.setStyleSheet(
            "#Popup { background: #222222; border: 1px solid #484848; border-radius: 0px; }"
        )
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self.online = AccountRow(
            "Play online",
            "Friends, servers and Realms in-game.")
        self.online.acted.connect(self.xbox)
        v.addWidget(self.online)

        self.divider = QFrame()
        self.divider.setFixedHeight(1)
        v.addWidget(self.divider)

        self.download = AccountRow(
            "Download Minecraft",
            "Fetches and updates builds from Microsoft Store.")
        self.download.acted.connect(self.store)
        v.addWidget(self.download)

    def set_theme(self, theme: "Theme"):
        dark = getattr(theme, "dark", True)
        self.setStyleSheet(
            f"#Popup {{ background: {'#222222' if dark else '#f2f2f2'};"
            f" border: 1px solid {'#484848' if dark else '#b0b0b0'}; border-radius: 0px; }}"
        )
        line = "#323232" if dark else "#d4d4d4"
        self.divider.setStyleSheet(f"background: {line};")

    def fit_height(self):
        self.layout().activate()
        self.setFixedHeight(self.sizeHint().height() + 2)

    def hideEvent(self, event):
        # Withdraw any armed confirmation with the menu that was asking it.
        self.parent().disarm_account_confirms()
        super().hideEvent(event)


# ======================================================================
# Main window
# ======================================================================

def window_action_for_launch(settings, single_window):
    if (settings or {}).get("close_on_launch", False):
        return "close"
    return "step-aside" if single_window else "stay"


class LaunchWorker(QThread):
    """Runs setup + launch, and tells the UI what to do to its own window
    (close it, step aside for a single-window session, come back) once the
    game process actually exists."""
    done = Signal(object)
    failed = Signal(str)
    # Nothing is broken and nothing was downloaded: the game simply has no
    # account to be fetched with. That is an offer, not a launch failure, so
    # it is reported apart from failed() rather than being recovered by
    # matching on the message text.
    needs_store_signin = Signal(str)
    # A failure whose message already says what the player does about it
    # (bol.log.fixable): shown without "Report a problem", since there is
    # nothing for the launcher's side to look into.
    fixable_failure = Signal(str)
    # qint64: this is the signal that carries the Minecraft download, and that
    # package is well past the 2 GiB a Qt `int` holds (#216).
    progress = Signal("qint64", "qint64")
    close_window = Signal()
    step_aside = Signal()
    come_back = Signal()
    # What the session left the player to know, said in a dialog rather than
    # in a log nobody has open when the game closes.
    session_notice = Signal(str)
    # The player pressed KILL before the game was started: nothing failed.
    cancelled = Signal(str)

    def __init__(self, ver, editor=False, hidden=False):
        super().__init__()
        self._ver = ver
        self._editor = editor
        self._hidden = hidden
        self._setting_up = True
        self._stop = False

    def cancel(self):
        """Stop the download or setup still ahead of the game (#202).

        False once the game has been started: what is running then is Wine,
        and KILL stops Wine as it always has.
        """
        if not self._setting_up:
            return False
        self._stop = True
        from .xodus import cancel_download
        cancel_download()
        return True

    def _progress(self, got, total):
        # Every downloader reports here, so this is where any of them stops:
        # the engine, a Windows Update package, another title's files.
        if self._stop:
            from .xodus import DOWNLOAD_CANCELLED_MESSAGE
            raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE)
        self.progress.emit(got, total)

    def run(self):
        try:
            setup_or_join(self._ver["edition"], self._ver["tag"],
                          progress=self._progress)
            if self._stop:
                from .xodus import DOWNLOAD_CANCELLED_MESSAGE
                raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE)
            self._setting_up = False
            action = window_action_for_launch(load_settings(), single_window_session())

            def on_started():
                if action == "close":
                    self.close_window.emit()
                elif action == "step-aside":
                    self.step_aside.emit()

            notices = []
            try:
                # Passed only when asked for: a visible launch is the call
                # it has always been.
                options = {"hidden": True} if self._hidden else {}
                launch(on_started=on_started, notices=notices,
                       editor=self._editor, **options)
            finally:
                self.come_back.emit()
            for notice in notices:
                self.session_notice.emit(notice)
            self.done.emit("closed")
        except Cancelled as exc:
            self.come_back.emit()
            self.cancelled.emit(str(exc))
        except Exception as exc:
            self.come_back.emit()
            message = str(exc) or type(exc).__name__
            from .xodus import NotSignedIn
            if isinstance(exc, NotSignedIn):
                self.needs_store_signin.emit(message)
            elif is_fixable(exc):
                self.fixable_failure.emit(message)
            else:
                self.failed.emit(message)


def _version_edition_id(v):
    """The edition id of one picker entry, whatever shape it was given in."""
    edition = (v or {}).get("edition")
    if isinstance(edition, dict):
        return edition.get("id") or "release"
    if isinstance(edition, str) and edition:
        return edition
    return "preview" if (v or {}).get("beta") else "release"


def _version_label(v):
    """What the picker shows for one entry.

    A Bedrock build by its shortened number. Another title has one entry,
    the build the Store serves: its name, and that build's number once it
    is installed.
    """
    edition = v.get("edition")
    if isinstance(edition, dict) and edition.get("catalogue") == "store":
        name = edition.get("short") or edition.get("name") or "Minecraft"
        return f"{name}  ·  {v.get('build') or 'latest'}"
    # Education follows Bedrock's build numbers, and the label is how a pick
    # is found again: never the same for two editions.
    label = format_display_version(v["tag"], v["beta"])
    if v["beta"]:
        label += "  ·  BETA"
    elif _version_edition_id(v) == "education":
        label += "  ·  EDU"
    elif _version_edition_id(v) == "uwp":
        label += "  ·  UWP"
    return label


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.settings = load_settings()
        self.theme = Theme(dark=not self.settings.get("light_theme", False),
                            beta=self.settings.get("ui_is_beta", False))

        self.ui_state = {
            "versions": [], "labels": [], "busy": False, "details": False,
            "launch_active": False, "window_gone": False, "stepped_aside": False,
        }
        self._force_close = False
        # Armed two-step confirmations, read by _online_state /
        # _store_state. Set here because _build_settings() refreshes the
        # store row before the accounts menu is wired.
        self._acct_confirm = False
        self._store_confirm = False
        # slot name -> the QThread currently held for it; see _start_worker.
        self._workers: dict[str, QThread] = {}
        self.na = NativeAuth()
        self._switches: list[SwitchRow] = []
        # Controller navigation (bol.navigation): built once every widget the
        # ring can land on exists, at the end of __init__.
        self.nav: Optional[ControllerNav] = None
        self._nav_devices: tuple = ()
        self._log_bridge = LogBridge()
        self._log_bridge.line.connect(self._on_log_line)
        log._LOG_SINK = lambda m: self._log_bridge.line.emit(m)
        # See AuthBridge: NativeAuth's callbacks fire on a plain worker
        # thread with no event loop, so they cannot drive QTimer.singleShot
        # or touch widgets directly. Route them through a QObject built on
        # the UI thread instead, whose queued-connection signals land here
        # safely no matter which thread emits them.
        self._auth_bridge = AuthBridge()
        self._auth_bridge.auth.connect(self._on_auth)
        self._auth_bridge.online.connect(self._on_online)
        self._auth_bridge.refreshed.connect(self._on_refreshed)
        self._auth_bridge.refused.connect(self._on_refused)
        self._auth_bridge.window.connect(self._on_auth_window)
        self._auth_bridge.failed.connect(self._on_auth_failed)

        load_minecraft_font()
        self.setWindowTitle(PRETTY)
        self.resize(1225, 660)
        self.setMinimumSize(1000, 640)
        self._fill_single_window_screen()
        self._splash_index = 0
        self._artwork_req_id = 0
        self._artwork_last_key = None

        self._load_icon()

        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        frame = QHBoxLayout(root)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(0)

        # Edition metadata & popup menu (supports Bedrock, Preview, Education, UWP...)
        editions = list_editions(include_beta=True)
        self._edition_logos = {}
        self.edition_menu = EditionMenu(self, editions, self.edition_logo)
        self.edition_group = self.edition_menu.group
        self.edition_buttons = self.edition_menu.buttons
        self._edition_entries = {e["id"]: e for e in editions}
        for edition_id, b in self.edition_buttons.items():
            b.clicked.connect(
                lambda _checked=False, eid=edition_id: self._pick_edition(eid))
            b.toggled.connect(
                lambda on, eid=edition_id: on and self._paint_edition_field(eid))
        self.education_btn = self.edition_buttons.get("education")

        # Narrow Ore-UI left rail (184px) cleanly clipped by a 2px dark right border
        frame.addWidget(self._build_rail())

        right_pane = QWidget()
        outer = QVBoxLayout(right_pane)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        frame.addWidget(right_pane, 1)
        # Banners (_banner) go here, right under the header bar.
        self._outer = outer

        outer.addWidget(self._build_header())

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.hero_page = self._build_hero()
        self.installations_page = InstallationsPage(self)
        self.builds_summary = self.installations_page.summary_label
        self.backups_summary = self.installations_page.backups_summary
        self.backups_list = self.installations_page.backups_layout
        self.settings_page = self._wrap_subpage(self._build_settings())
        self.changelog_page = self._wrap_subpage(self._build_changelog())
        self.profiles_page = self._build_profiles_page()
        # Built the first time they are opened: most sessions never do.
        self.mods_page = None
        self.content_page = None
        self.shortcuts_page = None
        self.stack.addWidget(self.hero_page)
        self.stack.addWidget(self.installations_page)
        self.stack.addWidget(self.settings_page)
        self.stack.addWidget(self.changelog_page)
        self.stack.addWidget(self.profiles_page)
        self.stack.setCurrentWidget(self.hero_page)
        self.stack.currentChanged.connect(lambda _: self._sync_rail())

        edition_id = self.settings.get("ui_edition")
        if edition_id not in self.edition_buttons:
            edition_id = ("preview" if self.settings.get("show_betas", False)
                          else "release")
        self.edition_buttons[edition_id].setChecked(True)
        self._sync_edition_rail(edition_id)
        self._sync_rail()

        self.apply_theme()
        self._wire_version_picker()
        self._wire_profile_menu()
        self._wire_accounts_menu()
        self._refresh_account_row("in" if msa_signed_in() else "out")

        self._changelog_loaded = False

        # Nothing connects by itself until the player has seen what the
        # launcher contacts and said how updates are checked (bol.netpolicy).
        self._network_started = False
        if netpolicy.decided(self.settings):
            self._start_network()
        else:
            QTimer.singleShot(0, self._show_network_notice)
        # Three seconds on screen is a launcher that starts: the one an
        # update replaced is no longer needed (bol.rollback).
        QTimer.singleShot(3000, rollback.confirm)
        QTimer.singleShot(0, self._report_rollback)

        if self.settings.get("show_changelog_on_startup", False):
            QTimer.singleShot(0, self.toggle_changelog)

        # BOL_CONTROLLER=0 turns navigation off for one session without
        # touching the saved setting.
        if (self.settings.get("controller_nav", True)
                and os.environ.get("BOL_CONTROLLER") != "0"):
            self.apply_controller_nav(True)

    def _start_worker(self, slot, worker) -> bool:
        """Start `worker`, holding the only reference the GUI thread keeps.

        A QThread whose last Python reference goes away is destroyed by the
        C++ side while it is still running, which Qt reports as "QThread:
        Destroyed while thread is still running" and then aborts on. Every
        background job here was stored in a plain attribute, so triggering
        the same action twice -- two clicks on Import, a quick Stable/Preview
        toggle -- overwrote a running thread with its successor.

        Slots are never emptied, only replaced once idle: dropping the
        reference from finished() would put it back in the same race it
        exists to prevent. Returns False when the slot is still busy, which
        is also how repeat clicks are refused.
        """
        previous = self._workers.get(slot)
        if previous is not None and previous.isRunning():
            return False
        self._workers[slot] = worker
        worker.start()
        return True

    def _release_workers(self) -> None:
        """Let the window go without taking a running thread with it.

        `_workers` holds the only reference to each background job, so it
        dies with the window -- and a QThread destroyed while it is still
        running aborts the process. The close path cannot wait for them
        either: the changelog fetch and the update check are network reads.
        Still-running workers are parked instead and drop themselves when
        they are genuinely done. The launch worker included: closing the
        window when Minecraft starts is a feature, and it is what supervises
        the session afterwards.
        """
        # The report window owns two threads of its own and waits for them
        # when it closes: close it before the window that parents it goes.
        report_dialog = getattr(self, "_report_dialog", None)
        if report_dialog is not None and _alive(report_dialog):
            report_dialog.done(0)
        for worker in self._workers.values():
            if worker is not None and worker.isRunning():
                _park_worker(worker)
        self._workers.clear()

    def _fill_single_window_screen(self):
        """Open at the screen's size where Gamescope shows one window.

        Gamescope (Steam Game Mode) scales the one window it shows to the
        whole screen, and there is no window manager to resize it with: on
        a Steam Deck the 1120x700 window was stretched to 1280x800, its text
        soft, with no room gained for it. The screen's own size is drawn one
        to one.
        """
        if not single_window_session():
            return
        screen = self.screen()
        if screen is None:
            return
        size = screen.availableGeometry().size()
        minimum = self.minimumSize()
        if size.width() >= minimum.width() and \
                size.height() >= minimum.height():
            self.resize(size)

    # ------------------------------------------------------------ icon
    def _load_icon(self):
        for candidate in icon_candidates():
            if candidate.exists():
                self.icon_pixmap = QPixmap(str(candidate))
                self.setWindowIcon(QIcon(self.icon_pixmap))
                return
        self.icon_pixmap = None

    # ------------------------------------------------------------ theme
    def _switch(self, text, checked=False, tip=None) -> SwitchRow:
        """Themed toggle row; tracked so a later theme change repaints it."""
        row = SwitchRow(text, checked, tip, theme=self.theme)
        self._switches.append(row)
        return row

    def apply_theme(self):
        self.theme.beta = self.settings.get("ui_is_beta", False)
        self.theme.dark = not self.settings.get("light_theme", False)
        qss = self.theme.qss()
        if getattr(self, "_last_qss", None) != qss:
            self._last_qss = qss
            QApplication.instance().setStyleSheet(qss)
        self._paint_edition_toggle()
        for row in getattr(self, "_switches", ()):
            row.switch.set_theme(self.theme)
        for attr in (
            "acct_card", "rail_stable_btn", "rail_preview_btn",
            "edition_field", "edition_caret",
            "whats_new_btn", "settings_btn", "hero_stage",
            "ver_field", "prof_card", "details_btn", "play_btn",
            "acct_caret", "ver_caret", "prof_caret",
        ):
            w = getattr(self, attr, None)
            if w is not None and hasattr(w, "set_theme"):
                w.set_theme(self.theme)
        for b in getattr(self, "rail_buttons", {}).values():
            if hasattr(b, "set_theme"):
                b.set_theme(self.theme)
        for label, name in getattr(self, "_tile_icons", ()):
            label.setPixmap(icons.pixmap(name, self.theme.accent, 20))
        if getattr(self, "ver_icon_lbl", None) is not None:
            self.ver_icon_lbl.setPixmap(
                make_block_pixmap(26, preview=self.theme.beta))
        if getattr(self, "header_edition_label", None) is not None:
            self.header_edition_label.setText(
                "MINECRAFT: PREVIEW" if self.theme.beta
                else "MINECRAFT: BEDROCK EDITION")
        if getattr(self, "edition_menu", None) is not None:
            self.edition_menu.repaint_logos()
            self._paint_edition_field(self._checked_edition_id())
        if getattr(self, "nav", None) is not None:
            self.nav.set_accent(self.theme.accent)
        if getattr(self, "mods_page", None) is not None and \
                self.stack.currentWidget() is self.mods_page:
            self.mods_page.refresh_builds()
        if _alive(getattr(self, "accounts_menu", None)):
            self.accounts_menu.set_theme(self.theme)
            self._refresh_accounts()

    def _wrap_subpage(self, page: QWidget) -> QWidget:
        wrap = QFrame()
        wrap.setObjectName("SubPageWrap")
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(24, 14, 24, 14)
        lay.setSpacing(0)
        lay.addWidget(page, 1)
        return wrap

    # ------------------------------------------------------------ left sidebar
    RAIL_WIDE = 184
    RAIL_NARROW = 184
    RAIL_AUTO_FOLD = 0

    def _build_rail(self) -> QFrame:
        rail = QFrame(); rail.setObjectName("Sidebar")
        rail.setFixedWidth(self.RAIL_WIDE)
        self.rail = rail
        col = QVBoxLayout(rail)
        col.setContentsMargins(0, 0, 2, 0)  # Reserve right 2px for hard sidebar border cut
        col.setSpacing(0)

        # Top account card (Ore-UI stacked sidebar tile)
        self.acct_card = McClickableBox(self.theme, subtle=True)
        self.acct_card.setFixedHeight(62)
        al = QHBoxLayout(self.acct_card)
        al.setContentsMargins(10, 8, 8, 8)
        al.setSpacing(8)

        self.acct_avatar = McAvatarBadge(32)
        al.addWidget(self.acct_avatar)
        self.acct_dot = QLabel("●")
        self.acct_dot.hide()
        al.addWidget(self.acct_dot)

        acct_meta = QVBoxLayout()
        acct_meta.setContentsMargins(0, 0, 0, 0)
        acct_meta.setSpacing(1)
        self.acct_text = QLabel("Sign in")
        self.acct_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.acct_text.setStyleSheet("font-weight:700; font-size:13px;")
        acct_meta.addWidget(self.acct_text)
        self.acct_sub_label = QLabel("Offline")
        self.acct_sub_label.setObjectName("Sub")
        self.acct_sub_label.setStyleSheet("font-size:10.5px;")
        acct_meta.addWidget(self.acct_sub_label)
        al.addLayout(acct_meta, 1)

        self.acct_caret = McChevron("down", self.theme)
        al.addWidget(self.acct_caret)
        self.acct_card.clicked.connect(self.open_accounts_menu)
        col.addWidget(self.acct_card)

        # Primary edition tiles (Stable Bedrock / Preview)
        self._rail_edition_group = QButtonGroup(self)
        self._rail_edition_group.setExclusive(True)
        self.rail_stable_btn = McRailEditionButton(
            "BEDROCK EDITION", preview=False, theme=self.theme)
        self.rail_preview_btn = McRailEditionButton(
            "PREVIEW", preview=True, theme=self.theme)
        self._rail_edition_group.addButton(self.rail_stable_btn)
        self._rail_edition_group.addButton(self.rail_preview_btn)
        self.rail_stable_btn.clicked.connect(
            lambda: self._on_edition_rail_clicked("release"))
        self.rail_preview_btn.clicked.connect(
            lambda: self._on_edition_rail_clicked("preview"))
        col.addWidget(self.rail_stable_btn)
        col.addWidget(self.rail_preview_btn)

        # Compact multi-edition switcher for Education / UWP / other 3.0.0 editions
        self.edition_field = McClickableBox(self.theme, subtle=True)
        self.edition_field.setFixedHeight(42)
        self.edition_field.setToolTip("Choose game or edition (Bedrock, Preview, Education, UWP)")
        efl = QHBoxLayout(self.edition_field)
        efl.setContentsMargins(10, 4, 8, 4)
        efl.setSpacing(8)
        self.edition_badge = QLabel()
        self.edition_badge.setFixedSize(22, 22)
        efl.addWidget(self.edition_badge)
        self.edition_name = QLabel("All editions")
        self.edition_name.setObjectName("Sub")
        self.edition_name.setStyleSheet("font-size:11.5px; font-weight:700;")
        efl.addWidget(self.edition_name, 1)
        self.edition_caret = McChevron("down", self.theme)
        efl.addWidget(self.edition_caret)
        self.edition_field.clicked.connect(self.open_edition_menu)
        col.addWidget(self.edition_field)

        # Keep aliases expected by existing tests & edition switching
        self.stable_btn = self.edition_buttons["release"]
        self.preview_btn = self.edition_buttons["preview"]

        col.addStretch(1)

        # Bottom rail destinations: WHAT'S NEW & SETTINGS (separate from Installations)
        self.rail_group = QButtonGroup(self)
        self.rail_group.setExclusive(True)
        self.rail_buttons = {}

        self.whats_new_btn = McRailActionButton("WHAT'S NEW", "news", self.theme)
        self.whats_new_btn.setToolTip("What changed in each version")
        self.whats_new_btn.clicked.connect(self.open_changelog)
        self.rail_group.addButton(self.whats_new_btn)
        self.rail_buttons["changelog"] = self.whats_new_btn
        col.addWidget(self.whats_new_btn)

        self.settings_btn = McRailActionButton("SETTINGS", "sliders", self.theme)
        self.settings_btn.setToolTip("Launcher and game settings")
        self.settings_btn.clicked.connect(self.open_settings)
        self.rail_group.addButton(self.settings_btn)
        self.rail_buttons["settings"] = self.settings_btn
        col.addWidget(self.settings_btn)

        # Footer version strip + Report + GitHub
        self.rail_foot = QFrame()
        self.rail_foot.setFixedHeight(30)
        foot = QHBoxLayout(self.rail_foot)
        foot.setContentsMargins(10, 0, 6, 0)
        foot.setSpacing(2)
        ver_lbl = QLabel(f"v{VERSION}"); ver_lbl.setObjectName("Muted")
        foot.addWidget(ver_lbl)
        foot.addStretch(1)
        foot.addWidget(btn("Report", self.open_report, kind="ghost-small",
                           h=22, tip="Report a problem"))
        foot.addWidget(btn("GitHub", self._open_github, kind="ghost-small",
                           h=22))
        col.addWidget(self.rail_foot)
        return rail

    def _on_edition_rail_clicked(self, edition_id: str):
        self.select_edition(edition_id)
        if self.stack.currentWidget() is not self.hero_page:
            self.go_home()

    def _sync_edition_rail(self, edition_id: str):
        if edition_id == "preview":
            self.rail_preview_btn.setChecked(True)
        else:
            self.rail_stable_btn.setChecked(True)

    def set_rail_collapsed(self, collapsed, save=True):
        """Kept for 3.0.0 compatibility; the narrow Ore-UI rail stays fixed."""
        if save:
            self.settings = load_settings()
            self.settings["rail_collapsed"] = bool(collapsed)
            save_settings(self.settings)

    def _build_header(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("HeaderBar")
        bar.setFixedHeight(62)
        v = QVBoxLayout(bar)
        v.setContentsMargins(24, 9, 24, 0)
        v.setSpacing(2)

        top_line = QHBoxLayout()
        top_line.setContentsMargins(0, 0, 0, 0)
        self.header_edition_label = QLabel("MINECRAFT: BEDROCK EDITION")
        self.header_edition_label.setObjectName("EditionHeader")
        top_line.addWidget(self.header_edition_label)
        top_line.addStretch(1)
        self.page_title = QLabel("Play")
        self.page_title.setObjectName("Muted")
        self.page_title.hide()
        top_line.addWidget(self.page_title)
        v.addLayout(top_line)

        tabs = QHBoxLayout()
        tabs.setContentsMargins(0, 0, 0, 0)
        tabs.setSpacing(12)

        def add_tab(key, label, slot, tip):
            tb = McHeaderTab(label, self.theme)
            tb.setToolTip(tip)
            tb.clicked.connect(lambda _=False: slot())
            self.rail_group.addButton(tb)
            self.rail_buttons[key] = tb
            tabs.addWidget(tb)
            return tb

        add_tab("home", "Play", self.go_home, "Play and browse weekly MCPEDL highlights")
        add_tab("installations", "Installations", self.open_installations,
                "Downloaded Minecraft versions and world backups")
        add_tab("content", "Add-ons & Maps", self.open_content,
                "Add-ons, maps, texture packs and skins from MCPEDL and CurseForge")
        self.mods_card = add_tab("mods", "Mods", self.open_mods,
                                 "LeviLamina mods: browse, install, import")
        add_tab("profiles", "Profiles", self.open_profiles,
                "Separate sign-ins, worlds and settings")
        add_tab("shortcuts", "Shortcuts", self.open_shortcuts,
                "App menu and desktop shortcuts")
        tabs.addStretch(1)
        v.addLayout(tabs)
        return bar

    # Page name shown above it, by page.
    _PAGE_TITLES = {
        "home": "Play", "installations": "Installations",
        "content": "Add-ons & Maps", "mods": "Mods",
        "profiles": "Profiles", "shortcuts": "Shortcuts",
        "settings": "Settings", "changelog": "What's New",
    }

    def _page_key(self, page=None):
        page = self.stack.currentWidget() if page is None else page
        for key, attr in (("home", "hero_page"),
                          ("installations", "installations_page"),
                          ("content", "content_page"),
                          ("mods", "mods_page"),
                          ("profiles", "profiles_page"),
                          ("shortcuts", "shortcuts_page"),
                          ("settings", "settings_page"),
                          ("changelog", "changelog_page")):
            if page is not None and page is getattr(self, attr, None):
                return key
        return "home"

    def _sync_rail(self):
        """Light up the active header tab or sidebar destination."""
        key = self._page_key()
        for k, button in getattr(self, "rail_buttons", {}).items():
            active = (k == key)
            if hasattr(button, "set_current"):
                button.set_current(active)
            elif hasattr(button, "set_active_page"):
                button.set_active_page(active)
            elif button.isChecked() != active:
                button.setChecked(active)
        if getattr(self, "page_title", None) is not None:
            self.page_title.setText(self._PAGE_TITLES.get(key, ""))

    def open_installations(self):
        if self.stack.currentWidget() is not self.installations_page:
            self.stack.setCurrentWidget(self.installations_page)
            self._nav_follow_page(self.installations_page)
        self.installations_page.opened()

    def _show_page(self, page, entered=None):
        self.stack.setCurrentWidget(page)
        self._nav_follow_page(entered)

    def go_home(self):
        self._show_page(self.hero_page)

    def open_settings(self):
        if self.stack.currentWidget() is not self.settings_page:
            self.toggle_settings()

    def open_changelog(self):
        if self.stack.currentWidget() is not self.changelog_page:
            self.toggle_changelog()

    def open_profiles(self):
        if self.stack.currentWidget() is not self.profiles_page:
            self.toggle_profiles()

    def open_mods(self):
        if self.mods_page is None or \
                self.stack.currentWidget() is not self.mods_page:
            self.toggle_mods()

    def open_shortcuts(self):
        """The Shortcuts page (bol.gui_shortcuts, #392)."""
        if self.shortcuts_page is None:
            from .gui_shortcuts import ShortcutsPage  # noqa: PLC0415
            self.shortcuts_page = ShortcutsPage(self)
            self.stack.addWidget(self.shortcuts_page)
        if self.stack.currentWidget() is not self.shortcuts_page:
            self.stack.setCurrentWidget(self.shortcuts_page)
            self._nav_follow_page(self.shortcuts_page)
        self.shortcuts_page.opened()

    # Files dropped anywhere on the window are imported into the game, the
    # way the Add-ons & Maps page imports them.
    def dragEnterEvent(self, event):  # noqa: N802 - Qt override
        from .gui_content import dropped_paths  # noqa: PLC0415
        if dropped_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):  # noqa: N802 - Qt override
        self.dragEnterEvent(event)

    def dropEvent(self, event):  # noqa: N802 - Qt override
        from .gui_content import dropped_paths  # noqa: PLC0415
        paths = dropped_paths(event.mimeData())
        if not paths:
            return
        event.acceptProposedAction()
        self.open_content()
        self.content_page.import_files(paths)

    def open_content(self, kind=None, query=None, slug=None):
        """Show the Add-ons & Maps page, optionally on a kind, a search or
        one project's page."""
        if self.content_page is None:
            # Imported with the page: most sessions never open it.
            from .gui_content import ContentPage
            self.content_page = ContentPage(self)
            self.stack.addWidget(self.content_page)
        if self.stack.currentWidget() is not self.content_page:
            self.stack.setCurrentWidget(self.content_page)
            self.content_page.opened()
            self._nav_follow_page(self.content_page)
        if kind:
            self.content_page.show_kind(kind)
        if query:
            self.content_page.search_for(query)
        if slug:
            self.content_page.open_slug(slug)

    def toggle_content(self):
        if self.content_page is not None and \
                self.stack.currentWidget() is self.content_page:
            self.go_home()
        else:
            self.open_content()

    def _build_topbar(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.page_title = QLabel("Play"); self.page_title.setObjectName("PageTitle")
        row.addWidget(self.page_title)
        row.addStretch(1)
        return row

    def _open_github(self):
        subprocess.Popen(["xdg-open", "https://github.com/Wyze3306/BedrockOnLinux"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ------------------------------------------------------------ hero (scrollable Play page)
    def _build_hero(self) -> QWidget:
        scroll = OreScrollArea()
        scroll.setObjectName("PlayScroll")

        content = QWidget()
        col = QVBoxLayout(content)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        # 1 + 2. Official Minecraft Launcher hero artwork + PlayBar composite
        # where the PLAY button straddles the top seam of #PlayBar (half in hero, half in dock).
        self.hero_stage = MinecraftStage(self.theme, splash_text=LINUX_SPLASHES[0])
        self.hero_stage.setFixedHeight(352)
        self.hero_stage.splash_clicked.connect(self._cycle_splash)
        # Kept hidden for test compatibility; version is already shown in the Play bar below.
        self.selected_chip = QLabel(self.hero_stage)
        self.selected_chip.setObjectName("Chip")
        self.selected_chip.hide()

        dock = self._build_dock()
        self.play_btn = McPlayButton("PLAY", self.do_play, self.theme,
                                     w=240, h=52, tip="Play Game")

        class _HeroPlayComposite(QWidget):
            def __init__(self, hero_w, dock_w, play_w):
                super().__init__()
                self._hero = hero_w
                self._dock = dock_w
                self._play = play_w
                v = QVBoxLayout(self)
                v.setContentsMargins(0, 0, 0, 0)
                v.setSpacing(0)
                v.addWidget(hero_w)
                v.addWidget(dock_w)
                play_w.setParent(self)
                play_w.raise_()

            def _place_play(self):
                seam_y = self._hero.height()
                px = (self.width() - self._play.width()) // 2
                py = seam_y - self._play.height() // 2
                self._play.move(px, py)
                self._play.raise_()

            def resizeEvent(self, event):
                super().resizeEvent(event)
                self._place_play()

            def showEvent(self, event):
                super().showEvent(event)
                self._place_play()

        self._hero_play_wrap = _HeroPlayComposite(self.hero_stage, dock, self.play_btn)
        col.addWidget(self._hero_play_wrap)

        # 3. Collapsible Activity Log drawer (toggled from the right-side logs button)
        self.log_drawer = self._build_log_drawer()
        self.log_drawer.hide()
        col.addWidget(self.log_drawer)

        # 4. Below the Play bar: layered Ore-UI tonal band for MCPEDL Popular this week
        self._tile_icons = []
        self.featured_band = QFrame()
        self.featured_band.setObjectName("FeaturedBand")
        fb = QVBoxLayout(self.featured_band)
        fb.setContentsMargins(24, 24, 24, 24)
        fb.setSpacing(0)

        from .gui_content import FeaturedShelf  # noqa: PLC0415
        self.featured = FeaturedShelf(self)
        fb.addWidget(self.featured)
        col.addWidget(self.featured_band, 1)
        if not self.settings.get("home_featured", True):
            self.featured.hide()
            self.featured_band.hide()

        scroll.setWidget(content)
        scroll.viewport_resized.connect(
            lambda vw: self.featured.sync_to_width(max(1, vw - 48))
        )
        return scroll

    def _home_tile(self, glyph, name, hint, slot) -> QFrame:
        tile = QFrame(); tile.setObjectName("Tile")
        tile.setCursor(Qt.PointingHandCursor)
        tile.setFixedHeight(58)
        tile.setToolTip(name)
        t = QHBoxLayout(tile); t.setContentsMargins(12, 6, 12, 6); t.setSpacing(10)
        icon = QLabel(); icon.setFixedSize(20, 20)
        icon.setPixmap(icons.pixmap(glyph, self.theme.accent, 20))
        self._tile_icons.append((icon, glyph))
        t.addWidget(icon)
        words = QVBoxLayout(); words.setSpacing(1)
        label = QLabel(name); label.setStyleSheet("font-weight:700; font-size:12.5px;")
        words.addWidget(label)
        note = QLabel(hint); note.setObjectName("Muted")
        note.setStyleSheet("font-size:10.5px;")
        words.addWidget(note)
        t.addLayout(words, 1)
        tile.mousePressEvent = lambda e: slot() if e.button() == Qt.LeftButton else None
        return tile

    def _cycle_splash(self):
        self._splash_index = (self._splash_index + 1) % len(LINUX_SPLASHES)
        self.hero_stage.set_splash(LINUX_SPLASHES[self._splash_index])

    def refresh_hero_artwork(self, version_tag: str = "", is_beta: Optional[bool] = None):
        """Fetch/cache Mojang's official cover art for the selected version."""
        if is_beta is None:
            is_beta = self.theme.beta
        key = (version_tag or "", bool(is_beta))
        if key == self._artwork_last_key and self.hero_stage._art_pixmap is not None:
            return
        self._artwork_last_key = key
        self._artwork_req_id += 1
        req_id = self._artwork_req_id

        def _fetch_and_decode():
            path = artwork.get_cached_artwork(version_tag, is_beta=is_beta)
            if not path:
                return None
            img = QImage(str(path))
            return None if img.isNull() else img

        worker = Worker(_fetch_and_decode)

        def on_done(img):
            if not _alive(self) or not _alive(self.hero_stage):
                return
            if req_id != self._artwork_req_id or img is None:
                return
            pm = QPixmap.fromImage(img)
            if not pm.isNull():
                self.hero_stage.set_backdrop_pixmap(pm)

        worker.done.connect(on_done)
        self._start_worker(f"artwork-{req_id}", worker)

    def _save_home_featured(self, on):
        self._save_setting("home_featured", on)
        self.featured.setVisible(on)
        if _alive(getattr(self, "featured_band", None)):
            self.featured_band.setVisible(on)
        if on and not self.featured.shelves:
            self.featured.load()

    def _import_from_home(self):
        self.open_content()
        self.content_page.import_files()

    # ------------------------------------------------------------ status row
    def _build_status_row(self) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        self.status_label = QLabel("Ready to play.")
        self.status_label.setObjectName("Sub")
        self.status_label.setStyleSheet("font-size: 11.5px;")
        self.status_label.setAlignment(Qt.AlignCenter)
        line.addStretch(1)
        line.addWidget(self.status_label)
        self.nav_legend = QLabel()
        self.nav_legend.setObjectName("Muted")
        self.nav_legend.setTextFormat(Qt.RichText)
        self.nav_legend.hide()
        line.addWidget(self.nav_legend)
        line.addStretch(1)
        col.addLayout(line)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        col.addWidget(self.progress)
        return col

    # ------------------------------------------------------------ dock (PLAY bar)
    def _build_dock(self) -> QFrame:
        dock = QFrame()
        dock.setObjectName("PlayBar")
        dock.setFixedHeight(62)
        h = QHBoxLayout(dock)
        h.setContentsMargins(24, 5, 24, 5)
        h.setSpacing(12)

        # Left wing (stretch=1): wide, commanding version selector anchoring the left half
        left_wing = QWidget()
        left_wing.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lw = QHBoxLayout(left_wing)
        lw.setContentsMargins(0, 0, 0, 0)
        lw.setSpacing(0)
        lw.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        self.ver_field = McClickableBox(self.theme, flat=True, accent_bar=True)
        self.ver_field.setFixedHeight(46)
        self.ver_field.setMinimumWidth(210)
        self.ver_field.setMaximumWidth(232)
        self.ver_field.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.ver_field.setToolTip("Select Minecraft version")
        vfl = QHBoxLayout(self.ver_field)
        vfl.setContentsMargins(14, 4, 14, 5)
        vfl.setSpacing(10)
        self.ver_icon_lbl = QLabel()
        self.ver_icon_lbl.setFixedSize(26, 26)
        self.ver_icon_lbl.setPixmap(make_block_pixmap(26, preview=self.theme.beta))
        vfl.addWidget(self.ver_icon_lbl)
        ver_meta = QVBoxLayout()
        ver_meta.setContentsMargins(0, 0, 0, 0)
        ver_meta.setSpacing(0)
        self.ver_label = QLabel("Loading…")
        self.ver_label.setStyleSheet("font-weight:700; font-size:13px;")
        ver_meta.addWidget(self.ver_label)
        self.ver_sub_label = QLabel("Latest release")
        self.ver_sub_label.setObjectName("Sub")
        self.ver_sub_label.setStyleSheet("font-size:10.5px;")
        ver_meta.addWidget(self.ver_sub_label)
        vfl.addLayout(ver_meta, 1)
        self.ver_caret = McChevron("up", self.theme)
        vfl.addWidget(self.ver_caret)
        self.ver_field.clicked.connect(self.open_picker)
        lw.addWidget(self.ver_field, 1)
        h.addWidget(left_wing, 1)

        # Center reserve below the straddling PLAY button (exact center at all widths)
        center_holder = QWidget()
        center_holder.setFixedWidth(256)
        center = QVBoxLayout(center_holder)
        center.setContentsMargins(0, 25, 0, 0)
        center.setSpacing(2)
        center.addLayout(self._build_status_row())
        center.addStretch(1)
        h.addWidget(center_holder, 0)

        # Right wing (stretch=1): tactile Ore-UI profile button + activity log button
        right_wing = QWidget()
        right_wing.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        rw = QHBoxLayout(right_wing)
        rw.setContentsMargins(0, 0, 0, 0)
        rw.setSpacing(8)
        rw.addStretch(1)

        self.prof_card = McClickableBox(self.theme, flat=True)
        self.prof_card.setFixedSize(204, 46)
        self.prof_card.setToolTip(f"Profile: {current_profile_name()}")
        pfl = QHBoxLayout(self.prof_card)
        pfl.setContentsMargins(12, 4, 12, 5)
        pfl.setSpacing(10)
        chest_lbl = QLabel()
        chest_lbl.setFixedSize(26, 26)
        chest_lbl.setPixmap(make_chest_pixmap(26))
        pfl.addWidget(chest_lbl)
        prof_meta = QVBoxLayout()
        prof_meta.setContentsMargins(0, 0, 0, 0)
        prof_meta.setSpacing(0)
        prof_cap = QLabel("Profile")
        prof_cap.setObjectName("Sub")
        prof_cap.setStyleSheet("font-size:10px;")
        prof_meta.addWidget(prof_cap)
        self.prof_label = QLabel(current_profile_name())
        self.prof_label.setStyleSheet("font-weight:700; font-size:13px;")
        prof_meta.addWidget(self.prof_label)
        pfl.addLayout(prof_meta, 1)
        self.prof_caret = McChevron("up", self.theme)
        pfl.addWidget(self.prof_caret)
        self.prof_card.clicked.connect(self.open_profile_menu)
        rw.addWidget(self.prof_card, 0, Qt.AlignVCenter)

        self.details_btn = McIconToggleButton(
            "Show Activity Logs", "terminal", self.theme, flat=True)
        self.details_btn.setFixedSize(46, 46)
        self.details_btn.clicked.connect(self.toggle_details)
        rw.addWidget(self.details_btn, 0, Qt.AlignVCenter)
        h.addWidget(right_wing, 1)

        return dock

    def _paint_edition_toggle(self):
        pass  # QSS handles the checked-state colouring via #EditionRow:checked

    # What the home banner calls each edition.
    _HERO_NAMES = {
        "release": ("Minecraft Bedrock", "Bedrock Edition for Linux"),
        "preview": ("Minecraft Preview", "Bedrock's beta builds, on Linux"),
        "uwp": ("Minecraft Bedrock UWP", "Every release up to 1.21.51, on "
                "wine-uwp"),
    }

    def edition_logo(self, edition_id, size):
        if edition_id == "release":
            return make_block_pixmap(size, preview=False)
        if edition_id == "preview":
            return make_block_pixmap(size, preview=True)
        return edition_pixmap(self._edition_logos.get(edition_id), size,
                              self.theme)

    def _load_edition_logos(self):
        from . import storeart  # noqa: PLC0415 - network, worker only
        editions = list(self._edition_entries.values())
        worker = Worker(lambda: storeart.logos(editions))
        worker.done.connect(self._edition_logos_loaded)
        self._start_worker("edition-logos", worker)

    def _edition_logos_loaded(self, logos):
        for edition_id, data in (logos or {}).items():
            pixmap = QPixmap()
            if pixmap.loadFromData(data):
                self._edition_logos[edition_id] = pixmap
        self.edition_menu.repaint_logos()
        self._paint_edition_field(self._checked_edition_id())

    def _paint_edition_field(self, edition_id):
        entry = self._edition_entries.get(edition_id) or {}
        if getattr(self, "edition_badge", None) is not None:
            self.edition_badge.setPixmap(self.edition_logo(edition_id, 22))
        if getattr(self, "edition_name", None) is not None:
            short = entry.get("short") or entry.get("name") or edition_id
            self.edition_name.setText(short)
        self._sync_edition_rail(edition_id)
        if getattr(self, "header_edition_label", None) is not None:
            if edition_id == "preview":
                self.header_edition_label.setText("MINECRAFT: PREVIEW")
            elif edition_id == "release":
                self.header_edition_label.setText("MINECRAFT: BEDROCK EDITION")
            else:
                name = (entry.get("name") or edition_id).upper()
                self.header_edition_label.setText(name)

    def open_edition_menu(self):
        self.edition_menu.show_beside(self.edition_field, gap=6)

    def _pick_edition(self, edition_id):
        self.edition_menu.close()
        self.select_edition(edition_id)

    # ------------------------------------------------------------ log drawer
    def _build_log_drawer(self) -> QFrame:
        wrap = QFrame(); wrap.setObjectName("ActivityLog")
        wrap.setFixedHeight(220)
        v = QVBoxLayout(wrap)
        head = QHBoxLayout()
        lab = QLabel("ACTIVITY LOG"); lab.setObjectName("Muted")
        head.addWidget(lab)
        head.addStretch(1)
        head.addWidget(btn("Clear", lambda: self.log_view.clear(), kind="flat",
                            w=64, h=24, tip="Empty the activity log"))
        # Wide enough for "Copied ✓", which replaces the label on click.
        self.copy_log_btn = btn("Copy", self._copy_log, kind="flat", w=84, h=24,
                                 tip="Copy the whole log, for a bug report")
        head.addWidget(self.copy_log_btn)
        v.addLayout(head)
        self.log_view = QTextEdit(); self.log_view.setReadOnly(True)
        v.addWidget(self.log_view)
        return wrap

    def _copy_log(self):
        QApplication.clipboard().setText(self.log_view.toPlainText())
        self.copy_log_btn.setText("Copied ✓")
        QTimer.singleShot(1200, lambda: _alive(self.copy_log_btn) and self.copy_log_btn.setText("Copy"))

    def toggle_details(self):
        self.ui_state["details"] = not self.ui_state["details"]
        self.log_drawer.setVisible(self.ui_state["details"])
        if hasattr(self.details_btn, "set_open_state"):
            self.details_btn.set_open_state(self.ui_state["details"])

    # ------------------------------------------------------------ logging
    _FRIENDLY = (
        ("downloading minecraft", None),
        ("building winegdk", "Setting up the game engine — first run, this can take a while…"),
        ("cloning winegdk", "Setting up the game engine — first run, this can take a while…"),
        ("updating winegdk", "Setting up the game engine — first run, this can take a while…"),
        ("installing minecraft", "Installing Minecraft…"),
        ("reinstalling minecraft", "Installing Minecraft…"),
        ("preparing gdk-proton", "Preparing the engine…"),
        ("extracting", "Preparing the engine…"),
        ("pre-auth", "Signing in to Xbox Live…"),
        ("signing in", "Signing in to Xbox Live…"),
        ("offline mode", "Starting Minecraft in offline mode…"),
        ("starting minecraft", "Starting Minecraft…"),
        ("launching minecraft", "Starting Minecraft…"),
    )

    def _friendly(self, line: str):
        low = line.lower()
        if "minecraft is running" in low:
            return "Minecraft is running — close the game to come back here.", True
        if "game closed" in low:
            return "Minecraft closed.", True
        for needle, msg in self._FRIENDLY:
            if needle in low:
                return msg, False
        return None

    def set_status(self, text, color=None):
        """The status line, colour included.

        Always writing the stylesheet is the point: a failure paints the line
        red, and nothing that came after it used to paint it back, so one
        failed launch left "Preparing…" and "Downloading…" red for the rest
        of the session.
        """
        self.status_label.setText(text)
        self.status_label.setStyleSheet(
            f"color:{color};" if color else "")

    def _append_log_html(self, markup: str):
        """Append pre-escaped markup and keep the view on the newest line."""
        self.log_view.append(markup)
        bar = self.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())

    @Slot(str)
    def _on_log_line(self, line: str):
        lvl = _LEVELS.get(line[:2])
        if lvl:
            label, _a1, _a2, level_color, msg_color = lvl
            self._append_log_html(
                f'<span style="color:{level_color}; font-weight:700;">{html.escape(label)}</span>'
                f'  <span style="color:{msg_color};">{html.escape(line[2:].strip())}</span>')
        else:
            # The wrapping span is not decoration. QTextEdit.append() decides
            # between rich and plain text with Qt::mightBeRichText(), and an
            # escaped string that contains no tag does not look like markup --
            # so "-> downloading 1.21.130.7" was appended verbatim and rendered
            # as "-&gt; downloading 1.21.130.7". Only `::`, `OK`, `!!` and `xx`
            # carry a level, so `==` and `->` -- the two most common prefixes
            # in a launch -- always took this branch.
            self._append_log_html(f"<span>{html.escape(line)}</span>")
        if not self.ui_state.get("busy"):
            return
        if line.startswith("xx"):
            self.set_status(line[2:].strip(), self.theme.red)
            return
        friendly = self._friendly(line)
        if friendly:
            txt = friendly[0] if isinstance(friendly, tuple) else friendly
            steady = friendly[1] if isinstance(friendly, tuple) else False
            self.set_status(txt, self.theme.green if steady else None)
            if steady:
                self.progress.hide()
            else:
                self._show_bar_busy()

    def _show_bar_busy(self):
        self.progress.show()
        self.progress.setRange(0, 0)  # indeterminate

    def set_progress(self, got, total):
        """Show a byte count against a total, both of them 64-bit.

        A Minecraft package is 2.3 GiB and neither a Qt `int` nor a
        QProgressBar holds that. The counts used to be handed straight to
        both: PySide6 wrapped the total into a negative 32-bit int, `max(1,
        total)` turned that into 1, and the status line read the download out
        as `100 * got` — "Downloading Minecraft…  24346886100%" (#216). The
        bar beneath it stayed empty for the whole download, because a value
        outside a QProgressBar's range is not clamped, it is ignored.
        """
        got, total = int(got), int(total)
        if total <= 0:
            # Nothing to measure against: sweep rather than invent a figure.
            self._show_bar_busy()
            return
        got = min(max(got, 0), total)
        self.progress.show()
        self.progress.setRange(0, BAR_STEPS)
        self.progress.setValue(BAR_STEPS * got // total)
        self.set_status(f"Downloading Minecraft…  {100 * got // total}%")

    def end_progress(self):
        self.progress.hide()

    # ------------------------------------------------------------ version picker
    def _wire_version_picker(self):
        self.version_popup = VersionPicker(self)
        self.version_popup.picked.connect(self.set_version)
        self.version_popup.refresh_requested.connect(
            self._refresh_versions_from_picker)
        self.version_popup.new_install_requested.connect(
            self._open_new_installation)

    def _open_new_installation(self):
        self.open_installations()
        if hasattr(self.installations_page, "open_new_install_dialog"):
            QTimer.singleShot(0, self.installations_page.open_new_install_dialog)

    def _installed_labels(self):
        """The picker labels whose build is on disk right now (#376).

        Read from the game folders rather than from the catalogue loaded at
        startup, so a build downloaded since then is marked too.
        """
        on_disk = {}
        marked = set()
        for label, version in zip(self.ui_state.get("labels") or [],
                                  self.ui_state.get("versions") or []):
            edition_id = _version_edition_id(version)
            if edition_id not in on_disk:
                try:
                    on_disk[edition_id] = installed_versions(edition_id)
                except Exception:
                    on_disk[edition_id] = None
            builds = on_disk[edition_id]
            if (version["tag"] in builds if builds is not None
                    else version.get("installed")):
                marked.add(label)
        return marked

    def open_picker(self):
        all_labels = [l for l, v in zip(self.ui_state.get("labels") or [],
                                         self.ui_state.get("versions") or [])
                      if self._edition_matches(v)]
        if not all_labels:
            return
        installed = self._installed_labels()
        # Show ONLY already-installed versions in the Play bar selector;
        # new versions are installed from the Installations page.
        shown = [l for l in all_labels if l in installed]
        if not shown:
            shown = [all_labels[0]]
        self.version_popup.set_labels(
            shown, self.ver_label.text(), installed, latest_label=all_labels[0]
        )
        self.version_popup.setFixedWidth(max(264, self.ver_field.width()))
        self.version_popup.show_above(self.ver_field)

    def set_version(self, label):
        self.version_popup.close()
        self.ver_label.setText(label)
        self._update_selected_chip()

    def _checked_edition_id(self):
        for edition_id, button in getattr(self, "edition_buttons", {}).items():
            if button.isChecked():
                return edition_id
        return "release"

    def _edition_matches(self, v, wanted=None):
        return _version_edition_id(v) == (wanted or self._checked_edition_id())

    def select_edition(self, edition_id):
        self.settings = load_settings()
        self.settings["show_betas"] = edition_id == "preview"
        self.settings["ui_edition"] = edition_id
        save_settings(self.settings)
        matches = [l for l, v in zip(self.ui_state.get("labels") or [],
                                      self.ui_state.get("versions") or [])
                   if self._edition_matches(v, edition_id)]
        if matches:
            self.set_version(matches[0])
        else:
            self.selected_chip.setText("")

    def _update_selected_chip(self):
        lab = self.ver_label.text()
        if not lab or lab == "Loading…":
            self.selected_chip.setText("")
            return
        picked = self.selected_version()
        edition_id = (_version_edition_id(picked) if picked else
                      ("preview" if "BETA" in lab else "release"))
        is_beta = edition_id == "preview"
        self.settings = load_settings()
        changed = False
        if self.settings.get("ui_is_beta") != is_beta:
            self.settings["ui_is_beta"] = is_beta
            changed = True
        # What the picker shows is a shortened label -- "26.44" for
        # 1.26.44.3 -- and what gets saved has to be the build itself. Saving
        # the label named no build anything could find: setup answered "no
        # longer listed" and installed the newest instead, so a launcher
        # restarted after playing an older build quietly downloaded another
        # 2.5 GB of game nobody had asked for (#214).
        display = lab.split("  ")[0]
        cur_mc_ver = picked["tag"] if picked else display
        if self.settings.get("mc_version") != cur_mc_ver:
            self.settings["mc_version"] = cur_mc_ver
            changed = True
        if picked and self.settings.get("ui_edition") != edition_id:
            self.settings["ui_edition"] = edition_id
            changed = True
        if changed:
            save_settings(self.settings)
        suffix = ("  ·  BETA" if is_beta
                  else "  ·  EDU" if edition_id == "education" else "")
        self.selected_chip.setText(f"  {display}{suffix}  ")
        if getattr(self, "ver_sub_label", None) is not None:
            if is_beta:
                self.ver_sub_label.setText("Preview build")
            elif edition_id == "education":
                self.ver_sub_label.setText("Education edition")
            elif edition_id == "uwp":
                self.ver_sub_label.setText("UWP build")
            else:
                self.ver_sub_label.setText("Bedrock release")
        self.edition_buttons.get(edition_id, self.stable_btn).setChecked(True)
        self._sync_edition_rail(edition_id)
        if self.theme.beta != is_beta:
            self.theme.beta = is_beta
            self.apply_theme()
        cur_kill = self.ui_state.get("busy")
        self.play_btn.setToolTip(f"{'Kill' if cur_kill else 'Play'} {display}")
        if self._network_started:
            self.refresh_hero_artwork(cur_mc_ver, is_beta=is_beta)

    def selected_version(self):
        lab = self.ver_label.text()
        if not self.ui_state["versions"] or not lab:
            return None
        labels = [_version_label(v)
                  for v in self.ui_state["versions"]]
        try:
            idx = labels.index(lab)
            return self.ui_state["versions"][idx]
        except ValueError:
            return None

    def refresh_versions(self, ignore_cache=False, on_done=None):
        def work():
            # Always fetch the full catalogue, stable and preview alike.
            # Which edition is *shown* is a purely client-side filter
            # (_edition_matches / open_picker / select_edition all filter
            # self.ui_state["versions"] after the fact) -- this only runs
            # once per app launch, so gating the fetch itself by the
            # currently-saved show_betas left the other edition's versions
            # never loaded for the rest of the session. That's what made
            # Preview un-selectable after a restart that happened to land
            # on Stable: the version list was fetched with
            # include_beta=False and never refetched, so no amount of
            # clicking "Preview" afterward could produce a match.
            editions = list_editions(include_beta=True)
            versions = []
            for ed in editions:
                # Per edition, so one catalogue being unreachable costs that
                # edition and not the whole picker. Without this a Preview
                # outage left the player with no Stable builds either.
                try:
                    builds = list_versions(ed["id"], ignore_cache=ignore_cache)
                except Exception as exc:
                    log._LOG_SINK(f"xx versions for {ed['id']}: {exc}")
                    continue
                for b in builds:
                    versions.append({"tag": b["version"], "beta": ed.get("beta", False),
                                      "edition": ed, "installed": b.get("installed", False),
                                      "build": b.get("build")})
            return versions

        if ignore_cache:
            self.version_popup.refresh_btn.setEnabled(False)

        def done(versions):
            if ignore_cache and _alive(self.version_popup):
                self.version_popup.refresh_btn.setEnabled(True)
            self._on_versions_loaded(versions)
            if on_done is not None:
                on_done()

        def failed(exc):
            if ignore_cache and _alive(self.version_popup):
                self.version_popup.refresh_btn.setEnabled(True)
            log._LOG_SINK(f"xx versions: {exc}")
            if on_done is not None:
                on_done()

        worker = Worker(work)
        worker.done.connect(done)
        worker.failed.connect(failed)
        if not self._start_worker("versions", worker) and ignore_cache \
                and _alive(self.version_popup):
            # Already fetching (e.g. the once-per-launch load is still in
            # flight) -- nothing will call done()/failed() to undo the
            # disable above, so undo it here instead of leaving the button
            # stuck.
            self.version_popup.refresh_btn.setEnabled(True)
            if on_done is not None:
                on_done()

    def _refresh_versions_from_picker(self):
        """The picker's ↻: re-check the build index past its 12-hour cache.

        Reached by someone who knows a build is out and does not see it yet
        -- the ordinary path only fetches once per launch (see
        refresh_versions), so without this the only way to see a build that
        appeared since was to restart the app after the cache expired.
        """
        self.refresh_versions(ignore_cache=True)

    def _on_versions_loaded(self, versions):
        if not _alive(self) or not _alive(self.ver_label):
            return
        if not versions:
            log._LOG_SINK("xx no versions loaded")
            return
        self.ui_state["versions"] = versions
        labels = [_version_label(v)
                  for v in versions]
        self.ui_state["labels"] = labels
        if _alive(self.version_popup) and self.version_popup.isVisible():
            current = self.version_popup.list.currentItem()
            current_label = current.text() if current else self.ver_label.text()
            open_labels = [l for l, v in zip(labels, versions)
                           if self._edition_matches(v)]
            installed = self._installed_labels()
            shown = [l for l in open_labels if l in installed]
            if not shown and open_labels:
                shown = [open_labels[0]]
            self.version_popup.set_labels(
                shown, current_label, installed,
                latest_label=open_labels[0] if open_labels else None,
            )
        self.ver_label.setText(
            labels[self._saved_version_index(versions)])
        self._update_selected_chip()

    @staticmethod
    def _saved_version_index(versions):
        """Which build the saved selection means; the newest when none does.

        Matched on the build tag, because that is what a selection is. Two
        older shapes still turn up in a settings file written by an earlier
        release and both keep working: the shortened label the chip used to
        save ("26.44"), and a partial version. Falling through to the newest
        build is the part that has to be rare -- it is a silent 2.5 GB
        download the next time PLAY is pressed.
        """
        settings = load_settings()
        wanted = (settings.get("mc_version") or "").strip()
        if not wanted:
            return 0
        # Every title the Store alone serves has the same tag ("current"),
        # so the edition picks between them; then the tag alone, as before.
        edition = (settings.get("ui_edition") or settings.get("mc_edition")
                   or "").strip()
        for index, version in enumerate(versions):
            if version["tag"] == wanted and edition and \
                    _version_edition_id(version) == edition:
                return index
        for index, version in enumerate(versions):
            if version["tag"] == wanted:
                return index
        for index, version in enumerate(versions):
            if (version["tag"].startswith(wanted + ".")
                    or format_display_version(version["tag"],
                                              version["beta"]) == wanted):
                return index
        return 0

    # ------------------------------------------------------------ profile menu
    def _wire_profile_menu(self):
        self.profile_popup = ProfileMenu(self)
        self.profile_popup.switch.connect(self._switch_profile_target)
        self.profile_popup.new_window.connect(lambda p: open_profile_window(p))
        self.profile_popup.create_profile.connect(self._prompt_create_profile)
        self.profile_popup.manage.connect(self._open_profile_manager)

    def open_profile_menu(self):
        info = current_profile_info()
        self.profile_popup.rebuild(list_profiles(), info.get("path"))
        self.profile_popup.setFixedWidth(max(260, self.prof_card.width()))
        self.profile_popup.show_above(self.prof_card)

    def _profile_switch_blocked(self) -> bool:
        if self.ui_state.get("launch_active"):
            self.warn_box("Minecraft is running",
                "Close Minecraft first and wait for the game to exit before "
                "switching profiles in this window.\n\nAnother profile can "
                "play at the same time: start it from the Profiles page, or "
                "open it in a second launcher window with \"New window\".")
            return True
        if self.ui_state.get("busy"):
            self.warn_box("Operation in progress",
                "Wait for the current preparation task to finish before "
                "switching profiles.")
            return True
        return False

    def _switch_profile_target(self, profile_path):
        self.profile_popup.close()
        if self._profile_switch_blocked():
            return
        self.close()
        relaunch_with_profile(profile_path)

    def _prompt_create_profile(self):
        self.profile_popup.close()
        if self.ui_state.get("busy") and not self.ui_state.get("launch_active"):
            self.warn_box("Operation in progress",
                "Wait for the current preparation task to finish before "
                "creating a profile.")
            return
        name, ok = OreInputDialog.getText(self, "Create account profile",
            "Profile name (each profile has its own Xbox login, prefix and worlds):")
        if not ok or not name.strip():
            return
        name = name.strip()
        try:
            profile_dir = create_profile(name)
            if profile_shortcuts_supported():
                try:
                    write_profile_shortcut(name, profile_dir=profile_dir)
                except Exception:
                    pass
            if self.ui_state.get("launch_active"):
                if self.question_box("Profile Created",
                        f"Profile '{name}' was created successfully.\n\n"
                        "Minecraft is currently running, so this window can't "
                        "switch now. Open the new profile in a new window?"):
                    open_profile_window(profile_dir)
            else:
                self._switch_profile_target(profile_dir)
        except Exception as exc:
            self.error_box("Account profile", str(exc))

    def _prompt_create_profile_and_refresh(self):
        self._prompt_create_profile()
        if self.stack.currentWidget() is self.profiles_page:
            self.refresh_profiles()

    def _open_profile_manager(self):
        self.profile_popup.close()
        self.toggle_profiles()
        self.prof_label.setText(current_profile_name())
        self.prof_card.setToolTip(f"Profile: {current_profile_name()}")

    # ------------------------------------------------------------ accounts
    def _refresh_account_row(self, phase):
        """Record where the online sign-in stands, then redraw both places
        that show it. Kept as the single entry point the auth callbacks and
        the sign-in flow already call."""
        self._acct_mode = {
            "in": "out", "auth": "cancel", "refused": "relink",
        }.get(phase, "in")
        if phase != "auth":
            self._acct_confirm = False
        self._refresh_accounts()

    def _online_state(self):
        """(dot colour, status line, button label, danger) for the unified
        Play online entry."""
        mode = getattr(self, "_acct_mode", "in")
        red = self.theme.red
        if mode == "loading":
            return self.theme.gold, "Starting sign-in…", "Loading…", None
        if mode == "out":                      # signed in; the action is out
            gt = msa_gamertag()
            return (self.theme.green,
                    f"Signed in as {gt}" if gt else "Signed in",
                    "Sign out?" if self._acct_confirm else "Sign out",
                    red if self._acct_confirm else None)
        if mode == "cancel":                   # a device code is on screen
            return (self.theme.gold, "Waiting for the sign-in to finish…",
                    "Cancel?" if self._acct_confirm else "Cancel",
                    red if self._acct_confirm else None)
        if mode == "relink":
            return (self.theme.gold,
                    "Microsoft refused the saved sign-in",
                    "Sign in again", None)
        return self.theme.sub, "Offline", "Sign in", None

    def _store_state(self):
        """Ownership / download status (3 states: Offline / Not owned / Signed in).

        Never displays a Sign out button here — unified sign-in & sign-out live
        on Play online above.
        """
        if self.ui_state.get("store_login_active"):
            return (self.theme.gold, "Verifying ownership in Microsoft Store…",
                    "Cancel?" if self._store_confirm else "Cancel",
                    self.theme.red if self._store_confirm else None)
        try:
            from . import xodus
            linked = xodus.signed_in()
        except Exception:
            linked = False
        online_in = getattr(self, "_acct_mode", "in") == "out"
        if linked:
            return (self.theme.green,
                    "Signed in · Ready to download" if online_in
                    else "Owned · Ready to download",
                    None, None)
        if online_in:
            return (self.theme.gold, "Not owned (Store not verified)",
                    "Verify", None)
        return self.theme.sub, "Offline", None, None

    def _refresh_accounts(self):
        """Redraw the top-left account card and popup in 3 clear states:
        Offline / Not owned / Signed in."""
        if not _alive(self) or not _alive(self.acct_dot):
            return
        online_dot, online_status, online_action, online_danger = self._online_state()
        store_dot, store_status, store_action, store_danger = self._store_state()

        mode = getattr(self, "_acct_mode", "in")
        online_in = mode == "out"
        store_ok = store_dot == self.theme.green
        signing_in = (mode in ("loading", "cancel")
                      or bool(self.ui_state.get("store_login_active")))

        if online_in and store_ok:
            pill_dot = self.theme.green
            sub_text = "Signed in"
        elif online_in:
            pill_dot = self.theme.gold
            sub_text = "Not owned"
        elif signing_in:
            pill_dot = self.theme.gold
            sub_text = "Signing in…"
        else:
            pill_dot = self.theme.sub
            sub_text = "Offline"

        self.acct_dot.setStyleSheet(f"color:{pill_dot};")
        if getattr(self, "acct_avatar", None) is not None:
            self.acct_avatar.set_dot_color(pill_dot)
        gt = msa_gamertag() if online_in else None
        self.acct_text.setText(
            gt or ("Signing in…" if signing_in else "Sign in"))
        if getattr(self, "acct_sub_label", None) is not None:
            self.acct_sub_label.setText(sub_text)
        self.acct_card.setToolTip(
            f"Play online: {online_status}\nDownload Minecraft: {store_status}")

        menu = getattr(self, "accounts_menu", None)
        if _alive(menu):
            menu.online.show_state(online_dot, online_status, online_action,
                                    online_danger)
            menu.download.show_state(store_dot, store_status, store_action,
                                      store_danger)

    def _wire_accounts_menu(self):
        self.accounts_menu = AccountsMenu(self)
        self.accounts_menu.xbox.connect(self.acct_click)
        self.accounts_menu.store.connect(self.store_click)
        self.accounts_menu.set_theme(self.theme)

    def open_accounts_menu(self):
        self._refresh_accounts()
        self.accounts_menu.setFixedWidth(max(360, self.acct_card.width()))
        self.accounts_menu.fit_height()
        self.accounts_menu.show_below(self.acct_card)

    def disarm_account_confirms(self):
        """Called when the menu hides: a confirmation must never outlive the
        menu that was asking for it.

        Redraws rather than only clearing the flags, so the rows are already
        back to "Sign out" the moment the menu closes instead of the next time
        it happens to be opened.
        """
        if not _alive(self):
            return
        if not (self._acct_confirm or self._store_confirm):
            return
        self._acct_confirm = False
        self._store_confirm = False
        self._refresh_accounts()

    # ---------------------------------------------------------- online account
    def acct_click(self):
        mode = getattr(self, "_acct_mode", "in")
        if mode == "loading":
            # The device-code request is already in flight. Without this a
            # second click starts a second one, and the player is handed two
            # codes for the same sign-in.
            return
        if mode == "out":
            if self._acct_confirm:
                self.na.stop()
                try:
                    msa_logout()
                except BolError as exc:
                    warn(str(exc))
                # Unified sign-out: also unlink the Store session if linked.
                try:
                    from . import xodus
                    if xodus.signed_in():
                        self._unlink_store_account()
                except Exception:
                    pass
                self._acct_confirm = False
                self._refresh_account_row("in" if msa_signed_in() else "out")
            else:
                self._acct_confirm = True
                self._refresh_accounts()
        elif mode == "cancel":
            if self._acct_confirm:
                self.na.stop()
                self.ui_state.pop("play_after_signin", None)
                self._acct_confirm = False
                self._refresh_account_row("in" if msa_signed_in() else "out")
                if getattr(self, "_auth_dialog", None) and _alive(self._auth_dialog):
                    self._auth_dialog.close()
            else:
                self._acct_confirm = True
                self._refresh_accounts()
        else:
            if mode == "relink":
                # The token file exists but Microsoft has rejected the token
                # inside it. NativeAuth deliberately refuses to start over an
                # existing token, so retire that account generation before
                # asking for a fresh device code. The Store/download account
                # is separate and is not touched here.
                try:
                    msa_logout()
                except BolError as exc:
                    warn(str(exc))
                    return
            self._acct_mode = "loading"
            self._refresh_accounts()
            threading.Thread(
                target=lambda: self.na.start(
                    self._auth_bridge.auth.emit,
                    self._auth_bridge.online.emit,
                    on_window=self._auth_bridge.window.emit,
                    on_failed=self._auth_bridge.failed.emit),
                daemon=True).start()

    # ---------------------------------------------------------- download account
    def store_click(self):
        if self.ui_state.get("store_login_active"):
            if self._store_confirm:
                self._store_confirm = False
                self._cancel_store_login()
            else:
                self._store_confirm = True
                self._refresh_accounts()
            return
        from . import xodus
        if not xodus.signed_in():
            self.accounts_menu.close()
            self._link_store_account()
            return

    def _unlink_store_account(self):
        from . import xodus
        w = Worker(xodus.logout)
        w.done.connect(lambda _r: _alive(self) and self._refresh_store_row())
        w.failed.connect(lambda e: _alive(self) and self.error_box(
            "Microsoft Store account", e))
        self._start_worker("store-account", w)

    # How long a sign-in may sit there before the launcher says something
    # about it. Microsoft's page is normally through in well under this; past
    # it, the window of issue #214 looks exactly like a window someone simply
    # has not finished typing into, and only one of the two has anything the
    # launcher can suggest.
    _STORE_LOGIN_HINT_MS = 120_000

    def _link_store_account(self, then=None):
        """Run the download's Microsoft sign-in from wherever it was asked for.

        Xodus opens its own webview window and can take a while, so the
        launcher says what it is waiting for rather than looking idle. `then`
        is whatever needed the account in the first place -- PLAY, usually,
        which resumes on its own once it is there instead of making the player
        press it again.
        """
        if self.ui_state.get("store_login_active"):
            # Returning quietly here is how a sign-in that never finished
            # turned every later attempt into a button that does nothing
            # (#214): the window is already open, somewhere, and saying so is
            # the only thing that leads anywhere.
            self._store_login_already_open()
            return
        from . import xodus
        self.ui_state["store_login_active"] = True
        self._refresh_store_row()
        self.set_status("Finish the Microsoft sign-in in the window that opens…")
        self._show_bar_busy()
        # Only the hint armed by *this* sign-in may fire: a second one
        # started later must not be talked about by the first one's timer.
        token = self.ui_state["store_login_token"] = (
            self.ui_state.get("store_login_token", 0) + 1)
        QTimer.singleShot(self._STORE_LOGIN_HINT_MS,
                          lambda: self._store_login_slow(token))

        def settled():
            self.ui_state["store_login_active"] = False
            self._store_confirm = False
            if not _alive(self):
                return False
            self.end_progress()
            self._refresh_store_row()
            return True

        def finished(_result):
            if not settled():
                return
            self.set_status("Microsoft account linked.", self.theme.green)
            if then:
                then()

        def failed(message):
            from .xodus import LOGIN_CANCELLED_MESSAGE
            cancelled = message == LOGIN_CANCELLED_MESSAGE
            if not settled():
                return
            if cancelled:
                # Asked for, from the row that says "Cancel": reporting it in
                # a box the player has to dismiss would be the launcher
                # complaining about being obeyed.
                self.set_status("Microsoft sign-in cancelled.", self.theme.gold)
                return
            self.set_status("Microsoft account not linked.", self.theme.red)
            self.error_box("Microsoft account", message[:2000])

        w = Worker(xodus.login)
        w.done.connect(finished)
        w.failed.connect(failed)
        if not self._start_worker("store-account", w):
            self.ui_state["store_login_active"] = False
            self.end_progress()

    def _store_login_already_open(self):
        """Say where the sign-in that is already running went."""
        box = self._box(QMessageBox.Warning, "Sign-in already open",
                        "A Microsoft sign-in window is already open for the "
                        "Minecraft download.\n\nFinish it, or close it — if "
                        "it is stuck on a page that never stops loading, "
                        "cancel it here and start it again.")
        cancel = box.addButton("Cancel the sign-in", QMessageBox.DestructiveRole)
        box.addButton("Keep waiting", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is cancel:
            self._cancel_store_login()

    def _store_login_slow(self, token):
        """Nothing has failed, but the window has been up a long time."""
        if not _alive(self) or not self.ui_state.get("store_login_active"):
            return
        if self.ui_state.get("store_login_token") != token:
            return
        self.set_status(
            "Still waiting for the Microsoft sign-in. If its window is stuck "
            "loading, cancel it from the account menu and try again.",
            self.theme.gold)

    def _cancel_store_login(self):
        """Close the sign-in window from the launcher.

        xodus.cancel_login() signals the whole webview process group and
        waits for it, so it runs off the UI thread; the login worker's own
        failed() reports the cancellation once the process is gone.
        """
        from . import xodus
        self.set_status("Closing the Microsoft sign-in window…", self.theme.gold)
        w = Worker(xodus.cancel_login)
        w.done.connect(lambda closed: _alive(self)
                       and self._store_login_cancel_done(closed))
        self._start_worker("store-cancel", w)

    def _store_login_cancel_done(self, closed):
        """Clear the waiting state when there was no process left to close.

        Normally the login worker's failed() does this, on its way out of a
        process that has just been signalled. A flag left set with nothing
        running behind it is the state that makes every later sign-in a
        button that does nothing, so it is cleared here too.
        """
        if closed or not self.ui_state.get("store_login_active"):
            return
        self.ui_state["store_login_active"] = False
        self._store_confirm = False
        self.end_progress()
        self._refresh_store_row()
        self.set_status("Microsoft sign-in cancelled.", self.theme.gold)

    def _offer_store_account_link(self, reason="",
                                   title="Sign in to download Minecraft",
                                   action="Sign in", decline="Not now"):
        """Offer the download's sign-in where it is actually missed.

        A choice that is really an action reads far better under its own name
        than under "Yes", which makes the player re-read the question to work
        out what "Yes" is about to do. Returns True only when they asked to
        sign in now.
        """
        box = self._box(QMessageBox.Question, title,
                        (f"{reason}\n\n" if reason else "") + STORE_LINK_EXPLAINER)
        no = box.addButton(decline, QMessageBox.RejectRole)
        yes = box.addButton(action, QMessageBox.AcceptRole)
        box.setDefaultButton(yes)
        box.exec()
        return box.clickedButton() is not no

    def _offer_download_sign_in(self, then=None):
        """Chain the download's sign-in onto the one just completed.

        Two sign-ins is the shape of the system rather than a choice, and
        asking for the second here keeps them together, while the player is
        still in the middle of signing in. Returns True when a sign-in was
        started, so a caller waiting to do something afterwards knows whether
        to wait for ``then`` or to carry on itself.
        """
        from . import xodus
        if self.ui_state.get("store_login_active") or xodus.signed_in():
            return False
        if self._offer_store_account_link(
                "You are signed in for playing online. Minecraft itself is "
                "downloaded with a second, separate sign-in.",
                title="One more sign-in"):
            self._link_store_account(then=then)
            return True
        return False

    def _offer_online_sign_in(self, signed_out_by_update=False):
        """PLAY was pressed with no account for online play.

        Nothing has failed -- offline is a real way to play -- so this warns
        rather than blocks. It exists because the sign-in people remember
        doing is the download's, which happens on its own at PLAY; the online
        one never does, and its absence used to show up only inside the game,
        as Realms and servers quietly missing (#240).

        ``signed_out_by_update`` words it for an account an earlier version
        linked, which this one signs out once (#386, #396).

        Returns "signin" or "play".
        """
        if signed_out_by_update:
            box = self._box(QMessageBox.Warning, "Sign in again to play online",
                            UPDATE_SIGNED_OUT_EXPLAINER)
        else:
            box = self._box(QMessageBox.Warning,
                            "Not signed in for online play",
                            OFFLINE_PLAY_EXPLAINER)
        again = QCheckBox("Don't warn me again")
        box.setCheckBox(again)
        # RejectRole so Escape lands here too: dismissing the warning leaves
        # the launcher doing what it did before the warning existed.
        box.addButton("Play offline", QMessageBox.RejectRole)
        sign = box.addButton("Sign in", QMessageBox.AcceptRole)
        box.setDefaultButton(sign)
        box.exec()
        if again.isChecked():
            self._save_setting("warn_offline_play", False)
        # Anything other than the explicit "Sign in" -- including a dismissal
        # with no button at all -- leaves PLAY doing what it has always done.
        return "signin" if box.clickedButton() is sign else "play"

    def _online_sign_in_settled(self):
        """Whether PLAY may go ahead now.

        False means the warning sent the player to the sign-in instead, and
        PLAY resumes on its own once that finishes.
        """
        if msa_signed_in():
            return True
        signed_out_by_update = msa_signed_out_by_update()
        # The update's sign-out is told once even to a player who turned this
        # warning off: they did so while playing offline on purpose, not to
        # find their account's skin packs missing in-game one day (#396).
        tell_update = (signed_out_by_update
                       and not self.settings.get(UPDATE_SIGNOUT_TOLD, False))
        if not tell_update and not self.settings.get("warn_offline_play", True):
            return True
        if getattr(self, "_acct_mode", "in") in ("loading", "cancel"):
            # A device code is already in flight or on screen; warning about
            # the sign-in the player is in the middle of doing helps nobody.
            return True
        if tell_update:
            self._save_setting(UPDATE_SIGNOUT_TOLD, True)
        if self._offer_online_sign_in(
                signed_out_by_update=signed_out_by_update) == "play":
            return True
        self.ui_state["play_after_signin"] = True
        if _alive(getattr(self, "accounts_menu", None)):
            self.accounts_menu.close()
        self.acct_click()
        return False

    def _on_auth(self, url, code):
        # Reached via AuthBridge.auth, already queued onto the UI thread.
        if not _alive(self):
            return
        self._refresh_account_row("auth")
        self._code_dialog(url, code)

    def _on_auth_window(self):
        # Reached via AuthBridge.window: the sign-in window is up, and the
        # button offers to cancel it while it is.
        if not _alive(self):
            return
        self._refresh_account_row("auth")

    def _on_auth_failed(self):
        # Reached via AuthBridge.failed: the window was closed or Microsoft
        # refused. Without this the button stayed on "Loading…", which
        # ignores clicks, until the launcher was restarted.
        if not _alive(self):
            return
        self.ui_state.pop("play_after_signin", None)
        self._refresh_account_row("in" if msa_signed_in() else "out")

    def _on_online(self):
        # Reached via AuthBridge.online, already queued onto the UI thread.
        if not _alive(self):
            return
        # Read before closing the dialog below: closing it runs the same
        # teardown a cancel does, which withdraws a pending PLAY.
        resume = bool(self.ui_state.pop("play_after_signin", False))
        self._refresh_account_row("in")
        if getattr(self, "_auth_dialog", None) and _alive(self._auth_dialog):
            self._auth_dialog.close()
        self._warm_xbox_preauth()
        # Ask for the second sign-in while the player is still in the middle
        # of signing in, rather than letting them find out at PLAY.
        started = self._offer_download_sign_in(then=self.do_play if resume else None)
        # PLAY was what asked for this sign-in, so finish what it started --
        # unless the download's sign-in is now running, which will do it.
        if resume and not started:
            self.do_play()

    def _on_refreshed(self):
        # Reached via AuthBridge.refreshed, emitted from the raw worker
        # thread inside _warm_xbox_preauth. This has to be a real bound
        # method (not a lambda) connected here: a plain lambda has no
        # owning QObject, so Qt/PySide can't resolve a receiver thread for
        # it and silently falls back to invoking it directly on whichever
        # thread calls emit() -- i.e. back on the worker thread, touching
        # widgets off the UI thread. A bound method of this QObject gives
        # Qt a real receiver thread to marshal the call onto.
        if not _alive(self):
            return
        self._refresh_account_row("in")

    def _on_refused(self):
        """Show that a present token is not necessarily a usable sign-in."""
        if not _alive(self):
            return
        self._refresh_account_row("refused")

    def _warm_xbox_preauth(self):
        """Mint the Xbox token chain now rather than at PLAY.

        launch.py calls xbl_preauth again on its own, so nothing breaks
        without this -- but a still-fresh cache from here is what lets that
        call skip its network round trip, moving the whole SISU/XSTS chain
        off PLAY and into the moment the player is already waiting on a
        sign-in. It also settles the account row: the row goes green on the
        MSA token alone, and only this says whether Xbox agreed.
        """
        def work():
            from .auth import (
                account_epoch_is_current, msa_app_id, msa_refresh_result,
                msa_save_for_account_epoch, msa_session_snapshot, xbl_preauth)
            try:
                token, epoch = msa_session_snapshot()
                if not token:
                    return
                app_id = msa_app_id(self.settings.get("game_dir"))
                fresh, error = msa_refresh_result(
                    token.get("refresh_token"), client_id=app_id)
                if not fresh:
                    # A transport failure raises and follows the best-effort
                    # path below. Only Microsoft's explicit invalid_grant
                    # means this account needs a fresh device-code sign-in;
                    # transient service errors must not sign the player out.
                    if (error == "invalid_grant"
                            and account_epoch_is_current(epoch)):
                        self._auth_bridge.refused.emit()
                    return
                # Microsoft may rotate refresh tokens. The old warm-up threw
                # that replacement away, so a later launch could find only a
                # revoked token even though the GUI still looked signed in.
                # Save it under the same logout generation before continuing.
                saved = {"refresh_token": fresh["refresh_token"],
                         "obtained": int(time.time())}
                if fresh.get("device_rps"):
                    saved["device_rps"] = fresh["device_rps"]
                if not msa_save_for_account_epoch(saved, epoch):
                    return
                if xbl_preauth(fresh.get("access_token"), epoch,
                               device_rps=fresh.get("device_rps"),
                               client_id=app_id):
                    # Runs on the raw worker thread started below, which has
                    # no Qt event loop -- go through AuthBridge rather than
                    # QTimer.singleShot (see AuthBridge docstring).
                    self._auth_bridge.refreshed.emit()
            except Exception:
                # Best-effort warm-up: PLAY re-runs the whole chain and is
                # where a real failure has to be reported, with its
                # diagnostic attached.
                pass

        threading.Thread(target=work, daemon=True).start()

    def _code_dialog(self, url, code):
        full_url = f"https://login.live.com/oauth20_remoteconnect.srf?otc={code}"
        dlg = QDialog(self)
        dlg.setObjectName("Root")
        dlg.setMinimumWidth(420)
        self._auth_dialog = dlg

        _frame, _tb, outer = wrap_ore_dialog(
            dlg, "Sign in to Microsoft", self.theme
        )

        def on_close():
            self.na.stop()
            self.ui_state.pop("play_after_signin", None)
            self._refresh_account_row("in" if msa_signed_in() else "out")
            dlg.close()
        dlg.finished.connect(lambda _r: on_close())

        head = QLabel("Sign in with Microsoft"); head.setObjectName("Title")
        outer.addWidget(head)
        sub = QLabel("Use the account that owns Minecraft.")
        sub.setObjectName("Sub")
        sub.setWordWrap(True)
        outer.addWidget(sub)

        card = QFrame(); card.setObjectName("Card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(18, 18, 18, 18)
        cv.setSpacing(12)

        step1 = QLabel("1. Open the sign-in page")
        step1.setStyleSheet("font-weight:700;")
        cv.addWidget(step1)
        cv.addWidget(btn("Open Microsoft sign-in \u2197",
                        lambda: subprocess.Popen(["xdg-open", full_url],
                                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
                        kind="primary", h=42))

        step2 = QLabel("2. Enter this code")
        step2.setStyleSheet("font-weight:700; margin-top:4px;")
        cv.addWidget(step2)

        code_pill = QFrame(); code_pill.setObjectName("Pill")
        code_v = QVBoxLayout(code_pill)
        code_v.setContentsMargins(14, 10, 14, 10)
        code_lbl = QLabel(code)
        code_lbl.setAlignment(Qt.AlignCenter)
        code_lbl.setStyleSheet("font-family: monospace; font-size: 30px; font-weight: 700; "
                                f"color: {self.theme.blue}; letter-spacing: 4px;")
        code_v.addWidget(code_lbl)
        cv.addWidget(code_pill)

        self._copy_btn = btn("Copy code", lambda: self._copy_signin_code(code), kind="ghost", h=32)
        cv.addWidget(self._copy_btn)

        outer.addWidget(card)

        waiting = QLabel("Waiting for you to finish signing in in your browser\u2026")
        waiting.setObjectName("Muted")
        waiting.setWordWrap(True)
        outer.addWidget(waiting)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_row.addWidget(btn("Cancel", dlg.close, kind="ghost", w=90, h=32))
        outer.addLayout(close_row)

        dlg.resize(420, 420)
        dlg.show()

    def _copy_signin_code(self, code):
        QApplication.clipboard().setText(code)
        if getattr(self, "_copy_btn", None):
            self._copy_btn.setText("Copied \u2713")
            QTimer.singleShot(1500, lambda: self._copy_btn.setText("Copy code"))

    # ------------------------------------------------------------ play / kill
    def do_play(self, *, editor=False, hidden=False):
        if self.ui_state["busy"]:
            return
        ver = self.selected_version()
        if ver is None:
            self.warn_box("No version selected", "Pick a Minecraft version first.")
            return
        if self.ui_state.get("store_login_active"):
            # The download needs the account that sign-in is for, so starting
            # it now buys one certain failure: setup gets as far as the
            # download, finds no account and stops. Three of those in a row
            # is what issue #214 was reported with.
            self._store_login_already_open()
            return
        # The Xbox sign-in is Bedrock's; Minecraft Education asks for its
        # own school or work account once it starts.
        xbox_live = (ver.get("edition") or {}).get("xbox_live", True)
        if xbox_live and not self._online_sign_in_settled():
            return
        if not self._preview_data_settled(ver):
            return
        self._set_busy(True)
        self.set_status("Preparing…")
        self._show_bar_busy()

        w = LaunchWorker(ver, editor=editor, hidden=hidden)
        w.progress.connect(self.set_progress)
        w.done.connect(self._play_finished)
        w.failed.connect(self._play_failed)
        w.fixable_failure.connect(self._play_failed_fixable)
        w.needs_store_signin.connect(self._store_signin_needed)
        w.close_window.connect(self._close_for_game)
        w.step_aside.connect(self._step_aside_for_game)
        w.come_back.connect(self._come_back_from_game)
        w.session_notice.connect(self._show_session_notice)
        w.cancelled.connect(self._play_cancelled)
        self.ui_state["launch_active"] = True
        if not self._start_worker("play", w):
            # The previous launch thread is still on its way out. Leaving the
            # window busy would leave PLAY a KILL button with nothing to kill.
            self.ui_state["launch_active"] = False
            self.end_progress()
            self._set_busy(False)

    def _preview_data_settled(self, ver) -> bool:
        """Ask, the first time, whether Preview starts from the stable game's
        worlds. False when the player closed the question instead.

        Preview keeps a data folder of its own -- Mojang's choice, so that a
        world it upgrades never reaches the stable game -- and without this
        the first Preview launch looked like every world, setting and server
        had gone. The launch makes the copy; this only records a no.
        """
        if ((ver.get("edition") or {}).get("id") != "preview"
                or not saves.preview_copy_pending()):
            return True
        box = self._box(
            QMessageBox.Question, "Bring your worlds to Preview?",
            "Minecraft Preview keeps its own worlds, settings and servers, "
            "apart from Minecraft's, and has none yet.\n\n"
            "Copy yours into it? Minecraft keeps the originals: a world "
            "Preview opens is upgraded to a version Minecraft does not have "
            "yet, so the two never share one.")
        copy = box.addButton("Copy my worlds", QMessageBox.AcceptRole)
        empty = box.addButton("Start Preview empty", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(copy)
        box.exec()
        if box.clickedButton() is empty:
            saves.keep_preview_separate()
            return True
        return box.clickedButton() is copy

    def _show_session_notice(self, message):
        title = session_notice_title(message)
        if self.ui_state.get("window_gone"):
            desktop_notify(message[:400], title)
            return
        self.info_box(title, message)

    def _close_for_game(self):
        """The player asked for this in Settings ▸ General: the window goes
        for good the moment the game starts, while this process stays alive
        in the background to see the launch/session out."""
        if self.ui_state.get("window_gone"):
            return
        self.ui_state["window_gone"] = True
        self.na.stop()
        self._force_close = True
        self.close()

    def _step_aside_for_game(self):
        """Single-window sessions (e.g. Steam Game Mode) show one window at
        a time, so hide instead of closing; ``_come_back_from_game`` restores it."""
        if self.ui_state.get("stepped_aside"):
            return
        self.ui_state["stepped_aside"] = True
        self.hide()

    def _come_back_from_game(self):
        if not self.ui_state.get("stepped_aside"):
            return
        self.ui_state["stepped_aside"] = False
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _play_finished(self, _result):
        self.ui_state["launch_active"] = False
        self.ui_state.pop("store_signin_offered", None)
        self.ui_state.pop("gpu_ack_resumed", None)
        if self.ui_state.get("window_gone"):
            QApplication.instance().quit()
            return
        self.set_status("Minecraft closed.")
        self.end_progress()
        self._set_busy(False)
        self._offer_pending_restart()

    def _play_failed_fixable(self, message):
        """A failure the player resolves from the message itself."""
        self._play_failed(message, report=False)

    def _kill_clicked(self):
        """KILL: stop the download PLAY is still on, or else the game (#202)."""
        worker = self._workers.get("play")
        if isinstance(worker, LaunchWorker) and worker.isRunning() \
                and worker.cancel():
            self.set_status("Stopping the download…", self.theme.gold)
            return
        kill_wine()

    def _play_cancelled(self, message):
        self.ui_state["launch_active"] = False
        self.ui_state.pop("store_signin_offered", None)
        log._LOG_SINK(f"!! {message}")
        if self.ui_state.get("window_gone"):
            QApplication.instance().quit()
            return
        self.end_progress()
        self._set_busy(False)
        self.set_status(message, self.theme.gold)
        self._offer_pending_restart()

    def _play_failed(self, message, report=True):
        self.ui_state["launch_active"] = False
        self.ui_state.pop("store_signin_offered", None)
        log._LOG_SINK(f"xx {message}")
        if self.ui_state.get("window_gone"):
            desktop_notify(message[:400], "Minecraft could not start")
            QApplication.instance().quit()
            return
        self.set_status("Minecraft could not start.", self.theme.red)
        self.end_progress()
        self._set_busy(False)
        # PLAY resumes by itself after an acknowledgement, once: should that
        # attempt be refused again, the refusal is shown as it is.
        resumed = self.ui_state.pop("gpu_ack_resumed", False)
        try:
            ack = gpu_crash_acknowledgement_status()
        except Exception:
            ack = None
        if ack and ack.can_acknowledge and not resumed:
            self._offer_gpu_ack(ack, prefix=message[:2000] + "\n\n",
                                 title="Minecraft could not start",
                                 then=self._play_again_after_ack)
        else:
            # With the way to report it one click away (see error_box).
            # With the way to report it one click away (see error_box), but
            # only for what the launcher may have got wrong.
            self.error_box("Minecraft could not start", message[:2000],
                           report=report)
        self._offer_pending_restart()

    def open_report(self, title="", comment=""):
        """The "Report a problem" window (bol.gui_report)."""
        from .gui_report import open_report_dialog
        return open_report_dialog(self, title=title or "",
                                  comment=comment or "")

    def _play_again_after_ack(self):
        """The player pressed PLAY and answered Yes: carry on with PLAY.

        Acknowledging used to end on a note saying PLAY would run its checks
        again, and nothing else; the player had to press PLAY a second time.
        Every check still runs on this attempt.
        """
        previous = self._workers.get("play")
        if previous is not None and previous.isRunning():
            # It emitted failed() as it returned, and the dialog in between
            # was modal: this is a matter of milliseconds.
            previous.wait(5000)
        self.ui_state["gpu_ack_resumed"] = True
        self.set_status("Acknowledged — starting Minecraft…")
        self.do_play()

    def _store_signin_needed(self, message):
        """PLAY got as far as the download and found no account for it.

        Reporting this as "Minecraft could not start" was true and useless:
        the player is told something failed, with nothing in the window to act
        on, and the account it means is not the one they signed into. Offer
        that account instead, and resume PLAY on its own once it is there.
        """
        self.ui_state["launch_active"] = False
        log._LOG_SINK(f"xx {message}")
        if self.ui_state.get("window_gone"):
            desktop_notify(message[:400], "Minecraft could not start")
            QApplication.instance().quit()
            return
        self.end_progress()
        self._set_busy(False)
        self.set_status("Microsoft sign-in needed to download Minecraft.",
                        self.theme.gold)
        if self.ui_state.pop("store_signin_offered", False):
            # PLAY already went through the sign-in once for this attempt and
            # the download still says there is no account. Offering the same
            # window again is the loop from issue #214, not a fix.
            self.error_box("Minecraft could not be downloaded", message[:2000])
        elif self._offer_store_account_link(message):
            self.ui_state["store_signin_offered"] = True
            self._link_store_account(then=self.do_play)
        self._offer_pending_restart()

    def _set_busy(self, on):
        self.ui_state["busy"] = on
        if on:
            self.play_btn.setObjectName("Kill")
            self.play_btn.setText("KILL")
            self.play_btn.clicked.disconnect()
            self.play_btn.clicked.connect(self._kill_clicked)
        else:
            self.play_btn.setObjectName("Play")
            self.play_btn.setText("PLAY")
            self.play_btn.clicked.disconnect()
            self.play_btn.clicked.connect(self.do_play)
        self.play_btn.style().unpolish(self.play_btn)
        self.play_btn.style().polish(self.play_btn)
        self.play_btn.update()

    def _offer_gpu_ack(self, ack_status, prefix="", title="Acknowledge previous GPU incident",
                       then=None):
        return _offer_gpu_incident_acknowledgement(
            self, ack_status, prefix=prefix, title=title, then=then)

    # ------------------------------------------------------------ settings / changelog toggles
    def toggle_settings(self):
        if self.stack.currentWidget() is self.settings_page:
            self.stack.setCurrentWidget(self.hero_page)
            self._nav_follow_page()
        else:
            self.stack.setCurrentWidget(self.settings_page)
            self._on_settings_tab(self.settings_tabs.currentIndex())
            self._nav_follow_page(self.settings_page)

    def toggle_changelog(self):
        if self.stack.currentWidget() is self.changelog_page:
            self.stack.setCurrentWidget(self.hero_page)
            self._nav_follow_page()
        else:
            self.stack.setCurrentWidget(self.changelog_page)
            self.load_changelogs()
            self._nav_follow_page(self.changelog_page)

    def _nav_follow_page(self, page=None):
        """Move the controller highlight onto the page just opened.

        Only when it is already showing: a page opened with the mouse must not
        make a focus ring appear out of nowhere. Without this the highlight
        would sit on the gear button it came from while the user looks at a
        panel full of controls it has not reached.
        """
        nav = getattr(self, "nav", None)
        if nav is None or not nav.is_showing():
            return
        if page is None:
            nav.move_to_entry()
        else:
            nav.enter(page)

    # ------------------------------------------------------------ settings page
    def _build_settings(self) -> QWidget:
        # Flat: the page title is above it and the menu is the way back, so
        # the tabs and their cards sit straight on the window.
        page = QFrame(); page.setObjectName("Page")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)

        tabs = QTabWidget()
        outer.addWidget(tabs, 1)

        tabs.addTab(self._scrollable(self._build_general_tab()), "General")
        tabs.addTab(self._scrollable(self._build_advanced_tab()), "Advanced")
        tabs.addTab(self._scrollable(self._build_tools_tab()), "Tools")
        self._network_tab = tabs.addTab(
            self._scrollable(self._build_network_tab()), "Network")
        self.settings_tabs = tabs
        tabs.currentChanged.connect(self._on_settings_tab)
        return page

    def _on_settings_tab(self, index):
        if index == getattr(self, "_network_tab", -1):
            self._refresh_network_status()

    def _scrollable(self, inner: QWidget) -> QScrollArea:
        area = OreScrollArea()
        area.setWidget(inner)
        return area

    def _build_general_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        appearance = card_section(v, "Appearance")
        theme_row = self._switch("Light theme", self.settings.get("light_theme", False),
                               "Switch the launcher between dark and light appearance.")
        theme_row.toggled.connect(self._save_theme_toggle)
        appearance.addWidget(theme_row)

        startup = card_section(v, "Startup")
        cl_row = self._switch("Show changelog on startup",
                            self.settings.get("show_changelog_on_startup", False),
                            "Open the What's New tab automatically each time the launcher starts.")
        cl_row.toggled.connect(lambda on: self._save_setting("show_changelog_on_startup", on))
        startup.addWidget(cl_row)

        featured_row = self._switch(
            "Show popular add-ons on the home page",
            self.settings.get("home_featured", True),
            "Fetches this week's most popular add-ons, maps and texture "
            "packs from MCPEDL when the launcher starts.")
        featured_row.toggled.connect(self._save_home_featured)
        startup.addWidget(featured_row)

        confine_row = self._switch("Keep the mouse inside the window",
                                 self.settings.get("confine_cursor", False),
                                 "Fixes the cursor escaping the game in windowed mode.")
        confine_row.toggled.connect(lambda on: self._save_setting("confine_cursor", on))
        startup.addWidget(confine_row)

        close_row = self._switch("Close the launcher when Minecraft starts",
                               self.settings.get("close_on_launch", False),
                               "The window closes as soon as the game starts, instead of "
                               "waiting for it. Off by default.")
        close_row.toggled.connect(lambda on: self._save_setting("close_on_launch", on))
        startup.addWidget(close_row)

        update_row = self._switch(
            "Update Minecraft when started from a shortcut",
            self.settings.get("auto_update_game", False),
            "A direct launch shortcut installs the newest build before the "
            "game starts, instead of staying on the one picked here. Off by "
            "default: a server that has not updated yet refuses a newer game.")
        update_row.toggled.connect(lambda on: self._save_setting("auto_update_game", on))
        startup.addWidget(update_row)

        in_game = card_section(v, "In the game")
        browser_row = self._switch(
            "BedrockOnLinux server browser",
            self.settings.get("server_browser", True),
            "Redraws the game's Servers tab as one page of tiles, for mouse "
            "and controller alike: your servers, the featured experiences, "
            "the most played ones and every server of the community list "
            "github.com/Wyze3306/bedrock-servers-list, each joined in one "
            "press and searchable by name, address, category or keyword. "
            "Off shows the game's own tab. Takes effect at the next PLAY.")
        browser_row.toggled.connect(
            lambda on: self._save_setting("server_browser", on))
        in_game.addWidget(browser_row)

        controller = card_section(v, "Controller",
            "Move a highlight around the launcher with a gamepad, for Steam "
            "Game Mode and any other couch setup with no mouse in reach.")
        controller_row = self._switch(
            "Navigate with a controller",
            self.settings.get("controller_nav", True),
            "D-pad or left stick moves the highlight, A activates it, B goes "
            "back, the shoulder buttons change tab and Start plays. The "
            "highlight only appears once the controller is used, and goes "
            "away as soon as the mouse moves.")
        controller_row.toggled.connect(self._toggle_controller_nav)
        controller.addWidget(controller_row)
        self.controller_status = QLabel()
        self.controller_status.setObjectName("Muted")
        self.controller_status.setWordWrap(True)
        controller.addWidget(self.controller_status)
        self._refresh_controller_status()

        accounts = card_section(v, "Accounts",
            "Minecraft is downloaded from the Microsoft Store with the account "
            "that owns it — a separate, device-bound session from the "
            "in-game sign-in above.")
        store_row = QHBoxLayout()
        self.store_label = QLabel("Store account: …")
        store_row.addWidget(self.store_label)
        store_row.addStretch(1)
        self.store_btn = btn("Link…", self._toggle_store_account, kind="ghost", w=88, h=28)
        store_row.addWidget(self.store_btn)
        accounts.addLayout(store_row)
        self._refresh_store_row()

        offline_row = self._switch("Warn before playing offline",
                                 self.settings.get("warn_offline_play", True),
                                 "PLAY says so first when nothing is signed in "
                                 "for online play, instead of leaving Realms, "
                                 "servers and friends to come up missing "
                                 "in-game.")
        offline_row.toggled.connect(lambda on: self._save_setting("warn_offline_play", on))
        accounts.addWidget(offline_row)

        presence_row = self._switch("Appear online to your Xbox friends",
                                  self.settings.get("xbl_presence", True),
                                  "Minecraft publishes its own presence once "
                                  "Xbox Live gives it a title token. When "
                                  "an account signs in without one, the "
                                  "launcher tells Xbox Live you are playing "
                                  "instead. Off means your friends then see "
                                  "you as offline and cannot join your world "
                                  "or invite you.")
        presence_row.toggled.connect(lambda on: self._save_setting("xbl_presence", on))
        accounts.addWidget(presence_row)

        # Only once there is a Discord application to appear as: without one
        # the switch would promise something nothing sends (bol.discord).
        if discord.presence_app_id():
            discord_row = self._switch(
                "Show what you play on Discord",
                self.settings.get("discord_presence", True),
                "While a game runs, your Discord profile reads \"Playing "
                "Bedrock on Linux\" with the edition and version, the time "
                "played and a link to the project. Nothing about your "
                "account, world or server is sent. Discord must be running "
                "on this computer.")
            discord_row.toggled.connect(
                lambda on: self._save_setting("discord_presence", on))
            accounts.addWidget(discord_row)

        v.addStretch(1)
        return w

    def _toggle_controller_nav(self, on):
        self._save_setting("controller_nav", on)
        self.apply_controller_nav(on)

    def _save_theme_toggle(self, on):
        self._save_setting("light_theme", on)
        self.apply_theme()

    def _save_setting(self, key, value):
        self.settings = load_settings()
        self.settings[key] = value
        save_settings(self.settings)

    def _refresh_store_row(self):
        """Settings ▸ Accounts still shows the download account; the menu in
        the top-right is the other place it lives now, and both are drawn
        from the same state."""
        if not _alive(self):
            return
        if _alive(getattr(self, "store_label", None)) and _alive(self.store_btn):
            if self.ui_state.get("store_login_active"):
                self.store_label.setText(
                    "Store account: waiting for the sign-in window…")
                self.store_btn.setText("Cancel")
            else:
                from . import xodus
                linked = xodus.signed_in()
                self.store_label.setText(
                    "Store account: " + ("linked" if linked else "not linked"))
                self.store_btn.setText("Unlink" if linked else "Link…")
        self._refresh_accounts()

    def _toggle_store_account(self):
        from . import xodus
        if self.ui_state.get("store_login_active"):
            self._cancel_store_login()
            return
        if xodus.signed_in():
            self._unlink_store_account()
        else:
            self._link_store_account()

    # ------------------------------------------------------- installed builds
    # What a build folder is, in one place, because it is the sentence the
    # whole tab exists to say: the download and nothing else. Worlds, options,
    # screenshots, skins and packs live in the profile's Wine prefix, beside
    # the account that made them, and no removal here touches them.
    _BUILDS_EXPLAINER = (
        "Every build is downloaded into a folder of its own, so going back to "
        "one you already have is instant — and so three builds tried out are "
        "three copies of a game that size. Remove the ones you are finished "
        "with here.\n\n"
        "Your worlds, settings, screenshots, skins and packs are not kept in "
        "these folders. They belong to the profile, and every version of "
        "Minecraft opens the same ones (Preview keeps a set of its own), so "
        "removing a build never removes anything you made — and playing that "
        "version again simply downloads it back."
    )

    _BACKUPS_EXPLAINER = (
        "Before a different version opens your worlds, the launcher keeps a "
        "copy of everything you made in that edition: worlds, settings, the "
        "Servers tab, skins and packs. A world a newer version has opened is "
        "upgraded for good, and the copy made before it is the way back. The "
        "last five are kept."
    )

    def _build_versions_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        builds = card_section(v, "Downloaded Minecraft versions",
                              self._BUILDS_EXPLAINER)
        self.builds_summary = QLabel("Reading what is installed…")
        self.builds_summary.setObjectName("Muted")
        self.builds_summary.setWordWrap(True)
        builds.addWidget(self.builds_summary)

        self.builds_list = QVBoxLayout()
        self.builds_list.setSpacing(6)
        builds.addLayout(self.builds_list)

        actions = QHBoxLayout()
        actions.addStretch(1)
        actions.addWidget(btn("Refresh", self.refresh_builds, kind="ghost",
                              w=84, h=30,
                              tip="Read the installed builds and their sizes "
                                  "again."))
        builds.addLayout(actions)

        backups = card_section(v, "Backups of your worlds",
                               self._BACKUPS_EXPLAINER)
        self.backups_summary = QLabel("Reading the backups…")
        self.backups_summary.setObjectName("Muted")
        self.backups_summary.setWordWrap(True)
        backups.addWidget(self.backups_summary)

        self.backups_list = QVBoxLayout()
        self.backups_list.setSpacing(6)
        backups.addLayout(self.backups_list)

        backup_actions = QHBoxLayout()
        backup_actions.addWidget(btn(
            "Copy my worlds to Preview", self._copy_to_preview, kind="ghost",
            h=30, tip="Give Minecraft Preview a copy of Minecraft's worlds, "
                      "settings and servers. What Preview has now is backed "
                      "up first."))
        backup_actions.addStretch(1)
        backup_actions.addWidget(btn(
            "Open folder", self._open_backups, kind="ghost", w=110, h=30,
            tip=str(saves.BACKUPS)))
        backups.addLayout(backup_actions)

        v.addStretch(1)
        return w

    # ------------------------------------------------------- world backups
    def refresh_backups(self):
        if not _alive(getattr(self, "installations_page", None)):
            return
        backups = saves.list_backups()
        if not backups:
            summary = (
                "No backup yet — one is made the first time a different "
                "version is about to open your worlds."
            )
            self.installations_page.set_backups([], summary)
            return
        total = sum(backup.get("size") or 0 for backup in backups)
        summary = (
            f"{len(backups)} backup{'s' if len(backups) != 1 else ''}, "
            f"{self._fmt_size(total)} in total."
        )
        self.installations_page.set_backups(backups, summary)

    @staticmethod
    def _backup_title(backup):
        edition = saves.EDITION_NAMES.get(backup.get("edition"), "Minecraft")
        reason = backup.get("reason")
        if reason == "version-change" and backup.get("version"):
            return f"{edition}, before {backup['version']}"
        if reason == "before-restore":
            return f"{edition}, before a restore"
        if reason == "before-preview-copy":
            return f"{edition}, before the copy from Minecraft"
        if reason == "after-interrupted-swap":
            return f"{edition}, made while a restore was interrupted"
        return edition

    def _backup_notes(self, backup):
        notes = [time.strftime("%Y-%m-%d %H:%M",
                               time.localtime(backup.get("created") or 0))]
        if backup.get("reason") == "version-change" and backup.get("previous"):
            notes.append(f"saved by {backup['previous']}")
        worlds = backup.get("worlds") or 0
        notes.append(f"{worlds} world{'s' if worlds != 1 else ''}")
        notes.append(self._fmt_size(backup.get("size") or 0))
        return "  ·  ".join(notes)

    def _backup_row(self, backup):
        row = QFrame()
        row.setObjectName("CardFlat")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)

        text = QVBoxLayout()
        text.setSpacing(2)
        title = QLabel(self._backup_title(backup))
        title.setStyleSheet("font-weight:600;")
        text.addWidget(title)
        notes = QLabel(self._backup_notes(backup))
        notes.setObjectName("Muted")
        notes.setStyleSheet("font-size:11px;")
        notes.setWordWrap(True)
        text.addWidget(notes)
        layout.addLayout(text, 1)

        layout.addWidget(btn("Open", lambda: self._open_folder(backup["path"]),
                             kind="ghost-small", w=64, h=28,
                             tip=str(backup["path"])))
        layout.addWidget(btn("Restore", lambda: self._restore_backup(backup),
                             kind="ghost-small", w=76, h=28,
                             tip="Put these worlds, settings and servers "
                                 "back. What is there now is backed up "
                                 "first."))
        return row

    def _open_folder(self, path):
        subprocess.Popen(["xdg-open", str(path)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _open_backups(self):
        saves.BACKUPS.mkdir(parents=True, exist_ok=True)
        self._open_folder(saves.BACKUPS)

    def _saved_data_blocked(self, action) -> bool:
        if self.ui_state.get("launch_active") or _mc_running():
            self.warn_box("Minecraft is running",
                          f"Close the game before you {action}.")
            return True
        return False

    def _restore_backup(self, backup):
        if self._saved_data_blocked("restore a backup"):
            return
        edition = saves.EDITION_NAMES.get(backup.get("edition"), "Minecraft")
        box = self._box(
            QMessageBox.Question, f"Restore {self._backup_title(backup)}?",
            f"Your {edition} worlds, settings and servers go back to how "
            f"they were on {self._backup_notes(backup).split('  ·  ')[0]}."
            "\n\nWhat is there now is backed up first, so this can be "
            "undone from this list.")
        restore = box.addButton("Restore", QMessageBox.AcceptRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not restore:
            return
        self.backups_summary.setText("Restoring…")
        self._run_saved_data_job(
            "backup-restore", saves.restore_backup, backup["path"],
            done=f"{edition} worlds and settings restored.",
            title="Restore backup")

    def _copy_to_preview(self):
        if self._saved_data_blocked("copy your worlds"):
            return
        if not self.question_box(
                "Copy your worlds to Preview?",
                "Minecraft Preview gets a copy of Minecraft's worlds, "
                "settings and servers in place of its own. What Preview has "
                "now is backed up first, and Minecraft keeps its originals."):
            return
        self.backups_summary.setText("Copying into Preview…")
        self._run_saved_data_job(
            "preview-copy", saves.copy_to_preview_when_idle,
            done="Minecraft Preview now has a copy of your worlds.",
            title="Copy to Preview")

    def _run_saved_data_job(self, slot, func, *args, done, title):
        worker = Worker(func, *args)

        def finished(_result):
            if not _alive(self):
                return
            self.set_status(done, self.theme.green)
            self.refresh_backups()

        def failed(message):
            if not _alive(self):
                return
            self.refresh_backups()
            self.error_box(title, message[:2000])

        worker.done.connect(finished)
        worker.failed.connect(failed)
        if not self._start_worker(slot, worker):
            self.refresh_backups()

    def refresh_builds(self):
        """Re-read what is on disk, off the UI thread.

        Each build is a tree of tens of thousands of files, and adding up
        what they weigh is what makes this worth a worker rather than a
        function call in a paint path.
        """
        if not _alive(getattr(self, "builds_summary", None)):
            return
        self.builds_summary.setText("Reading what is installed…")
        worker = Worker(installed_builds)
        worker.done.connect(
            lambda builds: _alive(self) and self._show_builds(builds))
        worker.failed.connect(
            lambda message: _alive(self) and self.builds_summary.setText(
                f"Could not read the installed builds: {message}"))
        self._start_worker("builds", worker)

    def _show_builds(self, builds):
        if not _alive(getattr(self, "installations_page", None)):
            return
        if not builds:
            summary = (
                "No Minecraft build is installed yet — PLAY downloads the "
                "version selected on the main screen."
            )
            self.installations_page.set_builds([], summary)
            return
        total = sum(build["size"] or 0 for build in builds)
        summary = (f"{len(builds)} build{'s' if len(builds) != 1 else ''} "
                   f"installed, {self._fmt_size(total)} in total.")
        # The figure the whole tab is about: what removing one would buy.
        try:
            summary += (f" {self._fmt_size(shutil.disk_usage(str(GAMES)).free)}"
                        " free on this drive.")
        except OSError:
            pass
        self.installations_page.set_builds(builds, summary)
        # Built after this tab, so on the first pass there is no label to
        # write the new figure into yet.
        if _alive(getattr(self, "free_space_label", None)):
            self._refresh_free_space()

    def _build_notes(self, build):
        """The short, true things to say about one build under its name."""
        notes = [self._fmt_size(build["size"] or 0)]
        if build["in_use"]:
            notes.append("in use")
        if not build["playable"]:
            # A Store build that lost the package its executable is decrypted
            # from: it looks installed and cannot start (#216).
            notes.append("incomplete — PLAY downloads it again")
        if build["legacy"]:
            notes.append("installed before the move to the Microsoft Store")
        elif not build["managed"]:
            notes.append("your own folder — the launcher will not remove it")
        return "  ·  ".join(notes)

    def _build_row(self, build):
        row = QFrame()
        row.setObjectName("CardFlat")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)

        text = QVBoxLayout()
        text.setSpacing(2)
        title = QLabel(f"{build['name']}  {build['version']}")
        title.setStyleSheet("font-weight:600;")
        text.addWidget(title)
        notes = QLabel(self._build_notes(build))
        notes.setObjectName("Muted")
        notes.setStyleSheet("font-size:11px;")
        notes.setWordWrap(True)
        text.addWidget(notes)
        layout.addLayout(text, 1)

        layout.addWidget(btn("Open", lambda: self._open_build(build),
                             kind="ghost-small", w=64, h=28,
                             tip=str(build["path"])))
        if build["managed"]:
            layout.addWidget(btn("Remove", lambda: self._remove_build(build),
                                 kind="danger-small", w=76, h=28,
                                 tip="Delete this download. Worlds and "
                                     "settings are kept."))
        return row

    def _open_build(self, build):
        subprocess.Popen(["xdg-open", str(build["path"])],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _remove_build(self, build):
        if self.ui_state.get("launch_active") or _mc_running():
            self.warn_box("Minecraft is running",
                          "Close the game before removing a build.")
            return
        where = str(build["path"])
        detail = (
            f"This deletes the {self._fmt_size(build['size'] or 0)} download "
            f"in\n{where}\n\n"
            "Your worlds, settings, screenshots and packs are kept — they "
            "are stored with your profile, not with the build.")
        if build["in_use"]:
            detail += ("\n\nThis is the build the launcher currently starts. "
                       "PLAY will download it again if you pick it.")
        box = self._box(QMessageBox.Warning,
                        f"Remove {build['name']} {build['version']}?", detail)
        remove = box.addButton("Remove", QMessageBox.DestructiveRole)
        box.addButton("Keep", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not remove:
            return
        self.builds_summary.setText(f"Removing {build['version']}…")
        worker = Worker(remove_build, build["path"])
        worker.done.connect(
            lambda freed: _alive(self) and self._build_removed(build, freed))
        worker.failed.connect(
            lambda message: _alive(self) and self._build_removal_failed(message))
        # Its own slot: a listing still adding up sizes must not swallow the
        # removal that was just confirmed.
        if not self._start_worker("build-remove", worker):
            self.refresh_builds()

    def _build_removed(self, build, freed):
        self.set_status(
            f"Removed {build['name']} {build['version']} — "
            f"{self._fmt_size(freed)} freed.", self.theme.green)
        # The main screen marks the builds that are already downloaded, and
        # one of them just stopped being.
        self.refresh_versions()
        self.refresh_builds()

    def _build_removal_failed(self, message):
        self.refresh_builds()
        self.error_box("Remove build", message[:2000])

    def _gpu_choice_row(self):
        """Settings ▸ Advanced ▸ Graphics card (#275)."""
        row = QHBoxLayout()
        label = QLabel("Graphics card:")
        tip = ("Which graphics card Minecraft renders on. Automatic takes "
               "the discrete card over the integrated one, except with the "
               "Legacy renderer, which uses the card your screen runs on. "
               "On a laptop both cards look busy while you play: the "
               "integrated one shows what the other draws. Doctor says "
               "which card the game used.")
        label.setToolTip(tip)
        row.addWidget(label)
        combo = SettingComboBox()
        combo.setToolTip(tip)
        combo.addItem("Automatic (system default)", gpus.AUTO)
        try:
            cards = gpus.list_gpus()
        except Exception:
            cards = []
        for card in cards:
            suffix = " — runs the display" if card.boot_vga else ""
            combo.addItem(f"{card.name} ({card.slot}){suffix}", card.slot)
        current = str(self.settings.get(gpus.SETTING) or gpus.AUTO)
        index = combo.findData(current)
        if index < 0:
            # Chosen once, gone since (an eGPU): say so rather than show
            # Automatic for a setting that still names a card.
            combo.addItem(f"Card not found ({current})", current)
            index = combo.count() - 1
        combo.setCurrentIndex(index)
        combo.currentIndexChanged.connect(
            lambda idx: self._save_setting(gpus.SETTING, combo.itemData(idx)))
        self.gpu_combo = combo
        row.addWidget(combo, 1)
        return row

    def _display_backend_row(self):
        """Settings ▸ Advanced ▸ Launcher display backend (Wayland vs XWayland)."""
        col = QVBoxLayout()
        col.setSpacing(4)
        row = QHBoxLayout()
        label = QLabel("Launcher display backend:")
        tip = (
            "Choose whether the launcher window renders with native Wayland "
            "or XWayland (X11). Auto-detected once on first launch based on "
            "display scaling (100%/200% -> Wayland, fractional scaling -> "
            "XWayland). Manual changes are always kept."
        )
        label.setToolTip(tip)
        row.addWidget(label)
        row.addStretch(1)

        current = (self.settings.get("gui_display_backend") or "").strip().lower()
        if current not in ("wayland", "xcb"):
            app = QApplication.instance()
            plat = app.platformName().lower() if app is not None else ""
            current = "xcb" if "xcb" in plat else "wayland"

        self.backend_group = QButtonGroup(self)
        self.backend_group.setExclusive(True)
        self.backend_wayland_btn = btn("Wayland", None, kind="ghost", h=30, tip=tip)
        self.backend_xcb_btn = btn("XWayland (X11)", None, kind="ghost", h=30, tip=tip)
        for b, val in ((self.backend_wayland_btn, "wayland"),
                       (self.backend_xcb_btn, "xcb")):
            b.setObjectName("Toggle")
            b.setCheckable(True)
            b.setChecked(current == val)
            self.backend_group.addButton(b)
            row.addWidget(b)

        self.backend_restart_btn = btn(
            "Restart", self.relaunch_app, kind="primary", w=84, h=30,
            tip="Restart the launcher now to apply the new display backend")
        self.backend_restart_btn.hide()
        row.addWidget(self.backend_restart_btn)
        col.addLayout(row)

        self.backend_hint = QLabel(
            "Initialized once from display scaling; your choice here is never overwritten.")
        self.backend_hint.setObjectName("Muted")
        self.backend_hint.setWordWrap(True)
        col.addWidget(self.backend_hint)

        self._initial_display_backend = current
        self.backend_wayland_btn.clicked.connect(
            lambda: self._select_display_backend("wayland"))
        self.backend_xcb_btn.clicked.connect(
            lambda: self._select_display_backend("xcb"))
        return col

    def _select_display_backend(self, backend: str):
        self._save_setting("gui_display_backend", backend)
        changed = backend != getattr(self, "_initial_display_backend", backend)
        if _alive(getattr(self, "backend_restart_btn", None)):
            self.backend_restart_btn.setVisible(changed)
        if _alive(getattr(self, "backend_hint", None)):
            self.backend_hint.setText(
                "Restart the launcher to apply the new display backend."
                if changed else
                "Initialized once from display scaling; your choice here is never overwritten."
            )

    def _build_advanced_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        graphics = card_section(v, "Graphics")
        rt = self._switch("Ray tracing", self.settings.get("ray_tracing", True),
                        "Hands DXR to Minecraft for its Ray Traced mode. Needs an "
                        "RTX-class GPU and a ray-tracing-capable world.")
        rt.toggled.connect(lambda on: self._save_setting("ray_tracing", on))
        graphics.addWidget(rt)

        fr = self._switch("Limit frame rate to the display",
                        self.settings.get("limit_frame_rate", True),
                        "Caps an unlimited game at the display's rate. On "
                        "Wayland or gamescope it also paces vsync just under "
                        "it, for less mouse delay.")
        fr.toggled.connect(lambda on: self._save_setting("limit_frame_rate", on))
        graphics.addWidget(fr)

        lr = self._switch("Legacy compatibility renderer",
                        self.settings.get("renderer", "auto") == "opengl",
                        "Last resort for GPUs without Vulkan 1.3 — drops DXVK/vkd3d.")
        lr.toggled.connect(lambda on: self._save_setting("renderer", "opengl" if on else "auto"))
        graphics.addWidget(lr)

        graphics.addLayout(self._gpu_choice_row())
        graphics.addLayout(self._display_backend_row())

        self._build_engine_choice_card(v)
        self._build_engine_card(v)

        env = card_section(v, "Environment")
        env.addWidget(QLabel("Custom environment variables"))
        env_entry = QLineEdit(self.settings.get("custom_env") or "")
        env_entry.setPlaceholderText("e.g., PROTON_USE_WINED3D=1 KEY=VALUE")
        env_entry.textChanged.connect(lambda t: self._save_setting("custom_env", t))
        env.addWidget(env_entry)

        env.addWidget(QLabel("Gamescope arguments"))
        gs_entry = QLineEdit(self.settings.get("gamescope") or "")
        gs_entry.setPlaceholderText("1 for auto, or e.g. -w 1920 -h 1080 -f")
        gs_entry.textChanged.connect(lambda t: self._save_setting("gamescope", t))
        env.addWidget(gs_entry)

        self._build_storage_card(v)

        diagnostics = card_section(v, "Diagnostics")
        diag = self._switch("Advanced diagnostics", self.settings.get("diagnostics", False),
                          "Verbose logs, for attaching to bug reports.")
        diag.toggled.connect(lambda on: self._save_setting("diagnostics", on))
        diagnostics.addWidget(diag)

        v.addStretch(1)
        return w

    def _build_engine_choice_card(self, v):
        """Settings ▸ Advanced ▸ Game engine: Automatic, the revision this
        launcher pins and moves to with each update, or another published
        one the player chooses (bol.engine_arch.chosen_rev)."""
        card = card_section(
            v, "Game engine",
            "Automatic plays with the engine this version of BedrockOnLinux "
            "was made with, and moves to the next one with each update. "
            "Choose another published engine to try a newer one before it "
            "is the default, or to go back to an older one. It is downloaded "
            "at the next PLAY and checked against the SHA-256 published "
            "with it.")
        row = QHBoxLayout()
        row.addWidget(QLabel("Engine:"))
        combo = SettingComboBox()
        combo.setToolTip("Find engines asks GitHub which ones are published.")
        self.engine_rev_combo = combo
        self._fill_engine_choices(None)
        combo.currentIndexChanged.connect(self._save_engine_rev)
        row.addWidget(combo, 1)
        find = btn("Find engines", self._find_engines, kind="ghost", w=112,
                   h=30, tip="Ask GitHub which game engines are published.")
        self.engine_find_btn = find
        row.addWidget(find)
        card.addLayout(row)
        note = QLabel("")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{self.theme.gold}; font-size:11px;")
        self.engine_rev_note = note
        card.addWidget(note)
        self._update_engine_note()
        return combo

    @staticmethod
    def _engine_name(rev):
        """``native29`` for ``wow64-archs-native29``: the part that moves."""
        prefix = "wow64-archs-"
        return rev[len(prefix):] if rev.startswith(prefix) else rev

    def _fill_engine_choices(self, engines):
        """Automatic, then each published engine but the pinned one (it is
        Automatic), newest first; the chosen one stays listed when GitHub
        has not been asked or no longer has it."""
        combo = self.engine_rev_combo
        chosen = engine_arch.chosen_rev(self.settings, environ={})
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(f"Automatic — {self._engine_name(WINEGDK_BUILD_REV)}"
                          " (recommended)", "")
            listed = set()
            for item in engines or ():
                if item["pinned"]:
                    continue
                how = ("newer than this version's" if item["newer"]
                       else "older")
                when = f", published {item['date']}" if item["date"] else ""
                combo.addItem(f"{self._engine_name(item['rev'])} — {how}"
                              f"{when}", item["rev"])
                combo.setItemData(combo.count() - 1, item["rev"],
                                  Qt.ItemDataRole.ToolTipRole)
                listed.add(item["rev"])
            if chosen and chosen not in listed:
                combo.addItem(f"{self._engine_name(chosen)} — chosen"
                              + (", not published any more"
                                 if engines is not None else ""), chosen)
            index = combo.findData(chosen or "")
            combo.setCurrentIndex(max(index, 0))
        finally:
            combo.blockSignals(False)

    def _save_engine_rev(self, index):
        rev = self.engine_rev_combo.itemData(index) or ""
        self.settings = load_settings()
        if rev:
            self.settings[engine_arch.REV_SETTING] = rev
        else:
            self.settings.pop(engine_arch.REV_SETTING, None)
        save_settings(self.settings)
        self._update_engine_note()

    def _update_engine_note(self):
        note = getattr(self, "engine_rev_note", None)
        if not _alive(note):
            return
        chosen = engine_arch.chosen_rev(self.settings, environ={})
        note.setText(
            f"⚠ {self._engine_name(chosen)} is not the engine this version "
            "was made with. It takes effect at the next PLAY. If Minecraft "
            "does not start or does not sign in, choose Automatic again."
            if chosen else "")
        note.setVisible(bool(chosen))

    def _find_engines(self):
        from .winegdk import published_engines
        find = self.engine_find_btn
        find.setEnabled(False)
        find.setText("Looking…")

        def finish():
            if _alive(find):
                find.setEnabled(True)
                find.setText("Find engines")

        def done(engines):
            if not _alive(self) or not _alive(self.engine_rev_combo):
                return
            finish()
            self._fill_engine_choices(engines)
            others = sum(1 for item in engines if not item["pinned"])
            self.set_status(
                f"{others} other published game engine(s) found."
                if others else "No other published game engine found.")

        def failed(message):
            if not _alive(self):
                return
            finish()
            self.set_status(f"Could not list the game engines: {message}",
                            self.theme.red)

        w = Worker(published_engines, ignore_cache=True)
        w.done.connect(done)
        w.failed.connect(failed)
        self._start_worker("engine-list", w)

    def _build_engine_card(self, v):
        """The ARM engine switch: shown only on an ARM computer with 4 KiB
        pages, and only once this launcher pins a published ARM64EC engine
        (bol.engine_arch). Everywhere else there is nothing to choose."""
        if not engine_arch.offered():
            return None
        problem = engine_arch.problem()
        engine = card_section(
            v, "ARM engine",
            problem or "Wine and the graphics run natively on this ARM "
            "computer, and FEX-Emu translates only the game. Turn it off to "
            "go back to the x86-64 engine.")
        row = self._switch(
            "ARM engine (experimental)",
            engine_arch.normalise(self.settings.get(engine_arch.SETTING))
            == engine_arch.ARM64EC,
            "Takes effect at the next PLAY, which downloads it the first "
            "time. If it cannot start, the x86-64 engine is used instead.")
        row.toggled.connect(self._save_engine_arch)
        # It cannot run here: nothing to turn on, but one already on can
        # still be turned off.
        if problem and not row.isChecked():
            row.setEnabled(False)
        engine.addWidget(row)
        self.engine_arch_row = row
        return row

    def _save_engine_arch(self, on):
        self._save_setting(engine_arch.SETTING,
                           engine_arch.ARM64EC if on else engine_arch.X86_64)

    def _build_storage_card(self, v):
        storage = card_section(v, "Storage",
            "Where the engine, downloaded Minecraft versions, saves and "
            "settings are stored. Changing this requires a restart.")

        path_row = QHBoxLayout()
        self.loc_label = QLabel(get_install_location())
        self.loc_label.setStyleSheet("font-family: monospace;")
        path_row.addWidget(self.loc_label, 1)
        copy_btn = btn("Copy", self._copy_install_path, kind="ghost", w=54, h=28, tip="Copy path")
        copy_btn.setStyleSheet("font-size:11px;")
        open_btn = btn("Open", self._open_install_folder, kind="ghost", w=54, h=28,
                        tip="Open in file manager")
        open_btn.setStyleSheet("font-size:11px;")
        path_row.addWidget(copy_btn)
        path_row.addWidget(open_btn)
        storage.addLayout(path_row)

        self.free_space_label = QLabel("")
        self.free_space_label.setObjectName("Muted")
        storage.addWidget(self.free_space_label)
        self._refresh_free_space()

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_row.addWidget(btn("Browse…", self._do_browse_location, kind="ghost", w=84, h=32,
                               tip="Choose a new folder and move your existing worlds, "
                                   "settings and login there."))
        btn_row.addWidget(btn("Reset", self._do_reset_location, kind="flat", w=64, h=32,
                               tip="Clear the saved preference and go back to the default location."))
        storage.addLayout(btn_row)

        self.loc_status_label = QLabel("")
        self.loc_status_label.setStyleSheet(f"color:{self.theme.gold};")
        storage.addWidget(self.loc_status_label)

    def _refresh_free_space(self):
        try:
            p = Path(self.loc_label.text())
            check_p = p if p.exists() else p.parent
            free = shutil.disk_usage(check_p).free
            self.free_space_label.setText(f"{self._fmt_size(free)} free on this drive")
        except Exception:
            self.free_space_label.setText("")

    @staticmethod
    def _fmt_size(n):
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024.0:
                return f"{n:.1f} {unit}"
            n /= 1024.0
        return f"{n:.1f} TB"

    def _copy_install_path(self):
        QApplication.clipboard().setText(self.loc_label.text())

    def _open_install_folder(self):
        subprocess.Popen(["xdg-open", self.loc_label.text()],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _relocate_blocked(self):
        if self.ui_state.get("launch_active") or _mc_running():
            self.warn_box("Minecraft is running",
                          "Close Minecraft first before changing the game files location.")
            return True
        if self.ui_state.get("busy"):
            self.warn_box("Operation in progress",
                          "Wait for the current preparation task to finish before "
                          "changing the game files location.")
            return True
        return False

    def _do_browse_location(self):
        if self._relocate_blocked():
            return
        if not is_relocation_allowed():
            self.error_box("Relocation disabled",
                "BOL_HOME is set in the environment. The location cannot be "
                "changed via the GUI.")
            return
        chosen = QFileDialog.getExistingDirectory(self, "Choose a folder for BedrockOnLinux's files")
        if not chosen:
            return
        old_dir = Path(get_install_location())
        new_dir = Path(chosen).expanduser()
        if paths_overlap(old_dir, new_dir):
            if old_dir.resolve() == new_dir.resolve():
                return
            self.error_box("Invalid location",
                "The new location can't be inside the current location "
                "(or the other way around). Choose a separate folder.")
            return

        warning_msg = (
            "Game Location Change\n\n"
            f"Current location: {old_dir}\nNew location: {new_dir}\n\n"
            "Your worlds, saves, settings, and login tokens will be moved.\n"
            "The game engine will be re-downloaded for compatibility.\n\n"
            "Proceed with relocation?")
        if not self.question_box("Confirm Relocation", warning_msg):
            return

        existing_data = any((new_dir / item).exists() for item in DIRS_TO_MOVE + FILES_TO_MOVE)
        if existing_data and not self.question_box(
                "Existing data detected",
                "The new location already contains user data. Proceeding will "
                "overwrite matching folders (backed up with .old). Continue?"):
            return

        total_size = 0
        for sub in DIRS_TO_MOVE:
            src = old_dir / sub
            if src.exists() and not src.is_symlink():
                total_size += sum(f.stat().st_size for f in src.rglob("*") if f.is_file())
        for fname in FILES_TO_MOVE:
            src = old_dir / fname
            if src.exists() and src.is_file():
                total_size += src.stat().st_size

        new_path = new_dir if new_dir.exists() else new_dir.parent
        try:
            free_space = shutil.disk_usage(new_path).free
        except Exception as e:
            self.error_box("Could not check free space", str(e))
            return
        if total_size > free_space:
            self.error_box("Not enough free space",
                f"The new location has {self._fmt_size(free_space)} free, but "
                f"you need {self._fmt_size(total_size)}.")
            return

        self.ui_state["busy"] = True
        self.loc_status_label.setText("Moving user data…")

        def work():
            with prefix_operation_lock("relocate user data"):
                migrate_data(old_dir, new_dir)

        w = Worker(work)

        def ok(_r):
            self.ui_state["busy"] = False
            self.loc_status_label.setText("")
            self.loc_label.setText(str(new_dir))
            self._refresh_free_space()
            self.info_box("Relocation Successful",
                "User data moved successfully. The engine will be re-downloaded "
                "on the next start. The launcher will now restart.")
            self.relaunch_app()

        def fail(msg):
            self.ui_state["busy"] = False
            self.loc_status_label.setText("")
            self.error_box("Relocation Error", f"Could not relocate user data:\n{msg}")

        w.done.connect(ok)
        w.failed.connect(fail)
        self._start_worker("relocate", w)

    def _do_reset_location(self):
        if self._relocate_blocked():
            return
        if not is_relocation_allowed():
            self.error_box("Relocation disabled",
                "BOL_HOME is set in the environment. The location cannot be "
                "reset via the GUI.")
            return
        if get_install_location() == default_install_location():
            return
        if not self.question_box("Reset location",
                f"Reset to the default location ({default_install_location()})?\n\n"
                "This only clears the saved preference — it does not move or "
                "delete any files. Restart required."):
            return
        clear_install_location()
        self.loc_label.setText(default_install_location())
        self._refresh_free_space()
        self.info_box("Reset Complete", "Location reset to default. The launcher will now restart.")
        self.relaunch_app()

    def _build_tools_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        content = card_section(v, "Content")
        content.addWidget(tool_row("Import content (.mcpack / .mcworld / .mcaddon / .mcskin)…",
                               self._do_import,
                               tip="Add worlds, resource/behaviour packs, add-ons or "
                                   "skins to Minecraft."))
        content.addWidget(tool_row("Inject a client DLL…", self._do_inject,
                               tip="Load a client-side .dll into the running game. "
                                   "Native / AppImage only."))
        content.addWidget(tool_row("Open Minecraft folder",
                               lambda: subprocess.Popen(["xdg-open", str(game_content_dir())],
                                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
                               tip="Open the folder holding your worlds, templates "
                                   "and screenshots in your file manager."))

        injector_sec = card_section(v, "Injector Settings")

        self.auto_switch = self._switch(
            "Auto-inject client DLL on launch",
            self.settings.get("injector_auto_enable", False),
            "Automatically inject a DLL when Minecraft starts."
        )
        self.auto_switch.toggled.connect(lambda on: self._save_setting("injector_auto_enable", on))
        injector_sec.addWidget(self.auto_switch)

        mode_layout = QHBoxLayout()
        mode_label = QLabel("DLL load mode:")
        mode_label.setToolTip("Choose whether to inject a local DLL or download one from a URL.")
        mode_layout.addWidget(mode_label)

        self.dll_mode_combo = SettingComboBox()
        self.dll_mode_combo.addItem("File", "file")
        self.dll_mode_combo.addItem("Download", "url")
        current_mode = self.settings.get("injector_dll_type", "file")
        self.dll_mode_combo.setCurrentIndex(1 if current_mode == "url" else 0)
        self.dll_mode_combo.currentIndexChanged.connect(
            lambda idx: self._on_injector_dll_type_toggled(self.dll_mode_combo.itemData(idx))
        )
        mode_layout.addWidget(self.dll_mode_combo)
        mode_layout.addStretch(1)
        injector_sec.addLayout(mode_layout)

        dll_layout = QHBoxLayout()
        is_url = self.settings.get("injector_dll_type") == "url"
        self.dll_input = QLineEdit(
            self.settings.get("injector_dll_url" if is_url else "injector_dll_path") or ""
        )
        self.dll_input.textChanged.connect(self._on_injector_dll_text_changed)
        dll_layout.addWidget(self.dll_input)

        self.dll_browse_btn = btn("Browse…", self._do_browse_dll, kind="ghost", w=84, h=32,
                                  tip="Select a DLL file from your computer.")
        dll_layout.addWidget(self.dll_browse_btn)
        injector_sec.addLayout(dll_layout)

        delay_layout = QHBoxLayout()
        delay_label = QLabel("Injection delay (seconds):")
        delay_label.setToolTip(
            "Wait at least this long after the game starts before injecting. "
            "Injection also waits for the game's window, so a DLL never loads "
            "into a game that has not opened yet.")
        delay_layout.addWidget(delay_label)

        self.delay_spin = SettingSpinBox()
        self.delay_spin.setRange(0, 60)
        self.delay_spin.setValue(int(self.settings.get("injector_delay", 5)))
        self.delay_spin.valueChanged.connect(lambda val: self._save_setting("injector_delay", val))
        self.delay_spin.setFixedWidth(80)
        self.delay_spin.setFixedHeight(30)
        delay_layout.addWidget(self.delay_spin)
        delay_layout.addStretch(1)
        injector_sec.addLayout(delay_layout)

        self.early_switch = self._switch(
            "Inject during the loading screen",
            self.settings.get("injector_early", False),
            "Inject as soon as the delay above has run out, without waiting "
            "for the game's window and main menu. For DLLs that change how "
            "the game starts up and do nothing once the menu is up. Clients "
            "such as Flarial expect the menu and can lose the mouse when "
            "injected earlier.")
        self.early_switch.toggled.connect(
            lambda on: self._save_setting("injector_early", on))
        injector_sec.addWidget(self.early_switch)
        injector_sec.addWidget(tool_row(
            "Open the DLL's settings folder", self.open_dll_settings,
            tip=DLL_SETTINGS_TIP))

        self._update_injector_settings_ui()

        editor = card_section(
            v, "Bedrock Editor",
            "Mojang's world-building tool, part of the game you already have: "
            "projects, brushes and scripted extensions instead of survival.")
        editor.addWidget(tool_row("Open Bedrock Editor",
                                  self._do_open_editor,
                                  tip="Start the selected Minecraft version in "
                                      "Editor mode instead of the game."))

        brtx = card_section(
            v, "BetterRTX",
            "Community ray tracing shaders, installed into the selected "
            "Minecraft version. Only presets made for that version are "
            "installed; the original shaders are kept and can be restored.")
        brtx.addWidget(tool_row("Install a BetterRTX preset…",
                                self._do_betterrtx_install,
                                tip="Pick a preset published on "
                                    "bedrock.graphics."))
        brtx.addWidget(tool_row("Install a .rtpack file…",
                                self._do_betterrtx_rtpack,
                                tip="Install a BetterRTX pack you downloaded."))
        brtx.addWidget(tool_row("Restore Minecraft's own ray tracing shaders",
                                self._do_betterrtx_restore,
                                tip="Remove BetterRTX from the selected "
                                    "Minecraft version."))

        shortcuts = card_section(v, "Shortcuts")
        shortcuts.addWidget(tool_row("Shortcuts to a game, a version or a profile…",
                                 self.open_shortcuts,
                                 tip="Make app menu and desktop shortcuts "
                                     "that each start one Minecraft."))
        shortcuts.addWidget(tool_row("Create direct launch shortcut (skips this window)…",
                                 self._do_play_shortcut,
                                 tip="Make a desktop/Steam shortcut that starts Minecraft "
                                     "straight away."))
        shortcuts.addWidget(tool_row("Create isolated Xbox account shortcut…",
                                 self._do_create_profile_shortcut,
                                 tip="Make a new profile with its own Xbox login, Wine "
                                     "prefix and worlds."))

        maintenance = card_section(v, "Maintenance")
        try:
            ack_status = gpu_crash_acknowledgement_status()
        except Exception:
            ack_status = None
        if ack_status and ack_status.can_acknowledge:
            self.gpu_ack_btn = tool_row("Acknowledge previous GPU incident…",
                lambda: self._offer_gpu_ack(ack_status) and self.gpu_ack_btn.hide(),
                danger=True,
                tip="Confirm the previous graphics-driver incident has been "
                    "checked, so PLAY is unblocked again.")
            maintenance.addWidget(self.gpu_ack_btn)
        maintenance.addWidget(tool_row(
            "Report a problem…", self.open_report,
            tip="Send the launcher's developers what they need to diagnose "
                "a problem: your description, system information and logs, "
                "with everything personal removed. You see all of it "
                "before anything is sent."))
        maintenance.addWidget(tool_row("Open logs folder",
                                   lambda: subprocess.Popen(["xdg-open", str(LOGS)],
                                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
                                   tip="Open the folder with launch and activity logs, "
                                       "useful for bug reports."))
        maintenance.addWidget(tool_row("Repair (reset Wine prefix)",
                                   lambda: threading.Thread(target=reset_prefix, daemon=True).start(),
                                   tip="Reset the Wine prefix Minecraft runs in. Fixes most "
                                       "'won't start' problems; worlds and settings are kept."))
        maintenance.addWidget(tool_row("Force stop Minecraft", kill_wine, danger=True,
                                   tip="Immediately terminate Minecraft and any Wine "
                                       "processes for this profile."))

        self.tools_status_label = QLabel("")
        self.tools_status_label.setStyleSheet(f"color:{self.theme.gold};")
        v.addWidget(self.tools_status_label)
        v.addStretch(1)
        return w

    def _do_open_editor(self):
        if self.stack.currentWidget() is self.settings_page:
            self.toggle_settings()
        self.do_play(editor=True)

    def _betterrtx_job(self, name, work, finished):
        """Run one BetterRTX step off the UI thread, errors in a dialog."""
        self.tools_status_label.setText("BetterRTX…")

        def done(result):
            self.tools_status_label.setText("")
            finished(result)

        def failed(message):
            self.tools_status_label.setText("")
            self.error_box("BetterRTX", message[:2000])

        w = Worker(work)
        w.done.connect(done)
        w.failed.connect(failed)
        self._start_worker(name, w)

    def _do_betterrtx_install(self):
        def listed():
            return (betterrtx.list_presets(),
                    betterrtx.game_material_version(), betterrtx.status())

        self._betterrtx_job("betterrtx-list", listed, self._pick_betterrtx)

    def _pick_betterrtx(self, result):
        presets, version, current = result
        # A preset that names another format is left out; one that names
        # none is checked against the downloaded files instead.
        usable = [p for p in presets
                  if p["material_version"] in (None, version)]
        if not usable:
            self.info_box(
                "BetterRTX",
                "No BetterRTX preset is made for this Minecraft version yet "
                f"(its shaders are format {version}; the newest presets are "
                "made for an older version). Try again after BetterRTX "
                "updates, or play a Minecraft version a preset was made for.")
            return
        labels = [p["name"] + ("" if p["material_version"] is not None
                               else "  (older preset)") for p in usable]
        header = (f"Installed now: {current['installed']}\n\n"
                  if current.get("installed") else "")
        label, chosen = OreInputDialog.getItem(
            self, "BetterRTX", header + "Preset to install:", labels, 0, False)
        if not chosen:
            return
        preset = usable[labels.index(label)]
        self._betterrtx_job(
            "betterrtx-install", lambda: betterrtx.install_preset(preset),
            lambda _game: self.info_box(
                "BetterRTX", f"{preset['name']} is installed. Use the Ray "
                "Traced graphics mode in a ray tracing world to see it."))

    def _do_betterrtx_rtpack(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Install a BetterRTX pack", "",
            "BetterRTX pack (*.rtpack *.zip);;All files (*.*)")
        if not path:
            return
        self._betterrtx_job(
            "betterrtx-install", lambda: betterrtx.install_rtpack(path),
            lambda _game: self.info_box(
                "BetterRTX", f"{Path(path).stem} is installed."))

    def _do_betterrtx_restore(self):
        self._betterrtx_job(
            "betterrtx-restore", betterrtx.restore,
            lambda changed: self.info_box(
                "BetterRTX",
                "Minecraft's own ray tracing shaders are back." if changed
                else "BetterRTX is not installed in this Minecraft version."))

    def _do_import(self, files=None):
        if not files:
            pick_paths(self, "Import Minecraft content",
                       "Minecraft content (*.mcpack *.mcaddon *.mcworld "
                       "*.mctemplate *.mcskin *.zip);;Minecraft for Windows "
                       "UWP package (*.appx *.msix *.appxbundle "
                       "*.msixbundle);;All files (*.*)",
                       self._do_import)
            return
        self.tools_status_label.setText("Importing…")

        def work():
            done, errs = [], []
            for f in files:
                try:
                    done.extend(import_content(f))
                except Exception as e:
                    errs.append(f"{Path(f).name}: {e}")
            return done, errs, bool(done) and _mc_running()

        def finished(result):
            from .gui_content import import_summary  # noqa: PLC0415
            done, errs, running = result
            self.tools_status_label.setText("")
            if any(item.startswith("Minecraft build:") for item in done):
                self.refresh_versions()
            self.info_box("Import", import_summary(done, errs, running))

        def failed(message):
            self.tools_status_label.setText("")
            self.error_box("Import", f"Could not import:\n{message}")

        w = Worker(work)
        w.done.connect(finished)
        w.failed.connect(failed)
        self._start_worker("import", w)

    def _do_inject(self):
        if not _mc_running():
            self.warn_box("DLL injector",
                "Start Minecraft first and wait for the main menu, then inject.")
            return
        last = self.settings.get("injector_dll") or ""
        dll, _ = QFileDialog.getOpenFileName(self, "Choose a client .dll to inject",
                                              str(Path(last).parent) if last else "",
                                              "Client DLL (*.dll);;All files (*.*)")
        if not dll:
            return
        self.tools_status_label.setText("Injecting…")

        def work():
            return run_injector(dll)

        def finished(name):
            # Written here rather than in work(): _save_setting reloads and
            # reassigns self.settings, which the GUI thread reads.
            self._save_setting("injector_dll", dll)
            self.tools_status_label.setText("")
            self.info_box("DLL injector", f"Injected {name} into Minecraft. ✓\n\n"
                           "(Native / AppImage only — not inside the Flatpak sandbox.)")

        def failed(msg):
            self.tools_status_label.setText("")
            self.error_box("DLL injector", f"Couldn't inject:\n{msg}")

        w = Worker(work)
        w.done.connect(finished)
        w.failed.connect(failed)
        self._start_worker("inject", w)

    def _on_injector_dll_type_toggled(self, dll_type):
        dll_type = dll_type if dll_type in ("file", "url") else ("url" if dll_type else "file")
        self._save_setting("injector_dll_type", dll_type)
        last_val = self.settings.get("injector_dll_url" if dll_type == "url" else "injector_dll_path") or ""
        self.dll_input.setText(last_val)
        self._update_injector_settings_ui()

    def _on_injector_dll_text_changed(self, text):
        on = self.dll_mode_combo.currentData() == "url"
        key = "injector_dll_url" if on else "injector_dll_path"
        self._save_setting(key, text)

    def _do_browse_dll(self):
        last = self.settings.get("injector_dll_path") or ""
        dll, _ = QFileDialog.getOpenFileName(self, "Choose a client .dll to inject",
                                              str(Path(last).parent) if last else "",
                                              "Client DLL (*.dll);;All files (*.*)")
        if dll:
            self.dll_input.setText(dll)
            self._save_setting("injector_dll_path", dll)

    def open_dll_settings(self):
        """Open where client DLLs keep their own settings (#399)."""
        key = ("injector_dll_url"
               if self.settings.get("injector_dll_type") == "url"
               else "injector_dll_path")
        dll = (self.settings.get(key) or "").strip()
        try:
            folder = dll_settings_dir(dll or None, create=True)
        except OSError as error:
            self.error_box("DLL settings",
                           f"Could not make the settings folder:\n{error}")
            return
        if folder is None:
            self.info_box(
                "DLL settings",
                "Play once first: client DLLs keep their settings in the "
                "game's Wine prefix, which the first launch creates.")
            return
        self._open_folder(folder)

    def _update_injector_settings_ui(self):
        is_url = self.dll_mode_combo.currentData() == "url"
        self.dll_browse_btn.setVisible(not is_url)
        if is_url:
            self.dll_input.setPlaceholderText("https://example.com/client.dll")
        else:
            self.dll_input.setPlaceholderText("Path to client.dll")

    def _do_create_profile_shortcut(self):
        name, ok = OreInputDialog.getText(self, "Create account profile",
            "Profile name (each profile has its own Xbox login, prefix and worlds):")
        if not ok or not name:
            return
        try:
            require_profile_shortcuts_supported()
            profile = create_profile(name)
            shortcut = write_profile_shortcut(name, profile_dir=profile)
            command = profile_launch_command(profile)
        except Exception as exc:
            self.error_box("Account profile", str(exc))
            return
        self.info_box("Account profile created",
            f"Created:\n{profile}\n\nDesktop shortcut:\n{shortcut}\n\n"
            "Add that shortcut as a non-Steam game for the matching Steam "
            f"user.\n\nDirect command:\n{command}")

    def _do_play_shortcut(self):
        try:
            require_shortcuts_supported()
            shortcut = write_play_shortcut()
            command = play_launch_command()
            pending = direct_launch_readiness()
        except Exception as exc:
            self.error_box("Direct launch shortcut", str(exc))
            return
        message = (f"Created:\n{shortcut}\n\nIt starts Minecraft straight away, with "
                   "no launcher window. Add it to Steam with 'Add a Non-Steam Game'.\n\n"
                   f"Direct command:\n{command}")
        if pending:
            message += "\n\nStill to do in the launcher:\n• " + "\n• ".join(pending)
        self.info_box("Direct launch shortcut", message)

    # ------------------------------------------------------------ changelog page
    def _build_changelog(self) -> QWidget:
        page = QFrame(); page.setObjectName("Page")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)

        self.changelog_tabs = QTabWidget()
        outer.addWidget(self.changelog_tabs, 1)
        self.game_changelog_view = _guard_links(QTextBrowser())
        self.launcher_changelog_view = _guard_links(QTextBrowser())
        self.changelog_tabs.addTab(self.game_changelog_view, "Game")
        self.changelog_tabs.addTab(self.launcher_changelog_view, "Launcher")
        return page

    # ------------------------------------------------------------ profiles page
    def _build_profiles_page(self) -> QWidget:
        return ProfilesPage(self)

    def toggle_mods(self):
        if self.mods_page is not None and \
                self.stack.currentWidget() is self.mods_page:
            self.stack.setCurrentWidget(self.hero_page)
            self._nav_follow_page()
        else:
            if self.mods_page is None:
                from .gui_mods import ModsPage
                self.mods_page = ModsPage(self)
                self.stack.addWidget(self.mods_page)
            self.stack.setCurrentWidget(self.mods_page)
            self.mods_page.opened()
            self._nav_follow_page(self.mods_page)

    def select_build(self, version, beta, edition=None):
        """Make the picker next to PLAY point at an installed build, as if it
        was picked there. False when the picker does not list it."""
        edition = edition or ("preview" if beta else "release")
        for label, entry in zip(self.ui_state.get("labels") or [],
                                self.ui_state.get("versions") or []):
            if entry.get("tag") == version and \
                    _version_edition_id(entry) == edition:
                self.select_edition(edition)
                self.set_version(label)
                return True
        return False

    def toggle_profiles(self):
        if self.stack.currentWidget() is self.profiles_page:
            self.stack.setCurrentWidget(self.hero_page)
            self._nav_follow_page()
        else:
            self.refresh_profiles()
            self.stack.setCurrentWidget(self.profiles_page)
            self._nav_follow_page(self.profiles_page)

    def refresh_profiles(self):
        self.profiles_page.refresh()

    def _switch_profile_row(self, path):
        if self._switch_profile_target(path):
            self.toggle_profiles()

    def _rename_profile_row(self, name, is_active):
        if is_active and (self.ui_state.get("launch_active") or self.ui_state.get("busy")):
            self.warn_box("Rename Profile",
                "Cannot rename the active profile while Minecraft or a task "
                "is running in this window.")
            return
        new_name, ok = OreInputDialog.getText(self, "Rename Profile", f"New name for '{name}':")
        if not ok or not new_name.strip() or new_name.strip() == name:
            return
        try:
            new_dir = rename_profile(name, new_name.strip())
            active_path = current_profile_info().get("path")
            if is_active and active_path is not None and Path(new_dir).resolve() != Path(active_path).resolve():
                self._switch_profile_row(new_dir)
                return
            self.refresh_profiles()
        except Exception as exc:
            self.error_box("Rename Profile", str(exc))

    def _delete_profile_row(self, name, is_active):
        if is_active:
            self.warn_box("Delete Profile", "Cannot delete the currently active profile.")
            return
        if not self.question_box("Delete Profile",
                f"Are you sure you want to delete profile '{name}'?\n\n"
                "This will permanently remove its worlds, settings, and player data."):
            return
        try:
            delete_profile(name)
            self.refresh_profiles()
        except Exception as exc:
            self.error_box("Delete Profile", str(exc))

    def load_changelogs(self, force=False):
        if self._changelog_loaded and not force:
            return
        self._changelog_loaded = True

        from .config import SELF_REPO
        loading = self._wrap_changelog_html("<i class='empty'>Loading…</i>")
        self.game_changelog_view.setHtml(loading)
        self.launcher_changelog_view.setHtml(loading)

        def error_html(e):
            return self._wrap_changelog_html(
                f"<b>Could not load changelog.</b><div class='release-date' "
                f"style='text-transform:none;margin-top:6px;'>{html.escape(e)}</div>")

        gw = Worker(lambda: mc_releases(fetch_all=False))
        gw.done.connect(lambda data: _alive(self) and _alive(self.game_changelog_view)
                         and self.game_changelog_view.setHtml(self._render_game_changelog_html(data)))
        gw.failed.connect(lambda e: _alive(self) and _alive(self.game_changelog_view)
                           and self.game_changelog_view.setHtml(error_html(e)))
        self._start_worker("changelog-game", gw)

        lw = Worker(lambda: gh_releases(SELF_REPO))
        lw.done.connect(lambda data: _alive(self) and _alive(self.launcher_changelog_view)
                         and self.launcher_changelog_view.setHtml(self._render_launcher_changelog_html(data)))
        lw.failed.connect(lambda e: _alive(self) and _alive(self.launcher_changelog_view)
                           and self.launcher_changelog_view.setHtml(error_html(e)))
        self._start_worker("changelog-launcher", lw)

    def _changelog_css(self) -> str:
        """Shared typography for both changelog tabs."""
        t = self.theme
        return f"""
        body {{
            font-family: -apple-system, "Segoe UI", "Inter", "Noto Sans", sans-serif;
            font-size: 13.5px;
            line-height: 1.55;
            color: {t.fg};
        }}
        h2.release-title {{
            font-size: 17px;
            font-weight: 700;
            color: {t.accent};
            margin: 0 0 2px 0;
        }}
        h2.release-title a {{ color: {t.accent}; text-decoration: none; }}
        div.release-date {{
            font-size: 11.5px;
            font-weight: 600;
            letter-spacing: 0.02em;
            text-transform: uppercase;
            color: {t.sub};
            margin: 0 0 10px 0;
        }}
        div.release-body p {{ margin: 0 0 8px 0; }}
        div.release-body h1, div.release-body h2, div.release-body h3 {{
            font-size: 14px; font-weight: 700; margin: 12px 0 4px 0; color: {t.fg};
        }}
        div.release-body li {{ margin: 0 0 4px 18px; }}
        div.release-body code {{
            background: {t.card2}; color: {t.accent};
            padding: 1px 5px; border-radius: 4px; font-family: monospace;
        }}
        div.release-body blockquote {{
            margin: 6px 0; padding: 4px 12px;
            border-left: 3px solid {t.accent};
            color: {t.sub}; background: {t.card2};
        }}
        div.release-body a {{ color: {t.accent}; }}
        hr {{
            border: none; border-top: 1px solid {t.border};
            margin: 18px 0;
        }}
        i.empty {{ color: {t.sub}; }}
        """

    def _wrap_changelog_html(self, body_html: str) -> str:
        return f"<html><head><style>{self._changelog_css()}</style></head><body>{body_html}</body></html>"

    def _md_to_html(self, text: str) -> str:
        """Small, dependency-free Markdown → HTML used for release bodies."""
        text = html.escape(text or "")
        text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
        text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
        # Only web links become live; anything else keeps its text. The URL
        # is already escaped with the rest of the text above.
        text = re.sub(
            r"\[([^\]]+)\]\(([^)]+)\)",
            lambda m: (f'<a href="{m.group(2)}">{m.group(1)}</a>'
                       if _web_link(html.unescape(m.group(2))) else m.group(1)),
            text)
        lines = []
        in_list = False
        for line in text.split("\n"):
            stripped = line.strip()
            if stripped.startswith("#"):
                if in_list:
                    lines.append("</ul>"); in_list = False
                n = min(3, len(stripped) - len(stripped.lstrip("#")))
                lines.append(f"<h{n+1}>{stripped.lstrip('#').strip()}</h{n+1}>")
            elif stripped.startswith(("* ", "- ", "+ ")):
                if not in_list:
                    lines.append("<ul>"); in_list = True
                lines.append(f"<li>{stripped[2:]}</li>")
            elif stripped.startswith(">"):
                if in_list:
                    lines.append("</ul>"); in_list = False
                lines.append(f"<blockquote>{stripped[1:].strip()}</blockquote>")
            elif stripped == "":
                if in_list:
                    lines.append("</ul>"); in_list = False
            else:
                if in_list:
                    lines.append("</ul>"); in_list = False
                lines.append(f"<p>{stripped}</p>")
        if in_list:
            lines.append("</ul>")
        return "\n".join(lines)

    def _render_launcher_changelog_html(self, rels) -> str:
        # Launcher versions only: the repository's other releases hold the
        # files it downloads (docs/release-files.md) and the daily test build.
        rels = [rel for rel in rels or []
                if re.fullmatch(r"v\d+(\.\d+)*", rel.get("tag_name") or "")]
        if not rels:
            return self._wrap_changelog_html("<i class='empty'>No releases found.</i>")
        parts = []
        for rel in rels:
            tag = rel.get("tag_name", "Unknown")
            name = rel.get("name")
            date = (rel.get("published_at") or "").split("T")[0]
            body = (rel.get("body") or "").strip()
            url = _href(rel.get("html_url"))
            title = f"{tag} — {name}" if name and name != tag else tag
            title_html = f'<a href="{url}">{html.escape(title)}</a>' if url else html.escape(title)
            parts.append(f"<h2 class='release-title'>{title_html}</h2>")
            parts.append(f"<div class='release-date'>{date}</div>")
            if body:
                parts.append(f"<div class='release-body'>{self._md_to_html(body)}</div>")
            parts.append("<hr>")
        return self._wrap_changelog_html("".join(parts))

    def _render_game_changelog_html(self, data) -> str:
        if not _alive(self) or not _alive(self.ver_label):
            return ""
        lab = self.ver_label.text()
        ui_wants_beta = "BETA" in lab if lab else False
        articles = []
        for art in data.get("articles", []):
            title = art.get("title", "Unknown Release")
            if not ("bedrock" in title.lower() or "beta" in title.lower() or "preview" in title.lower()):
                continue
            is_beta = "beta" in title.lower() or "preview" in title.lower()
            if is_beta == ui_wants_beta:
                articles.append(art)
        articles = articles[:40]

        if not articles:
            return self._wrap_changelog_html("<i class='empty'>No releases found.</i>")

        parts = []
        for art in articles:
            title = art.get("title", "Unknown Release")
            is_beta = "beta" in title.lower() or "preview" in title.lower()
            title = format_display_version(title, is_beta)
            date = (art.get("updated_at") or "").split("T")[0]
            body = art.get("body") or ""
            url = _href(art.get("html_url"))
            title_html = f'<a href="{url}">{html.escape(title)}</a>' if url else html.escape(title)
            parts.append(f"<h2 class='release-title'>{title_html}</h2>")
            parts.append(f"<div class='release-date'>{date}</div>")
            parts.append(f"<div class='release-body'>{body}</div>")  # already HTML from the API
            parts.append("<hr>")
        return self._wrap_changelog_html("".join(parts))

    # ------------------------------------------------------------ network
    def _start_network(self):
        """Everything the window fetches by itself, once it is allowed to."""
        if self._network_started:
            return
        self._network_started = True
        QTimer.singleShot(50, self.refresh_versions)
        QTimer.singleShot(80, self.refresh_hero_artwork)
        QTimer.singleShot(200, self.check_for_update_async)
        QTimer.singleShot(300, self._load_edition_logos)
        if self.settings.get("home_featured", True) \
                and _alive(getattr(self, "featured", None)):
            QTimer.singleShot(400, self.featured.load)

    def _banner(self, text, color=None):
        """A strip under the title bar; returns (frame, its button row)."""
        bar = QFrame(); bar.setObjectName("CardFlat")
        v = QVBoxLayout(bar)
        v.setContentsMargins(14, 10, 14, 10)
        lab = QLabel(text)
        lab.setWordWrap(True)
        lab.setTextFormat(Qt.PlainText)
        if color:
            lab.setStyleSheet(f"color:{color}; font-weight:700;")
        v.addWidget(lab)
        row = QHBoxLayout()
        row.addStretch(1)
        v.addLayout(row)
        self._outer.insertWidget(1, bar)
        return bar, row

    def _show_network_notice(self):
        """The first-run question: what is contacted, before anything is.

        A window-modal dialog over the launcher. Until it is answered the
        launcher fetches nothing by itself; closing it without a choice
        records nothing, loads only what the window needs to show the
        versions (as Off does), and asks again at the next start.
        """
        if not _alive(self) or self.centralWidget() is None \
                or _alive(getattr(self, "_network_notice", None)):
            return
        dlg = NetworkChoiceDialog(self, self.theme)
        self._network_notice = dlg
        dlg.chosen.connect(self._choose_network_mode)
        dlg.rejected.connect(self._network_notice_dismissed)
        dlg.open()

    def _network_notice_dismissed(self):
        self._network_notice = None
        if not self._network_started:
            self._start_network()

    def _choose_network_mode(self, mode):
        self._save_setting(netpolicy.SETTING, mode)
        feed.forget()
        notice = getattr(self, "_network_notice", None)
        self._network_notice = None
        if _alive(notice):
            notice.blockSignals(True)
            notice.accept()
            notice.deleteLater()
        combo = getattr(self, "network_mode_combo", None)
        if _alive(combo):
            index = combo.findData(mode)
            if index >= 0 and index != combo.currentIndex():
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)
        self._refresh_network_status()
        if self._network_started:
            if mode == "auto":
                self.check_for_update_async()
        else:
            self._start_network()

    def _show_network_details(self):
        """Open Settings on the Network tab, where the full list is."""
        if self.stack.currentWidget() is not self.settings_page:
            self.stack.setCurrentWidget(self.settings_page)
        self.settings_tabs.setCurrentIndex(self._network_tab)

    def _build_network_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        updates = card_section(
            v, "Updates and data fixes",
            "The launcher can look for its own updates and for a small "
            "signed data file: fixes for new Minecraft builds, replacement "
            "components and incident notices, without a new release.")
        row = QHBoxLayout()
        row.addWidget(QLabel("Check for updates:"))
        self.network_mode_combo = SettingComboBox()
        for key in netpolicy.MODES:
            self.network_mode_combo.addItem(netpolicy.MODE_LABELS[key], key)
            self.network_mode_combo.setItemData(
                self.network_mode_combo.count() - 1,
                netpolicy.MODE_HELP[key], Qt.ToolTipRole)
        current = netpolicy.mode(self.settings)
        if current is None:
            self.network_mode_combo.setPlaceholderText("Not chosen yet")
            self.network_mode_combo.setCurrentIndex(-1)
        else:
            self.network_mode_combo.setCurrentIndex(
                self.network_mode_combo.findData(current))
        self.network_mode_combo.currentIndexChanged.connect(
            lambda i: i >= 0 and self._choose_network_mode(
                self.network_mode_combo.itemData(i)))
        row.addWidget(self.network_mode_combo)
        row.addStretch(1)
        updates.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("Release channel:"))
        self.update_channel_combo = SettingComboBox()
        self.update_channel_combo.addItem("Stable", "stable")
        self.update_channel_combo.addItem("Pre-release", "prerelease")
        self.update_channel_combo.setCurrentIndex(
            1 if netpolicy.channel(self.settings) == "prerelease" else 0)
        self.update_channel_combo.setToolTip(
            "Pre-release also offers versions published for testing before "
            "they become the stable release.")
        self.update_channel_combo.currentIndexChanged.connect(
            lambda i: self._save_setting(
                netpolicy.CHANNEL_SETTING,
                self.update_channel_combo.itemData(i)))
        row.addWidget(self.update_channel_combo)
        row.addStretch(1)
        updates.addLayout(row)

        updates.addWidget(tool_row(
            "Check now", lambda: self.check_for_update_async(manual=True),
            tip="Look for a launcher update and refresh the data file once, "
                "whatever the setting above."))
        self.network_status = QLabel()
        self.network_status.setWordWrap(True)
        self.network_status.setObjectName("Muted")
        updates.addWidget(self.network_status)
        # Filled when the tab is opened: naming the install kind asks the
        # package database, which is not worth doing for every window.

        hosts = card_section(
            v, "What the launcher connects to",
            "The complete list. Only the first group happens by itself, and "
            "only if you allow it above.")
        listing = QLabel(netpolicy.disclosure_html())
        listing.setTextFormat(Qt.RichText)
        listing.setWordWrap(True)
        listing.setTextInteractionFlags(Qt.TextSelectableByMouse)
        hosts.addWidget(listing)
        v.addStretch(1)
        return w

    def _refresh_network_status(self):
        label = getattr(self, "network_status", None)
        if not _alive(label):
            return
        lines = ["This install: " + describe_install()]
        try:
            state = feed.status()
        except Exception:
            state = {"in_service": False, "serial": None}
        if not state["in_service"]:
            lines.append("Data file: not in service in this build.")
        elif netpolicy.mode(self.settings) == "off":
            lines.append("Data file: ignored (updates are off).")
        elif state["serial"]:
            lines.append(f"Data file: {state['serial']}, signature valid.")
        else:
            lines.append("Data file: none fetched yet.")
        label.setText("\n".join(lines))

    def _report_rollback(self):
        note = rollback.last_rollback()
        if note and _alive(self) and self.centralWidget() is not None:
            bar, row = self._banner(
                f"The update to v{note.get('from')} did not start on this "
                f"system, so v{note.get('to')} was put back. Please report "
                "it.", self.theme.red)
            row.addWidget(btn("OK", lambda: bar.setParent(None),
                              kind="flat", w=64, h=30))

    def _show_notices(self):
        """Incident notices from the signed data file, once each."""
        if not _alive(self) or self.centralWidget() is None:
            return
        try:
            notices = feed.notices(
                minecraft=self.settings.get("mc_version"),
                settings=self.settings)
        except Exception:
            return
        dismissed = set(self.settings.get("dismissed_notices") or [])
        shown = self.__dict__.setdefault("_notices_shown", set())
        for notice in notices:
            key = notice["id"]
            if key in dismissed or key in shown:
                continue
            shown.add(key)
            text = notice["title"]
            if notice.get("text"):
                text += "\n" + notice["text"]
            color = {"critical": self.theme.red,
                     "warning": self.theme.blue}.get(notice.get("level"))
            bar, row = self._banner(text, color)
            url = notice.get("url")
            if url:
                row.addWidget(btn(
                    "Open", lambda _=False, u=url: subprocess.Popen(
                        ["xdg-open", u], stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL),
                    kind="flat", w=64, h=30))
            row.addWidget(btn(
                "Dismiss", lambda _=False, b=bar, k=key:
                self._dismiss_notice(b, k), kind="flat", w=80, h=30))

    def _dismiss_notice(self, bar, key):
        bar.setParent(None)
        self.settings = load_settings()
        kept = [k for k in (self.settings.get("dismissed_notices") or [])
                if k != key][-49:]
        self.settings["dismissed_notices"] = kept + [key]
        save_settings(self.settings)

    # ------------------------------------------------------------ self-update
    def check_for_update_async(self, manual=False):
        """Look for a launcher update and fresh data, when that is allowed.

        "auto" does it at startup. "ask" offers a button instead, and "off"
        does nothing; `manual` is that button, or Check now in Settings, and
        is its own permission for one check.
        """
        mode = netpolicy.mode(self.settings)
        if not manual and mode != "auto":
            self._show_notices()
            if mode == "ask" and not _alive(getattr(self, "_ask_bar", None)):
                bar, row = self._banner(
                    "Check for launcher updates and data fixes?")
                self._ask_bar = bar
                row.addWidget(btn("Not now", lambda: bar.setParent(None),
                                  kind="flat", w=80, h=30))
                row.addWidget(btn(
                    "Check now",
                    lambda: (bar.setParent(None),
                             self.check_for_update_async(manual=True)),
                    kind="primary", w=112, h=30))
            return

        def work():
            data = feed.refresh() if manual else feed.refresh_if_due()
            return data, check_for_update()

        def done(result):
            if not _alive(self):
                return
            (data_state, _detail), rel = result
            self._refresh_network_status()
            self._show_notices()
            if rel:
                self._show_update_banner(rel)
            elif manual:
                self.set_status(
                    f"{PRETTY} {VERSION} is up to date."
                    + (" Data fixes updated." if data_state == "updated"
                       else ""))

        w = Worker(work)
        w.done.connect(done)
        self._start_worker("update-check", w)

    def _show_update_banner(self, rel):
        if not _alive(self) or self.centralWidget() is None:
            return
        bar = QFrame(); bar.setObjectName("CardFlat")
        h = QHBoxLayout(bar)
        lab = QLabel(f"⟳  Update available — v{rel['version']}  (you have {VERSION})")
        lab.setStyleSheet(f"color:{self.theme.blue}; font-weight:700;")
        h.addWidget(lab)
        h.addStretch(1)
        h.addWidget(btn("Later", lambda: bar.setParent(None), kind="flat", w=64, h=30))
        h.addWidget(btn("Update now", lambda: self._run_update(rel, bar), kind="primary", w=112, h=30))
        self.centralWidget().layout().insertWidget(1, bar)

    def _run_update(self, rel, banner):
        banner.setParent(None)
        self.set_status(f"Updating to v{rel['version']}…")
        self._show_bar_busy()

        w = Worker(self_update, rel)
        w.progress.connect(self.set_progress)

        def done(result):
            state, msg = result
            self.end_progress()
            self.set_status(
                msg, self.theme.green if state == "ok"
                else (self.theme.red if state == "error" else None))
            if state == "ok":
                self._restart_prompt()

        w.done.connect(done)
        self._start_worker("update", w)

    def _restart_prompt(self):
        """Offer the new version, but never while a launch is active.

        The restart is an execv: this process is replaced where it stands, so
        the launch thread never reaches its teardown and the GPU safety marker
        stays "running". execv keeps the PID and its start time, which is how
        a marker names its launcher, so the new launcher took the marker for
        a launch of its own still running and refused every PLAY until it was
        started again from scratch. The question waits for the game to close:
        _offer_pending_restart asks it then.
        """
        if not self.ui_state.get("launch_active"):
            if not self.question_box("Update installed",
                                     "Restart now to run the new version?"):
                return
            # PLAY can start while the question is open: a Store sign-in that
            # completes in the meantime resumes it by itself.
            if not self.ui_state.get("launch_active"):
                self.relaunch_app()
                return
        self.ui_state["restart_pending"] = True

    def _offer_pending_restart(self):
        """The launch is over: ask what the update held back for it.

        Not yet while PLAY carries on by itself -- the GPU acknowledgement
        resumes it at once, a Store sign-in once it completes.
        """
        if (not self.ui_state.get("restart_pending")
                or self.ui_state.get("launch_active")
                or self.ui_state.get("store_login_active")):
            return
        del self.ui_state["restart_pending"]
        self._restart_prompt()

    def relaunch_app(self):
        self.na.stop()
        try:
            if os.environ.get("APPIMAGE"):
                os.execv(os.environ["APPIMAGE"], [os.environ["APPIMAGE"], "gui"])
            # Only `python3 -m bol` comes back with -m: a .pyz's __main__
            # has a spec too, named "__main__", and a new interpreter could
            # not find bol outside the archive.
            main_spec = getattr(sys.modules.get("__main__"), "__spec__", None)
            if main_spec and main_spec.name == "bol.__main__":
                os.execv(sys.executable, [sys.executable, "-m", "bol", "gui"])
            tgt = os.path.realpath(sys.argv[0] or __file__)
            os.execv(sys.executable, [sys.executable, tgt, "gui"])
        except Exception:
            QApplication.instance().quit()

    # ------------------------------------------------------------ controller
    def apply_controller_nav(self, enabled):
        """Start or stop watching for controllers, from the Settings switch."""
        if not enabled:
            nav, self.nav = self.nav, None
            if nav is not None:
                nav.stop()
                self._on_nav_devices(())
            self._refresh_controller_status()
            return
        if self.nav is not None:
            return
        nav = ControllerNav(
            self,
            accent=self.theme.accent,
            on_back=self._controller_back,
            # Whatever the big button says right now -- PLAY, or KILL once
            # the game is running.
            on_start=self.play_btn.click,
            on_devices=self._on_nav_devices,
            primary_item=lambda: self.play_btn,
            # The pad keeps reporting while Minecraft is in the foreground
            # and this window is still alive behind it.
            accepts_input=lambda: not self.ui_state.get("launch_active"))
        if not nav.start():
            self._refresh_controller_status()
            return
        self.nav = nav
        self._on_nav_devices(nav.device_names)

    def _stop_controller_nav(self):
        """Let go of the controller: the window is closing."""
        nav, self.nav = self.nav, None
        if nav is not None:
            nav.stop()

    def _controller_back(self):
        """What B does with nothing opened over the window: leave the page
        the user is in, which is what Escape would do with a keyboard."""
        if self.stack.currentWidget() is self.settings_page:
            self.toggle_settings()
        elif self.stack.currentWidget() is self.changelog_page:
            self.toggle_changelog()
        elif self.stack.currentWidget() is self.profiles_page:
            self.toggle_profiles()
        elif self.mods_page is not None and \
                self.stack.currentWidget() is self.mods_page:
            self.toggle_mods()

    def _on_nav_devices(self, names):
        """A controller was plugged in or unplugged."""
        self._nav_devices = tuple(names)
        legend = getattr(self, "nav_legend", None)
        if legend is not None:
            if names and self.nav is not None:
                accent = self.theme.accent
                legend.setText("&nbsp;&nbsp;".join(
                    f'<b style="color:{accent}">{key}</b> {what}'
                    for key, what in (("A", "Select"), ("B", "Back"),
                                      ("Start", "Play"))))
                legend.show()
            else:
                legend.hide()
        self._refresh_controller_status()

    def _refresh_controller_status(self):
        """Say in Settings what the controller support is currently doing."""
        label = getattr(self, "controller_status", None)
        if label is None:
            return
        if self.nav is None:
            label.setText("Controller navigation is off.")
        elif self._nav_devices:
            label.setText("Ready — " + ", ".join(self._nav_devices))
        else:
            label.setText("Waiting for a controller. One plugged in now is "
                          "picked up without restarting the launcher.")

    # ------------------------------------------------------------ message boxes
    def _box(self, icon, title, message) -> OreMessageBox:
        return OreMessageBox(self, icon, title, message, theme=self.theme)

    def info_box(self, title, message):
        self._box(QMessageBox.Information, title, message).exec()

    def warn_box(self, title, message):
        self._box(QMessageBox.Warning, title, message).exec()

    def error_box(self, title, message, report=False):
        """An error; with `report`, a button that opens "Report a problem"
        with this error already in the comment, so a player who has no idea
        what the message means still sends it."""
        box = self._box(QMessageBox.Critical, title, message)
        if not report:
            box.exec()
            return
        report_button = box.addButton("Report a problem…",
                                      QMessageBox.ActionRole)
        box.setDefaultButton(box.addButton(QMessageBox.Ok))
        box.exec()
        if box.clickedButton() is report_button:
            self.open_report(
                title=title,
                comment="The launcher showed this error:\n" + message[:1500])

    def question_box(self, title, message) -> bool:
        box = self._box(QMessageBox.Question, title, message)
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    # ------------------------------------------------------------ close handling
    def closeEvent(self, event):
        if self._force_close:
            self._stop_controller_nav()
            self._release_workers()
            event.accept()
            return
        if self.ui_state.get("launch_active"):
            self.warn_box("Minecraft is running",
                "Close Minecraft first and wait for the launcher to report that "
                "it closed. To abort it, use Settings → Tools → Force stop Minecraft.")
            event.ignore()
            return
        if self.ui_state.get("busy"):
            self.warn_box("Operation in progress",
                "Wait for the current preparation task to finish before closing "
                "the launcher.")
            event.ignore()
            return
        self.na.stop()
        self._stop_controller_nav()
        self._release_workers()
        event.accept()
        # The app runs with setQuitOnLastWindowClosed(False) so that
        # "close the launcher when Minecraft starts" can drop the window while
        # the launch thread keeps supervising the game. That makes quitting an
        # explicit act: without this the event loop outlives the window and the
        # process stays resident forever. `_force_close` returns above, so the
        # close-on-launch path still leaves the loop running for LaunchWorker.
        QApplication.instance().quit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not isinstance(
                QApplication.focusWidget(), (QLineEdit, QPlainTextEdit, QTextEdit)):
            self.do_play()
        else:
            super().keyPressEvent(event)



# ======================================================================
# GPU safety incident acknowledgement (module-level, not a MainWindow method)
# ======================================================================

def _gpu_incident_safety_instruction(status):
    """Plain-text instruction that must be shown before an incident marker
    can be acknowledged. Module-level so it, and the confirmation flow
    below, are importable/testable without a QApplication."""
    return (
        "Continue only after repairing/updating the graphics driver and rebooting."
        if status.previous_boot_fault else
        "No fatal driver event was detected for this marker. Continue only "
        "after checking why the previous session or machine stopped.")


def _offer_gpu_incident_acknowledgement(
        window, status, prefix="",
        title="Acknowledge previous GPU incident", then=None):
    """Confirm + acknowledge a GPU safety incident marker.

    `window` only needs question_box/info_box/error_box(title, message). The
    eligibility decision itself is never made here: acknowledge_gpu_crash()
    re-checks it under the launch lock, and a refusal is reported from its
    live status rather than the one passed in, in case it changed in the
    meantime. `then`, when given, is what the player was doing (PLAY),
    carried on once the acknowledgement is written instead of a note saying
    it was.
    """
    instruction = _gpu_incident_safety_instruction(status)
    message = prefix + status.message + "\n\n" + instruction + " Acknowledge now?"
    if not window.question_box(title, message):
        return False
    if acknowledge_gpu_crash():
        if then is not None:
            then()
            return True
        window.info_box(
            "GPU safety",
            "The previous-boot incident was acknowledged. "
            "PLAY will still run all current graphics safety checks.")
        return True
    window.error_box("GPU safety", gpu_crash_acknowledgement_status().message)
    return False


# ======================================================================
# Entry point
# ======================================================================

# Keeps the stop-signal notifier and its pipe alive with the application.
_STOP_SIGNAL_WATCH = []


def _watch_stop_signals(app, fds=None):
    """Let a stop signal reach the launch thread while Qt idles in C++.

    Python runs a signal handler only when the main thread next runs Python,
    and Qt's event loop can wait in C++ for as long as nothing happens on
    screen: a SIGTERM was measured waiting 3.5 s. The C-level handler writes
    to a wakeup pipe, and this notifier wakes the loop, which runs the
    handler and then holds the main thread until the launch thread has
    finished its teardown (supervision.hold_until_session_ends). ``fds`` is
    a (non-blocking read, write) pair to use instead of a new pipe, for
    tests.
    """
    if fds is None:
        read_fd, write_fd = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        signal.set_wakeup_fd(write_fd, warn_on_full_buffer=False)
    else:
        read_fd, write_fd = fds
    notifier = QSocketNotifier(read_fd, QSocketNotifier.Type.Read, app)

    def woken():
        try:
            while os.read(read_fd, 512):
                pass
        except OSError:
            pass
        supervision.hold_until_session_ends()

    notifier.activated.connect(woken)
    _STOP_SIGNAL_WATCH[:] = [notifier, read_fd, write_fd]
    return notifier


def gui():
    """Launch the PySide6 GUI."""
    from .deps import ensure_gui_deps
    ensure_gui_deps()
    _resolve_gui_display(os.environ)
    _set_process_name(PRETTY)

    # Set application identity before constructing QApplication so Qt 6's
    # xdg-desktop-portal HostRegistry registers the final app ID once instead
    # of failing a second registration on the same D-Bus connection.
    QApplication.setApplicationName(PRETTY)
    QApplication.setDesktopFileName(_desktop_file_name())
    app = QApplication.instance() or QApplication(_qt_argv(sys.argv))
    # No setApplicationDisplayName: Qt's xcb and Wayland windows append an
    # explicit display name to every title that does not end with it, so the
    # updates window would read "BedrockOnLinux: updates — BedrockOnLinux".
    app.setStyle("Fusion")
    # "Close the launcher when Minecraft starts" closes the window while the
    # launch thread is still supervising the game; the process itself exits
    # once that thread finishes (see MainWindow._close_for_game).
    app.setQuitOnLastWindowClosed(False)
    # A poweroff, or a stopped scope, with the game running: the launch
    # thread finishes its teardown before the process goes (bol/supervision.py).
    if supervision.install():
        _watch_stop_signals(app)

    try:
        window = MainWindow()
    except Exception as e:
        _desktop_error(f"GUI failed to start ({e}). Use the command line instead.")
        return

    window.show()
    # Opened by a shortcut that starts its game from the launcher (#392).
    from .gui_shortcuts import start_pending
    start_pending(window)
    app.exec()
