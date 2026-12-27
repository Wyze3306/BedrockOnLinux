"""bol.gui_content — the Add-ons & Maps page: MCPEDL and CurseForge content.

Two tabs. Discover searches the catalogue (bol.catalog) by kind and sort,
and installs a project's file in one click. Library lists every pack and
world the game will find -- installed from here, imported by hand or made
in-game -- and takes them out again, into the launcher's trash.

Every network or disk operation runs in a worker held by
``MainWindow._start_worker``; pictures come from one loader thread that
stops by itself once idle and is started again on demand.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import datetime
import queue
from pathlib import Path

from PySide6.QtCore import QLocale, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizeGrip,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from . import catalog, i18n
from .gui_profiles import ElidedLabel
from .i18n import tr, trn
from .mc_style import (
    OreAsyncImage,
    OreDialogTitleBar,
    OreMessageBox,
    OreScrollArea,
    OreSkeletonCard,
    OreSkeletonRow,
    OreSkeletonText,
    OreTabWidget,
    enable_smooth_scroll,
    fade_in_widget,
    make_block_pixmap,
    make_instant_press,
)
from .navigation import (
    TabShowsFocus,
    card_arrow,
    card_focus_policy,
    card_tab_stop,
)

CARD_WIDTH = 236
THUMB_HEIGHT = 128
ICON_SIZE = 44


# ---------------------------------------------------------------- pictures

class ImageLoader(QThread):
    """Fetch, decode, and pre-scale pictures off the UI thread (zero GUI stall)."""
    loaded = Signal(str, object)
    failed = Signal(str)

    IDLE_SECONDS = 4.0
    MAX_DECODE_W = 480
    MAX_DECODE_H = 270

    def __init__(self, pending: queue.Queue):
        super().__init__()
        self._pending = pending

    def stop(self):
        self.requestInterruption()
        try:
            self._pending.put_nowait(None)
        except Exception:
            pass

    def run(self):
        while not self.isInterruptionRequested():
            try:
                url = self._pending.get(timeout=self.IDLE_SECONDS)
            except queue.Empty:
                return
            if url is None or self.isInterruptionRequested():
                return
            try:
                data = catalog.image(url)
            except Exception:
                data = None
            if not data:
                self.failed.emit(url)
                continue
            img = QImage()
            if not img.loadFromData(data) or img.isNull():
                self.failed.emit(url)
                continue
            if img.width() > self.MAX_DECODE_W or img.height() > self.MAX_DECODE_H:
                img = img.scaled(
                    self.MAX_DECODE_W, self.MAX_DECODE_H,
                    Qt.KeepAspectRatio, Qt.SmoothTransformation,
                )
            self.loaded.emit(url, img)


def _cover(pixmap, width, height, radius=0):
    """``pixmap`` scaled to fill ``width``×``height``, center-cropped (0px Ore UI)."""
    scaled = pixmap.scaled(width, height, Qt.KeepAspectRatioByExpanding,
                           Qt.SmoothTransformation)
    out = QPixmap(width, height)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    painter.drawPixmap((width - scaled.width()) // 2,
                       (height - scaled.height()) // 2, scaled)
    painter.end()
    return out


def _placeholder(width, height, color, text="", radius=0):
    out = QPixmap(width, height)
    out.fill(QColor(color))
    painter = QPainter(out)
    if text:
        font = painter.font()
        font.setBold(True)
        font.setPixelSize(max(12, int(min(width, height) * 0.32)))
        painter.setFont(font)
        painter.setPen(QColor("white"))
        painter.drawText(out.rect(), Qt.AlignCenter, text)
    painter.end()
    return out


def _initials(title):
    words = [w for w in str(title or "?").replace("-", " ").split() if w]
    return "".join(w[0] for w in words[:2]).upper() or "?"


# ---------------------------------------------------------------- formatting

def _two_lines(text, width, chars_per_pixel=1 / 7.2):
    """``text`` cut to what two lines of a card title hold, with an ellipsis.

    A word-wrapped QLabel has no eliding of its own, and a long title
    otherwise spills over the picture above it.
    """
    text = " ".join(str(text or "").split())
    limit = max(12, int(width * chars_per_pixel * 2) - 2)
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0] or text[:limit]
    return cut.rstrip(" -–|:,") + "…"


def _count(n):
    if n is None:
        return ""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 1_000:
        return f"{n / 1_000:.1f}k".replace(".0k", "k")
    return str(n)


def _ago(stamp):
    try:
        when = datetime.datetime.fromisoformat(
            str(stamp).replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    days = (datetime.datetime.now(datetime.timezone.utc) - when).days
    if days < 1:
        return tr("today")
    if days < 2:
        return tr("yesterday")
    if days < 31:
        return trn("{n} day ago", "{n} days ago", days)
    if days < 365:
        return trn("{n} month ago", "{n} months ago", days // 30)
    return trn("{n} year ago", "{n} years ago", days // 365)


def _number(n):
    """``n`` with its thousands grouped the way the player's language does
    ("1 234" in French); Western digits in Arabic, like the rest of it."""
    code = i18n.get_language()
    return QLocale("en" if code == "ar" else code).toString(int(n))


def _kind_count(kind, n):
    """"1,234 add-ons", in the player's language and its plural."""
    shown = _number(n)
    if kind == "maps":
        return trn("{n} map", "{n} maps", n, n=shown)
    if kind == "textures":
        return trn("{n} texture pack", "{n} texture packs", n, n=shown)
    if kind == "skins":
        return trn("{n} skin pack", "{n} skin packs", n, n=shown)
    if kind == "scripts":
        return trn("{n} script", "{n} scripts", n, n=shown)
    return trn("{n} add-on", "{n} add-ons", n, n=shown)


def said_item(item):
    """"behavior pack: Cool", what bol/content.py says it installed, with
    the kind before the colon in the player's language."""
    kind, colon, name = str(item).partition(": ")
    kinds = {
        "world": tr("World"),
        "world template": tr("World template"),
        "behavior pack": tr("Behaviour pack"),
        "resource pack": tr("Resource pack"),
        "skin pack": tr("Skin pack"),
        "Minecraft build": tr("Minecraft build"),
    }
    if not colon or kind not in kinds:
        return str(item)
    return tr("{kind}: {name}", kind=kinds[kind], name=name)


def _byline(item):
    """"by Someone   ·   ⬇ 1.2k   ·   ★ 4.5" under a project's title."""
    return (tr("by {owner}", owner=item.get("author") or "?") + "   ·   "
            + _stats(item))


def _stats(item):
    parts = []
    if item.get("downloads") is not None:
        parts.append(f"⬇ {_count(item['downloads'])}")
    if item.get("rating"):
        parts.append(f"★ {item['rating']:.1f}")
    when = _ago(item.get("updated"))
    if when:
        parts.append(when)
    return "   ·   ".join(parts)


def _chip(text, color=None):
    label = QLabel(text)
    label.setObjectName("Chip")
    style = "font-size:10px; padding:1px 8px;"
    if color:
        style = f"color:{color}; " + style
    label.setStyleSheet(style)
    return label


def _button(text, kind, slot, width=None, height=30, tip=None,
            fit=False):
    """A button; with ``fit`` its ``width`` is only its least width, so a
    translated word longer than the English one is not cut."""
    b = QPushButton(text)
    b.setObjectName(kind)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedHeight(height)
    if width and fit:
        b.setMinimumWidth(width)
        b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    elif width:
        b.setFixedWidth(width)
    if tip:
        b.setToolTip(tip)
    b.clicked.connect(lambda _=False: slot())
    return b


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)


# ---------------------------------------------------------------- cards

class ContentCard(QFrame):
    """One project in the Discover grid."""

    def __init__(self, page, item, width=CARD_WIDTH, thumb_height=None):
        super().__init__()
        self.page = page
        self.item = item
        self.setObjectName("CardFlat")
        self.setCursor(Qt.PointingHandCursor)
        # Enter or Space opens it, as a click does: without a mouse, no
        # add-on could be opened. The grid is one Tab stop, the arrow keys
        # go from card to card; never a click's focus, so a click brings up
        # no outline.
        self.setFocusPolicy(card_focus_policy(page._cards))
        self.setAccessibleName(str(item.get("title") or item.get("slug")
                                   or ""))
        self.setFixedWidth(width)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        # Edge-to-edge 0px Ore-UI async thumbnail frame at the top of the card
        self._thumb_size = (width - 2, thumb_height or
                            min(150, int((width - 2) * 0.56)))
        self.thumb = OreAsyncImage(*self._thumb_size, theme=page.win.theme)
        v.addWidget(self.thumb)
        self.set_image()

        body = QVBoxLayout()
        body.setContentsMargins(10, 8, 10, 10)
        body.setSpacing(4)
        title = QLabel(_two_lines(item.get("title") or item.get("slug"),
                                  width - 22))
        title.setStyleSheet("font-weight:700; font-size:13px;")
        title.setWordWrap(True)
        title.setFixedHeight(36)
        title.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        body.addWidget(title)
        author = QLabel(tr("by {owner}", owner=item.get("author") or "?"))
        author.setObjectName("Muted")
        body.addWidget(author)
        foot = QHBoxLayout()
        foot.setSpacing(6)
        stats = QLabel("   ·   ".join(_stats(item).split("   ·   ")[:2]))
        stats.setObjectName("Muted")
        stats.setStyleSheet("font-size:11px;")
        foot.addWidget(stats)
        foot.addStretch(1)
        self.badge = _chip(tr("✓ Installed"), page.win.theme.accent_ink)
        foot.addWidget(self.badge)
        body.addLayout(foot)
        v.addLayout(body)
        # Deterministic height matching OreSkeletonCard so QGridLayout never
        # compresses rows during fast cache/skeleton swaps.
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFixedSize(width, self._thumb_size[1] + 106)
        self.refresh()

    def set_image(self):
        w, h = self._thumb_size
        url = self.item.get("image")
        title = self.item.get("title") or self.item.get("slug") or ""
        state, pm = self.page.image_state(url, w, h)
        if state == "loaded" and pm is not None:
            self.thumb.set_pixmap(pm, animate=True)
        elif state == "loading":
            self.thumb.set_loading()
        else:
            self.thumb.set_fallback(_initials(title), animate=True)

    def refresh(self):
        self.badge.setVisible(self.item.get("slug") in self.page.installed)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.page.open_details(self.item)
        super().mousePressEvent(event)

    def keyPressEvent(self, event):  # noqa: N802 - Qt override
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if not event.isAutoRepeat():
                self.page.open_details(self.item)
            event.accept()
            return
        if card_arrow(self, self.page._cards, event.key()):
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event):  # noqa: N802 - Qt override
        card_tab_stop(self.page._cards, self)
        super().focusInEvent(event)


class LibraryRow(QFrame):
    """One pack or world in the Library tab."""

    def __init__(self, page, entry):
        super().__init__()
        self.page = page
        self.entry = entry
        self.setObjectName("CardFlat")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        icon = QLabel()
        icon.setFixedSize(ICON_SIZE, ICON_SIZE)
        pixmap = QPixmap()
        if entry.get("icon") and pixmap.load(entry["icon"]):
            icon.setPixmap(_cover(pixmap, ICON_SIZE, ICON_SIZE, 0))
        elif entry.get("sub") in ("minecraftWorlds", "world_templates") or \
                str(entry.get("kind") or "").lower().startswith("world"):
            icon.setPixmap(make_block_pixmap(ICON_SIZE, preview=False))
        else:
            icon.setPixmap(_placeholder(ICON_SIZE, ICON_SIZE,
                                        page.win.theme.card3,
                                        _initials(entry["name"]), 0))
        row.addWidget(icon)
        body = QVBoxLayout()
        body.setSpacing(1)
        # Elided: a plain label was as wide as the name, and a long one was
        # cut at the row's edge with no "…".
        name = ElidedLabel(entry["name"], Qt.ElideRight)
        name.setStyleSheet("font-weight:700;")
        body.addWidget(name)
        # One of catalog.LIBRARY_KINDS.
        detail = tr(entry["kind"])
        if entry.get("slug"):
            detail += "   ·   " + tr("from MCPEDL / CurseForge")
        if entry.get("description"):
            detail += "   ·   " + entry["description"].splitlines()[0][:90]
        # Cut at the row's edge with no "…" when it was the wider of the two.
        sub = ElidedLabel(detail, Qt.ElideRight)
        sub.setObjectName("Muted")
        body.addWidget(sub)
        row.addLayout(body, 1)
        if entry.get("slug"):
            row.addWidget(_button(tr("Page"), "GhostSmall",
                                  lambda: page.open_slug(entry["slug"])))
        row.addWidget(_button(tr("Folder"), "GhostSmall",
                              lambda: page.open_path(entry["path"])))
        row.addWidget(_button(tr("Remove"), "DangerSmall",
                              lambda: page.remove(entry)))


# ---------------------------------------------------------------- details

class ContentDetails(TabShowsFocus, QDialog):
    """Custom Ore-UI frameless detail dialog: smooth async cover, skeletons, files, description."""

    def __init__(self, page, item):
        super().__init__(page.win, Qt.Dialog | Qt.FramelessWindowHint)
        self.page = page
        self.item = dict(item)
        self.detail = None
        self._detail_loading = True
        title_str = item.get("title") or item.get("slug") or "Add-on"
        self.setWindowTitle(title_str)
        self.resize(840, 640)
        self.setMinimumSize(640, 480)
        theme = page.win.theme

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        frame = QFrame()
        frame.setObjectName("OreDialogFrame")
        root_lay.addWidget(frame)

        shell = QVBoxLayout(frame)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # Custom Ore-UI dark title bar (replaces GNOME white CSD)
        self.title_bar = OreDialogTitleBar(
            title_str, theme, subtitle="MCPEDL · CurseForge", parent=frame
        )
        self.title_bar.close_requested.connect(self.close)
        shell.addWidget(self.title_bar)

        # Layered Ore-UI header band (cover image + metadata + links)
        head_band = QFrame()
        head_band.setObjectName("ContentHeaderBand")
        head = QHBoxLayout(head_band)
        head.setContentsMargins(24, 18, 24, 18)
        head.setSpacing(18)

        self.cover = OreAsyncImage(240, 135, theme=theme)
        head.addWidget(self.cover, 0, Qt.AlignTop)

        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(5)
        self.title_label = QLabel(title_str)
        self.title_label.setObjectName("Title")
        self.title_label.setStyleSheet("font-size:19px;")
        self.title_label.setWordWrap(True)
        titles.addWidget(self.title_label)

        self.byline = QLabel(_byline(item))
        self.byline.setObjectName("Muted")
        titles.addWidget(self.byline)

        self.summary_label = QLabel(item.get("summary") or "")
        self.summary_label.setObjectName("Sub")
        self.summary_label.setWordWrap(True)
        self.summary_label.setVisible(bool(item.get("summary")))
        titles.addWidget(self.summary_label)

        self.chips = QHBoxLayout()
        self.chips.setSpacing(6)
        titles.addLayout(self.chips)
        titles.addStretch(1)
        head.addLayout(titles, 1)

        links = QVBoxLayout()
        links.setSpacing(6)
        links.addWidget(_button("MCPEDL ↗", "GhostSmall",
                                lambda: page.open_url(self.item.get("url")),
                                width=114, height=30))
        self.cf_button = _button("CurseForge ↗", "GhostSmall",
                                 lambda: page.open_url(
                                     (self.detail or {}).get("curseforge")),
                                 width=114, height=30)
        self.cf_button.hide()
        links.addWidget(self.cf_button)
        links.addStretch(1)
        head.addLayout(links)
        shell.addWidget(head_band)

        # Scrollable body area (single smooth vertical scroll: FILES + DESCRIPTION)
        # Avoids crushing file rows or description on 6+ file projects and prevents
        # awkward nested scrollbars.
        self.body_scroll = OreScrollArea()

        body = QWidget()
        bv = QVBoxLayout(body)
        bv.setContentsMargins(24, 18, 24, 20)
        bv.setSpacing(10)

        files_title = QLabel(tr("FILES"))
        files_title.setObjectName("SectionTitle")
        bv.addWidget(files_title)

        self.files_host = QWidget()
        self.files_layout = QVBoxLayout(self.files_host)
        self.files_layout.setContentsMargins(0, 0, 0, 0)
        self.files_layout.setSpacing(8)
        for _ in range(2):
            self.files_layout.addWidget(OreSkeletonRow(height=48, theme=theme))
        bv.addWidget(self.files_host)

        desc_title = QLabel(tr("DESCRIPTION"))
        desc_title.setObjectName("SectionTitle")
        bv.addSpacing(8)
        bv.addWidget(desc_title)

        self.desc_skeleton = OreSkeletonText(theme=theme)
        self.desc_skeleton.setMinimumHeight(180)
        bv.addWidget(self.desc_skeleton)

        from .gui import _guard_links  # noqa: PLC0415 - avoids a cycle
        # The description is the project author's HTML: web links only.
        self.text = enable_smooth_scroll(_guard_links(QTextBrowser()))
        palette = self.text.palette()
        palette.setColor(QPalette.Text, QColor(theme.fg))
        palette.setColor(QPalette.Base, QColor(theme.card))
        self.text.setPalette(palette)
        self.text.viewport().setPalette(palette)
        self.text.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.text.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.text.setStyleSheet(
            f"QTextBrowser {{ color: {theme.fg}; background: {theme.card};"
            f" border: 1px solid {theme.border}; border-radius: 0px;"
            " padding: 14px; }")
        self.text.setMinimumHeight(160)
        self.text.hide()
        bv.addWidget(self.text)
        bv.addStretch(1)

        self.body_scroll.setWidget(body)
        shell.addWidget(self.body_scroll, 1)

        # Bottom footer bar with status + Close + QSizeGrip
        footer = QFrame()
        footer.setObjectName("OreDialogFooter")
        foot = QHBoxLayout(footer)
        foot.setContentsMargins(24, 10, 10, 10)
        foot.setSpacing(10)
        self.op_label = QLabel("")
        self.op_label.setObjectName("Muted")
        foot.addWidget(self.op_label, 1)
        close = _button(tr("Close"), "Ghost", self.close, width=96,
                        height=32, fit=True)
        foot.addWidget(close)
        grip = QSizeGrip(self)
        grip.setFixedSize(14, 14)
        foot.addWidget(grip, 0, Qt.AlignBottom | Qt.AlignRight)
        shell.addWidget(footer)

        self._center_on_parent()
        self.set_image()
        page.load_details(item["slug"], self.show_detail, on_error=self.show_error)

    def _center_on_parent(self):
        parent = self.parentWidget()
        if parent is not None and parent.isVisible():
            pg = parent.frameGeometry()
            x = pg.x() + (pg.width() - self.width()) // 2
            y = pg.y() + (pg.height() - self.height()) // 2
            self.move(max(0, x), max(0, y))

    def set_image(self):
        url = self.item.get("image")
        title = self.item.get("title") or self.item.get("slug") or ""
        if not url and self._detail_loading:
            # Opened by slug before detail JSON has returned the cover URL
            self.cover.set_loading()
            return
        state, pm = self.page.image_state(url, 240, 135)
        if state == "loaded" and pm is not None:
            self.cover.set_pixmap(pm, animate=True)
        elif state == "loading":
            self.cover.set_loading()
        else:
            self.cover.set_fallback(_initials(title), animate=True)

    def _clear(self, layout):
        while layout.count():
            child = layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
            elif child.layout():
                self._clear(child.layout())

    def show_error(self, message: str):
        """Graceful offline/network fallback inside the dialog (no infinite spinners)."""
        self._detail_loading = False
        self.set_image()
        self._clear(self.files_layout)
        err_lbl = QLabel(tr("Could not load project details: {message}",
                            message=message))
        err_lbl.setObjectName("Sub")
        err_lbl.setWordWrap(True)
        self.files_layout.addWidget(err_lbl)
        self.desc_skeleton.hide()
        self.text.setPlainText(
            self.item.get("summary")
            or tr("Offline or unable to reach MCPEDL right now.")
        )
        self.text.show()
        self._fit_description_height()

    def show_detail(self, detail):
        self._detail_loading = False
        self.detail = detail
        self.item.update({k: detail[k] for k in ("image", "kind", "title", "url")
                          if detail.get(k)})
        title_str = self.item.get("title") or self.item.get("slug") or "Add-on"
        self.setWindowTitle(title_str)
        self.title_bar.set_title(title_str)
        self.title_label.setText(title_str)
        if detail.get("summary") and not self.summary_label.text():
            self.summary_label.setText(detail["summary"])
            self.summary_label.show()
        self.set_image()

        theme = self.page.win.theme
        self.byline.setText(_byline(detail))
        self._clear(self.chips)
        self.chips.addWidget(_chip(tr(catalog.KINDS.get(
            detail.get("kind"), ("Content",))[0])))
        for tag in (detail.get("tags") or [])[:2]:
            self.chips.addWidget(_chip(tag))
        version = self.page.game_version()
        fits = catalog.supports(detail, version)
        if detail.get("versions"):
            vers = detail["versions"][:2]
            text = "MC " + ", ".join(vers) + ("+" if len(detail["versions"]) > 2 else "")
            color = theme.accent if fits else theme.gold
            chip = _chip(text, color)
            if fits is False:
                chip.setToolTip(tr("Not listed for {version}: it may still "
                                   "work, or need a newer or older game.",
                                   version=version))
            self.chips.addWidget(chip)
        self.chips.addStretch(1)
        self.cf_button.setVisible(bool(detail.get("curseforge")))

        self._clear(self.files_layout)
        files = detail.get("files") or []
        for index, file in enumerate(files[:6]):
            self.files_layout.addWidget(self._file_row(file, index == 0))
        for link in (detail.get("links") or [])[:4]:
            self.files_layout.addWidget(self._link_row(link))
        if not files and not detail.get("links"):
            empty = QLabel(tr("This project lists no file to download."))
            empty.setObjectName("Sub")
            self.files_layout.addWidget(empty)

        text = detail.get("description") or detail.get("summary") or ""
        if detail.get("installation"):
            text += "\n\n" + tr("Installation") + "\n" + detail["installation"]
        self.desc_skeleton.hide()
        self.text.setPlainText(text)
        self.text.show()
        self._fit_description_height()
        self.refresh()

    def _fit_description_height(self):
        if not self.text.isVisible():
            return
        doc = self.text.document()
        w = max(200, self.body_scroll.viewport().width() - 76)
        doc.setTextWidth(w)
        h = int(doc.size().height()) + 34
        self.text.setFixedHeight(max(160, h))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_description_height()

    def _file_row(self, file, latest):
        row = QFrame()
        row.setObjectName("CardFlat")
        row.setFixedHeight(48)
        row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        h = QHBoxLayout(row)
        h.setContentsMargins(14, 0, 10, 0)
        h.setSpacing(12)
        name = QLabel(file.get("label") or file["name"])
        name.setStyleSheet("font-weight:600;")
        name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        h.addWidget(name, 1)
        meta = "   ·   ".join(p for p in (
            Path(file["name"]).suffix.lstrip("."), file.get("size"),
            _ago(file.get("date"))) if p)
        info = QLabel(meta)
        info.setObjectName("Muted")
        h.addWidget(info)
        if file.get("installable"):
            action = _button(tr("Install"), "Primary" if latest else "Ghost",
                             lambda: self.page.install(self.item, file, self),
                             width=96, height=32, fit=True)
            action.setProperty("file_row", True)
        else:
            action = _button(tr("Download"), "Ghost",
                             lambda: self.page.open_url(file["url"]),
                             width=96, height=32, fit=True)
        action.setStyleSheet("padding: 0px 12px;")
        h.addWidget(action)
        return row

    def _link_row(self, link):
        row = QFrame()
        row.setObjectName("CardFlat")
        row.setFixedHeight(48)
        row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        h = QHBoxLayout(row)
        h.setContentsMargins(14, 0, 10, 0)
        h.setSpacing(12)
        name = QLabel(link["name"])
        name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        h.addWidget(name, 1)
        host = QLabel(tr("external link · {host}",
                         host=link.get("host") or "?"))
        host.setObjectName("Muted")
        h.addWidget(host)
        open_btn = _button(tr("Open") + " ↗", "Ghost",
                           lambda: self.page.open_url(link["url"]),
                           width=96, height=32, fit=True)
        open_btn.setStyleSheet("padding: 0px 12px;")
        h.addWidget(open_btn)
        return row

    def refresh(self):
        busy = self.page.busy
        for button in self.files_host.findChildren(QPushButton):
            if button.property("file_row"):
                if busy and button.hasFocus():
                    button.clearFocus()
                button.setEnabled(not busy)
        installed = self.item.get("slug") in self.page.installed
        self.op_label.setText(self.page.op_text if busy else (
            tr("✓ Installed — it is in the game's Add-Ons and worlds lists.")
            if installed else ""))


# ---------------------------------------------------------------- import

IMPORT_HINT = (".mcpack, .mcaddon, .mcworld, .mctemplate, .mcskin, a .zip of "
               "those, or an unpacked pack or world folder. You can also drop "
               "files on this page.")

def _where(kind):
    """Where the game shows a kind it was given, with the names of its own
    menus, or None for a kind not listed."""
    where = {
        "world": tr("Worlds: Play ▸ Worlds."),
        "world template": tr("World templates: Play ▸ Create New ▸ Create "
                             "New World ▸ templates."),
        "behavior pack": tr("Behavior packs: a world's Edit ▸ Behavior "
                            "Packs ▸ Available, then Activate. Many add-ons "
                            "also need the world's Experiments switched "
                            "on."),
        "resource pack": tr("Resource packs: Settings ▸ Global Resources, "
                            "or a world's Edit ▸ Resource Packs."),
        "skin pack": tr("Skins: Dressing Room ▸ Classic Skins ▸ Owned."),
        "Minecraft build": tr("Minecraft builds: the version list beside "
                              "{play}.", play=tr("PLAY")),
    }
    return where.get(kind)


def dropped_paths(mime):
    """Local files and folders in a drop, as paths."""
    if mime is None or not mime.hasUrls():
        return []
    return [url.toLocalFile() for url in mime.urls()
            if url.isLocalFile() and url.toLocalFile()]


def import_problem(path, exc):
    """The summary's line for a file that was not imported, naming it once.

    Most reasons start with the file's name already ("Notes.mcpack holds no
    Minecraft pack or world…"), and the name put in front of each said it
    twice: "Notes.mcpack: Notes.mcpack holds no…".
    """
    name = Path(path).name
    reason = str(exc) or type(exc).__name__
    if name.lower() in reason.lower():
        return reason
    return f"{name}: {reason}"


def import_summary(done, errors, running=False):
    """What an import did, and where the player finds each kind in game."""
    if done:
        lines = [tr("Imported:")] + [f"• {said_item(item)}" for item in done]
        kinds = []
        for item in done:
            kind = item.split(":", 1)[0]
            if _where(kind) and kind not in kinds:
                kinds.append(kind)
        if kinds:
            lines += ["", tr("Where to find them in Minecraft:")]
            lines += [f"• {_where(kind)}" for kind in kinds]
    else:
        lines = [tr("Nothing imported.")]
    if errors:
        # Each reason is in English: bol/content.py says it.
        lines += ["", tr("Problems:")] + [f"• {e}" for e in errors]
    if done and running:
        lines += ["", tr("Minecraft is running: restart it to see the new "
                         "content.")]
    return "\n".join(lines)


# ---------------------------------------------------------------- page

class ContentPage(QFrame):
    """Add-ons, maps, texture packs and skins, from MCPEDL and CurseForge."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        # Flat, like every page: its cards sit straight on the window.
        self.setObjectName("Page")
        self.kind = "addons"
        self.items = []
        self.page_no = 1
        self.pages = 1
        self.total = 0
        self.installed = set()
        self.busy = False
        self.op_text = ""
        self._cards = []
        self._details = None
        self._loaded = False
        self._query = ""
        self._images = {}
        self._failed_images = set()
        self._scaled = {}
        self._pending_images = queue.Queue()
        self._requested = set()
        self._columns = 0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Layered Ore-UI top header band (aligned to the 24px global keyline)
        header_band = QFrame()
        header_band.setObjectName("ContentHeaderBand")
        head = QHBoxLayout(header_band)
        head.setContentsMargins(24, 16, 24, 14)
        head.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(3)
        page_title = QLabel(tr("Add-ons & Maps"))
        page_title.setObjectName("Title")
        title_col.addWidget(page_title)
        sub = QLabel(tr("Browse MCPEDL & CurseForge, or manage installed packs and worlds."))
        sub.setObjectName("Muted")
        # It wraps rather than widen the window: a page 960 px wide has no
        # room for it on one line in some languages.
        sub.setWordWrap(True)
        title_col.addWidget(sub)
        head.addLayout(title_col, 1)

        head.addWidget(_button(tr("Import file…"), "Ghost", self.import_files,
                               height=34))
        head.addWidget(_button(tr("Game folder"), "Ghost", self._open_game_folder,
                               height=34))
        outer.addWidget(header_band)

        body = QWidget()
        bv = QVBoxLayout(body)
        bv.setContentsMargins(24, 12, 24, 0)
        bv.setSpacing(0)

        self.tabs = OreTabWidget()
        self.tabs.addTab(self._build_discover(), tr("Discover"))
        self.tabs.addTab(self._build_library(), tr("Library"))
        self.tabs.currentChanged.connect(self._on_tab)
        bv.addWidget(self.tabs, 1)

        self.foot_bar = QWidget()
        foot = QHBoxLayout(self.foot_bar)
        foot.setContentsMargins(0, 6, 0, 8)
        foot.setSpacing(10)
        self.op_label = QLabel("")
        self.op_label.setObjectName("Muted")
        foot.addWidget(self.op_label, 1)
        self.op_bar = QProgressBar()
        self.op_bar.setFixedWidth(220)
        self.op_bar.setFixedHeight(8)
        self.op_bar.setTextVisible(False)
        self.op_bar.hide()
        foot.addWidget(self.op_bar)
        self.foot_bar.hide()
        bv.addWidget(self.foot_bar)

        outer.addWidget(body, 1)
        # Files and folders dropped anywhere on the page are imported.
        self.setAcceptDrops(True)

    # ------------------------------------------------------------ drops
    def dragEnterEvent(self, event):  # noqa: N802 - Qt override
        if dropped_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):  # noqa: N802 - Qt override
        self.dragEnterEvent(event)

    def dropEvent(self, event):  # noqa: N802 - Qt override
        paths = dropped_paths(event.mimeData())
        if paths:
            event.acceptProposedAction()
            self.import_files(paths)

    # ------------------------------------------------------------ layout
    GRID_GAP = 16

    def _build_discover(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 16, 0, 0)
        v.setSpacing(14)

        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.search = QLineEdit()
        self.search.setFixedHeight(36)
        self.search.setPlaceholderText(
            tr("Search MCPEDL and CurseForge, or paste a link…"))
        self.search.setClearButtonEnabled(True)
        self.search.returnPressed.connect(self._search_now)
        self.search.textChanged.connect(lambda _: self._search_timer.start())
        bar.addWidget(self.search, 1)
        from .gui import SettingComboBox  # noqa: PLC0415 - avoids a cycle
        self.sort = SettingComboBox()
        # No label beside them: the tip says what they are, to the mouse
        # and to a screen reader.
        self.sort.setToolTip(tr("Sort order"))
        self.sort.setAccessibleDescription(tr("Sort order"))
        self.sort.setFixedHeight(36)
        self.sort.setMinimumWidth(148)
        for key, (label, _api) in catalog.SORTS.items():
            self.sort.addItem(tr(label), key)
        self.sort.currentIndexChanged.connect(lambda _: self.load())
        bar.addWidget(self.sort)
        refresh = _button("↻", "IconBtn", lambda: self.load(refresh=True),
                          width=36, height=36, tip=tr("Refresh"))
        refresh.setAccessibleName(tr("Refresh"))
        bar.addWidget(refresh)
        v.addLayout(bar)

        kinds = QHBoxLayout()
        kinds.setSpacing(8)
        self.kind_group = QButtonGroup(self)
        self.kind_group.setExclusive(True)
        self.kind_buttons = {}
        for key, (label, _type, _cf) in catalog.KINDS.items():
            b = QPushButton(tr(label))
            b.setObjectName("Toggle")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(30)
            b.clicked.connect(lambda _=False, k=key: self.show_kind(k))
            make_instant_press(b)
            self.kind_group.addButton(b)
            self.kind_buttons[key] = b
            kinds.addWidget(b)
        self.kind_buttons[self.kind].setChecked(True)
        kinds.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setObjectName("Muted")
        kinds.addWidget(self.count_label)
        v.addLayout(kinds)

        self.area = OreScrollArea()
        host = QWidget()
        hv = QVBoxLayout(host)
        hv.setContentsMargins(0, 4, 10, 20)
        hv.setSpacing(18)
        self.grid_host = QWidget()
        self.grid_host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(self.GRID_GAP)
        self.grid.setVerticalSpacing(self.GRID_GAP)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        hv.addWidget(self.grid_host)
        self.more_btn = _button(tr("Load more"), "Ghost", self.load_more,
                                width=180, height=36)
        self.more_btn.hide()
        hv.addWidget(self.more_btn, 0, Qt.AlignHCenter)
        hv.addStretch(1)
        self.area.setWidget(host)
        self.area.viewport_resized.connect(lambda _size: self._schedule_relayout())
        self._relayout_pending = False
        v.addWidget(self.area, 1)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(450)
        self._search_timer.timeout.connect(self._search_now)
        self._skeleton_timer = QTimer(self)
        self._skeleton_timer.setSingleShot(True)
        self._skeleton_timer.setInterval(120)
        self._skeleton_timer.timeout.connect(self._render_skeletons)
        self._loading_search = False
        return page

    def _build_library(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 16, 0, 0)
        v.setSpacing(14)
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.library_filter = QLineEdit()
        self.library_filter.setFixedHeight(36)
        self.library_filter.setPlaceholderText(tr("Filter by name…"))
        self.library_filter.setClearButtonEnabled(True)
        self.library_filter.textChanged.connect(
            lambda _: self._paint_library())
        bar.addWidget(self.library_filter, 1)
        from .gui import SettingComboBox  # noqa: PLC0415
        self.library_kind = SettingComboBox()
        self.library_kind.setToolTip(tr("Kind of content"))
        self.library_kind.setAccessibleDescription(tr("Kind of content"))
        self.library_kind.setFixedHeight(36)
        self.library_kind.setMinimumWidth(148)
        self.library_kind.addItem(tr("Everything"), "")
        for sub, label in catalog.LIBRARY_KINDS.items():
            self.library_kind.addItem(tr(label + "s"), sub)
        self.library_kind.currentIndexChanged.connect(
            lambda _: self._paint_library())
        bar.addWidget(self.library_kind)
        bar.addWidget(_button(tr("Trash"), "Ghost", self._open_trash,
                              height=36))
        reload_library = _button("↻", "IconBtn", self.load_library,
                                 width=36, height=36, tip=tr("Refresh"))
        reload_library.setAccessibleName(tr("Refresh"))
        bar.addWidget(reload_library)
        v.addLayout(bar)
        hint = QLabel(tr("Your own add-ons: drop .mcpack, .mcaddon, "
                         ".mcworld, .mctemplate, .mcskin or .zip files (or "
                         "an unpacked pack or world folder) on this page, "
                         "or use {button} above.",
                         button=tr("Import file…")))
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        v.addWidget(hint)
        area = OreScrollArea()
        host = QWidget()
        self.library_layout = QVBoxLayout(host)
        self.library_layout.setContentsMargins(0, 4, 10, 20)
        self.library_layout.setSpacing(10)
        self.library_layout.setAlignment(Qt.AlignTop)
        area.setWidget(host)
        v.addWidget(area, 1)
        self.library_entries = []
        return page

    # ------------------------------------------------------------ entry points
    def _apply_installed_slugs(self, installed):
        self.installed = installed
        for card in self._cards:
            card.refresh()

    def opened(self):
        """Called each time the page is shown."""
        self._run("content-installed", catalog.installed_slugs,
                  self._apply_installed_slugs, quiet=True)
        if not self._loaded:
            self._loaded = True
            self.load()
        if self.tabs.currentIndex() == 1:
            self.load_library()

    def show_kind(self, kind):
        if kind not in catalog.KINDS:
            return
        self.kind = kind
        self.kind_buttons[kind].setChecked(True)
        self.tabs.setCurrentIndex(0)
        self.load()

    def search_for(self, text):
        self.tabs.setCurrentIndex(0)
        self.search.setText(text)
        self._search_now()

    def open_slug(self, slug):
        self.open_details({"slug": slug, "title": slug,
                           "url": f"{catalog.SITE}/{slug}/"})

    def game_version(self):
        picked = self.win.selected_version() if hasattr(
            self.win, "selected_version") else None
        return (picked or {}).get("tag")

    # ------------------------------------------------------------ discover
    def _search_now(self):
        self._search_timer.stop()
        text = self.search.text().strip()
        slug = catalog.resolve(text) if ("/" in text or "." in text) \
            else None
        if slug:
            self.open_slug(slug)
            return
        if text == self._query and self.items:
            return
        self._query = text
        self.load()

    def load(self, refresh=False):
        self.page_no = 1
        self._query = self.search.text().strip()
        if "/" in self._query and catalog.resolve(self._query):
            return
        self.sort.setEnabled(not self._query)
        self.count_label.setText(tr("Loading…"))
        self._loading_search = True
        # Brief grace period: fast cache hits skip the skeleton flash completely
        self._skeleton_timer.start()
        query, kind, sort = self._query, self.kind, self.sort.currentData()
        self._run("content-search",
                  lambda: catalog.search(query, kind, sort, 1, refresh),
                  lambda result: self._loaded_page(result, (query, kind,
                                                            sort)),
                  quiet=True)

    def _clear_grid(self):
        fw = self.win.focusWidget()
        if fw is not None and self.grid_host.isAncestorOf(fw):
            fw.clearFocus()
        while self.grid.count():
            child = self.grid.takeAt(0)
            w_old = child.widget()
            if w_old is not None:
                w_old.setParent(None)
                w_old.deleteLater()

    def _lock_grid_height(self, count: int, cols: int, card_h: int):
        if count <= 0:
            self.grid_host.setMinimumHeight(0)
            self.grid_host.setMaximumHeight(16777215)
            return
        rows = (count + cols - 1) // cols
        total_h = rows * card_h + max(0, rows - 1) * self.GRID_GAP
        self.grid_host.setFixedHeight(total_h)

    def _render_skeletons(self):
        if not self._loading_search:
            return
        self.grid_host.setUpdatesEnabled(False)
        try:
            self._clear_grid()
            self._cards = []
            self.more_btn.hide()
            cols = self._column_count()
            gap = self.GRID_GAP
            avail = self._grid_available_width()
            w = max(180, (avail - gap * (cols - 1)) // cols)
            thumb_h = min(150, int((w - 2) * 0.56))
            count = cols * 3
            for idx in range(count):
                sk = OreSkeletonCard(width=w, thumb_height=thumb_h,
                                     theme=self.win.theme)
                self.grid.addWidget(sk, idx // cols, idx % cols)
            self._lock_grid_height(count, cols, thumb_h + 106)
            self.grid.activate()
        finally:
            self.grid_host.setUpdatesEnabled(True)
        fade_in_widget(self.grid_host, 150)

    def load_more(self):
        if self.page_no >= self.pages:
            return
        query, kind, sort = self._query, self.kind, self.sort.currentData()
        page_no = self.page_no + 1
        self.more_btn.setEnabled(False)
        self._run("content-search",
                  lambda: catalog.search(query, kind, sort, page_no),
                  lambda result: self._loaded_page(result, (query, kind,
                                                            sort),
                                                   append=True),
                  quiet=True)

    def _loaded_page(self, result, key, append=False):
        if key != (self._query, self.kind, self.sort.currentData()):
            return          # the search changed while this one ran
        self._loading_search = False
        self._skeleton_timer.stop()
        seen = {i["slug"] for i in self.items} if append else set()
        new = [i for i in result["items"] if i["slug"] not in seen]
        self.items = (self.items if append else []) + new
        self.page_no = result.get("page") or 1
        self.pages = result.get("pages") or 1
        self.total = result.get("total") or len(self.items)
        counted = _kind_count(self.kind, self.total)
        if self._query:
            counted = tr("{count} for “{query}”", count=counted,
                         query=self._query)
        self.count_label.setText(counted + "  ·  MCPEDL / CurseForge")
        self.more_btn.setVisible(self.page_no < self.pages)
        self.more_btn.setEnabled(True)
        if append:
            self._add_cards(new)
        else:
            self._render()
            self.area.verticalScrollBar().setValue(0)
        self._request_images(i.get("image") for i in new)

    def _grid_available_width(self):
        return max(1, self.area.viewport().width() - 14)

    def _column_count(self):
        gap = self.GRID_GAP
        width = self._grid_available_width()
        return max(1, (width + gap) // (CARD_WIDTH + gap))

    def _render(self, animate: bool = True):
        self.grid_host.setUpdatesEnabled(False)
        try:
            self._clear_grid()
            self._cards = []
            self._columns = self._column_count()
            gap = self.GRID_GAP
            avail = self._grid_available_width()
            self._card_width = max(180, (avail - gap * (
                self._columns - 1)) // self._columns)
            if not self.items:
                self._lock_grid_height(0, self._columns, 0)
                empty = QLabel(tr("Nothing found. Try other words, or "
                                  "another kind.") if self._query else
                               tr("MCPEDL cannot be reached right now."))
                empty.setObjectName("Sub")
                empty.setAlignment(Qt.AlignCenter)
                self.grid.addWidget(empty, 0, 0)
                self.grid.activate()
                return
            self._add_cards(self.items)
        finally:
            self.grid_host.setUpdatesEnabled(True)
        if animate:
            fade_in_widget(self.grid_host, 180)

    def _add_cards(self, items):
        self.grid_host.setUpdatesEnabled(False)
        try:
            w = getattr(self, "_card_width", CARD_WIDTH)
            thumb_h = min(150, int((w - 2) * 0.56))
            for item in items:
                index = len(self._cards)
                card = ContentCard(self, item, w, thumb_h)
                self._cards.append(card)
                self.grid.addWidget(card, index // self._columns,
                                    index % self._columns)
            self._lock_grid_height(len(self._cards), self._columns, thumb_h + 106)
            self.grid.activate()
        finally:
            self.grid_host.setUpdatesEnabled(True)

    def _sync_grid_layout(self):
        self._relayout_pending = False
        if self._loading_search and not self._cards and self.grid.count() > 0:
            self._render_skeletons()
            return
        if not self._cards:
            return
        cols = self._column_count()
        gap = self.GRID_GAP
        target_w = max(180, (self._grid_available_width()
                             - gap * (cols - 1)) // cols)
        if cols != self._columns or abs(self._cards[0].width() - target_w) > 2:
            self._render(animate=False)

    def _schedule_relayout(self):
        if not self._relayout_pending:
            self._relayout_pending = True
            QTimer.singleShot(0, self._sync_grid_layout)

    def showEvent(self, event):
        super().showEvent(event)
        self._schedule_relayout()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._schedule_relayout()

    # ------------------------------------------------------------ pictures
    def _request_images(self, urls):
        added = False
        failed = getattr(self, "_failed_images", set())
        for url in urls:
            if (url and url not in self._images and url not in self._requested
                    and url not in failed):
                self._requested.add(url)
                self._pending_images.put(url)
                added = True
        if added:
            self._ensure_loader()

    def _ensure_loader(self):
        current = self.win._workers.get("content-images")
        if current is not None and current.isRunning():
            return
        if self._pending_images.empty():
            return
        loader = ImageLoader(self._pending_images)
        loader.loaded.connect(self._image_loaded)
        loader.failed.connect(self._image_failed)
        # Whatever was queued as it stopped is fetched by the next one.
        loader.finished.connect(self._ensure_loader)
        self.win._start_worker("content-images", loader)

    def _notify_image(self, url):
        for card in self._cards:
            if card.item.get("image") == url:
                card.set_image()
        if getattr(self, "_details", None) is not None and \
                self._details.item.get("image") == url:
            self._details.set_image()

    def _image_loaded(self, url, data):
        if isinstance(data, QImage):
            pixmap = QPixmap.fromImage(data)
        else:
            pixmap = QPixmap()
            if not pixmap.loadFromData(data):
                self._image_failed(url)
                return
        if pixmap.isNull():
            self._image_failed(url)
            return
        self._failed_images.discard(url)
        self._images[url] = pixmap
        self._scaled = {k: v for k, v in self._scaled.items() if k[0] != url}
        self._notify_image(url)

    def _image_failed(self, url):
        self._failed_images.add(url)
        self._requested.discard(url)
        self._notify_image(url)

    def image_state(self, url, width, height):
        """Return ('loaded', pixmap) | ('loading', None) | ('fallback', None)."""
        if not url:
            return "fallback", None
        key = (url, width, height)
        if key in self._scaled:
            return "loaded", self._scaled[key]
        source = self._images.get(url)
        if source is None:
            # Share already-loaded cover images from the Play page FeaturedShelf
            featured = getattr(self.win, "featured", None)
            if featured is not None and featured is not self:
                source = featured._images.get(url)
                if source is not None:
                    self._images[url] = source
        if source is not None:
            self._scaled[key] = _cover(source, width, height)
            return "loaded", self._scaled[key]
        if url in getattr(self, "_failed_images", set()):
            return "fallback", None
        self._request_images([url])
        return "loading", None

    def picture(self, url, width, height, title=""):
        """The picture at ``url`` for a ``width``×``height`` slot, or a tile
        with the project's initials until it has loaded."""
        state, pm = self.image_state(url, width, height)
        if state == "loaded" and pm is not None:
            return pm
        return _placeholder(width, height, self.win.theme.card3,
                            _initials(title))

    # ------------------------------------------------------------ details
    def open_details(self, item):
        if self._details is not None:
            self._details.close()
        self._details = ContentDetails(self, item)
        self._details.finished.connect(self._details_closed)
        self._details.show()

    def _details_closed(self, *_):
        self._details = None

    def load_details(self, slug, then, on_error=None):
        def failed(message):
            if on_error is not None and self._details is not None:
                on_error(message)
                return
            if self._details is not None:
                self._details.close()
            OreMessageBox.warning(self.win, tr("Add-ons & Maps"), message)

        self._run("content-detail", lambda: catalog.details(slug), then,
                  on_fail=failed)

    # ------------------------------------------------------------ install
    def install(self, item, file, dialog=None):
        if self.busy:
            return
        from .prefix import _mc_running  # noqa: PLC0415

        title = item.get("title") or item.get("slug")
        self._set_op(tr("Installing {name}…", name=title))

        def work(progress=None):
            return catalog.install(item, file, progress=progress)

        def done(results):
            self._set_busy(False)
            self.installed = catalog.installed_slugs()
            message = tr("Installed {name}: {what}", name=title,
                         what=", ".join(said_item(r) for r in results))
            if _mc_running():
                message += " " + tr("Minecraft is running: restart it to "
                                    "see it.")
            self._set_op(message)
            for card in self._cards:
                card.refresh()
            if self._details is not None:
                self._details.refresh()
            if self.tabs.currentIndex() == 1:
                self.load_library()

        def failed(message):
            self._set_busy(False)
            self._set_op(message)
            OreMessageBox.warning(self.win, tr("Could not install {name}",
                                               name=title), message)

        if self._run("content-install", work, done, on_fail=failed):
            self._set_busy(True)

    def import_files(self, files=None):
        if not files:
            from .gui import pick_paths  # noqa: PLC0415 - avoids a cycle
            pick_paths(self.win, tr("Import Minecraft content"),
                       tr("Minecraft content") + " (*.mcpack *.mcaddon "
                       "*.mcworld *.mctemplate *.mcskin *.zip);;"
                       + tr("Minecraft for Windows UWP package")
                       + " (*.appx *.msix *.appxbundle *.msixbundle);;"
                       + tr("All files") + " (*.*)",
                       self.import_files)
            return
        if self.busy:
            OreMessageBox.information(self.win, tr("Import"),
                                    tr("Wait for the current install to "
                                       "finish, then import again."))
            return
        from .content import import_content  # noqa: PLC0415
        from .prefix import _mc_running  # noqa: PLC0415

        def work():
            done, errors = [], []
            for f in files:
                try:
                    done.extend(import_content(f))
                except Exception as exc:  # noqa: BLE001 - listed to the user
                    errors.append(import_problem(f, exc))
            return done, errors, bool(done) and _mc_running()

        def finished(result):
            done, errors, running = result
            self._set_busy(False)
            if any(item.startswith("Minecraft build:") for item in done):
                self.win.refresh_versions()
            self._set_op(trn("Imported {n} item.", "Imported {n} items.",
                             len(done)) if done
                         else tr("Nothing imported."))
            OreMessageBox.information(self.win, tr("Import"),
                                    import_summary(done, errors, running))
            self.load_library()

        self._set_op(tr("Importing…"))
        if self._run("content-install", work, finished):
            self._set_busy(True)

    # ------------------------------------------------------------ library
    def _on_tab(self, index):
        if index == 1:
            self.load_library()

    def load_library(self):
        self._run("content-library", catalog.library, self._library_loaded,
                  quiet=True)

    def _library_loaded(self, entries):
        self.library_entries = entries
        self.installed = catalog.installed_slugs()
        self._paint_library()

    def _paint_library(self):
        layout = self.library_layout
        fw = self.win.focusWidget()
        while layout.count():
            child = layout.takeAt(0)
            w = child.widget()
            if w is not None:
                if fw is not None and (w is fw or w.isAncestorOf(fw)):
                    fw.clearFocus()
                w.setParent(None)
                w.deleteLater()
        needle = self.library_filter.text().strip().lower()
        wanted = self.library_kind.currentData() or ""
        shown = [e for e in self.library_entries
                 if (not wanted or e["sub"] == wanted)
                 and (not needle or needle in e["name"].lower())]
        for entry in shown:
            layout.addWidget(LibraryRow(self, entry))
        if not shown:
            empty = QLabel(tr("Nothing here yet. Find add-ons and maps in "
                              "{tab}, or import a file.", tab=tr("Discover"))
                           if not self.library_entries else tr("No match."))
            empty.setObjectName("Sub")
            empty.setAlignment(Qt.AlignCenter)
            layout.addWidget(empty)
        count = len(self.library_entries)
        self.tabs.setTabText(1, tr("Library ({n})", n=count) if count
                             else tr("Library"))

    def remove(self, entry):
        kind = tr(entry["kind"])
        if i18n.get_language() != "de":     # German keeps nouns capitalised
            kind = kind.lower()
        answer = OreMessageBox.question(
            self.win, tr("Remove from the game"),
            tr("Take “{name}” ({kind}) out of the game?\n\nIt is moved to "
               "the launcher's trash and kept there for 30 days.",
               name=entry["name"], kind=kind),
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if answer != QMessageBox.Yes:
            return

        def done(_target):
            self._set_op(tr("Removed {name}.", name=entry["name"]))
            self.load_library()

        self._run("content-library", lambda: catalog.remove(entry["path"]),
                  done)

    # ------------------------------------------------------------ plumbing
    def _run(self, slot, fn, then, quiet=False, on_fail=None):
        from .gui import Worker  # noqa: PLC0415
        worker = Worker(fn)
        worker.done.connect(then)
        worker.failed.connect(on_fail or (
            lambda message: self._failed(message, quiet)))
        worker.progress.connect(self._progress)
        return self.win._start_worker(slot, worker)

    def _failed(self, message, quiet):
        self._loading_search = False
        self._skeleton_timer.stop()
        self._set_busy(False)
        self._set_op(message)
        if self.count_label.text() == tr("Loading…"):
            self.count_label.setText("")
            if not self.items:
                self._render()
        if not quiet:
            OreMessageBox.warning(self.win, tr("Add-ons & Maps"), message)

    def _progress(self, got, total):
        if total > 0:
            self.op_bar.setRange(0, 1000)
            self.op_bar.setValue(int(got * 1000 / total))

    def _set_op(self, text):
        self.op_text = str(text)[:200]
        self.op_label.setText(self.op_text)
        self.foot_bar.setVisible(self.busy or bool(self.op_text.strip()))
        if self._details is not None:
            self._details.refresh()

    def _set_busy(self, on):
        self.busy = on
        self.op_bar.setVisible(on)
        if on:
            self.op_bar.setRange(0, 0)
        self.foot_bar.setVisible(on or bool(self.op_text.strip()))
        if self._details is not None:
            self._details.refresh()

    def _open_game_folder(self):
        from .content import game_content_dir  # noqa: PLC0415
        path = game_content_dir()
        path.mkdir(parents=True, exist_ok=True)
        self.open_path(path)

    def _open_trash(self):
        catalog.TRASH.mkdir(parents=True, exist_ok=True)
        self.open_path(catalog.TRASH)

    def open_path(self, path):
        self.win.open_target(path)

    def open_url(self, url):
        if url and str(url).startswith("https://"):
            self.open_path(url)

    def sizeHint(self):
        return QSize(960, 640)


# ---------------------------------------------------------------- home shelf

class FeaturedShelf(QFrame):
    """This week's popular projects, on the home page.

    Speaks the same small interface a ContentCard expects of its page
    (``win``, ``installed``, ``picture``, ``open_details``), so the home page
    shows the very cards Discover does; opening one goes to its page there.
    """

    KINDS = ("addons", "maps", "textures")
    VISIBLE = 4
    ROWS = 3

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("FeaturedSection")
        self.kind = "addons"
        self.installed = set()
        self.shelves = {}
        self._images = {}
        self._failed_images = set()
        self._scaled = {}
        self._pending_images = queue.Queue()
        self._requested = set()
        self._cards = []
        self._loading = False
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(6)
        title = QLabel(tr("Popular this week"))
        title.setObjectName("Title")
        head.addWidget(title)
        head.addSpacing(10)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for key in self.KINDS:
            b = QPushButton(tr(catalog.KINDS[key][0]))
            b.setObjectName("Toggle")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(26)
            b.clicked.connect(lambda _=False, k=key: self.show_kind(k))
            make_instant_press(b)
            self.group.addButton(b)
            self.buttons[key] = b
            head.addWidget(b)
        self.buttons[self.kind].setChecked(True)
        head.addStretch(1)
        head.addWidget(_button(tr("See all →"), "GhostSmall",
                               lambda: win.open_content(kind=self.kind)))
        if hasattr(win, "hide_home_featured"):
            head.addWidget(_button(
                tr("Hide"), "GhostSmall", win.hide_home_featured,
                tip=tr("Show it again from Settings › Show popular add-ons on the home page.")))
        v.addLayout(head)
        self.grid_host = QWidget()
        self.grid_host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        # Reserve steady 3-row height from frame 0 so PlayScroll never jumps
        # height or toggles its scrollbar mid-load during cold startup.
        self.grid_host.setFixedHeight(self.ROWS * 240 + (self.ROWS - 1) * 12)
        self.row = QGridLayout(self.grid_host)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setHorizontalSpacing(10)
        self.row.setVerticalSpacing(12)
        self.row.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        v.addWidget(self.grid_host)
        v.addStretch(1)
        self.note = None
        self._skeleton_key = None
        self._relayout_pending = False
        self._available_w = 0
        self._skeleton_timer = QTimer(self)
        self._skeleton_timer.setSingleShot(True)
        self._skeleton_timer.setInterval(120)
        self._skeleton_timer.timeout.connect(self._render_skeletons)

    def _clear_row(self):
        while self.row.count():
            child = self.row.takeAt(0)
            w_old = child.widget()
            if w_old is not None:
                w_old.setParent(None)
                w_old.deleteLater()

    def _lock_grid_height(self, count: int, cols: int, card_h: int):
        if count <= 0:
            self.grid_host.setMinimumHeight(0)
            self.grid_host.setMaximumHeight(16777215)
            return
        rows = (count + cols - 1) // cols
        total_h = rows * card_h + max(0, rows - 1) * 12
        self.grid_host.setFixedHeight(total_h)

    def _render_skeletons(self):
        if self.shelves or not self._loading:
            return
        cols = self._columns()
        width, thumb = self._card_size()
        key = (cols, width, thumb)
        if self._skeleton_key == key and self.row.count() > 0:
            return
        self.grid_host.setUpdatesEnabled(False)
        try:
            self._clear_row()
            self._cards = []
            self.note = None
            self._skeleton_key = key
            count = cols * self.ROWS
            for idx in range(count):
                sk = OreSkeletonCard(width=width, thumb_height=thumb,
                                     theme=self.win.theme)
                self.row.addWidget(sk, idx // cols, idx % cols)
            self._lock_grid_height(count, cols, thumb + 106)
            self.row.activate()
        finally:
            self.grid_host.setUpdatesEnabled(True)
        fade_in_widget(self.grid_host, 150)

    def load(self, refresh=False):
        if self._loading:
            return
        self._loading = True
        if not self.shelves:
            self._skeleton_timer.start()
        from .gui import Worker  # noqa: PLC0415
        count = (self.VISIBLE + 2) * self.ROWS
        worker = Worker(lambda: catalog.featured(self.KINDS, count, refresh))
        worker.done.connect(self._loaded)
        worker.failed.connect(self._failed)
        if not self.win._start_worker("home-featured", worker):
            self._loading = False
            self._skeleton_timer.stop()

    def _loaded(self, shelves):
        self._loading = False
        self._skeleton_timer.stop()
        self.shelves = shelves
        self.installed = catalog.installed_slugs()
        self._render()
        urls = [i.get("image") for items in shelves.values() for i in items]
        self._request_images(urls)

    def _failed(self, _message):
        self._loading = False
        self._skeleton_timer.stop()
        self._skeleton_key = None
        self._clear_row()
        self._lock_grid_height(0, 1, 0)
        self.note = QLabel(tr("MCPEDL cannot be reached right now."))
        self.note.setObjectName("Sub")
        self.row.addWidget(self.note, 0, 0)

    def show_kind(self, kind):
        self.kind = kind
        self.buttons[kind].setChecked(True)
        self._render()

    def _avail_width(self):
        """True available width from PlayScroll's viewport (never inflated by children)."""
        hero = getattr(self.win, "hero_page", None)
        if hero is not None and hasattr(hero, "viewport"):
            vw = hero.viewport().width() - 48
            if vw > 100:
                return vw
        if self._available_w > 100:
            return self._available_w
        return max(1, self.width() - 2)

    def sync_to_width(self, available_w: int):
        if available_w > 0:
            self._available_w = available_w
        if not self._relayout_pending:
            self._relayout_pending = True
            QTimer.singleShot(0, self._deferred_relayout)

    def _columns(self):
        width = max(1, self._avail_width() - 2)
        return max(1, min(self.VISIBLE + 2, (width + 10) // (CARD_WIDTH + 10)))

    def _visible(self):
        return self._columns() * self.ROWS

    def _render(self, animate: bool = True):
        self._skeleton_key = None
        self.grid_host.setUpdatesEnabled(False)
        try:
            self._clear_row()
            self._cards = []
            self.note = None
            items = self.shelves.get(self.kind) or []
            if not items:
                self._lock_grid_height(0, 1, 0)
                note = QLabel(tr("MCPEDL cannot be reached right now.")
                              if self.shelves else
                              tr("Loading from MCPEDL…"))
                note.setObjectName("Sub")
                self.row.addWidget(note, 0, 0)
                self.note = note
                self.row.activate()
                return
            cols = self._columns()
            width, thumb = self._card_size()
            shown = items[:cols * self.ROWS]
            for idx, item in enumerate(shown):
                card = ContentCard(self, item, width, thumb)
                self._cards.append(card)
                self.row.addWidget(card, idx // cols, idx % cols)
            self._lock_grid_height(len(shown), cols, thumb + 106)
            self.row.activate()
        finally:
            self.grid_host.setUpdatesEnabled(True)
        if animate:
            fade_in_widget(self.grid_host, 180)

    # Header row, margins, and a card's title, author and stats lines.
    _CHROME_HEIGHT = 64
    _CARD_TEXT_HEIGHT = 112

    def _card_size(self):
        """Card width strictly fitting inside available viewport width."""
        cols = self._columns()
        avail = max(1, self._avail_width() - 2)
        width = max(180, (avail - 10 * (cols - 1)) // cols)
        thumb = max(96, min(150, int((width - 2) * 0.56)))
        return width, thumb

    def _deferred_relayout(self):
        self._relayout_pending = False
        if not self._cards:
            if not self.shelves and self.note is None and self._loading:
                self._render_skeletons()
            return
        width, thumb = self._card_size()
        if (len(self._cards) != min(self._visible(),
                                    len(self.shelves.get(self.kind) or []))
                or abs(self._cards[0].width() - width) > 2
                or abs(self._cards[0]._thumb_size[1] - thumb) > 2):
            self._render(animate=False)

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_to_width(self._avail_width())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_to_width(self._avail_width())

    def open_details(self, item):
        self.win.open_content()
        if self.win.content_page is not None:
            url = item.get("image")
            if url and url in self._images:
                self.win.content_page._images[url] = self._images[url]
            self.win.content_page.open_details(item)

    # The picture machinery is ContentPage's, with its own queue.
    _request_images = ContentPage._request_images
    _notify_image = ContentPage._notify_image
    image_state = ContentPage.image_state
    picture = ContentPage.picture

    def _ensure_loader(self):
        current = self.win._workers.get("home-images")
        if current is not None and current.isRunning():
            return
        if self._pending_images.empty():
            return
        loader = ImageLoader(self._pending_images)
        loader.loaded.connect(self._image_loaded)
        loader.failed.connect(self._image_failed)
        loader.finished.connect(self._ensure_loader)
        self.win._start_worker("home-images", loader)

    def _image_loaded(self, url, data):
        if isinstance(data, QImage):
            pixmap = QPixmap.fromImage(data)
        else:
            pixmap = QPixmap()
            if not pixmap.loadFromData(data):
                self._image_failed(url)
                return
        if pixmap.isNull():
            self._image_failed(url)
            return
        self._failed_images.discard(url)
        self._images[url] = pixmap
        self._scaled = {k: v for k, v in self._scaled.items() if k[0] != url}
        self._notify_image(url)

    def _image_failed(self, url):
        self._failed_images.add(url)
        self._requested.discard(url)
        self._notify_image(url)
