"""The Microsoft sign-ins in the player's language: the boxes before them,
the code dialog and the status line while one runs. Nothing here signs in:
the boxes are answered by a fake exec and no worker is started."""
# SPDX-License-Identifier: MIT

import os
import unittest
from unittest import mock

from PySide6.QtWidgets import QCheckBox, QPushButton

from bol import gui, i18n
from tests.guiharness import headless_window, qt_app, shown_texts

NB = " "


class SignInInFrenchTests(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.addCleanup(i18n.set_language, "en")
        patch = mock.patch.dict(os.environ, {"BOL_LANG": "fr"})
        patch.start()
        self.addCleanup(patch.stop)
        # A box answered by the fake exec has no clicked button, which the
        # download's offer takes for "Sign in": the real sign-in would then
        # fetch xodus-cli and open its window. Neither may start here.
        for guard in (mock.patch("bol.xodus.login",
                                 side_effect=AssertionError("no sign-in")),
                      mock.patch("bol.xodus.signed_in", return_value=False)):
            guard.start()
            self.addCleanup(guard.stop)
        context = headless_window()
        self.window = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        link = mock.patch.object(self.window, "_link_store_account")
        link.start()
        self.addCleanup(link.stop)
        self.seen = []

    def _answering(self):
        """OreMessageBox.exec answered at once, what it showed noted."""
        return mock.patch.object(gui.OreMessageBox, "exec",
                                 lambda box: self._answer(box))

    def _answer(self, box):
        self.seen.append({
            "title": box.windowTitle(),
            "text": box._text_lbl.text(),
            "buttons": [b.text() for b in box.findChildren(QPushButton)
                        if b.text()],
            "checks": [c.text() for c in box.findChildren(QCheckBox)],
        })
        return 0

    def test_the_warning_before_playing_offline(self):
        with self._answering():
            self.window._offer_online_sign_in()
            self.window._offer_online_sign_in(signed_out_by_update=True)
        offline, again = self.seen
        self.assertEqual(offline["title"], "Pas connecté pour jouer en ligne")
        self.assertTrue(offline["text"].startswith(
            f"Minecraft va démarrer, mais en mode hors ligne{NB}: sans "
            "Realms"))
        self.assertEqual(offline["checks"], ["Ne plus m'avertir"])
        self.assertEqual(offline["buttons"], ["Jouer hors ligne",
                                              "Se connecter"])
        self.assertEqual(again["title"],
                         "Reconnectez-vous pour jouer en ligne")
        self.assertIn("packs de skins", again["text"])

    def test_the_offer_of_the_download_sign_in(self):
        with self._answering():
            self.window._offer_store_account_link()
            self.window._offer_download_sign_in()
        offer, one_more = self.seen
        self.assertEqual(offer["title"],
                         "Connectez-vous pour télécharger Minecraft")
        self.assertTrue(offer["text"].startswith(
            "Le Microsoft Store remet le jeu"))
        self.assertEqual(offer["buttons"], ["Pas maintenant", "Se connecter"])
        self.assertEqual(one_more["title"], "Encore une connexion")
        self.assertTrue(one_more["text"].startswith(
            "Vous êtes connecté pour jouer en ligne."))

    def test_a_sign_in_already_open(self):
        with self._answering():
            self.window._store_login_already_open()
        box, = self.seen
        self.assertEqual(box["title"], "Connexion déjà ouverte")
        self.assertEqual(box["buttons"], ["Annuler la connexion",
                                          "Continuer d'attendre"])

    def test_the_status_line_while_the_download_sign_in_runs(self):
        with mock.patch.object(self.window, "_start_worker",
                               return_value=False) as start:
            gui.MainWindow._link_store_account(self.window)
        start.assert_called_once()
        self.assertEqual(
            self.window.status_label.text(),
            "Terminez la connexion Microsoft dans la fenêtre qui s'ouvre…")

    def test_the_code_dialog(self):
        self.window._code_dialog("https://www.microsoft.com/link", "AB12CD34")
        dialog = self.window._auth_dialog
        self.addCleanup(dialog.close)
        texts = shown_texts(dialog)
        for french in ("Connexion à Microsoft",
                       "Se connecter avec Microsoft",
                       "Utilisez le compte qui possède Minecraft.",
                       "1. Ouvrez la page de connexion",
                       "Ouvrir la connexion Microsoft ↗",
                       "2. Saisissez ce code", "Copier le code",
                       "En attente de la fin de votre connexion dans le "
                       "navigateur…", "Annuler"):
            self.assertIn(french, texts)
        self.window._copy_signin_code("AB12CD34")
        self.assertEqual(self.window._copy_btn.text(), "Copié ✓")


if __name__ == "__main__":
    unittest.main()
