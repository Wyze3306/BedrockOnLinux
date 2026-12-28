"""A saved sign-in that Microsoft refuses is a sign-in to redo (#506).

xodus-cli xbl-ticket answers a SOAP fault from login.live.com when the
account session saved on the computer expired or was ended. The launcher
read that as "Cannot reach Xbox Live", told the player to check a network
that worked, and logged nothing, so the report could not say why. PLAY with
a refused sign-in started the game offline without a word.
"""
# SPDX-License-Identifier: MIT

import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bol import auth


class RefusedSavedSessionTests(unittest.TestCase):
    """xodus-cli xbl-ticket: Microsoft answered, and refused (#506)."""

    def _tickets(self, returncode, stderr):
        done = subprocess.CompletedProcess([], returncode, "", stderr)
        with tempfile.TemporaryDirectory() as td:
            binary = Path(td) / "xodus-cli"
            binary.write_text("")
            with mock.patch.object(auth, "XODUS_BIN", binary), \
                    mock.patch.object(auth, "_xodus_xbl_env",
                                      return_value={}), \
                    mock.patch.object(auth.subprocess, "run",
                                      return_value=done), \
                    mock.patch.object(auth.time, "sleep"), \
                    mock.patch.object(auth, "warn") as warned:
                return auth._xodus_xbl_tickets(), warned

    def test_a_fault_is_a_refused_sign_in_not_a_dead_network(self):
        (tickets, error), warned = self._tickets(
            1, "login.live.com returned fault: Fault { code: \"S:Sender\", "
               "reason: \"Authentication Failure\" }\n")
        self.assertEqual((tickets, error), (None, "invalid_grant"))
        self.assertIn("refused", warned.call_args[0][0])

    def test_a_sign_in_that_left_no_session_says_what_is_missing(self):
        # #554: the log had "invalid_grant" alone, for a session the sign-in
        # had never written.
        with mock.patch.object(auth, "info") as told:
            (tickets, error), warned = self._tickets(
                1, "not logged in: user STS token missing (not found)\n")
        self.assertEqual((tickets, error), (None, "invalid_grant"))
        warned.assert_not_called()
        self.assertIn("user STS token missing", told.call_args[0][0])

    def test_no_answer_is_still_no_answer(self):
        with self.assertRaises(RuntimeError):
            self._tickets(1, "exchange_user_token failed: error sending "
                             "request for url (https://login.live.com/"
                             "RST2.srf)\n")


class TicketsOverAnUnsteadyConnectionTests(unittest.TestCase):
    """xodus-cli xbl-ticket is the first thing PLAY asks Microsoft."""

    # As #422 had it, from a connection that came and went.
    CUT = ("device token exchange failed: Error making a request "
           "reqwest::Error { kind: Request, url: "
           "\"https://login.live.com/RST2.srf\", source: hyper_util::client::"
           "legacy::Error(Connect, ConnectError(\"dns error\", Custom { kind: "
           "Uncategorized, error: \"failed to lookup address information: "
           "Temporary failure in name resolution\" })) }\n")
    TICKETS = '{"user_token": "ut", "device_rps": "dr"}'

    def _ask(self, *answers, took=0.1):
        """What the tickets come to when xodus-cli gives ``answers`` in turn,
        each after ``took`` seconds."""
        clock = [0.0]
        answers = list(answers)
        self.steps = []

        def run(argv, **_kw):
            self.steps.append(argv[1])
            clock[0] += took
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            code, out, err = answer
            return subprocess.CompletedProcess(argv, code, out, err)

        with tempfile.TemporaryDirectory() as td:
            binary = Path(td) / "xodus-cli"
            binary.write_text("")
            with mock.patch.object(auth, "XODUS_BIN", binary), \
                    mock.patch.object(
                        auth, "_xodus_xbl_env",
                        side_effect=lambda: self.steps.append("env") or {}), \
                    mock.patch.object(
                        auth.proxy, "leave_dead_guess",
                        side_effect=lambda: self.steps.append("proxy")), \
                    mock.patch.object(auth.subprocess, "run", run), \
                    mock.patch.object(auth.time, "monotonic",
                                      lambda: clock[0]), \
                    mock.patch.object(auth.time, "sleep") as self.slept, \
                    mock.patch.object(auth, "info"), \
                    mock.patch.object(auth, "warn"):
                return auth._xodus_xbl_tickets()

    def _asked(self):
        return self.steps.count("xbl-ticket")

    def test_a_connection_that_failed_once_is_tried_again(self):
        tickets, error = self._ask((1, "", self.CUT), (0, self.TICKETS, ""))
        self.assertIsNone(error)
        self.assertEqual(tickets["user_token"], "ut")
        self.slept.assert_called_once()

    def test_it_is_tried_twice_and_no_more(self):
        with self.assertRaisesRegex(RuntimeError, "dns error"):
            self._ask((1, "", self.CUT), (1, "", self.CUT))
        self.assertEqual(self._asked(), 2)

    def test_one_that_took_long_to_fail_is_not_tried_again(self):
        # PLAY waits for this, and the next one would take as long.
        with self.assertRaises(RuntimeError):
            self._ask((1, "", self.CUT), took=20)
        self.assertEqual(self._asked(), 1)
        with self.assertRaises(subprocess.TimeoutExpired):
            self._ask(subprocess.TimeoutExpired("xodus-cli", 30))
        self.assertEqual(self._asked(), 1)

    def test_an_answer_of_microsofts_is_not_asked_for_twice(self):
        for said in ("login.live.com returned fault: Fault\n",
                     "not logged in: user missing (entry not found)\n"):
            with self.subTest(said):
                self.assertEqual(self._ask((1, "", said)),
                                 (None, "invalid_grant"))
                self.assertEqual(self._asked(), 1)

    def test_a_dead_guessed_proxy_is_gone_before_the_first_request(self):
        # Only a sign-in window looked (#584): with the account already
        # linked, PLAY and the start check went through it again after every
        # start of the launcher.
        self._ask((0, self.TICKETS, ""))
        self.assertEqual(self.steps, ["proxy", "env", "xbl-ticket"])


class StartCheckGuiTests(unittest.TestCase):
    """The launcher's start check and PLAY, in the window."""

    @classmethod
    def setUpClass(cls):
        from tests.guiharness import qt_app
        qt_app()

    def _warm(self, window, **refresh):
        from bol import gui
        with mock.patch("bol.auth.msa_session_snapshot",
                        return_value=({"refresh_token": "xodus-xbl"},
                                      "epoch")), \
                mock.patch("bol.auth.msa_refresh_result", **refresh), \
                mock.patch("bol.auth.account_epoch_is_current",
                           return_value=True), \
                mock.patch.object(gui, "warn") as warned, \
                mock.patch.object(gui.threading, "Thread") as thread:
            thread.side_effect = lambda target, daemon=None: SimpleNamespace(
                start=target)
            window._refresh_account_row("in")
            window._warm_xbox_preauth()
        return [call.args[0] for call in warned.call_args_list]

    def test_a_failed_check_is_in_the_activity_log(self):
        from tests.guiharness import headless_window
        cause = ("device token exchange failed: dns error: failed to lookup "
                 "address information")
        with headless_window() as window:
            said = self._warm(window, side_effect=RuntimeError(cause))
            self.assertEqual(window._acct_health, "unreachable")
        self.assertTrue(any(cause in line for line in said), said)

    def test_a_refused_check_is_in_the_activity_log(self):
        from tests.guiharness import headless_window
        with headless_window() as window:
            said = self._warm(window, return_value=(None, "invalid_grant"))
            self.assertEqual(window._acct_mode, "relink")
        self.assertTrue(any("no longer accepts" in line for line in said),
                        said)

    def _dialog(self, window, ask):
        """(title, text) of the one dialog ``ask`` opens."""
        from bol import gui
        shown = []

        def answer(box):
            shown.append((box.windowTitle(), "\n".join(
                label.text() for label in box.findChildren(gui.QLabel))))
            return 0
        with mock.patch.object(gui.OreMessageBox, "exec", answer), \
                mock.patch.object(
                    window, "error_box",
                    side_effect=lambda *said: shown.append(said)):
            ask()
        self.assertEqual(len(shown), 1)
        return shown[0]

    def test_an_outage_is_not_said_as_the_players_connection(self):
        """#543, #545: "Cannot reach Xbox Live -- check network or proxy"
        while Microsoft's own page had Xbox Live down."""
        from bol import xboxstatus
        from tests.guiharness import headless_window
        incident = xboxstatus.Incident(4667, "2026-12-22 10:30 UTC")
        failures = (
            dict(side_effect=RuntimeError("operation timed out")),
            dict(return_value=(None, "server_error")))
        for refresh in failures:
            with self.subTest(refresh=refresh), \
                    mock.patch.object(xboxstatus, "_ask",
                                      return_value=incident), \
                    headless_window() as window:
                xboxstatus.forget()
                self._warm(window, **refresh)
                self.assertEqual(window._acct_mode, "out", "still linked")
                _dot, status, action, _danger = window._online_state()
                self.assertIn("Microsoft reports an outage", status)
                self.assertIn("stays linked", status)
                self.assertEqual(action, "Retry")
                self.assertEqual(window.acct_sub_label.text(),
                                 "Xbox outage")
                title, text = self._dialog(
                    window, window._offer_unreachable_xbox_action)
                self.assertEqual(title, "Xbox Live is down")
                self.assertIn("not your connection", text)
                self.assertIn("If you launch now", text)
                self.assertNotIn("proxy", text)
                # PLAY's Retry, and Xbox Live still down.
                window.ui_state["play_after_signin"] = True
                title, text = self._dialog(
                    window, lambda: self._warm(window, **refresh))
                self.assertEqual(title, "Xbox Live is down")
                self.assertNotIn("proxy", text)

    def test_the_menu_shows_a_long_status_to_its_end(self):
        from PySide6.QtCore import QCoreApplication

        from tests.guiharness import headless_window
        with headless_window() as window:
            window._refresh_account_row("in")
            # As in the window, where the menu is its narrowest.
            window.acct_card.resize(206, 60)
            window.open_accounts_menu()
            self.assertEqual(window.accounts_menu.width(), 360)
            row = window.accounts_menu.online.status
            for status in (
                    window._on_xbox_outage,
                    lambda: window._on_auth_unreachable(
                        "device token exchange failed: dns error: failed to "
                        "lookup address information: Name or service not "
                        "known")):
                # As after Retry, which leaves the menu open.
                window._acct_health = "checking"
                window._refresh_accounts()
                status()
                QCoreApplication.processEvents()
                self.assertGreaterEqual(
                    row.height(), row.heightForWidth(row.width()),
                    row.text())
            # Whatever the font: one of these ends within the two pixels the
            # border takes from the menu's width.
            for reason in ("i" * length + end for length in range(10, 40)
                           for end in (" end", " w", " send", " mm", " l")):
                window._on_auth_unreachable(reason)
                QCoreApplication.processEvents()
                self.assertGreaterEqual(
                    row.height(), row.heightForWidth(row.width()),
                    row.text())
            window.accounts_menu.hide()

    def test_the_pre_auths_own_finding_is_what_the_card_says(self):
        from bol import xboxstatus
        from tests.guiharness import headless_window
        fresh = ({"refresh_token": "xodus-xbl", "access_token": "a"}, None)
        for category, outage in (("outage", True), ("network", False)):
            # Asked by the pre-auth, which knows what an outage explains.
            with self.subTest(category), \
                    mock.patch.object(xboxstatus, "_ask") as asked, \
                    mock.patch("bol.auth.msa_save_for_account_epoch",
                               return_value=True), \
                    mock.patch("bol.auth.xbl_preauth", return_value=False), \
                    mock.patch("bol.auth.xbl_preauth_diagnostic",
                               return_value={"category": category,
                                             "message": "the reason"}), \
                    headless_window() as window:
                self._warm(window, return_value=fresh)
                self.assertEqual(window._acct_health, "unreachable")
                self.assertEqual(window._acct_outage, outage)
                self.assertEqual("the reason" in window._online_state()[1],
                                 not outage)
                asked.assert_not_called()

    def test_after_the_outage_the_card_says_what_fails_then(self):
        from tests.guiharness import headless_window
        with headless_window() as window:
            window._refresh_account_row("in")
            window._on_xbox_outage()
            window._on_auth_unreachable("dns error")
            self.assertIn("dns error", window._online_state()[1])
            self.assertEqual(window.acct_sub_label.text(),
                             "Connection error")

    def _play(self, choice, **settings):
        from bol import gui
        from tests.guiharness import headless_window
        with headless_window(**settings) as window:
            window._refresh_account_row("refused")
            with mock.patch.object(gui, "msa_signed_in", return_value=True), \
                    mock.patch.object(window, "_offer_sign_in_again",
                                      return_value=choice) as offer, \
                    mock.patch.object(window, "acct_click") as click:
                settled = window._online_sign_in_settled()
                resumes = window.ui_state.get("play_after_signin", False)
            return settled, resumes, offer.called, click.called

    def test_play_with_a_refused_sign_in_offers_a_new_one(self):
        settled, resumes, offered, clicked = self._play("signin")
        self.assertFalse(settled, "PLAY waits for the new sign-in")
        self.assertTrue(offered)
        self.assertTrue(clicked)
        self.assertTrue(resumes, "and goes on once it is done")

    def test_offline_is_still_a_choice(self):
        settled, resumes, offered, clicked = self._play("play")
        self.assertTrue(settled)
        self.assertTrue(offered)
        self.assertFalse(clicked)
        self.assertFalse(resumes)

    def test_a_player_who_turned_the_warning_off_is_not_asked(self):
        settled, _resumes, offered, clicked = self._play(
            "signin", warn_offline_play=False)
        self.assertTrue(settled)
        self.assertFalse(offered)
        self.assertFalse(clicked)

    def test_the_offer_says_what_happened(self):
        from bol import gui
        text = gui.refused_sign_in_explainer()
        self.assertIn("no longer accepts", text)
        self.assertIn("nothing your account owns is lost", text)


if __name__ == "__main__":
    unittest.main()
