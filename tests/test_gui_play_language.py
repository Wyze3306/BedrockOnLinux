"""What PLAY says on its way in the player's language: the boxes that stop
it, the question before the first Preview launch, the GPU safety
acknowledgement and the status line. Nothing here starts a game, a
download or Wine: the steps after each message are replaced."""
# SPDX-License-Identifier: MIT

import os
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QPushButton

from bol import gui, i18n
from bol.gpu_safety import GpuSafetyAcknowledgementStatus
from tests.guiharness import headless_window, qt_app

NB = " "


def _gpu_status(previous_boot_fault=True):
    return GpuSafetyAcknowledgementStatus(
        code="previous-boot", can_acknowledge=True,
        message="an interrupted launch", marker_present=True,
        previous_boot_fault=previous_boot_fault)


class _Boxes:
    """question_box/info_box/error_box/warn_box, noted and answered yes."""

    def __init__(self):
        self.asked, self.info, self.errors, self.warned = [], [], [], []

    def question_box(self, title, message):
        self.asked.append((title, message))
        return True

    def info_box(self, title, message):
        self.info.append((title, message))

    def error_box(self, title, message, **_kwargs):
        self.errors.append((title, message))

    def warn_box(self, title, message):
        self.warned.append((title, message))


class PlayInFrenchTests(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.addCleanup(i18n.set_language, "en")
        patch = mock.patch.dict(os.environ, {"BOL_LANG": "fr"})
        patch.start()
        self.addCleanup(patch.stop)
        # The owner may be playing: nothing here may end a Wine process.
        guard = mock.patch.object(gui, "kill_wine",
                                  side_effect=AssertionError("no kill"))
        guard.start()
        self.addCleanup(guard.stop)
        context = headless_window()
        self.window = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.boxes = _Boxes()
        for name in ("info_box", "error_box", "warn_box"):
            boxed = mock.patch.object(self.window, name,
                                      getattr(self.boxes, name))
            boxed.start()
            self.addCleanup(boxed.stop)
        quiet = mock.patch.object(self.window, "_offer_pending_restart")
        quiet.start()
        self.addCleanup(quiet.stop)

    def status(self):
        return self.window.status_label.text()

    def test_play_with_no_version(self):
        with mock.patch.object(self.window, "_play_through_steam",
                               return_value=False), \
                mock.patch.object(self.window, "selected_version",
                                  return_value=None), \
                mock.patch.object(self.window, "_checked_edition_id",
                                  return_value="no-such-edition"):
            self.window.do_play()
        self.assertEqual(self.boxes.warned, [
            ("Aucune version choisie",
             "Choisissez d'abord une version de Minecraft.")])

    def test_play_while_a_build_installs(self):
        with mock.patch.object(self.window, "_play_through_steam",
                               return_value=False), \
                mock.patch.object(self.window, "selected_version",
                                  return_value={"id": "1.26.65"}), \
                mock.patch.object(self.window, "_installations_page",
                                  SimpleNamespace(_installing=True)):
            self.window.do_play()
        (title, message), = self.boxes.warned
        self.assertEqual(title, "Installation en cours")
        self.assertTrue(message.endswith("puis cliquez sur JOUER."))

    def test_the_question_before_the_first_preview(self):
        seen = []

        def answer(box):
            seen.append((box.windowTitle(), box._text_lbl.text(),
                         [b.text() for b in box.findChildren(QPushButton)
                          if b.text()]))
            return 0

        with mock.patch.object(gui.saves, "preview_copy_pending",
                               return_value=True), \
                mock.patch.object(gui.saves, "keep_preview_separate") as keep, \
                mock.patch.object(gui.OreMessageBox, "exec",
                                  lambda box: answer(box)):
            settled = self.window._preview_data_settled(
                {"edition": {"id": "preview"}})
        self.assertFalse(settled)
        keep.assert_not_called()
        (title, text, buttons), = seen
        self.assertEqual(title, f"Emmener vos mondes dans Preview{NB}?")
        self.assertTrue(text.startswith("Minecraft Preview garde ses "
                                        "propres mondes"))
        self.assertEqual(buttons, ["Copier mes mondes",
                                   "Démarrer Preview à vide", "Annuler"])

    def test_the_status_line_around_a_launch(self):
        with mock.patch.object(self.window, "_show_refused_sign_in"):
            self.window._play_finished(None)
        self.assertEqual(self.status(), "Minecraft s'est fermé.")

        worker = mock.Mock(spec=gui.LaunchWorker)
        worker.isRunning.return_value = True
        worker.cancel.return_value = True
        with mock.patch.dict(self.window._workers, {"play": worker}):
            self.window._kill_clicked()
        self.assertEqual(self.status(), "Arrêt du téléchargement…")

        with mock.patch.object(self.window, "do_play") as play, \
                mock.patch.dict(self.window._workers, {"play": None}):
            self.window._play_again_after_ack()
        play.assert_called_once_with()
        self.assertEqual(self.status(), "Confirmé — démarrage de Minecraft…")

    def test_a_launch_that_fails(self):
        with mock.patch.object(gui, "gpu_crash_acknowledgement_status",
                               return_value=None):
            self.window._play_failed("wineserver went away")
        self.assertEqual(self.status(), "Minecraft n'a pas pu démarrer.")
        self.assertEqual(self.boxes.errors, [
            ("Minecraft n'a pas pu démarrer", "wineserver went away")])

    def test_a_download_with_no_account_twice(self):
        self.window.ui_state["store_signin_offered"] = True
        with mock.patch("bol.xodus.login",
                        side_effect=AssertionError("no sign-in")):
            self.window._store_signin_needed("no account")
        self.assertEqual(self.status(), "Connexion Microsoft nécessaire pour "
                                        "télécharger Minecraft.")
        self.assertEqual(self.boxes.errors, [
            ("Minecraft n'a pas pu être téléchargé", "no account")])

    def test_the_gpu_safety_acknowledgement(self):
        with mock.patch.object(gui, "acknowledge_gpu_crash",
                               return_value=True):
            gui._offer_gpu_incident_acknowledgement(self.boxes, _gpu_status())
        (title, message), = self.boxes.asked
        self.assertEqual(title, "Confirmer l'incident GPU précédent")
        self.assertIn("Ne continuez qu'après avoir réparé", message)
        self.assertTrue(message.endswith(f"Confirmer maintenant{NB}?"))
        (title, message), = self.boxes.info
        self.assertEqual(title, "Sécurité GPU")
        self.assertTrue(message.startswith("L'incident du démarrage "
                                           "précédent a été confirmé."))

        with mock.patch.object(gui, "acknowledge_gpu_crash",
                               return_value=False), \
                mock.patch.object(gui, "gpu_crash_acknowledgement_status",
                                  return_value=_gpu_status(False)):
            gui._offer_gpu_incident_acknowledgement(
                self.boxes, _gpu_status(False))
        self.assertIn("Aucun événement fatal du pilote",
                      self.boxes.asked[1][1])
        self.assertEqual(self.boxes.errors[0][0], "Sécurité GPU")

    def test_copying_the_log(self):
        self.window._copy_log()
        self.assertEqual(self.window.copy_log_btn.text(), "Copié ✓")


if __name__ == "__main__":
    unittest.main()
