"""The edition toggle next to PLAY offers Minecraft Education (#351)."""
# SPDX-License-Identifier: MIT

import time
import unittest
from pathlib import Path
from unittest import mock

from bol import gui, xodus
from tests.guiharness import headless_window, qt_app

RELEASE = xodus.edition("release")
PREVIEW = xodus.edition("preview")
EDUCATION = xodus.edition("education")


def _versions():
    return [
        {"tag": "1.26.33.3", "beta": False, "edition": RELEASE,
         "installed": False},
        {"tag": "1.26.60.24", "beta": True, "edition": PREVIEW,
         "installed": False},
        {"tag": "1.26.33.0", "beta": False, "edition": EDUCATION,
         "installed": False},
    ]


class LabelTests(unittest.TestCase):
    def test_every_edition_gets_a_label_of_its_own(self):
        labels = [gui._version_label(v) for v in _versions()]
        self.assertEqual(len(set(labels)), len(labels))
        self.assertTrue(labels[2].endswith("·  EDU"))
        self.assertNotIn("BETA", labels[2])

    def test_an_entry_names_its_edition_with_or_without_the_dict(self):
        edition = gui._version_edition_id
        self.assertEqual(edition({"beta": True}), "preview")
        self.assertEqual(edition({"beta": False}), "release")
        self.assertEqual(edition({"beta": False, "edition": EDUCATION}),
                         "education")

    def test_a_saved_build_is_looked_up_in_the_edition_last_played(self):
        versions = [
            {"tag": "1.26.33.0", "beta": False, "edition": RELEASE},
            {"tag": "1.26.33.0", "beta": False, "edition": EDUCATION},
        ]
        with mock.patch.object(gui, "load_settings", return_value={
                "mc_version": "1.26.33.0", "mc_edition": "education"}):
            self.assertEqual(gui.MainWindow._saved_version_index(versions), 1)
        with mock.patch.object(gui, "load_settings", return_value={
                "mc_version": "1.26.33.0"}):
            self.assertEqual(gui.MainWindow._saved_version_index(versions), 0)


class ToggleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def test_the_education_button_filters_and_picks_education(self):
        saved = {}
        with headless_window() as window, \
                mock.patch.object(gui, "save_settings",
                                  side_effect=saved.update):
            window._on_versions_loaded(_versions())
            window.education_btn.click()
            window._flush_pending_settings()

            self.assertTrue(window.education_btn.isChecked())
            self.assertEqual(saved.get("ui_edition"), "education")
            self.assertFalse(saved.get("show_betas"))
            picked = window.selected_version()
            self.assertEqual(picked["edition"]["id"], "education")
            shown = [v for v in window.ui_state["versions"]
                     if window._edition_matches(v)]
            self.assertEqual([v["tag"] for v in shown], ["1.26.33.0"])
            self.assertIn("EDU", window.selected_chip.text())

            window.stable_btn.click()
            self.assertEqual(window.selected_version()["edition"]["id"],
                             "release")
            self.assertTrue(window.stable_btn.isChecked())

    def test_the_saved_toggle_comes_back_on_education(self):
        with headless_window(ui_edition="education") as window:
            self.assertTrue(window.education_btn.isChecked())
        with headless_window(show_betas=True) as window:
            self.assertTrue(window.preview_btn.isChecked())

    def test_play_on_education_does_not_ask_for_the_xbox_sign_in(self):
        for edition, asked in ((EDUCATION, False), (RELEASE, True)):
            with self.subTest(edition=edition["id"]), \
                    headless_window() as window, \
                    mock.patch.object(gui, "LaunchWorker") as worker, \
                    mock.patch.object(window, "selected_version",
                                      return_value={"edition": edition,
                                                    "tag": "1.26.33.0"}), \
                    mock.patch.object(window, "_online_sign_in_settled",
                                      return_value=True) as settled, \
                    mock.patch.object(window, "_start_worker",
                                      return_value=True):
                window.play_btn.click()
                self.assertEqual(settled.called, asked)
                self.assertTrue(worker.called)

    def test_a_build_page_can_point_the_picker_at_an_education_build(self):
        with headless_window() as window:
            window._on_versions_loaded(_versions())
            self.assertTrue(window.select_build("1.26.33.0", False,
                                                edition="education"))
            self.assertEqual(window.selected_version()["edition"]["id"],
                             "education")
            self.assertFalse(window.select_build("1.26.33.0", True))


class InstallationsPlayTests(unittest.TestCase):
    """PLAY on a row of the Installations page."""

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    @staticmethod
    def _build(edition, version, folder=None):
        return {"edition": edition, "name": xodus.edition(edition)["name"],
                "version": version, "managed": True, "beta": False,
                "path": Path("/games") / edition / (folder or version)}

    def test_play_on_an_education_row_starts_education(self):
        """The row's build was looked up as a Bedrock one, was not found,
        and PLAY started the Bedrock build picked beside it."""
        with headless_window() as window:
            window._on_versions_loaded(_versions())
            started = []
            with mock.patch.object(
                    window, "do_play",
                    side_effect=lambda: started.append(
                        window.selected_version())):
                window.installations_page._play_build(
                    self._build("education", "1.26.33.0"))
        picked, = started
        self.assertEqual(picked["edition"]["id"], "education")
        self.assertEqual(picked["tag"], "1.26.33.0")

    def test_a_store_title_is_found_by_its_folder(self):
        """A Store title's folder is "current"; its row shows the build
        number inside, which the picker does not list."""
        dungeons = xodus.edition("dungeons")
        versions = _versions() + [{"tag": xodus.STORE_BUILD, "beta": False,
                                   "edition": dungeons, "installed": True}]
        with headless_window() as window:
            window._on_versions_loaded(versions)
            with mock.patch.object(window, "do_play") as play:
                window.installations_page._play_build(self._build(
                    "dungeons", "1.17.0.0", folder=xodus.STORE_BUILD))
            play.assert_called_once()
            self.assertEqual(window.selected_version()["edition"]["id"],
                             "dungeons")

    def test_a_build_missing_from_the_list_starts_nothing_else(self):
        with headless_window() as window:
            window._on_versions_loaded(_versions())
            with mock.patch.object(window, "do_play") as play, \
                    mock.patch.object(window, "warn_box") as warned:
                window.installations_page._play_build(
                    self._build("uwp", "1.21.51.0"))
        play.assert_not_called()
        warned.assert_called_once()
        self.assertIn("1.21.51.0", warned.call_args.args[1])


class AddVersionDialogTests(unittest.TestCase):
    """Installations ▸ Add a version."""

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def test_the_reason_a_link_was_refused_stays_on_screen(self):
        """It was replaced at once by the links' own green verdict ("… — 1
        link(s)"), so the player never saw why nothing was added."""
        from bol import extrabuilds, gui_installations  # noqa: PLC0415
        link = ("http://assets1.xboxlive.com/8/19ef2a46-d048-420e-93f1-"
                "1d386d81c65d/7792d9ce-355a-493c-afbd-768f4a77c3b0/"
                "1.26.6601.0.2e8f9d04-0703-4a00-a3fd-2af9560248db/"
                "Microsoft.MinecraftUWP_1.26.6601.0_x64__8wekyb3d8bbwe"
                ".msixvc")
        why = ("Microsoft's package server did not answer that link. "
               "assets1.xboxlive.com could not be found, so this computer "
               "looks offline.")
        with headless_window() as window, \
                mock.patch.object(extrabuilds, "add_build",
                                  side_effect=extrabuilds.ExtraBuildError(
                                      why)):
            dialog = gui_installations.AddVersionDialog(window)
            dialog.links.setPlainText(link)
            self.assertTrue(dialog.add_btn.isEnabled())
            dialog._add()
            deadline = time.monotonic() + 5
            while (dialog._busy or "Checking" in dialog.verdict.text()) \
                    and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            self.app.processEvents()
            said, can_add = dialog.verdict.text(), dialog.add_btn.isEnabled()
            dialog.reject()
        self.assertEqual(said, why)
        self.assertTrue(can_add)


if __name__ == "__main__":
    unittest.main()
