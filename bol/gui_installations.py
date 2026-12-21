"""bol.gui_installations — standalone Installations page (official Minecraft Launcher layout).

Keeps installed Minecraft builds, installing new builds, and world backups in
their own top-level Installations destination (no box-in-box, strict Ore UI).
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from .gamesetup import install_build_only
from .gui_profiles import ElidedLabel
from .i18n import tr
from .mc_style import (
    OreMessageBox,
    OreScrollArea,
    OreSkeletonRow,
    enable_smooth_scroll,
    make_block_pixmap,
    make_instant_press,
    wrap_ore_dialog,
)
from .navigation import TabShowsFocus
from .util import progress_step_name

INSTALL_CANCELLED = "Installation cancelled."


def install_build(ver, cancel, progress=None, setup=None):
    """Install one build for the Installations page; ``cancel`` stops it.

    Cancel used to reach the Store download alone (xodus.cancel_download).
    Everything else an installation downloads -- the engine, wine-uwp, the
    Windows files out of Microsoft's ISO, a Windows Update package -- went
    on, holding this profile's lock for as long as it took, while the page
    said "Cancelling download…" and PLAY was refused for an installation the
    player had stopped (#421). Every downloader reports to ``progress``, so
    that is where any of them stops, as on the Play page (LaunchWorker).
    """
    from .log import BolError, Cancelled  # noqa: PLC0415

    def checked(got, total):
        if cancel.is_set():
            raise Cancelled(INSTALL_CANCELLED)
        if progress is not None:
            progress(got, total)

    try:
        (setup or install_build_only)(ver["edition"], ver["tag"],
                                      progress=checked)
    except Cancelled as exc:
        # Not an Exception, so a worker thread would not report it.
        raise BolError(INSTALL_CANCELLED) from exc
    if cancel.is_set():
        raise BolError(INSTALL_CANCELLED)


class _InstallTicks(QObject):
    """An installation's progress, and the step it is from, on its way to
    the page.

    The steps that prepare a UWP build -- wine-uwp, the Windows files, the
    DirectX runtimes, the prefix -- report to the installation's own
    progress, and the page read every one of them as "Downloading <build>…",
    from 0% again each time. Which step reports is known on the thread it
    runs on (bol.util.progress_step), so it is read there and travels with
    the figures; "" is the build itself.
    """
    tick = Signal(str, "qint64", "qint64")


class _SideNote(QLabel):
    """A note at the end of a section's title row: on one line where the
    row has room for it, and wrapped where it has not, as on a window
    960 px wide, instead of cut off. A wrapped QLabel alone asks for a
    narrow block of three lines even where one line would fit."""

    def __init__(self, text=""):
        super().__init__(text)
        self.setWordWrap(True)

    def sizeHint(self):
        margins = self.contentsMargins()
        line = self.fontMetrics().boundingRect(
            QRect(0, 0, 100000, 1000), int(Qt.AlignLeft), self.text())
        width = line.width() + margins.left() + margins.right()
        return QSize(width, self.heightForWidth(width))


class _CatalogueVersionDelegate(QStyledItemDelegate):
    """Clean borderless Ore-UI row for picking a build to install."""

    ROLE_PREVIEW = Qt.UserRole + 1
    ROLE_INSTALLED = Qt.UserRole + 2
    ROLE_SUB = Qt.UserRole + 3

    def sizeHint(self, _option, _index):
        return QSize(0, 48)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing, False)
        rect = option.rect
        theme = getattr(self.parent().window().parent(), "theme", None)
        dark = getattr(theme, "dark", True)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)

        if selected:
            bg = QColor("#383838" if dark else "#d4d4d4")
        elif hovered:
            bg = QColor("#2c2c2c" if dark else "#e4e4e4")
        else:
            bg = QColor("#1f1f1f" if dark else "#f2f2f2")
        painter.fillRect(rect, bg)

        if selected:
            painter.setPen(QColor(getattr(theme, "accent", "#3c8527")))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect.adjusted(1, 1, -2, -2))

        pm = make_block_pixmap(26, preview=bool(index.data(self.ROLE_PREVIEW)))
        ix = rect.left() + 12
        iy = rect.top() + (rect.height() - 26) // 2
        painter.drawPixmap(ix, iy, pm)

        tx = ix + 38
        installed = bool(index.data(self.ROLE_INSTALLED))
        right_reserve = 88 if installed else 14
        tw = max(40, rect.right() - tx - right_reserve)

        f = painter.font()
        f.setBold(True)
        f.setPointSizeF(10.0)
        painter.setFont(f)
        painter.setPen(QColor(getattr(theme, "fg", "#f2f2f2")))
        painter.drawText(QRect(tx, rect.top() + 6, tw, 18),
                         Qt.AlignLeft | Qt.AlignVCenter,
                         str(index.data(Qt.DisplayRole) or ""))

        f_sub = painter.font()
        f_sub.setBold(False)
        f_sub.setPointSizeF(8.5)
        painter.setFont(f_sub)
        painter.setPen(QColor(getattr(theme, "sub", "#9a9a9a")))
        painter.drawText(QRect(tx, rect.top() + 24, tw, 16),
                         Qt.AlignLeft | Qt.AlignVCenter,
                         str(index.data(self.ROLE_SUB) or ""))

        if installed:
            f_tag = painter.font()
            f_tag.setBold(True)
            f_tag.setPointSizeF(8.5)
            painter.setFont(f_tag)
            painter.setPen(QColor(getattr(theme, "green", "#3c8527")))
            painter.drawText(rect.adjusted(0, 0, -14, 0),
                             Qt.AlignRight | Qt.AlignVCenter, tr("Installed"))

        # Subtle separator only between rows (never after the last row)
        if index.model() is not None and index.row() < index.model().rowCount() - 1:
            painter.fillRect(rect.left(), rect.bottom(), rect.width(), 1,
                             QColor("#141414" if dark else "#d0d0d0"))
        painter.restore()


class NewInstallationDialog(TabShowsFocus, QDialog):
    """Frameless Ore-UI dialog to pick & download a new Minecraft version."""

    def __init__(self, win, parent=None):
        super().__init__(parent or win)
        self.win = win
        self.chosen_version: dict | None = None
        self.chosen_label: str = ""
        self._edition_filter = "all"
        self._rows: list[tuple[str, dict]] = []
        # Builds taken off the list here, until the list beside PLAY is read
        # again without them.
        self._forgotten: set[tuple[str, str]] = set()

        self.setModal(True)
        self.resize(540, 560)
        self.setMinimumSize(460, 440)

        frame, _tb, body = wrap_ore_dialog(
            self, tr("New installation"), win.theme, subtitle=tr("Download Minecraft build")
        )

        # Edition filter + search + refresh
        top_filters = QHBoxLayout()
        top_filters.setSpacing(6)
        self._ed_group = QButtonGroup(self)
        self._ed_group.setExclusive(True)
        self._ed_btns = {}
        for key, label in (
            ("all", tr("All")),
            ("release", tr("Stable")),
            ("preview", tr("Preview")),
            ("education", tr("Education")),
            ("uwp", tr("UWP")),
        ):
            b = QPushButton(label)
            b.setObjectName("Toggle")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(28)
            b.clicked.connect(lambda _=False, k=key: self._set_edition(k))
            make_instant_press(b)
            self._ed_group.addButton(b)
            self._ed_btns[key] = b
            top_filters.addWidget(b)
        cur_ed = win._checked_edition_id() if hasattr(win, "_checked_edition_id") else "all"
        init_key = cur_ed if cur_ed in self._ed_btns else "all"
        self._edition_filter = init_key
        self._ed_btns[init_key].setChecked(True)
        top_filters.addStretch(1)

        self.refresh_btn = QPushButton("↻  " + tr("Refresh index"))
        self.refresh_btn.setObjectName("GhostSmall")
        self.refresh_btn.setCursor(Qt.PointingHandCursor)
        self.refresh_btn.setFixedHeight(28)
        self.refresh_btn.clicked.connect(self._refresh_index)
        top_filters.addWidget(self.refresh_btn)
        body.addLayout(top_filters)

        self.search = QLineEdit()
        self.search.setFixedHeight(36)
        self.search.setPlaceholderText(tr("Filter version number (e.g. 26.60, 1.21)…"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_filter)
        body.addWidget(self.search)

        self.list = enable_smooth_scroll(QListWidget())
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setStyleSheet(
            "QListWidget { border: 1px solid #0e0e0e; background: #1f1f1f; padding: 0px; outline: none; }"
            "QListWidget::item { padding: 0px; border: none; }"
        )
        self.list.setItemDelegate(_CatalogueVersionDelegate(self.list))
        self.list.itemDoubleClicked.connect(lambda _it: self._confirm())
        self.list.currentItemChanged.connect(self._on_selection)
        body.addWidget(self.list, 1)

        self.note_lbl = QLabel("")
        self.note_lbl.setObjectName("Muted")
        note_row = QHBoxLayout()
        note_row.setSpacing(10)
        note_row.addWidget(self.note_lbl, 1)
        # The way back for a build added by its link: it stays in the list
        # until the index lists it, and `versions --forget` was the only
        # other way to take it off.
        self.forget_btn = QPushButton(tr("Take off the list"))
        self.forget_btn.setObjectName("GhostSmall")
        self.forget_btn.setCursor(Qt.PointingHandCursor)
        self.forget_btn.setFixedHeight(28)
        self.forget_btn.setToolTip(tr(
            "Forget this build you added by its link. If it is installed, "
            "it stays installed."))
        self.forget_btn.clicked.connect(self._forget_version)
        self.forget_btn.setVisible(False)
        note_row.addWidget(self.forget_btn)
        body.addLayout(note_row)

        # Bottom action buttons
        foot = QHBoxLayout()
        foot.setSpacing(10)
        # A build that is out but not listed yet (#427): the index the list
        # comes from catches up about a day after a release.
        self.add_version_btn = QPushButton("+  " + tr("Add a version"))
        self.add_version_btn.setObjectName("Ghost")
        self.add_version_btn.setCursor(Qt.PointingHandCursor)
        self.add_version_btn.setFixedHeight(34)
        self.add_version_btn.setStyleSheet("padding: 0px 14px;")
        self.add_version_btn.setToolTip(tr(
            "A Minecraft build that is out but not in this list yet"))
        self.add_version_btn.clicked.connect(self._add_version)
        foot.addWidget(self.add_version_btn)
        foot.addStretch(1)
        cancel_b = QPushButton(tr("Cancel"))
        cancel_b.setObjectName("Ghost")
        cancel_b.setCursor(Qt.PointingHandCursor)
        cancel_b.setFixedSize(96, 34)
        cancel_b.setStyleSheet("padding: 0px 14px;")
        cancel_b.clicked.connect(self.reject)
        foot.addWidget(cancel_b)

        self.install_btn = QPushButton(tr("Install"))
        self.install_btn.setObjectName("Primary")
        self.install_btn.setCursor(Qt.PointingHandCursor)
        self.install_btn.setFixedSize(112, 34)
        self.install_btn.setStyleSheet("padding: 0px 14px;")
        self.install_btn.setDefault(True)
        self.install_btn.setEnabled(False)
        self.install_btn.clicked.connect(self._confirm)
        foot.addWidget(self.install_btn)
        body.addLayout(foot)

        self._populate()
        # As wide as its row of filters needs: at 540 px "↻ Refresh index"
        # was cut at both ends in most languages ("Actualiser l'inde").
        self.ensurePolished()
        self.layout().activate()
        need = self.minimumSizeHint().width()
        self.setMinimumWidth(max(self.minimumWidth(), need))
        self.resize(max(self.width(), need), self.height())

    def _set_edition(self, key: str):
        self._edition_filter = key
        self._populate()

    def _refresh_index(self):
        self.refresh_btn.setEnabled(False)
        self.note_lbl.setText(tr("Refreshing Microsoft's build index…"))

        def _after():
            try:
                self.refresh_btn.setEnabled(True)
                self._populate()
            except RuntimeError:
                pass

        self.win.refresh_versions(ignore_cache=True, on_done=_after)

    def _add_version(self):
        dlg = AddVersionDialog(self.win, parent=self)
        if dlg.exec() != QDialog.Accepted:
            return
        self._wanted_tag = dlg.added_version
        self._refresh_index()

    def _populate(self):
        labels = list(self.win.ui_state.get("labels") or [])
        versions = list(self.win.ui_state.get("versions") or [])
        installed = self.win._installed_labels() if hasattr(self.win, "_installed_labels") else set()
        self.list.clear()
        self._rows = []

        for lab, ver in zip(labels, versions):
            ed = ver.get("edition")
            ed_id = _entry_edition_id(ver)
            if self._edition_filter != "all" and ed_id != self._edition_filter:
                continue
            if ver.get("source") == "added" and \
                    (ed_id, str(ver.get("tag") or "")) in self._forgotten:
                continue
            is_beta = bool(ver.get("beta")) or ed_id == "preview"
            if is_beta:
                sub = tr("Preview")
            elif ed_id == "release":
                sub = tr("Stable")
            elif isinstance(ed, dict) and ed.get("name"):
                sub = ed["name"]
            else:
                sub = tr("Stable")
            it = QListWidgetItem(lab)
            it.setData(_CatalogueVersionDelegate.ROLE_PREVIEW, is_beta)
            it.setData(_CatalogueVersionDelegate.ROLE_INSTALLED, lab in installed)
            line = f"{sub}  ·  {ver.get('tag', '')}"
            origin = build_source_label(ver.get("source"))
            if origin:
                line += f"  ·  {origin}"
            it.setData(_CatalogueVersionDelegate.ROLE_SUB, line)
            it.setData(Qt.UserRole + 10, (lab, ver))
            self.list.addItem(it)
            self._rows.append((lab, ver))

        if not self._rows:
            self.note_lbl.setText(tr("No online versions loaded yet — check your connection or click Refresh index."))
        else:
            self.note_lbl.setText(tr("{count} builds available.", count=len(self._rows)))
        self._apply_filter()
        wanted = getattr(self, "_wanted_tag", None)
        if wanted:
            # The build just added: show it picked, ready to install.
            for i in range(self.list.count()):
                it = self.list.item(i)
                data = it.data(Qt.UserRole + 10)
                if data and data[1].get("tag") == wanted and not it.isHidden():
                    self.list.setCurrentItem(it)
                    self._wanted_tag = None
                    break

    def _apply_filter(self):
        q = self.search.text().strip().lower()
        first_visible = None
        for i in range(self.list.count()):
            it = self.list.item(i)
            sub = str(it.data(_CatalogueVersionDelegate.ROLE_SUB) or "").lower()
            hide = bool(q) and q not in it.text().lower() and q not in sub
            it.setHidden(hide)
            if not hide and first_visible is None:
                first_visible = it
        if first_visible is not None:
            self.list.setCurrentItem(first_visible)
        else:
            self.list.setCurrentItem(None)
        self._on_selection(self.list.currentItem(), None)

    def _on_selection(self, current, _prev):
        data = current.data(Qt.UserRole + 10) if current is not None else None
        self.forget_btn.setVisible(bool(
            data and not current.isHidden()
            and data[1].get("source") == "added"))
        if current is None or current.isHidden():
            self.install_btn.setEnabled(False)
            return
        already = bool(current.data(_CatalogueVersionDelegate.ROLE_INSTALLED))
        self.install_btn.setText(tr("Select") if already else tr("Install"))
        self.install_btn.setEnabled(True)

    def _confirm(self):
        it = self.list.currentItem()
        if it is None or it.isHidden():
            return
        data = it.data(Qt.UserRole + 10)
        if not data:
            return
        self.chosen_label, self.chosen_version = data
        self.accept()

    def _forget_version(self):
        """Take the build picked, one the player added by its link, off the
        list (extrabuilds.forget_build, as `versions --forget`)."""
        from . import extrabuilds  # noqa: PLC0415

        it = self.list.currentItem()
        data = it.data(Qt.UserRole + 10) if it is not None else None
        if not data or data[1].get("source") != "added":
            return
        ver = data[1]
        ed_id = _entry_edition_id(ver)
        tag = str(ver.get("tag") or "")
        try:
            extrabuilds.forget_build(ed_id, tag)
        except OSError as exc:
            self.note_lbl.setText(tr(
                "{version} could not be taken off the list: {why}",
                version=tag, why=exc.strerror or exc))
            return
        self._forgotten.add((ed_id, tag))
        said = tr("{version} was taken off the list. If it is installed, it "
                  "stays installed.", version=tag)
        self._populate()
        self.note_lbl.setText(said)

        def _after():
            try:
                self._populate()
                self.note_lbl.setText(said)
            except RuntimeError:
                pass

        # The list beside PLAY, without it: from the index already read.
        self.win.refresh_versions(on_done=_after)


def _entry_edition_id(ver):
    """The edition id of one entry of the list beside PLAY."""
    ed = ver.get("edition")
    if isinstance(ed, dict):
        return ed.get("id") or "release"
    if isinstance(ed, str) and ed:
        return ed
    return "preview" if ver.get("beta") else "release"


def build_source_label(source):
    """How the build list marks a build the GdkLinks index lacks (#427)."""
    if source == "store":
        return tr("From the Microsoft Store, not in the list yet")
    if source == "added":
        return tr("Added by you")
    return ""


class AddVersionDialog(TabShowsFocus, QDialog):
    """Add a Minecraft build the version list does not show yet (#427).

    The list comes from a community index that catches up with the Store
    about a day after a release. The launcher asks the Store itself every
    few hours (bol.extrabuilds); this is for the player who wants it now:
    ask the Store again, or paste the build's download link.
    """

    def __init__(self, win, parent=None):
        super().__init__(parent or win)
        self.win = win
        self.added_version = None
        self._busy = False
        self.setModal(True)
        self.resize(560, 470)
        self.setMinimumSize(480, 420)

        _frame, _tb, body = wrap_ore_dialog(
            self, tr("Add a version"), win.theme,
            subtitle=tr("A Minecraft build that is not in the list yet"))

        intro = QLabel(tr(
            "New Minecraft versions reach the list about a day after they "
            "come out. The launcher also asks the Microsoft Store for its "
            "newest version every few hours. To get one right now, ask the "
            "Store again or paste the version's download link."))
        intro.setWordWrap(True)
        body.addWidget(intro)

        store_row = QHBoxLayout()
        store_row.setSpacing(8)
        self.store_btn = QPushButton(tr("Ask the Microsoft Store"))
        self.store_btn.setObjectName("Ghost")
        self.store_btn.setCursor(Qt.PointingHandCursor)
        self.store_btn.setFixedHeight(34)
        self.store_btn.setStyleSheet("padding: 0px 14px;")
        self.store_btn.clicked.connect(self._ask_store)
        make_instant_press(self.store_btn)
        store_row.addWidget(self.store_btn)
        store_row.addStretch(1)
        body.addLayout(store_row)

        heading = QLabel(tr("DOWNLOAD LINK"))
        heading.setObjectName("SectionTitle")
        body.addWidget(heading)
        self.links = QPlainTextEdit()
        self.links.setPlaceholderText(
            "http://assets1.xboxlive.com/…/"
            "Microsoft.MinecraftUWP_1.26.6601.0_x64__8wekyb3d8bbwe.msixvc")
        self.links.setFixedHeight(84)
        self.links.textChanged.connect(self._check)
        body.addWidget(self.links)

        self.verdict = QLabel("")
        self.verdict.setWordWrap(True)
        body.addWidget(self.verdict)

        note = QLabel(tr(
            "Only links to Microsoft's servers are accepted. Your account "
            "still has to own Minecraft: the download asks Microsoft for "
            "the licence, as for every version."))
        note.setObjectName("Muted")
        note.setWordWrap(True)
        body.addWidget(note)
        body.addStretch(1)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        foot.addStretch(1)
        cancel_b = QPushButton(tr("Cancel"))
        cancel_b.setObjectName("Ghost")
        cancel_b.setCursor(Qt.PointingHandCursor)
        cancel_b.setFixedSize(96, 34)
        cancel_b.setStyleSheet("padding: 0px 14px;")
        cancel_b.clicked.connect(self.reject)
        foot.addWidget(cancel_b)
        self.add_btn = QPushButton(tr("Add"))
        self.add_btn.setObjectName("Primary")
        self.add_btn.setCursor(Qt.PointingHandCursor)
        self.add_btn.setFixedSize(112, 34)
        self.add_btn.setStyleSheet("padding: 0px 14px;")
        self.add_btn.setEnabled(False)
        self.add_btn.clicked.connect(self._add)
        foot.addWidget(self.add_btn)
        body.addLayout(foot)

    def _say(self, text, good=None):
        theme = self.win.theme
        colour = (getattr(theme, "green", "#3c8527") if good
                  else getattr(theme, "red", "#ca3636") if good is False
                  else getattr(theme, "sub", "#9a9a9a"))
        self.verdict.setStyleSheet(f"color: {colour};")
        self.verdict.setText(text)

    def _check(self):
        """Read the pasted links as they are typed; no network yet."""
        from . import extrabuilds  # noqa: PLC0415

        text = self.links.toPlainText().strip()
        if not text:
            self._say("")
            self.add_btn.setEnabled(False)
            return
        try:
            build = extrabuilds.check_links(text)
        except extrabuilds.ExtraBuildError as exc:
            self._say(str(exc), good=False)
            self.add_btn.setEnabled(False)
            return
        name = (extrabuilds.edition(build["edition"]) or {}).get("name", "")
        self._say(tr("{name} {version} — {count} link(s)", name=name,
                     version=build["version"], count=len(build["urls"])),
                  good=True)
        self.add_btn.setEnabled(not self._busy)

    def _run(self, name, work, done, failed):
        from .gui import Worker  # noqa: PLC0415

        self._busy = True
        self.add_btn.setEnabled(False)
        self.store_btn.setEnabled(False)

        def finish():
            self._busy = False
            self.store_btn.setEnabled(True)

        def on_done(result):
            finish()
            done(result)

        def on_fail(message):
            finish()
            failed(message)

        worker = Worker(work)
        worker.done.connect(on_done)
        worker.failed.connect(on_fail)
        if not self.win._start_worker(name, worker):
            finish()

    def _add(self):
        from . import extrabuilds  # noqa: PLC0415

        text = self.links.toPlainText()
        self._say(tr("Checking the link with Microsoft's server…"))

        def done(build):
            self.added_version = build["version"]
            self.accept()

        def failed(message):
            # Why, kept on screen. _check() was called here to let Add be
            # pressed again, and it said the links' own green verdict over
            # the reason at once: the player never saw why nothing was added.
            self._say(message, good=False)
            self.add_btn.setEnabled(bool(self.links.toPlainText().strip()))

        self._run("add-version", lambda: extrabuilds.add_build(text),
                  done, failed)

    def _ask_store(self):
        from . import extrabuilds  # noqa: PLC0415

        if not extrabuilds._preauth_ready():
            self._say(tr(
                "The Store can only be asked once you have played with your "
                "Xbox account signed in. Paste the download link instead."),
                good=False)
            return
        self._say(tr("Asking the Microsoft Store…"))

        def work():
            found = []
            for entry in extrabuilds.indexed_editions():
                build = extrabuilds.store_lookup(entry["id"], force=True)
                if build:
                    listed = build["version"] in extrabuilds._index_versions(
                        entry["id"])
                    found.append((entry["name"], build["version"], listed))
            return found

        def done(found):
            if not found:
                self._say(tr(
                    "The Microsoft Store did not answer. Try again later, "
                    "or paste the download link."), good=False)
                return
            new = [f"{name} {version}" for name, version, listed in found
                   if not listed]
            if not new:
                self._say(tr("The list already has the Store's newest "
                             "versions: {builds}.", builds=", ".join(
                                 f"{n} {v}" for n, v, _ in found)))
                return
            self.added_version = next(
                v for _n, v, listed in found if not listed)
            self._say(tr("Added from the Microsoft Store: {builds}.",
                         builds=", ".join(new)), good=True)
            self.accept()

        self._run("ask-store", work, done,
                  lambda message: self._say(message, good=False))


class InstallationsPage(QWidget):
    """Standalone Installations view mirroring the official Minecraft Launcher."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self._all_builds: list[dict] = []
        self._installing = False
        self._install_cancel = threading.Event()
        # Kept until the next installation: ticks still queued for the page
        # when the installation ends are delivered, not dropped with it.
        self._install_ticks = None
        self._build_ui()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Layered Ore-UI top header band (aligned to 24px global keyline)
        header_band = QFrame()
        header_band.setObjectName("ContentHeaderBand")
        head = QHBoxLayout(header_band)
        head.setContentsMargins(24, 16, 24, 14)
        head.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(3)
        page_title = QLabel(tr("Installations"))
        page_title.setObjectName("Title")
        title_col.addWidget(page_title)
        sub = QLabel(tr("Manage downloaded Minecraft versions, install new builds, and restore world backups."))
        sub.setObjectName("Muted")
        # It wraps rather than widen the window: a page 960 px wide has no
        # room for it on one line in some languages.
        sub.setWordWrap(True)
        title_col.addWidget(sub)
        head.addLayout(title_col, 1)

        self.new_install_btn = QPushButton("+  " + tr("New installation"))
        self.new_install_btn.setObjectName("Primary")
        self.new_install_btn.setCursor(Qt.PointingHandCursor)
        self.new_install_btn.setFixedHeight(34)
        self.new_install_btn.setStyleSheet("padding: 0px 14px;")
        self.new_install_btn.clicked.connect(self.open_new_install_dialog)
        head.addWidget(self.new_install_btn)

        self.refresh_btn = QPushButton(tr("Refresh"))
        self.refresh_btn.setObjectName("Ghost")
        self.refresh_btn.setCursor(Qt.PointingHandCursor)
        self.refresh_btn.setFixedHeight(34)
        self.refresh_btn.setStyleSheet("padding: 0px 14px;")
        self.refresh_btn.clicked.connect(self.opened)
        head.addWidget(self.refresh_btn)
        outer.addWidget(header_band)

        # Inline installation progress banner (hidden when idle)
        self.install_bar = QFrame()
        self.install_bar.setObjectName("PlayBar")
        ib = QHBoxLayout(self.install_bar)
        ib.setContentsMargins(24, 10, 24, 10)
        ib.setSpacing(12)
        self.install_status = QLabel("")
        self.install_status.setStyleSheet("font-weight: 600;")
        ib.addWidget(self.install_status, 1)
        self.install_progress = QProgressBar()
        self.install_progress.setFixedWidth(220)
        self.install_progress.setFixedHeight(8)
        self.install_progress.setTextVisible(False)
        ib.addWidget(self.install_progress)
        self.cancel_install_btn = QPushButton(tr("Cancel"))
        self.cancel_install_btn.setObjectName("DangerSmall")
        self.cancel_install_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_install_btn.setFixedHeight(28)
        self.cancel_install_btn.clicked.connect(self._cancel_install)
        ib.addWidget(self.cancel_install_btn)
        self.install_bar.hide()
        outer.addWidget(self.install_bar)

        # Scrollable content: flat layered sections (NO box-in-box!)
        scroll = OreScrollArea()
        body = QWidget()
        bv = QVBoxLayout(body)
        bv.setContentsMargins(24, 16, 24, 24)
        bv.setSpacing(16)

        # Search filter
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Filter installed versions…"))
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(36)
        self.search.setMaximumWidth(360)
        self.search.textChanged.connect(self._apply_filter)
        bv.addWidget(self.search)

        # Section 1: Installed builds (crisp matte Ore-UI rows, no divider clutter)
        sec_head = QHBoxLayout()
        t1 = QLabel(tr("INSTALLED VERSIONS"))
        t1.setObjectName("SectionTitle")
        sec_head.addWidget(t1)
        sec_head.addStretch(1)
        self.summary_label = _SideNote(tr("Scanning installed versions…"))
        self.summary_label.setObjectName("Muted")
        sec_head.addWidget(self.summary_label)
        bv.addLayout(sec_head)

        self.rows_box = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_box)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(8)
        bv.addWidget(self.rows_box)

        bv.addSpacing(12)

        # Section 2: World Backups (separated by clean spacing, no redundant divider)
        b_head = QHBoxLayout()
        t2 = QLabel(tr("WORLD BACKUPS"))
        t2.setObjectName("SectionTitle")
        b_head.addWidget(t2)
        b_head.addStretch(1)
        self.backups_summary = QLabel(tr("Reading backups…"))
        self.backups_summary.setObjectName("Muted")
        b_head.addWidget(self.backups_summary)
        bv.addLayout(b_head)

        self.backups_layout = QVBoxLayout()
        self.backups_layout.setContentsMargins(0, 0, 0, 0)
        self.backups_layout.setSpacing(8)
        bv.addLayout(self.backups_layout)

        b_actions = QHBoxLayout()
        b_actions.setSpacing(10)
        copy_btn = QPushButton(tr("Copy worlds to Preview"))
        copy_btn.setObjectName("Ghost")
        copy_btn.setCursor(Qt.PointingHandCursor)
        copy_btn.setFixedHeight(32)
        copy_btn.setStyleSheet("padding: 0px 14px;")
        copy_btn.clicked.connect(self.win._copy_to_preview)
        b_actions.addWidget(copy_btn)
        open_btn = QPushButton(tr("Open backups folder"))
        open_btn.setObjectName("Ghost")
        open_btn.setCursor(Qt.PointingHandCursor)
        open_btn.setFixedHeight(32)
        open_btn.setStyleSheet("padding: 0px 14px;")
        open_btn.clicked.connect(self.win._open_backups)
        b_actions.addWidget(open_btn)
        b_actions.addStretch(1)
        bv.addLayout(b_actions)

        bv.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

    def open_new_install_dialog(self):
        """Open the New installation dialog to download or select a Minecraft build."""
        if self._installing:
            OreMessageBox.information(
                self.win, tr("Installation in progress"),
                tr("Wait for the current download or launch to finish "
                   "before installing another build."))
            return
        if self.win.ui_state.get("busy"):
            play_worker = getattr(self.win, "_workers", {}).get("play")
            game_running = (
                bool(self.win.ui_state.get("launch_active"))
                and not bool(getattr(play_worker, "_setting_up", False))
            )
            if not game_running:
                OreMessageBox.information(
                    self.win, tr("Operation in progress"),
                    tr("Wait for the current download or launch to finish "
                       "before installing another build."))
                return
        dlg = NewInstallationDialog(self.win, parent=self.win)
        if dlg.exec() != QDialog.Accepted or not dlg.chosen_version:
            return
        ver = dlg.chosen_version
        label = dlg.chosen_label
        installed = self.win._installed_labels() if hasattr(self.win, "_installed_labels") else set()
        if label in installed:
            self.win.set_version(label)
            self.win.go_home()
            return
        self._start_install_build(ver, label)

    def _set_install_progress_phase(self, phase: str):
        bar = self.install_progress
        if bar.property("phase") != phase:
            bar.setProperty("phase", phase)
            style = bar.style()
            if style is not None:
                style.unpolish(bar)
                style.polish(bar)

    def _hide_install_bar(self):
        if self.cancel_install_btn.hasFocus():
            self.cancel_install_btn.clearFocus()
        self.install_bar.hide()

    def _start_install_build(self, ver: dict, label: str):
        from .gui import NAMED_PROGRESS, Worker  # noqa: PLC0415
        from .xodus import download_stage  # noqa: PLC0415

        self._installing = True
        cancel = self._install_cancel = threading.Event()
        self.new_install_btn.setEnabled(False)
        self._set_install_progress_phase("")
        self.install_status.setText(tr("Preparing {label}…").format(label=label))
        self.install_progress.setRange(0, 0)
        self.install_bar.show()

        ticks = self._install_ticks = _InstallTicks()
        exc_kind = {"needs_signin": False, "not_owned": False}

        def work():
            from .xodus import NotOwned, NotSignedIn  # noqa: PLC0415

            def report(got, total):
                ticks.tick.emit(progress_step_name() or "", got, total)
            try:
                install_build(ver, cancel, report)
            except NotSignedIn:
                exc_kind["needs_signin"] = True
                raise
            except NotOwned:
                exc_kind["not_owned"] = True
                raise
            return label

        def on_progress(step, got, total):
            named = NAMED_PROGRESS.get(step)
            if named is not None:
                # A step of a UWP build's preparation, in PLAY's words.
                counted = "{pct}" in named
                self._set_install_progress_phase(
                    "downloading" if counted else "installing")
                if counted and total > 0:
                    got = min(max(int(got), 0), int(total))
                    self.install_progress.setRange(0, 1000)
                    self.install_progress.setValue(int(got * 1000 // total))
                    self.install_status.setText(
                        tr(named).format(pct=int(got * 100 // total)))
                else:
                    self.install_progress.setRange(0, 0)
                    if not counted:
                        self.install_status.setText(tr(named))
                return
            stage = download_stage()
            installing = stage == "installing"
            self._set_install_progress_phase(
                "installing" if installing else "downloading")
            if total > 0:
                got = min(max(int(got), 0), int(total))
                pct = int(got * 100 // total)
                self.install_progress.setRange(0, 1000)
                self.install_progress.setValue(int(got * 1000 // total))
                if installing:
                    self.install_status.setText(
                        tr("Installing {label}…  {pct}%").format(
                            label=label, pct=pct))
                else:
                    self.install_status.setText(
                        tr("Downloading {label}…  {pct}%").format(
                            label=label, pct=pct))
            else:
                self.install_progress.setRange(0, 0)
                if installing:
                    self.install_status.setText(
                        tr("Installing {label}…").format(label=label))
                elif stage == "downloading":
                    self.install_status.setText(
                        tr("Downloading {label}…").format(label=label))
                else:
                    self.install_status.setText(
                        tr("Preparing {label}…").format(label=label))

        def on_done(installed_label):
            self._installing = False
            self.new_install_btn.setEnabled(True)
            self._set_install_progress_phase("")
            self._hide_install_bar()
            if not self.win.ui_state.get("launch_active"):
                self.win.set_version(installed_label)
            self.win.refresh_builds()
            self.win.set_status(
                tr("Installed {label} — ready to play.").format(
                    label=installed_label),
                self.win.theme.green)

        def on_fail(message):
            self._installing = False
            self.new_install_btn.setEnabled(True)
            self._set_install_progress_phase("")
            self._hide_install_bar()
            if (cancel.is_set() or message == INSTALL_CANCELLED
                    or "cancelled" in message.lower()):
                self.win.set_status(tr("Installation cancelled."))
                return
            if exc_kind["not_owned"]:
                # Not a sign-in over the account Microsoft just refused: the
                # same "Use another account" as PLAY's, and why a copy the
                # player has may not count (#529).
                self.win._offer_another_download_account(
                    ver.get("edition"),
                    then=lambda: self._start_install_build(ver, label))
                return
            if exc_kind["needs_signin"]:
                # A session Microsoft refused is signed out by now (#512).
                self.win._refresh_accounts()
                if self.win._offer_store_account_link(message):
                    self.win._link_store_account(
                        then=lambda: self._start_install_build(ver, label)
                    )
                    return
            OreMessageBox.warning(
                self.win,
                tr("Could not install {label}").format(label=label),
                message[:2000])

        worker = Worker(work)
        ticks.tick.connect(on_progress)
        worker.done.connect(on_done)
        worker.failed.connect(on_fail)
        if not self.win._start_worker("install-build", worker):
            self._installing = False
            self.new_install_btn.setEnabled(True)
            self._set_install_progress_phase("")
            self._hide_install_bar()

    def _cancel_install(self):
        from .xodus import cancel_download  # noqa: PLC0415
        self._install_cancel.set()
        cancel_download()
        self.install_status.setText(tr("Cancelling…"))

    def opened(self):
        """Refresh installed builds and world backups when the tab opens."""
        if not self._all_builds:
            self._clear_layout(self.rows_layout)
            for _ in range(2):
                self.rows_layout.addWidget(OreSkeletonRow(theme=self.win.theme))
        self.win.refresh_builds()
        if hasattr(self.win, "refresh_backups_async"):
            self.win.refresh_backups_async()
        else:
            self.win.refresh_backups()

    def set_builds(self, builds: list[dict], summary: str):
        self._all_builds = list(builds or [])
        self.summary_label.setText(summary)
        self._apply_filter()

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _apply_filter(self):
        self._clear_layout(self.rows_layout)
        q = self.search.text().strip().lower()
        shown = [
            b for b in self._all_builds
            if not q or q in f"{b.get('name', '')} {b.get('version', '')}".lower()
        ]
        if not shown:
            empty = QLabel(
                tr("No installed builds match your search.")
                if q else tr("No Minecraft builds installed yet — click \"+ New installation\" above to download one.")
            )
            empty.setObjectName("Sub")
            # Wrapped: in French it is wider than a page 960 px wide.
            empty.setWordWrap(True)
            empty.setContentsMargins(0, 14, 0, 14)
            self.rows_layout.addWidget(empty)
            return

        for build in shown:
            self.rows_layout.addWidget(self._make_build_row(build))

    def _make_build_row(self, build: dict) -> QWidget:
        row = QFrame()
        row.setObjectName("ProfileCard")
        row.setFixedHeight(66)
        h = QHBoxLayout(row)
        h.setContentsMargins(14, 10, 14, 10)
        h.setSpacing(14)

        is_beta = bool(build.get("beta", False)) or "preview" in str(build.get("name", "")).lower()
        icon = QLabel()
        icon.setFixedSize(34, 34)
        icon.setPixmap(make_block_pixmap(34, preview=is_beta))
        h.addWidget(icon)

        meta = QVBoxLayout()
        meta.setSpacing(2)
        title = QLabel(f"{build.get('name', 'Minecraft')}  {build.get('version', '')}")
        title.setStyleSheet("font-weight:700; font-size:14px;")
        meta.addWidget(title)
        facts = []
        if hasattr(self.win, "_fmt_size"):
            facts.append(self.win._fmt_size(build.get("size") or 0))
        facts += self._build_notes(build)
        facts.append(str(build.get("path", "")))
        # The facts first: the path is what gives way, with a "…".
        sub = ElidedLabel("  ·  ".join(fact for fact in facts if fact),
                          Qt.ElideRight)
        sub.setObjectName("Muted")
        meta.addWidget(sub)
        h.addLayout(meta, 1)

        play_b = QPushButton(tr("Play"))
        play_b.setObjectName("Primary")
        play_b.setCursor(Qt.PointingHandCursor)
        play_b.setFixedSize(78, 32)
        play_b.setStyleSheet("padding: 0px 12px;")
        play_b.clicked.connect(lambda _=False, b=build: self._play_build(b))
        h.addWidget(play_b)

        folder_b = QPushButton(tr("Folder"))
        folder_b.setObjectName("Ghost")
        folder_b.setCursor(Qt.PointingHandCursor)
        folder_b.setFixedHeight(32)
        folder_b.setStyleSheet("padding: 0px 12px;")
        folder_b.clicked.connect(lambda _=False, b=build: self.win._open_folder(b["path"]))
        h.addWidget(folder_b)

        # A folder the player pointed the launcher at stays theirs: the
        # launcher refuses to delete it, so it does not offer to. Remove was
        # there, and its confirmation said it would delete the folder.
        if build.get("managed", True):
            rm_b = QPushButton(tr("Remove"))
            rm_b.setObjectName("DangerSmall")
            rm_b.setCursor(Qt.PointingHandCursor)
            rm_b.setFixedHeight(32)
            rm_b.setStyleSheet("padding: 0px 12px;")
            rm_b.clicked.connect(
                lambda _=False, b=build: self.win._remove_build(b))
            h.addWidget(rm_b)

        return row

    @staticmethod
    def _build_notes(build: dict) -> list[str]:
        """The short, true things to say about one build under its name."""
        notes = []
        if build.get("in_use"):
            notes.append(tr("in use"))
        if build.get("playable") is False:
            # A Store build that lost the package its executable is decrypted
            # from: it looks installed and cannot start (#216).
            notes.append(tr("incomplete: PLAY downloads it again"))
        if build.get("legacy"):
            notes.append(tr("installed before the move to the Microsoft Store"))
        elif not build.get("managed", True):
            notes.append(tr("your own folder: the launcher does not remove it"))
        return notes

    def _play_build(self, build: dict):
        """PLAY on this row's build.

        It was looked up by version alone, as a Bedrock or Preview build: an
        Education, UWP or Store title's row found nothing, and PLAY started
        whatever was picked beside it, another game.
        """
        edition = build.get("edition")
        is_beta = bool(build.get("beta", False)) or edition == "preview"
        # The picker names a downloaded build by its folder: a Store
        # title's is "current", whatever build number it holds.
        tag = (Path(build["path"]).name if build.get("managed") and edition
               else build.get("version", ""))
        if not self.win.select_build(tag, is_beta, edition):
            self.win.warn_box(
                tr("Not in the version list"),
                tr("{name} {version} is not in the list of versions next "
                   "to PLAY yet. Wait for the list to finish loading, or "
                   "pick it there.",
                   name=build.get("name") or "Minecraft",
                   version=build.get("version", "")))
            return
        self.win.go_home()
        self.win.do_play()

    def set_backups(self, backups: list, summary: str):
        self._clear_layout(self.backups_layout)
        if not backups:
            self.backups_summary.setText(tr("0 backups"))
            empty = QLabel(tr("No backups yet — worlds are backed up automatically before switching versions."))
            empty.setObjectName("Muted")
            self.backups_layout.addWidget(empty)
            return
        self.backups_summary.setText(summary)
        for bk in backups:
            self.backups_layout.addWidget(self.win._backup_row(bk))
