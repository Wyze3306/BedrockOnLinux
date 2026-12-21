"""The accounts menu: two sign-ins, one at a time, and questions that expire.

The launcher needs two separate Microsoft sessions -- one to play online, one
to download the game -- and they used to live in two different places with
nothing saying they were different accounts at all. They share a menu now, so
these cover both, plus the two properties the menu has to keep: a device-code
flow that cannot be started twice, and a "Sign out?" that cannot outlive the
menu that asked it.
"""
# SPDX-License-Identifier: MIT

import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

from bol import gui, xodus
from tests.guiharness import headless_window, qt_app


def _menu(window):
    """The accounts menu, refreshed as opening it would."""
    window._refresh_accounts()
    return window.accounts_menu


class SignInIsStartedOnceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_a_second_click_does_not_start_a_second_flow(self):
        # Every start() is a fresh device code; two in flight means the
        # player is shown one code while the launcher waits on another.
        with headless_window() as window:
            started = []
            window.na.start = lambda *a, **k: started.append(a)
            with mock.patch.object(gui.threading, "Thread") as thread:
                thread.side_effect = lambda target, daemon=None: mock.Mock(
                    start=target)
                window.acct_click()
                window.acct_click()
                window.acct_click()
            self.assertEqual(thread.call_count, 1)

    def test_the_row_says_it_is_working(self):
        # And offers to stop it: "Loading…" ignored clicks for as long as the
        # downloads ahead of the window took, minutes on a slow network (#481).
        with headless_window() as window:
            with mock.patch.object(gui.threading, "Thread"):
                window.acct_click()
            self.assertEqual(window._acct_mode, "loading")
            self.assertEqual(_menu(window).online.status.text(),
                             gui.tr("Starting sign-in…"))
            self.assertEqual(_menu(window).online.button.text(), gui.tr("Cancel"))

    def test_the_code_arriving_makes_the_button_a_cancel(self):
        with headless_window() as window:
            with mock.patch.object(gui.threading, "Thread"):
                window.acct_click()
            window._refresh_account_row("auth")
            self.assertEqual(window._acct_mode, "cancel")
            self.assertEqual(_menu(window).online.button.text(), gui.tr("Cancel"))


class SignInDownloadsCanBeFollowedAndStoppedTests(unittest.TestCase):
    """What a first sign-in downloads before its window: xodus-cli, and the
    WebKitGTK runtime where the system has none. It showed one unchanging
    line and a button that did nothing until it was over (#481)."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    def _starting(self, window):
        with mock.patch.object(gui.threading, "Thread"):
            window.acct_click()
        self.assertEqual(window._acct_mode, "loading")

    def test_the_row_and_the_status_line_say_how_far_it_is(self):
        # The status line too: when PLAY asked for the sign-in, the menu is
        # closed and that line is all there is to see.
        line = "Downloading what the sign-in needs… 1.0 of 7.3 MB"
        with headless_window() as window:
            self._starting(window)
            window._on_auth_progress(line)
            self.assertEqual(_menu(window).online.status.text(), line)
            self.assertEqual(window.status_label.text(), line)

    def test_cancel_stops_the_sign_in_before_its_window(self):
        with headless_window() as window:
            window.ui_state["play_after_signin"] = True
            self._starting(window)
            window.na.stop.reset_mock()
            window.acct_click()
            self.assertEqual(_menu(window).online.button.text(),
                             gui.tr("Cancel?"))
            window.na.stop.assert_not_called()
            window.acct_click()
            window.na.stop.assert_called_once_with()
            self.assertEqual(window._acct_mode, "in")
            self.assertEqual(_menu(window).online.button.text(),
                             gui.tr("Sign in"))
            self.assertNotIn("play_after_signin", window.ui_state)
            self.assertEqual(window.status_label.text(),
                             gui.tr("Microsoft sign-in cancelled."))

    def test_the_status_line_is_given_back_once_the_window_is_up(self):
        with headless_window() as window:
            window.set_status("Ready to play.")
            self._starting(window)
            window._on_auth_progress("Downloading what the sign-in needs… 7.3 "
                                     "of 7.3 MB")
            window._on_auth_window()
            self.assertEqual(window.status_label.text(), "Ready to play.")
            self.assertEqual(window._acct_mode, "cancel")

    def test_a_line_from_a_sign_in_already_over_is_not_shown(self):
        with headless_window() as window:
            self._starting(window)
            window._on_auth_window()
            window._on_auth_progress("Downloading what the sign-in needs… 1.0 "
                                     "MB")
            self.assertEqual(_menu(window).online.status.text(),
                             gui.tr("Waiting for the sign-in to finish…"))

    def test_the_download_sign_in_says_how_far_it_is_too(self):
        line = "Downloading what the sign-in needs… 1.0 of 7.3 MB"
        with headless_window() as window:
            window.ui_state["store_login_active"] = True
            window.set_status("Finish the Microsoft sign-in in the window "
                              "that opens…")
            window._on_store_progress(line)
            self.assertEqual(_menu(window).download.status.text(), line)
            self.assertEqual(window.status_label.text(), line)
            self.assertEqual(_menu(window).download.button.text(),
                             gui.tr("Cancel"))
            # The window is starting: the lines it covered come back.
            window._on_store_progress("")
            self.assertEqual(_menu(window).download.status.text(),
                             gui.tr("Verifying ownership in Microsoft Store…"))
            self.assertEqual(window.status_label.text(),
                             "Finish the Microsoft sign-in in the window "
                             "that opens…")

    def test_switching_accounts_still_ignores_clicks_while_signing_out(self):
        # "loading" there is the sign-out ahead of the new sign-in: nothing
        # to cancel yet, and the new sign-in starts on its own.
        with headless_window() as window:
            window._acct_mode = "loading"
            window._acct_starting = False
            window._refresh_accounts()
            window.acct_click()
            window.na.stop.assert_not_called()
            self.assertEqual(_menu(window).online.button.text(),
                             gui.tr("Loading…"))


class ConfirmationsCanBeWithdrawnTests(unittest.TestCase):
    """Signing out asks first, and a question left armed on screen is one the
    next stray click answers. A Qt::Popup closes on any click outside itself,
    so hiding the menu is what withdraws it -- which is why this no longer
    needs an application-wide mouse filter."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_arming_sign_out_asks_first(self):
        with headless_window() as window:
            window._refresh_account_row("in")
            window.acct_click()
            self.assertTrue(window._acct_confirm)
            self.assertEqual(_menu(window).online.button.text(),
                             gui.tr("Sign out?"))

    def test_confirming_signs_out(self):
        with headless_window() as window:
            window._refresh_account_row("in")
            window.acct_click()
            with mock.patch.object(gui, "msa_logout") as logout, \
                    mock.patch.object(gui, "msa_signed_in", return_value=False):
                window.acct_click()
            self.assertTrue(logout.called)
            self.assertFalse(window._acct_confirm)

    def test_closing_the_menu_withdraws_the_question(self):
        with headless_window() as window:
            window.show()
            window._refresh_account_row("in")
            window.open_accounts_menu()
            window.acct_click()
            self.assertTrue(window._acct_confirm)
            window.accounts_menu.close()
            self.assertFalse(window._acct_confirm)
            self.assertEqual(_menu(window).online.button.text(), gui.tr("Sign out"))

    def test_closing_the_menu_withdraws_that_one_too(self):
        # The download row's own confirmation is the cancel-login one armed
        # while a Store sign-in is in flight; hiding the menu withdraws it.
        with headless_window() as window:
            window.show()
            window.ui_state["store_login_active"] = True
            window.open_accounts_menu()
            window.store_click()
            self.assertTrue(window._store_confirm)
            window.accounts_menu.close()
            self.assertFalse(window._store_confirm)


class BothAccountsAreVisibleTests(unittest.TestCase):
    """The whole point of the menu: the download account is no longer only in
    Settings, and the pill never claims everything is fine while one of the
    two is missing."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    def _pill(self, window):
        return window.acct_dot.styleSheet(), window.acct_text.text()

    def test_both_accounts_have_a_row(self):
        with headless_window() as window:
            menu = _menu(window)
            self.assertEqual(menu.online.status.text(), gui.tr("Offline"))
            self.assertEqual(menu.download.status.text(), gui.tr("Offline"))

    def test_the_signed_in_gamertag_is_named(self):
        with headless_window() as window:
            with mock.patch.object(gui, "msa_gamertag", return_value="Wyze3306"):
                window._refresh_account_row("in")
                self.assertEqual(_menu(window).online.status.text(),
                                 gui.tr("Signed in as {gamertag}",
                                        gamertag="Wyze3306"))
                self.assertEqual(window.acct_text.text(), "Wyze3306")

    def test_the_pill_is_green_only_when_both_are_in(self):
        with headless_window() as window:
            with mock.patch.object(gui, "msa_gamertag", return_value="W"), \
                    mock.patch.object(xodus, "signed_in", return_value=True):
                window._refresh_account_row("in")
                self.assertIn(window.theme.green, window.acct_dot.styleSheet())

    def test_one_account_missing_is_not_reported_as_signed_in(self):
        # The half-truth that sent people to PLAY with nothing to click: the
        # window said "Signed in" while the account it downloads with was
        # never linked.
        with headless_window() as window:
            with mock.patch.object(gui, "msa_gamertag", return_value="W"), \
                    mock.patch.object(xodus, "signed_in", return_value=False):
                window._refresh_account_row("in")
                self.assertIn(window.theme.gold, window.acct_dot.styleSheet())
                self.assertNotIn(window.theme.green,
                                 window.acct_dot.styleSheet())

    def test_the_menu_says_why_there_are_two(self):
        with headless_window() as window:
            labels = [c.text() for c in
                      _menu(window).findChildren(type(window.acct_text))]
            self.assertIn(
                gui.tr("Friends, servers and Realms in-game."), labels)
            self.assertIn(
                gui.tr("Fetches and updates builds from Microsoft Store."),
                labels)


class RefusedOnlineSignInTests(unittest.TestCase):
    """A token file is not proof that Microsoft will still accept it."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_a_refused_refresh_is_not_left_green(self):
        with headless_window() as window, \
                mock.patch("bol.auth.msa_session_snapshot",
                           return_value=({"refresh_token": "old"}, "epoch")), \
                mock.patch("bol.auth.msa_refresh_result",
                           return_value=(None, "invalid_grant")), \
                mock.patch("bol.auth.account_epoch_is_current",
                           return_value=True), \
                mock.patch.object(gui.threading, "Thread") as thread:
            thread.side_effect = lambda target, daemon=None: SimpleNamespace(
                start=target)
            window._refresh_account_row("in")
            window._warm_xbox_preauth()

            menu = _menu(window)
            self.assertEqual(window._acct_mode, "relink")
            self.assertEqual(menu.online.status.text(),
                             gui.tr("Microsoft refused the saved sign-in"))
            self.assertEqual(menu.online.button.text(),
                             gui.tr("Sign in again"))
            self.assertEqual(window.acct_text.text(), gui.tr("Sign in"))

    def _launch_with_preauth(self, window, diagnostic):
        """Run the end of a PLAY whose Xbox pre-auth left ``diagnostic``."""
        with mock.patch.object(gui, "msa_signed_in", return_value=True), \
                mock.patch("bol.auth.xbl_preauth_diagnostic",
                           return_value=diagnostic):
            window._refresh_account_row("in")
            window.ui_state["busy"] = True
            window._on_log_line("OK Minecraft is running — close the game "
                                "window to come back here.")
            return _menu(window)

    def test_a_launch_microsoft_refused_does_not_stay_green(self):
        # Only the warm-up after a sign-in ever checked the token, so a
        # sign-in Microsoft refused at PLAY left the row green while every
        # server and Realm failed to join.
        with headless_window() as window:
            menu = self._launch_with_preauth(
                window, {"stage": "microsoft-token", "category": "signin"})
            self.assertEqual(window._acct_mode, "relink")
            self.assertEqual(menu.online.button.text(),
                             gui.tr("Sign in again"))

    def test_a_launch_that_only_lost_the_network_stays_signed_in(self):
        with headless_window() as window:
            self._launch_with_preauth(
                window, {"stage": "microsoft-token", "category": "network"})
            self.assertEqual(window._acct_mode, "out")

    def test_a_launch_with_a_session_stays_signed_in(self):
        with headless_window() as window:
            self._launch_with_preauth(window, None)
            self.assertEqual(window._acct_mode, "out")

    def test_a_network_failure_does_not_call_the_account_refused(self):
        with headless_window() as window, \
                mock.patch("bol.auth.msa_session_snapshot",
                           return_value=({"refresh_token": "old"}, "epoch")), \
                mock.patch("bol.auth.msa_refresh_result",
                           side_effect=OSError("network unavailable")), \
                mock.patch.object(gui.threading, "Thread") as thread:
            thread.side_effect = lambda target, daemon=None: SimpleNamespace(
                start=target)
            window._refresh_account_row("in")
            window._warm_xbox_preauth()

            self.assertEqual(window._acct_mode, "out")

    def test_a_transient_service_error_does_not_reject_the_account(self):
        with headless_window() as window, \
                mock.patch("bol.auth.msa_session_snapshot",
                           return_value=({"refresh_token": "old"}, "epoch")), \
                mock.patch("bol.auth.msa_refresh_result",
                           return_value=(None, "temporarily_unavailable")), \
                mock.patch.object(gui.threading, "Thread") as thread:
            thread.side_effect = lambda target, daemon=None: SimpleNamespace(
                start=target)
            window._refresh_account_row("in")
            window._warm_xbox_preauth()

            self.assertEqual(window._acct_mode, "out")

    def test_a_stale_worker_cannot_reject_the_new_account(self):
        with headless_window() as window, \
                mock.patch("bol.auth.msa_session_snapshot",
                           return_value=({"refresh_token": "old"}, "old")), \
                mock.patch("bol.auth.msa_refresh_result",
                           return_value=(None, "invalid_grant")), \
                mock.patch("bol.auth.account_epoch_is_current",
                           return_value=False), \
                mock.patch.object(gui.threading, "Thread") as thread:
            thread.side_effect = lambda target, daemon=None: SimpleNamespace(
                start=target)
            window._refresh_account_row("in")
            window._warm_xbox_preauth()

            self.assertEqual(window._acct_mode, "out")

    def test_sign_in_again_retires_the_refused_token_first(self):
        with headless_window() as window:
            started = []
            window.na.start = lambda *args, **kwargs: started.append(args)
            window._refresh_account_row("refused")
            with mock.patch.object(gui, "msa_logout") as logout, \
                    mock.patch.object(gui.threading, "Thread") as thread:
                thread.side_effect = lambda target, daemon=None: SimpleNamespace(
                    start=target)
                window.acct_click()

            logout.assert_called_once_with()
            self.assertEqual(len(started), 1)
            self.assertEqual(window._acct_mode, "loading")


class DownloadSignInIsOfferedWhereItIsMissedTests(unittest.TestCase):
    """PLAY reaching the download with no account for it is an offer, not a
    launch failure: nothing broke and nothing was downloaded, and the account
    it means is not the one the player signed into."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_not_signed_in_is_reported_apart_from_a_failure(self):
        worker = gui.LaunchWorker({"edition": {"id": "release"}, "tag": "1.0"})
        seen = {"failed": [], "offer": []}
        worker.failed.connect(seen["failed"].append)
        worker.needs_store_signin.connect(seen["offer"].append)
        with mock.patch.object(gui, "setup_or_join",
                               side_effect=xodus.NotSignedIn("no account")):
            worker.run()
        self.assertEqual(seen["failed"], [])
        self.assertEqual(seen["offer"], ["no account"])

    def test_a_failure_the_player_fixes_is_reported_apart(self):
        worker = gui.LaunchWorker({"edition": {"id": "release"}, "tag": "1.0"})
        seen = {"failed": [], "fixable": []}
        worker.failed.connect(seen["failed"].append)
        worker.not_owned.connect(seen["fixable"].append)
        with mock.patch.object(gui, "setup_or_join",
                               side_effect=xodus.NotOwned("not owned")):
            worker.run()
        self.assertEqual(seen["failed"], [])
        self.assertEqual(seen["fixable"], ["not owned"])

    def test_any_other_failure_still_fails(self):
        worker = gui.LaunchWorker({"edition": {"id": "release"}, "tag": "1.0"})
        seen = {"failed": [], "offer": []}
        worker.failed.connect(seen["failed"].append)
        worker.needs_store_signin.connect(seen["offer"].append)
        with mock.patch.object(gui, "setup_or_join",
                               side_effect=RuntimeError("disk full")):
            worker.run()
        self.assertEqual(seen["failed"], ["disk full"])
        self.assertEqual(seen["offer"], [])

    def test_accepting_the_offer_signs_in_then_resumes_play(self):
        with headless_window() as window:
            with mock.patch.object(window, "_offer_store_account_link",
                                   return_value=True), \
                    mock.patch.object(window, "_link_store_account") as link:
                window._store_signin_needed("no account")
            self.assertTrue(link.called)
            # PLAY resumes on its own rather than making them press it again.
            self.assertEqual(link.call_args.kwargs["then"], window.do_play)

    def test_declining_the_offer_leaves_the_launcher_idle(self):
        with headless_window() as window:
            with mock.patch.object(window, "_offer_store_account_link",
                                   return_value=False), \
                    mock.patch.object(window, "_link_store_account") as link:
                window._store_signin_needed("no account")
            self.assertFalse(link.called)
            self.assertFalse(window.ui_state["busy"])
            self.assertFalse(window.ui_state["launch_active"])

    def test_the_status_names_the_account_that_is_missing(self):
        with headless_window() as window:
            with mock.patch.object(window, "_offer_store_account_link",
                                   return_value=False):
                window._store_signin_needed("no account")
            self.assertIn("download", window.status_label.text().lower())

    def test_signing_in_online_offers_the_download_account_next(self):
        with headless_window() as window:
            with mock.patch.object(xodus, "signed_in", return_value=False), \
                    mock.patch.object(window, "_offer_store_account_link",
                                      return_value=True) as offer, \
                    mock.patch.object(window, "_link_store_account") as link:
                window._offer_download_sign_in()
            self.assertTrue(offer.called)
            self.assertTrue(link.called)

    def test_an_already_linked_download_account_is_not_asked_for_again(self):
        with headless_window() as window:
            with mock.patch.object(xodus, "signed_in", return_value=True), \
                    mock.patch.object(window, "_offer_store_account_link") as offer:
                window._offer_download_sign_in()
            self.assertFalse(offer.called)


class NotOwnedIsPerGameTests(unittest.TestCase):
    """#416: Dungeons refused on an account that owns Bedrock said "Minecraft
    for Windows", and "not owned" stayed on every game's page."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    def _refuse(self, window, edition):
        window._launched_edition = edition
        box = mock.MagicMock()
        box.clickedButton.return_value = None
        with mock.patch.object(window, "_box", return_value=box) as made, \
                mock.patch.object(gui.log, "_LOG_SINK"):
            window._play_not_owned("not owned")
        return made.call_args.args

    def test_the_refused_game_is_named_and_only_it_is_marked(self):
        dungeons = {"id": "dungeons", "name": "Minecraft Dungeons"}
        with headless_window() as window:
            window.select_edition("dungeons")
            _icon, title, message = self._refuse(window, dungeons)
            self.assertIn("Minecraft Dungeons", title)
            self.assertIn("does not own Minecraft Dungeons", message)
            self.assertNotIn("Minecraft for Windows", message)
            self.assertTrue(window._store_not_owned)
            self.assertIn("Minecraft Dungeons", window.status_label.text())

            window.select_edition("release")
            self.assertFalse(window._store_not_owned)
            self.assertEqual(window.status_label.text(), "")

            window.select_edition("dungeons")
            self.assertTrue(window._store_not_owned)

    def test_another_title_says_minecraft_does_not_include_it(self):
        """#429: a Minecraft owner whose PLAY had landed on Dungeons read
        the refusal as one of their Minecraft."""
        from bol import xodus
        with headless_window() as window:
            for edition_id, told in (("dungeons", True), ("legends", True),
                                     ("release", False)):
                window.select_edition(edition_id)
                _icon, _title, message = self._refuse(
                    window, xodus.edition(edition_id))
                self.assertEqual("owning Minecraft does not include it"
                                 in message, told, edition_id)

    def test_a_new_account_forgets_every_refusal(self):
        with headless_window() as window:
            window.select_edition("dungeons")
            self._refuse(window, {"id": "dungeons",
                                  "name": "Minecraft Dungeons"})
            window._store_not_owned = False
            self.assertFalse(window._store_not_owned)

    def test_only_minecraft_is_told_which_copies_count(self):
        """#529: a player whose Minecraft is on a console, a phone or Java
        was told "not owned" and nothing of why; the reasons were in the
        log alone. They are Minecraft's, not Dungeons' (#429)."""
        with headless_window() as window:
            for edition_id, told in (("release", True), ("preview", True),
                                     ("dungeons", False), ("legends", False)):
                window.select_edition(edition_id)
                _icon, _title, message = self._refuse(
                    window, xodus.edition(edition_id))
                self.assertEqual(xodus.not_owned_reasons() in message, told,
                                 edition_id)
                self.assertEqual("Java & Bedrock Edition for PC" in message,
                                 told, edition_id)


class NotOwnedSaysWhoPlaysTests(unittest.TestCase):
    """#463: "Use another account" linked the account that owns Minecraft
    for the download alone, and the game went on playing as the Xbox Live
    account that owns nothing, without the other one's Realms or friends."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    def _refuse(self, window, click=None, differs=False, xbox=True):
        buttons = {}

        def add(label, _role):
            buttons[label] = mock.Mock(name=label)
            return buttons[label]

        box = mock.MagicMock()
        box.addButton.side_effect = add
        box.clickedButton.side_effect = lambda: buttons.get(click)
        window._launched_edition = xodus.edition("release")
        with mock.patch.object(window, "_box", return_value=box) as made, \
                mock.patch.object(gui.log, "_LOG_SINK"), \
                mock.patch.object(gui, "msa_signed_in", return_value=xbox), \
                mock.patch.object(gui, "msa_gamertag",
                                  return_value="Steve#1234"), \
                mock.patch.object(gui, "download_account_differs",
                                  return_value=differs if xbox else None), \
                mock.patch.object(window, "_switch_play_account") as switch, \
                mock.patch.object(window, "_link_shared_store_account") as link, \
                mock.patch.object(window, "_offer_pending_restart"):
            window._play_not_owned("not owned")
        default = box.setDefaultButton.call_args.args[0]
        return SimpleNamespace(
            message=made.call_args.args[2], buttons=buttons,
            default=next(label for label, button in buttons.items()
                         if button is default),
            switch=switch, link=link)

    def test_the_player_is_told_who_plays_and_offered_to_switch(self):
        with headless_window() as window:
            seen = self._refuse(window, click="Switch account")
        self.assertIn("Xbox Live as Steve#1234", seen.message)
        self.assertEqual(seen.default, "Switch account")
        self.assertIn("Download only", seen.buttons)
        seen.switch.assert_called_once_with()
        self.assertFalse(seen.link.called)

    def test_download_only_keeps_the_xbox_live_account(self):
        with headless_window() as window:
            seen = self._refuse(window, click="Download only")
            seen.link.assert_called_once_with(then=window.do_play)
        self.assertFalse(seen.switch.called)

    def test_a_download_already_on_another_account_is_not_asked_again(self):
        # The download is already another account's: that account does not
        # own the game either, and replacing it is all that is left.
        with headless_window() as window:
            seen = self._refuse(window, click="Use another account",
                                differs=True)
            seen.link.assert_called_once_with(then=window.do_play)
        self.assertNotIn("Switch account", seen.buttons)
        self.assertNotIn("Steve#1234", seen.message)

    def test_without_xbox_live_there_is_no_account_to_switch(self):
        with headless_window() as window:
            seen = self._refuse(window, xbox=False)
        self.assertEqual(seen.default, "Use another account")
        self.assertNotIn("Switch account", seen.buttons)

    def test_only_a_signed_in_xbox_live_account_is_said_to_play_on(self):
        # #529: signed out of Xbox Live, the dialog told the player they
        # could keep playing with an Xbox Live account they do not have.
        kept = "You can keep playing with your current Xbox Live account"
        with headless_window() as window:
            signed_out = self._refuse(window, xbox=False)
        with headless_window() as window:
            other_download = self._refuse(window, differs=True)
        self.assertNotIn("Xbox Live", signed_out.message)
        self.assertIn("Sign in under Download Minecraft with the Microsoft "
                      "account that owns Minecraft for Windows to download "
                      "and verify the game.", signed_out.message)
        self.assertIn(kept, other_download.message)

    def test_every_way_of_asking_says_which_copies_count(self):
        # #529: whichever buttons the dialog has.
        for differs, xbox in ((False, True), (True, True), (False, False)):
            with headless_window() as window:
                seen = self._refuse(window, differs=differs, xbox=xbox)
            self.assertIn("\u2022 A copy for Xbox, PlayStation, Switch, "
                          "Android or iPhone does not include the Windows "
                          "one.", seen.message)
            self.assertIn("https://www.minecraft.net/msaprofile",
                          seen.message)

    def test_the_reasons_are_said_in_the_players_language(self):
        from bol import i18n  # noqa: PLC0415
        with headless_window() as window:
            # After the window: it sets the language it was saved with.
            i18n.set_language("fr")
            self.addCleanup(i18n.set_language, "en")
            seen = self._refuse(window, click="Fermer", xbox=False)
        self.assertIn("ne comprend pas celle pour Windows", seen.message)
        self.assertIn("Sous T\u00e9l\u00e9charger Minecraft, connectez-vous "
                      "avec le compte Microsoft qui poss\u00e8de", seen.message)
        self.assertNotIn("Xbox Live", seen.message)
        self.assertNotIn("does not include", seen.message)
        self.assertEqual(seen.default, "Utiliser un autre compte")
        self.assertFalse(seen.link.called)


class NotOwnedDownloadRowTests(unittest.TestCase):
    """#529: "not owned" tells the player to click "Use another account"
    next to Download Minecraft. Signed out of Xbox Live, that row said
    "Owned · Ready to download" and had no button at all."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_the_row_offers_another_account_with_or_without_xbox_live(self):
        for phase in ("in", "out"):
            with headless_window(store_signed_in=True) as window:
                window._refresh_account_row(phase)
                window._store_not_owned = True
                _dot, status, action, _danger = window._store_state()
                self.assertEqual(
                    (status, action),
                    ("Not owned on this account", "Use another account"),
                    phase)
                with mock.patch.object(
                        window, "_link_shared_store_account") as link:
                    window.store_click()
                link.assert_called_once_with()

    def test_a_game_that_is_owned_is_left_as_it_was(self):
        with headless_window(store_signed_in=True) as window:
            window._refresh_account_row("out")
            _dot, status, action, _danger = window._store_state()
        self.assertEqual((status, action),
                         ("Owned · Ready to download", None))


class InstallationsNotOwnedTests(unittest.TestCase):
    """#529: the Installations page answered "not owned" with a "Sign in"
    over the account Microsoft had just refused, which signed nothing out,
    and a message that sent the player to a sign-out the menu does not
    have. It offers PLAY's "Use another account" now."""

    LABEL = "1.21.51.1"

    @classmethod
    def setUpClass(cls):
        qt_app()

    def _install(self, window, edition, click):
        from PySide6.QtCore import QCoreApplication  # noqa: PLC0415
        buttons = {}

        def add(label, _role):
            buttons[label] = mock.Mock(name=label)
            return buttons[label]

        box = mock.MagicMock()
        box.addButton.side_effect = add
        box.clickedButton.side_effect = lambda: buttons.get(click)

        def refused(chosen, _tag, progress=None):
            raise xodus.NotOwned(xodus.not_owned_message(
                None if chosen["title"] == "bedrock" else chosen["name"]))

        with mock.patch("bol.gui_installations.install_build_only",
                        refused), \
                mock.patch.object(window, "_box", return_value=box) as made, \
                mock.patch.object(window, "_link_shared_store_account") as link, \
                mock.patch.object(window, "_link_store_account") as signin, \
                mock.patch.object(window, "_offer_store_account_link",
                                  return_value=True) as offer, \
                mock.patch.object(xodus, "login",
                                  side_effect=AssertionError("no sign-in")), \
                mock.patch.object(window, "set_version"), \
                mock.patch.object(window, "refresh_builds"):
            window.installations_page._start_install_build(
                {"edition": edition, "tag": self.LABEL}, self.LABEL)
            self.assertTrue(window._workers["install-build"].wait(10000))
            QCoreApplication.processEvents()
        return SimpleNamespace(
            title=made.call_args.args[1], message=made.call_args.args[2],
            buttons=buttons, link=link, signin=signin, offer=offer)

    def test_another_account_signs_the_refused_one_out_first(self):
        with headless_window(store_signed_in=True) as window:
            seen = self._install(window, xodus.edition("release"),
                                 click="Use another account")
            self.assertTrue(window._store_not_owned)
        self.assertFalse(seen.offer.called)
        self.assertFalse(seen.signin.called)
        seen.link.assert_called_once()
        self.assertTrue(callable(seen.link.call_args.kwargs["then"]))
        self.assertEqual(seen.title,
                         "Minecraft for Windows not owned on this account")
        self.assertIn(xodus.not_owned_reasons(), seen.message)
        self.assertNotIn("sign out", seen.message)
        self.assertEqual(sorted(seen.buttons),
                         ["Close", "Use another account"])

    def test_closing_it_signs_nothing_in(self):
        with headless_window(store_signed_in=True) as window:
            seen = self._install(window, xodus.edition("release"),
                                 click=None)
        self.assertFalse(seen.link.called)
        self.assertFalse(seen.signin.called)

    def test_only_a_signed_in_xbox_live_account_is_said_to_play_on(self):
        kept = "You can keep playing with your current Xbox Live account"
        for xbox in (False, True):
            with self.subTest(xbox=xbox), \
                    headless_window(store_signed_in=True) as window, \
                    mock.patch.object(gui, "msa_signed_in",
                                      return_value=xbox):
                seen = self._install(window, xodus.edition("release"),
                                     click="Close")
                if xbox:
                    self.assertIn(kept, seen.message)
                else:
                    self.assertNotIn("Xbox Live", seen.message)
                    self.assertIn(
                        "Sign in under Download Minecraft with the "
                        "Microsoft account that owns Minecraft for Windows "
                        "to download and verify the game.", seen.message)

    def test_another_game_is_told_minecraft_does_not_include_it(self):
        with headless_window(store_signed_in=True) as window:
            seen = self._install(window, xodus.edition("dungeons"),
                                 click="Close")
        self.assertIn("owning Minecraft does not include it", seen.message)
        self.assertNotIn("Java", seen.message)


class SwitchPlayAccountTests(unittest.TestCase):
    """#463: switching signs out of both sign-ins, then opens the Xbox Live
    one, whose account the download then shares, and PLAY resumes."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    @contextmanager
    def _switching(self, window, logout_error=None):
        calls = []

        def logout_xbox():
            calls.append("xbox")
            if logout_error:
                raise gui.BolError(logout_error)

        def run_now(_slot, worker):
            worker.run()
            return True

        with mock.patch.object(gui, "msa_logout", side_effect=logout_xbox), \
                mock.patch.object(xodus, "logout",
                                  side_effect=lambda: calls.append("store")), \
                mock.patch.object(window, "_start_worker",
                                  side_effect=run_now), \
                mock.patch.object(window, "error_box") as error_box, \
                mock.patch.object(gui.threading, "Thread") as thread:
            thread.side_effect = lambda target, daemon=None: mock.Mock(
                start=target)
            yield SimpleNamespace(calls=calls, error_box=error_box)

    def test_both_sign_ins_end_and_the_xbox_live_one_opens(self):
        with headless_window(store_signed_in=True) as window, \
                self._switching(window) as seen:
            window._refresh_account_row("in")
            window._store_not_owned = True
            window._switch_play_account()
            self.assertEqual(seen.calls, ["xbox", "store"])
            self.assertTrue(window.na.start.called)
            self.assertTrue(window.ui_state["play_after_signin"])
            self.assertEqual(window._acct_mode, "loading")
            self.assertFalse(window._store_not_owned)
            self.assertFalse(seen.error_box.called)

    def test_a_sign_out_that_fails_says_so_and_opens_nothing(self):
        with headless_window(store_signed_in=True) as window, \
                self._switching(window, "Could not remove the token") as seen:
            window._refresh_account_row("in")
            window._switch_play_account()
            self.assertTrue(seen.error_box.called)
            self.assertIn("Could not remove the token",
                          seen.error_box.call_args.args[1])
            self.assertFalse(window.na.start.called)
            self.assertNotIn("play_after_signin", window.ui_state)
            self.assertEqual(window._acct_mode, "in")

    def test_the_download_row_says_when_it_is_another_account(self):
        with headless_window(store_signed_in=True) as window, \
                mock.patch.object(gui, "msa_signed_in", return_value=True):
            window._refresh_account_row("in")
            for differs, told in (
                    (True, "Another Microsoft account · Ready to download"),
                    (False, "Signed in · Ready to download"),
                    (None, "Signed in · Ready to download")):
                with mock.patch.object(gui, "download_account_differs",
                                       return_value=differs):
                    self.assertEqual(window._store_state()[1], told)


class SignInWindowIsNotLeftBehindTests(unittest.TestCase):
    """#413: KWin kept the sign-in window under the launcher."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_the_active_launcher_steps_aside_and_comes_back(self):
        with headless_window() as window, \
                mock.patch.object(gui, "single_window_session",
                                  return_value=False), \
                mock.patch.object(window, "isActiveWindow",
                                  return_value=True), \
                mock.patch.object(window, "showMinimized") as minimize, \
                mock.patch.object(window, "activateWindow") as activate:
            window._step_aside_for_sign_in()
            minimize.assert_called_once_with()
            window._step_aside_for_sign_in()
            minimize.assert_called_once_with()
            window._back_from_sign_in()
            activate.assert_called_once_with()
            self.assertNotIn("signin_stepped_aside", window.ui_state)

    def test_a_launcher_that_lost_the_focus_stays_where_it_is(self):
        with headless_window() as window, \
                mock.patch.object(gui, "single_window_session",
                                  return_value=False), \
                mock.patch.object(window, "isActiveWindow",
                                  return_value=False), \
                mock.patch.object(window, "showMinimized") as minimize, \
                mock.patch.object(window, "activateWindow") as activate:
            window._step_aside_for_sign_in()
            window._back_from_sign_in()
        minimize.assert_not_called()
        activate.assert_not_called()

    def test_the_page_is_reported_once(self):
        proc = mock.Mock()
        proc.stdout = iter(["Opening sign-in window\n",
                            "Sign-in page loaded: https://login.live.com/x\n",
                            "Sign-in page loaded: https://login.live.com/y\n"])
        seen = []
        out = xodus.read_sign_in(proc, lambda: seen.append(1))
        self.assertEqual(seen, [1])
        self.assertIn("Opening sign-in window", out)
        proc.wait.assert_called_once_with()


class PlayingOfflineIsWarnedAboutTests(unittest.TestCase):
    """PLAY with no account for online play (#240).

    The sign-in players remember doing is the download's -- PLAY asks for
    that one on its own when it is missing. The online one never asks, so its
    absence used to surface only inside the game, as Realms, servers and
    friends quietly missing, with nothing in the launcher having said a word.
    """

    @classmethod
    def setUpClass(cls):
        qt_app()

    @staticmethod
    @contextmanager
    def _armed(window, answer="play"):
        """PLAY with a version picked, the launch stubbed out, and the
        warning answering without a modal anyone has to click."""
        stubs = {
            "selected_version": mock.Mock(
                return_value={"edition": {"id": "release"}, "tag": "1.0"}),
            "_start_worker": mock.Mock(return_value=True),
            "_offer_online_sign_in": mock.Mock(return_value=answer),
            "acct_click": mock.Mock(),
        }
        with mock.patch.multiple(window, **stubs):
            yield SimpleNamespace(**stubs)

    def test_play_warns_before_starting_the_game(self):
        with headless_window() as window, self._armed(window) as patched:
            window.do_play()
            self.assertTrue(patched._offer_online_sign_in.called)

    def test_playing_offline_still_plays(self):
        with headless_window() as window, self._armed(window, "play") as patched:
            window.do_play()
            self.assertTrue(patched._start_worker.called)
            self.assertTrue(window.ui_state["launch_active"])

    def test_choosing_to_sign_in_holds_the_launch_back(self):
        with headless_window() as window, self._armed(window, "signin") as patched:
            window.do_play()
            self.assertFalse(patched._start_worker.called)
            self.assertTrue(patched.acct_click.called)
            # ...and PLAY resumes on its own, rather than making them press
            # it again once the sign-in lands.
            self.assertTrue(window.ui_state["play_after_signin"])
            self.assertFalse(window.ui_state["busy"])

    def test_a_signed_in_player_is_not_warned(self):
        with headless_window() as window, self._armed(window) as patched:
            with mock.patch.object(gui, "msa_signed_in", return_value=True):
                window.do_play()
            self.assertFalse(patched._offer_online_sign_in.called)
            self.assertTrue(patched._start_worker.called)

    def test_the_warning_can_be_turned_off(self):
        with headless_window(warn_offline_play=False) as window, \
                self._armed(window) as patched:
            window.do_play()
            self.assertFalse(patched._offer_online_sign_in.called)
            self.assertTrue(patched._start_worker.called)

    def test_a_sign_in_already_on_screen_is_not_warned_about(self):
        # Warning about the sign-in the player is in the middle of doing
        # helps nobody, and the device code is already the thing to act on.
        with headless_window() as window, self._armed(window) as patched:
            window._refresh_account_row("auth")
            window.do_play()
            self.assertFalse(patched._offer_online_sign_in.called)
            self.assertTrue(patched._start_worker.called)

    def test_signing_in_resumes_the_play_that_asked_for_it(self):
        with headless_window() as window:
            window.ui_state["play_after_signin"] = True
            with mock.patch.object(window, "_warm_xbox_preauth"), \
                    mock.patch.object(window, "_offer_download_sign_in",
                                      return_value=False), \
                    mock.patch.object(window, "do_play") as play:
                window._on_online()
            self.assertTrue(play.called)
            self.assertNotIn("play_after_signin", window.ui_state)

    def test_the_download_sign_in_takes_the_resume_over(self):
        # Both accounts were missing: launching while the download's browser
        # sign-in is still open would start the game out from under it.
        with headless_window() as window:
            window.ui_state["play_after_signin"] = True
            with mock.patch.object(window, "_warm_xbox_preauth"), \
                    mock.patch.object(window, "_offer_store_account_link",
                                      return_value=True), \
                    mock.patch.object(window, "_link_store_account") as link, \
                    mock.patch.object(window, "do_play") as play:
                window._on_online()
            self.assertFalse(play.called)
            self.assertEqual(link.call_args.kwargs["then"], play)

    def test_signing_in_without_a_pending_play_starts_nothing(self):
        with headless_window() as window:
            with mock.patch.object(window, "_warm_xbox_preauth"), \
                    mock.patch.object(window, "_offer_download_sign_in",
                                      return_value=False), \
                    mock.patch.object(window, "do_play") as play:
                window._on_online()
            self.assertFalse(play.called)

    def test_cancelling_the_sign_in_withdraws_the_pending_play(self):
        with headless_window() as window:
            window._refresh_account_row("auth")
            window.ui_state["play_after_signin"] = True
            window.acct_click()          # arms the confirmation
            window.acct_click()          # confirms the cancel
            self.assertNotIn("play_after_signin", window.ui_state)

    def test_the_warning_says_what_offline_costs(self):
        # Skin packs too: the account's own, free ones included, are what a
        # player notices first, in the Dressing Room (#396).
        for missing in ("Realms", "servers", "friends", "skin packs"):
            self.assertIn(missing, gui.offline_play_explainer())
            self.assertIn(missing, gui.update_signed_out_explainer())

    def test_an_account_the_update_signed_out_is_told_so(self):
        # #386 signs out, once, every account an earlier version linked.
        with headless_window() as window, self._armed(window) as patched, \
                mock.patch.object(gui, "msa_signed_out_by_update",
                                  return_value=True):
            window.do_play()
        patched._offer_online_sign_in.assert_called_once_with(
            signed_out_by_update=True)

    def test_the_update_sign_out_is_told_even_with_the_warning_off(self):
        # Turned off while playing offline on purpose, not to find the
        # account's skin packs gone from the Dressing Room one day (#396).
        with headless_window(warn_offline_play=False) as window, \
                self._armed(window) as patched, \
                mock.patch.object(gui, "msa_signed_out_by_update",
                                  return_value=True), \
                mock.patch.object(window, "_save_setting") as saved:
            window.do_play()
        patched._offer_online_sign_in.assert_called_once_with(
            signed_out_by_update=True)
        saved.assert_any_call(gui.UPDATE_SIGNOUT_TOLD, True)
        self.assertTrue(patched._start_worker.called)

    def test_the_update_sign_out_overrides_the_choice_only_once(self):
        with headless_window(warn_offline_play=False,
                             **{gui.UPDATE_SIGNOUT_TOLD: True}) as window, \
                self._armed(window) as patched, \
                mock.patch.object(gui, "msa_signed_out_by_update",
                                  return_value=True):
            window.do_play()
        self.assertFalse(patched._offer_online_sign_in.called)
        self.assertTrue(patched._start_worker.called)

    def test_the_update_warning_says_why_and_that_nothing_is_lost(self):
        seen = {}

        def answer(box):
            seen["title"] = box.windowTitle()
            seen["text"] = box._text_lbl.text()
            seen["buttons"] = [b.text() for b in box.findChildren(gui.QPushButton)
                               if b.text()]
            return 0

        with headless_window() as window, \
                mock.patch.object(gui.OreMessageBox, "exec", answer):
            choice = window._offer_online_sign_in(signed_out_by_update=True)
        self.assertEqual(choice, "play")
        self.assertEqual(seen["text"], gui.update_signed_out_explainer())
        self.assertIn("again", seen["title"])
        self.assertIn("earlier version", seen["text"])
        self.assertIn("Nothing it owns is lost", seen["text"])
        self.assertIn("Sign in", seen["buttons"])

    def _dialog(self, window, click=None):
        """The real warning, answered by picking one of its own buttons
        instead of running a modal no one is there to click."""
        seen = {}

        def answer(box):
            buttons = [b for b in box.findChildren(gui.QPushButton) if b.text()]
            seen["buttons"] = [b.text() for b in buttons]
            seen["checkbox"] = box.checkBox()
            chosen = next((b for b in buttons if b.text() == click), None)
            if chosen is not None:
                chosen.click()
            return 0

        with mock.patch.object(gui.OreMessageBox, "exec", answer):
            seen["choice"] = window._offer_online_sign_in()
        return seen

    def test_the_warning_offers_both_ways_out(self):
        with headless_window() as window:
            seen = self._dialog(window)
            self.assertIn("Play offline", seen["buttons"])
            self.assertIn("Sign in", seen["buttons"])

    def test_the_warning_can_be_silenced_from_itself(self):
        with headless_window() as window:
            with mock.patch.object(window, "_save_setting") as saved:
                def answer(box):
                    box.checkBox().setChecked(True)
                    return 0
                with mock.patch.object(gui.OreMessageBox, "exec", answer):
                    window._offer_online_sign_in()
            saved.assert_called_once_with("warn_offline_play", False)

    def test_dismissing_the_warning_plays_offline(self):
        # A dialog closed by the window manager clicks nothing. Treating that
        # as "Sign in" would hijack PLAY into a sign-in nobody asked for.
        with headless_window() as window:
            self.assertEqual(self._dialog(window)["choice"], "play")

    def test_each_button_answers_as_itself(self):
        with headless_window() as window:
            self.assertEqual(self._dialog(window, "Sign in")["choice"], "signin")
            self.assertEqual(self._dialog(window, "Play offline")["choice"],
                             "play")

    def test_settings_can_put_the_warning_back(self):
        # "Don't warn me again" is only fair if there is somewhere to undo it.
        with headless_window(warn_offline_play=False) as window:
            _ = window.settings_page   # switches are built lazily
            row = next(r for r in window._switches
                       if any(c.text() == gui.tr("Warn before playing offline")
                              for c in r.findChildren(gui.QLabel)))
            self.assertFalse(row.switch.isChecked())
            with mock.patch.object(window, "_save_setting") as saved:
                row.switch.click()
            saved.assert_called_once_with("warn_offline_play", True)

    def test_xbox_live_turned_off_plays_without_a_question(self):
        # Offline on purpose (#531): neither the offline warning nor the
        # unreachable-Xbox-Live one stands between PLAY and the game.
        with headless_window(xbl_sign_in=False) as window, \
                self._armed(window) as patched:
            window.do_play()
            self.assertFalse(patched._offer_online_sign_in.called)
            self.assertTrue(patched._start_worker.called)
        for setting, asks in (({}, True), ({"xbl_sign_in": False}, False)):
            with self.subTest(setting=setting), \
                    headless_window(**setting) as window, \
                    self._armed(window) as patched, \
                    mock.patch.object(gui, "msa_signed_in", return_value=True), \
                    mock.patch.object(window, "_offer_unreachable_xbox_action",
                                      return_value="cancel") as asked:
                window._acct_health = "unreachable"
                window.do_play()
                self.assertEqual(asked.called, asks)
                self.assertEqual(patched._start_worker.called, not asks)
        # Bedrock's alone, as the launch's: Dungeons still signs in, so it
        # is still warned about.
        dungeons = {"edition": {"id": "dungeons", "title": "dungeons"},
                    "tag": "1.0"}
        with headless_window(xbl_sign_in=False) as window, \
                self._armed(window) as patched, \
                mock.patch.object(window, "selected_version",
                                  return_value=dungeons):
            window.do_play()
            self.assertTrue(patched._offer_online_sign_in.called)

    def test_settings_can_turn_xbox_live_off(self):
        # The download keeps its account; only the game starts signed out.
        with headless_window() as window:
            _ = window.settings_page   # switches are built lazily
            row = next(r for r in window._switches
                       if any(c.text() == gui.tr(
                           "Sign in to Xbox Live in Minecraft")
                              for c in r.findChildren(gui.QLabel)))
            self.assertTrue(row.switch.isChecked())
            with mock.patch.object(window, "_save_setting") as saved:
                row.switch.click()
            saved.assert_called_once_with("xbl_sign_in", False)


class XboxPreauthWarmUpTests(unittest.TestCase):
    """launch.py runs xbl_preauth again at PLAY, so this is a warm-up, not a
    dependency -- but dropping it moves the whole SISU/XSTS round trip onto
    the first launch instead of the sign-in the player is already waiting on."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    def _run_warm_up(self, window):
        with mock.patch.object(gui.threading, "Thread") as thread:
            # Execute the target immediately when the mock thread starts
            def run_target(*args, **kwargs):
                target = args[0] if args else kwargs.get('target')
                if target:
                    target()
                return mock.Mock()
            thread.side_effect = run_target
            window._warm_xbox_preauth()

    def test_coming_online_warms_the_token_chain(self):
        with headless_window() as window:
            with mock.patch.object(window, "_warm_xbox_preauth") as warm, \
                    mock.patch.object(window, "_offer_store_account_link",
                                      return_value=False):
                # _offer_store_account_link is mocked because _on_online
                # falls through to _offer_download_sign_in(), which would
                # otherwise open a real QMessageBox.exec() -- a blocking
                # modal with no one to click it under offscreen QPA, which
                # hangs the test rather than failing it.
                window._on_online()
            self.assertTrue(warm.called)

    def test_the_rotated_token_is_saved_then_handed_to_xbl_preauth(self):
        from bol import auth
        with headless_window() as window:
            with mock.patch.object(
                    auth, "msa_session_snapshot",
                    return_value=({"refresh_token": "old"}, "epoch")), \
                    mock.patch.object(
                        auth, "msa_refresh_result",
                        return_value=({"refresh_token": "new",
                                      "access_token": "a"}, None)), \
                    mock.patch.object(
                        auth, "msa_save_for_account_epoch",
                        return_value=True) as save, \
                    mock.patch.object(auth, "xbl_preauth",
                                      return_value=True) as preauth:
                self._run_warm_up(window)
            save.assert_called_once()
            self.assertEqual(save.call_args.args[0]["refresh_token"], "new")
            self.assertEqual(save.call_args.args[1], "epoch")
            preauth.assert_called_once_with(
                "a", "epoch", device_rps=None,
                client_id=auth.MSA_CLIENT_ID)

    def test_no_stored_account_is_not_an_error(self):
        from bol import auth
        with headless_window() as window:
            with mock.patch.object(auth, "msa_session_snapshot",
                                   return_value=(None, "epoch")), \
                    mock.patch.object(auth, "xbl_preauth") as preauth:
                self._run_warm_up(window)
            self.assertFalse(preauth.called)

    def test_a_failing_warm_up_is_swallowed(self):
        # PLAY re-runs the chain and is where a real failure gets reported,
        # with its diagnostic attached. A warm-up must never surface as a
        # crash in a background thread.
        from bol import auth
        with headless_window() as window:
            with mock.patch.object(auth, "msa_session_snapshot",
                                   side_effect=RuntimeError("offline")):
                self._run_warm_up(window)


if __name__ == "__main__":
    unittest.main()


class ASignInThatNeverFinishesTests(unittest.TestCase):
    """Issue #214: the window that loads for ever.

    xodus-cli opens Microsoft's own page in a webview, and a page that stops
    making progress there prints nothing and never exits. What the launcher
    did with that was the actual report: PLAY kept starting downloads the
    missing account would refuse, and every "Sign in" after the first was a
    button that did nothing at all, because the flag saying one was in flight
    was never going to be cleared.
    """

    @classmethod
    def setUpClass(cls):
        qt_app()

    @contextmanager
    def _signing_in(self):
        with headless_window() as window:
            _ = window.settings_page   # store_btn lives on it, lazily built
            window.ui_state["store_login_active"] = True
            window._refresh_store_row()
            yield window

    def test_the_row_offers_to_close_the_window(self):
        with self._signing_in() as window:
            self.assertEqual(_menu(window).download.button.text(),
                             gui.tr("Cancel"))
            self.assertEqual(window.store_btn.text(), gui.tr("Cancel"))

    def test_cancelling_closes_the_sign_in(self):
        with self._signing_in() as window:
            with mock.patch.object(window, "_cancel_store_login") as cancel:
                window.store_click()          # arms the confirmation
                self.assertFalse(cancel.called)
                window.store_click()          # confirms it
            self.assertTrue(cancel.called)

    def test_play_does_not_start_a_download_the_sign_in_would_refuse(self):
        with self._signing_in() as window:
            with mock.patch.object(
                    window, "selected_version",
                    return_value={"edition": {"id": "release"}, "tag": "1.0"}), \
                    mock.patch.object(window, "_store_login_already_open") as said, \
                    mock.patch.object(window, "_start_worker") as started:
                window.do_play()
            # One certain failure otherwise: setup gets as far as the
            # download, finds no account and stops. Three of those in a row
            # is what #214 was reported with.
            self.assertTrue(said.called)
            self.assertFalse(started.called)

    def test_asking_for_a_second_sign_in_says_where_the_first_one_went(self):
        with self._signing_in() as window:
            with mock.patch.object(window, "_store_login_already_open") as said:
                window._link_store_account()
            # Returning quietly here is what made every later attempt look
            # like a dead button.
            self.assertTrue(said.called)

    def test_a_flag_with_no_sign_in_behind_it_is_cleared(self):
        with self._signing_in() as window:
            with mock.patch.object(xodus, "signed_in", return_value=False):
                window._store_login_cancel_done(False)
            self.assertFalse(window.ui_state["store_login_active"])
            # No linked Store account: the row offers no action at all.
            self.assertFalse(_menu(window).download.button.isVisibleTo(
                _menu(window)))

    def test_signing_in_twice_for_one_play_is_not_offered_a_third_time(self):
        with headless_window() as window:
            with mock.patch.object(window, "_offer_store_account_link",
                                   return_value=True), \
                    mock.patch.object(window, "_link_store_account"):
                window._store_signin_needed("no account")
            self.assertTrue(window.ui_state["store_signin_offered"])
            # The sign-in went through and the download still says there is
            # no account: asking for the same window again is the loop.
            with mock.patch.object(window, "_offer_store_account_link") as offer, \
                    mock.patch.object(window, "error_box") as box:
                window._store_signin_needed("no account")
            self.assertFalse(offer.called)
            self.assertTrue(box.called)

    def test_a_cancelled_sign_in_is_not_reported_as_a_failure(self):
        with headless_window() as window:
            failures = []
            with mock.patch.object(gui, "Worker") as worker, \
                    mock.patch.object(window, "error_box",
                                      side_effect=failures.append):
                window._link_store_account()
                failed = worker.return_value.failed.connect.call_args[0][0]
                failed(xodus.LOGIN_CANCELLED_MESSAGE)
            self.assertEqual(failures, [])
            self.assertFalse(window.ui_state["store_login_active"])
            self.assertIn("cancel", window.status_label.text().lower())

    def test_any_other_sign_in_failure_is_still_reported(self):
        with headless_window() as window:
            failures = []
            with mock.patch.object(gui, "Worker") as worker, \
                    mock.patch.object(window, "error_box",
                                      side_effect=lambda *a: failures.append(a)):
                window._link_store_account()
                failed = worker.return_value.failed.connect.call_args[0][0]
                failed("Microsoft would not")
            self.assertTrue(failures)


class RefusedStoreSessionTests(unittest.TestCase):
    """#512: "Open the account menu, sign out of the Microsoft Store account
    (Download Minecraft), sign in again" -- and that row had no Sign out. The
    launcher signs a session Microsoft refused out itself; the row then says
    so and offers the sign-in in its place."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    @staticmethod
    @contextmanager
    def _window():
        """A window, once the launcher has signed out a session Microsoft
        refused (bol.xodus._drop_refused_session)."""
        with headless_window() as window:
            xodus._SESSION["refused"] = True
            yield window

    def test_the_download_row_offers_to_sign_in_again(self):
        for linked in (False, True):
            # True: the launcher's own sign-out failed.
            with self.subTest(linked=linked), self._window() as window, \
                    mock.patch.object(gui, "msa_gamertag", return_value="W"), \
                    mock.patch.object(xodus, "signed_in",
                                      return_value=linked):
                window._refresh_account_row("in")
                row = _menu(window).download
                self.assertEqual(row.status.text(),
                                 gui.tr("Microsoft refused the saved sign-in"))
                self.assertFalse(row.button.isHidden())
                self.assertEqual(row.button.text(), gui.tr("Sign in again"))
                # Not "Not owned": the account owns the game.
                self.assertEqual(window.acct_sub_label.text(),
                                 gui.tr("Sign in again"))
                self.assertNotIn(window.theme.green,
                                 window.acct_dot.styleSheet())

    def test_even_with_no_one_signed_in_to_play_online(self):
        with self._window() as window, \
                mock.patch.object(xodus, "signed_in", return_value=False):
            row = _menu(window).download
            self.assertEqual(row.button.text(), gui.tr("Sign in again"))
            self.assertFalse(row.button.isHidden())

    def test_sign_in_again_signs_out_what_is_left_first(self):
        with self._window() as window, \
                mock.patch.object(window, "_link_shared_store_account") as link, \
                mock.patch.object(window, "_link_store_account") as plain:
            window.store_click()
        link.assert_called_once_with()
        plain.assert_not_called()

    def test_a_signed_in_row_is_back_once_the_sign_in_ends_it(self):
        with self._window() as window, \
                mock.patch.object(xodus, "signed_in", return_value=True):
            xodus._SESSION["refused"] = False
            row = _menu(window).download
            self.assertNotEqual(row.status.text(),
                                gui.tr("Microsoft refused the saved sign-in"))

    def test_play_offers_the_sign_in_that_replaces_it(self):
        worker = gui.LaunchWorker({"edition": {"id": "release"}, "tag": "1.0"})
        seen = {"failed": [], "fixable": [], "offer": []}
        worker.failed.connect(seen["failed"].append)
        worker.fixable_failure.connect(seen["fixable"].append)
        worker.needs_store_signin.connect(seen["offer"].append)
        with mock.patch.object(
                gui, "setup_or_join",
                side_effect=xodus.SessionRefused("signed it out")):
            worker.run()
        self.assertEqual(seen, {"failed": [], "fixable": [],
                                "offer": ["signed it out"]})

    def test_the_menu_is_redrawn_when_play_asks_for_it(self):
        with self._window() as window, \
                mock.patch.object(xodus, "signed_in", return_value=False), \
                mock.patch.object(window, "_offer_store_account_link",
                                  return_value=False):
            window._store_signin_needed("signed it out")
            self.assertEqual(window.accounts_menu.download.button.text(),
                             gui.tr("Sign in again"))
