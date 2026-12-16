"""The rows of the Installations page: what they say about each build and
what they offer to do with it."""
# SPDX-License-Identifier: MIT

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtWidgets import QLabel, QPushButton  # noqa: E402

from bol import gui  # noqa: E402
from tests.guiharness import headless_window, qt_app, shown_texts  # noqa: E402

pytestmark = pytest.mark.gui


def _build(version, **facts):
    build = {"edition": "release", "name": "Minecraft for Windows",
             "version": version, "size": 3 << 30, "managed": True,
             "legacy": False, "playable": True, "in_use": False,
             "path": Path("/games/release") / version}
    build.update(facts)
    return build


def _rows(page):
    layout = page.rows_layout
    return [layout.itemAt(i).widget() for i in range(layout.count())]


def _row_facts(row):
    """The row's line under its title, and the texts of its buttons."""
    labels = [label.text() for label in row.findChildren(QLabel)]
    buttons = {button.text() for button in row.findChildren(QPushButton)}
    return labels, buttons


class BuildRowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def test_the_players_own_folder_is_not_offered_for_removal(self):
        """Remove was there, its confirmation said it would delete the
        folder, and then the launcher refused to."""
        own = _build("1.26.30.2", managed=False,
                     path=Path("/home/player/Bedrock/1.26.30.2"))
        with headless_window() as window:
            page = window.installations_page
            page.set_builds([_build("1.26.60.5"), own], "")
            (_, downloaded), (labels, mine) = map(_row_facts, _rows(page))
        self.assertIn(gui.tr("Remove"), downloaded)
        self.assertNotIn(gui.tr("Remove"), mine)
        self.assertIn(gui.tr("Folder"), mine)
        self.assertTrue(any(
            "your own folder: the launcher does not remove it" in text
            for text in labels), labels)

    def test_a_row_says_what_the_old_versions_tab_said(self):
        """In use, incomplete, or from before the move to the Store: the
        notes the page lost when it replaced the old Versions tab."""
        builds = [_build("1.26.60.5", in_use=True),
                  _build("1.26.50.1", playable=False),
                  _build("1.21.51.2", edition=None, legacy=True,
                         path=Path("/games/1.21.51.2"))]
        with headless_window() as window:
            page = window.installations_page
            page.set_builds(builds, "")
            lines = [" | ".join(_row_facts(row)[0]) for row in _rows(page)]
        in_use, incomplete, legacy = lines
        self.assertIn("in use", in_use)
        self.assertNotIn("incomplete", in_use)
        self.assertIn("incomplete: PLAY downloads it again", incomplete)
        self.assertIn("installed before the move to the Microsoft Store",
                      legacy)
        self.assertNotIn("your own folder", legacy)
        # The facts come before the path, which gives way first.
        self.assertLess(legacy.index("installed before"),
                        legacy.index("/games/1.21.51.2"))


class ForgetAddedBuildTests(unittest.TestCase):
    """New installation: a build the player added by its link."""

    LINK = ("http://assets1.xboxlive.com/8/19ef2a46-d048-420e-93f1-"
            "1d386d81c65d/7792d9ce-355a-493c-afbd-768f4a77c3b0/"
            "1.26.6601.0.2e8f9d04-0703-4a00-a3fd-2af9560248db/"
            "Microsoft.MinecraftUWP_1.26.6601.0_x64__8wekyb3d8bbwe.msixvc")

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def test_a_build_added_by_its_link_can_be_taken_off_the_list(self):
        """Only `versions --forget` could take it off: the window offered
        no way back from "Add a version"."""
        from bol import extrabuilds, gui_installations, xodus  # noqa: PLC0415
        release = xodus.edition("release")
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(extrabuilds, "FILE",
                                  Path(td) / "extra-builds.json"), \
                headless_window() as window, \
                mock.patch.object(window, "refresh_versions") as refresh:
            extrabuilds.FILE.write_text(json.dumps({"builds": {"release": {
                "1.26.66.1": {"urls": [self.LINK], "source": "added",
                              "added": 1}}}}))
            window.ui_state["labels"] = ["26.66", "26.60"]
            window.ui_state["versions"] = [
                {"tag": "1.26.66.1", "beta": False, "edition": release,
                 "source": "added"},
                {"tag": "1.26.60.5", "beta": False, "edition": release}]
            dialog = gui_installations.NewInstallationDialog(window)
            dialog._set_edition("all")

            def rows():
                return {dialog.list.item(i).data(Qt.UserRole + 10)[1]["tag"]:
                        dialog.list.item(i)
                        for i in range(dialog.list.count())}

            dialog.list.setCurrentItem(rows()["1.26.60.5"])
            offered_for_listed = dialog.forget_btn.isVisibleTo(dialog)
            dialog.list.setCurrentItem(rows()["1.26.66.1"])
            offered_for_added = dialog.forget_btn.isVisibleTo(dialog)
            dialog.forget_btn.click()
            left, note = sorted(rows()), dialog.note_lbl.text()
            kept = extrabuilds.load()["builds"].get("release", {})
            dialog.reject()
        self.assertFalse(offered_for_listed)
        self.assertTrue(offered_for_added)
        self.assertEqual(left, ["1.26.60.5"])
        self.assertEqual(kept, {})
        self.assertEqual(note, "1.26.66.1 was taken off the list. If it is "
                               "installed, it stays installed.")
        # The list beside PLAY is read again, from the index already read.
        self.assertEqual(refresh.call_args.kwargs.get("ignore_cache", False),
                         False)


class InstallationsLanguageTests(unittest.TestCase):
    """The line over the list said "No Minecraft build is installed yet —
    PLAY downloads…" or "2 builds installed, 6.0 GB in total." in
    English whatever the launcher's language."""

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        from bol import i18n  # noqa: PLC0415
        self.addCleanup(i18n.set_language, "en")
        patch = mock.patch.dict(os.environ, {"BOL_LANG": "fr"})
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_summary_line_speaks_the_players_language(self):
        with headless_window() as window, mock.patch.object(
                gui.shutil, "disk_usage",
                return_value=mock.Mock(free=10 << 30)):
            window._show_builds([])
            empty = window.builds_summary.text()
            window._show_builds([_build("1.26.60.5"), _build("1.26.50.1")])
            two = window.builds_summary.text()
            window._show_builds([_build("1.26.60.5")])
            one = window.builds_summary.text()
        self.assertEqual(
            empty, "Aucune version de Minecraft n'est encore installée\u00a0:"
            " JOUER télécharge la version choisie sur l'écran principal.")
        self.assertTrue(two.startswith(
            "2 versions installées, 6.0 GB au total."), two)
        self.assertTrue(two.endswith(" 10.0 GB libres sur ce disque."), two)
        self.assertTrue(one.startswith("1 version installée, 3.0 GB"), one)

    def test_an_install_already_running_is_said_in_the_players_language(self):
        from bol import gui_installations  # noqa: PLC0415
        with headless_window() as window, mock.patch.object(
                gui_installations.OreMessageBox, "information") as box:
            page = window.installations_page
            page._installing = True
            page.open_new_install_dialog()
            page._installing = False
        self.assertEqual(box.call_args.args[1:], (
            "Installation en cours",
            "Attendez la fin du téléchargement ou du lancement en cours "
            "avant d'installer une autre version."))

    def test_the_world_backups_speak_the_players_language(self):
        """The backups said "2 backups, 3.0 GB in total.", "Minecraft,
        before 1.26.60.5", "saved by 1.26.50.1 · 1 world", "Open",
        "Restore", and asked "Restore Minecraft, before 1.26.60.5?" and
        "Copy your worlds to Preview?" in English."""
        backups = [
            {"edition": "release", "reason": "version-change",
             "version": "1.26.60.5", "previous": "1.26.50.1", "worlds": 1,
             "size": 1 << 30, "created": 0, "path": "/nowhere/a"},
            {"edition": "preview", "reason": "before-restore", "worlds": 3,
             "size": 2 << 30, "created": 0, "path": "/nowhere/b"},
        ]
        boxes = []

        def box(_kind, title, text):
            shown = mock.Mock()
            shown.clickedButton.return_value = None
            boxes.append((title, text, shown))
            return shown
        with headless_window() as window, \
                mock.patch.object(gui, "_mc_running", return_value=False), \
                mock.patch.object(window, "_box", side_effect=box), \
                mock.patch.object(window, "question_box",
                                  return_value=False) as asked:
            window._show_backups(backups)
            summary = window.backups_summary.text()
            texts = shown_texts(window.installations_page)
            window._restore_backup(backups[0])
            window._copy_to_preview()
        self.assertEqual(summary, "2 sauvegardes, 3.0 GB au total.")
        self.assertIn("Minecraft, avant 1.26.60.5", texts)
        self.assertIn("Minecraft Preview, avant une restauration", texts)
        self.assertTrue(any(text.endswith(
            " · enregistrée par 1.26.50.1 · 1 monde · 1.0 GB")
            for text in texts), texts)
        self.assertTrue(any(text.endswith(" · 3 mondes · 2.0 GB")
                            for text in texts), texts)
        self.assertIn("Ouvrir", texts)
        self.assertIn("Restaurer", texts)
        (title, text, shown), = boxes
        self.assertEqual(title, "Restaurer Minecraft, avant 1.26.60.5\u00a0?")
        self.assertTrue(text.startswith(
            "Vos mondes, paramètres et serveurs de Minecraft reviennent à "
            "leur état du "), text)
        self.assertEqual([call.args[0] for call in
                          shown.addButton.call_args_list],
                         ["Restaurer", "Annuler"])
        self.assertEqual(asked.call_args.args[0],
                         "Copier vos mondes vers Preview\u00a0?")


class NewInstallationWidthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def test_the_row_of_filters_fits_in_every_language(self):
        """The dialog opened at 540 px whatever its row of filters needed:
        "↻ Refresh index" was cut at both ends in most languages
        ("Actualiser l'inde" in French)."""
        from bol import gui_installations, i18n  # noqa: PLC0415
        self.addCleanup(i18n.set_language, "en")
        cut = {}
        with headless_window() as window:
            for code, _name in i18n.LANGUAGES:
                i18n.set_language(code)
                dialog = gui_installations.NewInstallationDialog(window)
                dialog.show()
                QCoreApplication.processEvents()
                button = dialog.refresh_btn
                if button.width() < button.sizeHint().width():
                    cut[code] = (button.width(), button.sizeHint().width())
                dialog.reject()
        self.assertEqual(cut, {})


if __name__ == "__main__":
    unittest.main()
