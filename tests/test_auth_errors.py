"""Regression tests for actionable, credential-free Xbox auth failures."""
# SPDX-License-Identifier: MIT

import http.client
import json
import socket
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from bol import auth


class _Response:
    def __init__(self, status, payload):
        self.status = status
        self._payload = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self._payload


def _http_error(status, headers=None, body=b""):
    """What urlopen raises for ``status``; a ``body`` that is an exception is
    what reading the error page raises."""
    error = urllib.error.HTTPError("https://device.auth.xboxlive.com/",
                                   status, "", headers or {}, None)
    error.read = mock.Mock(
        side_effect=body if isinstance(body, BaseException) else [body] * 3)
    return error


class MsaRefreshResultTests(unittest.TestCase):
    def test_invalid_grant_is_preserved_for_the_gui(self):
        with mock.patch.object(auth, "http_post_form", return_value={
                "error": "invalid_grant",
                "error_description": "refresh token was revoked",
        }):
            self.assertEqual(auth.msa_refresh_result("old"),
                             (None, "invalid_grant"))

    def test_success_keeps_the_rotated_refresh_token(self):
        response = {"access_token": "access", "refresh_token": "new"}
        with mock.patch.object(auth, "http_post_form",
                               return_value=response):
            self.assertEqual(auth.msa_refresh_result("old"),
                             (response, None))


class PreauthFailureDiagnosticTests(unittest.TestCase):
    access_secret = "msa-access-token-must-not-leak"
    response_secret = "xbox-response-token-must-not-leak"

    def run_failure(self, urlopen_effect):
        warnings = []
        urlopen = mock.Mock()
        if isinstance(urlopen_effect, BaseException):
            urlopen.side_effect = urlopen_effect
        elif isinstance(urlopen_effect, (list, tuple)):
            urlopen.side_effect = urlopen_effect
        else:
            urlopen.return_value = urlopen_effect
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with mock.patch.object(auth, "DATA", root), \
                    mock.patch("urllib.request.urlopen", urlopen), \
                    mock.patch.object(auth, "warn",
                                      side_effect=lambda text:
                                      warnings.append(str(text))), \
                    mock.patch.object(auth, "info"), \
                    mock.patch.object(auth, "ok"):
                self.assertFalse(auth.xbl_preauth(self.access_secret))
        diagnostic = auth.xbl_preauth_diagnostic()
        self.assertIsNotNone(diagnostic)
        visible = json.dumps({
            "diagnostic": diagnostic,
            "message": auth.xbl_preauth_error_message(),
            "warnings": warnings,
        })
        self.assertNotIn(self.access_secret, visible)
        self.assertNotIn(self.response_secret, visible)
        return diagnostic

    def test_network_exception_is_sanitized_and_actionable(self):
        diagnostic = self.run_failure(
            OSError("timeout while sending " + self.response_secret))

        self.assertEqual(diagnostic["stage"], "device-auth")
        self.assertEqual(diagnostic["category"], "network")
        self.assertNotIn("http_status", diagnostic)
        self.assertIn("DNS", auth.xbl_preauth_error_message())

    def test_the_log_says_what_the_connection_died_of(self):
        """"network error" was all #543 and #545 had: the same words for a
        resolver that is down and an Xbox Live that hangs."""
        for error, said in (
                (TimeoutError("The read operation timed out"), "timed out"),
                (urllib.error.URLError(ConnectionRefusedError(
                    111, "Connection refused")), "refused"),
                (ValueError(self.response_secret), "ValueError")):
            with self.subTest(said):
                line = auth._network_error(error, "device.auth.xboxlive.com")
                self.assertTrue(line.startswith("(network error: "), line)
                self.assertIn(said, line)
                self.assertNotIn(self.response_secret, line)

    def test_a_busy_xbox_live_is_not_an_unreachable_one(self):
        """#545: HTTP 503 read as "could not be reached. Check DNS, VPN"."""
        with mock.patch.object(auth.time, "sleep"):
            diagnostic = self.run_failure(
                [_http_error(503) for _ in range(3)])
        self.assertEqual(diagnostic["category"], "busy")
        self.assertEqual(diagnostic["http_status"], 503)
        message = auth.xbl_preauth_error_message()
        self.assertIn("answered", message)
        self.assertNotIn("DNS", message)

    def test_missing_xbox_profile_is_an_account_failure(self):
        expiry = "2999-01-01T00:00:00Z"
        failure = {
            "XErr": 2148916233,
            "Token": self.response_secret,
            "Message": "private " + self.access_secret,
        }
        diagnostic = self.run_failure([
            _Response(200, {"Token": "device", "NotAfter": expiry}),
            *[_Response(401, failure) for _ in range(6)],
        ])

        self.assertEqual(diagnostic, {
            "stage": "user-auth",
            "category": "account",
            "message": auth._XBL_PREAUTH_MESSAGES["account"],
            "http_status": 401,
            "error_code": 2148916233,
        })
        self.assertIn("Xbox profile", auth.xbl_preauth_error_message())

    def test_rejections_name_their_xerr_in_the_log_and_the_message(self):
        """Every account problem reads "HTTP 401" alone; the XErr is what
        tells a missing profile from a suspension or an unserved region."""

        expiry = "2999-01-01T00:00:00Z"
        warnings = []
        with tempfile.TemporaryDirectory() as td:
            urlopen = mock.Mock(side_effect=[
                _Response(200, {"Token": "device", "NotAfter": expiry}),
                _Response(200, {"Token": "user", "NotAfter": expiry}),
                *[_Response(401, {"XErr": 2148916235}) for _ in range(6)],
            ])
            with mock.patch.object(auth, "DATA", Path(td)), \
                    mock.patch("urllib.request.urlopen", urlopen), \
                    mock.patch.object(auth, "warn",
                                      side_effect=lambda text:
                                      warnings.append(str(text))), \
                    mock.patch.object(auth, "info"), \
                    mock.patch.object(auth, "ok"), \
                    mock.patch("bol.network.clock_is_unsynchronized",
                               return_value=False):
                self.assertFalse(auth.xbl_preauth(self.access_secret))
                message = auth.xbl_preauth_error_message()

        self.assertIn(
            "xbl_preauth: xsts-achievements HTTP 401 (XErr 0x8015DC0B)",
            warnings)
        self.assertIn("country or region", message)
        self.assertIn("0x8015DC0B", message)
        self.assertNotIn("Xbox profile", message)

    def test_known_xerr_codes_get_their_own_advice(self):
        for code, words in ((2148916227, "suspended"),
                            (2148916229, "family settings"),
                            (2148916233, "no Xbox profile"),
                            (2148916234, "terms of use")):
            with self.subTest(code=code):
                auth._clear_xbl_preauth_diagnostic()
                auth._record_xbl_preauth_diagnostic(
                    "xsts-achievements",
                    auth._xbl_response_error(
                        _Response(401, {"XErr": code}))[0],
                    401, code)
                with mock.patch("bol.network.clock_is_unsynchronized",
                                return_value=False):
                    message = auth.xbl_preauth_error_message()
                self.assertIn(words, message)
                self.assertIn("0x%08X" % code, message)

    def test_unknown_xerr_keeps_the_generic_advice_and_names_the_code(self):
        auth._clear_xbl_preauth_diagnostic()
        self.addCleanup(auth._clear_xbl_preauth_diagnostic)
        auth._record_xbl_preauth_diagnostic(
            "xsts-achievements", "account", 401, 2148916299)
        with mock.patch("bol.network.clock_is_unsynchronized",
                        return_value=False):
            message = auth.xbl_preauth_error_message()
        self.assertTrue(message.startswith(
            auth._XBL_PREAUTH_MESSAGES["account"]))
        self.assertIn("0x8015DC4B", message)

    def test_child_account_error_gets_age_family_guidance(self):
        expiry = "2999-01-01T00:00:00Z"
        failure = {
            "XErr": "2148916238",
            "Token": self.response_secret,
        }
        diagnostic = self.run_failure([
            _Response(200, {"Token": "device", "NotAfter": expiry}),
            _Response(200, {"Token": "user", "NotAfter": expiry}),
            *[_Response(403, failure) for _ in range(6)],
        ])

        self.assertEqual(diagnostic["stage"], "xsts-achievements")
        self.assertEqual(diagnostic["category"], "age")
        self.assertEqual(diagnostic["http_status"], 403)
        self.assertEqual(diagnostic["error_code"], 2148916238)
        self.assertIn("family", auth.xbl_preauth_error_message())

    def test_unreachable_token_refresh_is_reported_as_a_network_failure(self):
        """Being offline must not read as 'Xbox Live rejected this account'."""

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(auth, "DATA", Path(td)), \
                    mock.patch.object(auth, "warn"), \
                    mock.patch.object(auth, "info"), \
                    mock.patch.object(auth, "ok"):
                self.assertFalse(
                    auth.xbl_preauth("", refresh_unreachable=True))

        diagnostic = auth.xbl_preauth_diagnostic()
        self.assertEqual(diagnostic["stage"], "microsoft-token")
        self.assertEqual(diagnostic["category"], "network")
        self.assertIn("Internet connection", auth.xbl_preauth_error_message())

    def test_a_rejected_token_asks_for_a_new_sign_in(self):
        """Microsoft refusing the saved token is not an Xbox profile problem:
        Xbox Live was never reached (#331)."""

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(auth, "DATA", Path(td)), \
                    mock.patch.object(auth, "warn"), \
                    mock.patch.object(auth, "info"), \
                    mock.patch.object(auth, "ok"):
                self.assertFalse(auth.xbl_preauth(""))

        diagnostic = auth.xbl_preauth_diagnostic()
        self.assertEqual(diagnostic["stage"], "microsoft-token")
        self.assertEqual(diagnostic["category"], "signin")
        with mock.patch("bol.network.clock_is_unsynchronized",
                        return_value=True):
            message = auth.xbl_preauth_error_message()
        self.assertIn("Sign out in the launcher, sign in again", message)
        self.assertNotIn("Xbox profile", message)
        self.assertNotIn("clock", message)

    def test_accessor_returns_a_copy(self):
        self.run_failure(OSError("offline"))
        diagnostic = auth.xbl_preauth_diagnostic()
        diagnostic["message"] = self.response_secret

        self.assertNotEqual(
            auth.xbl_preauth_diagnostic()["message"], self.response_secret)


class SendTests(unittest.TestCase):
    """One request to Xbox Live, sent again when that can help."""

    def _send(self, outcomes, seconds=0.0):
        """(answer or error, waits, requests built) over urlopen's
        ``outcomes``, each taking ``seconds``."""
        clock = [0.0]
        waits, built = [], []

        def urlopen(_request, timeout):
            clock[0] += seconds
            outcome = outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        def build():
            built.append(1)
            return "request"

        with mock.patch("urllib.request.urlopen", side_effect=urlopen), \
                mock.patch.object(auth.time, "sleep",
                                  side_effect=waits.append), \
                mock.patch.object(auth.time, "monotonic",
                                  side_effect=lambda: clock[0]):
            try:
                result = auth._xbl_send(build)
            except OSError as exc:
                result = exc
        return result, waits, len(built)

    def test_a_status_survives_an_error_page_that_was_cut_short(self):
        for broken in (http.client.IncompleteRead(b""),
                       ConnectionResetError(104, "reset"),
                       TimeoutError("timed out")):
            with self.subTest(type(broken).__name__):
                answer, _waits, _built = self._send(
                    [_http_error(503, body=broken) for _ in range(3)])
                self.assertEqual(answer.status_code, 503)

    def test_a_busy_answer_is_asked_again(self):
        for status in (429, 500, 502, 503, 504):
            answer, waits, built = self._send(
                [_http_error(status), _Response(200, {"Token": "t"})])
            self.assertEqual(answer.status_code, 200, status)
            self.assertEqual(waits, [1])
            self.assertEqual(built, 2, "signed anew, for its own time")

    def test_it_gives_up_after_two_retries(self):
        answer, waits, built = self._send([_http_error(503)] * 4)
        self.assertEqual(answer.status_code, 503)
        self.assertEqual((waits, built), ([1, 3], 3))

    def test_a_refusal_is_an_answer(self):
        for status in (400, 401, 403, 404):
            answer, waits, built = self._send([_http_error(status)])
            self.assertEqual(answer.status_code, status)
            self.assertEqual((waits, built), ([], 1))

    def test_the_wait_xbox_live_asks_for_is_kept(self):
        _answer, waits, _built = self._send(
            [_http_error(429, {"Retry-After": "4"}),
             _Response(200, {})])
        self.assertEqual(waits, [4])
        # Longer than PLAY can hold the player for: told now.
        answer, waits, built = self._send(
            [_http_error(429, {"Retry-After": "120"})])
        self.assertEqual(answer.status_code, 429)
        self.assertEqual((waits, built), ([], 1))
        # Its other form, a date, is no number of seconds.
        _answer, waits, _built = self._send(
            [_http_error(503, {"Retry-After":
                               "Tue, 22 Dec 2026 11:00:00 GMT"}),
             _Response(200, {})])
        self.assertEqual(waits, [1])

    def test_a_cut_connection_is_tried_again(self):
        for error in (http.client.RemoteDisconnected("closed"),
                      urllib.error.URLError(
                          ConnectionResetError(104, "reset"))):
            answer, waits, _built = self._send([error, _Response(200, {})])
            self.assertEqual(answer.status_code, 200)
            self.assertEqual(waits, [1])

    def test_what_another_try_cannot_help_is_not_tried_again(self):
        for error in (TimeoutError("timed out"),
                      urllib.error.URLError(ConnectionRefusedError()),
                      urllib.error.URLError(socket.gaierror(-3, "dns"))):
            result, waits, built = self._send([error])
            self.assertIs(result, error)
            self.assertEqual((waits, built), ([], 1))

    def test_a_slow_failure_does_not_hold_play_up(self):
        answer, waits, built = self._send([_http_error(503)], seconds=14)
        self.assertEqual(answer.status_code, 503)
        self.assertEqual((waits, built), ([], 1))


class ClockSkewGuidanceTests(unittest.TestCase):
    """A drifted clock is rejected exactly like an unusable Xbox account."""

    def setUp(self):
        auth._clear_xbl_preauth_diagnostic()
        self.addCleanup(auth._clear_xbl_preauth_diagnostic)

    @staticmethod
    def _message(category, unsynchronized):
        auth._record_xbl_preauth_diagnostic("user-auth", category)
        with mock.patch("bol.network.clock_is_unsynchronized",
                        return_value=unsynchronized):
            return auth.xbl_preauth_error_message()

    def test_account_rejection_names_the_clock_when_it_is_adrift(self):
        message = self._message("account", True)

        self.assertIn("Xbox profile", message)
        self.assertIn("clock", message)
        self.assertIn("timedatectl set-ntp true", message)

    def test_no_clock_advice_when_the_clock_is_fine(self):
        message = self._message("account", False)

        self.assertIn("Xbox profile", message)
        self.assertNotIn("clock", message)

    def test_network_failures_keep_their_own_advice(self):
        """A dead network is not a clock problem, however adrift the clock."""

        message = self._message("network", True)

        self.assertIn("DNS", message)
        self.assertNotIn("clock", message)

    def test_a_failing_clock_probe_never_breaks_the_message(self):
        auth._record_xbl_preauth_diagnostic("user-auth", "account")
        with mock.patch("bol.network.clock_is_unsynchronized",
                        side_effect=OSError("no timedatectl")):
            self.assertIn("Xbox profile", auth.xbl_preauth_error_message())


if __name__ == "__main__":
    unittest.main()
