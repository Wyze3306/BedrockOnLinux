"""Settings in the player's language: each tab, and the boxes it opens."""
# SPDX-License-Identifier: MIT

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QLineEdit

from bol import config, engine_arch, gpus, gui, i18n
from tests.guiharness import headless_window, qt_app, shown_texts

NB = " "
_CARDS = [
    gpus.Gpu("0000:00:02.0", "8086", "3e9b", "i915", True,
             "Intel UHD Graphics 630"),
    gpus.Gpu("0000:01:00.0", "10de", "25a2", "nvidia", False,
             "NVIDIA GeForce RTX 3050 Mobile"),
]
_ENGINES = [
    {"rev": "wow64-archs-native99", "date": "2026-12-02", "pinned": False,
     "newer": True},
    {"rev": config.WINEGDK_BUILD_REV, "date": "2026-11-19", "pinned": True,
     "newer": False},
    {"rev": "wow64-archs-native5", "date": "2026-07-22", "pinned": False,
     "newer": False},
]


def _items(combo):
    return [combo.itemText(i) for i in range(combo.count())]


class _French(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        self.addCleanup(i18n.set_language, "en")
        patch = mock.patch.dict(os.environ, {"BOL_LANG": "fr"})
        patch.start()
        self.addCleanup(patch.stop)


class AdvancedTabTests(_French):
    """Settings ▸ Advanced said "— runs the display", "Automatic —
    native31 (recommended)", "native99 — newer than this version's,
    published …", the ARM engine card, "e.g., PROTON_USE_WINED3D=1" and the
    boxes that move the launcher's folder in English in every language."""

    ENGLISH = re.compile(
        r"runs the display|Card not found|Automatic —|\(recommended\)|"
        r"newer than|— older|— chosen|ARM engine|x86-64 engine|"
        r"Takes effect at the next|With the ARM engine|e\.g\.|1 for auto")

    def setUp(self):
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for patch in (
                mock.patch.object(config, "DATA", Path(directory.name)),
                mock.patch.object(engine_arch, "prefix_maker",
                                  return_value=None),
                mock.patch.object(engine_arch, "offered", return_value=True),
                mock.patch.object(engine_arch, "problem", return_value=None),
                mock.patch.object(gpus, "list_gpus", return_value=_CARDS)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_tab_speaks_the_players_language(self):
        with headless_window() as window:
            page = window.settings_page
            window._fill_engine_choices(_ENGINES)
            texts = shown_texts(page)
            gpu = _items(window.gpu_combo)
            engines = _items(window.engine_rev_combo)
            arm = _items(window.engine_arch_combo)
            arm_tip = window.engine_arch_combo.toolTip()
            hints = [edit.placeholderText()
                     for edit in page.findChildren(QLineEdit)]
            window.engine_rev_combo.setCurrentIndex(1)
            note = window.engine_rev_note.text()
        self.assertEqual([t for t in texts + gpu + engines + arm
                          if self.ENGLISH.search(t)], [])
        self.assertEqual(gpu[1], "Intel UHD Graphics 630 (0000:00:02.0) — "
                                 "gère l'affichage")
        self.assertRegex(engines[0], r"^Automatique — \S+ \(recommandé\)$")
        self.assertEqual(engines[1:], [
            "native99 — plus récent que celui de cette version, publié le "
            "2026-12-02",
            "native5 — plus ancien, publié le 2026-07-22"])
        self.assertTrue(note.startswith(
            "⚠ native99 n'est pas le moteur avec lequel cette version a été "
            "faite. Il prend effet au prochain JOUER."), note)
        self.assertEqual(arm, ["Automatique — Moteur ARM",
                               "Moteur ARM (expérimental)",
                               "Moteur x86-64 (émulé)"])
        self.assertEqual(arm_tip, "Prend effet au prochain JOUER, qui "
                                  "télécharge le moteur la première fois.")
        self.assertIn(f"p.{NB}ex. PROTON_USE_WINED3D=1 KEY=VALUE", hints)
        self.assertIn(f"1 pour automatique, ou p.{NB}ex. -w 1920 -h 1080 -f",
                      hints)

    def test_moving_the_launchers_folder_asks_in_the_players_language(self):
        with headless_window() as window, \
                mock.patch.object(gui, "_mc_running", return_value=False), \
                mock.patch.object(gui, "get_install_location",
                                  return_value="/srv/old"), \
                mock.patch.object(gui, "default_install_location",
                                  return_value="/srv/default"), \
                mock.patch.object(window, "question_box",
                                  return_value=False) as asked, \
                mock.patch.object(window, "error_box") as refused:
            _ = window.settings_page
            with mock.patch.object(gui, "is_relocation_allowed",
                                   return_value=True):
                window._do_reset_location()
            with mock.patch.object(gui, "is_relocation_allowed",
                                   return_value=False):
                window._do_browse_location()
        self.assertEqual(asked.call_args.args, (
            "Réinitialiser l'emplacement",
            f"Revenir à l'emplacement par défaut (/srv/default){NB}?\n\n"
            "Cela efface seulement la préférence enregistrée — aucun fichier "
            "n'est déplacé ni supprimé. Redémarrage nécessaire."))
        self.assertEqual(refused.call_args.args[0], "Déplacement désactivé")


if __name__ == "__main__":
    unittest.main()
