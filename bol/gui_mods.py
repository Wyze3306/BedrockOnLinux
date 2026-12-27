"""bol.gui_mods — the Mods page: LeviLamina and the mods levimc.org lists.

The page works on one Minecraft build at a time, the way LeviLamina does:
each build has its own mods folder, and LeviLamina itself is made for one
build. Everything that touches the network or the disk runs in a worker
(``MainWindow._start_worker``); the page only paints what comes back.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import datetime
import re
from pathlib import Path

from PySide6.QtCore import QObject, QRect, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QPainter,
    QPalette,
    QPixmap,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizeGrip,
    QSizePolicy,
    QStyle,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from . import mods
from .games import installed_builds
from .i18n import tr, trn
from .mc_style import (
    OreDialogTitleBar,
    OreMessageBox,
    OreScrollArea,
    OreSkeletonRow,
    OreSkeletonText,
    OreTabWidget,
    enable_smooth_scroll,
    fade_in_widget,
    make_levilamina_pixmap,
)
from .navigation import (
    TabShowsFocus,
    card_arrow,
    card_focus_policy,
    card_tab_stop,
)
from .neterrors import said_plainly

LOGO_SIZE = 52


class _Bridge(QObject):
    """Log lines from a worker thread, delivered on the UI thread."""
    line = Signal(str)


class _ActionRow(QLayout):
    """Two groups of controls on one row while it has room for both: the
    first from the start, its stretchy item (a search field) taking what is
    left, the second against the end, as a box layout with a stretch between
    them draws them. On a narrow page each group takes rows of its own,
    instead of squeezing its buttons until their text is cut off."""

    def __init__(self, spacing, stretch_min=0):
        super().__init__()
        self._groups = ([], [])
        self._current = 0
        self._stretchy = None
        self._spacing = spacing
        self._stretch_min = stretch_min
        self.setContentsMargins(0, 0, 0, 0)

    def add_stretchy(self, widget):
        """`widget` takes the spare room of the row it is on."""
        self.addWidget(widget)
        self._stretchy = self._groups[0][-1]

    def end_first_group(self):
        self._current = 1

    def addItem(self, item):
        self._groups[self._current].append(item)

    def _items(self):
        return self._groups[0] + self._groups[1]

    def count(self):
        return len(self._items())

    def itemAt(self, index):
        items = self._items()
        return items[index] if 0 <= index < len(items) else None

    def takeAt(self, index):
        for group in self._groups:
            if 0 <= index < len(group):
                item = group.pop(index)
                if item is self._stretchy:
                    self._stretchy = None
                return item
            index -= len(group)
        return None

    def expandingDirections(self):
        return Qt.Horizontal

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect, apply=True)

    def _width(self, item):
        if item is self._stretchy:
            return self._stretch_min
        return item.sizeHint().width()

    def _span(self, items):
        return sum(self._width(item) for item in items) \
            + self._spacing * max(0, len(items) - 1)

    def _shown(self, items):
        return [item for item in items if not item.isEmpty()]

    def sizeHint(self):
        items = self._shown(self._items())
        return QSize(self._span(items),
                     max((item.sizeHint().height() for item in items),
                         default=0))

    def minimumSize(self):
        """The widest control: the row wraps down to one per line."""
        size = QSize(0, 0)
        for item in self._shown(self._items()):
            least = item.minimumSize()
            if item is self._stretchy:
                least.setWidth(self._stretch_min)
            size = size.expandedTo(least)
        return size

    def _rows(self, width):
        """Each row as (items from the start, items against the end)."""
        first, second = (self._shown(group) for group in self._groups)
        if self._span(first + second) <= width:
            return [(first, second)]
        rows = []
        for group in (first, second):
            row = []
            for item in group:
                if row and self._span(row + [item]) > width:
                    rows.append((row, []))
                    row = []
                row.append(item)
            if row:
                rows.append((row, []))
        return rows

    def _place(self, rect, apply):
        parent = self.parentWidget()
        rtl = parent is not None and \
            parent.layoutDirection() == Qt.RightToLeft
        y, placed = rect.y(), 0
        for start, end in self._rows(rect.width()):
            items = start + end
            if not items:
                continue
            height = max(item.sizeHint().height() for item in items)
            if apply:
                widths = [item.sizeHint().width() for item in items]
                if self._stretchy in start:
                    index = items.index(self._stretchy)
                    taken = sum(widths) - widths[index] \
                        + self._spacing * (len(items) - 1)
                    widths[index] = max(self._stretch_min,
                                        rect.width() - taken)
                cells = []
                x = rect.x()
                for width in widths[:len(start)]:
                    cells.append(QRect(x, y, width, height))
                    x += width + self._spacing
                x = rect.x() + rect.width()
                trailing = []
                for width in reversed(widths[len(start):]):
                    x -= width
                    trailing.append(QRect(x, y, width, height))
                    x -= self._spacing
                cells.extend(reversed(trailing))
                for item, cell in zip(items, cells):
                    if rtl:
                        cell = QStyle.visualRect(Qt.RightToLeft, rect, cell)
                    item.setGeometry(cell)
            y += height + self._spacing
            placed += 1
        return max(0, y - rect.y() - (self._spacing if placed else 0))


class LogoLoader(QThread):
    """Fetch, decode, and pre-scale mod logos off the UI thread."""
    loaded = Signal(str, object)

    def __init__(self, urls):
        super().__init__()
        self._urls = list(dict.fromkeys(u for u in urls if u))

    def run(self):
        for url in self._urls:
            if self.isInterruptionRequested():
                return
            try:
                data = mods.logo(url)
            except Exception:
                continue
            if not data:
                continue
            img = QImage()
            if not img.loadFromData(data) or img.isNull():
                continue
            if img.width() > 96 or img.height() > 96:
                img = img.scaled(96, 96, Qt.KeepAspectRatio,
                                 Qt.SmoothTransformation)
            self.loaded.emit(url, img)


def _initials_pixmap(name, color, size=LOGO_SIZE):
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(color))
    painter = QPainter(pixmap)
    painter.setPen(QColor("#0c0c0c"))
    painter.drawRect(0, 0, size - 1, size - 1)
    font = QFont()
    font.setBold(True)
    font.setPixelSize(int(size * 0.42))
    painter.setFont(font)
    painter.setPen(QColor("white"))
    letters = "".join(w[0] for w in str(name or "?").replace("-", " ")
                      .split()[:2]).upper() or "?"
    painter.drawText(pixmap.rect(), Qt.AlignCenter, letters[:2])
    painter.end()
    return pixmap


def _rounded(pixmap, size=LOGO_SIZE):
    """Scale ``pixmap`` into a sharp 0px Ore-UI square logo frame."""
    scaled = pixmap.scaled(size, size, Qt.KeepAspectRatioByExpanding,
                           Qt.SmoothTransformation)
    out = QPixmap(size, size)
    out.fill(QColor("#242424"))
    painter = QPainter(out)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    painter.drawPixmap((size - scaled.width()) // 2,
                       (size - scaled.height()) // 2, scaled)
    painter.setPen(QColor("#0c0c0c"))
    painter.drawRect(0, 0, size - 1, size - 1)
    painter.end()
    return out


def _ago(stamp):
    try:
        when = datetime.datetime.fromisoformat(str(stamp).replace("Z",
                                                                  "+00:00"))
    except ValueError:
        return ""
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


def _stars_and_age(mod):
    """"★ 50   ·   updated 1 month ago", without the age it has none."""
    parts = [f"★ {mod.get('stars', 0)}"]
    ago = _ago(mod.get("updated"))
    if ago:
        parts.append(tr("updated {ago}", ago=ago))
    return "   ·   ".join(parts)


def _tags(mod):
    out = []
    for tag in mod.get("tags") or []:
        tag = str(tag)
        if tag.startswith(("platform:", "type:")):
            continue
        out.append(tag.split(":", 1)[-1].replace("-", " "))
    return list(dict.fromkeys(out))


def _pretty_build(build):
    """1.26.60.05 -> 1.26.60.5, as the launcher writes versions."""
    return ".".join(str(int(p)) for p in re.findall(r"\d+", str(build)))


def _readable_markdown(text):
    """A README as Qt can show it: no remote images (badges, logos), which
    a text browser cannot fetch and shows as broken icons, and no raw HTML
    layout tags."""
    if not text:
        return ""
    out, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            out.append(line)
            continue
        if not fenced:
            line = re.sub(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", "", line)
            line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
            line = re.sub(r"</?(img|p|div|picture|source|br|a|h\d|span|"
                          r"center|sup|sub|details|summary)\b[^>]*>", "",
                          line, flags=re.I)
            if not line.strip() and out and not out[-1].strip():
                continue
        out.append(line)
    return "\n".join(out).strip()


def _chip(text, color=None):
    label = QLabel(text)
    label.setObjectName("Chip")
    if color:
        label.setStyleSheet(f"color:{color}; font-size:10px; padding:1px 8px;")
    else:
        label.setStyleSheet("font-size:10px; padding:1px 8px;")
    return label


class ModCard(QFrame):
    """One mod of the catalogue."""

    def __init__(self, page, mod):
        super().__init__()
        self.page = page
        self.mod = mod
        self.setObjectName("CardFlat")
        self.setCursor(Qt.PointingHandCursor)
        # Enter or Space opens it, as a click does: without a mouse, no
        # mod's page could be opened. The list is one Tab stop, the arrow
        # keys go from card to card; never a click's focus.
        self.setFocusPolicy(card_focus_policy(page._cards))
        self.setAccessibleName(str(mod.get("name")
                                   or mod["id"].rsplit("/", 1)[-1]))
        self.setFixedHeight(124)
        self.setMinimumWidth(260)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(12)

        self.logo = QLabel()
        self.logo.setFixedSize(LOGO_SIZE, LOGO_SIZE)
        self.logo.setAlignment(Qt.AlignTop)
        row.addWidget(self.logo, 0, Qt.AlignTop)
        self.set_logo(page.logo_for(mod))

        body = QVBoxLayout()
        body.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(6)
        name = QLabel(mod.get("name") or mod["id"].rsplit("/", 1)[-1])
        name.setStyleSheet("font-weight:700; font-size:14px;")
        head.addWidget(name)
        owner = QLabel(tr("by {owner}", owner=mod.get("owner") or "?"))
        owner.setObjectName("Muted")
        head.addWidget(owner)
        head.addStretch(1)
        body.addLayout(head)

        desc = QLabel(mod.get("description") or "")
        desc.setObjectName("Sub")
        desc.setWordWrap(True)
        desc.setStyleSheet("font-size:12px;")
        desc.setMaximumHeight(34)
        desc.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        desc.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        body.addWidget(desc, 1)

        meta = QHBoxLayout()
        meta.setSpacing(5)
        for tag in _tags(mod)[:3]:
            meta.addWidget(_chip(tag))
        stars = QLabel(_stars_and_age(mod))
        stars.setObjectName("Muted")
        meta.addWidget(stars)
        meta.addStretch(1)
        body.addLayout(meta)
        row.addLayout(body, 1)

        side = QVBoxLayout()
        side.setSpacing(6)
        self.action = QPushButton()
        self.action.setCursor(Qt.PointingHandCursor)
        # As wide as its words: 98 px cut "✓ Nainstalováno" in Czech.
        self.action.setFixedHeight(32)
        self.action.setMinimumWidth(98)
        self.action.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.action.setStyleSheet("padding: 0px 10px;")
        self.action.clicked.connect(self._act)
        side.addWidget(self.action, 0, Qt.AlignRight)
        self.badge = QLabel()
        self.badge.setObjectName("Muted")
        self.badge.setAlignment(Qt.AlignRight)
        side.addWidget(self.badge, 0, Qt.AlignRight)
        side.addStretch(1)
        row.addLayout(side)
        self.refresh()

    def set_logo(self, pixmap):
        self.logo.setPixmap(pixmap)

    def refresh(self):
        page = self.page
        installed = page.installed_ids.get(self.mod["id"])
        compatible = page.compatible(self.mod)
        busy = page.busy
        if installed:
            self.action.setText(tr("✓ Installed"))
            self.action.setObjectName("Ghost")
            self.action.setEnabled(not busy)
            self.action.setToolTip("")
        elif not page.state.get("supported"):
            self.action.setText(tr("Install"))
            self.action.setObjectName("Ghost")
            self.action.setEnabled(False)
            self.action.setToolTip(tr("LeviLamina does not support this "
                                      "Minecraft build."))
        else:
            self.action.setText(tr("Install"))
            self.action.setObjectName("Primary")
            self.action.setEnabled(not busy)
            self.action.setToolTip("")
        self.action.style().unpolish(self.action)
        self.action.style().polish(self.action)
        if installed:
            self.badge.setText(f"v{installed}")
        elif compatible:
            self.badge.setText(tr("for {version}", version=mods.mc_line(
                page.state.get("target_version")
                or page.state.get("game_version"))))
        else:
            lines = self.mod.get("gameVersions") or []
            self.badge.setText(tr("made for {version}", version=lines[0])
                               if lines else "")
            self.badge.setStyleSheet(f"color:{page.win.theme.gold};"
                                     "font-size:11px;")

    def _act(self):
        if self.page.installed_ids.get(self.mod["id"]):
            self.page.open_details(self.mod)
        else:
            self.page.install([self.mod["id"]], self.mod.get("name"))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.page.open_details(self.mod)
        super().mousePressEvent(event)

    def keyPressEvent(self, event):  # noqa: N802 - Qt override
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if not event.isAutoRepeat():
                self.page.open_details(self.mod)
            event.accept()
            return
        if card_arrow(self, self.page._cards, event.key()):
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event):  # noqa: N802 - Qt override
        card_tab_stop(self.page._cards, self)
        super().focusInEvent(event)


class InstalledRow(QFrame):
    """One folder of mods/."""

    def __init__(self, page, item):
        super().__init__()
        self.page = page
        self.item = item
        self.setObjectName("CardFlat")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)

        logo = QLabel()
        logo.setFixedSize(36, 36)
        mod = page.catalogue_by_id.get(item.get("id") or "")
        if mod:
            pixmap = page.logo_for(mod, 36)
        else:
            pixmap = _initials_pixmap(item["name"], page.win.theme.blue, 36)
        logo.setPixmap(pixmap)
        row.addWidget(logo)

        text = QVBoxLayout()
        text.setSpacing(1)
        name = QLabel(item["name"])
        name.setStyleSheet("font-weight:700;")
        text.addWidget(name)
        detail = []
        if item.get("version"):
            detail.append(f"v{item['version']}")
        detail.append(tr("from levimc.org") if item["source"] == "catalogue"
                      else tr("imported"))
        if item.get("core"):
            detail.append(tr("the mod loader"))
        elif item["source"] == "catalogue" and not item.get("explicit"):
            detail.append(tr("needed by another mod"))
        sub = QLabel("  ·  ".join(detail))
        sub.setObjectName("Muted")
        text.addWidget(sub)
        if item.get("blocked"):
            # Why, in English: bol/mods.py writes it into the build's state.
            blocked = QLabel(tr("Switched off: {reason}.",
                                reason=item["blocked"]))
            blocked.setWordWrap(True)
            blocked.setStyleSheet(f"color:{page.win.theme.red_ink};"
                                  "font-size:11px;")
            text.addWidget(blocked)
        row.addLayout(text, 1)

        self.switch_row = None
        if not item.get("core"):
            from .gui import SwitchRow  # noqa: PLC0415 - avoids a cycle
            # Not MainWindow._switch: these rows are rebuilt on every
            # refresh, and that list keeps what it is given for repaints.
            switch = SwitchRow(tr("Enabled") if item["enabled"]
                               else tr("Disabled"),
                               item["enabled"],
                               tr("Load this mod when the game starts"),
                               theme=page.win.theme)
            switch.setMinimumWidth(118)
            switch.switch.toggled.connect(
                lambda on, s=switch: self._toggle(on, s))
            switch.setEnabled(not page.busy)
            row.addWidget(switch)
            self.switch_row = switch
        folder = QPushButton(tr("Folder"))
        folder.setObjectName("GhostSmall")
        folder.setCursor(Qt.PointingHandCursor)
        folder.clicked.connect(lambda: page.open_path(item["path"]))
        row.addWidget(folder)
        self.folder_btn = folder
        self.remove_btn = None
        if not item.get("core"):
            remove = QPushButton(tr("Remove"))
            remove.setObjectName("DangerSmall")
            remove.setCursor(Qt.PointingHandCursor)
            remove.setEnabled(not page.busy)
            remove.clicked.connect(lambda: page.remove(item))
            row.addWidget(remove)
            self.remove_btn = remove

    def _toggle(self, on, switch):
        switch.label.setText(tr("Enabled") if on else tr("Disabled"))
        self.page.set_mod_enabled(self.item, on)


class ModDetails(TabShowsFocus, QDialog):
    """Custom Ore-UI frameless mod detail dialog: metadata, README, versions, links."""

    def __init__(self, page, mod):
        super().__init__(page.win, Qt.Dialog | Qt.FramelessWindowHint)
        self.page = page
        self.mod = mod
        self._install_had_focus = False
        theme = page.win.theme
        title_str = mod.get("name") or mod["id"]
        self.setWindowTitle(title_str)
        self.resize(800, 600)
        self.setMinimumSize(620, 460)

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        frame = QFrame()
        frame.setObjectName("OreDialogFrame")
        root_lay.addWidget(frame)

        shell = QVBoxLayout(frame)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        self.title_bar = OreDialogTitleBar(
            title_str, theme, subtitle="LeviLamina · levimc.org", parent=frame
        )
        self.title_bar.close_requested.connect(self.close)
        shell.addWidget(self.title_bar)

        head_band = QFrame()
        head_band.setObjectName("ContentHeaderBand")
        head = QHBoxLayout(head_band)
        head.setContentsMargins(24, 18, 24, 18)
        head.setSpacing(16)

        self.logo = QLabel()
        self.logo.setFixedSize(72, 72)
        self.logo.setPixmap(page.logo_for(mod, 72))
        head.addWidget(self.logo, 0, Qt.AlignTop)

        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(4)
        title = QLabel(title_str)
        title.setObjectName("Title")
        title.setStyleSheet("font-size:19px;")
        title.setWordWrap(True)
        titles.addWidget(title)
        said = [tr("by {owner}", owner=mod.get("owner") or "?"),
                _stars_and_age(mod)]
        if mod.get("license"):
            said.append(mod["license"])
        owner = QLabel("   ·   ".join(said))
        owner.setObjectName("Muted")
        titles.addWidget(owner)
        desc = QLabel(mod.get("description") or "")
        desc.setWordWrap(True)
        desc.setObjectName("Sub")
        titles.addWidget(desc)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        for tag in _tags(mod)[:4]:
            chips.addWidget(_chip(tag))
        lines = mod.get("gameVersions") or []
        if lines:
            vers = lines[:2]
            chips.addWidget(_chip(
                "MC " + ", ".join(vers) + ("+" if len(lines) > 2 else ""),
                theme.accent))
        chips.addStretch(1)
        titles.addLayout(chips)
        head.addLayout(titles, 1)

        actions = QVBoxLayout()
        actions.setSpacing(6)
        self.install_btn = QPushButton()
        self.install_btn.setFixedSize(124, 34)
        self.install_btn.setStyleSheet("padding: 0px 12px;")
        self.install_btn.setCursor(Qt.PointingHandCursor)
        self.install_btn.clicked.connect(self._install_or_remove)
        actions.addWidget(self.install_btn)
        for text, url in (("GitHub ↗", f"https://{mod['id']}"),
                          ("levimc.org ↗", mod.get("url") or mods.SITE_URL)):
            link = QPushButton(text)
            link.setObjectName("GhostSmall")
            link.setFixedHeight(28)
            link.setCursor(Qt.PointingHandCursor)
            link.clicked.connect(lambda _=False, u=url: page.open_url(u))
            actions.addWidget(link)
        actions.addStretch(1)
        head.addLayout(actions)
        shell.addWidget(head_band)

        body = QWidget()
        bv = QVBoxLayout(body)
        bv.setContentsMargins(24, 16, 24, 16)
        bv.setSpacing(10)

        self.info = QLabel(tr("Loading mod details…"))
        self.info.setObjectName("Muted")
        self.info.setWordWrap(True)
        bv.addWidget(self.info)

        self.readme_skeleton = OreSkeletonText(theme=theme)
        bv.addWidget(self.readme_skeleton, 1)

        from .gui import _guard_links  # noqa: PLC0415 - avoids a cycle
        # The README is the mod author's, off the network: web links only.
        self.readme = enable_smooth_scroll(_guard_links(QTextBrowser()))
        palette = self.readme.palette()
        palette.setColor(QPalette.Text, QColor(theme.fg))
        palette.setColor(QPalette.Base, QColor(theme.card))
        palette.setColor(QPalette.Link, QColor(theme.accent))
        self.readme.setPalette(palette)
        self.readme.viewport().setPalette(palette)
        self.readme.setStyleSheet(
            f"QTextBrowser {{ color: {theme.fg}; background: {theme.card};"
            f" border: 1px solid {theme.border}; border-radius: 0px;"
            " padding: 14px; }")
        self.readme.hide()
        bv.addWidget(self.readme, 1)
        shell.addWidget(body, 1)

        footer = QFrame()
        footer.setObjectName("OreDialogFooter")
        foot = QHBoxLayout(footer)
        foot.setContentsMargins(24, 10, 10, 10)
        foot.setSpacing(10)
        foot.addStretch(1)
        close = QPushButton(tr("Close"))
        close.setObjectName("Ghost")
        close.setFixedHeight(32)
        close.setMinimumWidth(96)
        close.setStyleSheet("padding: 0px 12px;")
        close.setCursor(Qt.PointingHandCursor)
        close.clicked.connect(self.close)
        foot.addWidget(close)
        grip = QSizeGrip(self)
        grip.setFixedSize(14, 14)
        foot.addWidget(grip, 0, Qt.AlignBottom | Qt.AlignRight)
        shell.addWidget(footer)

        self._center_on_parent()
        self.refresh()
        page.load_detail(mod["id"], self._show_detail)

    def _center_on_parent(self):
        parent = self.parentWidget()
        if parent is not None and parent.isVisible():
            pg = parent.frameGeometry()
            x = pg.x() + (pg.width() - self.width()) // 2
            y = pg.y() + (pg.height() - self.height()) // 2
            self.move(max(0, x), max(0, y))

    def refresh(self):
        installed = self.page.installed_ids.get(self.mod["id"])
        if installed:
            self.install_btn.setText(tr("Remove"))
            self.install_btn.setObjectName("Danger")
        else:
            self.install_btn.setText(tr("Install"))
            self.install_btn.setObjectName("Primary")
        enabled = not self.page.busy and (
            bool(installed) or bool(self.page.state.get("supported")))
        if not enabled and self.install_btn.hasFocus():
            self._install_had_focus = True
            self.install_btn.clearFocus()
        self.install_btn.setEnabled(enabled)
        if enabled and self._install_had_focus:
            self._install_had_focus = False
            if self.focusWidget() is None:
                self.install_btn.setFocus(Qt.OtherFocusReason)
        self.install_btn.style().unpolish(self.install_btn)
        self.install_btn.style().polish(self.install_btn)

    def _install_or_remove(self):
        if self.page.installed_ids.get(self.mod["id"]):
            self.page.uninstall(self.mod["id"], self.mod.get("name"))
        else:
            self.page.install([self.mod["id"]], self.mod.get("name"))

    def _show_detail(self, document):
        self.readme_skeleton.hide()
        self.readme.show()
        if document is None:
            self.info.setText(tr("levimc.org has no page for this mod."))
            self.readme.setPlainText(self.mod.get("description") or "")
            return
        versions = document.get("versions") or []
        latest = (document.get("latest") or {}).get("version")
        game = self.page.state.get("game_version")
        parts = []
        if latest:
            parts.append(tr("Latest version {version}", version=latest))
        parts.append(trn("{n} version", "{n} versions", len(versions)))
        if self.page.compatible(self.mod):
            parts.append(tr("has a build for Minecraft {version}",
                            version=mods.mc_line(game)))
        elif game:
            parts.append(tr("no build listed for Minecraft {version}",
                            version=mods.mc_line(game)))
        deps = [d.get("name") or k.rsplit("/", 1)[-1]
                for k, d in (document.get("dependencies") or {}).items()]
        if deps:
            parts.append(tr("needs {mods}", mods=", ".join(deps[:6])))
        self.info.setText("   ·   ".join(parts))
        text = _readable_markdown(mods.readme(document))
        if text:
            # Through HTML, to give links the theme's colour instead of the
            # dark blue Qt's Markdown import hard-codes.
            scratch = QTextDocument()
            scratch.setMarkdown(text)
            html = re.sub(r"color:#0000ff", f"color:{self.page.win.theme.accent_ink}",
                          scratch.toHtml(), flags=re.I)
            self.readme.setHtml(html)
        else:
            self.readme.setPlainText(document.get("description") or
                                     tr("This mod has no README."))


class ModsPage(QFrame):
    """Settings-style page for LeviLamina and its mods."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        # Flat, like every page: its cards sit straight on the window.
        self.setObjectName("Page")
        self.state = {}
        self.builds = []
        self._supported_builds = []
        self._builds_loading = False
        self._builds_pending = False
        self._describe_loading = False
        self._describe_pending = False
        self._describe_req_id = 0
        self.catalogue = []
        self.catalogue_by_id = {}
        self.installed_ids = {}
        self.installed_items = []
        self.busy = False
        self._logos = {}
        self._pixmaps = {}
        self._cards = []
        self._details = None
        self._loaded = False
        self._saved_focus = None
        self._bridge = _Bridge()
        self._bridge.line.connect(self._on_log)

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
        page_title = QLabel(tr("Mods"))
        page_title.setObjectName("Title")
        title_col.addWidget(page_title)
        sub = QLabel(tr("LeviLamina mods from levimc.org, installed per Minecraft build."))
        sub.setObjectName("Muted")
        # It wraps rather than widen the window: a page 960 px wide has no
        # room for it on one line in some languages.
        sub.setWordWrap(True)
        title_col.addWidget(sub)
        head.addLayout(title_col, 1)

        build_label = QLabel(tr("Build:"))
        build_label.setObjectName("Sub")
        head.addWidget(build_label)
        from .gui import SettingComboBox  # noqa: PLC0415 - avoids a cycle
        self.build_combo = SettingComboBox()
        build_label.setBuddy(self.build_combo)
        self.build_combo.setFixedHeight(34)
        self.build_combo.setMinimumWidth(210)
        self.build_combo.currentIndexChanged.connect(self._on_build)
        head.addWidget(self.build_combo)
        outer.addWidget(header_band)

        body = QWidget()
        bv = QVBoxLayout(body)
        bv.setContentsMargins(24, 14, 24, 0)
        bv.setSpacing(12)

        bv.addWidget(self._build_status())

        self.tabs = OreTabWidget()
        self.tabs.addTab(self._build_browse(), tr("Browse"))
        self.tabs.addTab(self._build_installed(), tr("Installed"))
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

    # ------------------------------------------------------------ layout
    def _build_status(self):
        card = QFrame()
        card.setObjectName("CardFlat")
        self.status_card = card
        col = QVBoxLayout(card)
        col.setContentsMargins(14, 12, 14, 12)
        col.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(12)
        self.ll_logo = QLabel()
        self.ll_logo.setFixedSize(40, 40)
        self.ll_logo.setPixmap(make_levilamina_pixmap(40))
        top.addWidget(self.ll_logo, 0, Qt.AlignTop)

        text = QVBoxLayout()
        text.setSpacing(2)
        self.status_title = QLabel(tr("Loading…"))
        self.status_title.setStyleSheet("font-weight:700; font-size:14px;")
        self.status_title.setWordWrap(True)
        self.status_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        text.addWidget(self.status_title)
        self.status_detail = QLabel("")
        self.status_detail.setObjectName("Sub")
        self.status_detail.setWordWrap(True)
        self.status_detail.setStyleSheet("font-size:12px;")
        self.status_detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        text.addWidget(self.status_detail)
        top.addLayout(text, 1)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.play_build_btn = self._small(tr("Play this build"), "Ghost",
                                          self._play_this_build, height=32)
        btns.addWidget(self.play_build_btn)
        self.ll_action = self._small(tr("Install LeviLamina"), "Primary",
                                     self._ll_action, height=32)
        self.ll_action.setMinimumWidth(140)
        btns.addWidget(self.ll_action)
        self.ll_remove = self._small(tr("Uninstall"), "DangerSmall",
                                     self._ll_remove, height=32)
        btns.addWidget(self.ll_remove)
        top.addLayout(btns)
        col.addLayout(top)

        # Second compact row for switches so the status card never forces window width
        sw_row = QHBoxLayout()
        sw_row.setContentsMargins(52, 0, 0, 0)
        sw_row.setSpacing(20)
        self.mods_switch = self.win._switch(
            tr("Load mods"), True,
            tr("Start this build with LeviLamina and its mods. Off: the game starts vanilla, the mods stay installed."))
        self.mods_switch.switch.toggled.connect(self._toggle_all)
        sw_row.addWidget(self.mods_switch)
        self.force_switch = self.win._switch(
            tr("Try anyway"), False,
            tr("Use the LeviLamina of the nearest build it supports on this one. LeviLamina finds the game's code by where it sits in one exact build, so on another build it may close or freeze the game at start. Turn it off to play this build vanilla again."))
        self.force_switch.switch.toggled.connect(self._toggle_force)
        sw_row.addWidget(self.force_switch)
        sw_row.addStretch(1)
        col.addLayout(sw_row)
        return card

    def _small(self, text, kind, slot, height=32):
        button = QPushButton(text)
        button.setObjectName(kind)
        button.setCursor(Qt.PointingHandCursor)
        button.setFixedHeight(height)
        button.setStyleSheet("padding: 0px 12px;")
        button.clicked.connect(slot)
        return button

    def _build_browse(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 14, 0, 0)
        v.setSpacing(12)
        # On a narrow page the search takes a row of its own, the filters
        # the next one.
        bar = _ActionRow(spacing=10, stretch_min=160)
        self.search = QLineEdit()
        self.search.setFixedHeight(36)
        self.search.setPlaceholderText(tr("Search mods…"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self._filter_soon())
        bar.add_stretchy(self.search)
        bar.end_first_group()
        from .gui import SettingComboBox  # noqa: PLC0415
        self.category = SettingComboBox()
        # No label beside them: the tip says what they are, to the mouse
        # and to a screen reader.
        self.category.setToolTip(tr("Category"))
        self.category.setAccessibleDescription(tr("Category"))
        self.category.setFixedHeight(36)
        self.category.addItem(tr("All categories"), "")
        self.category.currentIndexChanged.connect(lambda _: self._render())
        bar.addWidget(self.category)
        self.sort = SettingComboBox()
        self.sort.setToolTip(tr("Sort order"))
        self.sort.setAccessibleDescription(tr("Sort order"))
        self.sort.setFixedHeight(36)
        for label, key in ((tr("Most popular"), "stars"),
                           (tr("Recently updated"), "updated"),
                           (tr("Name"), "name")):
            self.sort.addItem(label, key)
        self.sort.currentIndexChanged.connect(lambda _: self._render())
        bar.addWidget(self.sort)
        self.compat_switch = self.win._switch(
            tr("For this build"), True,
            tr("Only the mods levimc.org lists for this build's Minecraft version"))
        self.compat_switch.switch.toggled.connect(lambda _: self._render())
        bar.addWidget(self.compat_switch)
        refresh = self._small("↻", "IconBtn",
                              lambda: self.load_catalogue(refresh=True),
                              height=36)
        refresh.setFixedWidth(36)
        refresh.setStyleSheet("padding: 0px;")
        refresh.setToolTip(tr("Refresh"))
        refresh.setAccessibleName(tr("Refresh"))
        bar.addWidget(refresh)
        v.addLayout(bar)

        self.count_label = QLabel("")
        self.count_label.setObjectName("Muted")
        v.addWidget(self.count_label)

        self.browse_area = OreScrollArea()
        self.grid_host = QWidget()
        self.grid_host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 2, 10, 20)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(14)
        self.grid.setAlignment(Qt.AlignTop)
        self.browse_area.setWidget(self.grid_host)
        self.browse_area.viewport_resized.connect(lambda _size: self._sync_columns())
        v.addWidget(self.browse_area, 1)

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(180)
        self._filter_timer.timeout.connect(self._render)
        self._skeleton_timer = QTimer(self)
        self._skeleton_timer.setSingleShot(True)
        self._skeleton_timer.setInterval(120)
        self._skeleton_timer.timeout.connect(self._render_skeletons)
        self._loading_cat = False
        return page

    def _build_installed(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 14, 0, 0)
        v.setSpacing(12)
        # Adding mods at the start, the folder and the loader's tools
        # against the end; on a narrow page each group takes its own row.
        bar = _ActionRow(spacing=8)
        self.import_btn = self._small(tr("+ Import mod…"), "Primary",
                                      self._import, height=34)
        bar.addWidget(self.import_btn)
        self.import_dir_btn = self._small(tr("Import folder…"), "Ghost",
                                          lambda: self._import(folder=True),
                                          height=34)
        bar.addWidget(self.import_dir_btn)
        self.update_btn = self._small(tr("Update all"), "Ghost", self._update_all,
                                      height=34)
        bar.addWidget(self.update_btn)
        bar.end_first_group()
        self.folder_btn = self._small(tr("Open mods folder"), "Ghost",
                                      self._open_mods, height=34)
        bar.addWidget(self.folder_btn)
        self.dll_settings_btn = self._small(
            tr("DLL settings"), "Ghost", lambda: self.win.open_dll_settings(),
            height=34)
        bar.addWidget(self.dll_settings_btn)
        self.log_btn = self._small(tr("Loader log"), "Ghost", self._show_log,
                                   height=34)
        bar.addWidget(self.log_btn)
        v.addLayout(bar)

        area = OreScrollArea()
        host = QWidget()
        self.installed_host = host
        self.installed_layout = QVBoxLayout(host)
        self.installed_layout.setContentsMargins(0, 2, 10, 20)
        self.installed_layout.setSpacing(10)
        self.installed_layout.setAlignment(Qt.AlignTop)
        area.setWidget(host)
        v.addWidget(area, 1)
        return page

    # ------------------------------------------------------------ data
    def opened(self):
        """The page is shown: load what it shows without resizing the window."""
        self.refresh_builds()
        if not self._loaded:
            self._loaded = True
            self.load_catalogue()

    def refresh_builds(self):
        """Scan installed playable builds off the UI thread."""
        def work():
            return [b for b in installed_builds(with_size=False)
                    if b.get("playable")]

        def finish():
            self._builds_loading = False
            if self._builds_pending:
                self._builds_pending = False
                self.refresh_builds()

        def done(builds):
            self._builds_loading = False
            self._apply_builds(builds)
            if self._builds_pending:
                self._builds_pending = False
                self.refresh_builds()

        def failed(exc):
            self._builds_loading = False
            self._apply_builds([])
            self._set_op(tr("The builds could not be listed: {error}",
                            error=exc))
            if self._builds_pending:
                self._builds_pending = False
                self.refresh_builds()

        if self._builds_loading:
            self._builds_pending = True
            return
        self._builds_loading = True
        if not self.builds and not self.state:
            self._paint_status()
        if not self._run("mods-builds", work, done, quiet=True, on_fail=failed):
            finish()

    def _apply_builds(self, builds):
        current = self.current_dir()
        self.builds = builds
        self.build_combo.blockSignals(True)
        self.build_combo.clear()
        selected = None
        for index, build in enumerate(builds):
            label = build["version"]
            if build.get("edition") == "preview":
                label += "  ·  " + tr("Preview")
            if self._is_selected(build):
                label += "  ·  " + tr("selected")
            self.build_combo.addItem(label, str(build["path"]))
            if current and Path(current) == Path(build["path"]):
                selected = index
        if selected is None:
            in_use = [i for i, b in enumerate(builds)
                      if self._is_selected(b)]
            selected = in_use[0] if in_use else 0
        if builds:
            self.build_combo.setCurrentIndex(selected)
        self.build_combo.blockSignals(False)
        self._on_build()

    def _is_selected(self, build):
        """Whether PLAY starts this build: the one picked next to it."""
        try:
            picked = self.win.selected_version()
        except Exception:  # noqa: BLE001 - picker not loaded yet
            picked = None
        if not picked:
            return bool(build.get("in_use"))
        return picked.get("tag") == build.get("version") and \
            bool(picked.get("beta")) == (build.get("edition") == "preview")

    def _make_room(self):
        """No-op: never forcibly resize the user's launcher window."""
        return

    def current_dir(self):
        data = self.build_combo.currentData()
        return Path(data) if data else None

    def _on_build(self, *_):
        game_dir = self.current_dir()
        self._describe_req_id += 1
        req_id = self._describe_req_id
        if game_dir is None:
            self._describe_loading = False
            self._describe_pending = False
            self.state = {}
            self.installed_items = []
            self.installed_ids = {}
            self._paint_status()
            self._paint_installed()
            if self.catalogue:
                self._render()
            return

        def work():
            state = mods.describe(game_dir)
            items = mods.installed(game_dir)
            pkgs = mods.packages(game_dir)
            try:
                supported = mods.supported_builds()
            except Exception:  # noqa: BLE001
                supported = []
            return req_id, state, items, pkgs, supported

        def on_fail(message):
            self._describe_loading = False
            if self._describe_pending:
                self._describe_pending = False
                self._on_build()
                return
            self._failed(message, quiet=True)
            self._paint_status()
            if self.catalogue:
                self._render()

        self._describe_loading = True
        if not self._run("mods-describe", work, self._described,
                         quiet=True, on_fail=on_fail):
            # Another describe worker is in flight; re-run for the latest build
            # as soon as it finishes instead of silently dropping this switch.
            self._describe_pending = True

    def _described(self, result):
        req_id, state, items, pkgs, supported = result
        self._describe_loading = False
        if self._describe_pending:
            self._describe_pending = False
            self._on_build()
            return
        if req_id != self._describe_req_id or self.current_dir() != Path(state["game_dir"]):
            return
        self.state = state
        self.installed_items = items
        self._supported_builds = list(supported or [])
        self.installed_ids = {}
        for key, record in pkgs.items():
            self.installed_ids[record.get("id") or mods.split_key(key)[0]] = \
                record.get("version")
        self._paint_status()
        self._paint_installed()
        if self.catalogue:
            self._render()

    def load_catalogue(self, refresh=False):
        self.count_label.setText(tr("Loading the catalogue from levimc.org…"))
        self._loading_cat = True
        self._skeleton_timer.start()
        # Offline, the page said "<urlopen error [Errno -3] …>": _run says
        # it plainly.
        self._run("mods-catalogue", lambda: mods.catalogue(refresh),
                  self._catalogue_loaded, quiet=True)

    def _capture_focus(self, scope=None):
        fw = self.win.focusWidget()
        if fw is None:
            return None
        root = scope or self
        if fw is not root and not root.isAncestorOf(fw):
            return None
        if hasattr(self, "grid_host") and self.grid_host.isAncestorOf(fw):
            for card in self._cards:
                if fw is card or card.isAncestorOf(fw):
                    return ("card", card.mod["id"], fw is card.action)
            return None
        if (hasattr(self, "installed_host")
                and self.installed_host.isAncestorOf(fw)):
            for i in range(self.installed_layout.count()):
                row = self.installed_layout.itemAt(i).widget()
                if isinstance(row, InstalledRow) and (
                        fw is row or row.isAncestorOf(fw)):
                    if (row.switch_row is not None
                            and (fw is row.switch_row
                                 or row.switch_row.isAncestorOf(fw))):
                        role = "switch"
                    elif fw is row.remove_btn:
                        role = "remove"
                    else:
                        role = "folder"
                    return ("installed", row.item.get("folder"), role)
            return None
        return ("widget", fw)

    def _restore_focus(self, token):
        if (token is None or self.busy or not self.isVisible()
                or self.win.focusWidget() is not None):
            return
        kind = token[0]
        if kind == "card":
            _, mod_id, was_action = token
            if not self.grid_host.isVisible():
                return
            card = next(
                (c for c in self._cards if c.mod["id"] == mod_id), None
            )
            if card is not None:
                if not card.isVisible():
                    card.show()
                card_tab_stop(self._cards, card)
                target = (card.action
                          if (was_action and card.action.isEnabled())
                          else card)
                target.setFocus(Qt.OtherFocusReason)
        elif kind == "installed":
            _, folder, role = token
            if not self.installed_host.isVisible():
                return
            for i in range(self.installed_layout.count()):
                row = self.installed_layout.itemAt(i).widget()
                if (isinstance(row, InstalledRow)
                        and row.item.get("folder") == folder):
                    if not row.isVisible():
                        row.show()
                    if role == "switch" and row.switch_row is not None:
                        target = row.switch_row.switch
                    elif role == "remove" and row.remove_btn is not None:
                        target = row.remove_btn
                    else:
                        target = row.folder_btn
                    if target is not None and target.isEnabled():
                        target.setFocus(Qt.OtherFocusReason)
                    return
        elif kind == "widget":
            _, widget = token
            try:
                if (widget is not None and widget.isVisible()
                        and widget.isEnabled()):
                    widget.setFocus(Qt.OtherFocusReason)
            except RuntimeError:
                pass

    def _clear_grid(self):
        fw = self.win.focusWidget()
        if fw is not None and self.grid_host.isAncestorOf(fw):
            fw.clearFocus()
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _render_skeletons(self):
        if self._cards or not (self._loading_cat or self._builds_loading or self._describe_loading):
            return
        self.grid_host.setUpdatesEnabled(False)
        try:
            self._clear_grid()
            self._cards = []
            for idx in range(4):
                sk = OreSkeletonRow(height=84, theme=self.win.theme)
                self.grid.addWidget(sk, idx, 0, 1, 2)
            self.grid.activate()
        finally:
            self.grid_host.setUpdatesEnabled(True)
        fade_in_widget(self.grid_host, 150)

    def _catalogue_loaded(self, catalogue):
        self._loading_cat = False
        self.catalogue = catalogue
        self.catalogue_by_id = {m["id"]: m for m in catalogue}
        tags = {}
        for mod in catalogue:
            for tag in _tags(mod):
                tags[tag] = tags.get(tag, 0) + 1
        wanted = self.category.currentData()
        self.category.blockSignals(True)
        self.category.clear()
        self.category.addItem(tr("All categories"), "")
        for tag, _count in sorted(tags.items(), key=lambda t: (-t[1], t[0])):
            if _count > 1:
                self.category.addItem(tag.capitalize(), tag)
        index = self.category.findData(wanted)
        self.category.setCurrentIndex(max(0, index))
        self.category.blockSignals(False)
        # Wait for the initial build/state scan before rendering the filtered
        # list so we render ONCE with the exact compatibility filter (no double-flash).
        if not (self._builds_loading or self._describe_loading):
            self._render()
            self._paint_status()
        loader = LogoLoader([m.get("logo") for m in catalogue])
        loader.loaded.connect(self._logo_loaded)
        self.win._start_worker("mods-logos", loader)

    def _logo_loaded(self, url, data):
        if isinstance(data, QImage):
            pixmap = QPixmap.fromImage(data)
        else:
            pixmap = QPixmap()
            if not pixmap.loadFromData(data):
                return
        if pixmap.isNull():
            return
        self._logos[url] = pixmap
        self._pixmaps = {k: v for k, v in self._pixmaps.items()
                         if k[0] != url}
        for card in self._cards:
            if card.mod.get("logo") == url:
                card.set_logo(self.logo_for(card.mod))
        if any((self.catalogue_by_id.get(i.get("id") or "") or {})
               .get("logo") == url for i in self.installed_items):
            self._paint_installed()

    def logo_for(self, mod, size=LOGO_SIZE):
        url = mod.get("logo") or ""
        key = (url, size)
        if key not in self._pixmaps:
            source = self._logos.get(url)
            if source is not None:
                self._pixmaps[key] = _rounded(source, size)
            else:
                return _initials_pixmap(mod.get("name") or mod["id"]
                                        .rsplit("/", 1)[-1],
                                        self.win.theme.accent, size)
        return self._pixmaps[key]

    def load_detail(self, package_id, then):
        worker_slot = "mods-detail"

        def done(document):
            if self._details is not None:
                then(document)

        if not self._run(worker_slot, lambda: mods.detail(package_id), done,
                         quiet=True):
            QTimer.singleShot(400, lambda: self.load_detail(package_id,
                                                            then))

    def compatible(self, mod):
        version = self.state.get("target_version") or \
            self.state.get("game_version")
        return bool(version) and mods.catalogue_compatible(mod, version)

    # ------------------------------------------------------------ painting
    def _paint_status(self):
        fw = self.win.focusWidget()
        status_focus = (
            fw if (fw is not None and hasattr(self, "status_card")
                   and self.status_card.isAncestorOf(fw))
            else None
        )
        if status_focus is not None:
            status_focus.clearFocus()
        state = self.state
        self.ll_logo.setPixmap(make_levilamina_pixmap(40))
        version = state.get("game_version")
        installed = state.get("levilamina")
        latest = state.get("levilamina_latest")
        selected_build = any(self._is_selected(b) and self.current_dir() ==
                             Path(b["path"]) for b in self.builds)
        self.play_build_btn.setVisible(bool(state) and not selected_build
                                       and bool(installed))
        self.mods_switch.setVisible(bool(installed))
        self.ll_remove.setVisible(bool(installed))
        self.ll_action.setVisible(True)
        forced = bool(state.get("forced"))
        self.force_switch.setVisible(bool(state.get("nearest")) and (
            forced or not state.get("supported")))
        self.force_switch.switch.blockSignals(True)
        self.force_switch.switch.setChecked(forced)
        self.force_switch.switch.blockSignals(False)
        self.force_switch.setEnabled(not self.busy)
        self.status_detail.setStyleSheet("font-size:12px;")
        if (self._builds_loading or self._describe_loading) and not state:
            self.status_title.setText(tr("Checking build & LeviLamina…"))
            self.status_detail.setText("")
            self.ll_action.setVisible(False)
            self.play_build_btn.setVisible(False)
            self.mods_switch.setVisible(False)
            self.force_switch.setVisible(False)
            self.ll_remove.setVisible(False)
        elif not self.builds:
            self.status_title.setText(tr("No Minecraft build is installed"))
            self.status_detail.setText(tr(
                "Install one with {play} first; mods go into a build's "
                "folder.", play=tr("PLAY")))
            self.ll_action.setVisible(False)
        elif not state:
            self.status_title.setText(tr("Checking build & LeviLamina…"))
            self.status_detail.setText("")
            self.ll_action.setVisible(False)
        elif state.get("error") and not state.get("supported"):
            self.status_title.setText(tr("LeviLamina's list of builds "
                                         "could not be read"))
            self.status_detail.setText(str(state["error"]))
            self.ll_action.setVisible(False)
        elif not state.get("supported"):
            others = [b["version"] for b in self.builds
                      if any(mods.same_build(b["version"], s)
                             for s in self._supported())]
            self.status_title.setText(tr(
                "LeviLamina does not support Minecraft {version} yet",
                version=version))
            text = [tr("LeviLamina is made for one Minecraft build at a "
                       "time. It runs on {builds}.", builds=", ".join(
                           _pretty_build(b) for b in self._supported()[:3]))]
            if others:
                text.append(tr("You have {version} installed: pick it "
                               "above.", version=others[0]))
            else:
                text.append(tr("Install one of those from {page} to use "
                               "mods.", page=tr("Installations")))
            if state.get("nearest"):
                text.append(tr(
                    "Or switch on \"{switch}\" to use the one made for "
                    "{version} — it may not start.", switch=tr("Try anyway"),
                    version=_pretty_build(state["nearest"])))
            self.status_detail.setText(" ".join(text))
            self.ll_action.setVisible(False)
        elif not installed:
            if forced:
                ready = tr("LeviLamina {version} is ready for Minecraft "
                           "{game} (trying anyway)", version=latest,
                           game=version)
            else:
                ready = tr("LeviLamina {version} is ready for Minecraft "
                           "{game}", version=latest, game=version)
            self.status_title.setText(ready)
            self.status_detail.setText(tr(
                "The mod loader goes in this build's folder and starts with "
                "the game. Installing any mod installs it too. Downloaded "
                "LeviLamina yourself? Import its release .zip from the "
                "{tab} tab.", tab=tr("Installed")))
            self.ll_action.setText(tr("Install LeviLamina"))
            self.ll_action.setObjectName("Primary")
        else:
            count = len([i for i in self.installed_items if not i["core"]])
            on = len([i for i in self.installed_items
                      if not i["core"] and i["enabled"]])
            switched_on = trn("{n} on", "{n} on", on)
            self.status_title.setText(
                f"LeviLamina {installed}  ·  "
                + trn("{n} mod", "{n} mods", count) + f" ({switched_on})")
            if not state.get("enabled"):
                detail = tr("Mods are off: this build starts vanilla.")
            elif selected_build:
                detail = tr("Loads with the game when you press {play}.",
                            play=tr("PLAY"))
            else:
                detail = tr("Loads when you play this build; {play} starts "
                            "another one right now.", play=tr("PLAY"))
            if forced:
                detail = tr(
                    "Trying the LeviLamina made for {target} on {version}: "
                    "if the game closes or freezes at start, switch "
                    "\"{switch}\" off.",
                    target=_pretty_build(state["target_version"]),
                    version=version, switch=tr("Try anyway")) + " " + detail
                self.status_detail.setStyleSheet(
                    f"font-size:12px; color:{self.win.theme.gold};")
            self.status_detail.setText(detail)
            if latest and installed != latest:
                self.ll_action.setText(tr("Update to {version}",
                                          version=latest))
                self.ll_action.setObjectName("Primary")
            else:
                self.ll_action.setVisible(False)
        self.mods_switch.switch.blockSignals(True)
        self.mods_switch.switch.setChecked(bool(state.get("enabled", True)))
        self.mods_switch.switch.blockSignals(False)
        for button in (self.ll_action, self.ll_remove, self.import_btn,
                       self.import_dir_btn, self.update_btn):
            button.setEnabled(not self.busy and bool(self.builds))
        self.update_btn.setEnabled(not self.busy and bool(installed))
        self.mods_switch.setEnabled(not self.busy)
        can_import = not self.busy and bool(state.get("supported"))
        self.import_btn.setEnabled(can_import)
        self.import_dir_btn.setEnabled(can_import)
        self.ll_action.style().unpolish(self.ll_action)
        self.ll_action.style().polish(self.ll_action)
        if (status_focus is not None and self.isVisible()
                and status_focus.isVisible() and status_focus.isEnabled()
                and self.win.focusWidget() is None):
            status_focus.setFocus(Qt.OtherFocusReason)

    def _supported(self):
        """Cached LeviLamina supported builds (populated off the UI thread)."""
        return self._supported_builds

    def _filter_soon(self):
        self._filter_timer.start()

    def _grid_columns(self):
        vw = self.browse_area.viewport().width() if hasattr(self, "browse_area") else self.width()
        return 2 if vw >= 880 else 1

    def _render(self, animate: bool = True):
        if hasattr(self, "_skeleton_timer"):
            self._skeleton_timer.stop()
        saved_focus = self._capture_focus(self.grid_host)
        nav = getattr(self.win, "nav", None)
        nav_target = None
        if (nav is not None and nav.is_showing()
                and getattr(nav, "_current", None) is not None
                and self.grid_host.isAncestorOf(nav._current)):
            for card in self._cards:
                if nav._current is card or card.isAncestorOf(nav._current):
                    nav_target = (card.mod["id"], nav._current is card.action)
                    break
        self.grid_host.setUpdatesEnabled(False)
        try:
            self._clear_grid()
            self._cards = []
            if not self.catalogue:
                return
            query = self.search.text().strip().lower()
            category = self.category.currentData() or ""
            only_compatible = self.compat_switch.switch.isChecked() and \
                bool(self.state.get("game_version"))
            shown = []
            for mod in self.catalogue:
                if query and query not in " ".join(
                        [mod.get("name") or "", mod.get("description") or "",
                         mod.get("owner") or "", mod["id"]] + _tags(mod)).lower():
                    continue
                if category and category not in _tags(mod):
                    continue
                if only_compatible and not self.compatible(mod) and \
                        not self.installed_ids.get(mod["id"]):
                    continue
                if mod["id"] == mods.LEVILAMINA:
                    continue
                shown.append(mod)
            key = self.sort.currentData()
            if key == "stars":
                shown.sort(key=lambda m: -int(m.get("stars") or 0))
            elif key == "updated":
                shown.sort(key=lambda m: str(m.get("updated") or ""),
                           reverse=True)
            else:
                shown.sort(key=lambda m: str(m.get("name") or "").lower())
            total = len(self.catalogue)
            line = mods.mc_line(self.state.get("target_version")
                                or self.state.get("game_version"))
            said = [trn("{shown} of {n} client mod", "{shown} of {n} client "
                        "mods", total, shown=len(shown))]
            if only_compatible and line:
                said.append(tr("for Minecraft {version}", version=line))
            said.append(tr("source: {site}", site="levimc.org"))
            self.count_label.setText("  ·  ".join(said))
            columns = self._grid_columns()
            self._columns = columns
            for column in range(2):
                self.grid.setColumnStretch(column, 1 if column < columns else 0)
            for index, mod in enumerate(shown):
                card = ModCard(self, mod)
                self._cards.append(card)
                self.grid.addWidget(card, index // columns, index % columns)
            if not shown:
                empty = QLabel(tr("No mod matches.") if query or category
                               else tr("No mod is listed for this build's "
                                       "Minecraft version yet. Turn off "
                                       "\"{switch}\" to see them all.",
                                       switch=tr("For this build")))
                empty.setObjectName("Sub")
                empty.setWordWrap(True)
                empty.setAlignment(Qt.AlignCenter)
                self.grid.addWidget(empty, 0, 0, 1, 2)
            self.grid.activate()
        finally:
            self.grid_host.setUpdatesEnabled(True)
        if saved_focus is not None:
            self._restore_focus(saved_focus)
        if (nav_target is not None and nav is not None and nav.is_showing()
                and self.grid_host.isVisible()):
            card = next(
                (c for c in self._cards if c.mod["id"] == nav_target[0]), None
            )
            if card is not None:
                if not card.isVisible():
                    card.show()
                nav.show_ring(
                    card.action
                    if (nav_target[1] and card.action.isEnabled())
                    else card
                )
        if animate and self._cards:
            fade_in_widget(self.grid_host, 180)

    def _paint_installed(self):
        saved_focus = self._capture_focus(self.installed_host)
        fw = self.win.focusWidget()
        if fw is not None and self.installed_host.isAncestorOf(fw):
            fw.clearFocus()
        layout = self.installed_layout
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        items = sorted(self.installed_items,
                       key=lambda i: (not i["core"], i["name"].lower()))
        for item in items:
            layout.addWidget(InstalledRow(self, item))
        if not items:
            empty = QLabel(tr("No mod in this build yet. Install one from "
                              "{tab}, or import your own.", tab=tr("Browse")))
            empty.setObjectName("Sub")
            empty.setAlignment(Qt.AlignCenter)
            layout.addWidget(empty)
        count = len([i for i in items if not i["core"]])
        self.tabs.setTabText(1, tr("Installed ({n})", n=count) if count
                             else tr("Installed"))
        if saved_focus is not None:
            self._restore_focus(saved_focus)

    def _sync_columns(self):
        columns = self._grid_columns()
        if self._cards and columns != getattr(self, "_columns", columns):
            self._render(animate=False)
        self._columns = columns

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_columns()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_columns()

    # ------------------------------------------------------------ actions
    def _run(self, slot, fn, then, quiet=False, label=None, on_fail=None):
        """Run ``fn`` in a worker; ``then(result)`` on the UI thread.

        A connection that failed is said in plain words, whatever the work:
        offline, with the catalogue cached, Install said "<urlopen error
        [Errno -3] Temporary failure in name resolution>".
        """
        from .gui import Worker  # noqa: PLC0415
        worker = Worker(said_plainly(fn))
        worker.done.connect(then)
        worker.failed.connect(on_fail or (
            lambda message: self._failed(message, quiet)))
        worker.progress.connect(self._progress)
        if not self.win._start_worker(slot, worker):
            return False
        return True

    def _failed(self, message, quiet):
        self._loading_cat = False
        if hasattr(self, "_skeleton_timer"):
            self._skeleton_timer.stop()
        if not self.catalogue and not self._cards:
            # No longer loading: the line above said so until a restart.
            self.count_label.setText("")
            self._clear_grid()
            err_lbl = QLabel(tr("Could not load mods: {error}",
                                error=message))
            err_lbl.setObjectName("Sub")
            err_lbl.setWordWrap(True)
            err_lbl.setAlignment(Qt.AlignCenter)
            self.grid.addWidget(err_lbl, 0, 0, 1, 2)
        self._set_busy(False)
        self._set_op(message)
        if not quiet:
            OreMessageBox.warning(self.win, tr("Mods"), message)

    def _progress(self, got, total):
        if total > 0:
            self.op_bar.setRange(0, 1000)
            self.op_bar.setValue(int(got * 1000 / total))

    def _on_log(self, line):
        self._set_op(line)

    def _set_op(self, text):
        msg = str(text)[:160]
        self.op_label.setText(msg)
        self.foot_bar.setVisible(self.busy or bool(msg.strip()))

    def _set_busy(self, on):
        if on:
            fw = self.win.focusWidget()
            keep = {
                self.search, self.category, self.sort,
                self.compat_switch.switch, self.folder_btn,
                self.dll_settings_btn, self.log_btn, self.tabs.tabBar(),
            }
            if (fw is not None and self.isAncestorOf(fw)
                    and fw not in keep):
                self._saved_focus = self._capture_focus()
                fw.clearFocus()
            else:
                self._saved_focus = None
        self.busy = on
        self.op_bar.setVisible(on)
        if on:
            self.op_bar.setRange(0, 0)
        self.foot_bar.setVisible(on or bool(self.op_label.text().strip()))
        self.build_combo.setEnabled(not on)
        for card in self._cards:
            card.refresh()
        if self._details is not None:
            self._details.refresh()
        self._paint_status()
        self._paint_installed()
        if not on and self._saved_focus is not None:
            saved, self._saved_focus = self._saved_focus, None
            self._restore_focus(saved)

    def _operation(self, label, fn, success):
        if self.busy:
            return
        game_dir = self.current_dir()
        if game_dir is None:
            return
        bridge = self._bridge

        def work(progress=None):
            return fn(game_dir, lambda line: bridge.line.emit(str(line)),
                      progress)

        def done(result):
            self._set_busy(False)
            self._set_op(success(result) if callable(success) else success)
            self._on_build()

        self._set_op(label)
        if self._run("mods-op", work, done, label=label):
            self._set_busy(True)

    def install(self, package_ids, name=None):
        name = name or package_ids[0].rsplit("/", 1)[-1]

        def work(d, log, progress):
            changed = mods.install(d, package_ids, progress=progress, log=log)
            return changed, mods.load_problems(d)

        def success(result):
            changed, problems = result
            if problems:
                QTimer.singleShot(0, lambda: self._warn_problems(problems))
            if not changed:
                return tr("{name} is already up to date.", name=name)
            if problems:
                return trn("Installed {name}, but {mods} cannot load.",
                           "Installed {name}, but {mods} cannot load.",
                           len(problems), name=name,
                           mods=", ".join(problems))
            return tr("Installed {name}. It loads the next time you play "
                      "this build.", name=name)

        self._operation(tr("Installing {name}…", name=name), work, success)

    def _warn_problems(self, problems):
        lines = "\n".join(f"• {folder}: {reason}."
                          for folder, reason in problems.items())
        # The reasons stay in English: bol/mods.py writes them.
        OreMessageBox.warning(
            self.win, tr("A mod cannot load"),
            tr("These mods do not match the LeviLamina installed in this "
               "build and would stop Minecraft while it loads:")
            + "\n\n" + lines + "\n\n" +
            tr("They will be switched off when you press {play}. An update "
               "of the mod, or a word to its author, is what fixes it.",
               play=tr("PLAY")))

    def uninstall(self, package_id, name=None):
        name = name or package_id.rsplit("/", 1)[-1]
        if OreMessageBox.question(
                self.win, tr("Remove mod"),
                tr("Remove {name} from this build?", name=name)
                ) != QMessageBox.Yes:
            return
        self._operation(tr("Removing {name}…", name=name),
                        lambda d, log, progress: mods.uninstall(d, package_id),
                        tr("Removed {name}.", name=name))

    def remove(self, item):
        if item.get("package"):
            return self.uninstall(item["id"] or item["package"], item["name"])
        if OreMessageBox.question(
                self.win, tr("Remove mod"),
                tr("Delete the imported mod {name} from this build?",
                   name=item["name"])) != QMessageBox.Yes:
            return
        self._operation(tr("Removing {name}…", name=item["name"]),
                        lambda d, log, progress: mods.remove_folder(
                            d, item["folder"]),
                        tr("Removed {name}.", name=item["name"]))

    def set_mod_enabled(self, item, on):
        game_dir = self.current_dir()
        try:
            mods.set_enabled(game_dir, item["folder"], on)
        except Exception as exc:  # noqa: BLE001
            OreMessageBox.warning(self.win, tr("Mods"), str(exc))
        self._on_build()

    def _toggle_all(self, on):
        game_dir = self.current_dir()
        if game_dir is None:
            return
        try:
            mods.set_mods_enabled(game_dir, on)
        except Exception as exc:  # noqa: BLE001
            OreMessageBox.warning(self.win, tr("Mods"), str(exc))
        self._on_build()

    def _toggle_force(self, on):
        game_dir = self.current_dir()
        if game_dir is None:
            return
        if on and OreMessageBox.question(
                self.win, tr("Try LeviLamina anyway"),
                tr("LeviLamina is made for one exact Minecraft build: it "
                   "finds the game's code by where it sits in that build. On "
                   "this one it will most likely close or freeze the game at "
                   "start, and mods that do load can misbehave.\n\nNothing "
                   "is changed in your worlds, and switching this off brings "
                   "the build back to vanilla. Try anyway?")
                ) != QMessageBox.Yes:
            self.force_switch.switch.blockSignals(True)
            self.force_switch.switch.setChecked(False)
            self.force_switch.switch.blockSignals(False)
            return
        try:
            mods.set_force_unsupported(game_dir, on)
        except Exception as exc:  # noqa: BLE001
            OreMessageBox.warning(self.win, tr("Mods"), str(exc))
        self._on_build()

    def _ll_action(self):
        self.install([mods.LEVILAMINA], "LeviLamina")

    def _ll_remove(self):
        if OreMessageBox.question(
                self.win, tr("Uninstall LeviLamina"),
                tr("Uninstall LeviLamina from this build? Every mod "
                   "installed from levimc.org goes with it; imported mods "
                   "stay in the mods folder.")) != QMessageBox.Yes:
            return
        self._operation(tr("Uninstalling LeviLamina…"),
                        lambda d, log, progress: mods.uninstall(
                            d, mods.LEVILAMINA),
                        tr("LeviLamina was uninstalled."))

    def _update_all(self):
        def success(changed):
            return (trn("Updated {n} package.", "Updated {n} packages.",
                        len(changed)) if changed
                    else tr("Everything is up to date."))
        self._operation(tr("Looking for updates…"),
                        lambda d, log, progress: mods.update_all(
                            d, progress=progress, log=log),
                        success)

    def _import(self, folder=False, path=None):
        if path is None:
            from .gui import pick_paths  # noqa: PLC0415 - avoids a cycle
            pick_paths(self.win,
                       tr("Import a mod folder") if folder
                       else tr("Import a mod"),
                       tr("LeviLamina mods or a LeviLamina release")
                       + " (*.zip *.dll);;" + tr("All files") + " (*)",
                       lambda paths: self._import(folder, paths[0]),
                       multiple=False, folder=folder)
            return

        def work(d, log, progress):
            # A LeviLamina release downloaded by hand: installed like the
            # button does, with PreLoader and the runtime data it needs.
            if not folder and mods.levilamina_release(path):
                mods.import_levilamina(d, path, progress=progress, log=log)
                return ("levilamina", tr("LeviLamina was installed from "
                                         "{file}.", file=Path(path).name))
            try:
                return mods.import_mod(d, path)
            except mods.ModError as exc:
                if "already installed" not in str(exc):
                    raise
                return ("exists", str(exc))

        def success(result):
            if isinstance(result, tuple):
                if result[0] == "exists":
                    QTimer.singleShot(0, lambda: self._import_overwrite(path))
                return result[1]
            return tr("Imported {name}.", name=result)

        self._operation(tr("Importing {file}…", file=Path(path).name), work,
                        success)

    def _import_overwrite(self, path):
        if OreMessageBox.question(
                self.win, tr("Replace mod"),
                tr("A mod with this name is already in this build. Replace "
                   "it?")) != QMessageBox.Yes:
            return
        self._operation(tr("Importing {file}…", file=Path(path).name),
                        lambda d, log, progress: mods.import_mod(
                            d, path, overwrite=True),
                        lambda name: tr("Replaced {name}.", name=name))

    def _open_mods(self):
        game_dir = self.current_dir()
        if game_dir is None:
            return
        folder = game_dir / "mods"
        folder.mkdir(exist_ok=True)
        self.open_path(folder)

    def _show_log(self):
        game_dir = self.current_dir()
        text = mods.loader_log(game_dir) if game_dir else ""
        OreMessageBox.information(
            self.win,
            tr("Mod loader log"),
            text.strip() or tr("The loader has not written anything yet: "
                               "it writes when the game starts with mods "
                               "on."),
        )

    def _play_this_build(self):
        game_dir = self.current_dir()
        build = next((b for b in self.builds
                      if Path(b["path"]) == game_dir), None)
        if build is None:
            return
        if not self.win.select_build(build["version"],
                                     build.get("edition") == "preview"):
            OreMessageBox.information(
                self.win, tr("Mods"),
                tr("Pick {version} in the version list next to {play}.",
                   version=build["version"], play=tr("PLAY")))
            return
        self.refresh_builds()

    def open_details(self, mod):
        if self._details is not None:
            self._details.close()
        self._details = ModDetails(self, mod)
        self._details.finished.connect(self._details_closed)
        self._details.show()

    def _details_closed(self, *_):
        self._details = None

    def open_path(self, path):
        self.win.open_target(path)

    def open_url(self, url):
        from .gui import _web_link  # noqa: PLC0415 - avoids a cycle
        # The mod's own links come from its page: web links only (#379).
        if _web_link(url):
            self.open_path(url)

    def sizeHint(self):
        return QSize(960, 640)
