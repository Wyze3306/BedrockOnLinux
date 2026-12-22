"""Settings in the player's language: each tab, and the boxes it opens."""
# SPDX-License-Identifier: MIT

import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QLineEdit

from bol import cachyos, config, engine_arch, gpus, gui, i18n, update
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


def _wait(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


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
        r"community build|"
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
                mock.patch.object(cachyos, "problem", return_value=None),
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
            community = window.engine_rev_note.text()
            window.engine_rev_combo.setCurrentIndex(2)
            note = window.engine_rev_note.text()
        self.assertEqual([t for t in texts + gpu + engines + arm
                          if self.ENGLISH.search(t)], [])
        self.assertEqual(gpu[1], "Intel UHD Graphics 630 (0000:00:02.0) — "
                                 "gère l'affichage")
        self.assertRegex(engines[0], r"^Automatique — \S+ \(recommandé\)$")
        self.assertEqual(engines[1:], [
            "GDK-Proton-CachyOS — version de la communauté",
            "native99 — plus récent que celui de cette version, publié le "
            "2026-12-02",
            "native5 — plus ancien, publié le 2026-07-22"])
        self.assertTrue(community.startswith(
            "⚠ GDK-Proton-CachyOS est un moteur de la communauté, sans les "
            "correctifs Wine propres à BedrockOnLinux. Il prend effet au "
            "prochain JOUER."), community)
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


class GeneralTabTests(_French):
    """Settings ▸ General said what the controller support was doing, and
    opened the cover picker and its boxes, in English in every language."""

    def test_the_controller_status_speaks_the_players_language(self):
        with headless_window() as window:
            _ = window.settings_page
            said = []
            for nav, devices in ((None, ()), (object(), ()),
                                 (object(), ("Xbox Wireless Controller",))):
                window.nav, window._nav_devices = nav, devices
                window._refresh_controller_status()
                said.append(window.controller_status.text())
            window.nav = None
        self.assertEqual(said, [
            "La navigation à la manette est désactivée.",
            "En attente d'une manette. Une manette branchée maintenant est "
            "reconnue sans redémarrer le lanceur.",
            "Prêt — Xbox Wireless Controller"])

    def test_choosing_a_cover_speaks_the_players_language(self):
        with tempfile.TemporaryDirectory() as folder, \
                headless_window() as window, \
                mock.patch.object(gui, "pick_paths") as picked, \
                mock.patch.object(gui.OreMessageBox, "warning") as warned:
            not_a_picture = Path(folder, "notes.png")
            not_a_picture.write_text("not a picture")
            window._replace_cover("release")
            title, filters, chosen = picked.call_args.args[1:4]
            chosen([str(not_a_picture)])
        self.assertEqual(title, "Choisir une image de couverture pour "
                                "Minecraft: Bedrock Edition")
        self.assertEqual(filters, "Images (*.png *.jpg *.jpeg *.webp *.bmp);;"
                                  "Tous les fichiers (*)")
        self.assertEqual(warned.call_args.args[1:], (
            "Impossible d'ouvrir l'image",
            "Le fichier choisi n'est pas dans un format d'image pris en "
            "charge."))


class NetworkTabTests(_French):
    """Settings ▸ Network said how this install updates and what became of
    the signed data file in English in every language."""

    def _status(self, feed_state, updates="off"):
        # conftest turns updates off for every test through the environment.
        with mock.patch.dict(os.environ, {"BOL_NETWORK_UPDATES": updates}), \
                headless_window() as window, \
                mock.patch.object(gui, "update_kind", create=True,
                                  return_value="appimage"), \
                mock.patch.object(update, "update_kind",
                                  return_value="appimage"), \
                mock.patch.object(gui.feed, "status",
                                  return_value=feed_state), \
                mock.patch.object(gui.proxy, "apply", return_value=None):
            _ = window.settings_page
            window.network_status.setText("")
            window._refresh_network_status()
            self.assertTrue(_wait(lambda: window.network_status.text()))
            return window.network_status.text().split("\n")

    def test_the_install_and_data_file_lines_speak_the_players_language(self):
        install = (f"Cette installation{NB}: AppImage — se remplace "
                   f"elle-même, garde la précédente ({config.PRETTY} "
                   f"{config.VERSION})")
        data = f"Fichier de données{NB}: "
        self.assertEqual(
            self._status({"in_service": True, "serial": "2026-12-14.1"},
                         updates="ask"),
            [install, data + "2026-12-14.1, signature valide."])
        self.assertEqual(
            self._status({"in_service": True, "serial": None},
                         updates="ask"),
            [install, data + "aucun récupéré pour l'instant."])
        self.assertEqual(
            self._status({"in_service": True, "serial": "2026-12-14.1"}),
            [install, data + "ignoré (les mises à jour sont désactivées)."])
        self.assertEqual(
            self._status({"in_service": False, "serial": None}),
            [install, data + "pas en service dans cette version."])


class ToolsTabTests(_French):
    """Settings ▸ Tools opened BetterRTX, import, DLL injector, account
    profile and direct launch boxes in English in every language."""

    def setUp(self):
        super().setUp()
        self.shown = []
        for name in ("info_box", "warn_box", "error_box"):
            patch = mock.patch.object(
                gui.MainWindow, name,
                lambda _w, title, message, *_a, **_k: self.shown.append(
                    (title, message)))
            patch.start()
            self.addCleanup(patch.stop)

    def test_betterrtx_asks_and_answers_in_the_players_language(self):
        presets = [{"name": "Default", "material_version": None}]
        with headless_window() as window, \
                mock.patch.object(gui.OreInputDialog, "getItem",
                                  return_value=("", False)) as asked:
            window._pick_betterrtx(([], 3, {}))
            window._pick_betterrtx((presets, 3, {"installed": "Ultra"}))
        self.assertEqual(self.shown[0][0], "BetterRTX")
        self.assertTrue(self.shown[0][1].startswith(
            "Aucun préréglage BetterRTX n'est encore fait pour cette version "
            f"de Minecraft (ses shaders sont au format 3{NB};"),
            self.shown[0][1])
        self.assertEqual(asked.call_args.args[2:4], (
            f"Installé actuellement{NB}: Ultra\n\nPréréglage à installer{NB}:",
            ["Default  (préréglage plus ancien)"]))

    def test_the_dll_injector_speaks_the_players_language(self):
        with headless_window(injector_dll_type="file") as window, \
                mock.patch.object(gui, "_mc_running", return_value=False), \
                mock.patch.object(gui, "log_game_not_found") as logged, \
                mock.patch.object(gui, "dll_settings_dir",
                                  return_value=None):
            page = window.settings_page
            window._do_inject()
            # A report then says what ran instead of the game (#540).
            logged.assert_called_once_with()
            window.open_dll_settings()
            hints = [edit.placeholderText()
                     for edit in page.findChildren(QLineEdit)]
        self.assertEqual(self.shown, [
            ("Injecteur de DLL", "Lancez d'abord Minecraft et attendez le "
                                 "menu principal, puis injectez."),
            ("Paramètres de la DLL",
             f"Jouez une fois d'abord{NB}: les DLL client gardent leurs "
             "paramètres dans le préfixe Wine du jeu, que le premier "
             "lancement crée.")])
        self.assertIn("Chemin vers client.dll", hints)

    def test_import_and_shortcuts_speak_the_players_language(self):
        with headless_window() as window, \
                mock.patch.object(gui, "pick_paths") as picked, \
                mock.patch.object(gui.OreInputDialog, "getText",
                                  return_value=("", False)) as named, \
                mock.patch.object(gui, "require_shortcuts_supported"), \
                mock.patch.object(gui, "write_play_shortcut",
                                  return_value="/apps/play.desktop"), \
                mock.patch.object(gui, "play_launch_command",
                                  return_value="bol play"), \
                mock.patch.object(gui, "direct_launch_readiness",
                                  return_value=["Sign in."]):
            window._do_import()
            window._do_create_profile_shortcut()
            window._do_play_shortcut()
        title, filters = picked.call_args.args[1:3]
        self.assertEqual(title, "Importer du contenu Minecraft")
        self.assertTrue(filters.startswith("Contenu Minecraft (*.mcpack"))
        self.assertIn(";;Tous les fichiers (*.*)", filters)
        self.assertEqual(named.call_args.args[1], "Nouveau profil")
        self.assertEqual(self.shown, [(
            "Raccourci de lancement direct",
            f"Créé{NB}:\n/apps/play.desktop\n\nIl démarre Minecraft tout de "
            "suite, sans fenêtre du lanceur. Ajoutez-le à Steam avec "
            f"«{NB}Ajouter un jeu non-Steam{NB}».\n\nCommande directe{NB}:\n"
            f"bol play\n\nReste à faire dans le lanceur{NB}:\n• Sign in.")])


if __name__ == "__main__":
    unittest.main()
