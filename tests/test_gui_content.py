"""The Add-ons & Maps page, the navigation rail and the home shelf."""
# SPDX-License-Identifier: MIT

import os
import re
import time
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QLabel, QMessageBox

from bol import catalog, gui_content, i18n
from bol.i18n import tr
from tests.guiharness import headless_window, qt_app, shown_texts


def _item(slug, title=None, kind="addons"):
    return {"slug": slug, "title": title or slug.title(), "summary": "s",
            "image": "", "author": "Someone", "downloads": 1234,
            "rating": 4.5, "kind": kind, "tags": [], "updated": "",
            "url": f"https://mcpedl.com/{slug}/"}


def _page(items, page=1, pages=2):
    return {"items": items, "page": page, "pages": pages,
            "total": len(items) * pages}


DETAIL = dict(_item("cool"), versions=["1.21.130"], description="About",
              installation="", images=[], curseforge="https://www.curseforge"
              ".com/minecraft-bedrock/addons/cool", source="curseforge",
              files=[{"name": "Cool.mcaddon", "label": "Cool v2",
                      "url": "https://edge.mcpedl.com/c", "size": "1 KB",
                      "date": "", "installable": True},
                     {"name": "readme.txt", "label": "readme", "url":
                      "https://edge.mcpedl.com/r", "size": "", "date": "",
                      "installable": False}],
              links=[{"name": "Mirror", "url": "https://mcpedl.com/leaving/"
                      "?url=x", "host": "example.com"}])


def _wait(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


class RailTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_every_rail_item_opens_its_page_and_lights_up(self):
        with headless_window() as window, \
                mock.patch.object(catalog, "search",
                                  return_value=_page([])), \
                mock.patch.object(catalog, "library", return_value=[]):
            for key, opener, page in (
                    ("settings", window.open_settings, "settings_page"),
                    ("changelog", window.open_changelog, "changelog_page"),
                    ("profiles", window.open_profiles, "profiles_page"),
                    ("content", window.open_content, "content_page"),
                    ("mods", window.open_mods, "mods_page"),
                    ("home", window.go_home, "hero_page")):
                with mock.patch.object(window, "load_changelogs"), \
                        mock.patch.object(window, "refresh_profiles"):
                    opener()
                    _wait(lambda: True, 0.05)
                self.assertIs(window.stack.currentWidget(),
                              getattr(window, page), key)
                self.assertTrue(window.rail_buttons[key].isChecked(), key)
                self.assertEqual(window.page_title.text(),
                                 window._PAGE_TITLES[key])

    def test_opening_a_page_twice_from_the_rail_keeps_it_open(self):
        with headless_window() as window:
            window.open_settings()
            window.open_settings()
            self.assertIs(window.stack.currentWidget(), window.settings_page)

    def test_the_old_toggles_still_come_back_home(self):
        with headless_window() as window, \
                mock.patch.object(catalog, "search",
                                  return_value=_page([])):
            window.toggle_content()
            self.assertIs(window.stack.currentWidget(), window.content_page)
            window.toggle_content()
            self.assertIs(window.stack.currentWidget(), window.hero_page)
            self.assertTrue(window.rail_buttons["home"].isChecked())


class RailFoldTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_rail_stays_compact_and_exposes_settings_and_installations(self):
        with headless_window() as window:
            window.resize(1225, 660)
            self.assertEqual(window.rail.width(), window.RAIL_WIDE)
            self.assertEqual(window.rail_buttons["settings"].text(),
                             tr("SETTINGS"))
            self.assertIn("installations", window.rail_buttons)
            self.assertTrue(window.rail.isAncestorOf(window.acct_card))
            self.assertTrue(window.rail.isAncestorOf(window.settings_btn))
            self.assertTrue(window.hero_page.isAncestorOf(window.prof_card))


class ContentPageTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        qt_app()

    def _open(self, window, search):
        with mock.patch.object(catalog, "search", search):
            window.open_content()
            page = window.content_page
            self.assertTrue(_wait(lambda: page.items or
                                  page.count_label.text() not in
                                  ("", "Loading…")))
        return page

    def test_discover_lists_a_kind_and_loads_more(self):
        calls = []

        def search(query, kind, sort, page_no=1, refresh=False):
            calls.append((query, kind, sort, page_no))
            return _page([_item(f"{kind}-{page_no}-{i}") for i in range(3)],
                         page_no, 2)

        with headless_window() as window:
            page = self._open(window, search)
            self.assertEqual(calls[0], ("", "addons", "popular", 1))
            self.assertEqual(len(page._cards), 3)
            self.assertTrue(page.more_btn.isVisibleTo(page))
            with mock.patch.object(catalog, "search", search):
                page.load_more()
                self.assertTrue(_wait(lambda: len(page._cards) == 6))
                self.assertFalse(page.more_btn.isVisibleTo(page))
                page.kind_buttons["maps"].click()
                self.assertTrue(_wait(lambda: page.items and page.items[0][
                    "slug"].startswith("maps-")))
            self.assertEqual(calls[-1][1], "maps")
            self.assertIn("maps", page.count_label.text())

    def test_a_search_disables_the_sort(self):
        seen = []

        def search(query, kind, sort, page_no=1, refresh=False):
            seen.append(query)
            return _page([_item("x")])

        with headless_window() as window:
            page = self._open(window, search)
            with mock.patch.object(catalog, "search", search):
                page.search.setText("castle")
                page._search_now()
                self.assertTrue(_wait(lambda: seen[-1] == "castle"))
            self.assertFalse(page.sort.isEnabled())

    def test_a_pasted_link_opens_the_project(self):
        with headless_window() as window:
            page = self._open(window, lambda *a, **k: _page([]))
            with mock.patch.object(page, "open_details") as details:
                page.search.setText("https://www.curseforge.com/"
                                    "minecraft-bedrock/maps/castle")
                page._search_now()
            self.assertEqual(details.call_args.args[0]["slug"], "castle")

    def test_details_install_the_file_and_mark_it_installed(self):
        with headless_window() as window:
            page = self._open(window, lambda *a, **k: _page([_item("cool")]))
            with mock.patch.object(catalog, "details",
                                   return_value=DETAIL), \
                    mock.patch.object(catalog, "install",
                                      return_value=["behavior pack: Cool"]
                                      ) as install, \
                    mock.patch.object(catalog, "installed_slugs",
                                      return_value={"cool"}), \
                    mock.patch("bol.prefix._mc_running", return_value=False):
                page.open_details(page.items[0])
                dialog = page._details
                self.assertTrue(_wait(lambda: dialog.detail is not None))
                buttons = [b for b in dialog.files_host.findChildren(
                    gui_content.QPushButton) if b.text() == "Install"]
                self.assertEqual(len(buttons), 1)  # readme is not content
                buttons[0].click()
                self.assertTrue(_wait(lambda: install.called and
                                      not page.busy))
            self.assertEqual(install.call_args.args[1]["name"],
                             "Cool.mcaddon")
            self.assertIn("Installed Cool", page.op_label.text())
            self.assertTrue(page._cards[0].badge.isVisibleTo(page._cards[0]))
            self.assertTrue(dialog.cf_button.isVisibleTo(dialog))
            # The description is the author's HTML: web links only (#379).
            self.assertFalse(dialog.text.openExternalLinks())
            self.assertFalse(dialog.text.openLinks())
            dialog.close()

    def test_a_failed_install_is_reported(self):
        with headless_window() as window:
            page = self._open(window, lambda *a, **k: _page([_item("cool")]))
            with mock.patch.object(catalog, "install",
                                   side_effect=catalog.CatalogError("gone")), \
                    mock.patch.object(gui_content.OreMessageBox, "warning") as warning:
                page.install(_item("cool"), DETAIL["files"][0])
                self.assertTrue(_wait(lambda: warning.called))
            self.assertFalse(page.busy)
            self.assertIn("gone", page.op_label.text())

    @staticmethod
    def _not_a_pack(folder):
        """A .mcpack that holds no pack: what a player gets who imports the
        wrong download."""
        import zipfile  # noqa: PLC0415
        from pathlib import Path  # noqa: PLC0415
        path = Path(folder) / "Notes.mcpack"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("readme.txt", "not a pack")
        return path

    def test_an_import_names_a_refused_file_once(self):
        # Most reasons start with the file's name, and the summary put it in
        # front of each again: "Notes.mcpack: Notes.mcpack holds no…".
        import tempfile  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as tmp, \
                headless_window() as window:
            notes = self._not_a_pack(tmp)
            page = self._open(window, lambda *a, **k: _page([]))
            with mock.patch.object(gui_content.OreMessageBox,
                                   "information") as told:
                page.import_files([str(notes)])
                self.assertTrue(_wait(lambda: told.called))
        summary = told.call_args[0][2]
        self.assertIn("\n• Notes.mcpack holds no Minecraft pack or world",
                      summary)
        self.assertEqual(summary.count("Notes.mcpack"), 1)

    def test_an_import_from_settings_names_a_refused_file_once(self):
        import tempfile  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as tmp, \
                headless_window() as window, \
                mock.patch.object(window, "info_box") as told:
            window.open_settings()  # Tools ▸ Import… is one of its tabs
            window._do_import([str(self._not_a_pack(tmp))])
            self.assertTrue(_wait(lambda: told.called))
        summary = told.call_args[0][1]
        self.assertIn("\n• Notes.mcpack holds no Minecraft pack or world",
                      summary)
        self.assertEqual(summary.count("Notes.mcpack"), 1)

    def test_a_reason_that_does_not_name_the_file_is_given_its_name(self):
        self.assertEqual(
            gui_content.import_problem("/tmp/Pack.MCPACK",
                                       OSError("No space left on device")),
            "Pack.MCPACK: No space left on device")
        # Said with the extension in lower case, as content.py says it.
        self.assertEqual(
            gui_content.import_problem("/tmp/Pack.MCPACK",
                                       ValueError("Pack.mcpack is damaged")),
            "Pack.mcpack is damaged")

    def test_library_lists_and_removes_after_asking(self):
        entries = [{"name": "My World", "kind": "World",
                    "sub": "minecraftWorlds", "path": "/x/com.mojang/"
                    "minecraftWorlds/w", "icon": "", "description": "",
                    "slug": None, "modified": 1},
                   {"name": "Cool", "kind": "Behaviour pack",
                    "sub": "behavior_packs", "path": "/x/com.mojang/"
                    "behavior_packs/c", "icon": "", "description": "",
                    "slug": "cool", "modified": 0}]
        with headless_window() as window:
            page = self._open(window, lambda *a, **k: _page([]))
            with mock.patch.object(catalog, "library",
                                   return_value=entries):
                page.tabs.setCurrentIndex(1)
                self.assertTrue(_wait(lambda: page.library_entries))
                self.assertEqual(page.tabs.tabText(1), "Library (2)")
                rows = page.findChildren(gui_content.LibraryRow)
                self.assertEqual(len(rows), 2)
                page.library_kind.setCurrentIndex(
                    page.library_kind.findData("minecraftWorlds"))
                rows = [r for r in page.findChildren(
                    gui_content.LibraryRow) if not r.isHidden()
                    and r.parent() is not None]
                with mock.patch.object(gui_content.OreMessageBox, "question",
                                       return_value=QMessageBox.Cancel), \
                        mock.patch.object(catalog, "remove") as remove:
                    page.remove(entries[0])
                remove.assert_not_called()
                with mock.patch.object(gui_content.OreMessageBox, "question",
                                       return_value=QMessageBox.Yes), \
                        mock.patch.object(catalog, "remove") as remove:
                    page.remove(entries[0])
                    self.assertTrue(_wait(lambda: remove.called))
                remove.assert_called_with(entries[0]["path"])


class FrenchContentPageTests(unittest.TestCase):
    """In French the page said "by Someone", "6 add-ons", "Library (2)",
    "World", "Behaviour pack", "Folder", "Remove" and its import summary
    "Imported:" with the game's English menu names."""

    ENGLISH = re.compile(
        r"\b(by|Installed|Install|Loading|Library|World|Behaviour pack|"
        r"Resource pack|Folder|Remove|add-ons?|maps?|texture packs?|"
        r"skin packs?|for|from MCPEDL|Nothing|No match|Imported|"
        r"Where to find|Problems|Minecraft is running|Play|Worlds|Edit|"
        r"Settings|Dressing Room)\b")

    @classmethod
    def setUpClass(cls):
        qt_app()

    def setUp(self):
        self.addCleanup(i18n.set_language, "en")
        patch = mock.patch.dict(os.environ, {"BOL_LANG": "fr"})
        patch.start()
        self.addCleanup(patch.stop)

    def _english(self, texts):
        return [t for t in texts if self.ENGLISH.search(t)]

    def test_discover_and_library_speak_the_players_language(self):
        items = [_item(f"pack-{i}", title=f"Pack {i}") for i in range(3)]
        entries = [{"name": "Mon monde", "kind": "World",
                    "sub": "minecraftWorlds", "path": "/x/com.mojang/"
                    "minecraftWorlds/w", "icon": "", "description": "",
                    "slug": None, "modified": 1},
                   {"name": "Cool", "kind": "Behaviour pack",
                    "sub": "behavior_packs", "path": "/x/com.mojang/"
                    "behavior_packs/c", "icon": "", "description": "",
                    "slug": "cool", "modified": 0}]
        with headless_window() as window, \
                mock.patch.object(catalog, "search",
                                  lambda *a, **k: _page(items)):
            window.open_content()
            page = window.content_page
            self.assertTrue(_wait(lambda: page.items))
            texts = shown_texts(page)
            self.assertEqual(self._english(texts), [])
            self.assertIn("par Someone", texts)
            self.assertTrue(page.count_label.text().startswith(
                "6 extensions"), page.count_label.text())
            with mock.patch.object(catalog, "library",
                                   return_value=entries):
                page.tabs.setCurrentIndex(1)
                self.assertTrue(_wait(lambda: page.library_entries))
                self.assertEqual(page.tabs.tabText(1), "Bibliothèque (2)")
                rows = page.findChildren(gui_content.LibraryRow)
                texts = [t for row in rows for t in shown_texts(row)]
                self.assertEqual(self._english(texts), [])
                self.assertIn("Pack de comportement", " ".join(texts))
                with mock.patch.object(gui_content.OreMessageBox, "question",
                                       return_value=QMessageBox.Cancel) as ask:
                    page.remove(entries[0])
                title, text = ask.call_args.args[1:3]
            self.assertEqual(title, "Retirer du jeu")
            self.assertTrue(text.startswith(
                "Retirer «\u00a0Mon monde\u00a0» (monde) du jeu\u00a0?"), text)

    def _details(self, window):
        page = window.content_page
        dialog = gui_content.ContentDetails(page, page.items[0])
        dialog.show()
        self.assertTrue(_wait(lambda: dialog.detail is not None))
        _wait(lambda: False, 0.05)
        return dialog

    def test_a_projects_page_speaks_the_players_language(self):
        """It said "by Someone", "FILES", "Install", "external link",
        "Open ↗", "DESCRIPTION", "✓ Installed — it is in the game's
        Add-Ons and worlds lists." and "Close"."""
        english = re.compile(
            r"\b(by|FILES|Install|Installed|Download|Open|"
            r"external link|Close|Add-ons|Not listed|game's)\b")
        with headless_window() as window, \
                mock.patch.object(catalog, "search",
                                  lambda *a, **k: _page([_item("cool")])), \
                mock.patch.object(catalog, "details", return_value=DETAIL), \
                mock.patch.object(catalog, "installed_slugs",
                                  return_value={"cool"}):
            window.open_content()
            self.assertTrue(_wait(lambda: window.content_page.items))
            dialog = self._details(window)
            texts = shown_texts(dialog)
            self.assertEqual([t for t in texts if english.search(t)], [])
            self.assertIn("par Someone", dialog.byline.text())
            self.assertIn("FICHIERS", texts)
            dialog.close()

    def test_a_projects_buttons_fit_their_words_in_every_language(self):
        """96 px whatever they said: "Herunterladen", "Nainstalovat" and
        "Télécharger" were cut."""
        cut = {}
        with headless_window() as window, \
                mock.patch.object(catalog, "search",
                                  lambda *a, **k: _page([_item("cool")])), \
                mock.patch.object(catalog, "details", return_value=DETAIL):
            window.open_content()
            self.assertTrue(_wait(lambda: window.content_page.items))
            for code, _name in i18n.LANGUAGES:
                i18n.set_language(code)
                dialog = self._details(window)
                for button in dialog.findChildren(gui_content.QPushButton):
                    if (button.isVisibleTo(dialog) and button.text() and
                            button.width() < button.sizeHint().width()):
                        cut.setdefault(code, []).append(button.text())
                dialog.close()
                dialog.deleteLater()
        self.assertEqual(cut, {})

    def test_an_import_summary_names_the_games_own_menus(self):
        i18n.set_language("fr")
        summary = gui_content.import_summary(
            ["behavior pack: Cool", "world: Castle"],
            ["broken.zip: not a Minecraft file"], running=True)
        self.assertEqual(self._english(summary.splitlines()[:-3]), [])
        self.assertIn("• Pack de comportement\u00a0: Cool", summary)
        self.assertIn("• Mondes\u00a0: Jouer ▸ Mondes.", summary)
        self.assertIn("Problèmes\u00a0:", summary)
        self.assertTrue(summary.endswith(
            "redémarrez-le pour voir le nouveau contenu."), summary)

    def test_a_count_takes_its_plural_and_groups_its_thousands(self):
        i18n.set_language("fr")
        self.assertEqual(gui_content._kind_count("maps", 1), "1 carte")
        self.assertRegex(gui_content._kind_count("maps", 1234),
                         r"^1\W234 cartes$")
        i18n.set_language("ru")
        self.assertEqual(gui_content._kind_count("maps", 3), "3 карты")
        self.assertEqual(gui_content._kind_count("maps", 5), "5 карт")


class LibraryRowTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_a_long_world_name_ends_in_an_ellipsis(self):
        """The name was a plain label as wide as the name: a long one made
        the row wider than the page and was cut at its edge, with no "…"."""
        name = " ".join(["The Long Survival World Of Everyone"] * 5)
        entry = {"name": name, "kind": "World", "sub": "minecraftWorlds",
                 "path": "/x/com.mojang/minecraftWorlds/w", "icon": "",
                 "description": "", "slug": None, "modified": 1}
        row = gui_content.LibraryRow(mock.Mock(), entry)
        self.addCleanup(row.deleteLater)
        self.assertLess(row.minimumSizeHint().width(), 700)
        row.resize(700, row.sizeHint().height())
        row.show()
        QCoreApplication.processEvents()
        label, = [w for w in row.findChildren(QLabel) if w.text() == name]
        self.assertTrue(label.shown_text().endswith("…"))
        self.assertLessEqual(label.geometry().right(), row.width())

    def test_a_long_detail_line_ends_in_an_ellipsis(self):
        """The line under the name, a pack's kind, where it came from and
        the first line of its description, was cut at the row's edge with
        no "…" once it was wider than the row."""
        description = ("A huge medieval kingdom with castles, villages, "
                       "dungeons and a story to follow across six chapters")
        entry = {"name": "Kingdom", "kind": "World template",
                 "sub": "world_templates", "slug": "kingdom",
                 "path": "/x/com.mojang/world_templates/k", "icon": "",
                 "description": description, "modified": 1}
        row = gui_content.LibraryRow(mock.Mock(), entry)
        self.addCleanup(row.deleteLater)
        row.resize(560, row.sizeHint().height())
        row.show()
        QCoreApplication.processEvents()
        label, = [w for w in row.findChildren(QLabel)
                  if w.text().startswith("World template")]
        self.assertIn(description[:60], label.text())
        # What is drawn: the whole text, for a plain label.
        shown = getattr(label, "shown_text", label.text)()
        self.assertLessEqual(label.fontMetrics().horizontalAdvance(shown),
                             label.contentsRect().width())
        self.assertTrue(shown.endswith("…"))
        self.assertEqual(label.toolTip(), label.text())
        self.assertLessEqual(label.geometry().right(), row.width())


class FeaturedShelfTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_the_shelf_shows_a_kind_and_opens_a_project(self):
        shelves = {"addons": [_item(f"a{i}") for i in range(6)],
                   "maps": [_item("m1", kind="maps")], "textures": []}
        with headless_window() as window:
            shelf = window.featured
            shelf.resize(1100, 260)
            shelf._loaded(shelves)
            self.assertTrue(shelf._cards)
            self.assertTrue(all(c.item["slug"].startswith("a")
                                for c in shelf._cards))
            shelf.show_kind("maps")
            self.assertEqual([c.item["slug"] for c in shelf._cards], ["m1"])
            with mock.patch.object(window, "open_content") as open_content:
                shelf.open_details(shelf._cards[0].item)
            # The shelf now lands on the Add-ons & Maps page and opens the
            # item's details dialog there rather than passing a slug.
            open_content.assert_called_once_with()

    def test_an_unreachable_mcpedl_is_said_in_their_language(self):
        self.addCleanup(i18n.set_language, "en")
        with mock.patch.dict(os.environ, {"BOL_LANG": "fr"}), \
                headless_window(home_featured=True) as window:
            window.featured._failed("offline")
            self.assertEqual(window.featured.note.text(),
                             "MCPEDL est injoignable pour le moment.")

    def test_turning_the_shelf_off_hides_it(self):
        with headless_window(home_featured=False) as window:
            self.assertTrue(window.featured.isHidden())

    def test_the_shelf_is_off_until_turned_on(self):
        # The Play page is the key art and PLAY, as in the official
        # launcher; the art grows into the room the shelf would take.
        with headless_window() as window:
            self.assertTrue(window.featured.isHidden())
            self.assertGreater(window.hero_stage.maximumHeight(), 352)
        with headless_window(home_featured=True) as window:
            self.assertFalse(window.featured.isHidden())
            self.assertEqual(window.hero_stage.maximumHeight(), 352)

    def test_hide_turns_the_shelf_off_and_the_setting_with_it(self):
        with headless_window(home_featured=True) as window:
            saved = {}
            with mock.patch.object(
                    window, "_save_setting",
                    lambda key, value: (saved.__setitem__(key, value),
                                        window.settings.__setitem__(key, value))):
                window.hide_home_featured()
            self.assertEqual(saved, {"home_featured": False})
            self.assertTrue(window.featured.isHidden())
            self.assertGreater(window.hero_stage.maximumHeight(), 352)


class HelperTests(unittest.TestCase):

    def test_long_titles_are_cut_to_two_lines(self):
        long = "Part II - OP Tool Smith + Mod " * 4
        cut = gui_content._two_lines(long, 220)
        self.assertTrue(cut.endswith("…"))
        self.assertLess(len(cut), len(long))
        self.assertEqual(gui_content._two_lines("Short", 220), "Short")

    def test_counts_read_short(self):
        self.assertEqual(gui_content._count(17_303_422), "17.3M")
        self.assertEqual(gui_content._count(4_000), "4k")
        self.assertEqual(gui_content._count(999), "999")
        self.assertEqual(gui_content._count(None), "")
