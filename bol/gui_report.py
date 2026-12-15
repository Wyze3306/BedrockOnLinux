"""bol.gui_report — the "Report a problem" window.

One window, three things on it: what the player says (a title, a comment),
what the launcher adds (every piece of bol.report, each with a box to leave
it out and its exact text one click away), and where it goes (the host,
named, above the button that sends it).

Nothing leaves until Send is pressed. Opening the window only reads this
machine, on a worker thread; closing it waits for whichever thread is still
running, so none outlives the window.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

from html import escape
from pathlib import Path

from PySide6.QtCore import QLocale, Qt, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import opener
from . import report as problem
from .gui import Worker, _alive, _park_worker, btn
from .i18n import get_language, is_rtl, tr, trn
from .mc_style import OreScrollArea, wrap_ore_dialog
from .navigation import TabShowsFocus

MESSAGE_KEY = "message"


def _grouped(count):
    """12,345 written the player's way: 12 345, 12.345…, digits as they
    are everywhere else in the launcher."""
    sep = "," if is_rtl() else QLocale(get_language()).groupSeparator()
    return f"{count:,}".replace(",", sep)


def piece_title(title):
    """A part's name in the player's language. bol.report names the parts
    in English, for the maintainers who read the report; one it names in a
    way this list does not know keeps that name."""
    return {
        "Launcher": tr("Launcher"),
        "System": tr("System"),
        "Graphics": tr("Graphics"),
        "Components": tr("Components"),
        "In-game settings": tr("In-game settings"),
        "Launcher settings": tr("Launcher settings"),
        "System check": tr("System check"),
        "Launcher's reading of the last launch":
            tr("Launcher's reading of the last launch"),
        "Launcher activity (this session)":
            tr("Launcher activity (this session)"),
        "Game log (minecraft.log)": tr("Game log ({file})",
                                       file="minecraft.log"),
        "Engine log (proton.log)": tr("Engine log ({file})",
                                      file="proton.log"),
        "Where Minecraft crashed (crash.txt)":
            tr("Where Minecraft crashed ({file})", file="crash.txt"),
        "Previous game log": tr("Previous game log"),
        "Where the previous launch crashed":
            tr("Where the previous launch crashed"),
        "Minecraft download log": tr("Minecraft download log"),
        "Store sign-in log": tr("Store sign-in log"),
        "Xbox Live sign-in log": tr("Xbox Live sign-in log"),
        "Online sign-in log": tr("Online sign-in log"),
        "DLL injector log": tr("DLL injector log"),
        "Container locales log": tr("Container locales log"),
        "Virtual desktop log": tr("Virtual desktop log"),
        "Fullscreen helper log": tr("Fullscreen helper log"),
        "UWP prefix log": tr("UWP prefix log"),
        "UWP install log": tr("UWP install log"),
    }.get(title, title)


def removed_text(stats):
    """What the privacy pass took out, as bol.report.Report.removed() says
    it, in the player's language."""
    words = {
        "IP addresses": lambda n: trn("{n} IP address", "{n} IP addresses",
                                      n),
        "MAC addresses": lambda n: trn("{n} MAC address",
                                       "{n} MAC addresses", n),
        "e-mail addresses": lambda n: trn("{n} e-mail address",
                                          "{n} e-mail addresses", n),
        "identifiers": lambda n: trn("{n} identifier", "{n} identifiers", n),
        "lines removed": lambda n: trn("{n} line removed",
                                       "{n} lines removed", n),
        "paths": lambda n: trn("{n} path", "{n} paths", n),
        "personal names or paths": lambda n: trn(
            "{n} personal name or path", "{n} personal names or paths", n),
        "tokens": lambda n: trn("{n} token", "{n} tokens", n),
        "urls": lambda n: trn("{n} URL", "{n} URLs", n),
    }
    return ", ".join(
        words[kind](count) if kind in words else f"{count} {kind}"
        for kind, count in sorted(stats.items()) if count)


def destination():
    """bol.report.destination() in the player's language."""
    host = problem.relay_host()
    if host:
        return tr("Sent to {host}, the {app} report relay, which files it "
                  "as a public issue on {site}. Your IP address reaches the "
                  "relay like any web request and is not kept.",
                  host=host, app=problem.PRETTY,
                  site=f"github.com/{problem.ISSUE_REPO}")
    return tr("Nothing is sent by the launcher: your browser opens {site} "
              "with the report filled in, and you submit it there with your "
              "GitHub account. The issue is public.",
              site=f"github.com/{problem.ISSUE_REPO}")


class PieceRow(QFrame):
    """One part of the report: a box to keep it, and its text on demand."""

    def __init__(self, key, title, size_text, text_for, removable=True,
                 on_toggle=None, prose=False, parent=None):
        super().__init__(parent)
        self.key = key
        self._text_for = text_for
        self.setObjectName("Pill")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 6, 8, 6)
        outer.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.check = QCheckBox(title)
        self.check.setChecked(True)
        self.check.setEnabled(removable)
        if not removable:
            self.check.setToolTip(tr("Always part of the report."))
        if on_toggle:
            self.check.toggled.connect(lambda on: on_toggle(key, on))
        head.addWidget(self.check, 1)
        self.size = QLabel(size_text)
        self.size.setObjectName("Muted")
        head.addWidget(self.size)
        self.toggle = QPushButton(tr("Show"))
        self.toggle.setObjectName("GhostSmall")
        self.toggle.setCursor(Qt.PointingHandCursor)
        self.toggle.setCheckable(True)
        self.toggle.setToolTip(tr("Show exactly what this part contains"))
        self.toggle.toggled.connect(self._show)
        head.addWidget(self.toggle)
        outer.addLayout(head)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        if prose:
            self.view.setFixedHeight(110)
        else:
            # The application style sheet names a font for every widget, so
            # the fixed one has to be asked for the same way.
            family = QFontDatabase.systemFont(QFontDatabase.FixedFont).family()
            self.view.setStyleSheet(
                f"font-family: '{family}', monospace; font-size: 12px;")
            self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
            self.view.setFixedHeight(190)
        self.view.setVisible(False)
        outer.addWidget(self.view)

    def _show(self, on):
        self.toggle.setText(tr("Hide") if on else tr("Show"))
        if on:
            self.view.setPlainText(self._text_for())
        self.view.setVisible(on)

    def refresh(self):
        if self.toggle.isChecked():
            self.view.setPlainText(self._text_for())


class ReportDialog(TabShowsFocus, QDialog):
    def __init__(self, parent=None, theme=None, activity_log="", title="",
                 comment="", collect=None, send=None, open_in_browser=None):
        super().__init__(parent)
        self.setObjectName("Root")
        self.theme = theme
        self.report = None
        self.rows = {}
        self.result_url = None
        self.saved_path = None
        self._workers = []
        self._sending = False
        self._activity_log = activity_log
        # What the launcher wrote by itself, when it opened the window on an
        # error: as long as the player keeps it as it is, the relay may find
        # it is a problem already reported.
        self._prefilled = (title, comment) if problem.is_automatic_comment(
            comment) else None
        # Injected by the tests; the real ones otherwise.
        self._collect = collect or problem.collect
        self._send = send or problem.send
        self._open_in_browser = open_in_browser or problem.open_in_browser
        self.relay = problem.relay_url()

        _frame, _tb, outer = wrap_ore_dialog(
            self, tr("Report a problem"), theme
        )
        self.pages = QStackedWidget()
        outer.addWidget(self.pages)
        self.pages.addWidget(self._build_form(title, comment))
        self.pages.addWidget(self._build_done())
        self.setMinimumSize(480, 440)
        # As wide as its row of buttons needs, in the player's language and
        # the launcher's style: at 740 px German cut "In einer Datei
        # speichern…" and "Meinen Browser verwenden" at both ends. An
        # explicit minimum stops Qt from widening the window by itself.
        self.ensurePolished()
        if self.layout() is not None:
            self.layout().activate()
        need = self.minimumSizeHint().width()
        self.setMinimumWidth(max(self.minimumWidth(), need))
        self.resize(max(740, need), 700)
        self._start_collecting()

    # ---------------------------------------------------------------- form
    def _build_form(self, title, comment):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)

        head = QLabel(tr("Report a problem"))
        head.setObjectName("Title")
        v.addWidget(head)
        sub = QLabel(tr("Say what goes wrong. The launcher adds the technical details below, with your name, your account, your addresses and your worlds removed."))
        sub.setObjectName("Sub")
        sub.setWordWrap(True)
        v.addWidget(sub)

        self.title_edit = QLineEdit(title)
        self.title_edit.setPlaceholderText(
            tr("Title: what goes wrong, in one line"))
        self.title_edit.setMaxLength(problem.MAX_TITLE)
        self.title_edit.textChanged.connect(self._message_changed)
        v.addWidget(self.title_edit)

        self.comment_edit = QPlainTextEdit(comment)
        self.comment_edit.setPlaceholderText(
            tr("What were you doing, what happened, and what did you "
               "expect? Since when? Does it happen every time?"))
        self.comment_edit.setFixedHeight(96)
        self.comment_edit.setTabChangesFocus(True)
        self.comment_edit.textChanged.connect(self._message_changed)
        v.addWidget(self.comment_edit)

        label = QLabel(tr("What will be sent"))
        label.setStyleSheet("font-weight:700;")
        v.addWidget(label)
        self.removed = QLabel(tr("Collecting system information and logs…"))
        self.removed.setObjectName("Muted")
        self.removed.setWordWrap(True)
        v.addWidget(self.removed)

        self.list_host = QWidget()
        self.list = QVBoxLayout(self.list_host)
        self.list.setContentsMargins(0, 0, 6, 0)
        self.list.setSpacing(6)
        self.list.addStretch(1)
        scroll = OreScrollArea()
        scroll.setWidget(self.list_host)
        scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        v.addWidget(scroll, 1)

        where = QFrame()
        where.setObjectName("CardFlat")
        wv = QVBoxLayout(where)
        wv.setContentsMargins(12, 10, 12, 10)
        self.where = QLabel(destination())
        self.where.setWordWrap(True)
        self.where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        wv.addWidget(self.where)
        v.addWidget(where)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setVisible(False)
        v.addWidget(self.status)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.save_btn = btn(tr("Save to a file…"), self._save_as, kind="ghost")
        buttons.addWidget(self.save_btn)
        self.copy_btn = btn(tr("Copy"), self._copy, kind="ghost")
        buttons.addWidget(self.copy_btn)
        buttons.addStretch(1)
        buttons.addWidget(btn(tr("Cancel"), self.reject, kind="ghost"))
        self.browser_btn = btn(
            tr("Use my browser"), self._send_by_browser, kind="ghost")
        self.browser_btn.setVisible(bool(self.relay))
        buttons.addWidget(self.browser_btn)
        self.send_btn = btn(tr("Send"), self._send_clicked, kind="primary")
        self.send_btn.setMinimumWidth(110)
        buttons.addWidget(self.send_btn)
        v.addLayout(buttons)
        self._sync_buttons()
        return page

    def _build_done(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)
        self.done_title = QLabel("")
        self.done_title.setObjectName("Title")
        v.addWidget(self.done_title)
        self.done_text = QLabel("")
        self.done_text.setWordWrap(True)
        self.done_text.setTextFormat(Qt.RichText)
        self.done_text.setOpenExternalLinks(False)
        self.done_text.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.done_text.linkActivated.connect(problem.open_url)
        v.addWidget(self.done_text)
        # Where "Show the file" says that nothing could open the folder: the
        # form's status line is on the other page.
        self.done_said = QLabel("")
        self.done_said.setWordWrap(True)
        self.done_said.setTextFormat(Qt.PlainText)
        self.done_said.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.done_said.setVisible(False)
        v.addWidget(self.done_said)
        row = QHBoxLayout()
        self.done_open = btn(tr("Open the issue"), lambda: problem.open_url(
            self.result_url), kind="primary")
        row.addWidget(self.done_open)
        self.done_copy = btn(tr("Copy the link"), self._copy_link,
                             kind="ghost")
        row.addWidget(self.done_copy)
        self.done_folder = btn(tr("Show the file"), self._show_file,
                               kind="ghost")
        row.addWidget(self.done_folder)
        row.addStretch(1)
        row.addWidget(btn(tr("Close"), self.accept, kind="ghost"))
        v.addStretch(1)
        v.addLayout(row)
        return page

    # ------------------------------------------------------------- workers
    def _run(self, function, done, failed):
        worker = Worker(function)
        worker.done.connect(done)
        worker.failed.connect(failed)
        self._workers.append(worker)
        worker.start()
        return worker

    def done(self, result):
        """Closing, however it happens, waits for the threads it started."""
        for worker in self._workers:
            for signal in (worker.done, worker.failed):
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    pass
            if worker.isRunning() and not worker.wait(8000):
                # A send stuck on the network: let it finish without us
                # rather than freeze the launcher on it.
                _park_worker(worker)
        self._workers.clear()
        super().done(result)

    # ---------------------------------------------------------- collecting
    def _start_collecting(self):
        activity = self._activity_log
        self._run(lambda: self._collect(activity_log=activity),
                  self._collected, self._collect_failed)

    def _collect_failed(self, message):
        self.removed.setText(tr("Could not collect the details."))
        self._say(tr("The technical details could not be collected "
                     "({message}). You can still describe the problem and "
                     "send that.", message=message), error=True)
        from . import scrub
        self.report = problem.Report(scrub.Scrubber(
            [(str(Path.home()), "~")]))
        self._fill()

    def _collected(self, report):
        self.report = report
        self._fill()

    def _fill(self):
        report = self.report
        self._apply_message()
        self._add_row(PieceRow(
            MESSAGE_KEY, tr("Your title and comment"), "",
            self._message_text, removable=False, prose=True))
        for piece in report.pieces:
            size = len(piece.text)
            row = PieceRow(piece.key, piece_title(piece.title),
                           trn("{n} character", "{n} characters", size,
                               n=_grouped(size)),
                           lambda piece=piece: piece.text,
                           on_toggle=self._toggled)
            row.check.setChecked(piece.included)
            self._add_row(row)
        removed = removed_text(report.scrubber.stats)
        self.removed.setText(
            (tr("Already removed from what follows: {removed}.",
                removed=removed)
             if removed else tr("Nothing personal was found in what "
                                "follows."))
            + " " + tr("Untick a part to leave it out; “{show}” displays "
                       "exactly what it contains.", show=tr("Show")))
        self.removed.setToolTip(
            tr("What the privacy pass took out of the logs and the system "
               "information before showing them here."))
        self._sync_buttons()

    def _add_row(self, row):
        self.rows[row.key] = row
        self.list.insertWidget(self.list.count() - 1, row)

    def _toggled(self, key, on):
        piece = self.report.piece(key) if self.report else None
        if piece is not None:
            piece.included = on

    # ------------------------------------------------------------- message
    def _apply_message(self):
        if self.report is not None:
            words = (self.title_edit.text(), self.comment_edit.toPlainText())
            self.report.set_message(*words)
            self.report.automatic = self._prefilled is not None and \
                words == self._prefilled

    def _message_text(self):
        self._apply_message()
        return (tr("Title: {title}",
                   title=self.report.title or tr("(no title yet)")) + "\n\n"
                + (self.report.comment or tr("(no comment yet)")))

    def _message_changed(self):
        row = self.rows.get(MESSAGE_KEY)
        if row is not None:
            row.refresh()
        self._sync_buttons()

    def _sync_buttons(self):
        ready = self.report is not None and not self._sending
        titled = len(self.title_edit.text().strip()) >= 4
        self.send_btn.setEnabled(ready and titled)
        self.browser_btn.setEnabled(ready and titled)
        self.save_btn.setEnabled(ready)
        self.copy_btn.setEnabled(ready)
        # In the player's language each time: made with tr("Send"), it read
        # "Send" in English again at the first update.
        self.send_btn.setText(
            tr("Sending…") if self._sending else
            tr("Send") if self.relay else tr("Send with my browser"))

    def _say(self, text, error=False):
        self.status.setText(text)
        color = (self.theme.red if error else self.theme.sub) \
            if self.theme is not None else ("#e0574a" if error else "")
        self.status.setStyleSheet(f"color:{color};" if color else "")
        self.status.setVisible(bool(text))

    # ----------------------------------------------------------- ways out
    def _save_as(self):
        self._apply_message()
        name, _ = QFileDialog.getSaveFileName(
            self, tr("Save the report"),
            str(Path.home() / f"{problem.APP}-report.txt"),
            tr("Text files") + " (*.txt)")
        if not name:
            return
        try:
            Path(name).write_text(self.report.full_text(), encoding="utf-8")
        except OSError as exc:
            self._say(tr("The file could not be written: {error}",
                         error=exc), error=True)
            return
        self._say(tr("Saved. Nothing was sent."))

    def _copy(self):
        self._apply_message()
        QApplication.clipboard().setText(self.report.full_text())
        self.copy_btn.setText(tr("Copied") + " ✓")
        QTimer.singleShot(1500, lambda: _alive(self.copy_btn)
                          and self.copy_btn.setText(tr("Copy")))

    def _send_clicked(self):
        if self.relay:
            self._send_by_relay()
        else:
            self._send_by_browser()

    def _send_by_relay(self):
        self._apply_message()
        report, relay = self.report, self.relay
        self._say(tr("Sending…"))
        self._sending = True
        self._run(lambda: self._send(report, relay), self._sent,
                  self._send_failed)
        self._sync_buttons()

    def _sent(self, url):
        self._sending = False
        self.result_url = url
        self.done_folder.setVisible(False)
        if getattr(url, "duplicate", False):
            self.done_title.setText(tr("Already reported"))
            self.done_text.setText(
                escape(tr("This problem has already been reported, so no "
                          "new issue was filed. Follow it, and the answer, "
                          "here:")) + "<br><br>"
                f"<a href=\"{url}\" style=\"color:{self._link_color()};\">"
                f"{url}</a><br><br>"
                + escape(tr("Something different happened, or you have more "
                            "to say? Close this, open “{report}” again and "
                            "describe it in your own words: it is then filed "
                            "on its own.", report=tr("Report a problem"))))
            self.pages.setCurrentIndex(1)
            return
        self.done_title.setText(tr("Report filed"))
        self.done_text.setText(
            escape(tr("Thank you. Your report is now a public issue, where "
                      "the answer will be posted:")) + "<br><br>"
            f"<a href=\"{url}\" style=\"color:{self._link_color()};\">"
            f"{url}</a><br><br>"
            + escape(tr("Keep the link: follow-up questions are asked "
                        "there.")))
        self.done_folder.setVisible(False)
        self.pages.setCurrentIndex(1)

    def _link_color(self):
        # Qt's default link blue is unreadable on the dark theme.
        return self.theme.blue if self.theme is not None else "#4a90d9"

    def _send_failed(self, message):
        self._sending = False
        self._say(tr("{message} You can send it with your browser instead: "
                     "press “{button}”.", message=message,
                     button=tr("Use my browser")), error=True)
        self._sync_buttons()

    def _send_by_browser(self):
        self._apply_message()
        try:
            path, url, opened = self._open_in_browser(self.report)
        except OSError as exc:
            self._say(tr("The report could not be saved: {error}",
                         error=exc), error=True)
            return
        self.saved_path = path
        self.result_url = url
        # A URL cannot hold the logs, so they travel by the clipboard or by
        # the saved file, whichever the player finds easier.
        QApplication.clipboard().setText(self.report.full_text())
        self.done_title.setText(tr("Finish in your browser") if opened
                                else tr("Open the form to finish"))
        self.done_text.setText(
            escape(tr("Your browser is opening GitHub's new-issue form, with "
                      "your title, your comment and the system summary "
                      "filled in.")
                   if opened else
                   tr("No browser could be opened. Use “{button}” below, or "
                      "copy the link into a browser.",
                      button=tr("Open the form")))
            + "<br><br>"
            + escape(tr("The logs do not fit in a link. To add them, do one "
                        "of these in the form before you submit it:"))
            + "<ul><li>"
            + escape(tr("drag the file {file} into the text box (“{button}” "
                        "opens its folder);", file="\0",
                        button=tr("Show the file"))).replace(
                "\0", f"<b>{escape(path.name)}</b>")
            + "</li><li>"
            + escape(tr("or paste: the full report is in your clipboard."))
            + "</li></ul>"
            + escape(tr("Nothing has been sent by the launcher. The issue is "
                        "created when you press Submit on GitHub, under your "
                        "GitHub account.")))
        self.done_open.setText(tr("Open the form"))
        self.done_folder.setVisible(True)
        self.pages.setCurrentIndex(1)

    def _copy_link(self):
        QApplication.clipboard().setText(self.result_url or "")
        self.done_copy.setText(tr("Copied") + " ✓")
        QTimer.singleShot(1500, lambda: _alive(self.done_copy)
                          and self.done_copy.setText(tr("Copy the link")))

    def _show_file(self):
        if self.saved_path is None:
            return
        opener.open_target(self.saved_path.parent, say=self._say_done)

    def _say_done(self, text):
        color = self.theme.gold if self.theme is not None else ""
        self.done_said.setStyleSheet(f"color:{color};" if color else "")
        self.done_said.setText(text)
        self.done_said.setVisible(bool(text))


def open_report_dialog(window, title="", comment=""):
    """Show the window over the launcher's; one at a time."""
    current = getattr(window, "_report_dialog", None)
    if current is not None and _alive(current) and current.isVisible():
        current.raise_()
        current.activateWindow()
        return current
    log_view = getattr(window, "log_view", None)
    dialog = ReportDialog(
        window, theme=getattr(window, "theme", None),
        activity_log=log_view.toPlainText() if _alive(log_view) else "",
        title=title, comment=comment)
    dialog.setAttribute(Qt.WA_DeleteOnClose, False)
    window._report_dialog = dialog
    dialog.show()
    return dialog
