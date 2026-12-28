"""bol.gui — the desktop GUI (PySide6)."""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import ctypes
import gc
import html
import inspect
import math
import os
import random
import re
import shutil
import signal
import socket
import stat
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QSize,
    QSocketNotifier,
    Qt,
    QThread,
    QTimer,
    QVariantAnimation,
    Signal,
    Slot,
    qInstallMessageHandler,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QTextBrowser,
    QTextEdit,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import (
    artwork,
    betterrtx,
    cachyos,
    discord,
    engine_arch,
    feed,
    gpus,
    i18n,
    icons,
    javaedition,
    launcherwindow,
    log,
    netpolicy,
    opener,
    proxy,
    rollback,
    saves,
    serverbrowser,
    steamlaunch,
    supervision,
)
from .auth import (
    XBL_SIGN_IN_SETTING,
    NativeAuth,
    cached_xbl_avatar,
    download_account_differs,
    fetch_xbl_avatar,
    msa_gamertag,
    msa_logout,
    msa_signed_in,
    msa_signed_out_by_update,
    msa_xuid,
    xbl_sign_in_enabled,
)
from .branding import (
    SPLASH_LINUX,
    SPLASH_MINECRAFT,
    SPLASH_NONE,
    SPLASH_SETTING,
    game_splashes,
    launcher_splashes,
    splash_choice,
)
from .config import (
    APP,
    FLATPAK_APP_ID,
    GAMES,
    LOGS,
    PRETTY,
    VERSION,
    WINEGDK_BUILD_REV,
    clear_install_location,
    default_install_location,
    get_install_location,
    is_relocation_allowed,
)
from .content import game_content_dir, import_content
from .doctor import acknowledge_gpu_crash, gpu_crash_acknowledgement_status
from .games import (
    installed_builds,
    installed_versions,
    is_bedrock,
    keeps_up_to_date,
    list_editions,
    list_versions,
    remove_build,
    version_dir,
    version_label,
)
from .gamesetup import setup_or_join
from .gui_installations import InstallationsPage
from .gui_profiles import ProfilesPage
from .i18n import tr, trn
from .inject import dll_settings_dir, log_game_not_found, run_injector
from .launch import (
    direct_launch_readiness,
    launch,
    session_notice_title,
    single_window_session,
)
from .log import (
    _LEVELS,
    BolError,
    Cancelled,
    desktop_notify,
    failure_message,
    info,
    is_fixable,
    warn,
)
from .mc_style import (
    McAvatarBadge,
    McChevron,
    McClickableBox,
    McHeaderTab,
    McIconToggleButton,
    McPlayButton,
    McRailActionButton,
    McRailEditionButton,
    MinecraftStage,
    OreHelpBadge,
    OreInputDialog,
    OreMessageBox,
    OreScrollArea,
    OreTabWidget,
    StaysOverWindow,
    _HoverAnimMixin,
    _lerp_color,
    enable_smooth_scroll,
    fade_in_widget,
    load_minecraft_font,
    make_block_pixmap,
    make_chest_pixmap,
    make_edition_fallback_pixmap,
    make_instant_press,
    make_news_pixmap,
    make_settings_pixmap,
    make_steam_pixmap,
    ui_font,
    wrap_ore_dialog,
)
from .navigation import ControllerNav, KeyboardFocusRing, TabShowsFocus
from .neterrors import said_plainly, unreachable
from .playguard import AlreadyRunning
from .prefix import _mc_running, kill_wine, prefix_operation_lock, reset_prefix
from .profiles import (
    check_profile_name,
    create_profile,
    current_profile_info,
    current_profile_name,
    delete_profile,
    is_python_script,
    list_profiles,
    open_profile_window,
    play_launch_command,
    profile_launch_command,
    profile_shortcuts_supported,
    relaunch_with_profile,
    rename_profile,
    require_profile_shortcuts_supported,
    require_shortcuts_supported,
    write_play_shortcut,
    write_profile_shortcut,
)
from .relocation import DIRS_TO_MOVE, FILES_TO_MOVE, migrate_data, paths_overlap
from .update import (
    check_for_update,
    describe_install,
    install_waiting,
    self_update,
    update_kind,
)
from .util import (
    INJECTOR_DELAY_MAX,
    download_hooks,
    format_display_version,
    gh_releases,
    load_settings,
    mc_releases,
    progress_step_name,
    save_settings,
)

try:
    import shiboken6
except ImportError:  # pragma: no cover - shiboken6 ships alongside PySide6
    shiboken6 = None

# QProgressBar counts in C++ ints, so a download measured in bytes gets a
# scale of its own and the byte counts stay in Python, where they fit. Fine
# enough for a bar: one step is a tenth of a percent.
BAR_STEPS = 1000

# What a bar says while a download, or a step of a longer job, names itself:
# xodus-cli, the engine and the launcher update on PLAY's bar (#481), and the
# steps that prepare a UWP build (bol.util.progress_step), on PLAY's bar and
# on the Installations page alike. English, translated where it is shown. A
# text without {pct} is a step with nothing to count: it is said with the bar
# sweeping.
NAMED_PROGRESS = {
    "xodus-cli": "Downloading the sign-in helper (xodus-cli)…  {pct}%",
    "engine": "Downloading the game engine…  {pct}%",
    "java-launcher": "Downloading Mojang's launcher…  {pct}%",
    "update": "Downloading the launcher update…  {pct}%",
    "wine-uwp": "Downloading the UWP engine (wine-uwp)…  {pct}%",
    "windows-files": "Downloading the Windows files for wine-uwp…  {pct}%",
    "d3d-runtime": "Downloading the DirectX runtimes…  {pct}%",
    "symbols": "Downloading the debug symbols for wine-uwp…  {pct}%",
    "store-engagement": "Downloading the Microsoft Store framework…  {pct}%",
    "prefix": "Building the Wine prefix for the UWP builds (a few minutes)…",
}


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


#: Approximate visual lines rendered per batch in the What's New browser.
CHANGELOG_LINES_PER_BATCH = 100


def _strip_tags_text(fragment: str) -> str:
    """Visible plain text of an HTML fragment, with entities decoded."""
    if not fragment:
        return ""
    plain = re.sub(r"<[^>]+>", " ", fragment)
    plain = html.unescape(plain).replace("\xa0", " ")
    return " ".join(plain.split())


def _estimate_html_lines(fragment: str, chars_per_line: int = 84) -> int:
    """Estimate rendered visual lines for a single HTML block or list item."""
    low = fragment.lower()
    text = _strip_tags_text(fragment)
    if not text:
        return 1 if ("<hr" in low or "<br" in low) else 0
    lines = max(1, (len(text) + chars_per_line - 1) // chars_per_line)
    # Account for explicit <br> breaks and nested list items inside an <li>.
    br_count = low.count("<br")
    inner_li = max(0, low.count("<li") - 1)
    lines += br_count + inner_li
    if any(tag in low for tag in ("<h1", "<h2", "<h3", "<h4")):
        lines += 1
    return max(1, lines)


class _ChangelogBlockSplitter(HTMLParser):
    """Split arbitrary release-note HTML into balanced, splittable block chunks.

    Each emitted chunk is a ``(kind, html_fragment, approx_lines)`` tuple where
    ``kind`` is ``"block"``, ``"ul_li"`` or ``"ol_li"``. Splitting inside large
    articles and long bullet lists lets the changelog browser cap initial
    layout at ~100 lines and append subsequent batches on scroll without ever
    stalling the UI thread.
    """

    _VOID_TAGS = frozenset({
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    })
    _SKIP_CONTAINERS = frozenset({
        "figure", "picture", "video", "iframe", "svg", "script", "style",
    })
    _SKIP_VOIDS = frozenset({"img", "source"})
    _BLOCK_TAGS = frozenset({
        "p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "table",
    })
    _WRAPPER_TAGS = frozenset({"div", "section", "article", "main", "header", "footer"})
    _LIST_TAGS = frozenset({"ul", "ol"})

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.chunks: list[tuple[str, str, int]] = []
        self._skip_depth = 0
        self._list_stack: list[str] = []
        self._li_depth = 0
        self._block_tag: Optional[str] = None
        self._block_depth = 0
        self._buf: list[str] = []

    def _flush_loose(self):
        if not self._buf:
            return
        raw = "".join(self._buf).strip()
        self._buf = []
        if not _strip_tags_text(raw):
            return
        frag = f"<p>{raw}</p>"
        self.chunks.append(("block", frag, _estimate_html_lines(frag)))

    def _flush_block(self):
        if self._block_tag is None:
            self._flush_loose()
            return
        tag = self._block_tag
        raw = "".join(self._buf).strip()
        self._buf = []
        self._block_tag = None
        self._block_depth = 0
        if not raw:
            return
        if not raw.lower().endswith(f"</{tag}>"):
            raw = f"{raw}</{tag}>"
        if _strip_tags_text(raw) or "<hr" in raw.lower():
            self.chunks.append(("block", raw, _estimate_html_lines(raw)))

    def _flush_li(self):
        raw = "".join(self._buf).strip()
        self._buf = []
        self._li_depth = 0
        if not raw:
            return
        if not raw.lower().endswith("</li>"):
            raw = f"{raw}</li>"
        if _strip_tags_text(raw):
            kind = "ol_li" if (self._list_stack and self._list_stack[0] == "ol") else "ul_li"
            self.chunks.append((kind, raw, _estimate_html_lines(raw)))

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if self._skip_depth > 0:
            if t not in self._VOID_TAGS:
                self._skip_depth += 1
            return
        if t in self._SKIP_CONTAINERS:
            self._skip_depth = 1
            return
        if t in self._SKIP_VOIDS:
            return
        raw = self.get_starttag_text() or f"<{t}>"
        if t == "hr" and self._li_depth == 0 and self._block_tag is None:
            self._flush_loose()
            self.chunks.append(("block", "<hr>", 1))
            return
        if t in self._LIST_TAGS:
            if self._li_depth == 0:
                self._flush_block()
                self._list_stack.append(t)
            else:
                self._list_stack.append(t)
                self._buf.append(raw)
            return
        if t == "li":
            if self._li_depth == 0:
                self._flush_block()
                self._li_depth = 1
                self._buf = [raw]
            else:
                self._li_depth += 1
                self._buf.append(raw)
            return
        if self._li_depth > 0:
            self._buf.append(raw)
            return
        if t in self._BLOCK_TAGS:
            if self._block_tag is None:
                self._flush_loose()
                self._block_tag = t
                self._block_depth = 1
                self._buf = [raw]
            else:
                if t == self._block_tag:
                    self._block_depth += 1
                self._buf.append(raw)
            return
        if t in self._WRAPPER_TAGS and self._block_tag is None:
            self._flush_loose()
            return
        self._buf.append(raw)

    def handle_startendtag(self, tag, attrs):
        t = tag.lower()
        if self._skip_depth > 0 or t in self._SKIP_VOIDS or t in self._SKIP_CONTAINERS:
            return
        if t == "hr" and self._li_depth == 0 and self._block_tag is None:
            self._flush_loose()
            self.chunks.append(("block", "<hr>", 1))
            return
        raw = self.get_starttag_text() or f"<{t}/>"
        self._buf.append(raw)

    def handle_endtag(self, tag):
        t = tag.lower()
        if self._skip_depth > 0:
            if t not in self._VOID_TAGS:
                self._skip_depth = max(0, self._skip_depth - 1)
            return
        if t in self._SKIP_VOIDS or t in self._VOID_TAGS:
            return
        if t == "li" and self._li_depth > 0:
            self._buf.append("</li>")
            self._li_depth -= 1
            if self._li_depth == 0:
                self._flush_li()
            return
        if t in self._LIST_TAGS:
            if self._li_depth > 0:
                self._buf.append(f"</{t}>")
            if self._list_stack:
                self._list_stack.pop()
            return
        if self._li_depth > 0:
            self._buf.append(f"</{t}>")
            return
        if self._block_tag is not None and t == self._block_tag:
            self._buf.append(f"</{t}>")
            self._block_depth -= 1
            if self._block_depth <= 0:
                self._flush_block()
            return
        if t in self._WRAPPER_TAGS and self._block_tag is None:
            self._flush_loose()
            return
        if self._buf:
            self._buf.append(f"</{t}>")

    def handle_data(self, data):
        if self._skip_depth > 0:
            return
        self._buf.append(html.escape(data, quote=False))

    def handle_entityref(self, name):
        if self._skip_depth > 0:
            return
        self._buf.append(f"&{name};")

    def handle_charref(self, name):
        if self._skip_depth > 0:
            return
        self._buf.append(f"&#{name};")

    def finish(self) -> list[tuple[str, str, int]]:
        self.close()
        if self._li_depth > 0:
            self._flush_li()
        elif self._block_tag is not None:
            self._flush_block()
        else:
            self._flush_loose()
        return self.chunks


def _split_html_to_chunks(body_html: str) -> list[tuple[str, str, int]]:
    if not body_html:
        return []
    splitter = _ChangelogBlockSplitter()
    splitter.feed(body_html)
    return splitter.finish()


def _join_changelog_batch(batch: list[tuple[str, str, int]]) -> str:
    """Assemble a slice of changelog chunks into valid HTML, coalescing
    adjacent list items into a single <ul> or <ol>."""
    out: list[str] = []
    open_list: Optional[str] = None
    for kind, frag, _lines in batch:
        if kind == "ul_li":
            if open_list != "ul":
                if open_list:
                    out.append(f"</{open_list}>")
                out.append("<ul>")
                open_list = "ul"
            out.append(frag)
        elif kind == "ol_li":
            if open_list != "ol":
                if open_list:
                    out.append(f"</{open_list}>")
                out.append("<ol>")
                open_list = "ol"
            out.append(frag)
        else:
            if open_list:
                out.append(f"</{open_list}>")
                open_list = None
            out.append(frag)
    if open_list:
        out.append(f"</{open_list}>")
    return "".join(out)


class _PagedChangelogController:
    """Lazy-scroll renderer for a QTextBrowser changelog view.

    Renders at most ~``lines_per_batch`` (100) visual lines initially so opening
    or switching to What's New never stalls Qt's QTextDocument layout, and
    appends the next ~100 lines incrementally via QTextCursor.insertHtml when
    the user scrolls near the bottom.
    """

    def __init__(self, view: QTextBrowser, css_fn: Callable[[], str],
                 lines_per_batch: int = CHANGELOG_LINES_PER_BATCH):
        self.view = view
        self._css_fn = css_fn
        self.lines_per_batch = max(20, int(lines_per_batch))
        self._chunks: list[tuple[str, str, int]] = []
        self._cursor_idx = 0
        self._rendered = False
        self._sentinel_pos: Optional[int] = None
        self._loading_more = False
        self._load_more_scheduled = False
        bar = self.view.verticalScrollBar()
        if bar is not None:
            bar.valueChanged.connect(self._on_scroll)

    def _apply_css(self):
        doc = self.view.document()
        if doc is not None:
            doc.setDefaultStyleSheet(self._css_fn())

    def set_message(self, body_html: str):
        self._chunks = []
        self._cursor_idx = 0
        self._rendered = True
        self._sentinel_pos = None
        self._load_more_scheduled = False
        self._apply_css()
        self.view.setHtml(body_html)

    def set_chunks(self, chunks: list[tuple[str, str, int]],
                   empty_html: str = "<i class='empty'>No releases found.</i>",
                   defer_if_hidden: bool = False):
        self._chunks = list(chunks or [])
        self._cursor_idx = 0
        self._sentinel_pos = None
        self._load_more_scheduled = False
        self._empty_html = empty_html
        if not self._chunks:
            self.set_message(empty_html)
            return
        if defer_if_hidden and not self.view.isVisible():
            self._rendered = False
            return
        self._render_initial()

    def ensure_rendered(self):
        if not self._rendered and self._chunks:
            self._render_initial()

    def _take_batch(self) -> list[tuple[str, str, int]]:
        if self._cursor_idx >= len(self._chunks):
            return []
        batch: list[tuple[str, str, int]] = []
        lines = 0
        n = len(self._chunks)
        while self._cursor_idx < n:
            chunk = self._chunks[self._cursor_idx]
            chunk_lines = max(1, chunk[2])
            if batch and (lines + chunk_lines) > self.lines_per_batch:
                break
            batch.append(chunk)
            lines += chunk_lines
            self._cursor_idx += 1
        return batch

    @staticmethod
    def _more_footer_html() -> str:
        return (
            f"<p class='load-more'>{html.escape(tr('Scroll down to load more…'))}</p>"
        )

    def _render_initial(self):
        if not _alive(self.view):
            return
        self._rendered = True
        self._cursor_idx = 0
        self._sentinel_pos = None
        batch = self._take_batch()
        body = _join_changelog_batch(batch)
        self._apply_css()
        self.view.setHtml(body)
        if self._cursor_idx < len(self._chunks):
            cur = QTextCursor(self.view.document())
            cur.movePosition(QTextCursor.MoveOperation.End)
            self._sentinel_pos = cur.position()
            cur.insertHtml(self._more_footer_html())
        bar = self.view.verticalScrollBar()
        if bar is not None:
            bar.setValue(0)

    def _on_scroll(self, value: int):
        if (self._loading_more or self._load_more_scheduled
                or not self._rendered
                or self._cursor_idx >= len(self._chunks)):
            return
        bar = self.view.verticalScrollBar()
        if bar is None or bar.maximum() <= 0:
            return
        if value >= bar.maximum() - 180:
            self._load_more_scheduled = True
            QTimer.singleShot(0, self._append_next_batch)

    def _append_next_batch(self):
        self._load_more_scheduled = False
        if (not _alive(self.view) or self._loading_more
                or self._cursor_idx >= len(self._chunks)):
            return
        self._loading_more = True
        bar = self.view.verticalScrollBar()
        old_val = bar.value() if bar is not None else 0
        try:
            batch = self._take_batch()
            if not batch:
                return
            batch_html = _join_changelog_batch(batch)
            doc = self.view.document()
            cur = QTextCursor(doc)
            if self._sentinel_pos is not None:
                pos = min(self._sentinel_pos, max(0, doc.characterCount() - 1))
                cur.setPosition(pos)
                cur.movePosition(QTextCursor.MoveOperation.End,
                                 QTextCursor.MoveMode.KeepAnchor)
                cur.removeSelectedText()
            else:
                cur.movePosition(QTextCursor.MoveOperation.End)
            cur.insertHtml(batch_html)
            if self._cursor_idx < len(self._chunks):
                cur.movePosition(QTextCursor.MoveOperation.End)
                self._sentinel_pos = cur.position()
                cur.insertHtml(self._more_footer_html())
            else:
                self._sentinel_pos = None
        finally:
            if bar is not None:
                bar.setValue(old_val)
            self._loading_more = False


# This week's popular add-ons under PLAY are opt-in: the Play page is the
# game's key art and its PLAY button, as in the official launcher.
_HOME_FEATURED_DEFAULT = False
_HERO_HEIGHT = 352
# Less only on a window too short for the key art and the Play bar under it.
_HERO_MIN_HEIGHT = 240
_QWIDGETSIZE_MAX = (1 << 24) - 1
# The window's least size: half of a 1920 px screen, and a 1920 x 1080
# screen at 200 % (960 x 540 to the window) less its panel and title bar.
_WINDOW_MIN = (960, 460)
# The Play bar's two wings, the version on the left and the profile and logs
# on the right: 258px wide when the bar has room, and both alike down to
# 208px, so that PLAY stays in the middle of a window 960px wide.
_DOCK_WING = 258
_DOCK_WING_MIN = 208


class _RailEditions(OreScrollArea):
    """The rail's editions: all of them where the window has the room, as
    they always were; scrolled where it is too short for them, in place of
    pushing the window past the bottom of a small screen."""

    SHOWN_AT_LEAST = 2

    def sizeHint(self):
        content = self.widget()
        if content is None:
            return super().sizeHint()
        return content.sizeHint()

    def minimumSizeHint(self):
        content = self.widget()
        tiles = [] if content is None else [
            tile for tile in content.findChildren(QAbstractButton)
            if not tile.isHidden()]
        least = sum(tile.sizeHint().height()
                    for tile in tiles[:self.SHOWN_AT_LEAST])
        return QSize(0, least)


class _DockLabel(QLabel):
    """A label of the Play bar's boxes: drawn as any label while it fits,
    elided when the box is too narrow for it, as on a window 960 px wide
    or for a long profile name, instead of cut off mid-letter."""

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        least = self.fontMetrics().horizontalAdvance("…") * 4
        return QSize(min(hint.width(), least), hint.height())

    def shown_text(self):
        """The text as drawn at the label's width."""
        room = self.contentsRect().width()
        text = self.text()
        metrics = self.fontMetrics()
        if metrics.horizontalAdvance(text) <= room:
            return text
        return metrics.elidedText(text, Qt.ElideRight, room)

    def paintEvent(self, event):
        shown = self.shown_text()
        if shown == self.text():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        self.style().drawItemText(painter, self.contentsRect(),
                                  int(self.alignment()), self.palette(),
                                  self.isEnabled(), shown,
                                  self.foregroundRole())
        painter.end()


class _DockWing(QWidget):
    """One wing of the Play bar: as wide as it may be, narrower only when
    the bar is short of room, then exactly as much as the other wing."""

    def sizeHint(self):
        return QSize(_DOCK_WING, super().sizeHint().height())

    def minimumSizeHint(self):
        return QSize(_DOCK_WING_MIN, super().minimumSizeHint().height())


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

# Swatches offered by Settings -> Accent color (Ore's official hue set).
ORE_ACCENT_PRESETS = (
    "#3c8527",  # Ore green (release)
    "#e3a832",  # Ore gold (preview)
    "#c2352b",  # Ore red
    "#4a90d9",  # Ore blue
    "#8b5cf6",  # Ore purple
    "#14b8a6",  # Ore teal
)


def _accent_name(hexv):
    """What a preset is called, for its tip and for a screen reader: its
    hex code was all either had to say."""
    return {
        "#3c8527": tr("Green"), "#e3a832": tr("Gold"), "#c2352b": tr("Red"),
        "#4a90d9": tr("Blue"), "#8b5cf6": tr("Purple"), "#14b8a6": tr("Teal"),
    }.get(hexv, hexv)


def _auto_accent_pixmap(size: int) -> QPixmap:
    """The "follow game" swatch: pizza-cut wedges in the editions' accents."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    colours = ("#3c8527", "#e3a832", "#e07a1f", "#1ca7d6")
    # Each wedge is a triangle: apex at the centre, base on one edge.
    edges = (
        (0, 0, size, 0),          # top
        (size, 0, size, size),    # right
        (size, size, 0, size),    # bottom
        (0, size, 0, 0),          # left
    )
    c = size / 2
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    for hexv, (x1, y1, x2, y2) in zip(colours, edges):
        path = QPainterPath()
        path.moveTo(c, c)
        path.lineTo(x1, y1)
        path.lineTo(x2, y2)
        path.closeSubpath()
        p.fillPath(path, QColor(hexv))
    p.end()
    return pm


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
    edition: str = "release"
    custom_accent: str | None = None

    def _pick(self, light, dark):
        return dark if self.dark else light

    def _effective_edition(self) -> str:
        ed = str(self.edition or "release").lower()
        if self.beta and ed == "release":
            return "preview"
        return ed

    @staticmethod
    def _mix(a: QColor, b: QColor, t: float) -> str:
        """``t`` of ``a`` over ``b``, as a hex string."""
        return QColor(
            round(a.red() * t + b.red() * (1 - t)),
            round(a.green() * t + b.green() * (1 - t)),
            round(a.blue() * t + b.blue() * (1 - t)),
        ).name()

    def _custom_accent_triplet(self) -> tuple[str, str, str] | None:
        """(accent, accent_hov, accent_dim) derived from the user's hex, or
        None when the setting is empty or not a colour."""
        q = QColor(self.custom_accent or "")
        if not q.isValid():
            return None
        ground = QColor(self.bg if self.dark else "#ffffff")
        return (q.name(), q.lighter(112).name(),
                self._mix(q, ground, 0.18 if self.dark else 0.15))

    # The darkest a light theme's text sits on is the rail (#dad7d2): a
    # colour at most this luminous reads there at 4.5:1, as WCAG asks of
    # ordinary text, and white reads on it at better than that.
    _LIGHT_TEXT_LUMINANCE = 0.1127

    @staticmethod
    def _luminance(colour: QColor) -> float:
        def channel(value):
            value /= 255.0
            return (value / 12.92 if value <= 0.03928
                    else ((value + 0.055) / 1.055) ** 2.4)
        return (0.2126 * channel(colour.red())
                + 0.7152 * channel(colour.green())
                + 0.0722 * channel(colour.blue()))

    def _legible(self, hexv: str) -> str:
        """``hexv``, darkened just enough to be read as text in the light
        theme; as it is in the dark one."""
        colour = QColor(hexv)
        if self.dark or not colour.isValid():
            return hexv
        for _ in range(60):
            if self._luminance(colour) <= self._LIGHT_TEXT_LUMINANCE:
                break
            colour = colour.darker(104)
        return colour.name()

    def _accent_triplet(self) -> tuple[str, str, str]:
        """Return (accent, accent_hov, accent_dim) for the active edition.

        The accent is text too (badges, links, status lines) and carries
        white text: in the light theme it is darkened as far as reading
        either needs, and its hover a step further.
        """
        custom = self._custom_accent_triplet()
        accent, hover, dim = (custom if custom is not None
                              else self._edition_accent_triplet())
        legible = self._legible(accent)
        if legible != accent:
            hover = QColor(legible).darker(115).name()
        return legible, hover, dim

    def _edition_accent_triplet(self) -> tuple[str, str, str]:
        """(accent, accent_hov, accent_dim) of the active edition, ignoring
        any user override."""
        ed = self._effective_edition()
        if ed == "preview":
            return (self.gold, self.gold_hov, self.gold_dim)
        if ed == "java":
            return (
                self._pick("#8f5e30", "#b9824c"),
                self._pick("#774c24", "#cf9a64"),
                self._pick("#f3e6d8", "#2e2319"),
            )
        if ed == "dungeons":
            return (
                self._pick("#c46212", "#e07a1f"),
                self._pick("#ad540c", "#f59436"),
                self._pick("#fae5d2", "#332011"),
            )
        if ed == "dungeons2":
            return (
                self._pick("#4f43c9", "#7b6ff2"),
                self._pick("#4237ad", "#978cff"),
                self._pick("#e4e1fb", "#211d3d"),
            )
        if ed == "legends":
            return (
                self._pick("#1284ad", "#1ca7d6"),
                self._pick("#0d7196", "#3cc2f0"),
                self._pick("#d4eff7", "#122c36"),
            )
        if ed == "education":
            return (
                self._pick("#2b63c2", "#3f7de0"),
                self._pick("#2152a8", "#5c96f2"),
                self._pick("#dce8fa", "#17253b"),
            )
        if ed == "uwp":
            return (
                self._pick("#566d87", "#748ca8"),
                self._pick("#475c73", "#8aa3bf"),
                self._pick("#e0e7ef", "#222933"),
            )
        return (self.green, self.green_hov, self.green_dim)

    @property
    def bg(self):        return self._pick("#e6e6e6", "#181818")
    @property
    def fg(self):        return self._pick("#161616", "#f2f2f2")
    @property
    def sub(self):       return self._pick("#525252", "#b0b0b0")
    @property
    def muted(self):     return self._pick("#5e5e5e", "#969696")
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
    def red(self):       return self._pick("#b3261e", "#d64237")
    @property
    def red_hov(self):   return self._pick("#961d17", "#be342a")
    @property
    def green(self):     return self._pick("#2d6a1b", "#3c8527")
    @property
    def green_hov(self): return self._pick("#24571a", "#4ca032")
    @property
    def green_dim(self): return self._pick("#dfeedb", "#1e301a")
    @property
    def gold(self):      return self._pick("#7f5409", "#e3a832")
    @property
    def gold_hov(self):  return self._pick("#694507", "#f2ba49")
    @property
    def gold_dim(self):  return self._pick("#f7ead0", "#332816")
    @property
    def blue(self):      return "#4a90d9"
    @property
    def accent(self):     return self._accent_triplet()[0]
    @property
    def accent_hov(self): return self._accent_triplet()[1]
    @property
    def accent_dim(self): return self._accent_triplet()[2]

    # The dark theme's lightest surface text sits on is the rail (#312e2d):
    # a colour at least this luminous reads there at 4.5:1.
    _DARK_TEXT_LUMINANCE = 0.31

    def _ink(self, hexv: str) -> str:
        """``hexv`` as text: in the dark theme, lightened just enough to be
        read on the dark surfaces, its tinted badges included. The fills
        (buttons, which carry white text) keep ``hexv``."""
        colour = QColor(hexv)
        if not self.dark or not colour.isValid():
            return hexv
        white = QColor("#ffffff")
        for _ in range(60):
            if self._luminance(colour) >= self._DARK_TEXT_LUMINANCE:
                break
            colour = QColor(round(colour.red() * 0.94 + white.red() * 0.06),
                            round(colour.green() * 0.94 + white.green() * 0.06),
                            round(colour.blue() * 0.94 + white.blue() * 0.06))
        return colour.name()

    @property
    def accent_ink(self): return self._ink(self.accent)
    @property
    def green_ink(self):  return self._ink(self.green)
    @property
    def red_ink(self):    return self._ink(self.red)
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
        QLabel#Warn {{ color: {self.red_ink}; padding: 0px 4px 4px 4px; }}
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
            color: {self.accent_ink}; background: {self.accent_dim}; border-color: {self.accent};
        }}
        QLabel#Badge[tone="live"] {{
            color: {self.green_ink}; background: {self.green_dim}; border-color: {self.green};
        }}
        QPushButton#MoreBtn {{ padding: 6px 9px; }}
        QPushButton#DangerGhost {{
            background: {self.card2}; border: 1px solid {self.border}; color: {self.red_ink}; font-weight: 600;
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
            padding: 4px 12px;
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
            color: {self.red_ink}; font-size: 11px; padding: 4px 8px; border-radius: 0px;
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
            color: {self.red_ink};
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
            placeholder-text-color: {self.sub};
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
            color: {self.accent_ink};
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
            border-radius: 0px;
            padding: 0px;
            outline: none;
            selection-background-color: {self.accent_dim};
            selection-color: {self.accent_ink};
        }}
        QMenu::item {{ padding: 7px 16px; background: transparent; }}
        QMenu::separator {{ height: 1px; background: {self.border}; margin: 0px; }}
        QMenu::item:selected {{ background: {self.accent_dim}; color: {self.accent_ink}; }}
        QMenu::item:disabled {{ color: {self.muted}; }}
        QToolTip {{
            background: {self._pick("#f4f4f4", "#1f1f1f")};
            color: {self.fg};
            border: 1px solid {self._pick("#888888", "#0a0a0a")};
            border-radius: 0px;
            padding: 8px 10px;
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
        QProgressBar[phase="installing"]::chunk {{ background: #e3a832; border-radius: 0px; }}
        QTabWidget::pane {{
            border: none;
            border-top: 1px solid {self.border};
            background: transparent;
            top: 0px;
        }}
        QTabWidget#StandaloneTabs::tab-bar {{
            left: 24px;
        }}
        QTabWidget#StandaloneTabs QTabBar::tab {{
            padding: 10px 16px;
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
        QTabWidget[oreAnim="true"] QTabBar::tab {{ margin: 0px; }}
        QTabWidget[oreAnim="true"] QTabBar::tab:selected {{ border-bottom: 3px solid transparent; }}
        QScrollArea, QScrollArea > QWidget > QWidget {{ border: none; background: transparent; }}
        QScrollBar:vertical {{ width: 10px; background: transparent; }}
        QScrollBar::handle:vertical {{
            background: {self.card3}; border-radius: 0px; min-height: 24px;
        }}
        QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
        QSlider::groove:horizontal {{
            height: 6px;
            background: {self.card2};
            border: 1px solid {self.border};
            border-radius: 0px;
        }}
        QSlider::sub-page:horizontal {{
            background: {self.accent};
            border: 1px solid {self.border};
            border-radius: 0px;
        }}
        QSlider::handle:horizontal {{
            width: 14px;
            height: 16px;
            margin: -6px 0px;
            background: {self.fg};
            border: 1px solid #0a0a0a;
            border-radius: 0px;
        }}
        QSlider::handle:horizontal:hover {{ background: #ffffff; }}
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
    if not worker.isRunning() and worker.isFinished():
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

    # What the work is, for a system error that ends it to say "Could not
    # finish <doing>: …" (#502); a caller may set it on the worker. Left
    # None, the error is still said as a sentence, without it.
    doing = None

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
            # A system error is said as what was being done (#502).
            self.failed.emit(failure_message(exc, self.doing))

    def _emit_progress(self, got, total):
        self.progress.emit(got, total)


class LogBridge(QObject):
    """Marshals ``log._LOG_SINK`` calls (any thread) onto the UI thread."""
    line = Signal(str)


class WindowCallBridge(QObject):
    """Marshals a later start of the launcher for this profile, which asks
    this window to show itself (bol.launcherwindow), onto the UI thread.
    Carries the shortcut it was opened for, "" for none."""
    show = Signal(str)


def xbox_outage_text() -> str:
    """What the window says of an Xbox Live outage Microsoft reports."""
    return tr("Microsoft reports an outage of the Xbox Live sign-in. It is "
              "not your connection, and your account stays linked.")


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
    unreachable = Signal(str)
    # Xbox Live failed the same check, and Microsoft reports it down (#543).
    outage = Signal()
    window = Signal()
    failed = Signal(str)
    # A sign-in window (either account's) has loaded its first page.
    page = Signal()
    # What the downloads ahead of a sign-in window are doing, in the
    # player's words (#481): the Xbox Live sign-in's, and the download's.
    progress = Signal(str)
    store_progress = Signal(str)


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
        # A floor, not a cap: a translated label longer than the English one
        # widens the button instead of being cut off.
        b.setMinimumWidth(w)
        b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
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


class NetworkChoiceDialog(StaysOverWindow, TabShowsFocus, QDialog):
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

        # The first window a new player sees: every word of it in their
        # language.
        _frame, _tb, outer = wrap_ore_dialog(
            self, tr("{app}: updates", app=PRETTY), theme
        )
        # On the body, not the dialog: wrap_ore_dialog has given the dialog
        # its sheet already, and Qt kept using that one for the widgets made
        # after a second one, so the cards were never drawn nor lit.
        outer.parentWidget().setStyleSheet(f"""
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

        # Everything above the buttons scrolls, so that Continue stays on
        # screen: with the list open the dialog was 832 px tall, 912 in
        # Greek or Indonesian, on screens of 800 (Steam Deck) or 768.
        self.body_scroll = OreScrollArea()
        body = QWidget()
        content = QVBoxLayout(body)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(outer.spacing())
        self.body_scroll.setWidget(body)
        # It alone takes what height the dialog has; see _fit().
        outer.addWidget(self.body_scroll, 1)

        title = QLabel(tr("How should {app} go online?", app=PRETTY))
        title.setObjectName("Title")
        title.setStyleSheet("font-size: 19px;")
        title.setWordWrap(True)
        content.addWidget(title)

        fetched = (tr("So far only the Qt interface was downloaded (from "
                      "files.pythonhosted.org).")
                   if os.environ.get("BOL_BOOTSTRAP_FETCHED")
                   else tr("Nothing has been contacted yet."))
        intro = QLabel(tr(
            "{fetched} The launcher can check GitHub for its own updates "
            "and for a small signed data file of fixes (new Minecraft "
            "builds, incident notices). Installing Minecraft and signing in "
            "reach Microsoft and GitHub only when you use them.",
            fetched=fetched))
        intro.setObjectName("Sub")
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.PlainText)
        content.addWidget(intro)
        content.addSpacing(4)

        self.cards = {}
        # Wrapped labels in a fixed-width dialog get no height-for-width
        # pass: give each help line the height its known width needs.
        help_width = 560 - 2 * 26 - 2 * 16 - 4
        for key in self.ORDER:
            card = ChoiceCard(tr(netpolicy.MODE_LABELS[key]),
                              tr(netpolicy.MODE_HELP[key]),
                              badge=tr("Recommended") if key == "auto"
                              else None)
            card.help.setMinimumHeight(card.help.heightForWidth(help_width))
            card.picked.connect(lambda k=key: self._pick(k))
            self.cards[key] = card
            content.addWidget(card)
        self._pick("auto")

        privacy = QLabel(tr(netpolicy.NO_TELEMETRY))
        privacy.setObjectName("Privacy")
        privacy.setWordWrap(True)
        content.addSpacing(2)
        content.addWidget(privacy)

        self.disclosure = QLabel(netpolicy.disclosure_html())
        self.disclosure.setObjectName("Sub")
        self.disclosure.setWordWrap(True)
        self.disclosure.setTextFormat(Qt.RichText)
        self.disclosure.setTextInteractionFlags(Qt.TextSelectableByMouse)
        # In the body with the rest, which scrolls: in a scroll area of its
        # own, 200 px tall, the list scrolled inside the body that scrolled
        # too, two areas one in the other.
        self.disclosure_box = QWidget()
        box = QVBoxLayout(self.disclosure_box)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.disclosure)
        self.disclosure_box.hide()
        content.addWidget(self.disclosure_box)

        outer.addSpacing(6)
        foot = QHBoxLayout()
        self.details_btn = btn(tr("What is contacted…"),
                               self._toggle_details, kind="flat", h=36)
        foot.addWidget(self.details_btn)
        foot.addStretch(1)
        self.continue_btn = btn(tr("Continue"), self._confirm,
                                kind="primary", w=130, h=36)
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
        self.details_btn.setText(tr("Hide the list") if showing
                                 else tr("What is contacted…"))
        self._fit(self.frameGeometry().center().y())
        if showing:
            # Once the list has its place, and the scroll area its range.
            QTimer.singleShot(0, self._show_disclosure)

    def _show_disclosure(self):
        """The start of the list in sight: its first lines at least, as
        far as the body has room for them."""
        if _alive(self) and self.disclosure_box.isVisible():
            top = self.disclosure_box.y()
            half = min(200, self.disclosure_box.height()) // 2
            self.body_scroll.ensureVisible(0, top + half, 0, half)

    def _room(self, screen):
        """The height the screen has for the dialog, with a little air."""
        if screen is None:
            return 16777215
        return max(240, screen.availableGeometry().height() - 24)

    def _fit(self, middle=None, left=None, screen=None):
        """As tall as what it says, and no taller than the screen."""
        screen = screen or self.screen() or QApplication.primaryScreen()
        scroll = self.body_scroll
        self.layout().activate()
        # What the title bar, the margins and the buttons take: the scroll
        # area has all the rest.
        chrome = self.height() - scroll.height()
        # The wrapped lines get their height for the width they have; the
        # scroll area has none of its own to give.
        wanted = scroll.widget().layout().totalHeightForWidth(scroll.width())
        room = max(120, self._room(screen) - chrome)
        # No scroll bar at all when everything fits. Once shown, the bar took
        # its width from the text, which in some fonts then wrapped onto one
        # more line and kept the bar for good, with 15 px to scroll (DejaVu
        # Sans, the default font of many systems).
        scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarAlwaysOff if wanted <= room else Qt.ScrollBarAsNeeded)
        self.setFixedHeight(chrome + min(wanted, room))
        self._keep_on_screen(screen, middle, left)

    def _keep_on_screen(self, screen, middle=None, left=None):
        """Centred on ``middle`` if given, and inside the screen: grown
        downwards, the bottom with Continue could leave it."""
        if screen is None or not self.isVisible():
            return
        avail = screen.availableGeometry()
        frame = self.frameGeometry()
        top = frame.top() if middle is None else middle - frame.height() // 2
        top = max(avail.top(), min(top, avail.bottom() + 1 - frame.height()))
        if left is None:
            left = frame.left()
        else:
            left = max(avail.left(),
                       min(left, avail.right() + 1 - frame.width()))
        if (left, top) != (frame.left(), frame.top()):
            self.move(left, top)

    def _place_over_window(self):
        window = self.parentWidget()
        place = window.frameGeometry()
        # The window's screen: Qt says of the dialog the one it is on now.
        self._fit(place.center().y(),
                  place.left() + (place.width() - self.width()) // 2,
                  QApplication.screenAt(place.center()) or window.screen())

    def showEvent(self, event):
        super().showEvent(event)
        window = self.parentWidget()
        if window is not None and window.isVisible():
            self._place_over_window()
        else:
            self._fit()

    def _confirm(self):
        mode = self.mode
        self.accept()
        self.chosen.emit(mode)


class _OreComboItemDelegate(QStyledItemDelegate):
    """Crisp 0px Ore-UI dropdown row with left accent bar and active checkmark."""

    def __init__(self, popup: "_OreComboPopup", parent=None):
        super().__init__(parent)
        self._popup = popup

    def sizeHint(self, _option, _index):
        return QSize(160, 34)

    def paint(self, p: QPainter, option, index):
        p.save()
        p.setRenderHint(QPainter.Antialiasing, False)
        r = option.rect
        t = self._popup._theme()
        dark = getattr(t, "dark", True)
        accent = QColor(getattr(t, "accent", "#3c8527"))
        hovered = bool(option.state & QStyle.State_MouseOver)
        row = index.row()
        is_current = (row == self._popup._current_index)
        is_focused = bool(option.state & QStyle.State_Selected)

        if is_focused:
            bg = QColor("#3a3c3f" if dark else "#dcdcdc")
        elif hovered:
            bg = QColor("#353638" if dark else "#e4e4e4")
        elif is_current:
            bg = QColor("#2c2d2e" if dark else "#e8e8e8")
        else:
            bg = QColor("#242424" if dark else "#f5f5f5")
        p.fillRect(r, bg)

        # Subtle horizontal divider between stacked items
        if row > 0:
            p.fillRect(r.left(), r.top(), r.width(), 1,
                       QColor("#171718" if dark else "#c4c4c4"))

        # Active selection: crisp 3px left Ore accent bar
        if is_current:
            p.fillRect(r.left(), r.top(), 3, r.height(), accent)
        elif hovered or is_focused:
            p.fillRect(r.left(), r.top(), 3, r.height(),
                       QColor("#ffffff" if dark else "#1e1e1f"))

        # Item text
        p.setRenderHint(QPainter.TextAntialiasing, True)
        f = ui_font(
            option.font, 13,
            weight=QFont.Weight.Bold if (is_current or is_focused) else QFont.Weight.Medium,
        )
        p.setFont(f)
        fg = QColor("#ffffff" if dark else "#111111") if (
            is_current or hovered or is_focused
        ) else QColor("#d8d8d8" if dark else "#222222")
        p.setPen(fg)
        text_r = QRect(r.left() + 12, r.top(), r.width() - 36, r.height())
        elided = p.fontMetrics().elidedText(
            str(index.data() or ""), Qt.ElideRight, max(10, text_r.width())
        )
        p.drawText(text_r, Qt.AlignLeft | Qt.AlignVCenter, elided)

        # Crisp pixel-sharp checkmark on the selected item
        if is_current:
            cx = r.right() - 18
            cy = r.center().y()
            p.setRenderHint(QPainter.Antialiasing, True)
            pen = QPen(accent, 2.2)
            pen.setCapStyle(Qt.SquareCap)
            pen.setJoinStyle(Qt.MiterJoin)
            p.setPen(pen)
            p.drawLine(cx - 4, cy, cx - 1, cy + 3)
            p.drawLine(cx - 1, cy + 3, cx + 5, cy - 4)

        # Crisp Ore-UI inner focus border on keyboard / gamepad highlighted row
        if is_focused:
            p.setRenderHint(QPainter.Antialiasing, False)
            fc = QColor("#e6e8eb" if dark else "#1e1e1f")
            p.fillRect(r.left(), r.top(), r.width(), 1, fc)
            p.fillRect(r.left(), r.bottom(), r.width(), 1, fc)
            p.fillRect(r.right(), r.top(), 1, r.height(), fc)

        p.restore()


class _OreComboPopup(QFrame):
    """Frameless 0px Ore-UI dropdown list for SettingComboBox."""

    def __init__(self, combo: "SettingComboBox"):
        super().__init__(
            combo.window(),
            Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint,
        )
        self._combo = combo
        self._current_index = combo.currentIndex()
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setStyleSheet("background: transparent; border: none;")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)

        self.list = enable_smooth_scroll(QListWidget(self))
        self.list._nav_no_ring = True
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setFocusPolicy(Qt.StrongFocus)
        self.list.setStyleSheet(
            "QListWidget { background: transparent; border: none; padding: 0px; outline: none; }"
            "QListWidget::item { padding: 0px; border: none; }"
        )
        self.list.setItemDelegate(_OreComboItemDelegate(self, self.list))
        self.list.itemClicked.connect(self._on_item_clicked)
        self.list.itemActivated.connect(self._on_item_clicked)
        lay.addWidget(self.list)

    def _theme(self):
        win = self._combo.window()
        return getattr(win, "theme", None)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        t = self._theme()
        dark = getattr(t, "dark", True)
        w, h = self.width(), self.height()
        # Hard 0px 2px outer border + matte Ore-UI surface + 1px inner top highlight
        p.fillRect(0, 0, w, h, QColor("#0a0a0a" if dark else "#222222"))
        p.fillRect(2, 2, w - 4, h - 4, QColor("#242424" if dark else "#f5f5f5"))
        p.fillRect(2, 2, w - 4, 1, QColor("#3e4042" if dark else "#ffffff"))
        p.end()

    def _on_item_clicked(self, item: QListWidgetItem):
        row = self.list.row(item)
        if 0 <= row < self._combo.count():
            self._combo.setCurrentIndex(row)
            self._combo.activated.emit(row)
        self.close()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
            event.accept()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            cur = self.list.currentItem()
            if cur is not None:
                self._on_item_clicked(cur)
                event.accept()
                return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        self._combo._on_ore_popup_closed()
        super().closeEvent(event)


class SettingComboBox(_HoverAnimMixin, QComboBox):
    """Ore-UI oblique 3D drop-down that ignores accidental unfocused wheel turns (#363).

    Keeps full ``QComboBox`` API compatibility while rendering strict 0px
    Minecraft Ore UI geometry (2px dark border, matte face, 1px top highlight,
    4px 3D bottom skirt, smooth hover glow, and a crisp frameless Ore-UI list
    popup with active accent bar + checkmark).
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setMinimumHeight(34)
        self._init_hover_anim(140)
        self._ore_popup: Optional[_OreComboPopup] = None
        self._popup_open: bool = False
        self._pressed: bool = False
        self._last_popup_closed_at: float = 0.0

    def _theme(self):
        win = self.window()
        return getattr(win, "theme", None)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._pressed = True
            self.update()
            # If the popup just closed from clicking this button, don't reopen it.
            if time.monotonic() - self._last_popup_closed_at < 0.18:
                event.accept()
                return
            self.showPopup()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._pressed:
            self._pressed = False
            self.update()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Down):
            self.showPopup()
            event.accept()
            return
        super().keyPressEvent(event)

    def showPopup(self):
        if not self.isEnabled() or self.count() <= 0:
            return
        if self._ore_popup is not None and self._ore_popup.isVisible():
            self._ore_popup.close()
            return
        if self._ore_popup is None:
            self._ore_popup = _OreComboPopup(self)

        popup = self._ore_popup
        popup._current_index = self.currentIndex()
        popup.list.clear()
        fm = QFontMetrics(ui_font(self.font(), 13, bold=True))
        max_text_w = 0
        for i in range(self.count()):
            txt = self.itemText(i)
            max_text_w = max(max_text_w, fm.horizontalAdvance(txt))
            it = QListWidgetItem(txt)
            popup.list.addItem(it)
        if 0 <= popup._current_index < popup.list.count():
            popup.list.setCurrentRow(popup._current_index)

        visible_rows = min(self.count(), 8)
        need_scroll = self.count() > visible_rows
        popup_w = max(self.width(), max_text_w + 48 + (12 if need_scroll else 0))
        popup_h = visible_rows * 34 + 4
        popup.setFixedSize(popup_w, popup_h)

        # Place cleanly below the combo (or above if near the bottom screen edge)
        below = self.mapToGlobal(QPoint(0, self.height() + 3))
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            sg = screen.availableGeometry()
            x = min(max(sg.left() + 4, below.x()), sg.right() - popup_w - 4)
            y = below.y()
            if y + popup_h > sg.bottom() - 6:
                above_y = self.mapToGlobal(QPoint(0, -popup_h - 3)).y()
                if above_y >= sg.top() + 4:
                    y = above_y
            popup.move(x, y)
        else:
            popup.move(below)

        self._popup_open = True
        self._pressed = False
        self.update()
        popup.show()
        popup.list.setFocus()
        fade_in_widget(popup, duration=120)

    def hidePopup(self):
        if self._ore_popup is not None and self._ore_popup.isVisible():
            self._ore_popup.close()

    def _on_ore_popup_closed(self):
        self._popup_open = False
        self._pressed = False
        self._last_popup_closed_at = time.monotonic()
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        t = self._theme()
        dark = getattr(t, "dark", True)
        accent = QColor(getattr(t, "accent", "#3c8527"))
        enabled = self.isEnabled()
        ht = self._hover_t if enabled else 0.0
        down = (self._pressed or self._popup_open) and enabled

        w, h = self.width(), self.height()
        press_shift = 2 if down else 0
        y0 = press_shift
        bh = max(8, h - y0)

        # Outer 2px Ore-UI hard border (accent while popup is open, crisp dark otherwise)
        if not enabled:
            outer = QColor("#181818" if dark else "#9a9a9a")
            face = QColor("#252526" if dark else "#dcdcdc")
            top_hi = QColor("#303032" if dark else "#ececec")
            skirt = QColor("#161617" if dark else "#b5b5b5")
        else:
            if self._popup_open:
                outer = accent
            else:
                outer = QColor("#0a0a0a" if dark else "#222222")
            base_face = QColor("#313233" if dark else "#e6e6e6")
            hov_face = QColor("#3f4042" if dark else "#f2f2f2")
            face = _lerp_color(base_face, hov_face, ht)
            if down:
                face = face.darker(108)
            top_hi = _lerp_color(
                QColor("#4a4c4f" if dark else "#ffffff"),
                QColor("#626569" if dark else "#ffffff"),
                ht,
            )
            skirt = QColor("#1a1b1c" if dark else "#9e9e9e")

        p.setPen(Qt.NoPen)
        p.setBrush(outer)
        p.drawRect(0, y0, w, bh)

        ix, iy = 2, y0 + 2
        iw, ih = max(0, w - 4), max(0, bh - 4)
        skirt_h = 2 if down else 4

        p.setBrush(face)
        p.drawRect(ix, iy, iw, ih)

        # Crisp 1px top inner highlight
        if ih > skirt_h + 1:
            p.setBrush(top_hi)
            p.drawRect(ix, iy, iw, 1)

        # Thicker bottom 3D skirt
        if ih > skirt_h:
            p.setBrush(skirt)
            p.drawRect(ix, iy + ih - skirt_h, iw, skirt_h)

        # Text label (centered vertically in the visual face above the 3D skirt)
        face_h = max(1, ih - skirt_h)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        f = ui_font(self.font(), 13, weight=QFont.Weight.DemiBold)
        p.setFont(f)
        fg = (
            QColor("#787878") if not enabled
            else QColor("#f5f5f5" if dark else "#141414")
        )
        p.setPen(fg)
        text_r = QRect(ix + 10, iy, max(10, iw - 34), face_h)
        text = self.currentText()
        if self.currentIndex() < 0 and self.placeholderText():
            # Nothing chosen yet: Qt draws the placeholder, this paintEvent
            # did not, and the box stood empty ("Not chosen yet" in the
            # Network tab).
            text = self.placeholderText()
            p.setPen(QColor("#787878") if not enabled
                     else QColor("#a8a8a8" if dark else "#5a5a5a"))
        elided = p.fontMetrics().elidedText(
            text, Qt.ElideRight, text_r.width()
        )
        p.drawText(text_r, Qt.AlignLeft | Qt.AlignVCenter, elided)

        # Crisp right-side chevron (points up in Ore accent when popup is open)
        cx = ix + iw - 14
        cy = iy + face_h // 2
        chev_col = accent if self._popup_open else (
            QColor("#686868") if not enabled else _lerp_color(
                QColor("#b8b8b8" if dark else "#444444"),
                QColor("#ffffff" if dark else "#111111"),
                ht,
            )
        )
        p.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(chev_col, 2.0)
        pen.setCapStyle(Qt.SquareCap)
        pen.setJoinStyle(Qt.MiterJoin)
        p.setPen(pen)
        if self._popup_open:
            p.drawLine(cx - 4, cy + 2, cx, cy - 2)
            p.drawLine(cx, cy - 2, cx + 4, cy + 2)
        else:
            p.drawLine(cx - 4, cy - 2, cx, cy + 2)
            p.drawLine(cx, cy + 2, cx + 4, cy - 2)
        p.end()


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


def _describe_install():
    """bol.update.describe_install() in the player's language, for the
    Network tab; the `network` command keeps its English."""
    words = {
        "appimage": tr("AppImage — replaces itself, keeps the previous one"),
        "file": tr("Portable .pyz — replaces itself, keeps the previous "
                   "one"),
        "deb": tr(".deb — installed through apt, with your password"),
        "rpm": tr(".rpm — installed through your package manager, with "
                  "your password"),
        "flatpak": tr("Flatpak — updated with flatpak"),
        "nix": tr("Nix — updated through your flake or channel"),
        "git": tr("git checkout — updated with git pull"),
        "system": tr("distribution package — updated by your package "
                     "manager"),
    }.get(update_kind())
    if words is None:
        return describe_install()
    return f"{words} ({PRETTY} {VERSION})"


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


# The controller hints under the window: a pad button, then what it does.
NAV_LEGEND = (("LB/RB", "Tabs"), ("A", "Select"), ("B", "Back"),
              ("Start", "Play"))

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


def card_section(parent_layout, title, desc=None, about=None) -> QVBoxLayout:
    """A titled settings card, mirroring ``_settings_card`` from the Tk GUI.

    ``desc`` is a line under the title, for a few words anyone should read.
    ``about`` is for the longer kind, which says how the thing works: it waits
    behind the "?" beside the title (#559).
    """
    card = QFrame()
    card.setObjectName("CardFlat")
    v = QVBoxLayout(card)
    v.setContentsMargins(16, 14, 16, 14)
    v.setSpacing(6)
    head = QLabel(title)
    head.setObjectName("Title")
    head.setStyleSheet("font-size:13px;")
    top = QHBoxLayout()
    top.setSpacing(8)
    top.addWidget(head)
    if about:
        top.addWidget(OreHelpBadge(about, title=title), 0, Qt.AlignVCenter)
    top.addStretch(1)
    v.addLayout(top)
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
    # For a control the card's title names: ``body.title.setBuddy(...)``.
    body.title = head
    return body


class ToggleSwitch(QAbstractButton):
    """Authentic in-game Minecraft Ore UI oblique-3D toggle switch.

    Matches the bedrock Ore UI toggle anatomy:
    - Recessed track sits 3px lower at the top than the raised 3D thumb block.
    - ON (left track exposed): Ore Green (#3c8527) with inner rim & white '|' glyph.
    - OFF (right track exposed): Mid gray (#8c8d90) with inner rim & dark pixel 'O'.
    - Raised thumb: Matte light gray cap with crisp bright inner rim & dark 3D bottom skirt.
    """

    def __init__(self, theme: "Theme", parent=None):
        super().__init__(parent)
        self._theme = theme
        self._pos = 0.0
        self._anim_start = 0.0
        self._anim_end = 0.0
        self._hovered = False
        self._nav_focused = False
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFixedSize(54, 28)

        self._slide_anim = QVariantAnimation(self)
        self._slide_anim.setDuration(220)
        self._slide_anim.setEasingCurve(QEasingCurve.Linear)
        self._slide_anim.setStartValue(0.0)
        self._slide_anim.setEndValue(1.0)
        self._slide_anim.valueChanged.connect(self._on_slide_tick)
        self.toggled.connect(self._animate_slide)
        make_instant_press(self)

    @staticmethod
    def _damped_rebound(t: float, start: float, end: float) -> float:
        """Damped glide to the mechanical end-stop + subtle ~2px inward rebound."""
        if t >= 1.0:
            return end
        if t <= 0.0:
            return start
        delta = end - start
        if abs(delta) < 1e-6:
            return end
        # Phase 1 [0.00, 0.56]: damped glide to the end-stop (~123ms)
        if t < 0.56:
            u = t / 0.56
            ease = 1.0 - (1.0 - u) ** 2.4
            return start + delta * ease
        # Phase 2 [0.56, 1.00]: subtle ~2px mechanical rebound off the stop (~97ms)
        u = (t - 0.56) / 0.44
        rebound = 0.082 * math.sin(math.pi * u) * (1.0 - 0.35 * u)
        direction = 1.0 if delta > 0 else -1.0
        pos = end - direction * rebound * min(1.0, abs(delta))
        return max(0.0, min(1.0, pos))

    def _on_slide_tick(self, value):
        self._pos = self._damped_rebound(
            float(value), self._anim_start, self._anim_end)
        self.update()

    def _animate_slide(self, checked: bool):
        target = 1.0 if checked else 0.0
        self._slide_anim.stop()
        if not self.isVisible():
            self._pos = target
            self._anim_start = target
            self._anim_end = target
            self.update()
            return
        self._anim_start = self._pos
        self._anim_end = target
        self._slide_anim.start()

    def setChecked(self, checked: bool):
        super().setChecked(checked)
        target = 1.0 if self.isChecked() else 0.0
        if not self.isVisible():
            self._slide_anim.stop()
            self._pos = target
            self._anim_start = target
            self._anim_end = target
            self.update()
        elif self.signalsBlocked():
            # Programmatic sync/revert with signals blocked suppresses
            # self.toggled -> _animate_slide, leaving _pos stuck on the old
            # side while the switch is visible.
            self._animate_slide(self.isChecked())

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def set_nav_focused(self, focused: bool):
        self._nav_focused = bool(focused)
        self.update()

    def set_theme(self, theme: "Theme"):
        self._theme = theme
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        if not self.isEnabled():
            p.setOpacity(0.45)

        w, h = self.width(), self.height()
        border_col = QColor("#1e1e1f")

        thumb_w = 28
        thumb_x = int(round(self._pos * (w - thumb_w)))
        split_x = thumb_x + thumb_w // 2

        # 1. Recessed track (starts 3px below top edge, flush with bottom edge)
        track_y = 3
        track_h = h - track_y
        p.fillRect(0, track_y, w, track_h, border_col)

        ix, iy, iw, ih = 2, track_y + 2, w - 4, track_h - 4

        # Left exposed track half: Ore Green + bright inner rim + white '|' glyph
        left_w = max(0, min(iw, split_x - ix))
        if left_w > 0:
            p.save()
            p.setClipRect(ix, iy, left_w, ih)
            p.fillRect(ix, iy, iw, ih, QColor("#3c8527"))
            p.fillRect(ix, iy, iw, 2, QColor("#5a9d44"))
            p.fillRect(ix, iy, 2, ih, QColor("#5a9d44"))
            p.fillRect(ix, iy + ih - 2, iw, 2, QColor("#52933c"))
            # Centered white '|' glyph in left slot (x=2..26 -> cx=14)
            p.fillRect(13, iy + 5, 2, 11, QColor("#ffffff"))
            p.restore()

        # Right exposed track half: Mid gray + bright inner rim + dark pixel 'O'
        right_x = ix + left_w
        right_w = max(0, (ix + iw) - right_x)
        if right_w > 0:
            p.save()
            p.setClipRect(right_x, iy, right_w, ih)
            p.fillRect(ix, iy, iw, ih, QColor("#8c8d90"))
            p.fillRect(ix, iy, iw, 2, QColor("#a8a9ac"))
            p.fillRect(ix + iw - 2, iy, 2, ih, QColor("#a8a9ac"))
            p.fillRect(ix, iy + ih - 2, iw, 2, QColor("#9c9da0"))
            # Centered dark chamfered pixel 'O' in right slot (x=28..52 -> cx=39)
            ox, oy = 34, iy + 6
            p.fillRect(ox + 2, oy, 6, 2, border_col)
            p.fillRect(ox + 2, oy + 7, 6, 2, border_col)
            p.fillRect(ox, oy + 2, 2, 5, border_col)
            p.fillRect(ox + 8, oy + 2, 2, 5, border_col)
            p.restore()

        # 2. Raised oblique-3D thumb block (protrudes 3px above recessed track)
        press = 2 if self.isDown() else 0
        ty = press
        th = h - press
        # Ore-UI controller focus highlights the raised white thumb block directly
        # with a crisp 2px pure-white outer frame and brightened cap face.
        thumb_border = QColor("#ffffff") if self._nav_focused else border_col
        p.fillRect(thumb_x, ty, thumb_w, th, thumb_border)

        skirt_h = max(1, 3 - press)
        inner_x = thumb_x + 2
        inner_w = thumb_w - 4
        cap_y = ty + 2
        cap_h = max(2, th - 4 - skirt_h)

        # Dark 3D bottom skirt above bottom outer border
        skirt_col = QColor("#74767a") if self._nav_focused else QColor("#58585a")
        p.fillRect(inner_x, h - 2 - skirt_h, inner_w, skirt_h, skirt_col)

        # Matte light-gray cap face with crisp bright Ore inner bevel
        if self._nav_focused:
            face_col = QColor("#eef0f2")
            top_bevel = QColor("#ffffff")
            side_bevel = QColor("#f7f8fa")
        else:
            face_col = QColor("#dcdddf" if self._hovered else "#d0d1d4")
            top_bevel = QColor("#f4f5f6")
            side_bevel = QColor("#ededef")
        p.fillRect(inner_x, cap_y, inner_w, cap_h, face_col)
        p.fillRect(inner_x, cap_y, inner_w, 2, top_bevel)
        p.fillRect(inner_x, cap_y, 2, cap_h, side_bevel)
        p.fillRect(inner_x + inner_w - 2, cap_y, 2, cap_h, QColor("#e3e4e6"))
        p.fillRect(inner_x, cap_y + cap_h - 2, inner_w, 2, QColor("#e3e4e6"))

        p.end()


class SwitchRow(QWidget):
    """A labelled toggle row used everywhere in Settings."""
    toggled = Signal(bool)

    def __init__(self, text, checked=False, tip=None, theme: Optional["Theme"] = None,
                 show_help: bool = False):
        super().__init__()
        self._nav_no_ring = True
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        label = QLabel(text)
        self.label = label
        lay.addWidget(label)
        self.help_badge = None
        if show_help:
            self.help_badge = OreHelpBadge(tip or "", theme=theme, title=text,
                                           parent=self)
            lay.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        lay.addStretch(1)
        self.switch = ToggleSwitch(theme or Theme())
        self.switch.setChecked(checked)
        self.switch.toggled.connect(self.toggled)
        # The switch is what takes the focus, and it has no text of its
        # own: a screen reader said "toggle button" and nothing of what it
        # turns on. It is named after its row, which says just that.
        self.switch.setAccessibleName(text)
        label.setBuddy(self.switch)
        lay.addWidget(self.switch)
        if tip:
            self.set_tip(tip)

    def set_tip(self, tip: str):
        for widget in (self, self.label, self.switch):
            widget.setToolTip(tip)
        self.switch.setAccessibleDescription(tip)
        if self.help_badge is not None:
            self.help_badge.set_tip(tip)

    def set_nav_focused(self, focused: bool):
        self.switch.set_nav_focused(focused)

    def isChecked(self):
        return self.switch.isChecked()


class _ChipLabel(QLabel):
    """A chip that is not drawn while it has nothing to say."""

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(str(text).strip()))


class Popup(QFrame):
    """A borderless floating panel positioned relative to an anchor widget."""

    closed = Signal()

    def __init__(self, parent, width=260, height=300):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("Popup")
        self.setFixedSize(width, height)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self._anchor: Optional[QWidget] = None
        self._anchor_mode: Optional[str] = None
        self._anchor_gap: int = 0
        self._watched_window: Optional[QWidget] = None

    def _clear_anchor_watch(self):
        if _alive(self._anchor):
            self._anchor.removeEventFilter(self)
        if _alive(self._watched_window) and self._watched_window is not self._anchor:
            self._watched_window.removeEventFilter(self)
        self._anchor = None
        self._anchor_mode = None
        self._anchor_gap = 0
        self._watched_window = None

    def _watch_anchor(self, anchor: QWidget, mode: str, gap: int):
        self._clear_anchor_watch()
        self._anchor = anchor
        self._anchor_mode = mode
        self._anchor_gap = gap
        anchor.installEventFilter(self)
        win = anchor.window()
        if _alive(win) and win is not anchor:
            win.installEventFilter(self)
            self._watched_window = win

    def eventFilter(self, obj, event):
        if (event.type() in (QEvent.Resize, QEvent.Move)
                and obj in (self._anchor, self._watched_window)
                and self.isVisible()):
            self._reposition()
        return super().eventFilter(obj, event)

    def hideEvent(self, event):
        veil = getattr(self, "_ore_fade_veil", None)
        if veil is not None:
            self._ore_fade_veil = None
            try:
                veil._anim.stop()
                veil._done()
            except RuntimeError:
                pass
        self._clear_anchor_watch()
        super().hideEvent(event)
        self.closed.emit()

    @staticmethod
    def _is_wayland() -> bool:
        app = QApplication.instance()
        return bool(app is not None and app.platformName().lower().startswith("wayland"))

    def _clamp_to_screen(self, anchor: QWidget, pos: QPoint) -> QPoint:
        # On Wayland, mapToGlobal() returns window-relative coordinates while
        # availableGeometry() is screen-global (includes left dock / top panel /
        # multi-monitor offsets). Clamping mixes the two spaces and pushes the
        # popup away from its anchor; let the compositor constrain xdg_popup.
        if self._is_wayland():
            return pos
        screen = anchor.screen().availableGeometry() if anchor.screen() else None
        if screen is not None:
            x = max(screen.left(), min(pos.x(), screen.right() - self.width() + 1))
            y = max(screen.top(), min(pos.y(), screen.bottom() - self.height() + 1))
            return QPoint(x, y)
        return pos

    def _anchor_pos(self, anchor: QWidget, mode: str, gap: int) -> QPoint:
        if mode == "below":
            pos = anchor.mapToGlobal(QPoint(0, anchor.height() + gap))
        elif mode == "beside":
            pos = anchor.mapToGlobal(QPoint(anchor.width() + gap,
                                            anchor.height() - self.height()))
        else:
            pos = anchor.mapToGlobal(QPoint(0, -self.height() - gap))
        return self._clamp_to_screen(anchor, pos)

    def _reposition(self):
        if not (_alive(self._anchor) and self._anchor_mode):
            return
        target = self._anchor_pos(self._anchor, self._anchor_mode, self._anchor_gap)
        if self.pos() != target:
            self.move(target)

    def show_below(self, anchor: QWidget, gap=0):
        self._watch_anchor(anchor, "below", gap)
        self.move(self._anchor_pos(anchor, "below", gap))
        self.show()
        fade_in_widget(self, duration=120)

    def show_beside(self, anchor: QWidget, gap=8):
        """To the right of ``anchor``, bottom edges level, kept on screen:
        how a menu opens from the foot of the navigation rail."""
        self.adjustSize()
        self._watch_anchor(anchor, "beside", gap)
        self.move(self._anchor_pos(anchor, "beside", gap))
        self.show()
        fade_in_widget(self, duration=120)

    def show_above(self, anchor: QWidget, gap=0):
        self._watch_anchor(anchor, "above", gap)
        self.move(self._anchor_pos(anchor, "above", gap))
        self.show()
        fade_in_widget(self, duration=120)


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
            make_instant_press(b)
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
    ROLE_EDITION = Qt.UserRole + 5  # str: edition id, for its own icon
    ROLE_SOURCE = Qt.UserRole + 6   # str: launch source ("store" | "steam")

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
            bg = QColor("#3e3e3e" if dark else "#d4d4d4")
        elif hovered:
            bg = QColor("#303030" if dark else "#e5e5e5")
        else:
            bg = QColor("#222222" if dark else "#f2f2f2")
        painter.fillRect(rect, bg)

        is_preview = bool(index.data(self.ROLE_PREVIEW))
        edition_id = index.data(self.ROLE_EDITION)
        if edition_id == "steam":
            pm = make_steam_pixmap(28)
        elif edition_id:
            pm = make_edition_fallback_pixmap(edition_id, 28)
        else:
            pm = make_block_pixmap(28, preview=is_preview)
        ix = rect.left() + 14
        iy = rect.top() + (rect.height() - 28) // 2
        painter.drawPixmap(ix, iy, pm)

        tx = ix + 40
        installed = bool(index.data(self.ROLE))
        tw = max(40, rect.right() - tx - 12)

        title = str(index.data(self.ROLE_TITLE) or index.data(Qt.DisplayRole) or "")
        subtitle = str(index.data(self.ROLE_SUBTITLE) or "")

        f_title = painter.font()
        f_title.setBold(True)
        f_title.setPointSizeF(10.0)
        painter.setFont(f_title)
        painter.setPen(QColor("#ffffff" if dark else "#1a1a1a"))
        painter.drawText(QRect(tx, rect.top() + 8, tw, 20),
                         Qt.AlignLeft | Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(title, Qt.ElideRight, tw))

        f_sub = painter.font()
        f_sub.setBold(False)
        f_sub.setPointSizeF(8.5)
        painter.setFont(f_sub)
        sub_avail = tw
        if not installed:
            f_tag = painter.font()
            f_tag.setPointSizeF(8.0)
            tag_text = tr("Not installed")
            tag_w = QFontMetrics(f_tag).horizontalAdvance(tag_text)
            sub_avail = max(40, tw - tag_w - 8)
        painter.setPen(QColor(getattr(theme, "sub", "#a0a0a0")))
        painter.drawText(QRect(tx, rect.top() + 28, sub_avail, 18),
                         Qt.AlignLeft | Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(subtitle, Qt.ElideRight, sub_avail))

        if not installed:
            # On the line of the number, which is short, and not beside the
            # title: there it took 92 px from "Latest preview".
            f_tag = painter.font()
            f_tag.setBold(False)
            f_tag.setPointSizeF(8.0)
            painter.setFont(f_tag)
            painter.setPen(QColor(getattr(theme, "muted", "#888888")))
            painter.drawText(QRect(tx, rect.top() + 28, tw, 18),
                             Qt.AlignRight | Qt.AlignVCenter, tr("Not installed"))

        painter.restore()


# Backwards-compatible alias referenced by tests/tools
_InstalledMark = _VersionRowDelegate


class _VersionPickerBorderOverlay(QWidget):
    """Paints the single 1px outer border of VersionPicker, dynamically
    highlighting the selected row's outer edges in Ore accent colour without
    any nested inner rectangle."""

    def __init__(self, picker: "VersionPicker"):
        super().__init__(picker)
        self._picker = picker
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        w, h = self.width(), self.height()
        if w <= 2 or h <= 2:
            p.end()
            return
        theme = getattr(self._picker.parent(), "theme", None)
        dark = getattr(theme, "dark", True)

        # Base single 1px outer frame (fillRect stays strictly inside [0, w)x[0, h) at all HiDPI scales)
        base = QColor("#484848" if dark else "#a0a0a0")
        p.fillRect(0, 0, w, 1, base)
        p.fillRect(0, h - 1, w, 1, base)
        p.fillRect(0, 0, 1, h, base)
        p.fillRect(w - 1, 0, 1, h, base)

        # Dynamically recolour the outer frame & row seams along the selected row
        lst = self._picker.list
        it = lst.currentItem()
        if it is not None and not it.isHidden():
            vr = lst.visualItemRect(it)
            if not vr.isNull():
                tl = lst.viewport().mapTo(self._picker, vr.topLeft())
                br = lst.viewport().mapTo(self._picker, vr.bottomRight())
                list_geom = lst.geometry()
                top_y = max(0, max(list_geom.top() - 1, tl.y() - 1))
                bot_y = min(h - 1, min(list_geom.bottom() + 1, br.y() + 1))
                if bot_y > top_y:
                    accent = QColor(getattr(theme, "accent_hov", "#4ca332"))
                    seg_h = bot_y - top_y + 1
                    p.fillRect(0, top_y, w, 1, accent)
                    p.fillRect(0, bot_y, w, 1, accent)
                    p.fillRect(0, top_y, 1, seg_h, accent)
                    p.fillRect(w - 1, top_y, 1, seg_h, accent)
        p.end()


class VersionPicker(Popup):
    """Official Minecraft Launcher-style installed-versions dropdown (no box-in-box)."""

    picked = Signal(str)
    source_picked = Signal(str)
    refresh_requested = Signal()
    new_install_requested = Signal()

    def __init__(self, parent):
        super().__init__(parent, width=280, height=220)
        self._source_mode = False
        self._source_edition = None
        self.setStyleSheet(
            "#Popup { background: #222222; border: none; border-radius: 0px; }"
        )
        v = QVBoxLayout(self)
        v.setContentsMargins(1, 1, 1, 1)
        v.setSpacing(0)

        # Compatibility stubs (hidden; new versions & index refresh live in Installations)
        self.search = QLineEdit(self)
        self.search.hide()
        self.refresh_btn = QPushButton(self)
        self.refresh_btn.hide()

        self.list = enable_smooth_scroll(QListWidget())
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setStyleSheet(
            "QListWidget { border: none; background: transparent; padding: 0px; margin: 0px; outline: none; }"
            "QListWidget::item { padding: 0px; border: none; }"
        )
        self.list.setItemDelegate(_VersionRowDelegate(self.list))
        self.list.itemPressed.connect(self._emit_item)
        self.list.installEventFilter(self)
        v.addWidget(self.list, 1)

        self._footer_div = QFrame()
        self._footer_div.setFixedHeight(1)
        self._footer_div.setStyleSheet("background: #383838;")
        v.addWidget(self._footer_div)

        self.new_install_btn = QPushButton("＋  " + tr("New installation…"))
        self.new_install_btn.setCursor(Qt.PointingHandCursor)
        self.new_install_btn.setFixedHeight(40)
        self.new_install_btn.setStyleSheet(
            "QPushButton { background: #1d1d1d; color: #d8d8d8; border: none;"
            " text-align: left; padding: 0px 14px; font-weight: 600; font-size: 12px; }"
            "QPushButton:hover { background: #2e2e2e; color: #ffffff; }"
            "QPushButton:pressed { background: #252525; }"
        )
        self.new_install_btn.clicked.connect(self._on_new_install)
        make_instant_press(self.new_install_btn)
        v.addWidget(self.new_install_btn)

        self._border_overlay = _VersionPickerBorderOverlay(self)
        self._border_overlay.raise_()
        self.list.currentItemChanged.connect(lambda *_: self._border_overlay.update())
        self.list.itemSelectionChanged.connect(self._border_overlay.update)
        self.list.verticalScrollBar().valueChanged.connect(self._border_overlay.update)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_border_overlay", None) is not None:
            self._border_overlay.setGeometry(self.rect())
            self._border_overlay.raise_()

    def eventFilter(self, obj, event):
        # The arrows, a controller's too, stay in the list. A row's
        # explanation is a tooltip, which neither of them can rest on.
        if (obj is self.list and event.type() == QEvent.KeyRelease
                and event.key() in (Qt.Key_Up, Qt.Key_Down,
                                    Qt.Key_Home, Qt.Key_End)):
            self._show_row_tip()
        return super().eventFilter(obj, event)

    def _show_row_tip(self):
        item = self.list.currentItem()
        tip = item.toolTip() if item is not None else ""
        if not tip:
            QToolTip.hideText()
            return
        view = self.list.viewport()
        row = self.list.visualItemRect(item)
        # Beside the list, not over it: Qt puts a tip 16 px under the point.
        QToolTip.showText(
            view.mapToGlobal(QPoint(view.width() + 4, row.top() - 16)),
            tip, view, row, 60000)

    def hideEvent(self, event):
        QToolTip.hideText()
        super().hideEvent(event)

    def _emit_item(self, item):
        source = item.data(_VersionRowDelegate.ROLE_SOURCE)
        if source:
            self.source_picked.emit(source)
        else:
            self.picked.emit(item.text())

    def _on_new_install(self):
        self.close()
        self.new_install_requested.emit()

    def set_launch_sources(self, edition_id: str, store_subtitle: str,
                           store_installed: bool, steam_active: bool,
                           steam_tip: str = ""):
        """Populate Microsoft Store vs Steam launch sources for single-build Store titles."""
        self._source_mode = True
        self._source_edition = edition_id
        self.list.clear()

        store_item = QListWidgetItem(tr("Microsoft Store"))
        store_item.setData(_VersionRowDelegate.ROLE, bool(store_installed))
        store_item.setData(_VersionRowDelegate.ROLE_TITLE, tr("Microsoft Store"))
        store_item.setData(_VersionRowDelegate.ROLE_SUBTITLE, store_subtitle)
        store_item.setData(_VersionRowDelegate.ROLE_EDITION, edition_id)
        store_item.setData(_VersionRowDelegate.ROLE_SOURCE, "store")
        self.list.addItem(store_item)

        steam_item = QListWidgetItem("Steam")
        steam_item.setData(_VersionRowDelegate.ROLE, True)
        steam_item.setData(_VersionRowDelegate.ROLE_TITLE, "Steam")
        steam_item.setData(_VersionRowDelegate.ROLE_SUBTITLE,
                           tr("For a copy you own on Steam"))
        steam_item.setData(_VersionRowDelegate.ROLE_EDITION, "steam")
        steam_item.setData(_VersionRowDelegate.ROLE_SOURCE, "steam")
        if steam_tip:
            steam_item.setToolTip(
                OreHelpBadge._format_html(steam_tip, tr("Launch through Steam"))
            )
            steam_item.setData(Qt.AccessibleDescriptionRole, steam_tip)
        self.list.addItem(steam_item)

        self.list.setCurrentItem(steam_item if steam_active else store_item)
        self._footer_div.hide()
        self.new_install_btn.hide()
        self.setFixedHeight(2 * _VersionRowDelegate.ROW_H + 2)
        self._border_overlay.update()

    def set_labels(self, labels, current, installed=(), latest_label=None,
                   latest_labels=None):
        """Populate installed builds in official Minecraft Launcher 2-line format.

        ``latest_labels`` are the newest build of each channel the list
        holds (#495), ``latest_label`` the one newest of a list of one.
        """
        self._source_mode = False
        self._footer_div.show()
        self.new_install_btn.show()
        installed = set(installed)
        latest = (set(latest_labels) if latest_labels is not None
                  else {latest_label} if latest_label is not None else None)
        self.list.clear()
        for idx, lab in enumerate(labels):
            it = QListWidgetItem(lab)
            is_preview = "BETA" in lab or "Preview" in lab
            # A UWP build is never "the latest": its channel ended with
            # 1.21.114, and its row names it so beside the Bedrock ones.
            is_uwp = lab.endswith("  ·  UWP")
            ver_num = lab.split("  ")[0].strip()
            is_latest = (lab in latest) if latest is not None else (idx == 0)
            if is_uwp:
                title = f"{tr('UWP')} {ver_num}"
            elif is_latest:
                title = tr("Latest preview") if is_preview else tr("Latest release")
            else:
                title = f"{tr('Preview')} {ver_num}" if is_preview else f"{tr('Stable')} {ver_num}"
            it.setData(_VersionRowDelegate.ROLE, lab in installed)
            it.setData(_VersionRowDelegate.ROLE_TITLE, title)
            it.setData(_VersionRowDelegate.ROLE_SUBTITLE, ver_num)
            it.setData(_VersionRowDelegate.ROLE_PREVIEW, is_preview)
            if is_uwp:
                it.setData(_VersionRowDelegate.ROLE_EDITION, "uwp")
            self.list.addItem(it)
            if lab == current:
                self.list.setCurrentItem(it)

        visible_rows = max(1, min(6, len(labels)))
        self.setFixedHeight(visible_rows * _VersionRowDelegate.ROW_H + 43)
        self._border_overlay.update()

    def showEvent(self, e):
        super().showEvent(e)
        self._border_overlay.setGeometry(self.rect())
        self._border_overlay.raise_()
        self._border_overlay.update()
        self.list.setFocus(Qt.PopupFocusReason)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            current = self.list.currentItem()
            if current is not None and not current.isHidden():
                self._emit_item(current)
                return
            for i in range(self.list.count()):
                it = self.list.item(i)
                if not it.isHidden():
                    self._emit_item(it)
                    return
        elif e.key() == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(e)


class _ProfileMenuBorderOverlay(QWidget):
    """Paints the single 1px outer border of ProfileMenu using fillRect so
    all 4 edges stay razor-sharp at any HiDPI scale, with dynamic accent edges
    along the active profile row (zero nested boxes)."""

    def __init__(self, menu: "ProfileMenu"):
        super().__init__(menu)
        self._menu = menu
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        w, h = self.width(), self.height()
        if w <= 2 or h <= 2:
            p.end()
            return
        theme = getattr(self._menu.parent(), "theme", None)
        dark = getattr(theme, "dark", True)

        base = QColor("#484848" if dark else "#a0a0a0")
        p.fillRect(0, 0, w, 1, base)
        p.fillRect(0, h - 1, w, 1, base)
        p.fillRect(0, 0, 1, h, base)
        p.fillRect(w - 1, 0, 1, h, base)

        active_row = getattr(self._menu, "_active_row", None)
        if active_row is not None and _alive(active_row) and active_row.isVisible():
            geom = active_row.geometry()
            top_y = max(0, geom.top() - 1)
            bot_y = min(h - 1, geom.bottom() + 1)
            if bot_y > top_y:
                accent = QColor(getattr(theme, "accent_hov", "#4ca332"))
                seg_h = bot_y - top_y + 1
                p.fillRect(0, top_y, w, 1, accent)
                p.fillRect(0, bot_y, w, 1, accent)
                p.fillRect(0, top_y, 1, seg_h, accent)
                p.fillRect(w - 1, top_y, 1, seg_h, accent)
        p.end()


class ProfileMenu(Popup):
    switch = Signal(object)   # profile path or None for default
    new_window = Signal(object)
    create_profile = Signal()
    manage = Signal()

    ROW_H = 38
    ACTION_H = 36

    def __init__(self, parent):
        super().__init__(parent, width=204, height=160)
        self.setStyleSheet(
            "#Popup { background: #222222; border: none; border-radius: 0px; }"
        )
        self._active_row = None
        self._v = QVBoxLayout(self)
        self._v.setContentsMargins(1, 1, 1, 1)
        self._v.setSpacing(0)
        self._border_overlay = _ProfileMenuBorderOverlay(self)
        self._border_overlay.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_border_overlay", None) is not None:
            self._border_overlay.setGeometry(self.rect())
            self._border_overlay.raise_()

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "_border_overlay", None) is not None:
            self._border_overlay.setGeometry(self.rect())
            self._border_overlay.raise_()
            self._border_overlay.update()

    def rebuild(self, profiles, active_path):
        # setParent(None) as well as deleteLater(): deleteLater only schedules
        # the destruction, so until the event loop next turns, the old rows are
        # still children of this popup -- connected to the same signals, and
        # findable. rebuild() runs immediately before show(), so detaching now
        # is what makes the menu on screen the menu that was just built.
        self._active_row = None
        while self._v.count():
            item = self._v.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

        theme = getattr(self.parent(), "theme", None)
        dark = getattr(theme, "dark", True)
        bg_row = "#222222" if dark else "#f2f2f2"
        bg_active = "#3e3e3e" if dark else "#d4d4d4"
        bg_hover = "#303030" if dark else "#e5e5e5"
        fg = "#ffffff" if dark else "#1a1a1a"
        sub = "#a0a0a0" if dark else "#555555"
        div_col = "#383838" if dark else "#c8c8c8"
        foot_bg = "#1d1d1d" if dark else "#eaeaea"
        foot_fg = "#d8d8d8" if dark else "#222222"

        row_count = 0

        def add_row(name, path, active):
            nonlocal row_count
            row_count += 1
            row = QWidget()
            row.setFixedHeight(self.ROW_H)
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(0)

            base_bg = bg_active if active else bg_row
            b = QPushButton(name)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(self.ROW_H)
            b.setStyleSheet(
                f"QPushButton {{ background: {base_bg}; color: {fg}; border: none; "
                f"text-align: left; padding: 0px 12px; font-weight: {'700' if active else '600'}; "
                f"font-size: 12.5px; }}"
                f"QPushButton:hover {{ background: {bg_hover if not active else '#484848'}; }}"
            )
            b.clicked.connect(lambda _=False, p=path: self.switch.emit(p))
            make_instant_press(b)
            h.addWidget(b, 1)

            wb = QPushButton("↗")
            wb.setAccessibleName(tr("Open {name} in a new window", name=name))
            wb.setCursor(Qt.PointingHandCursor)
            wb.setFixedSize(34, self.ROW_H)
            wb.setStyleSheet(
                f"QPushButton {{ background: {base_bg}; color: {sub}; border: none; "
                f"border-left: 1px solid {div_col}; padding: 0px; font-size: 13px; font-weight: 700; }}"
                f"QPushButton:hover {{ background: {bg_hover if not active else '#484848'}; color: {fg}; }}"
            )
            wb.clicked.connect(lambda _=False, p=path: self.new_window.emit(p))
            h.addWidget(wb)

            self._v.addWidget(row)
            if active:
                self._active_row = row

        add_row(tr("Default"), None, active_path is None)
        for p in profiles:
            path = p.get("path")
            is_active = active_path is not None and str(Path(active_path).resolve()) == str(Path(path).resolve())
            add_row(p.get("name", ""), path, is_active)

        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet(f"background: {div_col};")
        self._v.addWidget(div)

        action_qss = (
            f"QPushButton {{ background: {foot_bg}; color: {foot_fg}; border: none; "
            f"text-align: left; padding: 0px 12px; font-weight: 600; font-size: 12px; }}"
            f"QPushButton:hover {{ background: {bg_hover}; color: {fg}; }}"
        )
        new_b = QPushButton(tr("+ New Profile…"))
        new_b.setCursor(Qt.PointingHandCursor)
        new_b.setFixedHeight(self.ACTION_H)
        new_b.setStyleSheet(action_qss)
        new_b.clicked.connect(lambda _=False: self.create_profile.emit())
        self._v.addWidget(new_b)

        manage_b = QPushButton(tr("Manage Profiles…"))
        manage_b.setCursor(Qt.PointingHandCursor)
        manage_b.setFixedHeight(self.ACTION_H)
        manage_b.setStyleSheet(action_qss)
        manage_b.clicked.connect(lambda _=False: self.manage.emit())
        make_instant_press(manage_b)
        self._v.addWidget(manage_b)

        total_h = 2 + row_count * self.ROW_H + 1 + self.ACTION_H * 2
        self.setFixedHeight(total_h)
        self._border_overlay.setGeometry(self.rect())
        self._border_overlay.raise_()
        self._border_overlay.update()



# ======================================================================
# Accounts menu
# ======================================================================

def store_link_explainer():
    return tr(
        "The Microsoft Store hands the game to the account that owns it, "
        "over a device-bound session the in-game sign-in cannot stand in "
        "for. So the launcher asks twice, once for each job. Use the same "
        "Microsoft account for both.")


def offline_play_explainer():
    return tr(
        "Minecraft will start, but in offline mode: no Realms, no servers, "
        "no friends, no Marketplace, and none of the skin packs your account "
        "owns, free ones included. Signing in for online play is a separate "
        "step from the sign-in that downloaded the game — the launcher never "
        "does it on its own, because playing offline is a legitimate thing "
        "to want.")


# The same warning for a player this version signed out (#386): they were
# signed in the day before, so the warning has to say why they no longer
# are, or the skin packs gone from the Dressing Room read as lost (#396).
def update_signed_out_explainer():
    return tr(
        "Xbox Live now signs in another way, so the Microsoft account an "
        "earlier version of the launcher linked has to sign in once more. "
        "Nothing it owns is lost: until it signs in, Minecraft starts in "
        "offline mode, with no Realms, no servers, no friends, no "
        "Marketplace, and none of the skin packs your account owns, free "
        "ones included.")


# PLAY with a saved sign-in Microsoft refused (#506): Minecraft would start
# offline without a word, and the next window the player saw was the game's
# own sign-in error.
def refused_sign_in_explainer():
    return tr(
        "Microsoft no longer accepts the Xbox Live sign-in saved on this "
        "computer: it has expired or was signed out elsewhere. Sign in once "
        "more to play online; nothing your account owns is lost. Offline, "
        "Minecraft starts without Realms, servers or friends.")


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
        self.status.setWordWrap(True)
        self.status.setStyleSheet("font-size: 12px; font-weight: 600; padding-left: 16px;")
        meta.addWidget(self.status)

        why = QLabel(purpose)
        why.setObjectName("Muted")
        why.setWordWrap(True)
        why.setStyleSheet("font-size: 11px; padding-left: 16px;")
        meta.addWidget(why)
        root.addLayout(meta, 1)

        # As wide as its longest label needs ("Sign in again", "Sign out?"),
        # never narrower than the short ones: a fixed width cut the longer
        # labels down mid-word.
        self.button = btn(tr("Sign in"), self.acted.emit, kind="ghost", h=30)
        self.button.setMinimumWidth(88)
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
            elif action in {
                "Sign in", "Sign in again", "Verify", "Retry", "Use another account",
                tr("Sign in"), tr("Sign in again"), tr("Verify"), tr("Retry"),
                tr("Use another account"),
            }:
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
            tr("Play online"),
            tr("Friends, servers and Realms in-game."))
        self.online.acted.connect(self.xbox)
        v.addWidget(self.online)

        self.divider = QFrame()
        self.divider.setFixedHeight(1)
        v.addWidget(self.divider)

        self.download = AccountRow(
            tr("Download Minecraft"),
            tr("Fetches and updates builds from Microsoft Store."))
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
        # The rows first: until they are laid out again, the menu goes by the
        # status they had before.
        for row in (self.online, self.download):
            row.layout().activate()
        self.layout().activate()
        # A status long enough to wrap needs more than sizeHint(), which does
        # not know the width: the end of the sentence was cut off. The width
        # inside the border: a word that fits in the menu's own and not in
        # that one takes a line more.
        self.ensurePolished()
        self.setFixedHeight(max(
            self.sizeHint().height(),
            self.layout().heightForWidth(self.contentsRect().width())) + 2)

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
    not_owned = Signal(str)
    # A failure whose message already says what the player does about it
    # (bol.log.fixable): shown without "Report a problem", since there is
    # nothing for the launcher's side to look into.
    fixable_failure = Signal(str)
    # qint64: this is the signal that carries the Minecraft download, and that
    # package is well past the 2 GiB a Qt `int` holds (#216).
    progress = Signal("qint64", "qint64")
    # A download ahead of the game's that has no progress of its own, with
    # what it is: "xodus-cli", or "" for the rest (#481); or a step that
    # prepares a UWP build, named where it runs (bol.util.progress_step).
    named_progress = Signal(str, "qint64", "qint64")
    close_window = Signal()
    step_aside = Signal()
    come_back = Signal()
    # What the session left the player to know, said in a dialog rather than
    # in a log nobody has open when the game closes.
    session_notice = Signal(str)
    # The player pressed KILL before the game was started: nothing failed.
    cancelled = Signal(str)
    # The game was already running for this profile, and its window was
    # brought to the front (bol.playguard): nothing failed either.
    already_running = Signal(str)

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
        # The same callback is handed to the steps that prepare a UWP build:
        # wine-uwp, the Windows files, the DirectX runtimes, the prefix. Each
        # is named where it runs, on this thread, and none is the game.
        step = progress_step_name()
        if step:
            self.named_progress.emit(step, got, total)
            return
        self.progress.emit(got, total)

    def _download_progress(self, got, total, label=None):
        # A download that has no progress of its own: xodus-cli, most of all,
        # which KILL could not stop (#481), and the engine. Not the game's, so
        # not on the signal that reads "Downloading Minecraft…": every one of
        # them did. Nor are those a UWP build makes as it starts, its DirectX
        # runtimes: named by the step they are made in (progress_step).
        if not total:
            return
        if self._stop:
            from .xodus import DOWNLOAD_CANCELLED_MESSAGE
            raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE)
        from .winegdk import ENGINE_LABEL
        from .xodus import CLI_LABEL
        what = progress_step_name() or {
            CLI_LABEL: "xodus-cli", ENGINE_LABEL: "engine"}.get(label, "")
        self.named_progress.emit(what, got, total)

    def _make_room(self):
        """What the window does once the game is there."""
        action = window_action_for_launch(load_settings(),
                                          single_window_session())
        if action == "close":
            self.close_window.emit()
        elif action == "step-aside":
            self.step_aside.emit()

    def _session(self):
        """Prepare the game, start it, and return once it is closed."""
        with download_hooks(cancelled=lambda: self._stop,
                            on_progress=self._download_progress):
            setup_or_join(self._ver["edition"], self._ver["tag"],
                          progress=self._progress, play=True)
        if self._stop:
            from .xodus import DOWNLOAD_CANCELLED_MESSAGE
            raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE)
        self._setting_up = False
        notices = []
        try:
            # Passed only when asked for: a visible launch is the call
            # it has always been.
            options = {"hidden": True} if self._hidden else {}
            # What the start itself still downloads -- a UWP build's
            # DirectX runtimes when its link to them is gone -- says how
            # far it is on PLAY's bar, as setup's downloads do. KILL is
            # Wine's from here (cancel()): nothing more is stopped.
            with download_hooks(cancelled=lambda: self._stop,
                                on_progress=self._download_progress):
                launch(on_started=self._make_room, notices=notices,
                       editor=self._editor, **options)
        finally:
            self.come_back.emit()
        for notice in notices:
            self.session_notice.emit(notice)

    def run(self):
        try:
            self._session()
            self.done.emit("closed")
        except Cancelled as exc:
            self.come_back.emit()
            self.cancelled.emit(str(exc))
        except AlreadyRunning as exc:
            self.come_back.emit()
            self.already_running.emit(str(exc))
        except Exception as exc:
            self.come_back.emit()
            # "[Errno 38] Function not implemented" was all a failed PLAY
            # said in #502: a system error names what was being done.
            message = failure_message(
                exc, "preparing Minecraft" if self._setting_up
                else "starting Minecraft")
            from .xodus import DOWNLOAD_CANCELLED_MESSAGE, NotOwned, NotSignedIn
            if self._stop and self._setting_up:
                # KILL came first: whatever the setup tripped over on its way
                # out, the player asked for it to stop. A KILL pressed during
                # the helper's download ended on the Store sign-in, a minute
                # later (#481).
                self.cancelled.emit(DOWNLOAD_CANCELLED_MESSAGE)
            elif isinstance(exc, NotSignedIn):
                self.needs_store_signin.emit(message)
            elif isinstance(exc, NotOwned):
                self.not_owned.emit(message)
            elif is_fixable(exc):
                self.fixable_failure.emit(message)
            else:
                self.failed.emit(message)


class JavaWorker(LaunchWorker):
    """PLAY for Java Edition: Mojang's own launcher, fetched when there is
    none, started and followed until it and its game are closed (#460)."""
    opened = Signal()

    def __init__(self):
        super().__init__(None)

    def cancel(self):
        """Stop the download, or close the launcher and the game."""
        self._stop = True
        return True

    def is_open(self):
        return self.isRunning() and not self._setting_up

    def _session(self):
        def on_started():
            self._setting_up = False
            self.opened.emit()
            self._make_room()

        with download_hooks(cancelled=lambda: self._stop,
                            on_progress=self._download_progress):
            javaedition.choose()
            javaedition.play(on_started=on_started,
                             stopped=lambda: self._stop, attach=True)
        self.come_back.emit()


# Why the last read of each edition's list of builds failed, by edition id:
# PLAY with nothing to pick says so instead of "Pick a version" (#429).
_VERSION_LIST_ERRORS = {}


# Settings key: the build last chosen in each edition, by edition id (#434).
# ``mc_version`` stays the one build PLAY starts; this only lets coming back
# to an edition find its own choice again.
_EDITION_VERSIONS_KEY = "edition_versions"

# Minecraft for Windows' channels, behind the one BEDROCK EDITION tile in the
# rail (#495), as the official launcher lists Preview in the version list
# beside PLAY and Blockintosh lists Windows 10 Edition's builds there too.
# Each build in that list still names its channel, and each channel keeps
# its own data, theme and pages.
_BEDROCK_CHANNELS = ("release", "preview", "uwp")
# Settings key: the channel of the Minecraft build chosen last, which the
# BEDROCK EDITION tile goes back to.
_BEDROCK_CHANNEL_KEY = "bedrock_channel"


def _rail_edition_id(edition_id):
    """The rail tile an edition is under: BEDROCK EDITION's for a channel of
    Minecraft for Windows, its own for another game."""
    eid = str(edition_id or "release").lower()
    return "release" if eid in _BEDROCK_CHANNELS else eid


def _newest_by_edition(labels, versions):
    """The newest build of each edition, by edition id: the first listed,
    as each edition's catalogue comes newest first."""
    newest = {}
    for label, version in zip(labels, versions):
        newest.setdefault(_version_edition_id(version), label)
    return newest


def _version_edition_id(v):
    """The edition id of one picker entry, whatever shape it was given in."""
    edition = (v or {}).get("edition")
    if isinstance(edition, dict):
        return edition.get("id") or "release"
    if isinstance(edition, str) and edition:
        return edition
    return "preview" if (v or {}).get("beta") else "release"


def _version_label(v):
    """What the picker shows for one entry (see games.version_label)."""
    edition = v.get("edition")
    if not isinstance(edition, dict):
        edition = {"id": _version_edition_id(v)}
    return version_label(edition, v["tag"], v["beta"], v.get("build"))


def _play_bar_choices(edition_labels, installed, offered=None):
    """The builds the PLAY bar's version list offers for one edition.

    Every build on disk, plus the edition's newest whether it is on disk or
    not: the official launcher's "Latest release", which PLAY downloads when
    it is picked. ``edition_labels`` is newest first, as the catalogue is.
    Listing only the builds on disk hid every new release from a player who
    had not turned on "Keep Minecraft up to date": one still on 1.26.65 saw
    nothing newer anywhere near PLAY, while a Realm already on 1.26.70
    refused that build with "Terracotta" (#474).

    ``offered`` replaces the newest where one list holds several channels
    (#495): Minecraft's newest release and newest preview, and the build
    chosen now, whether on disk or not.
    """
    if not edition_labels:
        return []
    offered = {edition_labels[0]} if offered is None else set(offered)
    return [label for label in edition_labels
            if label in offered or label in installed]


class MainWindow(TabShowsFocus, QMainWindow):
    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.settings = load_settings()
        i18n.init_language(self.settings, save_fn=save_settings)
        QApplication.setLayoutDirection(
            Qt.RightToLeft if i18n.is_rtl() else Qt.LeftToRight)
        init_edition = (
            str(self.settings.get("ui_edition") or "").strip().lower()
            or ("preview" if self.settings.get("ui_is_beta", False) else "release")
        )
        self.theme = Theme(dark=not self.settings.get("light_theme", False),
                            beta=(init_edition == "preview"),
                            edition=init_edition)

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
        self._auth_bridge.unreachable.connect(self._on_auth_unreachable)
        self._auth_bridge.outage.connect(self._on_xbox_outage)
        self._auth_bridge.window.connect(self._on_auth_window)
        self._auth_bridge.page.connect(self._step_aside_for_sign_in)
        self._auth_bridge.failed.connect(self._on_auth_failed)
        self._auth_bridge.progress.connect(self._on_auth_progress)
        self._auth_bridge.store_progress.connect(self._on_store_progress)
        self._acct_health = "unknown"
        self._acct_health_error = ""
        # Whether "unreachable" is an outage Microsoft reports.
        self._acct_outage = False
        self._warm_preauth_running = False
        self._store_not_owned = False

        load_minecraft_font()
        self.setWindowTitle(PRETTY)
        self.resize(1225, 660)
        self.setMinimumSize(*_WINDOW_MIN)
        self._fill_single_window_screen()
        self._maximize_on_a_small_screen()
        self._fill_splash_pool()
        self._artwork_req_id = 0
        self._artwork_last_key = None
        self._artwork_pixmap_cache: dict[tuple, QPixmap] = {}
        self._settings_save_timer = QTimer(self)
        self._settings_save_timer.setSingleShot(True)
        self._settings_save_timer.setInterval(250)
        self._settings_save_timer.timeout.connect(self._flush_pending_settings)
        self._settings_dirty = False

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

        self.header_bar = self._build_header()
        outer.addWidget(self.header_bar)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.hero_page = self._build_hero()
        # Selective cold startup: only build the active Play page synchronously.
        # Secondary pages are constructed lazily on first access or quietly
        # staggered in during idle time after startup settles.
        self._installations_page = None
        self._settings_page = None
        self._changelog_page = None
        self._profiles_page = None
        self.mods_page = None
        self.content_page = None
        self.shortcuts_page = None
        self.stack.addWidget(self.hero_page)
        self.stack.setCurrentWidget(self.hero_page)
        self.stack.currentChanged.connect(lambda _: self._sync_rail())

        edition_id = self.settings.get("ui_edition")
        if edition_id not in self.edition_buttons:
            edition_id = ("preview" if self.settings.get("show_betas", False)
                          else "release")
        self.edition_buttons[edition_id].setChecked(True)
        self._paint_edition_field(edition_id)
        self._sync_rail()

        self.apply_theme()
        self._artwork_active_sig = None
        self._preload_cached_hero_artwork()
        self._wire_version_picker()
        self._wire_profile_menu()
        self._wire_accounts_menu()
        self._refresh_account_row("in" if msa_signed_in() else "out")

        self._changelog_loaded = False
        self._changelog_game_beta: Optional[bool] = None
        self._changelog_launcher_loaded = False
        self._changelog_req_id = 0
        self._page_nav_gen = 0
        self._kill_stopping = False
        self._kill_had_focus = False
        self._kill_done.connect(self._on_kill_done)
        self._kill_retry_timer = QTimer(self)
        self._kill_retry_timer.setSingleShot(True)
        self._kill_retry_timer.setInterval(self._KILL_RETRY_MS)
        self._kill_retry_timer.timeout.connect(self._on_kill_retry_timeout)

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

        # Tab's outline: the controller's, drawn for the keyboard.
        self.keyboard_ring = KeyboardFocusRing(
            self, accent=self.theme.accent, controller=lambda: self.nav)

        # BOL_CONTROLLER=0 turns navigation off for one session without
        # touching the saved setting.
        if (self.settings.get("controller_nav", True)
                and os.environ.get("BOL_CONTROLLER") != "0"):
            self.apply_controller_nav(True)

        # Staggered idle pre-warm of secondary pages after cold startup settles
        # so initial window show stays instant while later tab clicks stay snappy.
        self._prewarm_queue: list[str] = []
        QTimer.singleShot(900, self._start_idle_page_prewarm)

    @property
    def installations_page(self):
        if self._installations_page is None:
            page = InstallationsPage(self)
            self._installations_page = page
            self.stack.addWidget(page)
        return self._installations_page

    @property
    def builds_summary(self):
        return self.installations_page.summary_label

    @property
    def backups_summary(self):
        return self.installations_page.backups_summary

    @property
    def backups_list(self):
        return self.installations_page.backups_layout

    @property
    def settings_page(self):
        if self._settings_page is None:
            page = self._build_settings()
            self._settings_page = page
            self.stack.addWidget(page)
            self._sync_store_settings_row()
        return self._settings_page

    @property
    def changelog_page(self):
        if self._changelog_page is None:
            page = self._build_changelog()
            self._changelog_page = page
            self.stack.addWidget(page)
        return self._changelog_page

    @property
    def profiles_page(self):
        if self._profiles_page is None:
            page = self._build_profiles_page()
            self._profiles_page = page
            self.stack.addWidget(page)
        return self._profiles_page

    def _start_idle_page_prewarm(self):
        if not _alive(self) or self.ui_state.get("launch_active"):
            return
        self._prewarm_queue = ["installations", "profiles", "changelog", "settings"]
        self._prewarm_next_page()

    def _prewarm_next_page(self):
        if not _alive(self) or not self._prewarm_queue or self.ui_state.get("launch_active"):
            return
        key = self._prewarm_queue.pop(0)
        if key == "installations" and self._installations_page is None:
            _ = self.installations_page
        elif key == "profiles" and self._profiles_page is None:
            _ = self.profiles_page
        elif key == "changelog" and self._changelog_page is None:
            _ = self.changelog_page
        elif key == "settings" and self._settings_page is None:
            _ = self.settings_page
        if self._prewarm_queue:
            QTimer.singleShot(260, self._prewarm_next_page)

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
        if previous is not None and not previous.isFinished():
            _park_worker(previous)
        # Reap already-finished ephemeral artwork-* slots so the dict stays small.
        if slot.startswith("artwork-"):
            stale = [
                k for k, w in self._workers.items()
                if k.startswith("artwork-") and w is not None
                and not w.isRunning() and w.isFinished()
            ]
            for k in stale:
                self._workers.pop(k, None)
        self._workers[slot] = worker
        worker.start()
        return True

    def _release_workers(self, *, stopping: bool = False) -> None:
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
            if worker is None:
                continue
            if stopping and not isinstance(worker, LaunchWorker):
                if hasattr(worker, "stop"):
                    try:
                        worker.stop()
                    except Exception:
                        pass
                else:
                    try:
                        worker.requestInterruption()
                    except Exception:
                        pass
            if worker.isRunning() or not worker.isFinished():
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

    def _maximize_on_a_small_screen(self):
        """Open maximized on a screen the opening size does not fit.

        A 1920 x 1080 screen at 200 % is 960 x 540 to the window, and the
        window opened bigger than that, PLAY below the bottom of the screen.
        Maximized, the window manager fits it to what the panels leave.
        Wherever the opening size fits, it stays as it was.
        """
        if single_window_session():
            return
        screen = self.screen()
        if screen is None:
            return
        room = screen.availableGeometry().size()
        least = self.minimumSize()
        if room.width() < least.width() or room.height() < least.height():
            return          # smaller than the window may be: nothing to gain
        if room.width() < self.width() or room.height() < self.height():
            self.setWindowState(self.windowState() | Qt.WindowMaximized)

    # ------------------------------------------------------------ icon
    def _load_icon(self):
        for candidate in icon_candidates():
            if candidate.exists():
                self.icon_pixmap = QPixmap(str(candidate))
                self.setWindowIcon(QIcon(self.icon_pixmap))
                return
        self.icon_pixmap = None

    # ------------------------------------------------------------ theme
    def _switch(self, text, checked=False, tip=None, show_help: bool = False) -> SwitchRow:
        """Themed toggle row; tracked so a later theme change repaints it."""
        row = SwitchRow(text, checked, tip, theme=self.theme, show_help=show_help)
        self._switches.append(row)
        return row

    def _schedule_save_settings(self):
        """Coalesce rapid in-memory settings updates (e.g. Stable/Preview switches)
        so clicking never blocks the UI thread on synchronous disk I/O."""
        self._settings_dirty = True
        if getattr(self, "_settings_save_timer", None) is not None:
            self._settings_save_timer.start()
        else:
            save_settings(self.settings)
            self._settings_dirty = False

    def _flush_pending_settings(self):
        if not getattr(self, "_settings_dirty", False):
            return
        self._settings_dirty = False
        try:
            on_disk = load_settings()
            for key in ("show_betas", "ui_edition", "ui_is_beta", "mc_version"):
                if key in self.settings:
                    on_disk[key] = self.settings[key]
            # Merged, not replaced: a build played meanwhile is recorded on
            # disk by the setup (games.activate) for its own edition.
            picks = self.settings.get(_EDITION_VERSIONS_KEY)
            if isinstance(picks, dict):
                merged = dict(on_disk.get(_EDITION_VERSIONS_KEY) or {})
                merged.update(picks)
                on_disk[_EDITION_VERSIONS_KEY] = merged
            save_settings(on_disk)
        except Exception:
            pass

    def apply_theme(self):
        cur_eid = self._checked_edition_id()
        self.theme.edition = cur_eid
        self.theme.beta = (cur_eid == "preview")
        self.theme.dark = not self.settings.get("light_theme", False)
        self.theme.custom_accent = (
            self.settings.get("ui_accent") or "").strip() or None
        dark_changed = getattr(self, "_last_dark", None) != self.theme.dark
        # The accent is baked into the QSS string, so an edition or custom
        # accent switch must regenerate the sheet even when light/dark
        # stayed the same.
        style_key = (self.theme.dark, self.theme.edition, self.theme.beta,
                     self.theme.custom_accent)
        if getattr(self, "_last_style_key", None) != style_key:
            was = getattr(self, "_last_style_key", None)
            self._last_dark = self.theme.dark
            self._last_style_key = style_key
            qss = self.theme.qss()
            if was is None or dark_changed:
                # A stray top-level (QToolTip) has no window parent, so the
                # first pass and light/dark flips still restyle the app —
                # and refresh the window override if one is installed.
                QApplication.instance().setStyleSheet(qss)
                if getattr(self, "_window_sheet_set", False):
                    self.setStyleSheet(qss)
            else:
                # Accent-only change: scoping the sheet to the window
                # repolishes just the widget subtree (~5x cheaper than an
                # app-wide restyle). Menus/dialogs are parented and inherit
                # it; tooltips keep the app sheet, which is accent-free.
                self._window_sheet_set = True
                self.setStyleSheet(qss)
        # Update progress bar accent in O(1) without repolishing the whole app QSS.
        if getattr(self, "progress", None) is not None:
            self.progress.setStyleSheet(
                f"QProgressBar::chunk {{ background: {self.theme.accent}; border-radius: 0px; }}"
                'QProgressBar[phase="installing"]::chunk { background: #e3a832; border-radius: 0px; }'
            )
        self._paint_edition_toggle()
        if dark_changed or (self._settings_page is not None
                            and self.stack.currentWidget() is self._settings_page):
            for row in getattr(self, "_switches", ()):
                row.switch.set_theme(self.theme)
                if getattr(row, "help_badge", None) is not None:
                    row.help_badge.set_theme(self.theme)
        for attr in (
            "hero_stage", "ver_field", "editor_btn", "play_btn", "ver_caret",
        ) + ((
            "acct_card", "whats_new_btn", "settings_btn", "prof_card",
            "details_btn", "acct_caret", "prof_caret",
        ) if dark_changed else ()):
            w = getattr(self, attr, None)
            if w is not None and hasattr(w, "set_theme"):
                w.set_theme(self.theme)
        for rb in getattr(self, "rail_edition_buttons", {}).values():
            if hasattr(rb, "set_theme"):
                rb.set_theme(self.theme)
        for b in getattr(self, "rail_buttons", {}).values():
            if hasattr(b, "set_theme"):
                b.set_theme(self.theme)
        for label, name in getattr(self, "_tile_icons", ()):
            label.setPixmap(icons.pixmap(name, self.theme.accent, 20))
        if getattr(self, "ver_icon_lbl", None) is not None:
            self.ver_icon_lbl.setPixmap(self._ver_field_icon(cur_eid))
        if dark_changed and getattr(self, "edition_menu", None) is not None:
            self.edition_menu.repaint_logos()
            self._paint_edition_field(cur_eid)
        if getattr(self, "nav", None) is not None:
            self.nav.set_accent(self.theme.accent)
        if getattr(self, "keyboard_ring", None) is not None:
            self.keyboard_ring.set_accent(self.theme.accent)
        if getattr(self, "_accent_swatches", None) is not None:
            # The "follow game" swatch wears the edition's own accent.
            self._refresh_accent_row()
        if getattr(self, "_nav_devices", ()):
            self._refresh_nav_legend()
        if getattr(self, "mods_page", None) is not None and \
                self.stack.currentWidget() is self.mods_page:
            self.mods_page.refresh_builds()
        if dark_changed and _alive(getattr(self, "accounts_menu", None)):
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
    RAIL_WIDE = 208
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

        acct_meta = QVBoxLayout()
        acct_meta.setContentsMargins(0, 0, 0, 0)
        acct_meta.setSpacing(2)
        self.acct_text = QLabel(tr("Sign in"))
        self.acct_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.acct_text.setStyleSheet("font-weight:700; font-size:13px;")
        acct_meta.addWidget(self.acct_text)
        sub_row = QHBoxLayout()
        sub_row.setContentsMargins(0, 0, 0, 0)
        sub_row.setSpacing(5)
        self.acct_dot = QFrame()
        self.acct_dot.setFixedSize(6, 6)
        self.acct_dot.setStyleSheet(
            f"background:{self.theme.sub}; border:none; border-radius:0px;")
        sub_row.addWidget(self.acct_dot, 0, Qt.AlignVCenter)
        self.acct_sub_label = QLabel(tr("Offline"))
        self.acct_sub_label.setObjectName("Sub")
        self.acct_sub_label.setStyleSheet("font-size:10.5px;")
        sub_row.addWidget(self.acct_sub_label, 0, Qt.AlignVCenter)
        sub_row.addStretch(1)
        acct_meta.addLayout(sub_row)
        al.addLayout(acct_meta, 1)

        self.acct_caret = McChevron("down", self.theme)
        al.addWidget(self.acct_caret)
        self.acct_card.clicked.connect(self.open_accounts_menu)
        col.addWidget(self.acct_card)

        # Official Minecraft Launcher-style left-rail game list (all 3.0.0 editions)
        # Preview and UWP are channels of BEDROCK EDITION's, picked in the
        # version list beside PLAY (#495): no tile of their own.
        _RAIL_LABELS = {
            "release": tr("BEDROCK EDITION"),
            "java": tr("JAVA EDITION"),
            "dungeons": tr("DUNGEONS"),
            "dungeons2": tr("DUNGEONS II"),
            "legends": tr("LEGENDS"),
            "education": tr("EDUCATION"),
        }
        self._rail_edition_group = QButtonGroup(self)
        self._rail_edition_group.setExclusive(True)
        self.rail_edition_buttons: dict[str, McRailEditionButton] = {}
        self.rail_editions = _RailEditions()
        self.rail_editions.setSizePolicy(QSizePolicy.Preferred,
                                         QSizePolicy.Preferred)
        self.rail_editions.setFocusPolicy(Qt.NoFocus)   # no Tab stop of its own
        editions_host = QWidget()
        editions_col = QVBoxLayout(editions_host)
        editions_col.setContentsMargins(0, 0, 0, 0)
        editions_col.setSpacing(0)
        for eid, entry in self._edition_entries.items():
            if _rail_edition_id(eid) != eid:
                continue
            label = _RAIL_LABELS.get(
                eid, str(entry.get("short") or entry.get("name") or eid).upper()
            )
            rb = McRailEditionButton(
                label, preview=(eid == "preview"), theme=self.theme,
                edition_id=eid,
            )
            self._rail_edition_group.addButton(rb)
            rb.clicked.connect(
                lambda _checked=False, target=eid: self._on_edition_rail_clicked(target)
            )
            self.rail_edition_buttons[eid] = rb
            editions_col.addWidget(rb)
        self.rail_editions.setWidget(editions_host)
        col.addWidget(self.rail_editions)

        self.rail_stable_btn = self.rail_edition_buttons.get("release")
        self.rail_preview_btn = self.rail_edition_buttons.get("preview")
        # Compatibility alias for controller-nav discovery & legacy tests
        self.edition_field = self.rail_stable_btn
        self.edition_badge = None
        self.edition_name = None
        self.edition_caret = None

        # Keep aliases expected by existing tests & edition switching
        self.stable_btn = self.edition_buttons["release"]
        self.preview_btn = self.edition_buttons["preview"]

        col.addStretch(1)

        # Bottom rail destinations: WHAT'S NEW & SETTINGS (separate from Installations)
        # Each its own Tab stop: in the header tabs' exclusive group, of the
        # eight Tab reached only one, What's New, and Settings never;
        # _sync_rail lights the open page's.
        self.rail_buttons = {}

        self.whats_new_btn = McRailActionButton(tr("WHAT'S NEW"), "news", self.theme)
        self.whats_new_btn.clicked.connect(self.open_changelog)
        self.rail_buttons["changelog"] = self.whats_new_btn
        col.addWidget(self.whats_new_btn)

        self.settings_btn = McRailActionButton(tr("SETTINGS"), "sliders", self.theme)
        self.settings_btn.clicked.connect(self.open_settings)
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
        foot.addWidget(btn(tr("Report"), self.open_report, kind="ghost-small",
                           h=22))
        foot.addWidget(btn("GitHub", self._open_github, kind="ghost-small",
                           h=22))
        col.addWidget(self.rail_foot)
        return rail

    def _on_edition_rail_clicked(self, edition_id: str):
        if self.stack.currentWidget() is not self.hero_page:
            self.go_home()
        if edition_id == "release":
            # BEDROCK EDITION's tile: the channel chosen last (#495).
            edition_id = self._bedrock_channel()
        self.select_edition(edition_id)

    def _bedrock_channel(self):
        """The channel of Minecraft for Windows chosen last: Release,
        Preview or UWP, which BEDROCK EDITION's tile goes back to."""
        channel = str(self.settings.get(_BEDROCK_CHANNEL_KEY) or "").lower()
        if channel in _BEDROCK_CHANNELS and channel in self.edition_buttons:
            return channel
        return "release"

    def _sync_edition_rail(self, edition_id: str):
        btns = getattr(self, "rail_edition_buttons", None)
        if not btns:
            return
        edition_id = _rail_edition_id(edition_id)
        if self._page_key() in self._STANDALONE_PAGES or edition_id not in btns:
            self._rail_edition_group.setExclusive(False)
            for b in btns.values():
                b.setChecked(False)
            self._rail_edition_group.setExclusive(True)
            return
        target = btns.get(edition_id)
        if target is not None and not target.isChecked():
            target.setChecked(True)

    def _sync_edition_tabs(self, edition_id: str):
        """Show only the header tabs that genuinely apply to ``edition_id``."""
        tabs = getattr(self, "rail_buttons", None)
        if not tabs:
            return
        eid = str(edition_id or "release").lower()
        is_bedrock_ed = eid in ("release", "preview")
        has_versions = eid in ("release", "preview", "education", "uwp")
        visibility = {
            "home": True,
            "installations": has_versions,
            "content": is_bedrock_ed,
            "mods": is_bedrock_ed,
            "profiles": True,
            "shortcuts": True,
        }
        if getattr(self, "_last_tab_edition", None) != eid:
            self._last_tab_edition = eid
            for key, visible in visibility.items():
                btn_tab = tabs.get(key)
                # Use isHidden() (not isVisible(), which is always False before
                # window.show() and caused Bedrock-only tabs to leak on cold start).
                if btn_tab is not None and btn_tab.isHidden() == visible:
                    btn_tab.setVisible(visible)
        cur_key = self._page_key()
        if cur_key in visibility and not visibility[cur_key]:
            self.go_home()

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
        self.nav_legend = QLabel()
        self.nav_legend.setObjectName("Muted")
        self.nav_legend.setTextFormat(Qt.RichText)
        self.nav_legend.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.nav_legend.setStyleSheet("font-size: 11.5px;")
        self.nav_legend.hide()
        top_line.addWidget(self.nav_legend, 0, Qt.AlignRight | Qt.AlignVCenter)
        v.addLayout(top_line)

        tabs = QHBoxLayout()
        tabs.setContentsMargins(0, 0, 0, 0)
        tabs.setSpacing(12)
        # One Tab stop, the tab of the page shown, and the arrow keys from
        # tab to tab, as in a tab bar.
        self.header_tab_group = QButtonGroup(self)
        self.header_tab_group.setExclusive(True)

        def tab_stop_on_page(button, checked):
            # Qt keeps the Tab stop on the tab last focused: a page opened
            # from the rail or by the game's card left it on another tab, so
            # Tab landed on "Play" while Add-ons & Maps was shown.
            if not checked:
                return
            for other in self.header_tab_group.buttons():
                policy = other.focusPolicy()
                other.setFocusPolicy(policy | Qt.TabFocus if other is button
                                     else policy & ~Qt.TabFocus)

        self.header_tab_group.buttonToggled.connect(tab_stop_on_page)

        def add_tab(key, label, slot, _tip=""):
            tb = McHeaderTab(label, self.theme)
            tb.clicked.connect(lambda _=False: slot())
            self.header_tab_group.addButton(tb)
            self.rail_buttons[key] = tb
            tabs.addWidget(tb)
            return tb

        add_tab("home", tr("Play"), self.go_home)
        add_tab("installations", tr("Installations"), self.open_installations)
        add_tab("content", tr("Add-ons & Maps"), self.open_content)
        self.mods_card = add_tab("mods", tr("Mods"), self.open_mods)
        add_tab("profiles", tr("Profiles"), self.open_profiles)
        add_tab("shortcuts", tr("Shortcuts"), self.open_shortcuts)
        tabs.addStretch(1)
        v.addLayout(tabs)
        return bar

    # Top-level rail pages that stand on their own outside the game header bar.
    _STANDALONE_PAGES = frozenset({"settings", "changelog"})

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
                          ("installations", "_installations_page"),
                          ("content", "content_page"),
                          ("mods", "mods_page"),
                          ("profiles", "_profiles_page"),
                          ("shortcuts", "shortcuts_page"),
                          ("settings", "_settings_page"),
                          ("changelog", "_changelog_page")):
            target = getattr(self, attr, None)
            if page is not None and target is not None and page is target:
                return key
        return "home"

    def _sync_rail(self):
        """Light up the active header tab or sidebar destination."""
        key = self._page_key()
        is_standalone = key in self._STANDALONE_PAGES
        if getattr(self, "header_bar", None) is not None:
            self.header_bar.setVisible(not is_standalone)
        # An exclusive group keeps its tab lit when What's New or Settings,
        # which are in none, opens: let go of it for the time of the loop.
        tabs = getattr(self, "header_tab_group", None)
        if tabs is not None:
            tabs.setExclusive(False)
        for k, button in getattr(self, "rail_buttons", {}).items():
            active = (k == key)
            if hasattr(button, "set_current"):
                button.set_current(active)
            elif hasattr(button, "set_active_page"):
                button.set_active_page(active)
            elif button.isChecked() != active:
                button.setChecked(active)
        if tabs is not None:
            tabs.setExclusive(True)
        if getattr(self, "_rail_edition_group", None) is not None:
            self._sync_edition_rail(self._checked_edition_id())
        if getattr(self, "page_title", None) is not None:
            self.page_title.setText(self._PAGE_TITLES.get(key, ""))

    def _defer_page_load(self, page, callback):
        """Schedule a page's data load after the current tab switch paints.

        Rapidly hopping across tabs increments ``_page_nav_gen`` so skipped
        intermediate pages never start redundant scans or network fetches.
        """
        self._page_nav_gen += 1
        gen = self._page_nav_gen

        def _run():
            if (not _alive(self) or self._page_nav_gen != gen
                    or self.stack.currentWidget() is not page):
                return
            callback()

        QTimer.singleShot(0, _run)

    def open_installations(self):
        if self.stack.currentWidget() is not self.installations_page:
            self.stack.setCurrentWidget(self.installations_page)
            self._nav_follow_page(self.installations_page)
        self._defer_page_load(
            self.installations_page, self.installations_page.opened)

    def _show_page(self, page, entered=None):
        self._page_nav_gen += 1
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
        opener = getattr(self.shortcuts_page, "opened_async",
                         self.shortcuts_page.opened)
        self._defer_page_load(self.shortcuts_page, opener)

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
        switched = self.stack.currentWidget() is not self.content_page
        if switched:
            self.stack.setCurrentWidget(self.content_page)
            self._nav_follow_page(self.content_page)
        if kind or query or slug:
            if switched:
                self.content_page.opened()
            if kind:
                self.content_page.show_kind(kind)
            if query:
                self.content_page.search_for(query)
            if slug:
                self.content_page.open_slug(slug)
        elif switched:
            self._defer_page_load(self.content_page, self.content_page.opened)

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
        self.open_target("https://github.com/Wyze3306/BedrockOnLinux")

    # ------------------------------------------------------------ hero (scrollable Play page)
    def _build_hero(self) -> QWidget:
        scroll = OreScrollArea()
        scroll.setObjectName("PlayScroll")
        # No Tab stop of its own, where the focus showed nowhere: Tab to a
        # box of the Play bar scrolls it into sight.
        scroll.setFocusPolicy(Qt.NoFocus)
        # Its height leaves the key art room for the Play bar on a short
        # window.
        scroll.viewport_resized.connect(self._fit_hero_to_page)
        self._play_scroll = scroll

        content = QWidget()
        col = QVBoxLayout(content)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        # 1 + 2. Official Minecraft Launcher hero artwork + PlayBar composite
        # where the PLAY button straddles the top seam of #PlayBar (half in hero, half in dock).
        self.hero_stage = MinecraftStage(
            self.theme,
            splash_text=self._splash_pool[0] if self._splash_pool else "")
        self.hero_stage.setFixedHeight(_HERO_HEIGHT)
        self.hero_stage.splash_clicked.connect(self._cycle_splash)
        # Kept hidden for test compatibility; version is already shown in the Play bar below.
        self.selected_chip = QLabel(self.hero_stage)
        self.selected_chip.setObjectName("Chip")
        self.selected_chip.hide()

        dock = self._build_dock()
        self._play_dock = dock
        self.play_btn = McPlayButton(tr("PLAY"), self.do_play, self.theme,
                                     w=248, h=54)

        class _HeroPlayComposite(QWidget):
            def __init__(self, hero_w, dock_w, play_w):
                super().__init__()
                self._hero = hero_w
                self._dock = dock_w
                self._play = play_w
                v = QVBoxLayout(self)
                v.setContentsMargins(0, 0, 0, 0)
                v.setSpacing(0)
                v.addWidget(hero_w, 1)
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
        # Tab as the bar reads: the version, the Editor, PLAY, the profile,
        # the log.
        # Made last and laid over the bar, PLAY came after the log.
        QWidget.setTabOrder(self.ver_field, self.editor_btn)
        QWidget.setTabOrder(self.editor_btn, self.play_btn)
        QWidget.setTabOrder(self.play_btn, self.prof_card)
        QWidget.setTabOrder(self.prof_card, self.details_btn)
        self._play_col = col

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
        if not self.settings.get("home_featured", _HOME_FEATURED_DEFAULT):
            self.featured.hide()
            self.featured_band.hide()

        # 5. Under the Play bar of a game other than Bedrock, and only where
        #    there is something to say or to set.
        self.edition_info_band = QFrame()
        self.edition_info_band.setObjectName("FeaturedBand")
        eb = QVBoxLayout(self.edition_info_band)
        eb.setContentsMargins(24, 14, 24, 14)
        eb.setSpacing(12)

        # Why this computer cannot play it.
        self._edition_notice = QFrame()
        self._edition_notice.setObjectName("Card")
        nl = QVBoxLayout(self._edition_notice)
        nl.setContentsMargins(20, 12, 20, 12)
        nl.setSpacing(4)
        self._edition_notice_title = QLabel(tr("Not available here"))
        self._edition_notice_title.setStyleSheet(
            "font-size:14px; font-weight:800;")
        nl.addWidget(self._edition_notice_title)
        self._edition_notice_text = QLabel("")
        self._edition_notice_text.setObjectName("Sub")
        self._edition_notice_text.setWordWrap(True)
        self._edition_notice_text.setStyleSheet("font-size:12.5px;")
        nl.addWidget(self._edition_notice_text)
        eb.addWidget(self._edition_notice)
        self.edition_info_band.hide()
        col.addWidget(self.edition_info_band)

        scroll.setWidget(content)
        scroll.viewport_resized.connect(
            lambda size: self.featured.sync_to_width(max(1, size.width() - 48))
        )
        return scroll

    def _sync_home_for_edition(self, edition_id: str, force: bool = False):
        eid = str(edition_id or "release").lower()
        show_feat_setting = bool(self.settings.get("home_featured", _HOME_FEATURED_DEFAULT))
        state_key = (eid, show_feat_setting)
        if not force and getattr(self, "_last_home_state", None) == state_key:
            return
        self._last_home_state = state_key
        is_bedrock_ed = eid in ("release", "preview")
        show_feat = is_bedrock_ed and show_feat_setting
        # Use isHidden() rather than isVisible() because before MainWindow.show(),
        # isVisible() is always False and would skip hiding featured_band on cold start.
        if _alive(getattr(self, "featured_band", None)):
            if self.featured_band.isHidden() == show_feat:
                self.featured_band.setVisible(show_feat)
        if _alive(getattr(self, "featured", None)):
            if self.featured.isHidden() == show_feat:
                self.featured.setVisible(show_feat)
            if (show_feat and getattr(self, "_network_started", False)
                    and not self.featured.shelves and not self.featured._loading):
                QTimer.singleShot(120, self.featured.load)
        self._set_hero_fills_page(not show_feat)
        if _alive(getattr(self, "editor_btn", None)):
            self.editor_btn.setVisible(is_bedrock_ed)
            self.ver_field.setMinimumWidth(
                _DOCK_WING_MIN - (8 + 46 if is_bedrock_ed else 28))
            self.ver_field.setMaximumWidth(204 if is_bedrock_ed else 232)
        self._sync_ver_field_tip(eid)
        info_band = getattr(self, "edition_info_band", None)
        if not _alive(info_band):
            return
        why = javaedition.problem() if eid == javaedition.ID else None
        self._edition_notice_text.setText(why or "")
        self._edition_notice.setVisible(bool(why))
        info_band.setVisible(bool(why))

    @staticmethod
    def _steam_tip_text(eid: str) -> str:
        number = steamlaunch.app_id(eid)
        if number is None:
            return ""
        return tr(
            "For a copy you own on Steam: PLAY opens it in Steam "
            "(steam://rungameid/{app_id}), with no Microsoft Store download "
            "and no Microsoft licence. Steam runs the game from there, so "
            "the launcher does not follow the session: no KILL button, no "
            "Discord or Xbox presence, and its engine and graphics settings "
            "do not apply. If Steam is not installed, PLAY says so; in "
            "Flatpak, your desktop says no app can open the link."
        ).format(app_id=number)

    def _sync_ver_field_tip(self, eid: str):
        vf = getattr(self, "ver_field", None)
        if not _alive(vf):
            return
        tip = self._steam_tip_text(eid) if steamlaunch.enabled(self.settings, eid) else ""
        vf.setToolTip(
            OreHelpBadge._format_html(tip, tr("Launch through Steam")) if tip else ""
        )

    def _ver_field_icon(self, edition_id: str) -> QPixmap:
        if steamlaunch.enabled(self.settings, edition_id):
            return make_steam_pixmap(26)
        return self.edition_logo(edition_id, 26)

    def _set_steam_launch(self, on):
        eid = self._checked_edition_id()
        if steamlaunch.app_id(eid) is None:
            return
        self._flush_pending_settings()
        self.settings = load_settings()
        steamlaunch.set_enabled(self.settings, eid, bool(on))
        save_settings(self.settings)
        if _alive(getattr(self, "ver_icon_lbl", None)):
            self.ver_icon_lbl.setPixmap(self._ver_field_icon(eid))
        if _alive(getattr(self, "ver_sub_label", None)):
            self.ver_sub_label.setText(self._edition_sub_text(eid))
        self._sync_ver_field_tip(eid)
        self._show_idle_status()

    def _home_tile(self, glyph, name, hint, slot) -> QFrame:
        tile = QFrame(); tile.setObjectName("Tile")
        tile.setCursor(Qt.PointingHandCursor)
        tile.setFixedHeight(58)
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

    def _fill_splash_pool(self):
        """The yellow lines the banner takes turns through, shuffled."""
        choice = splash_choice(self.settings)
        if choice == SPLASH_NONE:
            pool = ()
        elif choice == SPLASH_MINECRAFT:
            pool = game_splashes(
                [self.settings.get("game_dir"),
                 *(version_dir("release", build) for build in
                   sorted(installed_versions("release"), reverse=True))])
        else:
            pool = launcher_splashes(i18n.get_language())
        self._splash_pool = list(pool)
        random.shuffle(self._splash_pool)
        self._splash_index = 0

    def _save_splash_choice(self, _index=0):
        self._save_setting(SPLASH_SETTING, self.splash_combo.currentData())
        self._fill_splash_pool()
        self.hero_stage.set_splash(
            self._splash_pool[0] if self._splash_pool else "")

    def _cycle_splash(self):
        pool = self._splash_pool
        if not pool:
            return
        self._splash_index += 1
        if self._splash_index >= len(pool):
            last = pool[-1]
            random.shuffle(pool)
            if len(pool) > 1 and pool[0] == last:
                pool[0], pool[-1] = pool[-1], pool[0]
            self._splash_index = 0
        self.hero_stage.set_splash(pool[self._splash_index])

    def _hero_stage_target_size(self) -> tuple[int, int]:
        stage = getattr(self, "hero_stage", None)
        if _alive(stage) and stage.width() > 64 and stage.height() > 64:
            return (stage.width(), stage.height())
        return (artwork.HERO_COVER_WIDTH, artwork.HERO_COVER_HEIGHT)

    def _preload_cached_hero_artwork(self):
        """Immediately decode & pre-bake an already-cached local cover at t=0ms.

        Zero network I/O (safe before netpolicy is decided) so cold startups
        display the real hero cover without waiting for the 80ms network timer
        or stalling the UI thread on full-resolution image scaling.
        """
        eid = self._checked_edition_id()
        is_beta = (eid == "preview")
        saved_ver = str(self.settings.get("mc_version") or "").strip()
        entry = (getattr(self, "_edition_entries", None) or {}).get(eid) or {}
        product_id = entry.get("product")
        custom_path = artwork.get_custom_cover(eid) if eid in ("release", "preview") else None
        local_path = custom_path or artwork.get_memory_cached_artwork_path(
            saved_ver, is_beta=is_beta, edition_id=eid, product_id=product_id,
        )
        if local_path is None:
            return
        try:
            sig = (str(local_path), local_path.stat().st_mtime_ns)
        except OSError:
            return
        stage_w, stage_h = self._hero_stage_target_size()
        y_align = MinecraftStage.y_align_for(eid)
        self._artwork_last_key = (eid, saved_ver, is_beta, sig if custom_path else None)
        self._artwork_inflight_key = self._artwork_last_key
        self._artwork_req_id += 1
        req_id = self._artwork_req_id

        def _decode_local():
            full_img, baked_img = MinecraftStage.bake_backdrop_image(
                local_path, stage_w, stage_h, eid
            )
            return (sig, full_img, baked_img)

        worker = Worker(_decode_local)

        def _on_ready(result):
            if not _alive(self) or not _alive(self.hero_stage):
                return
            if req_id != self._artwork_req_id:
                return
            self._artwork_inflight_key = None
            r_sig, full_img, baked_img = result
            if baked_img is None:
                return
            pm = QPixmap.fromImage(baked_img)
            if pm.isNull():
                return
            prebaked = (stage_w, stage_h, y_align)
            cache = getattr(self, "_artwork_pixmap_cache", None)
            if cache is not None:
                cache[(r_sig, prebaked)] = (pm, full_img, prebaked)
            self._artwork_active_sig = (r_sig, eid)
            # Instant paint on cold startup if stage has not yet rendered a cover
            self.hero_stage.set_backdrop_pixmap(
                pm, prebaked=prebaked, raw_image=full_img,
                animate=(self.hero_stage._art_pixmap is not None),
            )

        worker.done.connect(_on_ready)
        self._start_worker(f"artwork-{req_id}", worker)

    def refresh_hero_artwork(self, version_tag: str = "", is_beta: Optional[bool] = None,
                             edition_id: Optional[str] = None, force: bool = False):
        """Load custom cover if configured, otherwise official Mojang/Store hero art."""
        if not _alive(self):
            return
        if edition_id is None:
            edition_id = self._checked_edition_id()
        edition_id = str(edition_id or "release").lower()
        if is_beta is None:
            is_beta = (edition_id == "preview")
        entry = (getattr(self, "_edition_entries", None) or {}).get(edition_id) or {}
        product_id = entry.get("product")

        custom_path = None
        if edition_id in ("release", "preview"):
            custom_path = artwork.get_custom_cover(edition_id)
        custom_sig = None
        if custom_path is not None:
            try:
                custom_sig = (str(custom_path), custom_path.stat().st_mtime_ns)
            except OSError:
                custom_path = None
        key = (edition_id, version_tag or "", bool(is_beta), custom_sig)
        if not force and key == self._artwork_last_key and (
            self.hero_stage._art_pixmap is not None
            or key == getattr(self, "_artwork_inflight_key", None)
        ):
            return
        prev_edition = self._artwork_last_key[0] if isinstance(self._artwork_last_key, tuple) and self._artwork_last_key else None
        self._artwork_last_key = key

        stage_w, stage_h = self._hero_stage_target_size()
        y_align = MinecraftStage.y_align_for(edition_id)
        prebaked_spec = (stage_w, stage_h, y_align)

        # Fast synchronous RAM-cache / same-file hit (0.1ms, zero thread spawn & zero decode)
        cache = getattr(self, "_artwork_pixmap_cache", None)
        fast_path = custom_path or artwork.get_memory_cached_artwork_path(
            version_tag, is_beta=is_beta, edition_id=edition_id, product_id=product_id,
        )
        if fast_path is not None:
            try:
                fast_sig = (str(fast_path), fast_path.stat().st_mtime_ns)
            except OSError:
                fast_sig = None
            if not force and fast_sig is not None and (fast_sig, edition_id) == getattr(self, "_artwork_active_sig", None) and self.hero_stage._art_pixmap is not None:
                return
            if cache is not None and fast_sig is not None:
                cached_entry = cache.get((fast_sig, prebaked_spec))
                if cached_entry is not None:
                    pm, raw_img, spec = cached_entry
                    self._artwork_req_id += 1
                    self._artwork_active_sig = (fast_sig, edition_id)
                    self.hero_stage.set_backdrop_pixmap(pm, prebaked=spec, raw_image=raw_img)
                    return

        # When switching to a different game without a RAM-cached image yet,
        # clear the previous game's cover so the new game's voxel horizon shows
        # cleanly while its official cover downloads/decodes.
        if prev_edition is not None and prev_edition != edition_id:
            self._artwork_active_sig = None
            self.hero_stage.set_backdrop_pixmap(None)

        self._artwork_inflight_key = key
        self._artwork_req_id += 1
        req_id = self._artwork_req_id

        def _fetch_and_decode():
            src_path = custom_path
            sig = custom_sig
            if src_path is None:
                src_path = artwork.get_cached_artwork(
                    version_tag, is_beta=is_beta, edition_id=edition_id, product_id=product_id,
                )
                if not src_path:
                    return (None, None, None)
                try:
                    sig = (str(src_path), src_path.stat().st_mtime_ns)
                except OSError:
                    sig = None
            full_img, baked_img = MinecraftStage.bake_backdrop_image(
                src_path, stage_w, stage_h, edition_id
            )
            return (sig, full_img, baked_img)

        worker = Worker(_fetch_and_decode)

        def on_done(result):
            if not _alive(self) or not _alive(self.hero_stage):
                return
            if req_id != self._artwork_req_id:
                return
            self._artwork_inflight_key = None
            sig, full_img, baked_img = result if isinstance(result, tuple) and len(result) == 3 else (None, None, None)
            if baked_img is None:
                if force or prev_edition != edition_id:
                    self._artwork_active_sig = None
                    self.hero_stage.set_backdrop_pixmap(None)
                return
            pm = QPixmap.fromImage(baked_img)
            if not pm.isNull():
                if sig is not None and cache is not None:
                    if len(cache) >= 12:
                        cache.pop(next(iter(cache)))
                    cache[(sig, prebaked_spec)] = (pm, full_img, prebaked_spec)
                self._artwork_active_sig = (sig, edition_id)
                self.hero_stage.set_backdrop_pixmap(
                    pm, prebaked=prebaked_spec, raw_image=full_img,
                )

        worker.done.connect(on_done)
        self._start_worker(f"artwork-{req_id}", worker)

    def _set_hero_fills_page(self, fill: bool):
        """With nothing shown under the Play bar, the key art grows to fill
        the page and the Play bar sits at the bottom of the window, as in the
        official launcher; otherwise it keeps its height and the page
        scrolls."""
        stage = getattr(self, "hero_stage", None)
        wrap = getattr(self, "_hero_play_wrap", None)
        col = getattr(self, "_play_col", None)
        if not (_alive(stage) and _alive(wrap)) or col is None:
            return
        self._hero_fills = fill
        if fill:
            stage.setMinimumHeight(_HERO_MIN_HEIGHT)
            stage.setMaximumHeight(_QWIDGETSIZE_MAX)
            stage.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        else:
            stage.setFixedHeight(self._hero_height())
            stage.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        col.setStretchFactor(wrap, 1 if fill else 0)

    def _hero_height(self):
        """The key art's height where it does not fill the page: 352 px, or
        what a window too short for it leaves above the Play bar."""
        scroll = getattr(self, "_play_scroll", None)
        dock = getattr(self, "_play_dock", None)
        if not (_alive(scroll) and _alive(dock)):
            return _HERO_HEIGHT
        room = scroll.viewport().height() - dock.height()
        return max(_HERO_MIN_HEIGHT, min(_HERO_HEIGHT, room))

    def _fit_hero_to_page(self, _size=None):
        stage = getattr(self, "hero_stage", None)
        if getattr(self, "_hero_fills", True) or not _alive(stage):
            return
        height = self._hero_height()
        if stage.height() != height or stage.minimumHeight() != height:
            stage.setFixedHeight(height)

    def hide_home_featured(self):
        """The shelf's own Hide button: the same as turning it off in
        Settings, whose switch follows."""
        row = getattr(self, "_home_featured_switch", None)
        if _alive(row):
            row.switch.blockSignals(True)
            row.switch.setChecked(False)
            row.switch.blockSignals(False)
            row.switch.update()
        self._save_home_featured(False)

    def _save_home_featured(self, on):
        self._save_setting("home_featured", on)
        self._sync_home_for_edition(self._checked_edition_id())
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
        line.setSpacing(6)

        class _ElidedStatusLabel(QLabel):
            """Centered status line that uses the full dock center span and
            elides gracefully instead of clipping both left and right edges."""

            def __init__(self, text: str = "", parent=None):
                super().__init__(parent)
                self._full_text = ""
                self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
                self.setMinimumWidth(0)
                self.setAlignment(Qt.AlignCenter)
                self.setText(text)

            def text(self) -> str:
                return self._full_text

            def setText(self, text: str):
                self._full_text = str(text or "")
                self._update_elide()

            def resizeEvent(self, event):
                super().resizeEvent(event)
                self._update_elide()

            def _update_elide(self):
                avail = max(40, self.width() - 4) if self.width() > 4 else 10_000
                shown = self.fontMetrics().elidedText(
                    self._full_text, Qt.ElideRight, avail)
                super().setText(shown)
                self.setToolTip(
                    self._full_text if shown != self._full_text else "")

        self.status_label = _ElidedStatusLabel(tr("Ready to play."))
        self.status_label.setObjectName("Sub")
        self.status_label.setStyleSheet("font-size: 11.5px;")
        line.addWidget(self.status_label, 1)
        col.addLayout(line)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(240, 4)
        self.progress.hide()
        prog_row = QHBoxLayout()
        prog_row.setContentsMargins(0, 0, 0, 0)
        prog_row.setSpacing(0)
        prog_row.addStretch(1)
        prog_row.addWidget(self.progress)
        prog_row.addStretch(1)
        col.addLayout(prog_row)
        return col

    # ------------------------------------------------------------ dock (PLAY bar)
    def _build_dock(self) -> QFrame:
        dock = QFrame()
        dock.setObjectName("PlayBar")
        dock.setFixedHeight(62)
        h = QHBoxLayout(dock)
        h.setContentsMargins(24, 5, 24, 5)
        h.setSpacing(12)

        # Left wing (symmetric with the right wing so center_holder stays
        # dead-center under PLAY while expanding across the full middle span).
        # The layout takes the room it is short of from both wings alike: the
        # centre's stretch keeps it at its minimum while they shrink.
        left_wing = _DockWing()
        left_wing.setMaximumWidth(_DOCK_WING)
        lw = QHBoxLayout(left_wing)
        lw.setContentsMargins(0, 0, 0, 0)
        lw.setSpacing(8)
        lw.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        self.ver_field = McClickableBox(self.theme, flat=True, accent_bar=True)
        self.ver_field.setFixedHeight(46)
        self.ver_field.setMinimumWidth(_DOCK_WING_MIN - 28)
        self.ver_field.setMaximumWidth(232)
        self.ver_field.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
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
        self.ver_label = _DockLabel(tr("Loading…"))
        self.ver_label.setStyleSheet("font-weight:700; font-size:13px;")
        ver_meta.addWidget(self.ver_label)
        self.ver_sub_label = _DockLabel(tr("Latest release"))
        self.ver_sub_label.setObjectName("Sub")
        self.ver_sub_label.setStyleSheet("font-size:10.5px;")
        ver_meta.addWidget(self.ver_sub_label)
        vfl.addLayout(ver_meta, 1)
        self.ver_caret = McChevron("up", self.theme)
        vfl.addWidget(self.ver_caret)
        self.ver_field.clicked.connect(self.open_picker)
        lw.addWidget(self.ver_field, 1)

        # Bedrock Editor, which is the version beside it started another way:
        # shown for the games that have it (_sync_home_for_edition), and the
        # wing then reads as the right one does.
        self.editor_btn = McIconToggleButton(
            tr("Open Bedrock Editor"), "editor", self.theme, flat=True)
        self.editor_btn.setFixedSize(46, 46)
        self.editor_btn.setToolTip(OreHelpBadge._format_html(
            tr("Mojang's world-building tool, part of the game you already have: projects, brushes and scripted extensions instead of survival."),
            tr("Open Bedrock Editor")))
        self.editor_btn.setAccessibleDescription(
            tr("Start the selected Minecraft version in Editor mode instead of the game."))
        self.editor_btn.clicked.connect(self._do_open_editor)
        lw.addWidget(self.editor_btn, 0, Qt.AlignVCenter)
        h.addWidget(left_wing, 0)

        # Center reserve below the straddling PLAY button (expands across full center gap)
        center_holder = QWidget()
        center_holder.setMinimumWidth(240)
        center_holder.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        center = QVBoxLayout(center_holder)
        center.setContentsMargins(0, 22, 0, 2)
        center.setSpacing(2)
        center.addLayout(self._build_status_row())
        center.addStretch(1)
        h.addWidget(center_holder, 1)

        # Right wing (258px = 204 profile + 8 gap + 46 log btn; the profile
        # gives way when the wing does)
        right_wing = _DockWing()
        right_wing.setMaximumWidth(_DOCK_WING)
        rw = QHBoxLayout(right_wing)
        rw.setContentsMargins(0, 0, 0, 0)
        rw.setSpacing(8)

        self.prof_card = McClickableBox(self.theme, flat=True)
        self.prof_card.setFixedHeight(46)
        self.prof_card.setMinimumWidth(_DOCK_WING_MIN - 8 - 46)
        self.prof_card.setMaximumWidth(204)
        self.prof_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        pfl = QHBoxLayout(self.prof_card)
        pfl.setContentsMargins(12, 4, 12, 5)
        pfl.setSpacing(10)
        chest_lbl = QLabel()
        chest_lbl.setFixedSize(28, 28)
        chest_lbl.setPixmap(make_chest_pixmap(28))
        pfl.addWidget(chest_lbl)
        prof_meta = QVBoxLayout()
        prof_meta.setContentsMargins(0, 0, 0, 0)
        prof_meta.setSpacing(0)
        prof_cap = QLabel(tr("Profile"))
        prof_cap.setObjectName("Sub")
        prof_cap.setStyleSheet("font-size:10px;")
        prof_meta.addWidget(prof_cap)
        self.prof_label = _DockLabel(self._display_profile_name())
        self.prof_label.setStyleSheet("font-weight:700; font-size:13px;")
        prof_meta.addWidget(self.prof_label)
        pfl.addLayout(prof_meta, 1)
        self.prof_caret = McChevron("up", self.theme)
        pfl.addWidget(self.prof_caret)
        self.prof_card.clicked.connect(self.open_profile_menu)
        rw.addWidget(self.prof_card, 0, Qt.AlignVCenter)

        # Its name, never drawn, is what a screen reader says, and its tip.
        self.details_btn = McIconToggleButton(
            tr("Show the activity log"), "terminal", self.theme, flat=True)
        self.details_btn.setToolTip(tr("Show the activity log"))
        self.details_btn.setFixedSize(46, 46)
        self.details_btn.clicked.connect(self.toggle_details)
        rw.addWidget(self.details_btn, 0, Qt.AlignVCenter)
        h.addWidget(right_wing, 0)

        return dock

    def _paint_edition_toggle(self):
        pass  # QSS handles the checked-state colouring via #EditionRow:checked

    # What the home banner calls each edition.
    _HERO_NAMES = {
        "release": ("Minecraft Bedrock", "Bedrock Edition for Linux"),
        "preview": ("Minecraft Preview", "Bedrock's beta builds, on Linux"),
        "uwp": ("Minecraft Bedrock UWP", "Every release up to 1.21.114, on "
                "wine-uwp"),
    }

    # Editions that use crisp official 8x8 Minecraft Launcher pixel blocks
    # instead of Microsoft Store promotional posters.
    _PIXEL_ICON_EDITIONS = frozenset(
        {"release", "preview", "java", "dungeons", "dungeons2", "legends",
         "uwp"})

    def edition_logo(self, edition_id, size):
        eid = str(edition_id or "release").lower()
        if eid in self._PIXEL_ICON_EDITIONS:
            return make_edition_fallback_pixmap(eid, size)
        store_pm = self._edition_logos.get(eid)
        if store_pm is not None and not store_pm.isNull():
            return edition_pixmap(store_pm, size, self.theme)
        return make_edition_fallback_pixmap(eid, size)

    def _load_edition_logos(self):
        from . import storeart  # noqa: PLC0415 - network, worker only
        editions = [
            e for e in self._edition_entries.values()
            if e.get("id") not in self._PIXEL_ICON_EDITIONS
        ]
        if not editions:
            return
        worker = Worker(lambda: storeart.logos(editions))
        worker.done.connect(self._edition_logos_loaded)
        self._start_worker("edition-logos", worker)

    def _edition_logos_loaded(self, logos):
        rail_btns = getattr(self, "rail_edition_buttons", None) or {}
        for edition_id, data in (logos or {}).items():
            pixmap = QPixmap()
            if pixmap.loadFromData(data):
                self._edition_logos[edition_id] = pixmap
                if edition_id not in self._PIXEL_ICON_EDITIONS:
                    rb = rail_btns.get(edition_id)
                    if rb is not None and hasattr(rb, "set_icon_pixmap"):
                        rb.set_icon_pixmap(pixmap)
        self.edition_menu.repaint_logos()
        self._paint_edition_field(self._checked_edition_id())

    _EDITION_HEADER_TITLES = {
        "release": "MINECRAFT: BEDROCK EDITION",
        "preview": "MINECRAFT: PREVIEW",
        "java": "MINECRAFT: JAVA EDITION",
        "dungeons": "MINECRAFT DUNGEONS",
        "dungeons2": "MINECRAFT DUNGEONS II",
        "legends": "MINECRAFT LEGENDS",
        "education": "MINECRAFT EDUCATION",
        "uwp": "MINECRAFT: BEDROCK UWP",
    }

    def _paint_edition_field(self, edition_id):
        eid = str(edition_id or "release").lower()
        entry = self._edition_entries.get(eid) or {}
        if getattr(self, "edition_badge", None) is not None:
            self.edition_badge.setPixmap(self.edition_logo(eid, 22))
        if getattr(self, "edition_name", None) is not None:
            short = entry.get("short") or entry.get("name") or eid
            self.edition_name.setText(tr(short))
        self._sync_edition_rail(eid)
        self._sync_edition_tabs(eid)
        self._sync_home_for_edition(eid)
        if getattr(self, "ver_icon_lbl", None) is not None:
            self.ver_icon_lbl.setPixmap(self._ver_field_icon(eid))
            self.ver_caret.setVisible(eid != javaedition.ID)
        if getattr(self, "hero_stage", None) is not None:
            self.hero_stage.set_edition(eid)
        if getattr(self, "header_edition_label", None) is not None:
            hdr = self._EDITION_HEADER_TITLES.get(
                eid, (entry.get("name") or eid).upper()
            )
            self.header_edition_label.setText(hdr)

    def open_edition_menu(self):
        self.edition_menu.show_beside(self.edition_field, gap=6)

    def _pick_edition(self, edition_id):
        self.edition_menu.close()
        self.select_edition(edition_id)
        if self._page_key() in self._STANDALONE_PAGES:
            self.go_home()

    # ------------------------------------------------------------ log drawer
    def _build_log_drawer(self) -> QFrame:
        wrap = QFrame(); wrap.setObjectName("ActivityLog")
        wrap.setFixedHeight(220)
        v = QVBoxLayout(wrap)
        head = QHBoxLayout()
        lab = QLabel(tr("ACTIVITY LOG")); lab.setObjectName("Muted")
        head.addWidget(lab)
        head.addStretch(1)
        head.addWidget(btn(tr("Clear"), lambda: self.log_view.clear(), kind="flat",
                            w=64, h=24))
        # Wide enough for "Copied ✓", which replaces the label on click.
        self.copy_log_btn = btn(tr("Copy"), self._copy_log, kind="flat", w=84, h=24)
        head.addWidget(self.copy_log_btn)
        v.addLayout(head)
        self.log_view = enable_smooth_scroll(QTextEdit()); self.log_view.setReadOnly(True)
        v.addWidget(self.log_view)
        return wrap

    def _copy_log(self):
        QApplication.clipboard().setText(self.log_view.toPlainText())
        self.copy_log_btn.setText(tr("Copied") + " ✓")
        QTimer.singleShot(1200, lambda: _alive(self.copy_log_btn)
                          and self.copy_log_btn.setText(tr("Copy")))

    def toggle_details(self):
        self.ui_state["details"] = not self.ui_state["details"]
        scroll = getattr(self, "_play_scroll", None)
        if _alive(scroll):
            scroll.setUpdatesEnabled(False)
        try:
            self.log_drawer.setVisible(self.ui_state["details"])
            if hasattr(self.details_btn, "set_open_state"):
                self.details_btn.set_open_state(self.ui_state["details"])
            said = (tr("Hide the activity log") if self.ui_state["details"]
                    else tr("Show the activity log"))
            self.details_btn.setText(said)
            self.details_btn.setToolTip(said)
            if _alive(scroll):
                # Settle both the vertical height change and any scrollbar
                # show/hide width adjustment before the hero backdrop repaints,
                # so MinecraftStage only rescales once instead of twice.
                QApplication.sendPostedEvents(None, QEvent.LayoutRequest)
                QApplication.sendPostedEvents(scroll.viewport(), QEvent.Resize)
                scroll._sync_content_width()
                QApplication.sendPostedEvents(None, QEvent.LayoutRequest)
                content = scroll.widget()
                if content is not None and content.layout() is not None:
                    content.layout().activate()
        finally:
            if _alive(scroll):
                scroll.setUpdatesEnabled(True)
                scroll.update()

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
            return tr("Minecraft is running — close the game to come back here."), True
        if "game closed" in low:
            return tr("Minecraft closed."), True
        for needle, msg in self._FRIENDLY:
            if needle in low:
                return (tr(msg) if msg else None), False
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

    def _show_idle_status(self, force=False):
        """The status line when nothing is going on: "Ready to play." with
        a build beside PLAY for it to start, and nothing without one. Offline
        at start, a game whose list could not be read has none, and the line
        said "Ready to play." all the same.

        Any other message is left as it is, unless ``force``.
        """
        label = getattr(self, "status_label", None)
        if not _alive(label) or self.ui_state.get("busy"):
            return
        ready = tr("Ready to play.")
        if not force and label.text() not in ("", ready):
            return
        eid = self._checked_edition_id()
        playable = steamlaunch.enabled(self.settings, eid) or (
            self.selected_version() is not None and not (
                eid == javaedition.ID and javaedition.problem()))
        self.set_status(ready if playable else "")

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
                # The game is up: the launch's Xbox Live sign-in is settled.
                self._show_refused_sign_in()
            else:
                self._show_bar_busy()

    def _show_refused_sign_in(self):
        """Turn the account row to "Sign in again" when the launch found
        that Microsoft refuses the saved sign-in.

        The row goes green on the saved token alone and only the warm-up
        after a sign-in ever checked it, so a refused sign-in looked signed
        in while every server and Realm failed to join. The launch runs in
        this process (LaunchWorker), so its pre-auth diagnostic is here.
        """
        from .auth import xbl_preauth_diagnostic  # noqa: PLC0415
        diagnostic = xbl_preauth_diagnostic() or {}
        if diagnostic.get("category") == "signin" and msa_signed_in():
            self._refresh_account_row("refused")

    @staticmethod
    def _set_progress_phase(bar, phase: str):
        if bar is not None and bar.property("phase") != phase:
            bar.setProperty("phase", phase)
            style = bar.style()
            if style is not None:
                style.unpolish(bar)
                style.polish(bar)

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
        from .xodus import download_stage  # noqa: PLC0415
        stage = download_stage()
        installing = stage == "installing"
        self._set_progress_phase(
            self.progress, "installing" if installing else "downloading")
        pct = self._fill_bar(got, total)
        if pct is None:
            if installing:
                self.set_status(tr("Installing Minecraft…"))
            return
        if installing:
            self.set_status(tr("Installing Minecraft…  {pct}%").format(pct=pct))
        else:
            self.set_status(tr("Downloading Minecraft…  {pct}%").format(pct=pct))

    def set_named_progress(self, what, got, total):
        """A download other than the game's, under its own name (#481).

        The ones without a progress of their own report here: xodus-cli,
        fetched the first time PLAY needs it, the game engine, and smaller
        ones such as the certificate bundle; so does the launcher's own
        update. All of them used to read "Downloading Minecraft…". So did
        the steps that prepare a UWP build, which are handed the game's own
        progress and named where they run (bol.util.progress_step). The
        prefix, which wine-uwp's new-prefix.sh builds, has nothing to count:
        it says what it is, with the bar sweeping. The words are
        NAMED_PROGRESS's, which the Installations page says too.
        """
        named = NAMED_PROGRESS.get(what)
        if named is not None and "{pct}" not in named:
            self._set_progress_phase(self.progress, "installing")
            self._fill_bar(got, total)
            self.set_status(tr(named))
            return
        self._set_progress_phase(self.progress, "downloading")
        pct = self._fill_bar(got, total)
        if pct is None:
            return
        text = tr(named) if named is not None else tr("Downloading…  {pct}%")
        self.set_status(text.format(pct=pct))

    def _fill_bar(self, got, total):
        """Fill the bar to ``got`` of ``total``, and give the percentage.

        None, with the bar sweeping, when there is nothing to measure
        against: better than inventing a figure.
        """
        got, total = int(got), int(total)
        if total <= 0:
            self._show_bar_busy()
            return None
        got = min(max(got, 0), total)
        self.progress.show()
        self.progress.setRange(0, BAR_STEPS)
        self.progress.setValue(BAR_STEPS * got // total)
        return 100 * got // total

    def end_progress(self):
        self._set_progress_phase(self.progress, "")
        self.progress.hide()

    # ------------------------------------------------------------ version picker
    def _wire_version_picker(self):
        self.version_popup = VersionPicker(self)
        self.version_popup.picked.connect(self.set_version)
        self.version_popup.source_picked.connect(self._on_launch_source_picked)
        self.version_popup.closed.connect(lambda: self.ver_field.set_open_state(False))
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
        eid = self._checked_edition_id()
        if eid == javaedition.ID:
            return          # its versions are picked in Mojang's launcher
        if steamlaunch.app_id(eid) is not None:
            installed = self._installed_labels()
            store_label = self.ver_label.text()
            store_installed = store_label in installed
            entry = self._edition_entries.get(eid) or {}
            fallback_sub = store_label or (
                entry.get("short") or entry.get("name") or eid
            )
            self.version_popup.set_launch_sources(
                eid,
                store_subtitle=fallback_sub,
                store_installed=store_installed,
                steam_active=steamlaunch.enabled(self.settings, eid),
                steam_tip=self._steam_tip_text(eid),
            )
            self.version_popup.setFixedWidth(self.ver_field.width())
            self.ver_field.set_open_state(True)
            self.version_popup.show_above(self.ver_field, gap=1)
            return
        listed = [(l, v) for l, v in zip(self.ui_state.get("labels") or [],
                                         self.ui_state.get("versions") or [])
                  if self._listed_beside_play(v)]
        all_labels = [l for l, _v in listed]
        if not all_labels:
            if eid in _VERSION_LIST_ERRORS:
                # This game's list could not be read (offline at start,
                # say), and PLAY's box sends the player here to read it
                # again: the click did nothing, and the list stayed unread
                # until a restart.
                self._read_version_lists_again()
            return
        installed = self._installed_labels()
        # The builds on disk and the newest one (#474); older builds that
        # are not installed are installed from the Installations page.
        newest, offered = self._play_bar_offer(listed)
        shown = _play_bar_choices(all_labels, installed, offered)
        self.version_popup.set_labels(
            shown, self.ver_label.text(), installed, latest_labels=newest
        )
        self.version_popup.setFixedWidth(self.ver_field.width())
        self.ver_field.set_open_state(True)
        self.version_popup.show_above(self.ver_field, gap=1)

    def _on_launch_source_picked(self, source: str):
        self.version_popup.close()
        # A shortcut can turn the page to another game under an open list.
        if self.version_popup._source_edition == self._checked_edition_id():
            self._set_steam_launch(source == "steam")

    def set_version(self, label):
        self.version_popup.close()
        self.ver_label.setText(label)
        self._update_selected_chip()

    # Ownership is per game (#416): an account that owns Bedrock may not own
    # Dungeons, and "not owned" belongs on the page of the game that was
    # refused, not on every page and not in the account menu of the others.
    # Kept by edition id; setting it True marks the game on screen, False
    # forgets them all (a sign-in, a sign-out, another account).
    @property
    def _store_not_owned(self):
        refused = getattr(self, "_not_owned_editions", None)
        return bool(refused) and self._checked_edition_id() in refused

    @_store_not_owned.setter
    def _store_not_owned(self, value):
        if value:
            self._mark_not_owned(self._checked_edition_id())
        else:
            self._not_owned_editions = set()

    def _mark_not_owned(self, edition_id):
        refused = set(getattr(self, "_not_owned_editions", None) or ())
        refused.add(str(edition_id or "release").lower())
        self._not_owned_editions = refused

    def _forget_other_games_status(self, edition_id):
        """Leave the "not owned" status and account row to the game they are
        about (#416) when another game's page is opened."""
        said = getattr(self, "_not_owned_status", None)
        refused = getattr(self, "_not_owned_editions", None) or set()
        if said and edition_id not in refused \
                and self.status_label.text() == said:
            self._not_owned_status = None
            self.set_status("")
        if refused and hasattr(self, "accounts_menu"):
            QTimer.singleShot(0, self._refresh_accounts)

    def _checked_edition_id(self):
        for edition_id, button in getattr(self, "edition_buttons", {}).items():
            if button.isChecked():
                return edition_id
        return "release"

    def _edition_matches(self, v, wanted=None):
        return _version_edition_id(v) == (wanted or self._checked_edition_id())

    def _listed_beside_play(self, v):
        """Whether the version list beside PLAY holds this build: one of the
        game on screen, any of Minecraft for Windows' channels (#495)."""
        return (_rail_edition_id(_version_edition_id(v))
                == _rail_edition_id(self._checked_edition_id()))

    def _play_bar_offer(self, listed):
        """(newest of each channel, builds offered whether on disk or not)
        for the (label, version) pairs listed beside PLAY.

        A channel's newest is offered, as the official launcher's "Latest
        release" and "Latest preview" are (#474), and so is the build
        chosen now. UWP's newest is not: that channel ended with 1.21.114,
        and the New installation list has every build of it.
        """
        newest = _newest_by_edition([l for l, _v in listed],
                                    [v for _l, v in listed])
        offered = {label for edition_id, label in newest.items()
                   if edition_id != "uwp"}
        current = self.ver_label.text()
        if any(label == current for label, _v in listed):
            offered.add(current)
        return list(newest.values()), offered

    def select_edition(self, edition_id):
        eid = str(edition_id or "release").lower()
        self._forget_other_games_status(eid)
        if eid in getattr(self, "edition_buttons", {}):
            if not self.edition_buttons[eid].isChecked():
                self.edition_buttons[eid].setChecked(True)
        changed = False
        want_beta = (eid == "preview")
        if self.settings.get("show_betas") != want_beta:
            self.settings["show_betas"] = want_beta
            changed = True
        if self.settings.get("ui_edition") != eid:
            self.settings["ui_edition"] = eid
            changed = True
        if changed:
            self._schedule_save_settings()
        matches = [l for l, v in zip(self.ui_state.get("labels") or [],
                                      self.ui_state.get("versions") or [])
                   if self._edition_matches(v, eid)]
        if matches:
            # The build chosen in this edition, not its newest: going to
            # Dungeons and back used to land on the newest Minecraft, which
            # PLAY then downloaded (#434).
            wanted = self._edition_pick_label(
                eid, self.ui_state.get("labels") or [],
                self.ui_state.get("versions") or []) or matches[0]
            if self.ver_label.text() != wanted:
                self.set_version(wanted)
            else:
                self._update_selected_chip()
        else:
            if self.selected_version() is not None:
                # No build of this game is listed (its list could not be
                # read), and the one beside PLAY is another game's: PLAY on
                # this page started Dungeons after a visit there (#429).
                self.ver_label.setText("")
            self._show_idle_status()
            self.selected_chip.setText("")
            self._paint_edition_field(eid)
            if self.theme.edition != eid or self.theme.beta != want_beta:
                self.theme.edition = eid
                self.theme.beta = want_beta
                self.apply_theme()
            if getattr(self, "ver_sub_label", None) is not None:
                self.ver_sub_label.setText(self._edition_sub_text(eid))
            if self._network_started:
                self.refresh_hero_artwork("", is_beta=want_beta, edition_id=eid)

    def _edition_sub_text(self, edition_id: str) -> str:
        """The line under the version beside PLAY: where PLAY goes."""
        if steamlaunch.enabled(self.settings, edition_id):
            return tr("Through Steam")
        return self._edition_sub_label(edition_id)

    @staticmethod
    def _edition_sub_label(edition_id: str) -> str:
        eid = str(edition_id or "release").lower()
        if eid == "preview":
            return tr("Preview build")
        if eid == javaedition.ID:
            return (tr("Not available here")
                    if javaedition.problem()
                    else tr("Mojang's official launcher"))
        if eid in ("dungeons", "dungeons2", "legends"):
            # The line above it already names the game.
            return tr("Microsoft Store")
        if eid == "education":
            return tr("Education edition")
        if eid == "uwp":
            return tr("UWP build")
        return tr("Bedrock release")

    def _update_selected_chip(self):
        self._show_idle_status()
        lab = self.ver_label.text()
        if not lab or lab in ("Loading…", tr("Loading…")):
            self.selected_chip.setText("")
            return
        picked = self.selected_version()
        edition_id = (_version_edition_id(picked) if picked else
                      ("preview" if "BETA" in lab else "release"))
        is_beta = edition_id == "preview"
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
        if picked and edition_id in _BEDROCK_CHANNELS and \
                self.settings.get(_BEDROCK_CHANNEL_KEY) != edition_id:
            self.settings[_BEDROCK_CHANNEL_KEY] = edition_id
            changed = True
        if picked:
            picks = self.settings.get(_EDITION_VERSIONS_KEY)
            picks = dict(picks) if isinstance(picks, dict) else {}
            if picks.get(edition_id) != picked["tag"]:
                picks[edition_id] = picked["tag"]
                self.settings[_EDITION_VERSIONS_KEY] = picks
                changed = True
        if changed:
            self._schedule_save_settings()
        suffix = ("  ·  BETA" if is_beta
                  else "  ·  EDU" if edition_id == "education" else "")
        self.selected_chip.setText(f"  {display}{suffix}  ")
        if getattr(self, "ver_sub_label", None) is not None:
            self.ver_sub_label.setText(self._edition_sub_text(edition_id))
        btn_ed = self.edition_buttons.get(edition_id, self.stable_btn)
        if not btn_ed.isChecked():
            btn_ed.setChecked(True)
        self._paint_edition_field(edition_id)
        if self.theme.edition != edition_id or self.theme.beta != is_beta:
            self.theme.edition = edition_id
            self.theme.beta = is_beta
            self.apply_theme()
        if self._network_started:
            self.refresh_hero_artwork(cur_mc_ver, is_beta=is_beta, edition_id=edition_id)

    def selected_version(self):
        lab = self.ver_label.text()
        versions = self.ui_state.get("versions") or []
        if not versions or not lab:
            return None
        labels = self.ui_state.get("labels")
        if not labels or len(labels) != len(versions):
            labels = [_version_label(v) for v in versions]
        try:
            idx = labels.index(lab)
            return versions[idx]
        except ValueError:
            return None

    def _edition_pick_label(self, edition_id, labels, versions):
        """The label of the build last chosen in ``edition_id``, if listed.

        ``mc_version`` holds one build for the whole launcher, so choosing
        another game overwrote it; each edition's own choice is kept in
        ``edition_versions`` (edition id -> build tag) and found again here
        (#434). None when that edition has no choice on record, or when
        "Keep Minecraft up to date" moves it to its newest anyway.
        """
        settings = self.settings
        if keeps_up_to_date(edition_id, settings):
            return None
        picks = settings.get(_EDITION_VERSIONS_KEY)
        tag = picks.get(edition_id) if isinstance(picks, dict) else None
        if not tag:
            return None
        for label, version in zip(labels, versions):
            if _version_edition_id(version) == edition_id \
                    and version.get("tag") == tag:
                return label
        return None

    @staticmethod
    def _fetch_edition_versions(ed, ignore_cache=False):
        try:
            builds = list_versions(ed["id"], ignore_cache=ignore_cache)
        except Exception as exc:
            log._LOG_SINK(f"xx versions for {ed['id']}: {exc}")
            # PLAY's notice says this: in plain words when the list was out
            # of reach, not "(<urlopen error [Errno -3] …>)".
            _VERSION_LIST_ERRORS[ed["id"]] = (
                unreachable(exc) or str(exc) or type(exc).__name__)
            return []
        _VERSION_LIST_ERRORS.pop(ed["id"], None)
        return [
            {"tag": b["version"], "beta": ed.get("beta", False),
             "edition": ed, "installed": b.get("installed", False),
             "build": b.get("build"), "source": b.get("source")}
            for b in builds
        ]

    def refresh_versions(self, ignore_cache=False, on_done=None):
        """Selective 2-phase catalogue load: active edition first, others async.

        On startup, only the active edition is queried first so the Play bar
        becomes interactive immediately instead of waiting on Windows Update
        (Education) or versiondb (UWP). Remaining editions are fetched in
        parallel in the background and merged silently.
        """

        editions = list_editions(include_beta=True)
        active_eid = self._checked_edition_id()

        if ignore_cache:
            self.version_popup.refresh_btn.setEnabled(False)

            def work_all():
                by_id = {}
                with ThreadPoolExecutor(max_workers=max(1, len(editions))) as pool:
                    futs = {
                        ed["id"]: pool.submit(self._fetch_edition_versions, ed, True)
                        for ed in editions
                    }
                    for ed in editions:
                        by_id[ed["id"]] = futs[ed["id"]].result()
                out = []
                for ed in editions:
                    out.extend(by_id.get(ed["id"], ()))
                return out

            def done_all(versions):
                if _alive(self.version_popup):
                    self.version_popup.refresh_btn.setEnabled(True)
                self._on_versions_loaded(versions, merge=False)
                if on_done is not None:
                    on_done()

            def failed_all(exc):
                if _alive(self.version_popup):
                    self.version_popup.refresh_btn.setEnabled(True)
                log._LOG_SINK(f"xx versions: {exc}")
                if on_done is not None:
                    on_done()

            worker = Worker(work_all)
            worker.done.connect(done_all)
            worker.failed.connect(failed_all)
            if not self._start_worker("versions", worker) and _alive(self.version_popup):
                self.version_popup.refresh_btn.setEnabled(True)
                if on_done is not None:
                    on_done()
            return

        primary = [e for e in editions if e["id"] == active_eid] or editions[:1]
        primary_ids = {e["id"] for e in primary}
        rest = [e for e in editions if e["id"] not in primary_ids]

        def work_primary():
            out = []
            for ed in primary:
                out.extend(self._fetch_edition_versions(ed, False))
            return out

        def start_rest():
            if not rest or not _alive(self):
                if on_done is not None:
                    on_done()
                return

            def work_rest():
                by_id = {}
                with ThreadPoolExecutor(max_workers=min(5, len(rest))) as pool:
                    futs = {
                        ed["id"]: pool.submit(self._fetch_edition_versions, ed, False)
                        for ed in rest
                    }
                    for ed in rest:
                        by_id[ed["id"]] = futs[ed["id"]].result()
                out = []
                for ed in rest:
                    out.extend(by_id.get(ed["id"], ()))
                return out

            def done_rest(extra_versions):
                if extra_versions:
                    self._on_versions_loaded(extra_versions, merge=True)
                if on_done is not None:
                    on_done()

            def failed_rest(exc):
                log._LOG_SINK(f"xx versions (background): {exc}")
                if on_done is not None:
                    on_done()

            w_rest = Worker(work_rest)
            w_rest.done.connect(done_rest)
            w_rest.failed.connect(failed_rest)
            self._start_worker("versions-rest", w_rest)

        def done_primary(versions):
            if versions:
                self._on_versions_loaded(versions, merge=False)
            elif (_alive(self.ver_label)
                  and self.ver_label.text() in ("Loading…", tr("Loading…"))
                  and any(e["id"] in _VERSION_LIST_ERRORS for e in primary)):
                # Nothing to offer for this edition: not "Loading…" forever.
                self.ver_label.setText("")
                self._show_idle_status()
            start_rest()

        def failed_primary(exc):
            log._LOG_SINK(f"xx versions: {exc}")
            start_rest()

        worker = Worker(work_primary)
        worker.done.connect(done_primary)
        worker.failed.connect(failed_primary)
        if not self._start_worker("versions", worker) and on_done is not None:
            on_done()

    def _refresh_versions_from_picker(self):
        """The picker's ↻: re-check the build index past its 12-hour cache.

        Reached by someone who knows a build is out and does not see it yet
        -- the ordinary path only fetches once per launch (see
        refresh_versions), so without this the only way to see a build that
        appeared since was to restart the app after the cache expired.
        """
        self.refresh_versions(ignore_cache=True)

    def _read_version_lists_again(self):
        reading = tr("Refreshing Microsoft's build index…")
        self.set_status(reading)

        def after():
            if _alive(self) and _alive(self.status_label) \
                    and self.status_label.text() == reading:
                self._show_idle_status(force=True)

        self.refresh_versions(ignore_cache=True, on_done=after)

    def _on_versions_loaded(self, versions, merge: bool = False):
        if not _alive(self) or not _alive(self.ver_label):
            return
        if not versions:
            if not merge:
                log._LOG_SINK("xx no versions loaded")
            return
        if merge:
            order = [e["id"] for e in list_editions(include_beta=True)]
            order_idx = {eid: i for i, eid in enumerate(order)}
            incoming_eds = {_version_edition_id(v) for v in versions}
            existing = [
                v for v in (self.ui_state.get("versions") or [])
                if _version_edition_id(v) not in incoming_eds
            ]
            combined = existing + list(versions)
            combined.sort(key=lambda v: order_idx.get(_version_edition_id(v), 99))
            versions = combined

        self.ui_state["versions"] = versions
        labels = [_version_label(v) for v in versions]
        self.ui_state["labels"] = labels
        if (_alive(self.version_popup) and self.version_popup.isVisible()
                and not self.version_popup._source_mode):
            current = self.version_popup.list.currentItem()
            current_label = current.text() if current else self.ver_label.text()
            listed = [(l, v) for l, v in zip(labels, versions)
                      if self._listed_beside_play(v)]
            installed = self._installed_labels()
            newest, offered = self._play_bar_offer(listed)
            shown = _play_bar_choices([l for l, _v in listed], installed,
                                      offered)
            self.version_popup.set_labels(
                shown, current_label, installed, latest_labels=newest,
            )
        cur_eid = self._checked_edition_id()
        cur_picked = self.selected_version()
        if merge and cur_picked is not None and _version_edition_id(cur_picked) == cur_eid:
            # Active edition already has a valid selection; merge silently.
            return
        # Prefer a version matching the currently checked edition; fall back to saved index.
        ed_matches = [
            l for l, v in zip(labels, versions)
            if _version_edition_id(v) == cur_eid
        ]
        if merge:
            if not ed_matches:
                return      # see below: another title is no stand-in
            self.ver_label.setText(
                self._edition_pick_label(cur_eid, labels, versions)
                or ed_matches[0])
        else:
            saved = self._saved_version_index(versions)
            saved_eid = _version_edition_id(versions[saved])
            chosen_eid = (load_settings().get("ui_edition") or "").strip()
            if saved_eid in (cur_eid, chosen_eid):
                # The build last chosen, in the edition it was chosen in.
                self.ver_label.setText(labels[saved])
            elif ed_matches:
                self.ver_label.setText(
                    self._edition_pick_label(cur_eid, labels, versions)
                    or ed_matches[0])
            else:
                # No build of the edition the player chose is listed -- its
                # list could not be read. Another title's build is no
                # stand-in: with Minecraft's list out of reach this used to
                # select Dungeons, whose Store entry needs no list, and PLAY
                # downloaded a game the player did not have (#429).
                self._show_idle_status()
                return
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
        found = None
        for index, version in enumerate(versions):
            if version["tag"] == wanted and edition and \
                    _version_edition_id(version) == edition:
                found = index
                break
        else:
            for index, version in enumerate(versions):
                if version["tag"] == wanted:
                    found = index
                    break
            else:
                for index, version in enumerate(versions):
                    if (version["tag"].startswith(wanted + ".")
                            or format_display_version(version["tag"],
                                                      version["beta"])
                            == wanted):
                        found = index
                        break
        if found is None:
            return 0
        edition_id = _version_edition_id(versions[found])
        if keeps_up_to_date(edition_id, settings):
            # "Keep Minecraft up to date": the newest build of the edition
            # being played, as the official launcher does, which PLAY then
            # downloads. Each edition's builds are listed newest first.
            return next(index for index, version in enumerate(versions)
                        if _version_edition_id(version) == edition_id)
        return found

    # ------------------------------------------------------------ profile menu
    def _wire_profile_menu(self):
        self.profile_popup = ProfileMenu(self)
        self.profile_popup.switch.connect(self._switch_profile_target)
        self.profile_popup.new_window.connect(lambda p: open_profile_window(p))
        self.profile_popup.create_profile.connect(self._prompt_create_profile)
        self.profile_popup.manage.connect(self._open_profile_manager)
        self.profile_popup.closed.connect(lambda: self.prof_card.set_open_state(False))

    def open_profile_menu(self):
        info = current_profile_info()
        self.profile_popup.rebuild(list_profiles(), info.get("path"))
        self.profile_popup.setFixedWidth(self.prof_card.width())
        self.prof_card.set_open_state(True)
        self.profile_popup.show_above(self.prof_card, gap=1)

    def _profile_switch_blocked(self) -> bool:
        if self.ui_state.get("launch_active"):
            self.warn_box(
                tr("Minecraft is running"),
                tr("Close Minecraft first and wait for the game to exit before "
                   "switching profiles in this window.\n\nAnother profile can "
                   "play at the same time: start it from the Profiles page, or "
                   "open it in a second launcher window with \"New window\"."))
            return True
        if self.ui_state.get("busy"):
            self.warn_box(
                tr("Operation in progress"),
                tr("Wait for the current preparation task to finish before "
                   "switching profiles."))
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
            self.warn_box(tr("Operation in progress"),
                tr("Wait for the current preparation task to finish before "
                   "creating a profile."))
            return
        name, ok = OreInputDialog.getText(self, tr("New profile"),
            tr("Profile name (each profile has its own Xbox sign-in, worlds "
               "and settings):"),
            validate=self._profile_name_refusal)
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
                if self.question_box(tr("Profile created"),
                        tr("Profile “{name}” was created.\n\nMinecraft is "
                           "running, so this window cannot switch to it now. "
                           "Open the new profile in a new window?",
                           name=name)):
                    open_profile_window(profile_dir)
            else:
                self._switch_profile_target(profile_dir)
        except Exception as exc:
            self.error_box(tr("New profile"), str(exc))

    @staticmethod
    def _profile_name_refusal(text, renaming=None):
        """Why a profile cannot take the name typed, said under it in the
        dialog, which stays open; None for a name it takes. A refusal used
        to close the dialog behind its error box, and the name had to be
        typed again. An empty name closes it, as Cancel does."""
        if not text.strip():
            return None
        try:
            check_profile_name(text, renaming=renaming)
        except BolError as exc:
            return str(exc)
        return None

    def _prompt_create_profile_and_refresh(self):
        self._prompt_create_profile()
        if (self._profiles_page is not None
                and self.stack.currentWidget() is self._profiles_page):
            self.refresh_profiles()

    @staticmethod
    def _display_profile_name() -> str:
        name = current_profile_name()
        return tr("Default") if name == "Default" else name

    def _open_profile_manager(self):
        self.profile_popup.close()
        self.toggle_profiles()
        self.prof_label.setText(self._display_profile_name())

    # ------------------------------------------------------------ accounts
    def _refresh_account_row(self, phase):
        """Record where the online sign-in stands, then redraw both places
        that show it. Kept as the single entry point the auth callbacks and
        the sign-in flow already call."""
        self._acct_mode = {
            "in": "out", "auth": "cancel", "refused": "relink",
        }.get(phase, "in")
        if phase != "auth" or getattr(self, "_acct_starting", False):
            self._acct_confirm = False
        if getattr(self, "_acct_starting", False):
            # Past the downloads ahead of the window, one way or another.
            self._acct_starting = False
            self._acct_loading_text = ""
            self._end_sign_in_progress()
        self._refresh_accounts()

    def _online_state(self):
        """(dot colour, status line, button label, danger) for the unified
        Play online entry."""
        mode = getattr(self, "_acct_mode", "in")
        health = getattr(self, "_acct_health", "unknown")
        red = self.theme.red
        if mode == "loading":
            if getattr(self, "_acct_starting", False):
                # The downloads the sign-in needs before its window, on a
                # first sign-in: how far they are, and a way to stop them
                # (#481). "Loading…" sat there for minutes and ignored clicks.
                return (self.theme.gold,
                        getattr(self, "_acct_loading_text", "")
                        or tr("Starting sign-in…"),
                        tr("Cancel?") if self._acct_confirm else tr("Cancel"),
                        red if self._acct_confirm else None)
            return self.theme.gold, tr("Starting sign-in…"), tr("Loading…"), None
        if mode == "out":                      # signed in; the action is out
            if health == "checking":
                return (self.theme.gold,
                        tr("Verifying Xbox Live connection…"),
                        tr("Sign out?") if self._acct_confirm else tr("Sign out"),
                        red if self._acct_confirm else None)
            if health == "unreachable" and self._acct_outage:
                return self.theme.red, xbox_outage_text(), tr("Retry"), None
            if health == "unreachable":
                err_txt = getattr(self, "_acct_health_error", "")
                detail = (tr("Cannot reach Xbox Live: {error}").format(error=err_txt)
                          if err_txt else tr("Cannot reach Xbox Live — check network or proxy."))
                return (red, detail, tr("Retry"), None)
            gt = msa_gamertag()
            return (self.theme.green,
                    tr("Signed in as {gamertag}", gamertag=gt) if gt else tr("Signed in"),
                    tr("Sign out?") if self._acct_confirm else tr("Sign out"),
                    red if self._acct_confirm else None)
        if mode == "cancel":                   # a device code is on screen
            return (self.theme.gold, tr("Waiting for the sign-in to finish…"),
                    tr("Cancel?") if self._acct_confirm else tr("Cancel"),
                    red if self._acct_confirm else None)
        if mode == "relink":
            return (self.theme.gold,
                    tr("Microsoft refused the saved sign-in"),
                    tr("Sign in again"), None)
        return self.theme.sub, tr("Offline"), tr("Sign in"), None

    def _store_state(self):
        """Ownership / download status (3 states: Offline / Not owned / Signed in).

        Never displays a Sign out button here — unified sign-in & sign-out live
        on Play online above.
        """
        if self.ui_state.get("store_login_active"):
            return (self.theme.gold,
                    getattr(self, "_store_loading_text", "")
                    or tr("Verifying ownership in Microsoft Store…"),
                    tr("Cancel?") if self._store_confirm else tr("Cancel"),
                    self.theme.red if self._store_confirm else None)
        try:
            from . import xodus
            linked = xodus.signed_in()
            refused = xodus.session_refused()
        except Exception:
            linked = refused = False
        if refused:
            # Microsoft refused the session and the launcher signed it out
            # (#512): this row is where the sign-in that replaces it is, and
            # "Not owned" or "Offline" would hide that.
            return (self.theme.gold, tr("Microsoft refused the saved sign-in"),
                    tr("Sign in again"), None)
        if getattr(self, "_store_not_owned", False):
            # Whether or not Xbox Live is signed in: the refusal is the
            # download account's, and "not owned" says to use another one
            # here (#529). Signed out of Xbox Live, this row said "Owned".
            return (self.theme.gold, tr("Not owned on this account"),
                    tr("Use another account"), None)
        online_in = getattr(self, "_acct_mode", "in") == "out"
        if linked:
            if online_in and download_account_differs():
                # The game plays as the Xbox Live account above; this one
                # only downloads it and fetches its licence (#463).
                status = tr("Another Microsoft account · Ready to download")
            elif online_in:
                status = tr("Signed in · Ready to download")
            else:
                status = tr("Owned · Ready to download")
            return self.theme.green, status, None, None
        if online_in:
            return (self.theme.gold, tr("Not owned (Store not verified)"),
                    tr("Verify"), None)
        return self.theme.sub, tr("Offline"), None, None

    def _refresh_accounts(self):
        """Redraw the top-left account card and popup in 3 clear states:
        Offline / Not owned / Signed in."""
        if not _alive(self) or not _alive(self.acct_dot):
            return
        online_dot, online_status, online_action, online_danger = self._online_state()
        store_dot, store_status, store_action, store_danger = self._store_state()

        mode = getattr(self, "_acct_mode", "in")
        health = getattr(self, "_acct_health", "unknown")
        online_in = mode == "out"
        store_ok = store_dot == self.theme.green
        signing_in = (mode in ("loading", "cancel")
                      or bool(self.ui_state.get("store_login_active")))
        try:
            from . import xodus
            store_refused = (xodus.session_refused()
                             and not self.ui_state.get("store_login_active"))
        except Exception:
            store_refused = False

        if online_in and health == "unreachable":
            pill_dot = self.theme.red
            sub_text = (tr("Xbox outage") if self._acct_outage
                        else tr("Connection error"))
        elif online_in and health == "checking":
            pill_dot = self.theme.gold
            sub_text = tr("Verifying…")
        elif online_in and store_ok:
            pill_dot = self.theme.green
            sub_text = tr("Signed in")
        elif online_in and store_refused:
            # Not "Not owned": the account owns the game, and its download
            # sign-in is what to redo (#512).
            pill_dot = self.theme.gold
            sub_text = tr("Sign in again")
        elif online_in:
            pill_dot = self.theme.gold
            sub_text = tr("Not owned")
        elif mode == "relink":
            pill_dot = self.theme.gold
            sub_text = tr("Sign in again")
        elif signing_in:
            pill_dot = self.theme.gold
            sub_text = tr("Signing in…")
        else:
            pill_dot = self.theme.sub
            sub_text = tr("Offline")

        self.acct_dot.setStyleSheet(
            f"background:{pill_dot}; border:none; border-radius:0px;")
        self._sync_account_avatar(fetch=False)
        gt = msa_gamertag() if online_in else None
        self.acct_text.setText(
            gt or (tr("Signing in…") if signing_in else tr("Sign in")))
        if getattr(self, "acct_sub_label", None) is not None:
            self.acct_sub_label.setText(sub_text)
        # A frame drawing its labels: it had no name to be read by.
        self.acct_card.setAccessibleName(self.acct_text.text())
        self.acct_card.setAccessibleDescription(sub_text)

        menu = getattr(self, "accounts_menu", None)
        if _alive(menu):
            menu.online.show_state(online_dot, online_status, online_action,
                                    online_danger)
            menu.download.show_state(store_dot, store_status, store_action,
                                      store_danger)
            if menu.isVisible():
                menu.fit_height()
        self._sync_store_settings_row(store_ok)

    def _apply_xbl_avatar_path(self, path):
        avatar = getattr(self, "acct_avatar", None)
        if not _alive(self) or not _alive(avatar):
            return
        if getattr(self, "_acct_mode", "in") != "out" or not path:
            avatar.set_pixmap(None)
            return
        path = Path(path)
        try:
            mtime = path.stat().st_mtime
        except OSError:
            avatar.set_pixmap(None)
            return
        cache = getattr(self, "_xbl_avatar_cache", None)
        if cache is not None and cache[0] == str(path) and cache[1] == mtime:
            avatar.set_pixmap(cache[2])
            return
        pix = QPixmap(str(path))
        if pix.isNull():
            avatar.set_pixmap(None)
            return
        self._xbl_avatar_cache = (str(path), mtime, pix)
        avatar.set_pixmap(pix)

    def _sync_account_avatar(self, fetch: bool = False):
        """Show the Xbox Live Gamerpic when signed in, or Steve when signed out."""
        avatar = getattr(self, "acct_avatar", None)
        if not _alive(self) or not _alive(avatar):
            return
        if getattr(self, "_acct_mode", "in") != "out":
            self._xbl_avatar_fetched_xuid = None
            avatar.set_pixmap(None)
            return
        cached = cached_xbl_avatar()
        if cached is not None:
            self._apply_xbl_avatar_path(cached)
        else:
            avatar.set_pixmap(None)
        xuid = msa_xuid()
        if not xuid:
            return
        if fetch or (cached is None and getattr(self, "_network_started", False)):
            if not fetch and getattr(self, "_xbl_avatar_fetched_xuid", None) == xuid:
                return
            self._xbl_avatar_fetched_xuid = xuid
            w = Worker(fetch_xbl_avatar)
            w.done.connect(
                lambda p: _alive(self) and self._apply_xbl_avatar_path(p))
            self._start_worker("xbl-avatar", w)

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
            # The sign-in is already starting: a second click must never
            # start a second one. While it downloads what it needs, the
            # button cancels it instead (#481).
            if not getattr(self, "_acct_starting", False):
                return
            if self._acct_confirm:
                self.na.stop()
                self.ui_state.pop("play_after_signin", None)
                self._refresh_account_row("in" if msa_signed_in() else "out")
                self.set_status(tr("Microsoft sign-in cancelled."),
                                self.theme.gold)
            else:
                self._acct_confirm = True
                self._refresh_accounts()
            return
        if mode == "out":
            if getattr(self, "_acct_health", "unknown") == "unreachable":
                self._acct_confirm = False
                self._verify_xbox_session()
                return
            if self._acct_confirm:
                self.na.stop()
                self._acct_health = "unknown"
                self._acct_health_error = ""
                self._store_not_owned = False
                try:
                    msa_logout()
                except BolError as exc:
                    warn(str(exc))
                # Unified sign-out: also unlink the Store session synchronously
                # so a delayed worker never races and wipes a fresh sign-in.
                try:
                    from . import xodus
                    if xodus.signed_in():
                        xodus.logout()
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
            self._acct_starting = True
            self._acct_loading_text = ""
            self._acct_confirm = False
            self._refresh_accounts()
            threading.Thread(
                target=lambda: self.na.start(
                    self._auth_bridge.auth.emit,
                    self._auth_bridge.online.emit,
                    on_window=self._auth_bridge.window.emit,
                    on_failed=self._auth_bridge.failed.emit,
                    on_page=self._auth_bridge.page.emit,
                    on_progress=self._auth_bridge.progress.emit),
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
        if xodus.session_refused():
            # "Sign in again" after a session Microsoft refused (#512). The
            # launcher signed it out already; should that have failed, this
            # signs it out first, as a sign-in over it keeps the refused
            # device session (#367).
            self.accounts_menu.close()
            self._link_shared_store_account()
            return
        if getattr(self, "_store_not_owned", False):
            # Primary account does not own Minecraft: allow linking a separate
            # Microsoft Store account that owns the game while keeping the
            # primary Xbox Live account for playing.
            self.accounts_menu.close()
            self._link_shared_store_account()
            return
        if not xodus.signed_in():
            # A real sign-in, never a copy of the Xbox Live keyring: this is
            # also how a refused Store session is replaced (#367), and the
            # Xbox Live keyring carries the same device session. The first
            # Xbox Live sign-in already links the download (bol.auth).
            self.accounts_menu.close()
            self._link_store_account()
            return

    def _link_shared_store_account(self, then=None):
        """Link a separate Microsoft Store account that owns Minecraft without
        signing out the primary Xbox Live play account."""
        from . import xodus
        if not xodus.signed_in():
            self._link_store_account(then=then)
            return
        # xodus-cli logout loads WebKit and has no timeout: never on the UI
        # thread, the same as _unlink_store_account.
        w = Worker(xodus.logout)
        w.done.connect(lambda _r: _alive(self)
                       and self._link_store_account(then=then))
        w.failed.connect(lambda _e: _alive(self)
                         and self._link_store_account(then=then))
        self._start_worker("store-account", w)

    def _unlink_store_account(self):
        from . import xodus
        w = Worker(xodus.logout)
        w.done.connect(lambda _r: _alive(self) and self._refresh_store_row())
        w.failed.connect(lambda e: _alive(self) and self.error_box(
            tr("Microsoft Store account"), e))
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
        self.set_status(
            tr("Finish the Microsoft sign-in in the window that opens…"))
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
            if getattr(self, "_store_loading_text", ""):
                self._store_loading_text = ""
                self._end_sign_in_progress()
            self._back_from_sign_in()
            self.end_progress()
            self._refresh_store_row()
            return True

        def finished(_result):
            if not settled():
                return
            self._store_not_owned = False
            self._refresh_accounts()
            self.set_status(tr("Microsoft account linked."),
                            self.theme.green)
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
                self.set_status(tr("Microsoft sign-in cancelled."),
                                self.theme.gold)
                return
            self.set_status(tr("Microsoft account not linked."),
                            self.theme.red)
            self.error_box(tr("Microsoft account"), message[:2000])

        page = self._auth_bridge.page.emit
        self._store_loading_text = ""
        w = Worker(xodus.login, on_page=page,
                   on_status=self._auth_bridge.store_progress.emit)
        w.done.connect(finished)
        w.failed.connect(failed)
        if not self._start_worker("store-account", w):
            self.ui_state["store_login_active"] = False
            self.end_progress()

    def _store_login_already_open(self):
        """Say where the sign-in that is already running went."""
        box = self._box(QMessageBox.Warning, tr("Sign-in already open"),
                        tr("A Microsoft sign-in window is already open for "
                           "the Minecraft download.\n\nFinish it, or close "
                           "it — if it is stuck on a page that never stops "
                           "loading, cancel it here and start it again."))
        cancel = box.addButton(tr("Cancel the sign-in"),
                               QMessageBox.DestructiveRole)
        box.addButton(tr("Keep waiting"), QMessageBox.RejectRole)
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
            tr("Still waiting for the Microsoft sign-in. If its window is "
               "stuck loading, cancel it from the account menu and try "
               "again."),
            self.theme.gold)

    def _cancel_store_login(self):
        """Close the sign-in window from the launcher.

        xodus.cancel_login() signals the whole webview process group and
        waits for it, so it runs off the UI thread; the login worker's own
        failed() reports the cancellation once the process is gone.
        """
        from . import xodus
        self.set_status(tr("Closing the Microsoft sign-in window…"),
                        self.theme.gold)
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
        self.set_status(tr("Microsoft sign-in cancelled."), self.theme.gold)

    def _offer_store_account_link(self, reason="", title=None):
        """Offer the download's sign-in where it is actually missed.

        A choice that is really an action reads far better under its own name
        than under "Yes", which makes the player re-read the question to work
        out what "Yes" is about to do. Returns True only when they asked to
        sign in now.
        """
        box = self._box(QMessageBox.Question,
                        title or tr("Sign in to download Minecraft"),
                        (f"{reason}\n\n" if reason else "")
                        + store_link_explainer())
        no = box.addButton(tr("Not now"), QMessageBox.RejectRole)
        yes = box.addButton(tr("Sign in"), QMessageBox.AcceptRole)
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
                tr("You are signed in for playing online. Minecraft itself "
                   "is downloaded with a second, separate sign-in."),
                title=tr("One more sign-in")):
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
            box = self._box(QMessageBox.Warning,
                            tr("Sign in again to play online"),
                            update_signed_out_explainer())
        else:
            box = self._box(QMessageBox.Warning,
                            tr("Not signed in for online play"),
                            offline_play_explainer())
        again = QCheckBox(tr("Don't warn me again"))
        box.setCheckBox(again)
        # RejectRole so Escape lands here too: dismissing the warning leaves
        # the launcher doing what it did before the warning existed.
        box.addButton(tr("Play offline"), QMessageBox.RejectRole)
        sign = box.addButton(tr("Sign in"), QMessageBox.AcceptRole)
        box.setDefaultButton(sign)
        box.exec()
        if again.isChecked():
            self._save_setting("warn_offline_play", False)
        # Anything other than the explicit "Sign in" -- including a dismissal
        # with no button at all -- leaves PLAY doing what it has always done.
        return "signin" if box.clickedButton() is sign else "play"

    def _offer_sign_in_again(self):
        """PLAY with a saved sign-in Microsoft refused: sign in again, or
        play offline. Returns "signin" or "play"."""
        box = self._box(QMessageBox.Warning,
                        tr("Microsoft refused the saved sign-in"),
                        refused_sign_in_explainer())
        box.addButton(tr("Play offline"), QMessageBox.RejectRole)
        again = box.addButton(tr("Sign in again"), QMessageBox.AcceptRole)
        box.setDefaultButton(again)
        box.exec()
        return "signin" if box.clickedButton() is again else "play"

    def _offer_unreachable_xbox_action(self) -> str:
        """Warn before launching when startup/retry Xbox Live verification failed."""
        reason = getattr(self, "_acct_health_error", "").strip()
        detail = (
            tr("Could not connect to Microsoft / Xbox Live:\n{error}\n\n"
               "If you launch now, online servers and Realms may not connect. "
               "Check your network or proxy rules for login.live.com and xboxlive.com.").format(
                error=reason)
            if reason else
            tr("Could not connect to Microsoft / Xbox Live.\n\n"
               "If you launch now, online servers and Realms may not connect. "
               "Check your network or proxy rules for login.live.com and xboxlive.com.")
        )
        title = tr("Cannot reach Xbox Live")
        if self._acct_outage:
            title = tr("Xbox Live is down")
            detail = xbox_outage_text() + "\n\n" + tr(
                "If you launch now, online servers and Realms may not "
                "connect until Microsoft has fixed it.")
        box = self._box(QMessageBox.Warning, title, detail)
        box.addButton(tr("Cancel"), QMessageBox.RejectRole)
        offline_btn = box.addButton(tr("Play offline"), QMessageBox.ActionRole)
        retry_btn = box.addButton(tr("Retry"), QMessageBox.AcceptRole)
        box.setDefaultButton(retry_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is retry_btn:
            return "retry"
        if clicked is offline_btn:
            return "play"
        return "cancel"

    def _online_sign_in_settled(self):
        """Whether PLAY may go ahead now.

        False means the warning sent the player to the sign-in instead, and
        PLAY resumes on its own once that finishes.
        """
        if msa_signed_in():
            if getattr(self, "_acct_mode", "in") == "relink":
                # Its card says "Sign in again" either way; the question at
                # PLAY is the offline warning, which a player can turn off.
                if (not self.settings.get("warn_offline_play", True)
                        or self._offer_sign_in_again() == "play"):
                    return True
                self.ui_state["play_after_signin"] = True
                if _alive(getattr(self, "accounts_menu", None)):
                    self.accounts_menu.close()
                # In this mode the click retires the refused sign-in first.
                self.acct_click()
                return False
            if getattr(self, "_acct_health", "unknown") == "unreachable":
                choice = self._offer_unreachable_xbox_action()
                if choice == "play":
                    return True
                if choice == "retry":
                    self.ui_state["play_after_signin"] = True
                    self._verify_xbox_session()
                return False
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

    def _show_sign_in_progress(self, text):
        """Put a sign-in's download line on the status line (#481).

        The accounts menu is closed when PLAY is what asked for the sign-in,
        so the status line is the one place it is seen. What the line said
        before is kept, and given back by _end_sign_in_progress().
        """
        if getattr(self, "_status_before_sign_in", None) is None:
            self._status_before_sign_in = (self.status_label.text(),
                                           self.status_label.styleSheet())
        self._sign_in_status_text = text
        self.set_status(text, self.theme.gold)

    def _end_sign_in_progress(self):
        """Give the status line back, unless something else wrote on it since."""
        before = getattr(self, "_status_before_sign_in", None)
        shown = getattr(self, "_sign_in_status_text", None)
        self._status_before_sign_in = None
        self._sign_in_status_text = None
        if before is not None and self.status_label.text() == shown:
            self.status_label.setText(before[0])
            self.status_label.setStyleSheet(before[1])

    def _on_auth_progress(self, text):
        # Reached via AuthBridge.progress: the Xbox Live sign-in's downloads.
        if not _alive(self) or getattr(self, "_acct_mode", "in") != "loading" \
                or not getattr(self, "_acct_starting", False):
            return
        self._acct_loading_text = text
        self._show_sign_in_progress(text)
        self._refresh_accounts()

    def _on_store_progress(self, text):
        # Reached via AuthBridge.store_progress: the download sign-in's, and
        # "" once its window is starting.
        if not _alive(self) or not self.ui_state.get("store_login_active"):
            return
        self._store_loading_text = text
        if text:
            self._show_sign_in_progress(text)
        else:
            self._end_sign_in_progress()
        self._refresh_store_row()

    def _on_auth_window(self):
        # Reached via AuthBridge.window: the sign-in window is up, and the
        # button offers to cancel it while it is.
        if not _alive(self):
            return
        self._refresh_account_row("auth")

    def _step_aside_for_sign_in(self):
        """Get out of the way of a sign-in window that opened behind us (#413).

        The sign-in is another program's window, and a compositor that
        prevents focus stealing (KWin, Mutter) keeps it under the window that
        was clicked last -- this one -- where players took it for a sign-in
        that never opened. A Wayland window can only be handed the focus with
        an activation token, which PySide cannot ask for, so the launcher
        minimizes itself instead, and comes back when the sign-in is over.
        Only when it is the active window: then the sign-in was not given
        the focus. A single-window session shows one window anyway.
        """
        # The saved state may be Qt.WindowNoState, which is falsy.
        if not _alive(self) or "signin_stepped_aside" in self.ui_state:
            return
        if (not self.isActiveWindow() or self.isMinimized()
                or single_window_session()):
            return
        self.ui_state["signin_stepped_aside"] = self.windowState()
        self.showMinimized()

    def _back_from_sign_in(self):
        """Undo :meth:`_step_aside_for_sign_in` once the sign-in is over."""
        state = self.ui_state.pop("signin_stepped_aside", None)
        if state is None or not _alive(self):
            return
        self.setWindowState(state & ~Qt.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def _on_auth_failed(self, message: str = ""):
        # Reached via AuthBridge.failed: the window was closed or Microsoft
        # refused. Without this the button stayed on "Loading…", which
        # ignores clicks, until the launcher was restarted.
        if not _alive(self):
            return
        self._back_from_sign_in()
        self.ui_state.pop("play_after_signin", None)
        self._refresh_account_row("in" if msa_signed_in() else "out")
        self.set_status(tr("Microsoft sign-in failed."), self.theme.red)
        detail = (message or "").strip() or tr(
            "Microsoft sign-in did not complete. Check your internet "
            "connection or proxy settings and try again.")
        self.error_box(tr("Microsoft sign-in failed"), detail[:2000])

    def _on_online(self):
        # Reached via AuthBridge.online, already queued onto the UI thread.
        if not _alive(self):
            return
        self._back_from_sign_in()
        # Read before closing the dialog below: closing it runs the same
        # teardown a cancel does, which withdraws a pending PLAY.
        resume = bool(self.ui_state.pop("play_after_signin", False))
        self._store_not_owned = False
        self._refresh_account_row("in")
        self._sync_account_avatar(fetch=True)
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
        self._acct_health = "ok"
        self._acct_health_error = ""
        resume = bool(self.ui_state.pop("play_after_signin", False))
        self._store_not_owned = False
        self._refresh_account_row("in")
        self._sync_account_avatar(fetch=True)
        if resume:
            self.do_play()

    def _on_refused(self):
        """Show that a present token is not necessarily a usable sign-in."""
        if not _alive(self):
            return
        self._acct_health = "unknown"
        self._acct_health_error = ""
        self.ui_state.pop("play_after_signin", None)
        self._refresh_account_row("refused")

    def _on_xbox_outage(self):
        """The same failure, which Microsoft says is on its side."""
        self._on_auth_unreachable(outage=True)

    def _on_auth_unreachable(self, reason: str = "", outage: bool = False):
        """Surface Xbox Live / Microsoft connectivity failure instead of
        leaving a misleading green 'Signed in' indicator."""
        if not _alive(self):
            return
        self._acct_health = "unreachable"
        self._acct_health_error = (reason or "").strip()
        self._acct_outage = outage
        resume = bool(self.ui_state.pop("play_after_signin", False))
        self._refresh_accounts()
        if resume and outage:
            self.error_box(tr("Xbox Live is down"), xbox_outage_text())
        elif resume:
            msg = (
                tr("Still unable to connect to Microsoft / Xbox Live:\n{error}").format(
                    error=self._acct_health_error)
                if self._acct_health_error else
                tr("Still unable to connect to Microsoft / Xbox Live. "
                   "Check your internet connection or proxy settings.")
            )
            self.error_box(tr("Cannot reach Xbox Live"), msg[:2000])

    def _verify_xbox_session(self):
        """Proactively verify the saved Xbox Live session off the UI thread."""
        if not _alive(self) or not msa_signed_in():
            return
        if getattr(self, "_warm_preauth_running", False):
            return
        self._acct_health = "checking"
        self._acct_health_error = ""
        self._refresh_accounts()
        self._warm_xbox_preauth()

    def _warm_xbox_preauth(self):
        """Mint/verify the Xbox token chain now rather than waiting until PLAY.

        launch.py calls xbl_preauth again on its own, so nothing breaks
        without this -- but running it at startup and after sign-in lets the
        launcher immediately detect unreachable Microsoft/Xbox services and
        turn the top-left indicator red instead of leaving a stale green badge
        until the game finishes booting.
        """
        if getattr(self, "_warm_preauth_running", False):
            return
        self._warm_preauth_running = True

        def work():
            from . import xboxstatus
            from .auth import (
                account_epoch_is_current,
                msa_app_id,
                msa_refresh_result,
                msa_save_for_account_epoch,
                msa_session_snapshot,
                xbl_preauth,
                xbl_preauth_diagnostic,
            )
            epoch = None

            def failed(reason, outage):
                # Asked again: the status page may have taken seconds, and
                # the account may be another one by now.
                if epoch is not None and not account_epoch_is_current(epoch):
                    return
                if outage:
                    self._auth_bridge.outage.emit()
                else:
                    self._auth_bridge.unreachable.emit(reason)

            try:
                token, epoch = msa_session_snapshot()
                if not token:
                    return
                app_id = msa_app_id(self.settings.get("game_dir"))
                fresh, error = msa_refresh_result(
                    token.get("refresh_token"), client_id=app_id)
                if not fresh:
                    # Said in the log as well as on the account card: the
                    # card is gone by the time a report is written, and a
                    # report without it could not tell why (#506).
                    if (error == "invalid_grant"
                            and account_epoch_is_current(epoch)):
                        warn("Xbox Live check: Microsoft no longer accepts "
                             "the sign-in saved on this computer; click "
                             "'Sign in again' to make a new one.")
                        self._auth_bridge.refused.emit()
                    elif account_epoch_is_current(epoch):
                        warn("Xbox Live check: the saved sign-in could not "
                             f"be refreshed ({error or 'no answer'}).")
                        failed(str(error or ""),
                               error != "missing_xodus_cli"
                               and xboxstatus.outage_message())
                    return
                saved = {"refresh_token": fresh["refresh_token"],
                         "obtained": int(time.time())}
                if fresh.get("device_rps"):
                    saved["device_rps"] = fresh["device_rps"]
                if not msa_save_for_account_epoch(saved, epoch):
                    return
                if xbl_preauth(fresh.get("access_token"), epoch,
                               device_rps=fresh.get("device_rps"),
                               client_id=app_id):
                    self._auth_bridge.refreshed.emit()
                elif account_epoch_is_current(epoch):
                    diag = xbl_preauth_diagnostic() or {}
                    failed(str(diag.get("message") or ""),
                           diag.get("category") == "outage")
            except Exception as exc:
                if epoch is None or account_epoch_is_current(epoch):
                    # Extract concise root cause (avoid dumping huge Rust trace)
                    raw = str(exc).strip()
                    if "tls handshake eof" in raw.lower():
                        raw = "TLS handshake EOF (login.live.com)"
                    warn(f"Xbox Live check failed: {raw[:240] or type(exc).__name__}")
                    failed(raw[:240], xboxstatus.outage_message())
            finally:
                self._warm_preauth_running = False

        threading.Thread(target=work, daemon=True).start()

    def _code_dialog(self, url, code):
        full_url = f"https://login.live.com/oauth20_remoteconnect.srf?otc={code}"
        dlg = QDialog(self)
        dlg.setObjectName("Root")
        dlg.setMinimumWidth(420)
        self._auth_dialog = dlg

        _frame, _tb, outer = wrap_ore_dialog(
            dlg, tr("Sign in to Microsoft"), self.theme
        )

        def on_close():
            self.na.stop()
            self.ui_state.pop("play_after_signin", None)
            self._refresh_account_row("in" if msa_signed_in() else "out")
            dlg.close()
        dlg.finished.connect(lambda _r: on_close())

        head = QLabel(tr("Sign in with Microsoft"))
        head.setObjectName("Title")
        outer.addWidget(head)
        sub = QLabel(tr("Use the account that owns Minecraft."))
        sub.setObjectName("Sub")
        sub.setWordWrap(True)
        outer.addWidget(sub)

        card = QFrame(); card.setObjectName("Card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(18, 18, 18, 18)
        cv.setSpacing(12)

        step1 = QLabel(tr("1. Open the sign-in page"))
        step1.setStyleSheet("font-weight:700;")
        cv.addWidget(step1)
        # This dialog covers the window, so it says itself when no browser
        # opens, with the link to copy into one.
        unopened = QLabel("")
        unopened.setWordWrap(True)
        unopened.setTextFormat(Qt.PlainText)
        unopened.setTextInteractionFlags(Qt.TextSelectableByMouse)
        unopened.setStyleSheet(f"color:{self.theme.gold};")
        unopened.hide()
        self._signin_unopened = unopened

        open_signin = btn(tr("Open Microsoft sign-in") + " \u2197",
                          lambda: opener.open_target(full_url, say=say),
                          kind="primary", h=42)

        def say(text):
            unopened.setText(text)
            unopened.show()
            # A wrapped label is given the height of its size hint, worked
            # out for another width, and the link at the end was cut off: it
            # gets the height it needs at the button's width, and the dialog,
            # sized before this line was there, grows to fit.
            unopened.setMinimumHeight(
                unopened.heightForWidth(open_signin.width()))
            dlg.adjustSize()
        cv.addWidget(open_signin)
        cv.addWidget(unopened)

        step2 = QLabel(tr("2. Enter this code"))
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

        self._copy_btn = btn(tr("Copy code"),
                             lambda: self._copy_signin_code(code),
                             kind="ghost", h=32)
        cv.addWidget(self._copy_btn)

        outer.addWidget(card)

        waiting = QLabel(
            tr("Waiting for you to finish signing in in your browser…"))
        waiting.setObjectName("Muted")
        waiting.setWordWrap(True)
        outer.addWidget(waiting)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_row.addWidget(btn(tr("Cancel"), dlg.close, kind="ghost",
                                w=90, h=32))
        outer.addLayout(close_row)

        dlg.resize(420, 420)
        dlg.show()

    def _copy_signin_code(self, code):
        QApplication.clipboard().setText(code)
        if getattr(self, "_copy_btn", None):
            self._copy_btn.setText(tr("Copied") + " \u2713")
            QTimer.singleShot(1500, lambda: _alive(self._copy_btn)
                              and self._copy_btn.setText(tr("Copy code")))

    # ------------------------------------------------------------ play / kill
    def do_play(self, *, editor=False, hidden=False):
        if self.ui_state["busy"]:
            return
        if self._play_through_steam():
            return
        if self._checked_edition_id() == javaedition.ID:
            # Nothing below is for it: no build, no Microsoft account of this
            # launcher's, no Wine.
            self._start_play(JavaWorker())
            return
        ver = self.selected_version()
        if ver is None:
            edition_id = self._checked_edition_id()
            why = _VERSION_LIST_ERRORS.get(edition_id)
            if why and not any(self._edition_matches(v, edition_id) for v in
                               self.ui_state.get("versions") or []):
                # Clicking the version beside PLAY reads the list again; the
                # picker it opens has no ↻ to click.
                self.warn_box(
                    tr("No Minecraft builds to install"),
                    tr("The list of builds could not be read, so there is "
                       "nothing to install yet:\n\n{why}\n\nCheck the "
                       "internet connection, then click the version beside "
                       "PLAY to read the list again.", why=why))
                return
            self.warn_box(tr("No version selected"),
                          tr("Pick a Minecraft version first."))
            return
        installing = self._installations_page
        if installing is not None and getattr(installing, "_installing", False):
            # The download holds this profile's files until it is done, so
            # the launch could only fail -- and used to fail saying "other
            # games" were running (#412).
            self.warn_box(
                tr("Installation in progress"),
                tr("A Minecraft build is being installed on the "
                   "Installations page. Wait for it to finish, or cancel it, "
                   "then click PLAY."))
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
        edition = ver.get("edition") or {}
        xbox_live = edition.get("xbox_live", True)
        if is_bedrock(edition) and not xbl_sign_in_enabled(self.settings):
            # Turned off in Settings ▸ Accounts (#531): playing offline is
            # what was asked for, so PLAY neither warns about it nor waits
            # on an Xbox Live check the game will not use.
            xbox_live = False
        if xbox_live and not self._online_sign_in_settled():
            return
        if not self._preview_data_settled(ver):
            return
        self._launched_edition = (ver.get("edition") or {})
        self._start_play(LaunchWorker(ver, editor=editor, hidden=hidden))

    def _start_play(self, w):
        """Hand PLAY over to ``w``, a LaunchWorker, and listen to it."""
        self._set_busy(True)
        self.set_status(tr("Preparing…"))
        self._show_bar_busy()
        # Kept beside _workers, which a window that closes lets go of: opened
        # again, it still has this session's KILL button.
        self._java_worker = w if isinstance(w, JavaWorker) else None
        if self._java_worker is not None:
            w.opened.connect(self._java_opened)
        w.progress.connect(self.set_progress)
        w.named_progress.connect(self.set_named_progress)
        w.done.connect(self._play_finished)
        w.failed.connect(self._play_failed)
        w.fixable_failure.connect(self._play_failed_fixable)
        w.needs_store_signin.connect(self._store_signin_needed)
        w.not_owned.connect(self._play_not_owned)
        w.close_window.connect(self._close_for_game)
        w.step_aside.connect(self._step_aside_for_game)
        w.come_back.connect(self._come_back_from_game)
        w.session_notice.connect(self._show_session_notice)
        w.cancelled.connect(self._play_cancelled)
        w.already_running.connect(self._play_already_running)
        self.ui_state["launch_active"] = True
        if not self._start_worker("play", w):
            # The previous launch thread is still on its way out. Leaving the
            # window busy would leave PLAY a KILL button with nothing to kill.
            self.ui_state["launch_active"] = False
            self.end_progress()
            self._set_busy(False)

    def _java_open(self) -> bool:
        """Whether this window follows a Java Edition that is open."""
        worker = getattr(self, "_java_worker", None)
        return worker is not None and worker.is_open()

    def _java_opened(self):
        self.end_progress()
        self.set_status(tr("Mojang's launcher is open."), self.theme.green)

    def _play_through_steam(self) -> bool:
        """PLAY for a game Steam starts (#467): no build, no sign-in, no
        download, nothing to watch. True when the game was one."""
        eid = self._checked_edition_id()
        if not steamlaunch.enabled(self.settings, eid):
            return False
        from . import xodus  # noqa: PLC0415
        game = (xodus.edition(eid) or {}).get("name") or eid
        try:
            uri = steamlaunch.open_game(eid)
        except steamlaunch.SteamMissing:
            self.warn_box(
                tr("Steam is not available"),
                tr("Steam is not installed, or nothing on this computer "
                   "opens steam:// links. Install Steam, or pick "
                   "“Microsoft Store” in the list beside PLAY to play the "
                   "Microsoft Store copy."))
            return True
        except BolError as exc:
            self.warn_box(tr("Steam is not available"), str(exc))
            return True
        log.ok(f"{game}: handed to Steam ({uri})")
        self.set_status(tr("Steam was asked to start {game}.").format(
            game=game))
        return True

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
            QMessageBox.Question, tr("Bring your worlds to Preview?"),
            tr("Minecraft Preview keeps its own worlds, settings and "
               "servers, apart from Minecraft's, and has none yet.\n\n"
               "Copy yours into it? Minecraft keeps the originals: a world "
               "Preview opens is upgraded to a version Minecraft does not "
               "have yet, so the two never share one."))
        copy = box.addButton(tr("Copy my worlds"), QMessageBox.AcceptRole)
        empty = box.addButton(tr("Start Preview empty"),
                              QMessageBox.DestructiveRole)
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
        self.set_status(tr("Minecraft closed."))
        self.end_progress()
        self._set_busy(False)
        self._show_refused_sign_in()
        self._offer_pending_restart()

    def _play_already_running(self, message):
        """PLAY found this profile's game running and brought it forward."""
        self.ui_state["launch_active"] = False
        self.ui_state.pop("store_signin_offered", None)
        self.end_progress()
        self._set_busy(False)
        self.set_status(message)
        self._offer_pending_restart()

    def come_forward(self, start=""):
        """The launcher was opened again for this profile, and asks for this
        window instead of opening one more (bol.launcherwindow).

        A window closed when the game started -- "Close the launcher when
        Minecraft starts" -- comes back too: this process is still the one
        watching the game, with its KILL button (#453).
        """
        if self.ui_state.get("window_gone"):
            self.ui_state["window_gone"] = False
            self._force_close = False
        self.ui_state["stepped_aside"] = False
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if start:
            from .gui_shortcuts import start_in_window  # noqa: PLC0415
            start_in_window(self, start)

    def _play_failed_fixable(self, message):
        """A failure the player resolves from the message itself."""
        self._play_failed(message, report=False)

    def _play_not_owned(self, message):
        """Primary Microsoft account does not own Minecraft: allow linking a
        separate Microsoft Store account that owns it while keeping the primary
        Xbox Live account for playing."""
        self.ui_state["launch_active"] = False
        self.ui_state.pop("store_signin_offered", None)
        log._LOG_SINK(f"xx {message}")
        if self.ui_state.get("window_gone"):
            desktop_notify(message[:400], tr("Minecraft not owned on this account"))
            QApplication.instance().quit()
            return
        edition = getattr(self, "_launched_edition", None) or {}
        game = edition.get("name") or "Minecraft"
        self._mark_not_owned(edition.get("id") or self._checked_edition_id())
        self.end_progress()
        self._set_busy(False)
        self._refresh_accounts()
        self._not_owned_status = tr("{game} is not owned on this account.").format(game=game)
        self.set_status(self._not_owned_status, self.theme.gold)

        # The game plays as the Xbox Live account whatever the download is
        # linked to. While both are the same account, "use another account"
        # has two meanings, and the one it used to take -- another account
        # for the download alone -- left the player in game as the account
        # that owns nothing, without the Realms and friends of the one that
        # does (#463). Name who is playing and ask which is meant.
        xbox_in = msa_signed_in()
        gamertag = msa_gamertag() if xbox_in else None
        switch_offered = bool(gamertag) and download_account_differs() is False
        if switch_offered:
            text = tr("You are signed in to Xbox Live as {gamertag}, and this "
                      "Microsoft account does not own {game}.\n\n"
                      "• Switch account: sign in with the account that "
                      "owns {game}. You then play as that account, with its "
                      "gamertag, Realms and friends.\n"
                      "• Download only: keep playing as {gamertag}, and "
                      "use the account that owns {game} only to download and "
                      "verify the game.", game=game, gamertag=gamertag)
        else:
            text = self._download_only_text(game, xbox_in)
        text += "\n\n" + self._not_owned_why(edition, game)
        box = self._box(
            QMessageBox.Warning,
            tr("{game} not owned on this account").format(game=game),
            text,
        )
        box.addButton(tr("Close"), QMessageBox.RejectRole)
        switch_btn = None
        if switch_offered:
            other_btn = box.addButton(tr("Download only"),
                                      QMessageBox.ActionRole)
            switch_btn = box.addButton(tr("Switch account"),
                                       QMessageBox.AcceptRole)
            box.setDefaultButton(switch_btn)
        else:
            other_btn = box.addButton(tr("Use another account"),
                                      QMessageBox.AcceptRole)
            box.setDefaultButton(other_btn)
        box.exec()
        clicked = box.clickedButton()
        if switch_btn is not None and clicked is switch_btn:
            self._switch_play_account()
        elif clicked is other_btn:
            self._link_shared_store_account(then=self.do_play)
        else:
            self._offer_pending_restart()

    @staticmethod
    def _download_only_text(game, xbox_signed_in):
        if not xbox_signed_in:
            # No Xbox Live account to keep playing with: the text below
            # promised one to a player signed out of Xbox Live (#529).
            return tr("Your current Microsoft account does not own {game}.\n\n"
                      "Sign in under Download Minecraft with the Microsoft "
                      "account that owns {game} to download and verify the "
                      "game.").format(game=game)
        return tr("Your current Microsoft account does not own {game}.\n\n"
                  "You can keep playing with your current Xbox Live account and sign in "
                  "with another Microsoft account that owns {game} to download and "
                  "verify the game.").format(game=game)

    @staticmethod
    def _not_owned_why(edition, game):
        """What a "not owned" dialog says after who owns what."""
        if edition.get("title") in ("dungeons", "dungeons2", "legends"):
            # A Minecraft owner who landed on another title by mistake read
            # "not owned" as a refusal of their Minecraft (#429).
            return tr(
                "{game} is a game of its own: owning Minecraft does not "
                "include it. To play Minecraft, choose Minecraft in the list "
                "of games, then click PLAY.").format(game=game)
        # A copy for a console, a phone or Java reads as owning Minecraft,
        # and the dialog only said "not owned" to the player who has one;
        # the reasons were in the log alone (#529).
        from .xodus import not_owned_reasons  # noqa: PLC0415
        return not_owned_reasons()

    def _offer_another_download_account(self, edition, then=None):
        """The Installations page's "not owned": PLAY's dialog, for the
        download alone (#529).

        The page used to offer a "Sign in" over the account Microsoft had
        just refused, which signed nothing out; its message sent the player
        to a sign-out the account menu does not have. This is the download's
        "Use another account", which signs that account out first, and
        ``then`` is the installation it was for.
        """
        if isinstance(edition, str):
            # The page's entries may name their edition by its id.
            from .xodus import edition as edition_entry  # noqa: PLC0415
            edition = edition_entry(edition) or {"id": edition}
        edition = edition or {}
        game = edition.get("name") or "Minecraft"
        self._mark_not_owned(edition.get("id"))
        self._refresh_accounts()
        text = (self._download_only_text(game, msa_signed_in()) + "\n\n"
                + self._not_owned_why(edition, game))
        box = self._box(
            QMessageBox.Warning,
            tr("{game} not owned on this account").format(game=game),
            text,
        )
        box.addButton(tr("Close"), QMessageBox.RejectRole)
        other_btn = box.addButton(tr("Use another account"),
                                  QMessageBox.AcceptRole)
        box.setDefaultButton(other_btn)
        box.exec()
        if box.clickedButton() is other_btn:
            self._link_shared_store_account(then=then)

    def _switch_play_account(self):
        """Sign out of Xbox Live and the download, then sign in again.

        The first sign-in links both (bol.auth), so whichever account the
        player picks next is the one the game plays as and the one that
        downloads it. PLAY resumes once that sign-in is through, as it does
        for any sign-in PLAY asked for. Both sign-outs run xodus-cli, which
        loads WebKit, so they stay off the UI thread.
        """
        if self.ui_state.get("store_login_active"):
            self._store_login_already_open()
            return
        self.na.stop()
        self._acct_health = "unknown"
        self._acct_health_error = ""
        self._acct_confirm = False
        self._store_not_owned = False
        self._acct_mode = "loading"
        self._acct_starting = False
        self._refresh_accounts()

        def sign_out():
            from . import xodus
            msa_logout()
            if xodus.signed_in():
                xodus.logout()

        def signed_out(_result):
            if not _alive(self):
                return
            self._refresh_account_row("out")
            self.ui_state["play_after_signin"] = True
            self.acct_click()

        def failed(message):
            if not _alive(self):
                return
            self._refresh_account_row("in" if msa_signed_in() else "out")
            self.error_box(tr("Microsoft sign-in failed"), message[:2000])

        w = Worker(sign_out)
        w.done.connect(signed_out)
        w.failed.connect(failed)
        if not self._start_worker("store-account", w):
            self._refresh_account_row("in" if msa_signed_in() else "out")

    _KILL_RETRY_MS = 10_000
    # How many processes kill_wine() stopped, from the thread it ran on.
    _kill_done = Signal(object)

    def _set_kill_stopping(self, on: bool):
        self._kill_stopping = bool(on)
        btn_play = getattr(self, "play_btn", None)
        if not _alive(btn_play):
            return
        if on:
            btn_play.setText(tr("STOPPING…"))
            btn_play.set_sunk(True)
            # Clear focus before disabling so Qt does not advance Tab focus
            # onto prof_card and trigger its keyboard focus outline.
            self._kill_had_focus = btn_play.hasFocus()
            if self._kill_had_focus:
                btn_play.clearFocus()
            btn_play.setEnabled(False)
            self._kill_retry_timer.start(self._KILL_RETRY_MS)
        else:
            self._kill_button_back()
            if self.ui_state.get("busy"):
                btn_play.setText(tr("KILL"))
            btn_play.update()

    def _kill_button_back(self):
        """Out of STOPPING…: the button can be pressed again, and has the
        focus it gave up for it unless the player has gone elsewhere since."""
        self._kill_retry_timer.stop()
        self._kill_stopping = False
        self.play_btn.set_sunk(False)
        self.play_btn.setEnabled(True)
        if self._kill_had_focus and self.focusWidget() is None:
            self.play_btn.setFocus(Qt.OtherFocusReason)
        self._kill_had_focus = False

    def _on_kill_retry_timeout(self):
        if not _alive(self) or not self.ui_state.get("busy"):
            return
        self._set_kill_stopping(False)

    def _kill_wine(self):
        """kill_wine() off the window's thread: it waits for Wine to end."""
        try:
            stopped = kill_wine()
        except Exception as exc:
            warn(f"Could not stop Minecraft: {exc}")
            stopped = 0
        try:
            self._kill_done.emit(stopped)
        except RuntimeError:
            pass            # the window closed meanwhile

    def _on_kill_done(self, stopped):
        # Nothing was running yet, so nothing will report its end: without
        # this the button said STOPPING… for ten seconds and stopped nothing.
        if stopped == 0 and self._kill_stopping and self.ui_state.get("busy"):
            self._set_kill_stopping(False)

    def _kill_clicked(self):
        """KILL: stop the download PLAY is still on, or else the game (#202)."""
        if self._kill_stopping:
            return
        self._set_kill_stopping(True)
        if self._java_open():
            self._java_worker.cancel()
            self.set_status(tr("Closing Java Edition…"), self.theme.gold)
            return
        worker = self._workers.get("play")
        if isinstance(worker, LaunchWorker) and worker.isRunning() \
                and worker.cancel():
            self.set_status(tr("Stopping the download…"), self.theme.gold)
            return
        threading.Thread(target=self._kill_wine, daemon=True).start()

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
            desktop_notify(message[:400], tr("Minecraft could not start"))
            QApplication.instance().quit()
            return
        self.set_status(tr("Minecraft could not start."), self.theme.red)
        self.end_progress()
        self._set_busy(False)
        # PLAY resumes by itself after an acknowledgement, once: should that
        # attempt be refused again, the refusal is shown as it is.
        resumed = self.ui_state.pop("gpu_ack_resumed", False)
        try:
            ack = gpu_crash_acknowledgement_status()
        except Exception:
            ack = None
        if getattr(self, "_java_worker", None) is not None:
            ack = None      # about Wine's graphics, which it does not use
        if ack and ack.can_acknowledge and not resumed:
            self._offer_gpu_ack(ack, prefix=message[:2000] + "\n\n",
                                 title=tr("Minecraft could not start"),
                                 then=self._play_again_after_ack)
        else:
            # With the way to report it one click away (see error_box).
            # With the way to report it one click away (see error_box), but
            # only for what the launcher may have got wrong.
            self.error_box(tr("Minecraft could not start"), message[:2000],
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
        self.set_status(tr("Acknowledged — starting Minecraft…"))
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
            desktop_notify(message[:400], tr("Minecraft could not start"))
            QApplication.instance().quit()
            return
        self.end_progress()
        self._set_busy(False)
        # The launcher may have just signed out a session Microsoft refused
        # (#512): the account menu says so from now on.
        self._refresh_accounts()
        self.set_status(tr("Microsoft sign-in needed to download Minecraft."),
                        self.theme.gold)
        if self.ui_state.pop("store_signin_offered", False):
            # PLAY already went through the sign-in once for this attempt and
            # the download still says there is no account. Offering the same
            # window again is the loop from issue #214, not a fix.
            self.error_box(tr("Minecraft could not be downloaded"),
                           message[:2000])
        elif self._offer_store_account_link(message):
            self.ui_state["store_signin_offered"] = True
            self._link_store_account(then=self.do_play)
        self._offer_pending_restart()

    def _set_busy(self, on):
        self.ui_state["busy"] = on
        self._kill_button_back()
        if on:
            self.play_btn.setObjectName("Kill")
            self.play_btn.setText(tr("KILL"))
            self.play_btn.clicked.disconnect()
            self.play_btn.clicked.connect(self._kill_clicked)
        else:
            self.play_btn.setObjectName("Play")
            self.play_btn.setText(tr("PLAY"))
            self.play_btn.clicked.disconnect()
            self.play_btn.clicked.connect(self.do_play)
        self.editor_btn.setEnabled(not on)
        self.play_btn.style().unpolish(self.play_btn)
        self.play_btn.style().polish(self.play_btn)
        self.play_btn.update()

    def _offer_gpu_ack(self, ack_status, prefix="", title=None, then=None):
        return _offer_gpu_incident_acknowledgement(
            self, ack_status, prefix=prefix, title=title, then=then)

    # ------------------------------------------------------------ settings / changelog toggles
    def toggle_settings(self):
        if self.stack.currentWidget() is self.settings_page:
            self._show_page(self.hero_page)
        else:
            self.stack.setCurrentWidget(self.settings_page)
            self._nav_follow_page(self.settings_page)
            self._defer_page_load(
                self.settings_page,
                lambda: self._on_settings_tab(self.settings_tabs.currentIndex()))

    def toggle_changelog(self):
        if self.stack.currentWidget() is self.changelog_page:
            self._show_page(self.hero_page)
        else:
            self.stack.setCurrentWidget(self.changelog_page)
            self._nav_follow_page(self.changelog_page)
            self._defer_page_load(self.changelog_page, self.load_changelogs)

    def _nav_follow_page(self, page=None):
        """Move the controller highlight onto the page just opened.

        Only when it is already showing: a page opened with the mouse must not
        make a focus ring appear out of nowhere. Without this the highlight
        would sit on the gear button it came from while the user looks at a
        panel full of controls it has not reached.
        """
        nav = getattr(self, "nav", None)
        if nav is None or not nav.is_showing() or getattr(nav, "_auto_activating", False):
            return
        if page is None:
            nav.move_to_entry()
        else:
            nav.enter(page)

    # ------------------------------------------------------------ settings page
    def _build_settings(self) -> QWidget:
        page = QFrame(); page.setObjectName("SubPageWrap")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header_band = QFrame()
        header_band.setObjectName("ContentHeaderBand")
        head = QHBoxLayout(header_band)
        head.setContentsMargins(24, 16, 24, 14)
        head.setSpacing(12)
        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(3)
        page_title = QLabel(tr("Settings"))
        page_title.setObjectName("Title")
        title_col.addWidget(page_title)
        sub = QLabel(tr("Launcher preferences, graphics, engine, tools, and network."))
        sub.setObjectName("Muted")
        sub.setWordWrap(True)
        title_col.addWidget(sub)
        head.addLayout(title_col, 1)
        settings_icon = QLabel()
        settings_icon.setPixmap(make_settings_pixmap(scale=3))
        head.addWidget(settings_icon, 0, Qt.AlignRight | Qt.AlignVCenter)
        outer.addWidget(header_band)

        tabs = OreTabWidget()
        tabs.setObjectName("StandaloneTabs")
        outer.addWidget(tabs, 1)

        tabs.addTab(self._scrollable(self._build_general_tab()), tr("General"))
        tabs.addTab(self._scrollable(self._build_advanced_tab()), tr("Advanced"))
        tabs.addTab(self._scrollable(self._build_tools_tab()), tr("Tools"))
        self._network_tab = tabs.addTab(
            self._scrollable(self._build_network_tab()), tr("Network"))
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

    @staticmethod
    def _settings_tab_layout() -> tuple[QWidget, QVBoxLayout]:
        """Standardized 24px left keyline + right scrollbar gutter (14px + 10px = 24px)."""
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(24, 16, 14, 24)
        v.setSpacing(12)
        return w, v

    def _build_general_tab(self) -> QWidget:
        w, v = self._settings_tab_layout()

        lang_sec = card_section(
            v,
            tr("Language"),
            tr("Choose the launcher interface language. First launch matches your system locale automatically."),
        )
        lang_row = QHBoxLayout()
        lang_row.setSpacing(10)
        self.lang_combo = SettingComboBox()
        # A screen reader names a dropdown by the label tied to it; its
        # own name is the item it shows.
        lang_sec.title.setBuddy(self.lang_combo)
        self.lang_combo.setMinimumWidth(216)
        self.lang_combo.setFixedHeight(36)
        cur_lang = i18n.get_language()
        for code, native_name in i18n.LANGUAGES:
            self.lang_combo.addItem(native_name, code)
        idx = self.lang_combo.findData(cur_lang)
        self.lang_combo.setCurrentIndex(max(0, idx))
        self._startup_lang = cur_lang
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)
        lang_row.addWidget(self.lang_combo)

        self.lang_restart_btn = btn(
            tr("Restart"), self.relaunch_app, kind="primary", h=36
        )
        self.lang_restart_btn.setMinimumWidth(92)
        self.lang_restart_btn.hide()
        lang_row.addWidget(self.lang_restart_btn)
        lang_row.addStretch(1)
        lang_sec.addLayout(lang_row)

        self.lang_hint = QLabel("")
        self.lang_hint.setStyleSheet(f"color:{self.theme.gold};")
        self.lang_hint.hide()
        lang_sec.addWidget(self.lang_hint)

        accent_sec = card_section(
            v,
            tr("Accent color"),
            tr("Colour for buttons, selections and the controller's focus outline."),
        )
        accent_row = QHBoxLayout()
        accent_row.setSpacing(8)
        self._accent_group = QButtonGroup(self)
        self._accent_group.setExclusive(True)
        self.accent_default_sw = QPushButton()
        self.accent_default_sw.setObjectName("Swatch")
        self.accent_default_sw.setCheckable(True)
        self.accent_default_sw.setFixedSize(30, 30)
        self.accent_default_sw.setCursor(Qt.PointingHandCursor)
        self.accent_default_sw.setIcon(
            QIcon(_auto_accent_pixmap(26)))
        self.accent_default_sw.setIconSize(QSize(26, 26))
        self.accent_default_sw.setToolTip(tr("Follow game"))
        self.accent_default_sw.setAccessibleName(tr("Follow game"))
        self.accent_default_sw.clicked.connect(lambda _=False: self._pick_accent(""))
        self._accent_group.addButton(self.accent_default_sw)
        accent_row.addWidget(self.accent_default_sw)
        accent_row.addSpacing(8)
        self._accent_swatches = {}
        for hexv in ORE_ACCENT_PRESETS:
            sw = QPushButton()
            sw.setObjectName("Swatch")
            sw.setCheckable(True)
            sw.setFixedSize(30, 30)
            sw.setCursor(Qt.PointingHandCursor)
            colour_name = _accent_name(hexv)
            sw.setAccessibleName(colour_name)
            sw.setToolTip(colour_name)
            sw.clicked.connect(lambda _=False, h=hexv: self._pick_accent(h))
            self._accent_group.addButton(sw)
            self._accent_swatches[hexv] = sw
            accent_row.addWidget(sw)
        self.accent_custom_btn = QPushButton()
        self.accent_custom_btn.setObjectName("Swatch")
        self.accent_custom_btn.setCheckable(True)
        self.accent_custom_btn.setFixedSize(30, 30)
        self.accent_custom_btn.setCursor(Qt.PointingHandCursor)
        self.accent_custom_btn.setIcon(
            QIcon(icons.pixmap("plus", "#ffffff", 14)))
        self.accent_custom_btn.setIconSize(QSize(14, 14))
        self.accent_custom_btn.setAccessibleName(tr("Custom accent colour"))
        self.accent_custom_btn.setToolTip(tr("Custom accent colour"))
        self.accent_custom_btn.clicked.connect(self._pick_accent_custom)
        self._accent_group.addButton(self.accent_custom_btn)
        accent_row.addWidget(self.accent_custom_btn)
        accent_row.addStretch(1)
        accent_sec.addLayout(accent_row)
        self._refresh_accent_row()

        cover_sec = card_section(
            v,
            tr("Launcher cover"),
            tr("Replace the launch banner for Bedrock Edition and Preview (target cover size: {w} × {h} px).",
               w=artwork.HERO_COVER_WIDTH, h=artwork.HERO_COVER_HEIGHT),
        )
        self._cover_rows = {}
        for edition_key, title_txt in (
            ("release", tr("Minecraft: Bedrock Edition")),
            ("preview", tr("Minecraft: Preview")),
        ):
            row = QHBoxLayout()
            row.setSpacing(12)

            thumb = QLabel(tr("Default"))
            thumb.setFixedSize(148, 50)
            thumb.setAlignment(Qt.AlignCenter)
            accent = "#e3a832" if edition_key == "preview" else "#3c8527"
            thumb.setStyleSheet(
                f"background: #181818; border: 1px solid #141414; "
                f"border-bottom: 2px solid {accent}; color: #8c8c8c; "
                f"font-size: 11px; font-weight: 600;"
            )
            row.addWidget(thumb)

            meta = QVBoxLayout()
            meta.setContentsMargins(0, 0, 0, 0)
            meta.setSpacing(2)
            name_lbl = QLabel(title_txt)
            name_lbl.setStyleSheet("font-weight: 700; font-size: 13px;")
            meta.addWidget(name_lbl)
            status_lbl = QLabel(tr("Default official artwork"))
            status_lbl.setObjectName("Muted")
            meta.addWidget(status_lbl)
            row.addLayout(meta, 1)

            replace_btn = btn(
                tr("Replace…"),
                lambda _=False, ed=edition_key: self._replace_cover(ed),
                kind="ghost", h=32,
            )
            replace_btn.setMinimumWidth(92)
            row.addWidget(replace_btn)

            reset_btn = btn(
                tr("Reset"),
                lambda _=False, ed=edition_key: self._reset_cover(ed),
                kind="flat", h=32,
            )
            reset_btn.setMinimumWidth(72)
            row.addWidget(reset_btn)

            cover_sec.addLayout(row)
            self._cover_rows[edition_key] = (thumb, status_lbl, reset_btn)
        self._refresh_cover_previews()

        startup = card_section(v, tr("Startup"))
        cl_row = self._switch(tr("Show changelog on startup"),
                            self.settings.get("show_changelog_on_startup", False),
                            tr("Open the What's New tab automatically each time the launcher starts."))
        cl_row.toggled.connect(lambda on: self._save_setting("show_changelog_on_startup", on))
        startup.addWidget(cl_row)

        featured_row = self._switch(
            tr("Show popular add-ons on the home page"),
            self.settings.get("home_featured", _HOME_FEATURED_DEFAULT),
            tr("Fetches this week's most popular add-ons, maps and texture packs from MCPEDL when the launcher starts."))
        featured_row.toggled.connect(self._save_home_featured)
        self._home_featured_switch = featured_row
        startup.addWidget(featured_row)

        confine_row = self._switch(tr("Keep the mouse inside the window"),
                                 self.settings.get("confine_cursor", False),
                                 tr("Fixes the cursor escaping the game in windowed mode."))
        confine_row.toggled.connect(lambda on: self._save_setting("confine_cursor", on))
        startup.addWidget(confine_row)

        close_row = self._switch(tr("Close the launcher when Minecraft starts"),
                               self.settings.get("close_on_launch", False),
                               tr("The window closes as soon as the game starts, instead of waiting for it. Off by default."))
        close_row.toggled.connect(lambda on: self._save_setting("close_on_launch", on))
        startup.addWidget(close_row)

        update_row = self._switch(
            tr("Keep Minecraft up to date"),
            self.settings.get("auto_update_game", False),
            tr("Like the official launcher: PLAY and the desktop shortcuts download the newest version, then delete the one it replaces. Worlds, settings, skins and packs are kept. Off by default: a server that has not updated yet refuses a newer game."))
        update_row.toggled.connect(self._set_auto_update_game)
        startup.addWidget(update_row)

        in_game = card_section(v, tr("In the game"))
        browser_row = self._switch(
            tr("BedrockOnLinux server browser"),
            self.settings.get("server_browser", True),
            tr("Redraws the game's Servers tab as one page of tiles, for mouse and controller alike: your servers, the featured experiences, the most played ones and every server of the community list github.com/Wyze3306/bedrock-servers-list, each joined in one press and searchable by name, address, category or keyword. Off shows the game's own tab. Takes effect at the next PLAY."),
            show_help=True)
        browser_row.toggled.connect(
            lambda on: self._save_setting("server_browser", on))
        in_game.addWidget(browser_row)

        splash_tip = tr("The short joke beside the Minecraft logo, in this launcher and on the game's title screen. The game follows at the next PLAY. Preview always shows its own text there.")
        splash_row = QHBoxLayout()
        splash_row.setSpacing(8)
        splash_label = QLabel(tr("Yellow text next to the logo:"))
        splash_label.setToolTip(splash_tip)
        splash_row.addWidget(splash_label)
        self.splash_combo = SettingComboBox()
        splash_label.setBuddy(self.splash_combo)
        self.splash_combo.setToolTip(splash_tip)
        for choice, name in ((SPLASH_LINUX, tr("Linux jokes")),
                             (SPLASH_MINECRAFT, tr("Minecraft's own")),
                             (SPLASH_NONE, tr("None"))):
            self.splash_combo.addItem(name, choice)
        self.splash_combo.setCurrentIndex(
            self.splash_combo.findData(splash_choice(self.settings)))
        self.splash_combo.currentIndexChanged.connect(self._save_splash_choice)
        splash_row.addWidget(self.splash_combo)
        splash_row.addStretch(1)
        in_game.addLayout(splash_row)

        controller = card_section(v, tr("Controller"),
            about=tr("Move a highlight around the launcher with a gamepad, for Steam Game Mode and any other couch setup with no mouse in reach."))
        controller_row = self._switch(
            tr("Navigate with a controller"),
            self.settings.get("controller_nav", True),
            tr("D-pad or left stick moves the highlight, A activates it, B goes back, the shoulder buttons change tab and Start plays. The highlight only appears once the controller is used, and goes away as soon as the mouse moves."))
        controller_row.toggled.connect(self._toggle_controller_nav)
        controller.addWidget(controller_row)
        self.controller_status = QLabel()
        self.controller_status.setObjectName("Muted")
        self.controller_status.setWordWrap(True)
        controller.addWidget(self.controller_status)
        self._refresh_controller_status()

        accounts = card_section(v, tr("Accounts"),
            about=tr("Minecraft is downloaded from the Microsoft Store with the account that owns it — a separate, device-bound session from the in-game sign-in above."))
        store_row = QHBoxLayout()
        self.store_label = QLabel(tr("Store account: …"))
        store_row.addWidget(self.store_label)
        store_row.addStretch(1)
        self.store_btn = btn(tr("Link…"), self._toggle_store_account, kind="ghost", h=28)
        self.store_btn.setMinimumWidth(88)
        store_row.addWidget(self.store_btn)
        accounts.addLayout(store_row)
        self._refresh_store_row()

        # The account keeps downloading the game either way (#531).
        xbl_row = self._switch(tr("Sign in to Xbox Live in Minecraft"),
                               xbl_sign_in_enabled(self.settings),
                               tr("Off, Minecraft starts signed out, as if no account were linked. It then opens its signed-out profile, without your account's worlds, settings and servers: single-player and LAN games work, Realms, servers, the Marketplace and Xbox friends do not. The account still downloads and updates the game."))
        xbl_row.toggled.connect(
            lambda on: self._save_setting(XBL_SIGN_IN_SETTING, on))
        accounts.addWidget(xbl_row)

        offline_row = self._switch(tr("Warn before playing offline"),
                                 self.settings.get("warn_offline_play", True),
                                 tr("PLAY says so first when nothing is signed in for online play, instead of leaving Realms, servers and friends to come up missing in-game."))
        offline_row.toggled.connect(lambda on: self._save_setting("warn_offline_play", on))
        accounts.addWidget(offline_row)

        presence_row = self._switch(tr("Appear online to your Xbox friends"),
                                  self.settings.get("xbl_presence", True),
                                  tr("While Minecraft runs, the launcher tells Xbox Live every few minutes that you are still playing. Without it, Xbox Live stops showing you in Minecraft a few minutes into a session. Off means your friends then see you as offline and cannot join your world or invite you."))
        presence_row.toggled.connect(lambda on: self._save_setting("xbl_presence", on))
        accounts.addWidget(presence_row)

        # Only once there is a Discord application to appear as: without one
        # the switch would promise something nothing sends (bol.discord).
        if discord.presence_app_id():
            discord_row = self._switch(
                tr("Show what you play on Discord"),
                self.settings.get("discord_presence", True),
                tr("While a game runs, your Discord profile reads \"Playing Bedrock on Linux\" with the edition and version, the time played and a link to the project. Nothing about your account, world or server is sent. Discord must be running on this computer."))
            discord_row.toggled.connect(
                lambda on: self._save_setting("discord_presence", on))
            accounts.addWidget(discord_row)

        v.addStretch(1)
        return w

    def _toggle_controller_nav(self, on):
        self._save_setting("controller_nav", on)
        self.apply_controller_nav(on)

    def _on_language_changed(self, index: int):
        code = self.lang_combo.itemData(index)
        if not code:
            return
        self._save_setting(i18n.SETTING_KEY, code)
        i18n.set_language(code)
        changed = (code != getattr(self, "_startup_lang", code))
        self.lang_restart_btn.setVisible(changed)
        if changed:
            self.lang_hint.setText(tr("Restart the launcher to apply the new language."))
            self.lang_hint.show()
        else:
            self.lang_hint.hide()

    def _save_theme_toggle(self, on):
        self._save_setting("light_theme", on)
        self.apply_theme()

    def _pick_accent(self, hexv):
        self._save_setting("ui_accent", (hexv or "").lower())
        self._refresh_accent_row()
        self.apply_theme()

    def _pick_accent_custom(self):
        cur = QColor(self.settings.get("ui_accent") or self.theme.accent)
        color = QColorDialog.getColor(cur, self, tr("Accent color"))
        if color.isValid():
            self._pick_accent(color.name())

    def _refresh_accent_row(self):
        """Paint the swatches to match the current ``ui_accent`` setting."""
        active = (self.settings.get("ui_accent") or "").lower()
        border = self.theme.border
        mark = self.theme.fg
        on = not active
        self.accent_default_sw.setChecked(on)
        self.accent_default_sw.setStyleSheet(
            f"QPushButton#Swatch{{background:#3a3a3a;"
            f"border:2px solid {'#ffffff' if on else border};}}"
            f"QPushButton#Swatch:hover{{border:2px solid {mark};}}")
        for hexv, sw in self._accent_swatches.items():
            on = active == hexv
            sw.setChecked(on)
            sw.setStyleSheet(
                f"QPushButton#Swatch{{background:{hexv};"
                f"border:2px solid {'#ffffff' if on else border};}}"
                f"QPushButton#Swatch:hover{{border:2px solid {mark};}}")
        is_custom = bool(active) and active not in self._accent_swatches
        self.accent_custom_btn.setChecked(is_custom)
        face = active if is_custom else "#3a3a3a"
        self.accent_custom_btn.setStyleSheet(
            f"QPushButton#Swatch{{background:{face};"
            f"border:2px solid {'#ffffff' if is_custom else border};}}"
            f"QPushButton#Swatch:hover{{border:2px solid {mark};}}")

    def _refresh_cover_previews(self):
        rows = getattr(self, "_cover_rows", None)
        if not rows:
            return
        for edition_key, (thumb, status_lbl, reset_btn) in rows.items():
            if not _alive(thumb):
                continue
            path = artwork.get_custom_cover(edition_key)
            if path is not None:
                pm = QPixmap(str(path))
                if not pm.isNull():
                    scaled = pm.scaled(
                        thumb.width(), thumb.height(),
                        Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation,
                    )
                    sx = max(0, (scaled.width() - thumb.width()) // 2)
                    sy = max(0, (scaled.height() - thumb.height()) // 2)
                    thumb.setPixmap(scaled.copy(sx, sy, thumb.width(), thumb.height()))
                    status_lbl.setText(tr("Custom cover ({w} × {h} px)", w=pm.width(), h=pm.height()))
                    reset_btn.setEnabled(True)
                    continue
            thumb.setPixmap(QPixmap())
            thumb.setText(tr("Default"))
            status_lbl.setText(tr("Default official artwork"))
            reset_btn.setEnabled(False)

    def _replace_cover(self, edition_key: str):
        from .gui_cover import (  # noqa: PLC0415
            CoverCropDialog,
            image_file_filter,
            save_cover_image,
        )

        label = "Minecraft: Preview" if edition_key == "preview" else "Minecraft: Bedrock Edition"

        def on_chosen(paths):
            if not _alive(self) or not paths:
                return
            img = QImage(paths[0])
            if img.isNull():
                OreMessageBox.warning(
                    self, tr("Could not open image"),
                    tr("The selected file is not a supported image format.")
                )
                return

            dlg = CoverCropDialog(
                img,
                label,
                target_w=artwork.HERO_COVER_WIDTH,
                target_h=artwork.HERO_COVER_HEIGHT,
                is_preview=(edition_key == "preview"),
                theme=self.theme,
                parent=self,
            )
            if dlg.exec() != QDialog.Accepted or dlg.result_image is None:
                return

            dest = artwork.custom_cover_path(edition_key)
            try:
                save_cover_image(dlg.result_image, dest)
            except OSError as exc:
                OreMessageBox.warning(self, tr("Could not save cover"),
                                      str(exc))
                return

            self._refresh_cover_previews()
            active_is_beta = self.theme.beta
            if (edition_key == "preview") == bool(active_is_beta):
                picked = self.selected_version()
                tag = picked["tag"] if picked else ""
                self.refresh_hero_artwork(tag, is_beta=active_is_beta, force=True)

        pick_paths(
            self,
            tr("Select cover image for {edition}", edition=label),
            image_file_filter(),
            on_chosen,
            multiple=False,
        )

    def _reset_cover(self, edition_key: str):
        artwork.remove_custom_cover(edition_key)
        self._refresh_cover_previews()
        active_is_beta = self.theme.beta
        if (edition_key == "preview") == bool(active_is_beta):
            picked = self.selected_version()
            tag = picked["tag"] if picked else ""
            self.refresh_hero_artwork(tag, is_beta=active_is_beta, force=True)

    def _set_auto_update_game(self, on):
        self._save_setting("auto_update_game", on)
        versions = self.ui_state.get("versions") or []
        edition_id = self._checked_edition_id()
        if not (on and versions and _alive(self.ver_label)
                and keeps_up_to_date(edition_id, self.settings)):
            return
        # Shown at once rather than at the next start: the version on the
        # PLAY button is the one PLAY will download. The newest build of
        # the game on screen, and none when it has none listed: the first
        # build listed was Dungeons' with Minecraft's own list out of
        # reach, and PLAY then started Dungeons (#429).
        newest = next((index for index, version in enumerate(versions)
                       if _version_edition_id(version) == edition_id), None)
        if newest is not None:
            self.ver_label.setText(self.ui_state["labels"][newest])
            self._update_selected_chip()

    def _save_setting(self, key, value):
        self._flush_pending_settings()
        self.settings = load_settings()
        self.settings[key] = value
        save_settings(self.settings)

    def _sync_store_settings_row(self, linked: Optional[bool] = None):
        """Keep the Settings ▸ General ▸ Accounts row strictly in sync with the
        current Store/Xbox account state without recursing into _refresh_accounts."""
        if not (_alive(getattr(self, "store_label", None))
                and _alive(getattr(self, "store_btn", None))):
            return
        if self.ui_state.get("store_login_active"):
            self.store_label.setText(
                tr("Store account: waiting for the sign-in window…"))
            self.store_btn.setText(tr("Cancel"))
            return
        if linked is None:
            try:
                from . import xodus
                linked = xodus.signed_in()
            except Exception:
                linked = False
        if getattr(self, "_store_not_owned", False):
            self.store_label.setText(
                tr("Store account: not owned on this account"))
            self.store_btn.setText(tr("Use another account"))
        elif linked:
            self.store_label.setText(tr("Store account: linked"))
            self.store_btn.setText(tr("Unlink"))
        else:
            self.store_label.setText(tr("Store account: not linked"))
            self.store_btn.setText(tr("Link…"))

    def _refresh_store_row(self):
        """Settings ▸ Accounts still shows the download account; the menu in
        the top-left is the other place it lives now, and both are drawn
        from the same state."""
        if not _alive(self):
            return
        self._refresh_accounts()

    def _toggle_store_account(self):
        from . import xodus
        if self.ui_state.get("store_login_active"):
            self._cancel_store_login()
            return
        if getattr(self, "_store_not_owned", False):
            self._link_shared_store_account()
            return
        if xodus.signed_in():
            self._unlink_store_account()
        else:
            self._link_store_account()

    # ------------------------------------------------------- world backups
    def _show_backups(self, backups):
        if not _alive(getattr(self, "installations_page", None)):
            return
        if not backups:
            summary = (
                "No backup yet — one is made the first time a different "
                "version is about to open your worlds."
            )
            self.installations_page.set_backups([], summary)
            return
        total = sum(backup.get("size") or 0 for backup in backups)
        summary = trn("{n} backup, {size} in total.",
                      "{n} backups, {size} in total.", len(backups),
                      size=self._fmt_size(total))
        self.installations_page.set_backups(backups, summary)

    def refresh_backups(self):
        if not _alive(getattr(self, "installations_page", None)):
            return
        self._show_backups(saves.list_backups())

    def refresh_backups_async(self):
        """Scan world backups off the UI thread so switching tabs never stalls."""
        if not _alive(getattr(self, "installations_page", None)):
            return
        worker = Worker(saves.list_backups)
        worker.done.connect(
            lambda backups: _alive(self) and self._show_backups(backups))
        self._start_worker("backups", worker)

    @staticmethod
    def _backup_title(backup):
        edition = saves.EDITION_NAMES.get(backup.get("edition"), "Minecraft")
        reason = backup.get("reason")
        if reason == "version-change" and backup.get("version"):
            return tr("{edition}, before {version}", edition=edition,
                      version=backup["version"])
        if reason == "before-restore":
            return tr("{edition}, before a restore", edition=edition)
        if reason == "before-preview-copy":
            return tr("{edition}, before the copy from Minecraft",
                      edition=edition)
        if reason == "after-interrupted-swap":
            return tr("{edition}, made while a restore was interrupted",
                      edition=edition)
        return edition

    def _backup_notes(self, backup):
        notes = [time.strftime("%Y-%m-%d %H:%M",
                               time.localtime(backup.get("created") or 0))]
        if backup.get("reason") == "version-change" and backup.get("previous"):
            notes.append(tr("saved by {version}", version=backup["previous"]))
        worlds = backup.get("worlds") or 0
        notes.append(trn("{n} world", "{n} worlds", worlds))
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

        layout.addWidget(btn(tr("Open"),
                             lambda: self._open_folder(backup["path"]),
                             kind="ghost-small", w=64, h=28))
        layout.addWidget(btn(tr("Restore"),
                             lambda: self._restore_backup(backup),
                             kind="ghost-small", w=76, h=28))
        return row

    def _open_folder(self, path):
        self.open_target(path)

    def _open_backups(self):
        saves.BACKUPS.mkdir(parents=True, exist_ok=True)
        self._open_folder(saves.BACKUPS)

    def _saved_data_blocked(self, message) -> bool:
        if self.ui_state.get("launch_active") or _mc_running():
            self.warn_box(tr("Minecraft is running"), message)
            return True
        return False

    def _restore_backup(self, backup):
        if self._saved_data_blocked(
                tr("Close the game before you restore a backup.")):
            return
        edition = saves.EDITION_NAMES.get(backup.get("edition"), "Minecraft")
        box = self._box(
            QMessageBox.Question,
            tr("Restore {backup}?", backup=self._backup_title(backup)),
            tr("Your {edition} worlds, settings and servers go back to how "
               "they were on {date}.\n\nWhat is there now is backed up "
               "first, so this can be undone from this list.",
               edition=edition,
               date=self._backup_notes(backup).split("  ·  ")[0]))
        restore = box.addButton(tr("Restore"), QMessageBox.AcceptRole)
        box.addButton(tr("Cancel"), QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not restore:
            return
        self.backups_summary.setText(tr("Restoring…"))
        self._run_saved_data_job(
            "backup-restore", saves.restore_backup, backup["path"],
            done=tr("{edition} worlds and settings restored.",
                    edition=edition),
            title=tr("Restore backup"))

    def _copy_to_preview(self):
        if self._saved_data_blocked(
                tr("Close the game before you copy your worlds.")):
            return
        if not self.question_box(
                tr("Copy your worlds to Preview?"),
                tr("Minecraft Preview gets a copy of Minecraft's worlds, "
                   "settings and servers in place of its own. What Preview "
                   "has now is backed up first, and Minecraft keeps its "
                   "originals.")):
            return
        self.backups_summary.setText(tr("Copying into Preview…"))
        self._run_saved_data_job(
            "preview-copy", saves.copy_to_preview_when_idle,
            done=tr("Minecraft Preview now has a copy of your worlds."),
            title=tr("Copy to Preview"))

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
        self.builds_summary.setText(tr("Reading what is installed…"))
        worker = Worker(installed_builds)
        worker.done.connect(
            lambda builds: _alive(self) and self._show_builds(builds))
        worker.failed.connect(
            lambda message: _alive(self) and self.builds_summary.setText(
                tr("Could not read the installed builds: {message}",
                   message=message)))
        self._start_worker("builds", worker)

    def _show_builds(self, builds):
        if not _alive(getattr(self, "installations_page", None)):
            return
        if not builds:
            summary = tr(
                "No Minecraft build is installed yet — {play} downloads the "
                "version selected on the main screen.", play=tr("PLAY"))
            self.installations_page.set_builds([], summary)
            return
        total = sum(build["size"] or 0 for build in builds)
        summary = trn("{n} build installed, {size} in total.",
                      "{n} builds installed, {size} in total.", len(builds),
                      size=self._fmt_size(total))
        # The figure the whole tab is about: what removing one would buy.
        try:
            free = self._fmt_size(shutil.disk_usage(str(GAMES)).free)
            summary += " " + tr("{size} free on this drive", size=free) + "."
        except OSError:
            pass
        self.installations_page.set_builds(builds, summary)
        # Built after this tab, so on the first pass there is no label to
        # write the new figure into yet.
        if _alive(getattr(self, "free_space_label", None)):
            self._refresh_free_space()

    def _remove_build(self, build):
        if self.ui_state.get("launch_active") or _mc_running():
            self.warn_box(
                tr("Minecraft is running"),
                tr("Close the game before removing a build."))
            return
        where = str(build["path"])
        detail = tr(
            "This deletes the {size} download in\n{path}\n\n"
            "Your worlds, settings, screenshots and packs are kept — they "
            "are stored with your profile, not with the build."
        ).format(size=self._fmt_size(build["size"] or 0), path=where)
        if build["in_use"]:
            detail += "\n\n" + tr(
                "This is the build the launcher currently starts. "
                "PLAY will download it again if you pick it.")
        box = self._box(
            QMessageBox.Warning,
            tr("Remove {name} {version}?").format(
                name=build["name"], version=build["version"]),
            detail)
        remove = box.addButton(tr("Remove"), QMessageBox.DestructiveRole)
        box.addButton(tr("Keep"), QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not remove:
            return
        self.builds_summary.setText(
            tr("Removing {version}…").format(version=build["version"]))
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
            tr("Removed {name} {version} — {size} freed.").format(
                name=build["name"],
                version=build["version"],
                size=self._fmt_size(freed)),
            self.theme.green)
        # The main screen marks the builds that are already downloaded, and
        # one of them just stopped being.
        self.refresh_versions()
        self.refresh_builds()

    def _build_removal_failed(self, message):
        self.refresh_builds()
        self.error_box(tr("Remove build"), message[:2000])

    def _gpu_choice_row(self):
        """Settings ▸ Advanced ▸ Graphics card (#275)."""
        row = QHBoxLayout()
        label = QLabel(tr("Graphics card:"))
        tip = tr("Which graphics card Minecraft renders on. Automatic takes the discrete card over the integrated one, except with the Legacy renderer, which uses the card your screen runs on. On a laptop both cards look busy while you play: the integrated one shows what the other draws. Doctor says which card the game used.")
        label.setToolTip(tip)
        row.addWidget(label)
        combo = SettingComboBox()
        label.setBuddy(combo)
        combo.setToolTip(tip)
        combo.addItem(tr("Automatic (system default)"), gpus.AUTO)
        try:
            cards = gpus.list_gpus()
        except Exception:
            cards = []
        for card in cards:
            suffix = " — " + tr("runs the display") if card.boot_vga else ""
            combo.addItem(f"{card.name} ({card.slot}){suffix}", card.slot)
        current = str(self.settings.get(gpus.SETTING) or gpus.AUTO)
        index = combo.findData(current)
        if index < 0:
            # Chosen once, gone since (an eGPU): say so rather than show
            # Automatic for a setting that still names a card.
            combo.addItem(tr("Card not found ({card})", card=current),
                          current)
            index = combo.count() - 1
        combo.setCurrentIndex(index)
        combo.currentIndexChanged.connect(
            lambda idx: self._save_setting(gpus.SETTING, combo.itemData(idx)))
        self.gpu_combo = combo
        row.addWidget(combo, 1)
        return row

    def _game_window_row(self):
        """Settings ▸ Advanced ▸ Game window: XWayland, or winewayland.

        The launcher's own Wayland switch sits right below, and players read
        it as the game's (#494). The game's backend is the ``input_backend``
        setting, which BOL_INPUT overrides; Automatic is XWayland.
        """
        col = QVBoxLayout()
        col.setSpacing(4)
        row = QHBoxLayout()
        label = QLabel(tr("Game window:"))
        tip = tr(
            "How Minecraft's own window reaches a Wayland desktop, from the "
            "next PLAY. XWayland is the tested default. Wayland draws to the "
            "desktop directly, without XWayland in between, and is still "
            "experimental. The launcher display backend below changes only "
            "the launcher's window."
        )
        label.setToolTip(tip)
        row.addWidget(label)
        row.addStretch(1)
        current = str(self.settings.get("input_backend") or "auto").strip().lower()
        self.game_window_group = QButtonGroup(self)
        self.game_window_group.setExclusive(True)
        self.game_window_xwayland_btn = btn("XWayland", None, kind="ghost",
                                            h=30, tip=tip)
        self.game_window_wayland_btn = btn(tr("Wayland (experimental)"), None,
                                           kind="ghost", h=30, tip=tip)
        for b, val in ((self.game_window_xwayland_btn, "x11"),
                       (self.game_window_wayland_btn, "wayland")):
            b.setObjectName("Toggle")
            b.setCheckable(True)
            b.setChecked((current == "wayland") == (val == "wayland"))
            make_instant_press(b)
            self.game_window_group.addButton(b)
            row.addWidget(b)
            b.clicked.connect(
                lambda _=False, v=val: self._save_setting("input_backend", v))
        col.addLayout(row)
        return col

    def _display_backend_row(self):
        """Settings ▸ Advanced ▸ Launcher display backend (Wayland vs XWayland)."""
        col = QVBoxLayout()
        col.setSpacing(4)
        row = QHBoxLayout()
        label = QLabel(tr("Launcher display backend:"))
        tip = tr(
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
            make_instant_press(b)
            self.backend_group.addButton(b)
            row.addWidget(b)

        self.backend_restart_btn = btn(
            tr("Restart"), self.relaunch_app, kind="primary", w=84, h=30)
        self.backend_restart_btn.hide()
        row.addWidget(self.backend_restart_btn)
        col.addLayout(row)

        self.backend_hint = QLabel(
            tr("Initialized once from display scaling; your choice here is never overwritten."))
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
                tr("Restart the launcher to apply the new display backend.")
                if changed else
                tr("Initialized once from display scaling; your choice here is never overwritten.")
            )

    def _build_advanced_tab(self) -> QWidget:
        w, v = self._settings_tab_layout()

        graphics = card_section(v, tr("Graphics"))
        rt = self._switch(tr("Ray tracing"), self.settings.get("ray_tracing", True),
                        tr("Hands DXR to Minecraft for its Ray Traced mode. Needs an RTX-class GPU and a ray-tracing-capable world."))
        rt.toggled.connect(lambda on: self._save_setting("ray_tracing", on))
        graphics.addWidget(rt)

        fr = self._switch(tr("Limit frame rate to the display"),
                        self.settings.get("limit_frame_rate", True),
                        tr("Caps an unlimited game at 240 FPS, or just above to fit the display. On Wayland or gamescope it also paces vsync just under the display's rate, for less mouse delay."))
        fr.toggled.connect(lambda on: self._save_setting("limit_frame_rate", on))
        graphics.addWidget(fr)

        lr = self._switch(tr("Legacy compatibility renderer"),
                        self.settings.get("renderer", "auto") == "opengl",
                        tr("Last resort for GPUs without Vulkan 1.3 — drops DXVK/vkd3d."))
        lr.toggled.connect(lambda on: self._save_setting("renderer", "opengl" if on else "auto"))
        graphics.addWidget(lr)

        graphics.addLayout(self._gpu_choice_row())
        graphics.addLayout(self._game_window_row())
        graphics.addLayout(self._display_backend_row())

        self._build_engine_choice_card(v)
        self._build_engine_card(v)

        env = card_section(v, tr("Environment"))
        env.addWidget(QLabel(tr("Custom environment variables")))
        env_entry = QLineEdit(self.settings.get("custom_env") or "")
        env_entry.setPlaceholderText(
            tr("e.g. {example}", example="PROTON_USE_WINED3D=1 KEY=VALUE"))
        env_entry.textChanged.connect(lambda t: self._save_setting("custom_env", t))
        env.addWidget(env_entry)

        env.addWidget(QLabel(tr("Gamescope arguments")))
        gs_entry = QLineEdit(self.settings.get("gamescope") or "")
        gs_entry.setPlaceholderText(
            tr("1 for auto, or e.g. {example}",
               example="-w 1920 -h 1080 -f"))
        gs_entry.textChanged.connect(lambda t: self._save_setting("gamescope", t))
        env.addWidget(gs_entry)

        self._build_storage_card(v)

        diagnostics = card_section(v, tr("Diagnostics"))
        diag = self._switch(tr("Advanced diagnostics"), self.settings.get("diagnostics", False),
                          tr("Verbose logs, for attaching to bug reports."))
        diag.toggled.connect(lambda on: self._save_setting("diagnostics", on))
        diagnostics.addWidget(diag)

        v.addStretch(1)
        return w

    def _build_engine_choice_card(self, v):
        """Settings ▸ Advanced ▸ Game engine: Automatic, the revision this
        launcher pins and moves to with each update, or another published
        one the player chooses (bol.engine_arch.chosen_rev)."""
        card = card_section(
            v, tr("Game engine"),
            about=tr("Automatic plays with the engine this version of BedrockOnLinux was made with, and moves to the next one with each update. Choose another published engine to try a newer one before it is the default, or to go back to an older one. It is downloaded at the next PLAY and checked against the SHA-256 published with it."))
        row = QHBoxLayout()
        engine_label = QLabel(tr("Engine:"))
        row.addWidget(engine_label)
        combo = SettingComboBox()
        engine_label.setBuddy(combo)
        combo.setToolTip(tr("Find engines asks GitHub which ones are published."))
        self.engine_rev_combo = combo
        self._fill_engine_choices(None)
        combo.currentIndexChanged.connect(self._save_engine_rev)
        row.addWidget(combo, 1)
        find = btn(tr("Find engines"), self._find_engines, kind="ghost", w=112,
                   h=30)
        self.engine_find_btn = find
        row.addWidget(find)
        card.addLayout(row)
        # What Find engines found, under the button that was clicked: the
        # status line next to PLAY, where it went, is not on this page.
        found = QLabel("")
        found.setWordWrap(True)
        found.setTextFormat(Qt.PlainText)
        found.setTextInteractionFlags(Qt.TextSelectableByMouse)
        found.hide()
        self.engine_find_note = found
        card.addWidget(found)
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
        if rev == engine_arch.COMMUNITY:
            return cachyos.NAME
        prefix = "wow64-archs-"
        return rev[len(prefix):] if rev.startswith(prefix) else rev

    def _fill_engine_choices(self, engines):
        """Automatic, the community engine where it can run (#532), then
        each published engine but the pinned one (it is Automatic), newest
        first; the chosen one stays listed when GitHub has not been asked or
        no longer has it."""
        combo = self.engine_rev_combo
        chosen = engine_arch.chosen_rev(self.settings, environ={})
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(
                tr("Automatic — {engine} (recommended)",
                   engine=self._engine_name(WINEGDK_BUILD_REV)), "")
            listed = set()
            if cachyos.problem() is None:
                combo.addItem(tr("{engine} — community build",
                                 engine=cachyos.NAME), engine_arch.COMMUNITY)
                combo.setItemData(combo.count() - 1,
                                  "https://github.com/" + cachyos.REPO,
                                  Qt.ItemDataRole.ToolTipRole)
                listed.add(engine_arch.COMMUNITY)
            for item in engines or ():
                if item["pinned"]:
                    continue
                name = self._engine_name(item["rev"])
                if item["newer"] and item["date"]:
                    label = tr("{engine} — newer than this version's, "
                               "published {date}", engine=name,
                               date=item["date"])
                elif item["newer"]:
                    label = tr("{engine} — newer than this version's",
                               engine=name)
                elif item["date"]:
                    label = tr("{engine} — older, published {date}",
                               engine=name, date=item["date"])
                else:
                    label = tr("{engine} — older", engine=name)
                combo.addItem(label, item["rev"])
                combo.setItemData(combo.count() - 1, item["rev"],
                                  Qt.ItemDataRole.ToolTipRole)
                listed.add(item["rev"])
            if chosen and chosen not in listed:
                combo.addItem(
                    tr("{engine} — chosen, not published any more",
                       engine=self._engine_name(chosen))
                    if engines is not None
                    and chosen != engine_arch.COMMUNITY else
                    tr("{engine} — chosen", engine=self._engine_name(chosen)),
                    chosen)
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
        if chosen == engine_arch.COMMUNITY:
            note.setText(
                "⚠ " + tr("{engine} is a community build, without "
                          "BedrockOnLinux's own Wine patches. It takes "
                          "effect at the next {play}. If Minecraft does not "
                          "start or does not sign in, choose Automatic "
                          "again.",
                          engine=self._engine_name(chosen), play=tr("PLAY")))
            note.setVisible(True)
            return
        note.setText(
            "⚠ " + tr("{engine} is not the engine this version was made "
                      "with. It takes effect at the next {play}. If "
                      "Minecraft does not start or does not sign in, choose "
                      "Automatic again.",
                      engine=self._engine_name(chosen), play=tr("PLAY"))
            if chosen else "")
        note.setVisible(bool(chosen))

    def _say_engines_found(self, text, color=None):
        """Find engines' answer, in the card under its button."""
        found = getattr(self, "engine_find_note", None)
        if not _alive(found):
            return
        found.setText(text)
        found.setStyleSheet(
            f"font-size:11px; color:{color};" if color else "font-size:11px;")
        found.setVisible(bool(text))

    def _find_engines(self):
        from .winegdk import published_engines
        community = (engine_arch.chosen_rev(self.settings, environ={})
                     == engine_arch.COMMUNITY)

        def look(ignore_cache=False):
            engines = published_engines(ignore_cache=ignore_cache)
            if community:
                # PLAY then has its newest release, also for a player who
                # turned the update checks off (bol.netpolicy).
                cachyos.lookup(ignore_cache=ignore_cache)
            return engines
        find = self.engine_find_btn
        find.setEnabled(False)
        find.setText(tr("Looking…"))
        self._say_engines_found("")

        def finish():
            if _alive(find):
                find.setEnabled(True)
                # Its own label, in the player's language: it came back
                # as "Find engines" after each search.
                find.setText(tr("Find engines"))

        def done(engines):
            if not _alive(self) or not _alive(self.engine_rev_combo):
                return
            finish()
            self._fill_engine_choices(engines)
            others = sum(1 for item in engines if not item["pinned"])
            if others == 1:
                found = tr("One other published game engine found.")
            elif others:
                found = tr("{count} other published game engines found.",
                           count=others)
            else:
                found = tr("No other published game engine found.")
            self._say_engines_found(found)

        def failed(message):
            if not _alive(self):
                return
            finish()
            self._say_engines_found(
                tr("Could not list the game engines: {message}",
                   message=message),
                self.theme.red)

        w = Worker(said_plainly(look), ignore_cache=True)
        w.done.connect(done)
        w.failed.connect(failed)
        self._start_worker("engine-list", w)

    def _build_engine_card(self, v):
        """The ARM engine choice: shown only on an ARM computer with 4 KiB
        pages, and only once this launcher pins a published ARM64EC engine
        (bol.engine_arch). Everywhere else there is nothing to choose.

        Automatic is the ARM engine wherever nothing keeps it from running,
        a failure of its own to create the Wine prefix included (#455), and
        no Wine prefix made by the x86-64 engine is there already (#442)."""
        if not engine_arch.offered():
            return None
        hard = engine_arch.problem(environ={}, failures=False)
        # ``hard`` is bol.engine_arch's own words, which the command line
        # says too.
        engine = card_section(
            v, tr("ARM engine"), hard,
            about=None if hard else tr(
                "With the ARM engine, Wine and the graphics run natively on "
                "this ARM computer, and FEX-Emu translates only the game. "
                "With the x86-64 engine, all of it runs through the x86-64 "
                "emulator. Automatic takes the ARM engine for a new setup, "
                "and keeps the x86-64 engine for a Wine prefix the x86-64 "
                "engine already made. The x86-64 engine also takes over when "
                "the ARM one cannot create the Wine prefix."))
        row = QHBoxLayout()
        engine_label = QLabel(tr("Engine:"))
        row.addWidget(engine_label)
        combo = SettingComboBox()
        engine_label.setBuddy(combo)
        combo.setToolTip(tr("Takes effect at the next {play}, which "
                            "downloads the engine the first time.",
                            play=tr("PLAY")))
        self.engine_arch_combo = combo
        self._fill_engine_arch_choices()
        combo.currentIndexChanged.connect(self._save_engine_arch)
        row.addWidget(combo, 1)
        retry = btn(tr("Try the ARM engine again"), self._retry_arm_engine,
                    kind="ghost", w=190, h=30)
        self.engine_arch_retry_btn = retry
        row.addWidget(retry)
        engine.addLayout(row)
        note = QLabel("")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{self.theme.gold}; font-size:11px;")
        self.engine_arch_note = note
        engine.addWidget(note)
        self._update_engine_arch_note()
        return combo

    def _fill_engine_arch_choices(self):
        combo = self.engine_arch_combo
        automatic = engine_arch.automatic(environ={})
        chosen = engine_arch.chosen(self.settings, environ={})
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(
                tr("Automatic — {engine}",
                   engine=tr("ARM engine")
                   if automatic == engine_arch.ARM64EC
                   else tr("x86-64 engine")),
                engine_arch.AUTO)
            combo.addItem(tr("ARM engine (experimental)"),
                          engine_arch.ARM64EC)
            combo.addItem(tr("x86-64 engine (emulated)"), engine_arch.X86_64)
            # It cannot run here: nothing to choose, but one already chosen
            # can still be left.
            if (engine_arch.problem(environ={}, failures=False)
                    and chosen != engine_arch.ARM64EC):
                combo.model().item(1).setEnabled(False)
            combo.setCurrentIndex(max(combo.findData(chosen), 0))
        finally:
            combo.blockSignals(False)

    def _save_engine_arch(self, index):
        choice = self.engine_arch_combo.itemData(index) or engine_arch.AUTO
        self.settings = load_settings()
        if choice == engine_arch.AUTO:
            self.settings.pop(engine_arch.SETTING, None)
        else:
            self.settings[engine_arch.SETTING] = choice
        save_settings(self.settings)
        if choice == engine_arch.ARM64EC:
            # Choosing it is trying it again.
            engine_arch.forget_arm_failure()
            self._fill_engine_arch_choices()
        self._update_engine_arch_note()

    def _retry_arm_engine(self):
        # Trying it again is choosing it: Automatic keeps the x86-64 engine
        # once that one has made the Wine prefix.
        engine_arch.forget_arm_failure()
        combo = self.engine_arch_combo
        arm = combo.findData(engine_arch.ARM64EC)
        if combo.currentIndex() != arm:
            combo.setCurrentIndex(arm)   # saved by _save_engine_arch
        self._fill_engine_arch_choices()
        self._update_engine_arch_note()

    def _update_engine_arch_note(self):
        note = getattr(self, "engine_arch_note", None)
        if not _alive(note):
            return
        failure = engine_arch.failure_problem()
        note.setText(f"⚠ {failure}" if failure else "")
        note.setVisible(bool(failure))
        retry = getattr(self, "engine_arch_retry_btn", None)
        if _alive(retry):
            retry.setVisible(bool(failure))

    def _build_storage_card(self, v):
        storage = card_section(v, tr("Storage"),
            about=tr("Everything the launcher keeps is in this folder: its settings and logs, the engine, the Minecraft versions it downloaded and your worlds. Changing it requires a restart."))

        path_row = QHBoxLayout()
        path_row.setSpacing(8)
        self.loc_label = QLineEdit(get_install_location())
        self.loc_label.setReadOnly(True)
        self.loc_label.setFixedHeight(34)
        self.loc_label.setStyleSheet("font-family: monospace; font-size: 12px;")
        path_row.addWidget(self.loc_label, 1)
        browse_btn = btn(tr("Browse…"), self._do_browse_location, kind="ghost", h=34)
        browse_btn.setMinimumWidth(96)
        path_row.addWidget(browse_btn)
        storage.addLayout(path_row)

        foot_row = QHBoxLayout()
        foot_row.setSpacing(8)
        self.free_space_label = QLabel("")
        self.free_space_label.setObjectName("Muted")
        foot_row.addWidget(self.free_space_label, 1, Qt.AlignVCenter)
        self._refresh_free_space()

        self.copy_loc_btn = btn(tr("Copy"), self._copy_install_path, kind="ghost", h=30)
        self.copy_loc_btn.setMinimumWidth(72)
        open_btn = btn(tr("Open"), self._open_install_folder, kind="ghost", h=30)
        open_btn.setMinimumWidth(72)
        reset_btn = btn(tr("Reset"), self._do_reset_location, kind="flat", h=30)
        reset_btn.setMinimumWidth(72)
        foot_row.addWidget(self.copy_loc_btn)
        foot_row.addWidget(open_btn)
        foot_row.addWidget(reset_btn)
        storage.addLayout(foot_row)

        self.loc_status_label = QLabel("")
        self.loc_status_label.setStyleSheet(f"color:{self.theme.gold};")
        self.loc_status_label.hide()
        storage.addWidget(self.loc_status_label)

    def _set_loc_status(self, text: str):
        self.loc_status_label.setText(text)
        self.loc_status_label.setVisible(bool(text))

    def _refresh_free_space(self):
        try:
            p = Path(self.loc_label.text())
            check_p = p if p.exists() else p.parent
            free = shutil.disk_usage(check_p).free
            self.free_space_label.setText(tr("{size} free on this drive", size=self._fmt_size(free)))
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
        if _alive(getattr(self, "copy_loc_btn", None)):
            self.copy_loc_btn.setText(tr("Copied"))
            QTimer.singleShot(
                1200,
                lambda: _alive(self.copy_loc_btn) and self.copy_loc_btn.setText(tr("Copy")),
            )

    def _open_install_folder(self):
        self.open_target(self.loc_label.text())

    def _relocate_blocked(self):
        if self.ui_state.get("launch_active") or _mc_running():
            self.warn_box(
                tr("Minecraft is running"),
                tr("Close Minecraft first before changing the game files location."))
            return True
        if self.ui_state.get("busy"):
            self.warn_box(
                tr("Operation in progress"),
                tr("Wait for the current preparation task to finish before "
                   "changing the game files location."))
            return True
        return False

    def _do_browse_location(self):
        if self._relocate_blocked():
            return
        if not is_relocation_allowed():
            self.error_box(
                tr("Relocation disabled"),
                tr("BOL_HOME is set in the environment. The location cannot "
                   "be changed via the GUI."))
            return
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Choose a folder for BedrockOnLinux's files"))
        if not chosen:
            return
        old_dir = Path(get_install_location())
        new_dir = Path(chosen).expanduser()
        if paths_overlap(old_dir, new_dir):
            if old_dir.resolve() == new_dir.resolve():
                return
            self.error_box(
                tr("Invalid location"),
                tr("The new location can't be inside the current location "
                   "(or the other way around). Choose a separate folder."))
            return

        warning_msg = tr(
            "Game Location Change\n\nCurrent location: {old}\nNew location: "
            "{new}\n\nYour worlds, saves, settings, and login tokens will be "
            "moved.\nThe game engine will be re-downloaded for "
            "compatibility.\n\nProceed with relocation?",
            old=str(old_dir), new=str(new_dir))
        if not self.question_box(tr("Confirm Relocation"), warning_msg):
            return

        existing_data = any((new_dir / item).exists() for item in DIRS_TO_MOVE + FILES_TO_MOVE)
        if existing_data and not self.question_box(
                tr("Existing data detected"),
                tr("The new location already contains user data. Proceeding "
                   "will overwrite matching folders (backed up with .old). "
                   "Continue?")):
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
            self.error_box(tr("Could not check free space"), str(e))
            return
        if total_size > free_space:
            self.error_box(
                tr("Not enough free space"),
                tr("The new location has {free} free, but you need {need}.",
                   free=self._fmt_size(free_space),
                   need=self._fmt_size(total_size)))
            return

        self.ui_state["busy"] = True
        self._set_loc_status(tr("Moving user data…"))

        def work():
            with prefix_operation_lock("relocate user data"):
                migrate_data(old_dir, new_dir)

        w = Worker(work)

        def ok(_r):
            self.ui_state["busy"] = False
            self._set_loc_status("")
            self.loc_label.setText(str(new_dir))
            self._refresh_free_space()
            self.info_box(
                tr("Relocation Successful"),
                tr("User data moved successfully. The engine will be "
                   "re-downloaded on the next start. The launcher will now "
                   "restart."))
            self.relaunch_app()

        def fail(msg):
            self.ui_state["busy"] = False
            self._set_loc_status("")
            self.error_box(tr("Relocation Error"),
                           tr("Could not relocate user data:\n{message}",
                              message=msg))

        w.done.connect(ok)
        w.failed.connect(fail)
        self._start_worker("relocate", w)

    def _do_reset_location(self):
        if self._relocate_blocked():
            return
        if not is_relocation_allowed():
            self.error_box(
                tr("Relocation disabled"),
                tr("BOL_HOME is set in the environment. The location cannot "
                   "be reset via the GUI."))
            return
        if get_install_location() == default_install_location():
            return
        if not self.question_box(
                tr("Reset location"),
                tr("Reset to the default location ({path})?\n\nThis only "
                   "clears the saved preference — it does not move or delete "
                   "any files. Restart required.",
                   path=default_install_location())):
            return
        clear_install_location()
        self.loc_label.setText(default_install_location())
        self._refresh_free_space()
        self.info_box(tr("Reset Complete"),
                      tr("Location reset to default. The launcher will now "
                         "restart."))
        self.relaunch_app()

    def _build_tools_tab(self) -> QWidget:
        w, v = self._settings_tab_layout()

        content = card_section(v, tr("Content"))
        content.addWidget(tool_row(tr("Import content (.mcpack / .mcworld / .mcaddon / .mcskin)…"),
                               self._do_import,
                               tip=tr("Add worlds, resource/behaviour packs, add-ons or skins to Minecraft.")))
        content.addWidget(tool_row(tr("Inject a client DLL…"), self._do_inject,
                               tip=tr("Load a client-side .dll into the running game. Native / AppImage only.")))
        content.addWidget(tool_row(tr("Open Minecraft folder"),
                               lambda: self.open_target(game_content_dir()),
                               tip=tr("Open the folder holding your worlds, templates and screenshots in your file manager.")))

        injector_sec = card_section(v, tr("Injector Settings"))

        self.auto_switch = self._switch(
            tr("Auto-inject client DLL on launch"),
            self.settings.get("injector_auto_enable", False),
            tr("Automatically inject a DLL when Minecraft starts.")
        )
        self.auto_switch.toggled.connect(lambda on: self._save_setting("injector_auto_enable", on))
        injector_sec.addWidget(self.auto_switch)

        mode_layout = QHBoxLayout()
        mode_label = QLabel(tr("DLL load mode:"))
        mode_label.setToolTip(tr("Choose whether to inject a local DLL or download one from a URL."))
        mode_layout.addWidget(mode_label)

        self.dll_mode_combo = SettingComboBox()
        mode_label.setBuddy(self.dll_mode_combo)
        self.dll_mode_combo.addItem(tr("File"), "file")
        self.dll_mode_combo.addItem(tr("Download"), "url")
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

        self.dll_browse_btn = btn(tr("Browse…"), self._do_browse_dll, kind="ghost", h=34)
        self.dll_browse_btn.setMinimumWidth(96)
        dll_layout.addWidget(self.dll_browse_btn)
        injector_sec.addLayout(dll_layout)

        delay_layout = QHBoxLayout()
        delay_label = QLabel(tr("Injection delay (seconds):"))
        delay_label.setToolTip(
            tr("Wait at least this long after the game starts before injecting. Injection also waits for the game's window, so a DLL never loads into a game that has not opened yet."))
        delay_layout.addWidget(delay_label)

        self.delay_spin = SettingSpinBox()
        self.delay_spin.setRange(0, INJECTOR_DELAY_MAX)
        self.delay_spin.setValue(int(self.settings.get("injector_delay", 5)))
        self.delay_spin.valueChanged.connect(lambda val: self._save_setting("injector_delay", val))
        self.delay_spin.setFixedWidth(80)
        self.delay_spin.setFixedHeight(30)
        delay_layout.addWidget(self.delay_spin)
        delay_layout.addStretch(1)
        injector_sec.addLayout(delay_layout)

        self.early_switch = self._switch(
            tr("Inject during the loading screen"),
            self.settings.get("injector_early", False),
            tr("Inject as soon as the delay above has run out, without waiting for the game's window and main menu. For DLLs that change how the game starts up and do nothing once the menu is up. Clients such as Flarial expect the menu and can lose the mouse when injected earlier."))
        self.early_switch.toggled.connect(
            lambda on: self._save_setting("injector_early", on))
        injector_sec.addWidget(self.early_switch)
        injector_sec.addWidget(tool_row(
            tr("Open the DLL's settings folder"), self.open_dll_settings,
            tip=tr(DLL_SETTINGS_TIP)))

        self._update_injector_settings_ui()

        brtx = card_section(
            v, "BetterRTX",
            about=tr("Community ray tracing shaders, installed into the selected Minecraft version. Only presets made for that version are installed; the original shaders are kept and can be restored."))
        brtx.addWidget(tool_row(tr("Install a BetterRTX preset…"),
                                self._do_betterrtx_install,
                                tip=tr("Pick a preset published on bedrock.graphics.")))
        brtx.addWidget(tool_row(tr("Install a .rtpack file…"),
                                self._do_betterrtx_rtpack,
                                tip=tr("Install a BetterRTX pack you downloaded.")))
        brtx.addWidget(tool_row(tr("Restore Minecraft's own ray tracing shaders"),
                                self._do_betterrtx_restore,
                                tip=tr("Remove BetterRTX from the selected Minecraft version.")))

        shortcuts = card_section(v, tr("Shortcuts"))
        shortcuts.addWidget(tool_row(tr("Shortcuts to a game, a version or a profile…"),
                                 self.open_shortcuts,
                                 tip=tr("Make app menu and desktop shortcuts that each start one Minecraft.")))
        shortcuts.addWidget(tool_row(tr("Create direct launch shortcut (skips this window)…"),
                                 self._do_play_shortcut,
                                 tip=tr("Make a desktop/Steam shortcut that starts Minecraft straight away.")))
        shortcuts.addWidget(tool_row(tr("Create isolated Xbox account shortcut…"),
                                 self._do_create_profile_shortcut,
                                 tip=tr("Make a new profile with its own Xbox login, Wine prefix and worlds.")))

        maintenance = card_section(v, tr("Maintenance"))
        try:
            ack_status = gpu_crash_acknowledgement_status()
        except Exception:
            ack_status = None
        if ack_status and ack_status.can_acknowledge:
            self.gpu_ack_btn = tool_row(tr("Acknowledge previous GPU incident…"),
                lambda: self._offer_gpu_ack(ack_status) and self.gpu_ack_btn.hide(),
                danger=True,
                tip=tr("Confirm the previous graphics-driver incident has been checked, so PLAY is unblocked again."))
            maintenance.addWidget(self.gpu_ack_btn)
        maintenance.addWidget(tool_row(
            tr("Report a problem…"), self.open_report,
            tip=tr("Send the launcher's developers what they need to diagnose a problem: your description, system information and logs, with everything personal removed. You see all of it before anything is sent.")))
        maintenance.addWidget(tool_row(tr("Open logs folder"),
                                   lambda: self.open_target(LOGS),
                                   tip=tr("Open the folder with launch and activity logs, useful for bug reports.")))
        maintenance.addWidget(tool_row(tr("Repair (reset Wine prefix)"),
                                   lambda: threading.Thread(target=reset_prefix, daemon=True).start(),
                                   tip=tr("Reset the Wine prefix Minecraft runs in. Fixes most 'won't start' problems; worlds and settings are kept.")))
        maintenance.addWidget(tool_row(tr("Force stop Minecraft"),
                                   lambda: threading.Thread(target=self._kill_wine, daemon=True).start(),
                                   danger=True,
                                   tip=tr("Immediately terminate Minecraft and any Wine processes for this profile.")))

        self.tools_status_label = _ChipLabel("")
        self.tools_status_label.setStyleSheet(f"color:{self.theme.gold};")
        self.tools_status_label.hide()
        v.addWidget(self.tools_status_label)
        v.addStretch(1)
        return w

    def _do_open_editor(self):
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
                tr("No BetterRTX preset is made for this Minecraft version "
                   "yet (its shaders are format {version}; the newest "
                   "presets are made for an older version). Try again after "
                   "BetterRTX updates, or play a Minecraft version a preset "
                   "was made for.", version=version))
            return
        labels = [p["name"] + ("" if p["material_version"] is not None
                               else "  " + tr("(older preset)"))
                  for p in usable]
        header = (tr("Installed now: {preset}", preset=current["installed"])
                  + "\n\n" if current.get("installed") else "")
        label, chosen = OreInputDialog.getItem(
            self, "BetterRTX", header + tr("Preset to install:"), labels, 0,
            False)
        if not chosen:
            return
        preset = usable[labels.index(label)]
        self._betterrtx_job(
            "betterrtx-install", lambda: betterrtx.install_preset(preset),
            lambda _game: self.info_box(
                "BetterRTX",
                tr("{preset} is installed. Use the Ray Traced graphics mode "
                   "in a ray tracing world to see it.",
                   preset=preset["name"])))

    def _do_betterrtx_rtpack(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Install a BetterRTX pack"), "",
            tr("BetterRTX pack") + " (*.rtpack *.zip);;"
            + tr("All files") + " (*.*)")
        if not path:
            return
        self._betterrtx_job(
            "betterrtx-install", lambda: betterrtx.install_rtpack(path),
            lambda _game: self.info_box(
                "BetterRTX",
                tr("{preset} is installed.", preset=Path(path).stem)))

    def _do_betterrtx_restore(self):
        self._betterrtx_job(
            "betterrtx-restore", betterrtx.restore,
            lambda changed: self.info_box(
                "BetterRTX",
                tr("Minecraft's own ray tracing shaders are back.") if changed
                else tr("BetterRTX is not installed in this Minecraft "
                        "version.")))

    def _do_import(self, files=None):
        if not files:
            pick_paths(self, tr("Import Minecraft content"),
                       tr("Minecraft content") + " (*.mcpack *.mcaddon "
                       "*.mcworld *.mctemplate *.mcskin *.zip);;"
                       + tr("Minecraft for Windows UWP package")
                       + " (*.appx *.msix *.appxbundle *.msixbundle);;"
                       + tr("All files") + " (*.*)",
                       self._do_import)
            return
        self.tools_status_label.setText(tr("Importing…"))
        from .gui_content import import_problem, import_summary  # noqa: PLC0415

        def work():
            done, errs = [], []
            for f in files:
                try:
                    done.extend(import_content(f))
                except Exception as e:
                    errs.append(import_problem(f, e))
            return done, errs, bool(done) and _mc_running()

        def finished(result):
            done, errs, running = result
            self.tools_status_label.setText("")
            if any(item.startswith("Minecraft build:") for item in done):
                self.refresh_versions()
            self.info_box(tr("Import"), import_summary(done, errs, running))

        def failed(message):
            self.tools_status_label.setText("")
            self.error_box(tr("Import"), tr("Could not import:\n{message}",
                                            message=message))

        w = Worker(work)
        w.done.connect(finished)
        w.failed.connect(failed)
        self._start_worker("import", w)

    def _do_inject(self):
        if not _mc_running():
            log_game_not_found()
            self.warn_box(
                tr("DLL injector"),
                tr("Start Minecraft first and wait for the main menu, then "
                   "inject."))
            return
        last = self.settings.get("injector_dll") or ""
        dll, _ = QFileDialog.getOpenFileName(
            self, tr("Choose a client .dll to inject"),
            str(Path(last).parent) if last else "",
            tr("Client DLL") + " (*.dll);;" + tr("All files") + " (*.*)")
        if not dll:
            return
        self.tools_status_label.setText(tr("Injecting…"))

        def work():
            return run_injector(dll)

        def finished(name):
            # Written here rather than in work(): _save_setting reloads and
            # reassigns self.settings, which the GUI thread reads.
            self._save_setting("injector_dll", dll)
            self.tools_status_label.setText("")
            self.info_box(
                tr("DLL injector"),
                tr("Injected {name} into Minecraft. ✓\n\n(Native / AppImage "
                   "only — not inside the Flatpak sandbox.)", name=name))

        def failed(msg):
            self.tools_status_label.setText("")
            self.error_box(tr("DLL injector"),
                           tr("Couldn't inject:\n{message}", message=msg))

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
        dll, _ = QFileDialog.getOpenFileName(
            self, tr("Choose a client .dll to inject"),
            str(Path(last).parent) if last else "",
            tr("Client DLL") + " (*.dll);;" + tr("All files") + " (*.*)")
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
            self.error_box(tr("DLL settings"),
                           tr("Could not make the settings folder:\n{error}",
                              error=error))
            return
        if folder is None:
            self.info_box(
                tr("DLL settings"),
                tr("Play once first: client DLLs keep their settings in the "
                   "game's Wine prefix, which the first launch creates."))
            return
        self._open_folder(folder)

    def _update_injector_settings_ui(self):
        is_url = self.dll_mode_combo.currentData() == "url"
        self.dll_browse_btn.setVisible(not is_url)
        if is_url:
            self.dll_input.setPlaceholderText("https://example.com/client.dll")
        else:
            self.dll_input.setPlaceholderText(tr("Path to client.dll"))

    def _do_create_profile_shortcut(self):
        name, ok = OreInputDialog.getText(
            self, tr("New profile"),
            tr("Profile name (each profile has its own Xbox sign-in, worlds "
               "and settings):"),
            validate=self._profile_name_refusal)
        if not ok or not name:
            return
        try:
            require_profile_shortcuts_supported()
            profile = create_profile(name)
            shortcut = write_profile_shortcut(name, profile_dir=profile)
            command = profile_launch_command(profile)
        except Exception as exc:
            self.error_box(tr("New profile"), str(exc))
            return
        self.info_box(
            tr("Profile created"),
            tr("Created:\n{profile}\n\nDesktop shortcut:\n{shortcut}\n\n"
               "Add that shortcut as a non-Steam game for the matching Steam "
               "user.\n\nDirect command:\n{command}", profile=str(profile),
               shortcut=str(shortcut), command=command))

    def _do_play_shortcut(self):
        try:
            require_shortcuts_supported()
            shortcut = write_play_shortcut()
            command = play_launch_command()
            pending = direct_launch_readiness()
        except Exception as exc:
            self.error_box(tr("Direct launch shortcut"), str(exc))
            return
        message = tr(
            "Created:\n{shortcut}\n\nIt starts Minecraft straight away, with "
            "no launcher window. Add it to Steam with “Add a Non-Steam "
            "Game”.\n\nDirect command:\n{command}", shortcut=str(shortcut),
            command=command)
        if pending:
            # bol.launch's own words, which the command line says too.
            message += ("\n\n" + tr("Still to do in the launcher:") + "\n• "
                        + "\n• ".join(pending))
        self.info_box(tr("Direct launch shortcut"), message)

    # ------------------------------------------------------------ changelog page
    def _build_changelog(self) -> QWidget:
        page = QFrame(); page.setObjectName("SubPageWrap")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header_band = QFrame()
        header_band.setObjectName("ContentHeaderBand")
        head = QHBoxLayout(header_band)
        head.setContentsMargins(24, 16, 24, 14)
        head.setSpacing(12)
        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(3)
        page_title = QLabel(tr("What's New"))
        page_title.setObjectName("Title")
        title_col.addWidget(page_title)
        sub = QLabel(tr("Release notes for Minecraft and BedrockOnLinux."))
        sub.setObjectName("Muted")
        sub.setWordWrap(True)
        title_col.addWidget(sub)
        head.addLayout(title_col, 1)
        news_icon = QLabel()
        news_icon.setPixmap(make_news_pixmap(scale=3))
        head.addWidget(news_icon, 0, Qt.AlignRight | Qt.AlignVCenter)
        outer.addWidget(header_band)

        self.changelog_tabs = OreTabWidget()
        self.changelog_tabs.setObjectName("StandaloneTabs")
        outer.addWidget(self.changelog_tabs, 1)

        def _wrap_log_view(view: QTextBrowser) -> QWidget:
            box = QWidget()
            lay = QVBoxLayout(box)
            lay.setContentsMargins(24, 14, 24, 20)
            lay.setSpacing(0)
            lay.addWidget(view, 1)
            return box

        self.game_changelog_view = enable_smooth_scroll(_guard_links(QTextBrowser()))
        self.launcher_changelog_view = enable_smooth_scroll(_guard_links(QTextBrowser()))
        self._game_changelog_pager = _PagedChangelogController(
            self.game_changelog_view, self._changelog_css)
        self._launcher_changelog_pager = _PagedChangelogController(
            self.launcher_changelog_view, self._changelog_css)
        self.changelog_tabs.addTab(_wrap_log_view(self.game_changelog_view), tr("Game"))
        self.changelog_tabs.addTab(_wrap_log_view(self.launcher_changelog_view), tr("Launcher"))
        self.changelog_tabs.currentChanged.connect(self._on_changelog_tab)
        return page

    def _on_changelog_tab(self, index: int):
        if index == 0 and getattr(self, "_game_changelog_pager", None) is not None:
            self._game_changelog_pager.ensure_rendered()
        elif index == 1 and getattr(self, "_launcher_changelog_pager", None) is not None:
            self._launcher_changelog_pager.ensure_rendered()

    # ------------------------------------------------------------ profiles page
    def _build_profiles_page(self) -> QWidget:
        return ProfilesPage(self)

    def toggle_mods(self):
        if self.mods_page is not None and \
                self.stack.currentWidget() is self.mods_page:
            self._show_page(self.hero_page)
        else:
            if self.mods_page is None:
                from .gui_mods import ModsPage
                self.mods_page = ModsPage(self)
                self.stack.addWidget(self.mods_page)
            self.stack.setCurrentWidget(self.mods_page)
            self._nav_follow_page(self.mods_page)
            self._defer_page_load(self.mods_page, self.mods_page.opened)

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
            self._show_page(self.hero_page)
        else:
            self.stack.setCurrentWidget(self.profiles_page)
            self._nav_follow_page(self.profiles_page)
            self._defer_page_load(
                self.profiles_page,
                lambda: self.profiles_page.refresh_async(force=False))

    def refresh_profiles(self):
        self.profiles_page.refresh()

    def _switch_profile_row(self, path):
        if self._switch_profile_target(path):
            self.toggle_profiles()

    def _rename_profile_row(self, name, is_active):
        if is_active and (self.ui_state.get("launch_active") or self.ui_state.get("busy")):
            self.warn_box(tr("Rename profile"),
                tr("This window's profile cannot be renamed while Minecraft "
                   "or a task is running in it."))
            return
        new_name, ok = OreInputDialog.getText(
            self, tr("Rename profile"),
            tr("New name for “{name}”:", name=name),
            validate=lambda text: self._profile_name_refusal(
                text, renaming=name))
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
            self.error_box(tr("Rename profile"), str(exc))

    def _delete_profile_row(self, name, is_active):
        if is_active:
            self.warn_box(tr("Delete profile"),
                          tr("This window's profile cannot be deleted."))
            return
        if not self.question_box(tr("Delete profile"),
                tr("Delete the profile “{name}”?\n\nIts worlds, settings and "
                   "player data are removed for good.", name=name)):
            return
        try:
            delete_profile(name)
            self.refresh_profiles()
        except Exception as exc:
            self.error_box(tr("Delete profile"), str(exc))

    def load_changelogs(self, force=False):
        lab = self.ver_label.text() if _alive(getattr(self, "ver_label", None)) else ""
        ui_wants_beta = ("BETA" in lab) if lab else (self.ui_state.get("edition") == "preview")

        need_game = force or (not self._changelog_loaded) or (self._changelog_game_beta != ui_wants_beta)
        need_launcher = force or (not self._changelog_launcher_loaded)
        if not need_game and not need_launcher:
            self._on_changelog_tab(self.changelog_tabs.currentIndex())
            return

        self._changelog_loaded = True
        self._changelog_req_id += 1
        req_id = self._changelog_req_id

        from .config import SELF_REPO
        loading_body = f"<i class='empty'>{html.escape(tr('Loading…'))}</i>"

        def error_body(e):
            return (
                f"<b>Could not load changelog.</b><div class='release-date' "
                f"style='text-transform:none;margin-top:6px;'>{html.escape(str(e))}</div>"
            )

        if need_game:
            self._changelog_game_beta = ui_wants_beta
            self._game_changelog_pager.set_message(loading_body)

            def _fetch_game_chunks(wants_beta=ui_wants_beta):
                data = mc_releases(fetch_all=False)
                return self._build_game_changelog_chunks(data, wants_beta)

            def _on_game_done(chunks, rid=req_id):
                if not (_alive(self) and _alive(self.game_changelog_view)):
                    return
                if rid != self._changelog_req_id:
                    return
                self._game_changelog_pager.set_chunks(
                    chunks, defer_if_hidden=(self.changelog_tabs.currentIndex() != 0))

            def _on_game_fail(e, rid=req_id):
                if not (_alive(self) and _alive(self.game_changelog_view)):
                    return
                if rid != self._changelog_req_id:
                    return
                self._changelog_game_beta = None
                self._game_changelog_pager.set_message(error_body(e))

            gw = Worker(said_plainly(_fetch_game_chunks))
            gw.done.connect(_on_game_done)
            gw.failed.connect(_on_game_fail)
            self._start_worker(f"changelog-game-{req_id}", gw)

        if need_launcher:
            self._changelog_launcher_loaded = True
            self._launcher_changelog_pager.set_message(loading_body)

            def _fetch_launcher_chunks():
                rels = gh_releases(SELF_REPO)
                return self._build_launcher_changelog_chunks(rels)

            def _on_launcher_done(chunks, rid=req_id):
                if not (_alive(self) and _alive(self.launcher_changelog_view)):
                    return
                if rid != self._changelog_req_id:
                    return
                self._launcher_changelog_pager.set_chunks(
                    chunks, defer_if_hidden=(self.changelog_tabs.currentIndex() != 1))

            def _on_launcher_fail(e, rid=req_id):
                if not (_alive(self) and _alive(self.launcher_changelog_view)):
                    return
                if rid != self._changelog_req_id:
                    return
                self._changelog_launcher_loaded = False
                self._launcher_changelog_pager.set_message(error_body(e))

            lw = Worker(said_plainly(_fetch_launcher_chunks))
            lw.done.connect(_on_launcher_done)
            lw.failed.connect(_on_launcher_fail)
            self._start_worker(f"changelog-launcher-{req_id}", lw)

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
        h1, h2, h3, h4 {{
            font-size: 14px; font-weight: 700; margin: 12px 0 4px 0; color: {t.fg};
        }}
        h2.release-title {{
            font-size: 17px;
            font-weight: 700;
            color: {t.accent_ink};
            margin: 0 0 2px 0;
        }}
        h2.release-title a {{ color: {t.accent_ink}; text-decoration: none; }}
        div.release-date {{
            font-size: 11.5px;
            font-weight: 600;
            letter-spacing: 0.02em;
            text-transform: uppercase;
            color: {t.sub};
            margin: 0 0 10px 0;
        }}
        p {{ margin: 0 0 8px 0; }}
        ul, ol {{ margin: 2px 0 8px 0; padding-left: 22px; }}
        li {{ margin: 0 0 4px 0; }}
        code {{
            background: {t.card2}; color: {t.accent};
            padding: 1px 5px; font-family: monospace;
        }}
        blockquote {{
            margin: 6px 0; padding: 4px 12px;
            border-left: 3px solid {t.accent};
            color: {t.sub}; background: {t.card2};
        }}
        a {{ color: {t.accent_ink}; }}
        hr {{
            border: none; border-top: 1px solid {t.border};
            margin: 18px 0;
        }}
        i.empty {{ color: {t.sub}; }}
        p.load-more {{
            margin: 14px 0 4px 0;
            color: {t.sub};
            font-size: 12px;
            font-style: italic;
        }}
        """

    def _wrap_changelog_html(self, body_html: str) -> str:
        return f"<html><head><style>{self._changelog_css()}</style></head><body>{body_html}</body></html>"

    @staticmethod
    def _strip_changelog_media(body_html: str) -> str:
        """Remove images and embedded media from API changelog HTML so QTextBrowser
        renders clean, well-aligned text without broken/oversized image blocks."""
        if not body_html:
            return ""
        cleaned = re.sub(
            r"<(figure|picture|video|iframe|svg)\b[^>]*>.*?</\1>",
            "",
            body_html,
            flags=re.IGNORECASE | re.DOTALL,
        )
        cleaned = re.sub(
            r"<(?:img|source|video|iframe)\b[^>]*?/?>",
            "",
            cleaned,
            flags=re.IGNORECASE | re.DOTALL,
        )
        # Collapse empty paragraphs/wrappers left behind by removed images
        cleaned = re.sub(
            r"<p\b[^>]*>(?:\s|&nbsp;|<br\s*/?>)*</p>",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        return cleaned

    @staticmethod
    def _md_to_html(text: str) -> str:
        """Small, dependency-free Markdown → HTML used for release bodies."""
        text = html.escape(text or "")
        # Strip Markdown images ![alt](url) so release notes stay pure text
        text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text)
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

    @classmethod
    def _build_launcher_changelog_chunks(cls, rels) -> list[tuple[str, str, int]]:
        # Launcher versions only: the repository's other releases hold the
        # files it downloads (docs/release-files.md) and the daily test build.
        rels = [rel for rel in rels or []
                if re.fullmatch(r"v\d+(\.\d+)*", rel.get("tag_name") or "")]
        if not rels:
            return []
        chunks: list[tuple[str, str, int]] = []
        for rel in rels:
            tag = rel.get("tag_name", "Unknown")
            name = rel.get("name")
            date = (rel.get("published_at") or "").split("T")[0]
            body = (rel.get("body") or "").strip()
            url = _href(rel.get("html_url"))
            title = f"{tag} — {name}" if name and name != tag else tag
            title_html = f'<a href="{url}">{html.escape(title)}</a>' if url else html.escape(title)
            header_html = (
                f"<h2 class='release-title'>{title_html}</h2>"
                f"<div class='release-date'>{html.escape(date)}</div>"
            )
            chunks.append(("block", header_html, 3))
            if body:
                chunks.extend(_split_html_to_chunks(cls._md_to_html(body)))
            chunks.append(("block", "<hr>", 1))
        return chunks

    @classmethod
    def _build_game_changelog_chunks(cls, data, ui_wants_beta: bool) -> list[tuple[str, str, int]]:
        articles = []
        for art in (data or {}).get("articles", []):
            title = art.get("title", "Unknown Release")
            if not ("bedrock" in title.lower() or "beta" in title.lower() or "preview" in title.lower()):
                continue
            is_beta = "beta" in title.lower() or "preview" in title.lower()
            if is_beta == ui_wants_beta:
                articles.append(art)
        articles = articles[:40]
        if not articles:
            return []
        chunks: list[tuple[str, str, int]] = []
        for art in articles:
            title = art.get("title", "Unknown Release")
            is_beta = "beta" in title.lower() or "preview" in title.lower()
            title = format_display_version(title, is_beta)
            date = (art.get("updated_at") or "").split("T")[0]
            body = cls._strip_changelog_media(art.get("body") or "")
            url = _href(art.get("html_url"))
            title_html = f'<a href="{url}">{html.escape(title)}</a>' if url else html.escape(title)
            header_html = (
                f"<h2 class='release-title'>{title_html}</h2>"
                f"<div class='release-date'>{html.escape(date)}</div>"
            )
            chunks.append(("block", header_html, 3))
            if body:
                chunks.extend(_split_html_to_chunks(body))
            chunks.append(("block", "<hr>", 1))
        return chunks

    def _render_launcher_changelog_html(self, rels) -> str:
        chunks = self._build_launcher_changelog_chunks(rels)
        if not chunks:
            return self._wrap_changelog_html("<i class='empty'>No releases found.</i>")
        return self._wrap_changelog_html(_join_changelog_batch(chunks))

    def _render_game_changelog_html(self, data) -> str:
        if not _alive(self) or not _alive(self.ver_label):
            return ""
        lab = self.ver_label.text()
        ui_wants_beta = "BETA" in lab if lab else False
        chunks = self._build_game_changelog_chunks(data, ui_wants_beta)
        if not chunks:
            return self._wrap_changelog_html("<i class='empty'>No releases found.</i>")
        return self._wrap_changelog_html(_join_changelog_batch(chunks))

    # ------------------------------------------------------------ network
    def _start_network(self):
        """Everything the window fetches by itself, once it is allowed to."""
        if self._network_started:
            return
        self._network_started = True
        saved_ver = str(self.settings.get("mc_version") or "").strip()
        QTimer.singleShot(0, lambda: self.refresh_hero_artwork(saved_ver))
        QTimer.singleShot(60, self.refresh_versions)
        QTimer.singleShot(140, self._verify_xbox_session)
        QTimer.singleShot(220, self.check_for_update_async)
        QTimer.singleShot(280, lambda: self._sync_account_avatar(fetch=True))
        QTimer.singleShot(340, self._load_edition_logos)
        if (self.settings.get("home_featured", _HOME_FEATURED_DEFAULT)
                and self._checked_edition_id() in ("release", "preview")
                and _alive(getattr(self, "featured", None))):
            QTimer.singleShot(550, self.featured.load)
        QTimer.singleShot(4000, self._warm_server_browser)

    def _warm_server_browser(self):
        """The pictures and player counts of the game's Servers page."""
        if _alive(self) and self._checked_edition_id() in ("release",
                                                           "preview"):
            serverbrowser.warm_up(self.settings)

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

    def open_target(self, target) -> bool:
        """Open a folder or a link on the desktop (bol.opener).

        When nothing on this computer can, the window says so under its
        title bar, where every page shows it. The status line next to PLAY
        is not on screen from Settings or any other page with these buttons.
        """
        return opener.open_target(
            target, say=lambda text: self._say_unopened(text, target))

    def _say_unopened(self, text, target):
        """The strip for a folder or a link nothing could open: the
        sentence, selectable, and a button that copies the path."""
        old = getattr(self, "_unopened_bar", None)
        if _alive(old):
            old.setParent(None)
            old.deleteLater()
        bar, row = self._banner(text, self.theme.gold)
        label = bar.findChild(QLabel)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        copy = btn(tr("Copy"), kind="flat", w=80, h=30)

        def copied():
            QApplication.clipboard().setText(str(target))
            copy.setText(tr("Copied"))
        copy.clicked.connect(copied)
        row.addWidget(copy)
        row.addWidget(btn(tr("Close"),
                          lambda: (bar.setParent(None), bar.deleteLater()),
                          kind="flat", w=80, h=30))
        self._unopened_bar = bar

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
        w, v = self._settings_tab_layout()

        updates = card_section(
            v, tr("Updates and data fixes"),
            about=tr("The launcher can look for its own updates and for a small signed data file: fixes for new Minecraft builds, replacement components and incident notices, without a new release."))
        row = QHBoxLayout()
        check_label = QLabel(tr("Check for updates:"))
        row.addWidget(check_label)
        self.network_mode_combo = SettingComboBox()
        check_label.setBuddy(self.network_mode_combo)
        for key in netpolicy.MODES:
            self.network_mode_combo.addItem(tr(netpolicy.MODE_LABELS[key]), key)
            self.network_mode_combo.setItemData(
                self.network_mode_combo.count() - 1,
                tr(netpolicy.MODE_HELP[key]), Qt.ToolTipRole)
        current = netpolicy.mode(self.settings)
        if current is None:
            self.network_mode_combo.setPlaceholderText(tr("Not chosen yet"))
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
        channel_label = QLabel(tr("Release channel:"))
        row.addWidget(channel_label)
        self.update_channel_combo = SettingComboBox()
        channel_label.setBuddy(self.update_channel_combo)
        self.update_channel_combo.addItem(tr("Stable"), "stable")
        self.update_channel_combo.addItem(tr("Pre-release"), "prerelease")
        self.update_channel_combo.setCurrentIndex(
            1 if netpolicy.channel(self.settings) == "prerelease" else 0)
        self.update_channel_combo.setToolTip(
            tr("Pre-release also offers versions published for testing before they become the stable release."))
        self.update_channel_combo.currentIndexChanged.connect(
            lambda i: self._save_setting(
                netpolicy.CHANNEL_SETTING,
                self.update_channel_combo.itemData(i)))
        row.addWidget(self.update_channel_combo)
        row.addStretch(1)
        updates.addLayout(row)

        self.check_update_btn = tool_row(
            tr("Check now"), lambda: self.check_for_update_async(manual=True))
        updates.addWidget(self.check_update_btn)
        self.update_check_result = QLabel("")
        self.update_check_result.setWordWrap(True)
        self.update_check_result.setStyleSheet(
            f"color:{self.theme.sub}; font-size:12px; font-weight:600;")
        self.update_check_result.hide()
        updates.addWidget(self.update_check_result)
        self.network_status = QLabel()
        self.network_status.setWordWrap(True)
        self.network_status.setObjectName("Muted")
        updates.addWidget(self.network_status)
        # Filled when the tab is opened: naming the install kind asks the
        # package database, which is not worth doing for every window.

        proxy_sec = card_section(
            v, tr("Network proxy"),
            about=tr("Automatically detect and use a local network proxy for downloads, sign-in and online requests. Improves access speed in network-restricted regions."))
        self.auto_proxy_switch = self._switch(
            tr("Auto-detect and use local network proxy"),
            proxy.enabled(self.settings),
            tr("Checks desktop proxy settings (GNOME/KDE) and common local proxy ports when no proxy environment variable is set. Takes effect immediately."))
        self.auto_proxy_switch.toggled.connect(self._set_auto_detect_proxy)
        proxy_sec.addWidget(self.auto_proxy_switch)
        self.proxy_status = QLabel()
        self.proxy_status.setWordWrap(True)
        self.proxy_status.setObjectName("Muted")
        proxy_sec.addWidget(self.proxy_status)

        hosts = card_section(
            v, tr("What the launcher connects to"),
            tr("The complete list. Only the first group happens by itself, and only if you allow it above."))
        listing = QLabel(netpolicy.disclosure_html())
        listing.setTextFormat(Qt.RichText)
        listing.setWordWrap(True)
        listing.setTextInteractionFlags(Qt.TextSelectableByMouse)
        hosts.addWidget(listing)
        v.addStretch(1)
        return w

    @staticmethod
    def _proxy_source_label(source: str) -> str:
        labels = {
            "environment": tr("Environment variable"),
            "gnome": tr("GNOME system proxy"),
            "kde": tr("KDE system proxy"),
            "probe": tr("Local port probe"),
        }
        return labels.get(source, source)

    def _format_proxy_status(self, state, is_enabled: bool) -> str:
        if state is not None and state.active:
            if state.source == "environment" and not is_enabled:
                return tr("Using proxy from environment: {address}").format(
                    address=state.address)
            return tr("Active proxy: {address} ({source})").format(
                address=state.address,
                source=self._proxy_source_label(state.source))
        if not is_enabled:
            return tr("Auto-detection is off (direct connection).")
        return tr("No local proxy detected (direct connection).")

    def _set_auto_detect_proxy(self, on: bool):
        self._save_setting(proxy.SETTING, bool(on))
        settings_copy = dict(self.settings)

        def _apply_bg():
            return proxy.apply(settings_copy)

        def _done(state):
            label = getattr(self, "proxy_status", None)
            if _alive(self) and _alive(label):
                label.setText(self._format_proxy_status(state, bool(on)))

        w = Worker(_apply_bg)
        w.done.connect(_done)
        self._start_worker("proxy-detect", w)

    def _refresh_network_status(self):
        label = getattr(self, "network_status", None)
        if not _alive(label):
            return
        settings_snapshot = dict(self.settings)

        def _collect():
            install_desc = _describe_install()
            try:
                state = feed.status()
            except Exception:
                state = {"in_service": False, "serial": None}
            try:
                proxy_state = proxy.apply(settings_snapshot)
            except Exception:
                proxy_state = proxy.current_status()
            return install_desc, state, proxy_state

        def _apply(result):
            if not _alive(self) or not _alive(getattr(self, "network_status", None)):
                return
            install_desc, state, proxy_state = result
            lines = [tr("This install: {install}", install=install_desc)]
            if not state["in_service"]:
                lines.append(tr("Data file: not in service in this build."))
            elif netpolicy.mode(self.settings) == "off":
                lines.append(tr("Data file: ignored (updates are off)."))
            elif state["serial"]:
                lines.append(tr("Data file: {serial}, signature valid.",
                                serial=state["serial"]))
            else:
                lines.append(tr("Data file: none fetched yet."))
            self.network_status.setText("\n".join(lines))
            proxy_label = getattr(self, "proxy_status", None)
            if _alive(proxy_label):
                proxy_label.setText(self._format_proxy_status(
                    proxy_state, proxy.enabled(self.settings)))

        w = Worker(_collect)
        w.done.connect(_apply)
        self._start_worker("network-status", w)

    def _report_rollback(self):
        note = rollback.last_rollback()
        if note and _alive(self) and self.centralWidget() is not None:
            bar, row = self._banner(
                tr("The update to v{version} did not start on this system, "
                   "so v{previous} was put back. Please report it.",
                   version=note.get("from"), previous=note.get("to")),
                self.theme.red)
            row.addWidget(btn(tr("OK"), lambda: bar.setParent(None),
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
                    tr("Open"), lambda _=False, u=url: self.open_target(u),
                    kind="flat", w=64, h=30))
            row.addWidget(btn(
                tr("Dismiss"), lambda _=False, b=bar, k=key:
                self._dismiss_notice(b, k), kind="flat", w=80, h=30))

    def _dismiss_notice(self, bar, key):
        bar.setParent(None)
        self.settings = load_settings()
        kept = [k for k in (self.settings.get("dismissed_notices") or [])
                if k != key][-49:]
        self.settings["dismissed_notices"] = kept + [key]
        save_settings(self.settings)

    # ------------------------------------------------------------ self-update
    def _set_update_check_ui(self, checking: bool, message: str = "",
                             color: Optional[str] = None):
        button = getattr(self, "check_update_btn", None)
        if _alive(button):
            button.setEnabled(not checking)
            button.setText(tr("Checking…") if checking else tr("Check now"))
        result = getattr(self, "update_check_result", None)
        if _alive(result):
            if message:
                tone = color or self.theme.sub
                result.setStyleSheet(
                    f"color:{tone}; font-size:12px; font-weight:600;")
                result.setText(message)
                result.show()
            elif not checking:
                result.hide()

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
                    tr("Check for launcher updates and data fixes?"))
                self._ask_bar = bar
                row.addWidget(btn(tr("Not now"), lambda: bar.setParent(None),
                                  kind="flat", w=80, h=30))
                row.addWidget(btn(
                    tr("Check now"),
                    lambda: (bar.setParent(None),
                             self.check_for_update_async(manual=True)),
                    kind="primary", w=112, h=30))
            return

        if manual:
            self._set_update_check_ui(
                True, tr("Checking for updates…"), self.theme.sub)
            self._update_check_manual = True

        channel = netpolicy.channel(self.settings)

        def work():
            data = feed.refresh() if manual else feed.refresh_if_due()
            return data, check_for_update(channel=channel, raise_errors=manual)

        def done(result):
            if not _alive(self):
                return
            was_manual = manual or bool(getattr(self, "_update_check_manual", False))
            self._update_check_manual = False
            (data_state, _detail), rel = result
            self._refresh_network_status()
            self._show_notices()
            if rel:
                self._show_update_banner(rel)
                if was_manual:
                    self._set_update_check_ui(
                        False,
                        tr("Update available: v{version} (current: v{current})").format(
                            version=rel["version"], current=VERSION),
                        self.theme.green)
            elif was_manual:
                msg = tr("{app} v{version} is up to date.").format(
                    app=PRETTY, version=VERSION)
                if data_state == "updated":
                    msg += " " + tr("Data fixes updated.")
                self._set_update_check_ui(False, msg, self.theme.green)
                self.set_status(msg)
            else:
                self._set_update_check_ui(False)

        def failed(err):
            if not _alive(self):
                return
            was_manual = manual or bool(getattr(self, "_update_check_manual", False))
            self._update_check_manual = False
            if was_manual:
                msg = tr("Update check failed: {error}").format(error=err)
                self._set_update_check_ui(False, msg, self.theme.red)
                self.set_status(msg, self.theme.red)
            else:
                self._set_update_check_ui(False)

        w = Worker(work)
        w.done.connect(done)
        w.failed.connect(failed)
        if not self._start_worker("update-check", w) and manual:
            # An earlier check is already in flight; its done/failed callback
            # will read `_update_check_manual` and report the result inline.
            self._set_update_check_ui(
                True, tr("Checking for updates…"), self.theme.sub)

    def _show_update_banner(self, rel):
        if not _alive(self) or self.centralWidget() is None:
            return
        old = getattr(self, "_update_banner", None)
        if _alive(old):
            old.setParent(None)
            old.deleteLater()
        bar = QFrame(); bar.setObjectName("CardFlat")
        self._update_banner = bar
        h = QHBoxLayout(bar)
        h.setContentsMargins(14, 10, 14, 10)
        lab = QLabel(
            tr("Update available — v{version} (you have v{current})").format(
                version=rel["version"], current=VERSION))
        lab.setStyleSheet(f"color:{self.theme.green_ink}; font-weight:700;")
        h.addWidget(lab)
        h.addStretch(1)
        h.addWidget(btn(tr("Later"), lambda: bar.setParent(None), kind="flat", w=72, h=30))
        h.addWidget(btn(tr("Update now"), lambda: self._run_update(rel, bar), kind="primary", w=116, h=30))
        self._outer.insertWidget(1, bar)

    def _run_update(self, rel, banner):
        banner.setParent(None)
        self.set_status(tr("Updating to v{version}…",
                           version=rel["version"]))
        self._show_bar_busy()

        w = Worker(self_update, rel)
        w.progress.connect(self._update_progress)

        def done(result):
            state, msg = result
            self.end_progress()
            (warn if state == "error" else info)(
                "Launcher update: " + " ".join(msg.split()))
            if state == "ok":
                self.set_status(msg, self.theme.green)
                self._restart_prompt()
                return
            # Why, and what to do about it, in full: the status line has room
            # for its first words, and the banner was gone, so the update
            # looked like a button that does nothing (#566, #568).
            if state == "error":
                failed = tr("The launcher was not updated")
                self.set_status(failed, self.theme.red)
                self._show_update_banner(rel)
                self.error_box(failed, msg)
            else:
                self._show_idle_status(force=True)
                self.info_box(tr("How to update this copy"), msg)

        w.done.connect(done)
        self._start_worker("update", w)

    def _update_progress(self, got, total):
        # The launcher's own download, which read "Downloading Minecraft…"
        # on set_progress (#481).
        self.set_named_progress("update", got, total)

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
            if not self.question_box(
                    tr("Update installed"),
                    tr("Restart now to run the new version?")):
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
        # execv replaces the process: closeEvent never runs, so the edition
        # or version picked in the last 250 ms would be lost.
        self._flush_pending_settings()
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
            if not is_python_script(tgt):
                # Nix gives its scripts the name of the wrapper around them.
                os.execv(tgt, [tgt, "gui"])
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
            on_tab_step=self._controller_step_header_tab,
            primary_item=lambda: self.play_btn,
            rail=self.rail,
            active_rail_item=self._active_rail_item,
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

    def _active_rail_item(self):
        """The left-rail tile representing the currently active destination."""
        page_key = self._page_key()
        if page_key == "settings":
            return getattr(self, "settings_btn", None)
        if page_key == "changelog":
            return getattr(self, "whats_new_btn", None)
        btns = getattr(self, "rail_edition_buttons", None) or {}
        return (btns.get(_rail_edition_id(self._checked_edition_id()))
                or getattr(self, "rail_stable_btn", None))

    _HEADER_TAB_ORDER = (
        "home", "installations", "content", "mods", "profiles", "shortcuts"
    )

    def _controller_step_header_tab(self, step: int):
        """Step across visible top header tabs on LB/RB or Right Stick L/R."""
        cur_key = self._page_key()
        if cur_key in self._STANDALONE_PAGES:
            return
        btns = getattr(self, "rail_buttons", None) or {}
        visible = [
            k for k in self._HEADER_TAB_ORDER
            if k in btns and not btns[k].isHidden()
        ]
        if len(visible) < 2:
            return
        try:
            idx = visible.index(cur_key)
        except ValueError:
            idx = 0
        target_key = visible[(idx + step) % len(visible)]
        target_btn = btns.get(target_key)
        if target_btn is None:
            return
        target_btn.click()
        # The user is now working in the content area: move the ring out of
        # the sidebar, retrying while the (possibly lazy) page fills in.
        nav = getattr(self, "nav", None)
        if nav is None:
            return
        nav.focus_content(
            self.stack.currentWidget(),
            final=nav.move_to_entry if target_key == "home" else None)

    def _controller_back(self):
        """What B does with nothing opened over the window: leave the page
        the user is in, which is what Escape would do with a keyboard."""
        cur = self.stack.currentWidget()
        if self._settings_page is not None and cur is self._settings_page:
            self.toggle_settings()
        elif self._changelog_page is not None and cur is self._changelog_page:
            self.toggle_changelog()
        elif self._profiles_page is not None and cur is self._profiles_page:
            self.toggle_profiles()
        elif self.mods_page is not None and cur is self.mods_page:
            self.toggle_mods()
        elif cur is not self.hero_page:
            self.go_home()

    def _refresh_nav_legend(self):
        legend = getattr(self, "nav_legend", None)
        if legend is None:
            return
        if self._nav_devices and self.nav is not None:
            accent = self.theme.accent_ink
            fg = self.theme.sub
            legend.setText("&nbsp;&nbsp;&nbsp;".join(
                f'<b style="color:{accent};">{key}</b> '
                f'<span style="color:{fg};">{tr(what)}</span>'
                for key, what in NAV_LEGEND
            ))
            legend.show()
        else:
            legend.hide()

    def _on_nav_devices(self, names):
        """A controller was plugged in or unplugged."""
        self._nav_devices = tuple(names)
        self._refresh_nav_legend()
        self._refresh_controller_status()

    def _refresh_controller_status(self):
        """Say in Settings what the controller support is currently doing."""
        label = getattr(self, "controller_status", None)
        if label is None:
            return
        if self.nav is None:
            label.setText(tr("Controller navigation is off."))
        elif self._nav_devices:
            label.setText(tr("Ready — {controllers}",
                             controllers=", ".join(self._nav_devices)))
        else:
            label.setText(tr("Waiting for a controller. One plugged in now "
                             "is picked up without restarting the "
                             "launcher."))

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
        report_button = box.addButton(tr("Report a problem…"),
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
        self._flush_pending_settings()
        if self._java_open():
            # Mojang's launcher does without this window, and this process
            # sees it out, as with "Close the launcher when Minecraft
            # starts".
            self.ui_state["window_gone"] = True
            self.na.stop()
            self._force_close = True
        if self._force_close:
            self._stop_controller_nav()
            self._release_workers()
            event.accept()
            return
        if self.ui_state.get("launch_active"):
            self.warn_box(
                tr("Minecraft is running"),
                tr("Close Minecraft first and wait for the launcher to report that "
                   "it closed. To abort it, use Settings → Tools → Force stop Minecraft."))
            event.ignore()
            return
        installing = self._installations_page
        if self.ui_state.get("busy") or (
                installing is not None and getattr(installing, "_installing", False)):
            self.warn_box(
                tr("Operation in progress"),
                tr("Wait for the current preparation task to finish before closing "
                   "the launcher."))
            event.ignore()
            return
        self.na.stop()
        self._stop_controller_nav()
        self._release_workers(stopping=True)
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
        tr("Continue only after repairing/updating the graphics driver and "
           "rebooting.")
        if status.previous_boot_fault else
        tr("No fatal driver event was detected for this marker. Continue "
           "only after checking why the previous session or machine "
           "stopped."))


def _offer_gpu_incident_acknowledgement(
        window, status, prefix="", title=None, then=None):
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
    message = (prefix + status.message + "\n\n" + instruction + " "
               + tr("Acknowledge now?"))
    if not window.question_box(
            title or tr("Acknowledge previous GPU incident"), message):
        return False
    if acknowledge_gpu_crash():
        if then is not None:
            then()
            return True
        window.info_box(
            tr("GPU safety"),
            tr("The previous-boot incident was acknowledged. PLAY will "
               "still run all current graphics safety checks."))
        return True
    window.error_box(tr("GPU safety"),
                     gpu_crash_acknowledgement_status().message)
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


# ======================================================================
# UI-thread stall watchdog (BOL_DEBUG_STALL=<ms>)
# ======================================================================

_DEBUG_STALL_ENV = "BOL_DEBUG_STALL"
# Keeps the watchdog's timer, thread and app connection alive for the session.
_STALL_WATCH = []


def _dump_thread_stacks(stream):
    """Every thread's stack, the UI thread's first, mid-block.

    ``sys._current_frames`` asked from another thread answers with the
    frames as they are *right now*, so the report lands while the blocking
    call is still on the UI thread's stack rather than after it returned.
    """
    frames = sys._current_frames()
    names = {t.ident: t.name for t in threading.enumerate()}
    main_id = threading.main_thread().ident
    order = [main_id] + [tid for tid in frames if tid != main_id]
    for tid in order:
        frame = frames.get(tid)
        if frame is None:
            continue
        marker = " <== UI" if tid == main_id else ""
        try:
            print(f"--- thread {tid} ({names.get(tid, '')}){marker} ---",
                  file=stream, flush=True)
            traceback.print_stack(frame, file=stream)
        except Exception:
            pass


class _StallWatchdog:
    """Report what the event loop is inside when it stops answering.

    A QTimer on the UI thread beats every 20 ms; a daemon thread compares
    the last beat with now. A gap past the threshold dumps every thread's
    stack -- which is the one thing a timer on that same loop can never
    show: it can only report its own lateness once the blocking call has
    already left the stack. The watchdog's dump is taken while the call is
    still on it.

    Armed by ``BOL_DEBUG_STALL=<ms>`` (a bare value means 120): an opt-in
    profiler, so a normal start pays nothing for it.
    """

    _BEAT_MS = 20
    _REPORT_EVERY_S = 0.25

    def __init__(self, app, threshold_s=0.12, stream=None):
        self._t0 = time.monotonic()
        # Seeded now, not at the first beat: the silence before exec() spins
        # the loop is a slow __init__/show(), which is also worth naming.
        self._beat = self._t0
        self._threshold = threshold_s
        self._stream = stream
        self._stop = threading.Event()
        self._timer = QTimer(app)
        self._timer.setInterval(self._BEAT_MS)
        self._timer.timeout.connect(self._pulse)
        self._thread = None
        app.aboutToQuit.connect(self._stop.set)

    def start(self):
        self._note(
            f"watching; a UI silence over {self._threshold * 1000:.0f} ms "
            "dumps every thread's stack")
        self._timer.start()
        self._thread = threading.Thread(
            target=self._watch, name="bol-stall-watch", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._timer.stop()
        # Wait here for the watch thread to end. It holds this watchdog
        # through its target, so left to end on its own it could drop the
        # last reference itself and free the QTimer and the signal receivers
        # away from the UI thread -- which crashed, or deadlocked a connect()
        # running on the UI thread at that moment.
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)

    def _pulse(self):
        self._beat = time.monotonic()

    def _note(self, message):
        line = (f"[BOL-STALL {time.monotonic() - self._t0:8.3f}s] {message}")
        try:
            print(line, file=self._stream or sys.stderr, flush=True)
        except Exception:
            pass

    def _dump(self):
        _dump_thread_stacks(self._stream or sys.stderr)

    def _watch(self):
        stalled = False
        last_report = 0.0
        last_quiet = 0.0
        while not self._stop.wait(0.02):
            now = time.monotonic()
            quiet = now - self._beat
            if quiet < self._threshold:
                if stalled:
                    self._note(
                        f"UI thread answered after ~{last_quiet * 1000:.0f} ms")
                    stalled = False
                continue
            last_quiet = quiet
            if stalled and now - last_report < self._REPORT_EVERY_S:
                continue
            stalled = True
            last_report = now
            self._note(f"UI thread silent for {quiet * 1000:.0f} ms")
            self._dump()


# Qt warnings that name a painter still alive on a device. Qt prints the
# complaint but never says whose painter it was -- the stack dump does.
_QT_PAINT_MARKERS = ("active painter", "Cannot destroy paint device")


def _install_qt_paint_watch(t0, stream=None):
    """Report painter warnings with the stacks that produced them.

    Returns the handler: qInstallMessageHandler does not own it, so the
    caller keeps the reference for the life of the app.
    """
    previous = [None]
    seen = [0]

    def handler(mode, ctx, message):
        text = str(message)
        if not any(marker in text for marker in _QT_PAINT_MARKERS):
            if previous[0] is not None:
                previous[0](mode, ctx, message)
            else:
                print(text, file=sys.stderr, flush=True)
            return
        seen[0] += 1
        n = seen[0]
        if n <= 3 or n % 50 == 0:
            print(f"[BOL-PAINT {time.monotonic() - t0:8.3f}s] {text} (#{n})",
                  file=stream or sys.stderr, flush=True)
        if n <= 3:
            # A Python-made painter that outlived its paintEvent is still
            # reachable through gc; an empty list means Qt's own painter is
            # the one stuck, which narrows the search the other way.
            try:
                live = [o for o in gc.get_objects()
                        if isinstance(o, QPainter) and o.isActive()]
                for o in live:
                    dev = o.device()
                    kind = type(dev).__name__ if dev is not None else "?"
                    print(f"    live QPainter on {kind}",
                          file=stream or sys.stderr, flush=True)
                # An exception thrown inside the paintEvent is the usual
                # leak: Python 3.12+'s sys.last_exc pins the traceback --
                # frame -- painter alive forever. Print it so the throwing
                # line is named, not just the device.
                last = getattr(sys, "last_exc", None)
                if last is not None:
                    traceback.print_exception(
                        last, file=stream or sys.stderr)
            except Exception:
                pass
            _dump_thread_stacks(stream or sys.stderr)

    previous[0] = qInstallMessageHandler(handler)
    return handler


def _stall_watch_start(app):
    """Arm the UI stall watchdog when BOL_DEBUG_STALL names a threshold."""
    raw = os.environ.get(_DEBUG_STALL_ENV)
    if raw is None:
        return None
    try:
        threshold_s = max(0.04, float(raw) / 1000.0)
    except (TypeError, ValueError):
        threshold_s = 0.12
    watchdog = _StallWatchdog(app, threshold_s)
    watchdog.start()
    _STALL_WATCH[:] = [watchdog,
                       _install_qt_paint_watch(watchdog._t0)]
    return watchdog


def _finish_play_sessions():
    """Wait for what the last play session still sends in the background:
    the Xbox presence it takes down and its last achievements, each for no
    longer than its own deadline (bol.presence, bol.gameevents).

    Their atexit hooks wait for them too, but the GUI may leave with
    os._exit, which runs none: the presence then stayed up on Xbox Live
    and the last achievements were never sent. The way a stop signal ends
    the process waits for them the same way.
    """
    supervision.finish_play_sessions()


def gui():
    """Launch the PySide6 GUI."""
    from .deps import ensure_gui_deps
    ensure_gui_deps()
    _resolve_gui_display(os.environ)
    _set_process_name(PRETTY)
    # One window per profile: a second start shows the one already open, in
    # this sandbox or another (#440, #453).
    from .shortcuts import START_ENV  # noqa: PLC0415
    claimed = launcherwindow.claim(os.environ.get(START_ENV) or "")
    if claimed is None:
        return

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
    # Armed before the window exists: a slow __init__ or show() is the same
    # silence to the watchdog as a callback that blocks later.
    _stall_watch_start(app)

    try:
        window = MainWindow()
    except Exception as e:
        _desktop_error(f"GUI failed to start ({e}). Use the command line instead.")
        return

    window.show()
    calls = WindowCallBridge()
    calls.show.connect(window.come_forward)
    claimed.serve(calls.show.emit)
    # From the moment it starts quitting, the next start opens its own.
    app.aboutToQuit.connect(claimed.close)
    # Opened by a shortcut that starts its game from the launcher (#392).
    from .gui_shortcuts import start_pending
    start_pending(window)
    rc = app.exec()
    claimed.close()
    # Before the exit below, which may be os._exit and skip atexit.
    _finish_play_sessions()
    # Gracefully stop & wait briefly for any parked background QThreads (e.g.
    # ImageLoader or artwork decode) before Python finalizes module globals.
    # If a blocking network QThread (urllib/Windows Update) is still mid-socket
    # when the user already quit, exit cleanly via os._exit so Py_Finalize
    # never invokes ~QThread() on a live thread (which aborts with core dump).
    if _ORPHAN_WORKERS:
        for w in list(_ORPHAN_WORKERS):
            if hasattr(w, "stop"):
                try:
                    w.stop()
                except Exception:
                    pass
            else:
                try:
                    w.requestInterruption()
                except Exception:
                    pass
        deadline = time.monotonic() + 0.25
        for w in list(_ORPHAN_WORKERS):
            rem_ms = max(1, int((deadline - time.monotonic()) * 1000))
            if w.isRunning():
                w.wait(rem_ms)
        still_running = [w for w in _ORPHAN_WORKERS if w.isRunning()]
        if still_running:
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except Exception:
                pass
            # What bol.__main__ does at exit, which os._exit skips: the
            # update this window installed and was not restarted for. The
            # last thing before leaving, as nothing may be read out of the
            # old .pyz once it is replaced.
            install_waiting()
            os._exit(int(rc or 0))
        _ORPHAN_WORKERS.clear()
