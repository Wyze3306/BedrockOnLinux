"""Microsoft's status page, asked whose side a failed sign-in is on (#543)."""
# SPDX-License-Identifier: MIT

import contextlib
import copy
import io
import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from bol import auth, gamesetup, launch, network, xboxstatus, xodus

# The page as it is, before conftest.py keeps the suite from asking it.
_REAL_ASK = xboxstatus._ask

# What the page answered on 2026-12-22, cut down to two of its scenarios.
OUTAGE = {
    "Status": {"Overall": {"State": "Impacted", "Id": 2}},
    "CoreServices": [{
        "Id": 22, "Name": "Store & subscriptions",
        "Status": {"Name": "None", "Id": 1},
        "Scenarios": [{
            "Id": 35045, "Status": {"Name": "None", "Id": 1},
            "Name": "Buying content", "Incidents": []}],
    }, {
        "Id": 23, "Name": "Account & profile",
        "Status": {"Name": "Impacted", "Id": 2},
        "Scenarios": [{
            "Id": 35048, "Status": {"Name": "Impacted", "Id": 2},
            "Name": "Sign-in",
            "Incidents": [{
                "Id": 4667, "Begin": "2026-12-22T10:30:00.0000000+00:00",
                "End": None, "EstimatedEndTime": None,
                "Stage": {"Id": 4, "Message":
                          "We're close to resolving the issue"},
                "ImpactedDevices": [1, 2, 8, 11, 12, 13, 14, 15, 16],
                "Status": {"Name": "Impacted", "Id": 2}}],
            "Description": "You may not be able to sign-in."}],
    }],
    "Titles": [],
}
INCIDENT = xboxstatus.Incident(4667, "2026-12-22 10:30 UTC")


def reported(incident=INCIDENT):
    """Microsoft's status page, reporting ``incident``."""
    return mock.patch.object(xboxstatus, "_ask", lambda _timeout: incident)


def changed(status=None, **incident):
    page = copy.deepcopy(OUTAGE)
    scenario = page["CoreServices"][1]["Scenarios"][0]
    scenario["Incidents"][0].update(incident)
    if status is not None:
        scenario["Status"] = status
    return page


class ReadingTests(unittest.TestCase):
    def test_an_open_sign_in_incident_is_read(self):
        self.assertEqual(xboxstatus.reported_incident(OUTAGE), INCIDENT)

    def test_a_page_that_reports_no_sign_in_incident_says_none(self):
        for name, page in {
                "all is well": changed(status={"Name": "None", "Id": 1}),
                "over": changed(End="2026-12-22T15:00:00.0000000+00:00"),
                "consoles alone": changed(ImpactedDevices=[0, 1, 13]),
                "another service": {
                    "CoreServices": [{"Scenarios": [{
                        "Id": 35045, "Status": {"Id": 2},
                        "Incidents": [{"Id": 1}]}]}]},
        }.items():
            with self.subTest(name):
                self.assertIsNone(xboxstatus.reported_incident(page))

    def test_an_answer_of_another_shape_says_none(self):
        for page in (None, [], "down", 3, {}, {"CoreServices": None},
                     {"CoreServices": ["x", {"Scenarios": "x"}]},
                     {"CoreServices": [{"Scenarios": [
                         {"Id": 35048, "Status": "Impacted",
                          "Incidents": [{}]}]}]},
                     {"CoreServices": [{"Scenarios": [
                         {"Id": 35048, "Status": {"Id": 2},
                          "Incidents": ["x", None]}]}]}):
            with self.subTest(page=page):
                self.assertIsNone(xboxstatus.reported_incident(page))

    def test_nothing_the_page_words_itself_is_repeated(self):
        said = "<b>send your password to</b> evil.example"
        page = changed(Id=said, Begin="2026-12-22T10:30:00Z" + said,
                       Stage={"Message": said})
        incident = xboxstatus.reported_incident(page)
        self.assertEqual(incident, xboxstatus.Incident(None, None))
        self.assertNotIn("evil", xboxstatus.describe(incident))
        # A date that is none, in the right shape.
        self.assertIsNone(xboxstatus.reported_incident(
            changed(Begin="2026-99-99T10:30:00Z")).since)

    def test_the_log_line_is_ascii(self):
        line = xboxstatus.describe(INCIDENT)
        self.assertIn("since 2026-12-22 10:30 UTC (incident 4667)", line)
        self.assertTrue(line.isascii())


class AskingTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(xboxstatus, "_ask", _REAL_ASK)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(xboxstatus.forget)

    def _urlopen(self, body):
        response = mock.MagicMock()
        response.__enter__.return_value.read.side_effect = \
            lambda size: body[:size]
        return mock.patch("urllib.request.urlopen", return_value=response)

    def test_the_request_says_nothing_about_the_player(self):
        with self._urlopen(json.dumps(OUTAGE).encode()) as urlopen:
            self.assertEqual(xboxstatus.sign_in_incident(), INCIDENT)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, xboxstatus.STATUS_URL)
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        self.assertEqual(set(request.headers), {"User-agent", "Accept"})
        self.assertLessEqual(urlopen.call_args.kwargs["timeout"], 5)

    def test_the_steps_that_fail_together_ask_once(self):
        with self._urlopen(json.dumps(OUTAGE).encode()) as urlopen:
            for _ in range(3):
                self.assertEqual(xboxstatus.sign_in_incident(), INCIDENT)
            self.assertEqual(urlopen.call_count, 1)
            with mock.patch.object(xboxstatus, "_KEEP_SECONDS", 0):
                xboxstatus.sign_in_incident()
            self.assertEqual(urlopen.call_count, 2, "but not for ever")

    def test_a_page_that_cannot_be_read_says_none_and_is_asked_once(self):
        for body in (b"", b"<?xml version='1.0'?><ServiceStatus/>",
                     b"\xff\xfe", b"[" * 100_000,
                     b" " * (xboxstatus._MAX_BYTES + 1) + b"{}"):
            xboxstatus.forget()
            with self.subTest(body=body[:20]), \
                    self._urlopen(body) as urlopen:
                self.assertIsNone(xboxstatus.sign_in_incident())
                self.assertIsNone(xboxstatus.sign_in_incident())
                self.assertEqual(urlopen.call_count, 1)

    def test_no_connection_says_none(self):
        with mock.patch("urllib.request.urlopen",
                        side_effect=OSError("offline")):
            self.assertIsNone(xboxstatus.sign_in_incident())

    def test_a_page_that_hangs_is_left_at_the_timeout(self):
        hold = threading.Event()
        self.addCleanup(hold.set)
        with mock.patch.object(xboxstatus, "_fetch",
                               side_effect=lambda _timeout: hold.wait(30)):
            self.assertIsNone(xboxstatus.sign_in_incident(timeout=0.05))


class PreauthOutageTests(unittest.TestCase):
    """The pre-auth's failure, put down to the outage Microsoft reports."""

    def setUp(self):
        auth._clear_xbl_preauth_diagnostic()
        self.addCleanup(auth._clear_xbl_preauth_diagnostic)

    def _fail(self, category, status=None, code=None):
        auth._clear_xbl_preauth_diagnostic()
        auth._record_xbl_preauth_diagnostic(
            "device-auth", category, status, code)
        with mock.patch.object(auth, "warn") as warned:
            auth._put_down_to_outage()
        return auth.xbl_preauth_diagnostic(), warned

    def test_a_dead_connection_during_an_outage_is_the_outage(self):
        with tempfile.TemporaryDirectory() as td, reported(), \
                mock.patch.object(auth, "DATA", Path(td)), \
                mock.patch("urllib.request.urlopen",
                           side_effect=TimeoutError("timed out")), \
                mock.patch.object(auth, "info"), \
                mock.patch.object(auth, "warn") as warned:
            self.assertFalse(auth.xbl_preauth("access"))
        diagnostic = auth.xbl_preauth_diagnostic()
        self.assertEqual(diagnostic["category"], "outage")
        self.assertEqual(diagnostic["stage"], "device-auth")
        message = auth.xbl_preauth_error_message()
        self.assertIn(auth.XBOX_OUTAGE_MARK, message)
        self.assertIn("not this computer or its connection", message)
        self.assertIn("the account stays linked", message)
        self.assertNotIn("DNS", message)
        self.assertTrue(message.isascii(), "it goes into minecraft.log")
        log = "\n".join(call.args[0] for call in warned.call_args_list)
        self.assertIn("since 2026-12-22 10:30 UTC", log)

    def test_every_failure_an_outage_looks_like(self):
        with reported():
            for category, status in (("network", None), ("busy", 503),
                                     ("service", 404), ("account", 401)):
                with self.subTest(category):
                    diagnostic, _ = self._fail(category, status)
                    self.assertEqual(diagnostic["category"], "outage")
                    self.assertEqual(diagnostic.get("http_status"), status)

    def test_a_failure_with_a_cause_of_its_own_keeps_it(self):
        with reported():
            for category, code in (("account", 2148916233),
                                   ("age", 2148916238), ("signin", None),
                                   ("local", None), ("dependency", None),
                                   ("session", None)):
                with self.subTest(category):
                    diagnostic, warned = self._fail(category, code=code)
                    self.assertEqual(diagnostic["category"], category)
                    warned.assert_not_called()

    def test_no_reported_outage_changes_nothing(self):
        diagnostic, warned = self._fail("network")
        self.assertEqual(diagnostic["category"], "network")
        self.assertIn("DNS", auth.xbl_preauth_error_message())
        warned.assert_not_called()

    def test_the_page_is_not_asked_when_the_sign_in_works(self):
        # Nor when the cached tokens carry the session through a failure.
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(auth, "DATA", Path(td)), \
                mock.patch.object(auth, "_online_preauth_problems",
                                  return_value=[]), \
                mock.patch.object(auth, "_cached_account_matches",
                                  return_value=True), \
                mock.patch.object(auth, "_store_online_preauth",
                                  return_value=True), \
                mock.patch.object(auth, "ok"), \
                mock.patch.object(auth, "info"), \
                mock.patch.object(xboxstatus, "_ask") as asked:
            self.assertTrue(auth.xbl_preauth("access"))
        asked.assert_not_called()

    def test_the_player_is_told_after_the_game(self):
        failure = launch.XboxSigninFailure(
            {"stage": "device-auth", "category": "outage"}, "down")
        self.assertTrue(failure.worth_a_notice())
        for category in ("network", "busy"):
            self.assertFalse(launch.XboxSigninFailure(
                {"category": category}, "x").worth_a_notice(), category)


class NothingIsUnlinkedTests(unittest.TestCase):
    """login.live.com says an empty fault when it refuses a session and when
    it fails. A refused session is retired; an outage must retire none."""

    FAULT = "exchange_user_token failed: login.live.com returned fault\n"
    STORE_FAULTS = (
        "Error: Exchange token supports only singular token, got Fault",
        "Error: failed to get exchange ms token",
        "Microsoft session was refused again after signing it in afresh")

    def _tickets(self):
        done = subprocess.CompletedProcess([], 1, "", self.FAULT)
        with tempfile.TemporaryDirectory() as td:
            binary = Path(td) / "xodus-cli"
            binary.write_text("")
            with mock.patch.object(auth, "XODUS_BIN", binary), \
                    mock.patch.object(auth, "_xodus_xbl_env",
                                      return_value={}), \
                    mock.patch.object(auth.subprocess, "run",
                                      return_value=done), \
                    mock.patch.object(auth, "warn"):
                return auth._xodus_xbl_tickets()

    def test_the_xbox_live_account_is_not_asked_to_sign_in_again(self):
        self.assertEqual(self._tickets(), (None, "invalid_grant"))
        xboxstatus.forget()
        with reported(), self.assertRaisesRegex(RuntimeError, "outage"):
            self._tickets()

    def test_the_download_account_is_not_signed_out(self):
        for text in self.STORE_FAULTS:
            with self.subTest(text), \
                    mock.patch.object(xodus, "_drop_refused_session") as drop:
                xboxstatus.forget()
                with self.assertRaises(xodus.NotSignedIn):
                    xodus._raise_unretryable(text)
                self.assertEqual(drop.call_count, 1)
                xboxstatus.forget()
                with reported(), \
                        self.assertRaises(xodus.XodusError) as caught:
                    xodus._raise_unretryable(text)
                self.assertNotIsInstance(caught.exception,
                                         xodus.NotSignedIn)
                self.assertIn("outage", str(caught.exception))
                self.assertEqual(drop.call_count, 1)


class WhereItIsReadTests(unittest.TestCase):
    """doctor, doctor --network and a problem report."""

    DOWN = ("[BedrockOnLinux] BedrockOnLinux 3.0.4\n"
            "[BedrockOnLinux] Xbox Live: session NOT prepared (stage: "
            "device-auth). " + auth._XBL_PREAUTH_MESSAGES["outage"]
            + " The game shows this as \"Drowned\".\n")

    def setUp(self):
        auth._clear_xbl_preauth_diagnostic()
        self.addCleanup(auth._clear_xbl_preauth_diagnostic)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.logs = Path(folder.name)
        patch = mock.patch.object(gamesetup, "LOGS", self.logs)
        patch.start()
        self.addCleanup(patch.stop)

    def _log(self, text):
        (self.logs / "minecraft.log").write_text(text, encoding="utf-8")

    def test_the_last_launchs_sign_in_is_named(self):
        self.assertIsNone(gamesetup.last_xbox_signin())
        self._log("the game's own line\nXbox Live: whatever\n")
        self.assertIsNone(gamesetup.last_xbox_signin())
        self._log(self.DOWN)
        said = gamesetup.last_xbox_signin()
        self.assertTrue(said.startswith("last launch: session NOT prepared"),
                        said)
        self.assertIn(auth.XBOX_OUTAGE_MARK, said)

    def test_a_check_that_failed_since_comes_first(self):
        # The window's own check and a sign-in leave minecraft.log alone.
        self._log("[BedrockOnLinux] Xbox Live: session prepared for the "
                  "linked Microsoft account.\n")
        auth._record_xbl_preauth_diagnostic("device-auth", "busy", 503)
        said = gamesetup.last_xbox_signin()
        self.assertTrue(said.startswith(
            "failed (stage: device-auth, HTTP 503). Xbox Live answered"),
            said)

    def test_a_report_and_doctor_carry_it(self):
        from bol import doctor, report
        self._log(self.DOWN)
        checks = report._collect_checks({})
        self.assertRegex(checks, r"xbox sign-in\W+last launch: session NOT")
        output = io.StringIO()
        with mock.patch.object(doctor, "info"), \
                mock.patch.object(doctor, "warn"), \
                mock.patch("bol.games.selected_edition",
                           side_effect=InterruptedError), \
                contextlib.redirect_stdout(output):
            try:
                doctor.doctor()
            except InterruptedError:
                pass                    # the lines after it are not these
        self.assertIn("xbox live    : last launch: session NOT prepared",
                      output.getvalue())

    def _network(self, broken, incident):
        def tls_probe(host, _port, _timeout):
            if host == broken:
                raise TimeoutError("timed out")
            return "TLSv1.3"
        return network.diagnose_network(
            resolver=lambda *_args: ("203.0.113.10",), tls_probe=tls_probe,
            runner=mock.Mock(side_effect=FileNotFoundError),
            social=lambda: network.presence.SocialSnapshot(error="no"),
            incident=incident)

    def test_the_network_checks_name_the_outage(self):
        # The host that was down, while user.auth.xboxlive.com answered and
        # every check read OK.
        healthy, checks = self._network("device.auth.xboxlive.com",
                                        lambda: INCIDENT)
        self.assertFalse(healthy)
        said = [c for c in checks if c.kind == "xbox status"]
        self.assertEqual(len(said), 1)
        self.assertIsNone(said[0].ok)
        self.assertIn("since 2026-12-22 10:30 UTC", said[0].detail)
        self.assertIn("Microsoft's side", said[0].detail)

    def test_the_network_checks_ask_only_after_xbox_live_failed(self):
        for broken in (None, "multiplayer.minecraft.net"):
            incident = mock.Mock(return_value=INCIDENT)
            _healthy, checks = self._network(broken, incident)
            incident.assert_not_called()
            self.assertNotIn("xbox status", [c.kind for c in checks])
        _healthy, checks = self._network("user.auth.xboxlive.com",
                                         lambda: None)
        self.assertNotIn("xbox status", [c.kind for c in checks])


if __name__ == "__main__":
    unittest.main()
