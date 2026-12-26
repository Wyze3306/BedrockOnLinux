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

    def _ends_with(self, window, state, message):
        """Run an update that ends so: what each box and the log said."""
        boxes, logged = [], []
        with mock.patch.object(gui, "self_update",
                               return_value=(state, message)), \
                mock.patch.object(window, "_start_worker",
                                  side_effect=lambda _slot, w: w.run()), \
                mock.patch.object(gui, "warn", logged.append), \
                mock.patch.object(gui, "info", logged.append), \
                mock.patch.object(window, "error_box",
                                  side_effect=lambda *a: boxes.append(a)), \
                mock.patch.object(window, "info_box",
                                  side_effect=lambda *a: boxes.append(a)):
            window._run_update({"version": "3.0.4"}, QWidget())
        return boxes, logged

    def test_an_update_that_failed_says_why_and_can_be_tried_again(self):
        # Its first words on the status line were all the player got, the
        # button was gone, and the log a report carries held nothing (#566).
        window = self.window()
        why = "v3.0.4 could not be downloaded: the connection kept dropping."
        boxes, logged = self._ends_with(window, "error", why)
        self.assertEqual(boxes, [("Le lanceur n'a pas été mis à jour", why)])
        self.assertEqual(logged, [f"Launcher update: {why}"])
        self.assertEqual(window.status_label.text(),
                         "Le lanceur n'a pas été mis à jour")
        _text, buttons = _bar_of(window, "Mise à jour disponible")
        self.assertIn("Mettre à jour", buttons)

    def test_what_the_player_has_to_run_is_shown_whole(self):
        # A command cut off on the status line updates nothing (#568).
        window = self.window()
        how = "Run:\n\nflatpak install --user ./x.flatpak"
        boxes, logged = self._ends_with(window, "system", how)
        self.assertEqual(boxes, [("Comment mettre à jour cette copie", how)])
        self.assertEqual(logged, ["Launcher update: Run: flatpak install "
                                  "--user ./x.flatpak"])
        self.assertNotIn("3.0.4", window.status_label.text())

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
