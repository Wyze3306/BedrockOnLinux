"""The Shortcuts page and its editor (#392): what the cards say, what the
buttons do, and how a shortcut that opens the launcher starts its game. No
game, no menu file outside a temporary folder, no second launcher."""
# SPDX-License-Identifier: MIT

import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QLabel

from bol import gui, gui_shortcuts, i18n, shortcuts
from tests.guiharness import headless_window, qt_app, shown_texts
from tests.test_shortcuts import _Isolated


def _pump(times=20):
    for _ in range(times):
        QCoreApplication.processEvents()
        time.sleep(0.002)


class _Page(_Isolated):

    def setUp(self):
        super().setUp()
        qt_app()
        patcher = mock.patch.object(gui_shortcuts, "list_profiles",
                                    return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        root = mock.patch.object(shortcuts, "root",
                                 return_value=self.base / "shortcuts")
        root.start()
        self.addCleanup(root.stop)
        self.window_cm = headless_window()
        self.window = self.window_cm.__enter__()
        self.addCleanup(self.window_cm.__exit__, None, None, None)
        self.window.resize(1120, 760)

    def page(self):
        self.window.open_shortcuts()
        _pump()
        return self.window.shortcuts_page


class PageTests(_Page):

    def test_rail_opens_the_page(self):
        self.assertIn("shortcuts", self.window.rail_buttons)
        self.window.rail_buttons["shortcuts"].click()
        _pump()
        self.assertIs(self.window.stack.currentWidget(),
                      self.window.shortcuts_page)
        self.assertEqual(self.window.page_title.text(), "Shortcuts")
        self.assertEqual(self.window._page_key(), "shortcuts")

    def test_empty_page_offers_one_and_the_installed_builds(self):
        page = self.page()
        self.assertEqual(page.cards, [])
        self.assertTrue(page.empty.isVisibleTo(page))
        offered = [(row.edition_id, row.version) for row in page.suggestions]
        self.assertEqual(offered, [
            ("release", "latest"), ("release", "1.26.65.1"),
            ("release", "1.21.120.4"), ("preview", "latest"),
            ("preview", "1.26.70.26")])

    def test_java_edition_is_offered_once_there_is_a_launcher(self):
        page = self.page()
        with mock.patch("bol.javaedition.installed", return_value=True):
            page.refresh()
        row = next(r for r in page.suggestions if r.edition_id == "java")
        self.assertEqual(row.version, shortcuts.LATEST)
        said = " ".join(shown_texts(row))
        self.assertIn("Minecraft Java Edition", said)
        self.assertIn("Mojang's official launcher", said)

    def test_cards_say_what_they_start(self):
        self.make(version="1.21.120.4", desktop=True)
        self.make(edition="preview", start="direct", editor=True)
        self.make(edition="education")
        page = self.page()
        first, second, third = page.cards
        self.assertEqual(first.name.text(), "Minecraft Bedrock (1.21.120.4)")
        self.assertIn("Minecraft Bedrock 1.21.120.4", first.summary.text())
        self.assertIn("App menu · Desktop", first.where.text())
        self.assertIn("(1.26.70.26)", second.summary.text())
        self.assertEqual([b.text() for b in second.badges],
                         ["Game only", "Bedrock Editor"])
        self.assertEqual(third.badges[0].text(), "Not installed")
        self.assertTrue(third.play.isEnabled())
        # Covered builds are no longer offered.
        offered = [(row.edition_id, row.version) for row in page.suggestions]
        self.assertNotIn(("release", "1.21.120.4"), offered)
        self.assertNotIn(("preview", "latest"), offered)

    def test_add_makes_a_shortcut_in_one_click(self):
        page = self.page()
        row = next(r for r in page.suggestions if r.version == "1.21.120.4")
        row.add.click()
        _pump()
        item, = shortcuts.load()
        self.assertEqual((item["edition"], item["version"]),
                         ("release", "1.21.120.4"))
        self.assertTrue(shortcuts.menu_file(item).exists())
        self.assertEqual(len(page.cards), 1)

    def test_remove_asks_first(self):
        item = self.make()
        page = self.page()
        with mock.patch.object(self.window, "question_box",
                               return_value=False):
            page.remove(item)
        self.assertEqual(len(shortcuts.load()), 1)
        with mock.patch.object(self.window, "question_box",
                               return_value=True):
            page.remove(item)
        self.assertEqual(shortcuts.load(), [])
        self.assertFalse(shortcuts.menu_file(item).exists())

    def test_play_here_or_through_the_menu_command(self):
        here = self.make()
        direct = self.make(start="direct")
        page = self.page()
        with mock.patch.object(gui_shortcuts, "start_in_window") as started, \
                mock.patch.object(gui_shortcuts.subprocess, "Popen") as spawn, \
                mock.patch.object(gui_shortcuts, "current_profile_info",
                                  return_value={"slug": None}):
            page.play(here)
            started.assert_called_once_with(self.window, here["id"])
            page.play(direct)
        self.assertEqual(spawn.call_args.args[0],
                         self.argv + ["shortcuts", "run", direct["id"]])

    def test_play_does_not_go_through_what_nix_wraps_around_it_again(self):
        """A second steam-run ended the game with this window."""
        direct = self.make(start="direct")
        page = self.page()
        with mock.patch.dict(os.environ, {"BOL_LAUNCHER": "/nix/wrapped"}), \
                mock.patch.object(gui_shortcuts.subprocess, "Popen") as spawn:
            shortcuts.launcher_argv.reset_mock()
            page.play(direct)
        environ, = shortcuts.launcher_argv.call_args.args
        self.assertNotIn("BOL_LAUNCHER", environ)
        self.assertIn("PATH", environ)
        # What it starts still writes the wrapper in menu entries.
        self.assertNotIn("env", spawn.call_args.kwargs)

    def test_show_file_names_the_folder_when_nothing_opens_one(self):
        item = self.make()
        page = self.page()
        menu = shortcuts.menu_file(item)
        with tempfile.TemporaryDirectory() as empty, \
                mock.patch.dict(os.environ, {"PATH": empty}), \
                mock.patch.object(QDesktopServices, "openUrl",
                                  return_value=False):
            page.show_file(menu)
        said = self.window._unopened_bar.findChild(QLabel).text()
        self.assertIn(str(menu.parent), said)
        self.assertIn("Nothing on this computer opens folders", said)

    def test_copy_command(self):
        item = self.make()
        page = self.page()
        with mock.patch.object(self.window, "info_box"):
            page.copy_command(item)
        from PySide6.QtGui import QGuiApplication
        self.assertEqual(QGuiApplication.clipboard().text(),
                         "'/opt/My Games/BedrockOnLinux.AppImage' shortcuts "
                         f"run {item['id']}")


    def test_a_launcher_path_with_a_line_break_is_not_copied(self):
        """shlex quoted the line break with the rest: Steam's Target and
        Launch Options hold one line, and the pasted command was cut."""
        item = self.make()
        page = self.page()
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText("before")
        with mock.patch.object(shortcuts, "launcher_argv",
                               return_value=["/opt/My\nGames/BOL.AppImage"]), \
                mock.patch.object(self.window, "info_box") as told, \
                mock.patch.object(self.window, "error_box") as refused:
            page.copy_command(item)
        told.assert_not_called()
        self.assertEqual(refused.call_args.args[1],
                         "The launcher is in a folder whose name has a line "
                         "break in it, and Steam's fields hold one line: "
                         "move it to a folder without one, then copy the "
                         "command again. It is in: "
                         "/opt/My\\nGames/BOL.AppImage")
        self.assertEqual(QGuiApplication.clipboard().text(), "before")


class FrenchPageTests(_Page):
    """The page, its ⋯ menu and its boxes in the player's language."""

    ENGLISH = re.compile(
        r"\b(?:Your shortcuts|No shortcut yet|A shortcut starts|"
        r"Installed, no shortcut|Add shortcut|Tracks newest|Pinned to|"
        r"\(Latest\)|Not installed|Game only|Hidden window|Installs the|"
        r"Profile:|Default|In:|Opens the launcher|Starts the game|"
        r"newest installed|Play|Edit|New shortcut|Copy the command|"
        r"Show it|Remove)(?![a-z])", re.IGNORECASE)

    def setUp(self):
        lang = mock.patch.dict(os.environ, {"BOL_LANG": "fr"})
        lang.start()
        self.addCleanup(lang.stop)
        self.addCleanup(i18n.set_language, "en")
        super().setUp()

    def test_the_page_speaks_the_players_language(self):
        """In French the page said "YOUR SHORTCUTS", "No shortcut yet",
        "INSTALLED, NO SHORTCUT YET", "Minecraft Bedrock (Latest)", "Tracks
        newest installed build", "+ Add shortcut", and its cards "Game
        only", "Profile: Default", "In: App menu · Desktop", "Play",
        "Edit", "Copy the command for Steam", "Remove…"."""
        page = self.page()
        empty = shown_texts(page)
        self.assertIn("Aucun raccourci pour l'instant", empty)
        self.assertIn("Nouveau raccourci", empty)
        self.assertIn("Minecraft Bedrock (dernière version)", empty)
        self.assertIn("Minecraft Bedrock · Suit la version installée la "
                      "plus récente", empty)
        self.assertIn("+ Ajouter un raccourci", empty)
        self.make(version="1.21.120.4", desktop=True)
        self.make(edition="preview", start="direct", hidden=True,
                  update=True)
        self.make(edition="education")
        page.refresh()
        cards = shown_texts(page)
        self.assertEqual([t for t in empty + cards if self.ENGLISH.search(t)],
                         [])
        self.assertIn("VOS RACCOURCIS", cards)
        self.assertIn("INSTALLÉS, SANS RACCOURCI", cards)
        first, second, third = page.cards
        self.assertEqual(first.summary.text(),
                         "Minecraft Bedrock 1.21.120.4  ·  Profil\u00a0: "
                         "Par défaut")
        self.assertEqual(first.where.text(),
                         "Dans\u00a0: Menu d'applications · Bureau  ·  Ouvre "
                         "le lanceur")
        self.assertEqual([first.play.text(), first.edit.text()],
                         ["Jouer", "Modifier"])
        self.assertEqual([entry[0] for entry in first.menu_actions()],
                         ["Copier la commande pour Steam",
                          "Le montrer dans le dossier du bureau", "Retirer…"])
        self.assertTrue(second.summary.text().startswith(
            "Minecraft Preview, la plus récente installée (1.26.70.26)"))
        self.assertEqual([b.text() for b in second.badges],
                         ["Jeu seul", "Fenêtre masquée",
                          "Installe d'abord la plus récente"])
        self.assertEqual(second.where.text(),
                         "Dans\u00a0: Menu d'applications  ·  Lance le jeu "
                         "sans la fenêtre du lanceur")
        self.assertEqual(third.badges[0].text(), "Non installé")
        self.assertEqual(third.play.toolTip(),
                         "Minecraft Education n'est pas installé. Le lanceur "
                         "propose de l'installer.")

    def test_a_suggested_shortcut_is_named_in_the_players_language(self):
        page = self.page()
        row = next(r for r in page.suggestions
                   if (r.edition_id, r.version) == ("preview", "latest"))
        row.add.click()
        _pump()
        item, = shortcuts.load()
        self.assertEqual(item["name"], "Minecraft Preview (dernière version)")

    def test_its_boxes_speak_the_players_language(self):
        item = self.make(name="Serveur")
        page = self.page()
        with mock.patch.object(self.window, "question_box",
                               return_value=False) as asked:
            page.remove(item)
        self.assertEqual(asked.call_args.args, (
            "Retirer le raccourci",
            "Retirer «\u00a0Serveur\u00a0» du menu d'applications et du "
            "bureau\u00a0? Le jeu, ses mondes et ses paramètres restent."))
        with mock.patch.object(self.window, "info_box") as told:
            page.copy_command(item)
        title, text = told.call_args.args
        self.assertEqual(title, "Commande pour Steam")
        self.assertTrue(text.startswith(
            "Copié\u00a0:\n\n'/opt/My Games/BedrockOnLinux.AppImage' "
            "shortcuts run "), text)
        self.assertIn("Dans Steam, «\u00a0Ajouter un jeu non-Steam\u00a0»", text)
        with mock.patch.object(self.window, "error_box") as refused:
            gui_shortcuts.start_in_window(self.window, "nothing1")
        self.assertEqual(refused.call_args.args[0], "Raccourci")

    def test_starting_one_speaks_the_players_language(self):
        """"Starting 'Serveur'…", "Install it?", "'Serveur' could not
        start: the list of Minecraft versions did not load"."""
        item = self.make(name="Serveur", version="1.20.0.1")
        self.window.ui_state["versions"] = []
        with mock.patch.object(self.window, "select_build"), \
                mock.patch.object(self.window, "set_status") as status, \
                mock.patch.object(self.window, "error_box") as told:
            starter = gui_shortcuts.start_in_window(self.window, item["id"])
            starter.timer.stop()
            starter.waited = gui_shortcuts.START_TIMEOUT_MS
            starter._wait_more()
        self.assertEqual(status.call_args_list[0].args[0],
                         "Lancement de «\u00a0Serveur\u00a0»…")
        self.assertEqual(told.call_args.args, (
            "Raccourci",
            "«\u00a0Serveur\u00a0» n'a pas pu démarrer\u00a0: la liste des "
            "versions de Minecraft ne s'est pas chargée. Vérifiez la "
            "connexion, puis appuyez sur JOUER."))
        self.window.ui_state["versions"] = [
            {"tag": tag, "edition": {"id": "release"},
             "installed": installed, "beta": False}
            for tag, installed in (("1.26.65.1", True), ("1.20.0.1", False))]
        with mock.patch.object(self.window, "question_box",
                               return_value=False) as asked, \
                mock.patch.object(self.window, "set_status"):
            gui_shortcuts.start_in_window(self.window, item["id"])
            _pump(5)
        self.assertEqual(asked.call_args.args, (
            "L'installer\u00a0?",
            "Minecraft Bedrock 1.20.0.1, que lance le raccourci "
            "«\u00a0Serveur\u00a0», n'est plus installé.\n\nLe télécharger et "
            "l'installer maintenant\u00a0?"))


class DialogTests(_Page):

    def tearDown(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, gui_shortcuts.ShortcutDialog):
                widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_new_shortcut_follows_the_choices(self):
        dialog = gui_shortcuts.ShortcutDialog(self.window)
        self.assertEqual(dialog.name.text(), "Minecraft Bedrock (Latest)")
        dialog.version.setCurrentIndex(dialog.version.findData("1.21.120.4"))
        self.assertEqual(dialog.name.text(), "Minecraft Bedrock (1.21.120.4)")
        self.assertFalse(dialog.update_first.isEnabled())
        dialog.game_only.picked.emit()
        dialog.env.setText("MANGOHUD=1")
        dialog.desktop.switch.setChecked(True)
        dialog.accept_changes()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        item, = shortcuts.load()
        self.assertEqual(
            {k: item[k] for k in ("edition", "version", "start", "env",
                                  "menu", "desktop")},
            {"edition": "release", "version": "1.21.120.4",
             "start": "direct", "env": "MANGOHUD=1", "menu": True,
             "desktop": True})
        self.assertTrue(Path(item["desktop_file"]).exists())

    def test_a_name_typed_by_hand_stays(self):
        dialog = gui_shortcuts.ShortcutDialog(self.window)
        dialog.name.setText("Server build")
        dialog.name.textEdited.emit("Server build")
        dialog.game.setCurrentIndex(dialog.game.findData("preview"))
        self.assertEqual(dialog.name.text(), "Server build")

    def test_other_titles_lose_what_is_bedrock_only(self):
        dialog = gui_shortcuts.ShortcutDialog(self.window)
        dialog.editor.switch.setChecked(True)
        dialog.game.setCurrentIndex(dialog.game.findData("dungeons"))
        self.assertFalse(dialog.editor.isEnabled())
        self.assertFalse(dialog.editor.isChecked())
        self.assertFalse(dialog.version.isEnabled())
        self.assertEqual(dialog.version.currentText(),
                         "From the Microsoft Store")
        self.assertIn("(not installed)", dialog.game.currentText())

    def test_errors_stay_in_the_dialog(self):
        dialog = gui_shortcuts.ShortcutDialog(self.window)
        dialog.menu.switch.setChecked(False)
        dialog.accept_changes()
        self.assertNotEqual(dialog.result(), QDialog.Accepted)
        self.assertIn("app menu", dialog.error.text())
        self.assertEqual(shortcuts.load(), [])

    def test_edit_keeps_a_build_that_is_gone(self):
        item = self.make(version="1.20.0.1")
        dialog = gui_shortcuts.ShortcutDialog(self.window, item=item)
        self.assertEqual(dialog.version.currentData(), "1.20.0.1")
        self.assertIn("not installed", dialog.version.currentText())
        dialog.name.setText("Old build")
        dialog.accept_changes()
        self.assertEqual(shortcuts.get(item["id"])["name"], "Old build")

    def test_flatpak_has_no_desktop(self):
        with mock.patch.object(shortcuts, "in_flatpak", return_value=True):
            dialog = gui_shortcuts.ShortcutDialog(self.window)
        self.assertFalse(dialog.desktop.isEnabled())
        self.assertFalse(dialog.desktop.isChecked())


class FrenchDialogTests(DialogTests):
    """The new shortcut dialog in the player's language."""

    ENGLISH = re.compile(
        r"\b(?:New shortcut|Edit shortcut|App menu|Desktop|Change icon|"
        r"Name|Game|Profile|Default|When you open|WHEN YOU OPEN|"
        r"Open the launcher|It starts the game|Start the game only|"
        r"No launcher window|Open Bedrock Editor|Keep the game window|"
        r"The game runs|Install the newest|Before starting|"
        r"Write the version|So that|Environment variables|e\.g\.|"
        r"Set for this|Put it in|PUT IT IN|Cancel|Create shortcut|Save|"
        r"not installed|none yet|Newest installed|From the Microsoft|"
        r"Latest)(?![a-z])")

    def setUp(self):
        lang = mock.patch.dict(os.environ, {"BOL_LANG": "fr"})
        lang.start()
        self.addCleanup(lang.stop)
        self.addCleanup(i18n.set_language, "en")
        super().setUp()

    # DialogTests' own tests read the English words.
    test_new_shortcut_follows_the_choices = None
    test_other_titles_lose_what_is_bedrock_only = None
    test_edit_keeps_a_build_that_is_gone = None

    def test_the_dialog_speaks_the_players_language(self):
        """In French the dialog said "New shortcut", "Name", "Game", "WHEN
        YOU OPEN IT", "Open the launcher", "Keep the game window hidden (for
        tools)", "Newest installed (1.26.65.1)", "Default", "Minecraft
        Dungeons (not installed)", "Create shortcut"."""
        dialog = gui_shortcuts.ShortcutDialog(self.window)
        texts = shown_texts(dialog)
        self.assertEqual([t for t in texts if self.ENGLISH.search(t)], [])
        self.assertIn("Nouveau raccourci", texts)
        self.assertIn("QUAND VOUS L'OUVREZ", texts)
        self.assertIn("■ Ouvrir le lanceur", texts)
        self.assertIn("Garder la fenêtre du jeu masquée (pour les outils)",
                      texts)
        self.assertEqual(dialog.hidden.toolTip(),
                         "Le jeu tourne avec sa fenêtre hors de l'écran, "
                         "pour un outil qui le pilote\u00a0; affichez-la depuis "
                         "Profils ▸ En cours.")
        self.assertEqual(dialog.name.text(),
                         "Minecraft Bedrock (dernière version)")
        self.assertEqual(dialog.version.itemText(0),
                         "La plus récente installée (1.26.65.1)")
        self.assertEqual(dialog.profile.itemText(0), "Par défaut")
        self.assertEqual(dialog.save.text(), "Créer le raccourci")
        dungeons = dialog.game.findData("dungeons")
        self.assertEqual(dialog.game.itemText(dungeons),
                         "Minecraft Dungeons  (non installé)")
        dialog.game.setCurrentIndex(dungeons)
        self.assertEqual(dialog.version.currentText(),
                         "Depuis le Microsoft Store")
        dialog.game.setCurrentIndex(dialog.game.findData("preview"))
        self.assertEqual(dialog.name.text(),
                         "Minecraft Preview (dernière version)")

    def test_editing_one_speaks_the_players_language(self):
        """A shortcut named before, in English, still follows its build."""
        item = self.make(version="1.20.0.1")
        dialog = gui_shortcuts.ShortcutDialog(self.window, item=item)
        self.assertIn("Modifier le raccourci", shown_texts(dialog))
        self.assertEqual(dialog.save.text(), "Enregistrer")
        self.assertEqual(dialog.version.currentText(),
                         "1.20.0.1  (non installé)")
        named = self.make(edition="preview")
        self.assertEqual(named["name"], "Minecraft Preview (Latest)")
        dialog = gui_shortcuts.ShortcutDialog(self.window, item=named)
        dialog.version.setCurrentIndex(
            dialog.version.findData("1.26.70.26"))
        self.assertEqual(dialog.name.text(), "Minecraft Preview (1.26.70.26)")

    def test_its_icon_menu_and_picker_speak_the_players_language(self):
        dialog = gui_shortcuts.ShortcutDialog(self.window)
        shown = []

        class Menu(gui_shortcuts.QMenu):
            def exec(self, *_args):
                shown.append([action.text() for action in self.actions()])
        with mock.patch.object(gui_shortcuts, "QMenu", Menu):
            dialog._icon_menu()
        self.assertEqual(shown, [["L'image du jeu", "L'icône du lanceur",
                                  "Une image à vous…"]])
        with mock.patch.object(gui_shortcuts.QFileDialog, "getOpenFileName",
                               return_value=("", "")) as picker:
            dialog._pick_icon(shortcuts.ICON_CUSTOM)
        _parent, title, _folder, kinds = picker.call_args.args
        self.assertEqual(title, "Choisir une image")
        self.assertTrue(kinds.startswith("Images (*.png"), kinds)


class StartTests(_Page):

    def versions(self, *entries):
        self.window.ui_state["versions"] = [
            {"tag": tag, "edition": {"id": edition}, "installed": installed,
             "beta": edition == "preview"}
            for edition, tag, installed in entries]

    def start(self, item, **settings):
        played = []

        def do_play(**options):
            played.append((dict(os.environ), options))
        with mock.patch.object(self.window, "select_build",
                               return_value=True) as select, \
                mock.patch.object(self.window, "do_play",
                                  side_effect=do_play), \
                mock.patch("bol.util.load_settings",
                           return_value=dict(settings)):
            starter = gui_shortcuts.start_in_window(self.window, item["id"])
            _pump(5)
        return starter, select, played

    def test_pending_shortcut_is_started_once(self):
        environ = {shortcuts.START_ENV: "abcd1234"}
        with mock.patch.object(gui_shortcuts.QTimer, "singleShot") as later:
            self.assertTrue(gui_shortcuts.start_pending(self.window, environ))
            self.assertFalse(gui_shortcuts.start_pending(self.window,
                                                         environ))
        self.assertEqual(later.call_count, 1)
        self.assertEqual(environ, {})

    def test_pinned_build_is_picked_and_played_with_its_options(self):
        item = self.make(version="1.21.120.4", editor=True, hidden=True,
                         env="MANGOHUD=1")
        self.versions(("release", "1.26.70.1", False),
                      ("release", "1.26.65.1", True),
                      ("release", "1.21.120.4", True))
        os.environ.pop("MANGOHUD", None)
        starter, select, played = self.start(item)
        select.assert_called_once_with("1.21.120.4", False, "release")
        (env, options), = played
        self.assertEqual(options, {"editor": True, "hidden": True})
        self.assertEqual(env["MANGOHUD"], "1")
        # Not started (do_play was a stand-in): the variables are gone again.
        self.assertNotIn("MANGOHUD", os.environ)

    def test_latest_is_the_newest_installed_unless_updating(self):
        item = self.make()
        self.versions(("release", "1.26.70.1", False),
                      ("release", "1.26.65.1", True))
        _s, select, _p = self.start(item)
        select.assert_called_once_with("1.26.65.1", False, "release")
        _s, select, _p = self.start(item, auto_update_game=True)
        select.assert_called_once_with("1.26.70.1", False, "release")

    def test_a_missing_build_is_only_downloaded_when_asked(self):
        item = self.make(version="1.20.0.1")
        self.versions(("release", "1.26.65.1", True),
                      ("release", "1.20.0.1", False))
        with mock.patch.object(self.window, "question_box",
                               return_value=False) as asked:
            _s, select, played = self.start(item)
        asked.assert_called_once()
        select.assert_not_called()
        self.assertEqual(played, [])
        with mock.patch.object(self.window, "question_box",
                               return_value=True):
            _s, select, played = self.start(item)
        select.assert_called_once_with("1.20.0.1", False, "release")

    def test_a_list_that_never_loads_does_not_end_in_ready_to_play(self):
        """Offline the list never loads: the shortcut says it could not
        start, and the line under PLAY said "Ready to play." after it."""
        item = self.make()
        self.window.ui_state["versions"] = []
        with mock.patch.object(self.window, "select_build"), \
                mock.patch.object(self.window, "error_box") as told:
            starter = gui_shortcuts.start_in_window(self.window, item["id"])
            starter.timer.stop()
            starter.waited = gui_shortcuts.START_TIMEOUT_MS
            starter._wait_more()
        told.assert_called_once()
        self.assertEqual(self.window.status_label.text(), "")

    def test_java_edition_starts_with_no_list_of_versions(self):
        """Nothing to wait for: PLAY fetches Mojang's launcher (#460)."""
        item = self.make(edition="java", env="FOO=1")
        self.window.ui_state["versions"] = []
        started = []
        with mock.patch("bol.javaedition.problem", return_value=None), \
                mock.patch.object(self.window, "_start_worker",
                                  side_effect=lambda key, worker, *_a:
                                  started.append((key, worker, os.environ.get(
                                      "FOO"))) or True), \
                mock.patch.dict(os.environ, {}):
            starter = gui_shortcuts.start_in_window(self.window, item["id"])
        self.assertFalse(starter.timer.isActive())
        (key, worker, foo), = started
        self.assertEqual((key, foo), ("play", "1"))
        self.assertIsInstance(worker, gui.JavaWorker)
        self.assertEqual(self.window._checked_edition_id(), "java")

    def test_the_editor_offers_java_edition_what_applies_to_it(self):
        dialog = gui_shortcuts.ShortcutDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        index = dialog.game.findData("java")
        self.assertEqual(dialog.game.itemText(index),
                         "Minecraft Java Edition")
        dialog.game.setCurrentIndex(index)
        self.assertEqual(
            [dialog.version.itemText(i)
             for i in range(dialog.version.count())],
            ["Picked in Mojang's launcher"])
        for switch in (dialog.editor, dialog.hidden, dialog.update_first):
            self.assertFalse(switch.isEnabled())
        dialog.game.setCurrentIndex(dialog.game.findData("release"))
        self.assertTrue(dialog.hidden.isEnabled())

    def test_waits_for_the_list_of_versions(self):
        item = self.make()
        self.window.ui_state["versions"] = []
        with mock.patch.object(self.window, "select_build") as select:
            starter = gui_shortcuts.start_in_window(self.window, item["id"])
            self.assertTrue(starter.timer.isActive())
            select.assert_not_called()
            starter.timer.stop()


if __name__ == "__main__":
    unittest.main()
