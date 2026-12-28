"""A real MainWindow with nothing reaching outside the process.

Not collected by pytest (the filename does not match test_*.py). Shared by
the GUI test modules so none of them has to import another one for it.

The point of the patch list is that MainWindow.__init__ does real work:
it arms singleShot timers for refresh_versions and the update check, calls
xodus.signed_in() while building Settings, and installs itself as the global
log sink. Any test that runs the event loop would otherwise reach the
network, and the sink would outlive the window it writes to.

`store_signed_in` is the download account's state. It defaults to signed out
so a test says what it wants rather than inheriting whatever Microsoft Store
session the developer happens to have on the machine running the suite.
"""
# SPDX-License-Identifier: MIT

import os
import re
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QLabel,
    QLineEdit,
    QTabBar,
    QWidget,
)

from bol import catalog, gui, log, mods, storeart, xodus


def qt_app():
    """The one QApplication for the test session, configured like gui()."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(["bedrock-on-linux-tests"])
    # gui() sets this, and the launcher's exit path depends on it.
    app.setQuitOnLastWindowClosed(False)
    return app


@contextmanager
def headless_window(store_signed_in=False, **settings):
    # A player who has answered the first-run network notice, like every
    # window after the first. Pass network_updates=None for a first run.
    settings.setdefault("network_updates", "off")
    saved_sink = log._LOG_SINK
    patches = [
        mock.patch.object(gui, "NativeAuth"),
        mock.patch.object(gui, "msa_signed_in", return_value=False),
        # The real token.json must not decide which warning a test sees.
        mock.patch.object(gui, "msa_signed_out_by_update",
                          return_value=False),
        mock.patch.object(gui, "msa_gamertag", return_value=None),
        mock.patch.object(gui, "current_profile_name", return_value="Default"),
        mock.patch.object(gui, "current_profile_info", return_value={"path": None}),
        mock.patch.object(gui, "list_profiles", return_value=[]),
        mock.patch.object(gui, "load_settings", lambda: dict(settings)),
        mock.patch.object(gui, "save_settings", lambda _s: None),
        mock.patch.object(gui.MainWindow, "refresh_versions", lambda _s: None),
        mock.patch.object(gui.MainWindow, "check_for_update_async", lambda _s: None),
        # It asks every server of the list for its players.
        mock.patch.object(gui.serverbrowser, "warm_up", return_value=None),
        mock.patch.object(gui, "installed_builds", return_value=[]),
        mock.patch.object(gui.saves, "list_backups", return_value=[]),
        mock.patch.object(gui.saves, "preview_copy_pending",
                          return_value=False),
        mock.patch.object(gui, "mc_releases", return_value=[]),
        mock.patch.object(gui, "gh_releases", return_value=[]),
        mock.patch.object(xodus, "signed_in", return_value=store_signed_in),
        # Set by a test elsewhere whose download Microsoft refused: the
        # account menu would say so in every window after it (#512).
        mock.patch.dict(xodus._SESSION, refused=False),
        mock.patch.object(catalog, "featured", return_value={}),
        mock.patch.object(storeart, "logos", return_value={}),
        mock.patch.object(catalog, "image", return_value=None),
        mock.patch.object(catalog, "installed_slugs", return_value=set()),
        mock.patch.object(mods, "logo", return_value=None),
        mock.patch.object(gui.MainWindow, "refresh_hero_artwork",
                          return_value=None),
    ]
    with ExitStack() as stack:
        # Isolate the mods cache per window so an earlier test's fetch (or a
        # developer's own cache) cannot leak catalogue.json into a later test
        # that patches mods._get to simulate being offline. Ignore cleanup
        # errors in case a slow background worker outlives worker.wait(5000)
        # and writes into the temp dir while it is being removed.
        mod_cache = Path(stack.enter_context(
            tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        stack.enter_context(mock.patch.object(mods, "MOD_CACHE", mod_cache))
        for patch in patches:
            stack.enter_context(patch)
        window = gui.MainWindow()
        try:
            yield window
        finally:
            # Everything this window started has to be finished before it is
            # dropped: a QThread still running when its last reference goes
            # away aborts the process, and the whole suite went down that way
            # -- a Settings tab opened in one test left its build scan running
            # into the next ones. closeEvent parks them, so they are still
            # valid objects to wait on here.
            workers = [w for w in window._workers.values() if w is not None]
            window._force_close = True
            window.close()
            for worker in workers:
                worker.wait(5000)
            window.deleteLater()
            # Flush the deferred-delete queue instead of leaving it to an
            # event loop no test runs. Without this every window built by the
            # suite stays alive, and apply_theme() -> setStyleSheet() re-
            # polishes every widget in the application -- so each new window
            # costs more than the last, and a full run degrades from seconds
            # into minutes.
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            log._LOG_SINK = saved_sink


def shown_texts(root):
    """Every text a player can read on ``root`` and the widgets in it, shown
    now or once its state changes: labels (without their HTML), buttons,
    placeholders, list items, tab names and tooltips."""
    texts = []
    for widget in [root] + root.findChildren(QWidget):
        found = [widget.toolTip()]
        if isinstance(widget, (QLabel, QAbstractButton)):
            found.append(widget.text())
        if isinstance(widget, QLineEdit):
            found.append(widget.placeholderText())
        if isinstance(widget, QComboBox):
            found.extend(widget.itemText(i) for i in range(widget.count()))
        if isinstance(widget, QTabBar):
            found.extend(widget.tabText(i) for i in range(widget.count()))
        for text in found:
            text = re.sub(r"<[^>]+>", " ", text or "").replace("&nbsp;", " ")
            text = " ".join(text.split())
            if text and text not in texts:
                texts.append(text)
    return texts


def run_loop_until_quit(app, timeout_ms=3000):
    """Run the event loop; return True if something quit it before the
    watchdog fired."""
    timed_out = []
    watchdog = QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(lambda: (timed_out.append(True), app.quit()))
    watchdog.start(timeout_ms)
    app.exec()
    watchdog.stop()
    return not timed_out
