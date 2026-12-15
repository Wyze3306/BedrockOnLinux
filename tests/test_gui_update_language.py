"""The launcher's own update, its banners and the error box's buttons in the
player's language."""
# SPDX-License-Identifier: MIT

import os
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from bol import gui, i18n, netpolicy
from tests.guiharness import headless_window, qt_app

NB = " "
_REAL_CHECK = gui.MainWindow.check_for_update_async


def _bar_of(window, start):
    """The banner whose sentence starts with `start`, and its buttons."""
    for label in window.findChildren(QLabel):
        if label.text().startswith(start):
            bar = label.parentWidget()
            return label.text(), [b.text() for b in
                                  bar.findChildren(QPushButton)]
    raise AssertionError(f"no banner starts with {start!r}")


class UpdateInFrenchTests(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.addCleanup(i18n.set_language, "en")
        patch = mock.patch.dict(os.environ, {"BOL_LANG": "fr",
                                             netpolicy.ENV: ""})
        patch.start()
        self.addCleanup(patch.stop)

    def window(self, **settings):
        context = headless_window(**settings)
        window = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        QCoreApplication.processEvents()
        return window

    def test_the_question_before_checking(self):
        window = self.window(network_updates="ask")
        with mock.patch.object(gui.feed, "notices", return_value=[]):
            _REAL_CHECK(window, manual=False)
        text, buttons = _bar_of(window, "Rechercher")
        self.assertEqual(text, "Rechercher les mises à jour du lanceur et "
                               f"les correctifs de données{NB}?")
        self.assertEqual(buttons, ["Pas maintenant", "Vérifier maintenant"])

    def test_an_update_put_back(self):
        window = self.window()
        with mock.patch.object(gui.rollback, "last_rollback",
                               return_value={"from": "3.0.4", "to": "3.0.3"}):
            window._report_rollback()
        text, buttons = _bar_of(window, "La mise à jour")
        self.assertEqual(text, "La mise à jour vers la v3.0.4 n'a pas "
                               "démarré sur ce système, la v3.0.3 a donc été "
                               "remise. Merci de le signaler.")
        self.assertEqual(buttons, ["OK"])

    def test_a_notice_from_the_data_file(self):
        """Its title and text are the data file's own; its buttons are the
        launcher's."""
        window = self.window(network_updates="auto")
        notice = {"id": "down", "level": "warning",
                  "title": "Xbox sign-in is down",
                  "url": "https://example.invalid/status"}
        with mock.patch.object(gui.feed, "notices", return_value=[notice]):
            window._show_notices()
        _text, buttons = _bar_of(window, "Xbox sign-in is down")
        self.assertEqual(buttons, ["Ouvrir", "Masquer"])

    def test_updating_and_the_restart_question(self):
        window = self.window()
        said, asked = [], []

        def self_update(rel, progress=None):
            said.append(window.status_label.text())
            return "ok", "Updated."

        with mock.patch.object(gui, "self_update", self_update), \
                mock.patch.object(window, "_start_worker",
                                  side_effect=lambda _slot, w: w.run()), \
                mock.patch.object(window, "question_box",
                                  side_effect=lambda *a: asked.append(a)
                                  and False):
            window._run_update({"version": "3.0.3"}, QWidget())
        self.assertEqual(said, ["Mise à jour vers la v3.0.3…"])
        self.assertEqual(asked, [("Mise à jour installée",
                                  "Redémarrer maintenant pour lancer la "
                                  f"nouvelle version{NB}?")])

    def test_the_error_box_offers_the_report_in_the_players_words(self):
        window = self.window()
        shown = []

        def exec_(box):
            shown.append([b.text() for b in box.findChildren(QPushButton)
                          if b.text()])
            return 0

        with mock.patch.object(gui.OreMessageBox, "exec", exec_), \
                mock.patch.object(window, "open_report"):
            window.error_box("Minecraft", "exit 139", report=True)
            i18n.set_language("es")
            window.error_box("Minecraft", "exit 139", report=True)
        self.assertEqual(shown, [["Signaler un problème…", "OK"],
                                 ["Informar de un problema…", "Aceptar"]])


if __name__ == "__main__":
    unittest.main()
