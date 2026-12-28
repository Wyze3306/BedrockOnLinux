"""bol.gui_shortcuts — the Shortcuts page and its editor (#392).

One card per shortcut: its icon, its name, what it starts (the game, the
build, the profile), where it is (the app menu, the desktop) and how it
starts. Play starts it the way its menu entry does; Edit opens the editor;
the ⋯ menu copies the command for Steam and removes it. Under the list, the
builds installed on this machine that no shortcut starts yet, one click from
having one.

The editor is a dialog: name and icon, the game, the version, the profile,
what a click does (the launcher opening and starting the game by itself, or
the game alone), the options, and where it goes.

:func:`start_pending` is the other half of a shortcut that opens the
launcher: the window it opened picks the shortcut's build next to PLAY and
presses it, once the list of builds is loaded.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import icons, javaedition, shortcuts, steamlaunch
from .gui_profiles import (
    COMPACT_BELOW,
    ElidedLabel,
    _Card,
    action_button,
    badge,
)
from .i18n import tr
from .log import BolError
from .mc_style import (
    OreScrollArea,
    make_block_pixmap,
    popup_ore_menu,
    wrap_ore_dialog,
)
from .navigation import TabShowsFocus
from .profiles import current_profile_info, list_profiles

ICON = 48
#: How long a shortcut that opened the launcher waits for the list of
#: builds before it gives up and says so.
START_TIMEOUT_MS = 90_000


def _pixmap(item, size, art=None):
    """A shortcut's icon at ``size``, sharp on a HiDPI screen."""
    icon_kind = item.get("icon") or shortcuts.ICON_EDITION
    edition = item.get("edition") or "release"
    if (
        art is None
        and icon_kind == shortcuts.ICON_EDITION
        and edition in ("release", "preview")
    ):
        if not shortcuts.badge_text(item):
            return make_block_pixmap(size, preview=(edition == "preview"))
        ratio = 2
        pixmap = QPixmap()
        try:
            pixmap.loadFromData(shortcuts.render_icon(item, size=size * ratio))
            if not pixmap.isNull():
                pixmap.setDevicePixelRatio(ratio)
                return pixmap
        except Exception:  # noqa: BLE001
            pass
        return make_block_pixmap(size, preview=(edition == "preview"))

    pixmap = QPixmap()
    path = shortcuts.icon_file(item)
    if art is None and path.is_file():
        pixmap.load(str(path))
    if pixmap.isNull():
        try:
            pixmap.loadFromData(shortcuts.render_icon(item, art=art))
        except Exception:  # noqa: BLE001 - an empty square, not a failure
            if edition in ("release", "preview"):
                return make_block_pixmap(size, preview=(edition == "preview"))
            pixmap = QPixmap(size, size)
            pixmap.fill(Qt.transparent)
    ratio = 2
    scaled = pixmap.scaled(size * ratio, size * ratio, Qt.KeepAspectRatio,
                           Qt.SmoothTransformation)
    scaled.setDevicePixelRatio(ratio)
    return scaled


def _target(item):
    """(build it starts now or None, why not in the player's language)."""
    try:
        _entry, version, _folder = shortcuts.resolve(item)
        return version, ""
    except BolError as exc:
        if shortcuts.edition(item["edition"]) is None or \
                javaedition.is_java(item["edition"]):
            return None, str(exc)
        game = shortcuts.game_name(item["edition"])
        if item["version"] == shortcuts.LATEST:
            return None, tr("{game} is not installed.", game=game)
        return None, tr("{game} {version} is not installed any more.",
                        game=game, version=item["version"])


def _places(item):
    places = [label for label, on in ((tr("App menu"), item["menu"]),
                                      (tr("Desktop"), item["desktop"])) if on]
    return " · ".join(places)


def _default_name(edition_id, version=shortcuts.LATEST):
    """shortcuts.default_name() in the player's language: the name a new
    shortcut gets, and so its app menu entry's."""
    name = shortcuts.game_name(edition_id)
    if shortcuts.single_build(edition_id):
        return name
    if version == shortcuts.LATEST:
        return tr("{game} (Latest)", game=name)
    return f"{name} ({version})"


def _describe(item):
    """shortcuts.describe() in the player's language: "Minecraft Bedrock,
    newest installed", "Minecraft Bedrock 1.21.120.4"."""
    name = shortcuts.game_name(item["edition"])
    if shortcuts.single_build(item["edition"]):
        return name
    if item["version"] == shortcuts.LATEST:
        return tr("{game}, newest installed", game=name)
    return f"{name} {item['version']}"


def _profile_label(item):
    """The profile a shortcut plays in, "Default" in the player's language."""
    if not item["profile"]:
        return tr("Default")
    return shortcuts.profile_label(item)


def _warn_badge(text):
    label = badge(text, "quiet")
    label.setStyleSheet("color:#e0574a;")
    return label


class ShortcutCard(_Card):
    """One shortcut: what it starts, where it is, Play / Edit / ⋯."""

    def __init__(self, page, item):
        super().__init__("ProfileCard")
        self.page = page
        self.item = item
        self.setProperty("active", "false")
        body = QHBoxLayout()
        body.setSpacing(14)
        self.icon = QLabel()
        self.icon.setFixedSize(ICON, ICON)
        self.icon.setPixmap(_pixmap(item, ICON))
        body.addWidget(self.icon, 0, Qt.AlignTop)

        text = QVBoxLayout()
        text.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.name = ElidedLabel(item["name"], Qt.ElideRight)
        self.name.setObjectName("ProfileName")
        self.name.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        top.addWidget(self.name)
        version, why = _target(item)
        self.missing = why
        self.badges = []
        if version is None:
            self.badges.append(_warn_badge(tr("Not installed")))
        if item["start"] == shortcuts.START_DIRECT:
            self.badges.append(badge(tr("Game only"), "quiet"))
        if item["editor"]:
            self.badges.append(badge("Bedrock Editor", "quiet"))
        if item["hidden"]:
            self.badges.append(badge(tr("Hidden window"), "quiet"))
        if item["update"]:
            self.badges.append(badge(tr("Installs the newest first"),
                                     "quiet"))
        for one in self.badges:
            top.addWidget(one)
        top.addStretch(1)
        text.addLayout(top)

        what = _describe(item)
        if item["version"] == shortcuts.LATEST and version \
                and not shortcuts.single_build(item["edition"]):
            what += f" ({version})"
        self.summary = ElidedLabel(
            what + "  ·  " + tr("Profile: {name}", name=_profile_label(item)),
            Qt.ElideRight)
        self.summary.setObjectName("Sub")
        text.addWidget(self.summary)
        where = _places(item)
        how = (tr("Opens the launcher")
               if item["start"] == shortcuts.START_LAUNCHER
               else tr("Starts the game with no launcher window"))
        self.where = ElidedLabel(
            tr("In: {places}", places=where) + "  ·  " + how if where else
            tr("Not in the app menu or on the desktop any more: {edit} puts "
               "it back", edit=tr("Edit")), Qt.ElideRight)
        self.where.setObjectName("Muted")
        text.addWidget(self.where)
        body.addLayout(text, 1)
        self.finish(body)

        self.play = action_button(
            tr("Play"), lambda: page.play(item), kind="Primary")
        if version is None and item["start"] == shortcuts.START_DIRECT:
            self.play.setEnabled(False)
            self.play.setToolTip(
                why + " " + tr("Install it, then use the shortcut again."))
        elif version is None:
            self.play.setToolTip(
                why + " " + tr("The launcher offers to install it."))
        self.flow.addWidget(self.play)
        self.edit = action_button(tr("Edit"), lambda: page.edit(item))
        self.flow.addWidget(self.edit)
        theme = page.window_.theme
        self.more = QPushButton()
        self.more.setObjectName("MoreBtn")
        self.more.setIcon(icons.pixmap("more", theme.fg, 18))
        self.more.setIconSize(QSize(18, 18))
        self.more.setCursor(Qt.PointingHandCursor)
        self.more.setMinimumHeight(32)
        self.more.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self.more.setAccessibleName(
            tr("More actions for {name}", name=item['name']))
        self.more.setToolTip(tr("More actions"))
        self.more.clicked.connect(self.open_menu)
        self.flow.addWidget(self.more)
        self.name.setStyleSheet(f"color:{theme.fg};")

    def menu_actions(self):
        item, page = self.item, self.page
        entries = [(tr("Copy the command for Steam"),
                    lambda: page.copy_command(item), True)]
        if item.get("desktop_file") and item["desktop"]:
            entries.append((tr("Show it in the desktop folder"),
                            lambda: page.show_file(item["desktop_file"]),
                            True))
        entries.append((tr("Remove…"), lambda: page.remove(item), True))
        return entries

    def open_menu(self):
        menu = QMenu(self)
        for label, slot, enabled in self.menu_actions():
            if label == tr("Remove…"):
                menu.addSeparator()
            action = menu.addAction(label)
            action.setEnabled(enabled)
            action.triggered.connect(lambda _checked=False, s=slot: s())
        popup_ore_menu(menu, self.more, gap=4)


class SuggestionRow(_Card):
    """A build installed here that no shortcut starts yet."""

    def __init__(self, page, edition_id, version):
        super().__init__("ProfileCard")
        self.setProperty("active", "false")
        self.edition_id = edition_id
        self.version = version
        body = QHBoxLayout()
        body.setSpacing(14)
        preview = dict(shortcuts.DEFAULTS, id="preview", edition=edition_id,
                       version=version)
        art = QLabel()
        art.setFixedSize(34, 34)
        if edition_id in ("release", "preview"):
            art.setPixmap(make_block_pixmap(34, preview=(edition_id == "preview")))
        else:
            try:
                art.setPixmap(_pixmap(preview, 34,
                                      art=shortcuts._art_bytes(preview)))
            except Exception:  # noqa: BLE001
                pass
        body.addWidget(art, 0, Qt.AlignVCenter)

        meta = QVBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(2)
        self.label = ElidedLabel(_default_name(edition_id, version),
                                 Qt.ElideRight)
        self.label.setStyleSheet("font-weight: 700; font-size: 14px;")
        meta.addWidget(self.label)
        ver_note = (
            tr("Tracks newest installed build")
            if version == shortcuts.LATEST
            else tr("Pinned to version {version}", version=version)
        )
        if javaedition.is_java(edition_id):
            ver_note = tr("Mojang's official launcher")
        sub = ElidedLabel(
            f"{shortcuts.game_name(edition_id)}  ·  {ver_note}",
            Qt.ElideRight)
        sub.setObjectName("Muted")
        meta.addWidget(sub)
        body.addLayout(meta, 1)

        self.finish(body)
        self.add = action_button(
            "+ " + tr("Add shortcut"), lambda: page.add(edition_id, version))
        self.flow.addWidget(self.add)


class ShortcutsPage(QFrame):
    """The page; see the module docstring."""

    def __init__(self, window):
        super().__init__()
        self.setObjectName("Page")
        self.window_ = window
        self.cards = []
        self.suggestions = []
        self._compact = False
        self._signature = None
        self._refreshing = False
        self._refresh_pending = False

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
        page_title = QLabel(tr("Shortcuts"))
        page_title.setObjectName("Title")
        title_col.addWidget(page_title)
        self.intro = QLabel(
            tr("Launch a specific Minecraft build and profile straight from your app menu, desktop, or Steam."))
        self.intro.setObjectName("Muted")
        self.intro.setWordWrap(True)
        title_col.addWidget(self.intro)
        head.addLayout(title_col, 1)

        self.new_button = action_button(
            tr("New shortcut"), self.new, kind="Primary")
        self.new_button.setIcon(icons.pixmap("plus", "#ffffff", 16))
        self.new_button.setFixedHeight(34)
        head.addWidget(self.new_button, 0, Qt.AlignVCenter)
        outer.addWidget(header_band)

        self.area = OreScrollArea()
        self.content = QWidget()
        self.column = QVBoxLayout(self.content)
        self.column.setContentsMargins(24, 18, 24, 24)
        self.column.setSpacing(10)
        self.area.setWidget(self.content)
        outer.addWidget(self.area, 1)

    # -- data ---------------------------------------------------------------
    def _items(self):
        try:
            return shortcuts.load(), ""
        except BolError as exc:
            return [], str(exc)

    def _missing(self, items):
        """(edition, version) installed here with no shortcut to it."""
        from .games import list_editions
        covered = {(i["edition"], i["version"]) for i in items}
        found = []
        for entry in list_editions(True):
            try:
                builds = shortcuts.installed(entry["id"])
            except Exception:  # noqa: BLE001
                continue
            if not builds:
                continue
            if (entry["id"], shortcuts.LATEST) not in covered:
                found.append((entry["id"], shortcuts.LATEST))
            if shortcuts.single_build(entry["id"]):
                continue
            found += [(entry["id"], version) for version in builds
                      if (entry["id"], version) not in covered]
        return found

    # -- painting -----------------------------------------------------------
    def opened(self):
        self.refresh()

    def opened_async(self):
        self.refresh_async(force=False)

    def _collect_snapshot(self):
        items, problem = self._items()
        missing = self._missing(items)
        return items, problem, missing, shortcuts.in_flatpak()

    def _apply_snapshot(self, items, problem, missing, in_flatpak, force=True):
        sig = (
            json.dumps(items, sort_keys=True, default=str),
            problem,
            tuple(missing),
            bool(in_flatpak),
            self.window_.theme.dark,
            self.window_.theme.beta,
        )
        if not force and sig == self._signature:
            return
        self._signature = sig
        self._clear()
        if problem:
            note = QLabel(problem)
            note.setObjectName("Warn")
            note.setWordWrap(True)
            self.column.addWidget(note)
        self._section(tr("Your shortcuts"), len(items))
        if items:
            for item in items:
                card = ShortcutCard(self, item)
                self.cards.append(card)
                self.column.addWidget(card)
        else:
            self.empty = self._hint(
                tr("No shortcut yet"),
                tr("A shortcut starts one Minecraft straight from your app "
                   "menu or your desktop: the newest Minecraft, Preview, an "
                   "older build you keep for a server, Education, the "
                   "Windows 10 edition, another profile's game."),
                action_button(tr("New shortcut"), self.new))
        if in_flatpak:
            note = QLabel(tr(
                "The Flatpak asks your desktop to add each shortcut, and it "
                "asks you to confirm. They go to the app menu; from there "
                "most desktops can put one on the desktop or a panel."))
            note.setObjectName("Muted")
            note.setWordWrap(True)
            self.column.addWidget(note)
        if missing:
            self._section(tr("Installed, no shortcut yet"), len(missing),
                          top_pad=14)
            for edition_id, version in missing:
                row = SuggestionRow(self, edition_id, version)
                self.suggestions.append(row)
                self.column.addWidget(row)
        self.column.addStretch(1)
        self._apply_compact(force=True)

    def refresh_async(self, force=False):
        """Read shortcuts and installed builds off the UI thread."""
        if self._refreshing:
            self._refresh_pending = True
            return
        from .gui import Worker, _alive  # noqa: PLC0415
        self._refreshing = True

        def _finish():
            self._refreshing = False
            if self._refresh_pending:
                self._refresh_pending = False
                if _alive(self):
                    self.refresh_async(force=False)

        def _done(result):
            if _alive(self) and _alive(self.window_):
                items, problem, missing, in_flatpak = result
                self._apply_snapshot(
                    items, problem, missing, in_flatpak, force=force)
            _finish()

        def _failed(_msg):
            _finish()

        worker = Worker(self._collect_snapshot)
        worker.done.connect(_done)
        worker.failed.connect(_failed)
        if not self.window_._start_worker("shortcuts-refresh", worker):
            self._refreshing = False
            self._refresh_pending = True

    def _clear(self):
        while self.column.count():
            child = self.column.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.cards = []
        self.suggestions = []

    def _section(self, title, count=None, top_pad=0):
        row = QHBoxLayout()
        row.setSpacing(8)
        label = QLabel(title.upper())
        label.setObjectName("SectionTitle")
        row.addWidget(label)
        if count is not None:
            row.addWidget(badge(str(count), "quiet"))
        row.addStretch(1)
        holder = QWidget()
        holder.setLayout(row)
        row.setContentsMargins(0, top_pad, 0, 2)
        self.column.addWidget(holder)

    def _hint(self, title, text, button=None):
        box = QFrame()
        box.setObjectName("EmptyHint")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(4)
        head = QLabel(title)
        head.setObjectName("HintTitle")
        head.setWordWrap(True)
        layout.addWidget(head)
        body = QLabel(text)
        body.setObjectName("Sub")
        body.setWordWrap(True)
        layout.addWidget(body)
        if button is not None:
            line = QHBoxLayout()
            line.setContentsMargins(0, 8, 0, 0)
            line.addWidget(button)
            line.addStretch(1)
            layout.addLayout(line)
        self.column.addWidget(box)
        return box

    def refresh(self):
        items, problem, missing, in_flatpak = self._collect_snapshot()
        self._apply_snapshot(items, problem, missing, in_flatpak, force=True)

    def _apply_compact(self, force=False):
        compact = self.area.viewport().width() < COMPACT_BELOW
        if not force and compact == self._compact:
            return
        self._compact = compact
        for card in self.cards + self.suggestions:
            card.set_compact(compact)

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_compact()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_compact()

    # -- actions ------------------------------------------------------------
    def new(self, preset=None):
        return self._edit(ShortcutDialog(self.window_, preset=preset))

    def edit(self, item):
        return self._edit(ShortcutDialog(self.window_, item=item))

    def _edit(self, dialog):
        accepted = dialog.exec() == QDialog.Accepted
        saved = dialog.saved
        dialog.deleteLater()
        if accepted:
            self.refresh()
        return saved

    def add(self, edition_id, version):
        try:
            shortcuts.create({"edition": edition_id, "version": version,
                              "name": _default_name(edition_id, version)})
        except BolError as exc:
            self.window_.error_box(tr("Add shortcut"), str(exc))
        self.refresh()

    def remove(self, item):
        if not self.window_.question_box(
                tr("Remove shortcut"),
                tr("Remove “{name}” from the app menu and the desktop? The "
                   "game, its worlds and its settings stay.",
                   name=item["name"])):
            return
        try:
            shortcuts.remove(item["id"])
        except BolError as exc:
            self.window_.error_box(tr("Remove shortcut"), str(exc))
        self.refresh()

    def copy_command(self, item):
        try:
            command = shortcuts.steam_command(item)
        except BolError as exc:
            self.window_.error_box(tr("Command for Steam"), str(exc))
            return
        QGuiApplication.clipboard().setText(command)
        self.window_.info_box(
            tr("Command for Steam"),
            tr("Copied:\n\n{command}\n\nIn Steam, “Add a Non-Steam Game”, "
               "then put this in the shortcut's properties: the first word "
               "as Target, the rest as Launch Options.", command=command))

    def show_file(self, path):
        self.window_.open_target(Path(path).parent)

    def play(self, item):
        """What the menu entry does. A shortcut that opens the launcher, in
        this window's own profile, starts here instead of in a second
        window."""
        here = current_profile_info().get("slug") or "default"
        mine = (item["profile"] or "default") == here
        if item["start"] == shortcuts.START_LAUNCHER and mine:
            start_in_window(self.window_, item["id"])
            return
        # What a package put around this launcher is around what it starts
        # too. Going through it again would end the game with this window:
        # steam-run ends with the program that started it.
        inside = {key: value for key, value in os.environ.items()
                  if key != "BOL_LAUNCHER"}
        try:
            subprocess.Popen(
                shortcuts.launcher_argv(inside)
                + ["shortcuts", "run", item["id"]],
                start_new_session=True, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            self.window_.error_box(tr("Play"), str(exc))


class _ChoiceCard(QFrame):
    """One of two answers, picked by a click, Space or Enter."""

    picked = Signal()

    def __init__(self, title, text):
        super().__init__()
        self.setObjectName("ProfileCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(2)
        self._title = title
        self.title = QLabel()
        self.title.setObjectName("ProfileName")
        layout.addWidget(self.title)
        body = QLabel(text)
        body.setObjectName("Sub")
        body.setWordWrap(True)
        layout.addWidget(body)
        self.set_on(False)

    def set_on(self, on):
        self.on = on
        self.title.setText(("■  " if on else "□  ") + self._title)
        self.setProperty("active", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event):  # noqa: N802 - Qt override
        self.picked.emit()
        event.accept()

    def keyPressEvent(self, event):  # noqa: N802 - Qt override
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.picked.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class ShortcutDialog(TabShowsFocus, QDialog):
    """Make or change a shortcut."""

    def __init__(self, window, item=None, preset=None):
        super().__init__(window)
        self.window_ = window
        self.item = dict(item) if item else None
        self.saved = None
        start = dict(shortcuts.DEFAULTS)
        start.update(preset or {})
        if item:
            start.update(item)
        self.picture = None          # a picture chosen in this dialog
        self.icon_kind = start["icon"]
        dlg_title = tr("Edit shortcut") if item else tr("New shortcut")
        _frame, _tb, outer = wrap_ore_dialog(
            self, dlg_title, window.theme,
            subtitle=tr("App menu & desktop entry")
        )

        top = QHBoxLayout()
        top.setSpacing(16)
        icon_column = QVBoxLayout()
        icon_column.setSpacing(8)
        self.icon = QLabel()
        self.icon.setFixedSize(96, 96)
        self.icon.setAlignment(Qt.AlignCenter)
        self.icon.setStyleSheet(
            "background: #181818; border: 1px solid #303030; border-radius: 0px;"
        )
        icon_column.addWidget(self.icon, 0, Qt.AlignHCenter)
        self.icon_button = action_button(tr("Change icon…"), self._icon_menu)
        icon_column.addWidget(self.icon_button)
        icon_column.addStretch(1)
        top.addLayout(icon_column)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.name = QLineEdit(start["name"])
        self.name.setFixedHeight(34)
        self.name.setMaxLength(80)
        form.addRow(tr("Name"), self.name)
        self.game = QComboBox()
        self.game.setFixedHeight(34)
        from .games import list_editions
        for entry in list_editions(True):
            label = shortcuts.game_name(entry["id"])
            if not shortcuts.installed(entry["id"]) and \
                    not javaedition.is_java(entry):
                label += "  " + tr("(not installed)")
            self.game.addItem(label, entry["id"])
        index = self.game.findData(start["edition"])
        self.game.setCurrentIndex(max(0, index))
        form.addRow(tr("Game"), self.game)
        self.version = QComboBox()
        self.version.setFixedHeight(34)
        form.addRow(tr("Version"), self.version)
        self.profile = QComboBox()
        self.profile.setFixedHeight(34)
        self.profile.addItem(tr("Default"), "")
        for one in list_profiles():
            self.profile.addItem(str(one.get("name")), one.get("slug"))
        self.profile.setCurrentIndex(
            max(0, self.profile.findData(start["profile"] or "")))
        form.addRow(tr("Profile"), self.profile)
        top.addLayout(form, 1)
        outer.addLayout(top)

        outer.addWidget(self._section(tr("When you open it")))
        row = QHBoxLayout()
        row.setSpacing(10)
        self.by_launcher = _ChoiceCard(
            tr("Open the launcher"),
            tr("It starts the game by itself. You see the progress, the "
               "sign-in and any error."))
        self.game_only = _ChoiceCard(
            tr("Start the game only"),
            tr("No launcher window. An error shows as a desktop "
               "notification."))
        self.by_launcher.picked.connect(
            lambda: self._set_start(shortcuts.START_LAUNCHER))
        self.game_only.picked.connect(
            lambda: self._set_start(shortcuts.START_DIRECT))
        row.addWidget(self.by_launcher, 1)
        row.addWidget(self.game_only, 1)
        outer.addLayout(row)
        self._set_start(start["start"])

        outer.addWidget(self._section(tr("Options")))
        # Not window._switch(): that list outlives this dialog, and a theme
        # change would repaint switches that are gone.
        from .gui import SwitchRow  # noqa: PLC0415 - gui imports this module

        def switch(text, on, tip=None):
            return SwitchRow(text, on, tip, theme=window.theme)
        grid = QGridLayout()
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(6)
        self.editor = switch(
            tr("Open Bedrock Editor instead of the game"), start["editor"])
        self.hidden = switch(
            tr("Keep the game window hidden (for tools)"), start["hidden"],
            tip=tr("The game runs with its window off the screen, for a "
                   "tool that drives it; show it from {where}.",
                   where=tr("Profiles") + " ▸ " + tr("Running now")))
        self.update_first = switch(
            tr("Install the newest build first"), start["update"],
            tip=tr("Before starting, install the newest build of this game "
                   "if a newer one is out. Only for “{newest}”.",
                   newest=tr("Newest installed")))
        self.badge = switch(
            tr("Write the version on the icon"), start["badge"],
            tip=tr("So that shortcuts to the same game can be told apart "
                   "in the menu."))
        grid.addWidget(self.editor, 0, 0)
        grid.addWidget(self.hidden, 0, 1)
        grid.addWidget(self.update_first, 1, 0)
        grid.addWidget(self.badge, 1, 1)
        outer.addLayout(grid)
        env_row = QHBoxLayout()
        env_label = QLabel(tr("Environment variables"))
        env_label.setObjectName("Sub")
        env_row.addWidget(env_label)
        self.env = QLineEdit(start["env"])
        self.env.setPlaceholderText(
            tr("e.g. {example}", example="MANGOHUD=1 DXVK_HUD=fps"))
        self.env.setToolTip(tr(
            "Set for this shortcut's game, as NAME=value separated by "
            "spaces. The variables in {where} apply too, and win when both "
            "set the same one.",
            where=tr("Settings") + " ▸ " + tr("Advanced")))
        env_row.addWidget(self.env, 1)
        outer.addLayout(env_row)

        outer.addWidget(self._section(tr("Put it in")))
        places = QGridLayout()
        places.setHorizontalSpacing(28)
        self.menu = switch(tr("App menu"), start["menu"])
        self.desktop = switch(tr("Desktop"), start["desktop"])
        if shortcuts.in_flatpak():
            self.desktop.setEnabled(False)
            self.desktop.switch.setChecked(False)
            self.desktop.setToolTip(tr(
                "The Flatpak can only ask the desktop for an app menu "
                "entry; from the menu, most desktops can put it on the "
                "desktop."))
        places.addWidget(self.menu, 0, 0)
        places.addWidget(self.desktop, 0, 1)
        outer.addLayout(places)

        self.error = QLabel()
        self.error.setObjectName("Warn")
        self.error.setWordWrap(True)
        self.error.hide()
        outer.addWidget(self.error)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel = action_button(tr("Cancel"), self.reject)
        buttons.addWidget(self.cancel)
        self.save = action_button(
            tr("Save") if item else tr("Create shortcut"),
            self.accept_changes, kind="Primary")
        self.save.setDefault(True)
        buttons.addWidget(self.save)
        outer.addLayout(buttons)

        self._auto_name = (not start["name"]) or start["name"] in (
            shortcuts.default_name(start["edition"], start["version"]),
            _default_name(start["edition"], start["version"]))
        self._fill_versions(start["version"])
        self.game.currentIndexChanged.connect(lambda _i: self._game_changed())
        self.version.currentIndexChanged.connect(
            lambda _i: self._target_changed())
        self.name.textEdited.connect(self._name_edited)
        self.badge.toggled.connect(lambda _on: self._paint_icon())
        self._target_changed()
        self.resize(720, 640)

    # -- pieces -------------------------------------------------------------
    @staticmethod
    def _section(text):
        label = QLabel(text.upper())
        label.setObjectName("SectionTitle")
        return label

    def _set_start(self, start):
        self.start = start
        self.by_launcher.set_on(start == shortcuts.START_LAUNCHER)
        self.game_only.set_on(start == shortcuts.START_DIRECT)

    def edition_id(self):
        return self.game.currentData()

    def version_value(self):
        return self.version.currentData() or shortcuts.LATEST

    def _fill_versions(self, wanted):
        edition_id = self.edition_id()
        builds = shortcuts.installed(edition_id)
        self.version.blockSignals(True)
        self.version.clear()
        if shortcuts.single_build(edition_id):
            self.version.addItem(
                tr("Picked in Mojang's launcher")
                if javaedition.is_java(edition_id)
                else tr("From the Microsoft Store"), shortcuts.LATEST)
        else:
            newest = (f" ({builds[0]})" if builds
                      else " " + tr("(none yet)"))
            self.version.addItem(tr("Newest installed") + newest,
                                 shortcuts.LATEST)
            for version in builds:
                self.version.addItem(version, version)
            if wanted not in (None, shortcuts.LATEST) and wanted not in builds:
                self.version.addItem(
                    f"{wanted}  " + tr("(not installed)"), wanted)
        self.version.setCurrentIndex(max(0, self.version.findData(wanted)))
        self.version.setEnabled(not shortcuts.single_build(edition_id))
        self.version.blockSignals(False)

    def _game_changed(self):
        self._fill_versions(shortcuts.LATEST)
        self._target_changed()

    def _target_changed(self):
        from .games import is_bedrock
        edition_id = self.edition_id()
        bedrock = is_bedrock(shortcuts.edition(edition_id))
        self.editor.setEnabled(bedrock)
        if not bedrock:
            self.editor.switch.setChecked(False)
        java = javaedition.is_java(edition_id)
        self.hidden.setEnabled(not java)
        if java:
            self.hidden.switch.setChecked(False)
        latest = self.version_value() == shortcuts.LATEST \
            and not shortcuts.single_build(edition_id)
        self.update_first.setEnabled(latest)
        if not latest:
            self.update_first.switch.setChecked(False)
        if self._auto_name:
            self.name.setText(_default_name(edition_id,
                                            self.version_value()))
        self._paint_icon()

    def _name_edited(self, text):
        self._auto_name = not text.strip()

    def _preview_item(self):
        item = dict(shortcuts.DEFAULTS)
        item.update(self.item or {})
        item.update(id=(self.item or {}).get("id", "preview"),
                    edition=self.edition_id(), version=self.version_value(),
                    badge=self.badge.isChecked(), icon=self.icon_kind)
        return item

    def _paint_icon(self):
        item = self._preview_item()
        edition = item.get("edition") or "release"
        if (
            self.picture is None
            and self.icon_kind == shortcuts.ICON_EDITION
            and edition in ("release", "preview")
        ):
            self.icon.setPixmap(_pixmap(item, 76))
            return
        art = None
        if self.picture is not None:
            try:
                art = Path(self.picture).read_bytes()
            except OSError:
                art = None
        try:
            if art is None:
                art = shortcuts._art_bytes(item)
            self.icon.setPixmap(_pixmap(item, 84, art=art or b""))
        except Exception:  # noqa: BLE001 - no preview, still a shortcut
            self.icon.clear()

    def _icon_menu(self):
        menu = QMenu(self)
        for label, kind in (
                (tr("The game's own picture"), shortcuts.ICON_EDITION),
                (tr("The launcher's icon"), shortcuts.ICON_LAUNCHER),
                (tr("A picture of your own…"), shortcuts.ICON_CUSTOM)):
            action = menu.addAction(label)
            action.triggered.connect(
                lambda _checked=False, k=kind: self._pick_icon(k))
        menu.exec(self.icon_button.mapToGlobal(
            QPoint(0, self.icon_button.height() + 4)))

    def _pick_icon(self, kind):
        if kind == shortcuts.ICON_CUSTOM:
            path, _filter = QFileDialog.getOpenFileName(
                self, tr("Choose a picture"), str(Path.home()),
                tr("Pictures") + " (*.png *.jpg *.jpeg *.svg *.webp *.bmp "
                "*.ico)")
            if not path:
                return
            self.picture = path
        else:
            self.picture = None
        self.icon_kind = kind
        self._paint_icon()

    def fields(self):
        return {
            "name": self.name.text(),
            "edition": self.edition_id(),
            "version": self.version_value(),
            "profile": self.profile.currentData() or "",
            "start": self.start,
            "editor": self.editor.isChecked(),
            "hidden": self.hidden.isChecked(),
            "update": self.update_first.isChecked(),
            "env": self.env.text(),
            "icon": self.icon_kind if self.picture is None
            else shortcuts.ICON_CUSTOM,
            "badge": self.badge.isChecked(),
            "menu": self.menu.isChecked(),
            "desktop": self.desktop.isChecked(),
        }

    def accept_changes(self):
        fields = self.fields()
        try:
            if self.item:
                self.saved = shortcuts.edit(self.item["id"], fields,
                                            icon_picture=self.picture)
            else:
                self.saved = shortcuts.create(fields,
                                              icon_picture=self.picture)
        except BolError as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.accept()


# ---------------------------------------------------------------- starting

def start_pending(window, environ=None):
    """Start the shortcut that opened this launcher, if one did."""
    env = os.environ if environ is None else environ
    ident = env.pop(shortcuts.START_ENV, None)
    if not ident:
        return False
    QTimer.singleShot(0, lambda: start_in_window(window, ident))
    return True


def start_in_window(window, ident):
    try:
        item = shortcuts.get(ident)
    except BolError as exc:
        window.error_box(tr("Shortcut"), str(exc))
        return None
    starter = _Starter(window, item)
    window._shortcut_starter = starter
    starter.begin()
    return starter


class _Starter:
    """Pick a shortcut's build next to PLAY, then press it."""

    def __init__(self, window, item):
        self.window = window
        self.item = item
        self.timer = QTimer(window)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._try)
        self.waited = 0
        self.saved_env = {}

    def begin(self):
        self.window.go_home()
        self.window.set_status(tr("Starting “{name}”…",
                                  name=self.item["name"]))
        self.timer.start()
        self._try()

    def _listed(self, edition_id):
        return [v for v in self.window.ui_state.get("versions") or []
                if _edition_of(v) == edition_id]

    def _try(self):
        window = self.window
        if window.ui_state.get("busy") or window.ui_state.get("launch_active"):
            return self._wait_more()
        if steamlaunch.enabled(window.settings, self.item["edition"]):
            # Steam starts this game: there is no build to wait for (#467).
            self.timer.stop()
            window.select_edition(self.item["edition"])
            window.do_play()
            return None
        if javaedition.is_java(self.item["edition"]):
            # Nor for this one: PLAY fetches Mojang's launcher if need be.
            self.timer.stop()
            window.select_edition(self.item["edition"])
            self._press_play()
            return None
        listed = self._listed(self.item["edition"])
        installed_here = shortcuts.installed(self.item["edition"])
        if not listed and not installed_here:
            return self._wait_more()
        if not any(v.get("installed") for v in listed) and installed_here \
                and self.waited < 20_000:
            # The picker lists the catalogue first; a build on disk shows
            # once the list is complete.
            return self._wait_more()
        self.timer.stop()
        version = self._version(listed, installed_here)
        if version is None:
            window._show_idle_status(force=True)
            return
        if not window.select_build(version, self.item["edition"] == "preview",
                                   self.item["edition"]):
            window.error_box(
                tr("Shortcut"),
                tr("{game} {version} is not in the list of versions next to "
                   "{play}.", game=shortcuts.game_name(self.item["edition"]),
                   version=version, play=tr("PLAY")))
            window._show_idle_status(force=True)
            return
        self._press_play()
        return None

    def _press_play(self):
        window = self.window
        self._apply_env()
        window.do_play(editor=self.item["editor"], hidden=self.item["hidden"])
        worker = window._workers.get("play")
        if window.ui_state.get("launch_active") and worker is not None:
            worker.finished.connect(self._restore_env)
        else:
            self._restore_env()

    def _wait_more(self):
        self.waited += self.timer.interval()
        if self.waited >= START_TIMEOUT_MS:
            self.timer.stop()
            self.window.error_box(
                tr("Shortcut"),
                tr("“{name}” could not start: the list of Minecraft versions "
                   "did not load. Check the connection, then press {play}.",
                   name=self.item["name"], play=tr("PLAY")))
            self.window._show_idle_status(force=True)
        return None

    def _version(self, listed, installed_here):
        """The build to pick, asking before anything is downloaded."""
        item, window = self.item, self.window
        name = shortcuts.game_name(item["edition"])
        if item["version"] != shortcuts.LATEST:
            if item["version"] in installed_here:
                return item["version"]
            if any(v.get("tag") == item["version"] for v in listed) and \
                    window.question_box(
                        tr("Install it?"),
                        tr("{game} {version}, which the shortcut “{name}” "
                           "starts, is not installed any more.\n\nDownload "
                           "and install it now?", game=name,
                           version=item["version"], name=item["name"])):
                return item["version"]
            if not any(v.get("tag") == item["version"] for v in listed):
                window.error_box(tr("Shortcut"), tr(
                    "{game} {version} is not installed, and can no longer "
                    "be downloaded.", game=name, version=item["version"]))
            return None
        from .gamesetup import AUTO_UPDATE_SETTING
        from .util import load_settings
        newest = listed[0].get("tag") if listed else None
        wants_newest = item["update"] or \
            load_settings().get(AUTO_UPDATE_SETTING, False)
        if installed_here and not (wants_newest and newest):
            return installed_here[0]
        if installed_here:
            return newest
        if newest and window.question_box(
                tr("Install it?"),
                tr("{game} is not installed yet.\n\nDownload and install "
                   "the newest build now?", game=name)):
            return newest
        return None

    def _apply_env(self):
        for key, value in shortcuts.environment(self.item).items():
            self.saved_env[key] = os.environ.get(key)
            os.environ[key] = value

    def _restore_env(self):
        for key, value in self.saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.saved_env = {}


def _edition_of(entry):
    edition = (entry or {}).get("edition")
    if isinstance(edition, dict):
        return edition.get("id") or "release"
    if isinstance(edition, str) and edition:
        return edition
    return "preview" if (entry or {}).get("beta") else "release"
