"""A connection that failed, said in plain words naming the host
(bol.neterrors), instead of "<urlopen error [Errno -3] …>"."""
# SPDX-License-Identifier: MIT

import errno
import http.client
import inspect
import socket
import unittest
import urllib.error
from unittest import mock

from bol import i18n, log, mods, neterrors, util
from bol.log import BolError
from bol.xodus import XodusError


def _noted(error, url="https://api.github.com/repos/x/y/releases"):
    return neterrors.note_host(error, url)


def _resolve_failed():
    return urllib.error.URLError(socket.gaierror(
        socket.EAI_AGAIN, "Temporary failure in name resolution"))


class UnreachableTests(unittest.TestCase):

    def test_each_failure_is_one_sentence_naming_the_host(self):
        cases = [
            (_resolve_failed(),
             "api.github.com could not be found, so this computer looks "
             "offline."),
            (urllib.error.URLError(OSError(errno.ENETUNREACH,
                                           "Network is unreachable")),
             "This computer has no network connection, so api.github.com "
             "could not be reached."),
            (urllib.error.URLError(OSError(errno.EHOSTUNREACH,
                                           "No route to host")),
             "This computer has no network connection, so api.github.com "
             "could not be reached."),
            (urllib.error.URLError(socket.timeout("timed out")),
             "api.github.com did not answer in time."),
            (TimeoutError("The read operation timed out"),
             "api.github.com did not answer in time."),
            (urllib.error.URLError(ConnectionRefusedError(
                errno.ECONNREFUSED, "Connection refused")),
             "api.github.com refused the connection."),
            (http.client.RemoteDisconnected(
                "Remote end closed connection without response"),
             "The connection to api.github.com was cut."),
            (ConnectionResetError(errno.ECONNRESET, "Connection reset by "
                                                    "peer"),
             "The connection to api.github.com was cut."),
        ]
        for error, said in cases:
            with self.subTest(error=repr(error)):
                self.assertEqual(neterrors.unreachable(_noted(error)), said)

    def test_what_is_not_a_failed_connection_is_left_alone(self):
        answered = urllib.error.HTTPError(
            "https://api.github.com/x", 404, "Not Found", {}, None)
        for error in (answered, ValueError("Expecting value"),
                      OSError(errno.ENOSPC, "No space left on device"),
                      urllib.error.URLError("unknown url type: ftp")):
            with self.subTest(error=repr(error)):
                self.assertIsNone(neterrors.unreachable(_noted(error)))

    def test_no_host_known_is_no_sentence_unless_one_is_given(self):
        self.assertIsNone(neterrors.unreachable(_resolve_failed()))
        self.assertEqual(
            neterrors.unreachable(_resolve_failed(), "levimc.org"),
            "levimc.org could not be found, so this computer looks offline.")

    def test_an_error_raised_from_it_is_said_the_same(self):
        try:
            try:
                raise _noted(_resolve_failed(),
                             "https://raw.githubusercontent.com/gdk.json")
            except Exception as exc:
                raise XodusError("Could not read the list of Minecraft "
                                 f"builds ({exc}).") from exc
        except XodusError as wrapped:
            self.assertEqual(
                neterrors.unreachable(wrapped),
                "raw.githubusercontent.com could not be found, so this "
                "computer looks offline.")

    def test_the_sentence_is_in_the_players_language(self):
        i18n.set_language("fr")
        try:
            said = neterrors.unreachable(_noted(_resolve_failed()))
        finally:
            i18n.set_language("en")
        self.assertEqual(
            said, "api.github.com est introuvable : cet ordinateur semble "
                  "hors ligne.")


class FetchersNoteTheHostTests(unittest.TestCase):

    def test_http_json_and_the_mods_catalogue_name_where_they_went(self):
        fetches = [
            (lambda: util.http_json("https://api.github.com/repos/a/b"),
             "api.github.com"),
            (lambda: mods._get("https://levimc.org/api/v4/mods/index.json"),
             "levimc.org"),
        ]
        for fetch, host in fetches:
            with self.subTest(host=host), \
                    mock.patch("urllib.request.urlopen",
                               side_effect=_resolve_failed()):
                with self.assertRaises(urllib.error.URLError) as raised:
                    fetch()
                # The same error as ever, for the callers that test it.
                self.assertIn("urlopen error", str(raised.exception))
                self.assertEqual(
                    neterrors.unreachable(raised.exception),
                    f"{host} could not be found, so this computer looks "
                    "offline.")


class BusyTests(unittest.TestCase):
    """A server that is there and cannot serve for now (#499)."""

    def _http(self, code, url="https://github.com/x/y/releases/download/a"):
        return urllib.error.HTTPError(url, code, "Busy", {}, None)

    def test_a_busy_server_is_named_and_waited_for(self):
        for code in (429, 500, 502, 503, 504):
            with self.subTest(code=code):
                self.assertEqual(
                    neterrors.busy(self._http(code)),
                    f"github.com is busy right now (HTTP {code}). Nothing is "
                    "wrong on this computer: try again later.")

    def test_without_a_host_the_server_is_busy(self):
        self.assertEqual(
            neterrors.busy(self._http(503, url=None)),
            "The server is busy right now (HTTP 503). Nothing is wrong on "
            "this computer: try again later.")

    def test_any_other_answer_is_not_busy(self):
        for error in (self._http(404), self._http(403), _resolve_failed(),
                      ValueError("x")):
            with self.subTest(error=error):
                self.assertIsNone(neterrors.busy(error))

    def test_said_plainly_says_it(self):
        def fetch():
            raise self._http(503)

        with mock.patch.object(log, "_LOG_SINK", lambda _line: None), \
                mock.patch.object(log, "_print"):
            with self.assertRaises(BolError) as raised:
                neterrors.said_plainly(fetch)()
        self.assertIn("github.com is busy right now (HTTP 503)",
                      str(raised.exception))

    def test_a_download_that_ended_on_one_says_it(self):
        # util.download's last error, as PLAY shows it.
        self.assertEqual(
            util.download_failure_reason(
                "HTTP Error 503: Service Unavailable", "github.com"),
            "github.com is busy right now (HTTP error 503), so try again "
            "later")
        self.assertEqual(
            util.download_failure_reason("HTTP Error 404: Not Found",
                                         "github.com"),
            "github.com answered with HTTP error 404")


class SaidPlainlyTests(unittest.TestCase):

    def test_a_failed_connection_is_raised_in_words_and_logged_raw(self):
        lines = []

        def fetch():
            raise _noted(_resolve_failed())

        with mock.patch.object(log, "_LOG_SINK", lines.append), \
                mock.patch.object(log, "_print"):
            with self.assertRaises(BolError) as raised:
                neterrors.said_plainly(fetch)()
        self.assertEqual(str(raised.exception),
                         "api.github.com could not be found, so this "
                         "computer looks offline.")
        self.assertEqual(len(lines), 1)
        self.assertIn("api.github.com", lines[0])
        self.assertIn("Temporary failure in name resolution", lines[0])

    def test_any_other_error_goes_through_as_it_was(self):
        def broken():
            raise ValueError("Expecting value: line 1 column 1")

        with self.assertRaises(ValueError):
            neterrors.said_plainly(broken)()
        self.assertEqual(neterrors.said_plainly(lambda: 7)(), 7)

    def test_the_worker_still_sees_the_arguments_it_can_pass(self):
        # bol.gui.Worker hands `progress` only to what takes it.
        def takes(ignore_cache=False):
            return ignore_cache

        wrapped = neterrors.said_plainly(takes)
        self.assertEqual(list(inspect.signature(wrapped).parameters),
                         ["ignore_cache"])
        self.assertTrue(wrapped(ignore_cache=True))


if __name__ == "__main__":
    unittest.main()
