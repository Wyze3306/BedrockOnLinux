"""Settings ▸ Advanced ▸ Game engine: Automatic, or a published revision."""
# SPDX-License-Identifier: MIT

import unittest
from unittest import mock

from bol import cachyos, config, gui, winegdk
from tests.guiharness import headless_window, qt_app

PINNED = config.WINEGDK_BUILD_REV
ENGINES = [
    {"rev": "wow64-archs-native99", "date": "2026-12-02", "pinned": False,
     "newer": True},
    {"rev": PINNED, "date": "2026-11-19", "pinned": True, "newer": False},
    {"rev": "wow64-archs-native5", "date": "2026-07-22", "pinned": False,
     "newer": False},
]


class EngineChoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        # Offered on any x86-64 computer; the tests may run on another.
        patch = mock.patch.object(cachyos, "problem", return_value=None)
        patch.start()
        self.addCleanup(patch.stop)

    def _items(self, combo):
        return [(combo.itemText(i), combo.itemData(i))
                for i in range(combo.count())]

    def test_automatic_by_default_with_no_warning(self):
        with headless_window() as window:
            _ = window.settings_page   # the settings tabs build lazily
            _ = window.settings_page   # the settings tabs build lazily
            combo = window.engine_rev_combo
            self.assertEqual(combo.currentIndex(), 0)
            self.assertEqual(combo.currentData(), "")
            self.assertIn("(recommended)", combo.currentText())
            self.assertTrue(window.engine_rev_note.isHidden())

    def test_published_engines_are_listed_but_the_pinned_is_automatic(self):
        with headless_window() as window:
            _ = window.settings_page   # the settings tabs build lazily
            _ = window.settings_page   # the settings tabs build lazily
            window._fill_engine_choices(ENGINES)
            items = self._items(window.engine_rev_combo)
        self.assertEqual([data for _text, data in items],
                         ["", "cachyos", "wow64-archs-native99",
                          "wow64-archs-native5"])
        self.assertIn("newer", items[2][0])
        self.assertIn("older", items[3][0])
        self.assertTrue(items[2][0].startswith("native99"))

    def test_choosing_saves_and_warns_and_automatic_undoes_it(self):
        with headless_window() as window, \
                mock.patch.object(gui, "save_settings") as save:
            _ = window.settings_page   # the settings tabs build lazily
            window._fill_engine_choices(ENGINES)
            combo = window.engine_rev_combo
            combo.setCurrentIndex(combo.findData("wow64-archs-native99"))
            self.assertEqual(save.call_args.args[0]["engine_rev"],
                             "wow64-archs-native99")
            self.assertFalse(window.engine_rev_note.isHidden())
            self.assertIn("native99", window.engine_rev_note.text())
            combo.setCurrentIndex(0)
            self.assertNotIn("engine_rev", save.call_args.args[0])
            self.assertTrue(window.engine_rev_note.isHidden())

    def test_a_chosen_engine_shows_before_github_is_asked(self):
        with headless_window(engine_rev="wow64-archs-native99") as window:
            _ = window.settings_page   # the settings tabs build lazily
            _ = window.settings_page   # the settings tabs build lazily
            combo = window.engine_rev_combo
            self.assertEqual(combo.currentData(), "wow64-archs-native99")
            self.assertFalse(window.engine_rev_note.isHidden())

    def test_a_chosen_engine_github_no_longer_has_stays_listed(self):
        with headless_window(engine_rev="wow64-archs-native77") as window:
            _ = window.settings_page   # the settings tabs build lazily
            _ = window.settings_page   # the settings tabs build lazily
            window._fill_engine_choices(ENGINES)
            combo = window.engine_rev_combo
            self.assertEqual(combo.currentData(), "wow64-archs-native77")
            self.assertIn("not published any more", combo.currentText())

    def test_the_community_engine_says_what_it_is(self):
        with headless_window() as window, \
                mock.patch.object(gui, "save_settings") as save:
            _ = window.settings_page   # the settings tabs build lazily
            combo = window.engine_rev_combo
            index = combo.findData("cachyos")
            self.assertEqual(combo.itemText(index),
                             "GDK-Proton-CachyOS — community build")
            combo.setCurrentIndex(index)
            self.assertEqual(save.call_args.args[0]["engine_rev"], "cachyos")
            self.assertFalse(window.engine_rev_note.isHidden())
            self.assertIn("GDK-Proton-CachyOS is a community build, without "
                          "BedrockOnLinux's own Wine patches.",
                          window.engine_rev_note.text())
            combo.setCurrentIndex(0)
            self.assertNotIn("engine_rev", save.call_args.args[0])
            self.assertTrue(window.engine_rev_note.isHidden())

    def test_the_community_engine_is_offered_where_it_can_run(self):
        with mock.patch.object(cachyos, "problem", return_value="not here"), \
                headless_window() as window:
            _ = window.settings_page   # the settings tabs build lazily
            self.assertEqual(window.engine_rev_combo.findData("cachyos"), -1)

    def test_find_engines_looks_for_its_release_once_it_is_chosen(self):
        for chosen, asked in (("cachyos", [True]), ("", [])):
            with self.subTest(chosen), \
                    mock.patch.object(cachyos, "lookup") as lookup, \
                    headless_window(engine_rev=chosen) as window:
                _ = window.settings_page   # the settings tabs build lazily
                self._search(window, lambda ignore_cache=False: ENGINES)
                self.assertEqual([call.kwargs["ignore_cache"]
                                  for call in lookup.call_args_list], asked)
                self.assertEqual(window.engine_rev_combo.currentData(),
                                 chosen)

    def test_find_engines_asks_github_once_clicked(self):
        asked = []

        def published_engines(ignore_cache=False):
            asked.append(ignore_cache)
            return ENGINES

        with headless_window() as window, \
                mock.patch.object(winegdk, "published_engines",
                                  published_engines):
            _ = window.settings_page   # the settings tabs build lazily
            window._find_engines()
            worker = window._workers["engine-list"]
            worker.wait(5000)
            for _ in range(20):
                self.app.processEvents()
            self.assertEqual(asked, [True])
            self.assertEqual(window.engine_rev_combo.count(), 4)
            self.assertTrue(window.engine_find_btn.isEnabled())

    def _search(self, window, published_engines):
        with mock.patch.object(winegdk, "published_engines",
                               published_engines):
            window._find_engines()
            window._workers["engine-list"].wait(5000)
            for _ in range(20):
                self.app.processEvents()

    def test_the_answer_is_said_in_the_card_under_the_button(self):
        """It went to the status line next to PLAY, which is not on the
        Settings page: offline, the click seemed to do nothing."""
        def offline(ignore_cache=False):
            raise OSError("Network is unreachable")

        with headless_window() as window:
            _ = window.settings_page    # the settings tabs build lazily
            before = window.status_label.text()
            note = window.engine_find_note
            self.assertTrue(note.isHidden())
            self._search(window, lambda ignore_cache=False: ENGINES)
            self.assertFalse(note.isHidden())
            self.assertEqual(note.text(),
                             "2 other published game engines found.")
            self._search(window, offline)
            self.assertFalse(note.isHidden())
            self.assertEqual(note.text(), "Could not list the game engines: "
                             "Network is unreachable")
            self.assertEqual(window.status_label.text(), before)

    def test_one_engine_and_none_are_each_said_in_a_sentence_of_their_own(self):
        # It read "1 other published game engine(s) found.": a sentence
        # for one, another for several, and the "(s)" in neither.
        with headless_window() as window:
            _ = window.settings_page    # the settings tabs build lazily
            note = window.engine_find_note
            self._search(window, lambda ignore_cache=False: ENGINES[:2])
            self.assertEqual(note.text(),
                             "One other published game engine found.")
            self._search(window, lambda ignore_cache=False: ENGINES[1:2])
            self.assertEqual(note.text(),
                             "No other published game engine found.")

    def test_the_card_says_its_answer_in_the_players_language(self):
        from bol import i18n

        def offline(ignore_cache=False):
            raise OSError("Network is unreachable")

        try:
            with headless_window() as window:
                i18n.set_language("fr")     # before the page is built
                _ = window.settings_page
                with mock.patch.object(winegdk, "published_engines",
                                       lambda ignore_cache=False: ENGINES):
                    window._find_engines()
                    looking = window.engine_find_btn.text()
                    window._workers["engine-list"].wait(5000)
                    for _ in range(20):
                        self.app.processEvents()
                found = window.engine_find_note.text()
                self._search(window, offline)
                failed = window.engine_find_note.text()
        finally:
            i18n.set_language("en")
        self.assertEqual(looking, "Recherche…")
        self.assertEqual(found,
                         "2 autres moteurs du jeu publiés ont été trouvés.")
        self.assertEqual(failed, "Impossible de lister les moteurs du jeu\u00a0"
                                 ": Network is unreachable")

    def test_the_button_keeps_its_label_in_the_players_language(self):
        from bol import i18n
        try:
            with headless_window() as window:
                i18n.set_language("fr")     # before the page is built
                _ = window.settings_page
                label = window.engine_find_btn.text()
                self._search(window, lambda ignore_cache=False: ENGINES)
                after = window.engine_find_btn.text()
        finally:
            i18n.set_language("en")
        self.assertEqual(label, "Chercher des moteurs")
        self.assertEqual(after, label)


if __name__ == "__main__":
    unittest.main()
