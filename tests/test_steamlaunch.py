"""PLAY hands a game the player owns on Steam to Steam (#467)."""
# SPDX-License-Identifier: MIT

import contextlib
import io
import subprocess
import sys
import unittest
from unittest import mock

from bol import cli, shortcuts, steamlaunch, xodus
from bol.log import BolError

OUTSIDE = {"PATH": "/usr/bin"}
INSIDE = {"PATH": "/usr/bin", "FLATPAK_ID": "io.github.wyze3306.BedrockOnLinux"}


def which(name):
    return f"/usr/bin/{name}"


class AppIdTests(unittest.TestCase):
    def test_the_three_games_steam_sells(self):
        self.assertEqual(steamlaunch.app_id("dungeons"), 1672970)
        self.assertEqual(steamlaunch.app_id("dungeons2"), 1912410)
        self.assertEqual(steamlaunch.app_id("Legends"), 1928870)

    def test_minecraft_itself_is_not_on_steam(self):
        for edition in ("release", "preview", "education", "uwp", "", None):
            self.assertIsNone(steamlaunch.app_id(edition), edition)
        with self.assertRaises(ValueError):
            steamlaunch.link("release")

    def test_the_link_names_the_app_id(self):
        self.assertEqual(steamlaunch.link("dungeons2"),
                         "steam://rungameid/1912410")


class SettingTests(unittest.TestCase):
    def test_off_unless_turned_on_for_that_game(self):
        settings = {}
        self.assertFalse(steamlaunch.enabled(settings, "dungeons"))
        steamlaunch.set_enabled(settings, "dungeons", True)
        self.assertEqual(settings, {"steam_launch": {"dungeons": True}})
        self.assertTrue(steamlaunch.enabled(settings, "dungeons"))
        self.assertFalse(steamlaunch.enabled(settings, "legends"))
        steamlaunch.set_enabled(settings, "dungeons", False)
        self.assertEqual(settings, {"steam_launch": {}})
        self.assertFalse(steamlaunch.enabled(settings, "dungeons"))

    def test_a_hand_edited_setting_does_not_turn_it_on(self):
        for value in ("yes", 1, ["dungeons"], {"dungeons": "true"}, None):
            with self.subTest(value=value):
                self.assertFalse(steamlaunch.enabled(
                    {"steam_launch": value}, "dungeons"))
        self.assertFalse(steamlaunch.enabled(
            {"steam_launch": {"release": True}}, "release"))
        self.assertFalse(steamlaunch.enabled(None, "dungeons"))

    def test_a_game_steam_does_not_sell_cannot_be_turned_on(self):
        with self.assertRaises(ValueError):
            steamlaunch.set_enabled({}, "release", True)


class HandlerTests(unittest.TestCase):
    def answer(self, stdout, code=0):
        return mock.Mock(return_value=subprocess.CompletedProcess(
            [], code, stdout=stdout, stderr=""))

    def test_the_desktop_entry_that_opens_steam_links(self):
        run = self.answer("steam.desktop\n")
        self.assertEqual(steamlaunch.steam_handler(run, which),
                         "steam.desktop")
        self.assertEqual(run.call_args.args[0],
                         ["/usr/bin/xdg-mime", "query", "default",
                          "x-scheme-handler/steam"])

    def test_nothing_opens_them(self):
        self.assertEqual(steamlaunch.steam_handler(self.answer(""), which),
                         "")

    def test_unknown_without_xdg_mime_or_when_it_fails(self):
        self.assertIsNone(steamlaunch.steam_handler(
            self.answer("steam.desktop"), lambda _name: None))
        self.assertIsNone(steamlaunch.steam_handler(
            self.answer("", code=5), which))
        self.assertIsNone(steamlaunch.steam_handler(
            mock.Mock(side_effect=OSError("gone")), which))


class OpenGameTests(unittest.TestCase):
    def open(self, environ, handler="steam.desktop", which=which,
             popen=None):
        popen = popen or mock.Mock()
        uri = steamlaunch.open_game("dungeons", environ=environ,
                                    handler=lambda: handler, which=which,
                                    popen=popen)
        return uri, popen

    def test_the_link_goes_to_xdg_open_in_a_session_of_its_own(self):
        uri, popen = self.open(OUTSIDE)
        self.assertEqual(uri, "steam://rungameid/1672970")
        argv = popen.call_args.args[0]
        self.assertEqual(argv, ["/usr/bin/xdg-open", uri])
        self.assertTrue(popen.call_args.kwargs["start_new_session"])

    def test_no_steam_is_said_and_nothing_is_opened(self):
        popen = mock.Mock()
        with self.assertRaises(steamlaunch.SteamMissing) as caught:
            self.open(OUTSIDE, handler="", popen=popen,
                      which=lambda name: None if name == "steam"
                      else f"/usr/bin/{name}")
        popen.assert_not_called()
        self.assertIn("Steam is not installed", str(caught.exception))
        self.assertIn('pick "Microsoft Store" beside PLAY',
                      str(caught.exception))

    def test_steams_own_command_takes_a_link_nothing_is_registered_for(self):
        # A Steam unpacked by hand, or a window manager with no MIME
        # associations: xdg-open knows nothing of steam://, Steam does.
        uri, popen = self.open(OUTSIDE, handler="")
        self.assertEqual(popen.call_args.args[0], ["/usr/bin/steam", uri])
        self.assertTrue(popen.call_args.kwargs["start_new_session"])

    def test_an_unknown_handler_is_still_tried(self):
        _uri, popen = self.open(OUTSIDE, handler=None)
        popen.assert_called_once()

    def test_inside_flatpak_the_portal_answers_for_the_host(self):
        asked = mock.Mock(return_value="")
        popen = mock.Mock()
        steamlaunch.open_game("legends", environ=INSIDE, handler=asked,
                              which=which, popen=popen)
        asked.assert_not_called()
        self.assertEqual(popen.call_args.args[0],
                         ["/usr/bin/xdg-open", "steam://rungameid/1928870"])

    def test_without_xdg_open_or_when_it_cannot_start(self):
        with self.assertRaises(BolError):
            self.open(OUTSIDE, which=lambda name: None
                      if name == "xdg-open" else f"/usr/bin/{name}")
        with self.assertRaises(BolError) as caught:
            self.open(OUTSIDE, popen=mock.Mock(side_effect=OSError("denied")))
        self.assertIn("steam://rungameid/1672970", str(caught.exception))


class CommandLineTests(unittest.TestCase):
    """`bedrock-on-linux play` and a shortcut's menu entry do the same."""

    STEAM_ON = {"steam_launch": {"dungeons": True}}

    def play(self, opened, settings=None):
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "play"]), \
                mock.patch.object(cli, "selected_edition",
                                  return_value=xodus.edition("dungeons")), \
                mock.patch.object(cli, "load_settings",
                                  return_value=settings or self.STEAM_ON), \
                mock.patch.object(steamlaunch, "open_game", opened), \
                mock.patch.object(cli, "launch") as launch, \
                mock.patch.object(cli, "update_game_before_play") as update, \
                mock.patch.object(cli, "IS_TTY", True), \
                mock.patch.object(cli, "err") as said, \
                contextlib.redirect_stdout(output):
            try:
                cli.main()
                code = 0
            except SystemExit as exited:
                code = exited.code
        return code, output.getvalue(), launch, update, said

    def test_play_hands_the_game_to_steam_and_launches_nothing(self):
        opened = mock.Mock(return_value="steam://rungameid/1672970")
        code, printed, launch, update, _said = self.play(opened)
        self.assertEqual(code, 0)
        opened.assert_called_once_with("dungeons")
        launch.assert_not_called()
        update.assert_not_called()
        self.assertIn("Steam was asked to start Minecraft Dungeons", printed)

    def test_without_steam_play_says_so_and_fails(self):
        opened = mock.Mock(side_effect=steamlaunch.SteamMissing(
            "Steam is not installed"))
        code, _printed, launch, _update, said = self.play(opened)
        self.assertEqual(code, 1)
        launch.assert_not_called()
        self.assertIn("Steam is not installed", said.call_args.args[0])

    def test_with_the_switch_off_play_launches_the_store_copy(self):
        opened = mock.Mock()
        code, _printed, launch, _update, _said = self.play(
            opened, settings={"steam_launch": {"legends": True}})
        self.assertEqual(code, 0)
        opened.assert_not_called()
        launch.assert_called_once()

    def test_a_shortcut_to_the_game_opens_steam_without_a_build(self):
        item = {"name": "Dungeons", "edition": "dungeons", "version": "latest",
                "update": False, "editor": False, "hidden": False}
        with mock.patch("bol.util.load_settings", return_value=self.STEAM_ON), \
                mock.patch.object(steamlaunch, "open_game") as opened, \
                mock.patch.object(shortcuts, "resolve") as resolve, \
                mock.patch.object(shortcuts, "info"):
            launch = mock.Mock()
            shortcuts.play(item, launch=launch)
        opened.assert_called_once_with("dungeons")
        resolve.assert_not_called()
        launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
