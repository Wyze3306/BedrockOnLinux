"""bol.gameevents: the game's Xbox Live events, forwarded (#152)."""
import http.server
import json
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bol import gameevents

# One line as the WineGDK XGameEvent patch writes it, from a real session.
RECORD = {
    "time": "2026-11-12T13:55:01.123Z",
    "xuid": "2535458430309376",
    "scid": "4fc10100-5f7a-4470-899b-280835760c07",
    "session": "0D851161-F818-40C8-9007-F7CEFCBFB193",
    "event": "AwardAchievement",
    "dimensions": {"AchievementID": 40, "Cheevos": 1, "Mode": 0},
    "measurements": {"AchievementCount": 4},
}
TITLE = 0x35760C07


def _tickets():
    return {
        gameevents.UPLOADER_RELYING_PARTY: {
            "token": "uploader-token", "uhs": "111", "expiry_epoch": None},
        gameevents.PLAYER_RELYING_PARTY: {
            "token": "player-token", "uhs": "222", "expiry_epoch": None},
    }


class SwitchTests(unittest.TestCase):
    def test_on_by_default(self):
        self.assertTrue(gameevents.enabled({}, {}))

    def test_the_setting_turns_it_off(self):
        self.assertFalse(gameevents.enabled({"xbl_game_events": False}, {}))

    def test_the_environment_wins_for_one_run(self):
        self.assertFalse(gameevents.enabled({}, {"BOL_XBL_EVENTS": "0"}))
        self.assertTrue(gameevents.enabled({"xbl_game_events": False},
                                           {"BOL_XBL_EVENTS": "1"}))


class TitleAndPathTests(unittest.TestCase):
    def setUp(self):
        self.game = Path(tempfile.mkdtemp())

    def test_title_id_comes_from_the_game_config(self):
        (self.game / "MicrosoftGame.Config").write_text(
            '<?xml version="1.0"?>\r\n<Game><TitleId>35760C07</TitleId>'
            '<MSAAppId>0000000040159362</MSAAppId></Game>\r\n')
        self.assertEqual(gameevents.title_id(self.game), 896928775)

    def test_a_utf16_config_is_read_too(self):
        (self.game / "MicrosoftGame.Config").write_bytes(
            "<Game><TitleId>35760C07</TitleId></Game>".encode("utf-16"))
        self.assertEqual(gameevents.title_id(self.game), 896928775)

    def test_no_config_no_title(self):
        self.assertIsNone(gameevents.title_id(self.game))

    def test_the_game_sees_the_log_through_z(self):
        self.assertEqual(gameevents.wine_path("/home/a/logs/game-events.jsonl"),
                         "Z:\\home\\a\\logs\\game-events.jsonl")

    def test_prepare_points_the_engine_at_a_fresh_file(self):
        (self.game / "MicrosoftGame.Config").write_text(
            "<Game><TitleId>35760C07</TitleId></Game>")
        logs = Path(tempfile.mkdtemp())
        (logs / gameevents.LOG_NAME).write_text("old session\n")
        env = {}
        with mock.patch.object(gameevents, "LOGS", logs):
            title = gameevents.prepare(env, {}, self.game, True, {})
        self.assertEqual(title, 896928775)
        self.assertEqual(env["BOL_GAME_EVENT_LOG"],
                         gameevents.wine_path(logs / gameevents.LOG_NAME))
        self.assertEqual((logs / gameevents.LOG_NAME).read_text(), "")
        self.assertEqual((logs / gameevents.LOG_NAME).stat().st_mode & 0o777,
                         0o600)

    def _next_session(self, logs, xuid, title="35760C07"):
        """What the next PLAY's event file starts with."""
        (self.game / "MicrosoftGame.Config").write_text(
            f"<Game><TitleId>{title}</TitleId></Game>")
        env = {}
        with mock.patch.object(gameevents, "LOGS", logs), \
                mock.patch.object(gameevents, "_account_xuid",
                                  return_value=xuid):
            gameevents.prepare(env, {}, self.game, True, {})
        name = env["BOL_GAME_EVENT_LOG"].rpartition("\\")[2]
        self.path = logs / name
        return [json.loads(line) for line in
                self.path.read_text().splitlines()]

    def _session(self, logs, answers, *records):
        """A session of ``records``, one upload each, answered in turn."""
        path = logs / gameevents.LOG_NAME
        answers = iter(answers)
        forwarder = gameevents.Forwarder(
            path, TITLE, mint=_tickets().get, xuid=RECORD["xuid"],
            post=lambda *_a: next(answers))
        for record in records:
            with open(path, "a") as handle:
                handle.write(json.dumps(record) + "\n")
            forwarder.read_new()
            forwarder.flush()
        return forwarder

    def test_what_was_not_sent_waits_for_the_next_session(self):
        # #225: one failed upload at the end of a session, and every
        # achievement of it was gone.
        logs = Path(tempfile.mkdtemp())
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        old = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(
            time.time() - gameevents.KEEP_SECONDS - 60))
        first, second, unnamed, stale = (
            {**RECORD, "time": now, "event": "First"},
            {**RECORD, "time": now, "event": "Second"},
            {**RECORD, "time": now, "event": "Unnamed", "xuid": "0"},
            {**RECORD, "time": old, "event": "Stale"})
        self.assertEqual(self._next_session(logs, RECORD["xuid"]), [])
        forwarder = self._session(
            logs, [(200, '{"acc":1}')] + [(None, "URLError")] * 3,
            first, second, unnamed, stale)
        self.assertIn("3 not sent (network error: URLError), kept for the "
                      "next session", forwarder.summary())
        kept = self._next_session(logs, RECORD["xuid"], title="1234")
        self.assertEqual([(r["event"], r["xuid"], r["title"]) for r in kept],
                         [("Second", RECORD["xuid"], TITLE),
                          ("Unnamed", RECORD["xuid"], TITLE)])
        # They stay another game's events, and still wait if that fails too.
        line = gameevents.envelope(kept[0], 0x1234, 1, 1, "x")
        self.assertEqual(line["iKey"], "P-XBL-T896928775")
        self.assertEqual(len(self._next_session(logs, RECORD["xuid"])), 2)
        self.assertEqual(self._next_session(logs, "42"), [])

    def test_a_session_still_sending_keeps_its_events(self):
        logs = Path(tempfile.mkdtemp())
        self._next_session(logs, RECORD["xuid"])
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        ended = self._session(logs, [(None, "URLError")],
                              {**RECORD, "time": now})
        with mock.patch.object(gameevents, "_LAST", [ended]), \
                mock.patch.object(gameevents, "STOP_TIMEOUT_SECONDS", 0.01):
            self.assertEqual(self._next_session(logs, RECORD["xuid"]), [])

    def _relaunch_during_the_last_upload(self, answer):
        """PLAY again while the last session's upload hangs, which ends with
        ``answer`` once the new session wrote an event; what the session
        after both starts with."""
        logs = Path(tempfile.mkdtemp())
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        answered = threading.Event()
        self.addCleanup(answered.set)

        def post(*_args):
            answered.wait(20)
            return answer

        with mock.patch.object(gameevents, "_LAST", []), \
                mock.patch.object(gameevents, "STOP_TIMEOUT_SECONDS", 0.05), \
                mock.patch.object(gameevents, "_account_xuid",
                                  return_value=RECORD["xuid"]), \
                mock.patch.object(gameevents, "unlocked_achievements",
                                  return_value=None), \
                mock.patch.object(gameevents, "_mint", _tickets().get), \
                mock.patch.object(gameevents, "_post", post), \
                mock.patch.object(gameevents, "info"):
            self.assertEqual(self._next_session(logs, RECORD["xuid"]), [])
            ended = gameevents.start_session(TITLE)
            with open(self.path, "a") as handle:
                handle.write(json.dumps(
                    {**RECORD, "time": now, "event": "Before"}) + "\n")
            gameevents.stop_session(ended, background=True)
            self.assertEqual(self._next_session(logs, RECORD["xuid"]), [])
            with open(self.path, "a") as handle:
                handle.write(json.dumps(
                    {**RECORD, "time": now, "event": "After"}) + "\n")
            answered.set()
            self.assertTrue(ended.settled.wait(10))
            return sorted(record["event"] for record in
                          self._next_session(logs, RECORD["xuid"]))

    def test_an_upload_that_fails_after_the_next_play_loses_nothing(self):
        # #225: PLAY emptied the file five seconds into that upload, whose
        # line in the log then said "kept for the next session".
        self.assertEqual(
            self._relaunch_during_the_last_upload((None, "TimeoutError")),
            ["After", "Before"])

    def test_an_upload_that_ends_after_the_next_play_is_not_that_plays(self):
        self.assertEqual(
            self._relaunch_during_the_last_upload((200, '{"acc":1}')),
            ["After"])

    def test_another_account_in_between_leaves_them_waiting(self):
        logs = Path(tempfile.mkdtemp())
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        self.assertEqual(self._next_session(logs, RECORD["xuid"]), [])
        self._session(logs, [(None, "URLError")], {**RECORD, "time": now})
        for _ in range(2):
            self.assertEqual(self._next_session(logs, "42"), [])
        kept = self._next_session(logs, RECORD["xuid"])
        self.assertEqual([(r["event"], r["title"]) for r in kept],
                         [("AwardAchievement", TITLE)])
        # One file again, now that nothing waits for someone else.
        self.assertEqual([path.name for path in logs.glob("*.jsonl")],
                         [gameevents.LOG_NAME])

    def test_prepare_does_nothing_offline_or_switched_off(self):
        (self.game / "MicrosoftGame.Config").write_text(
            "<Game><TitleId>35760C07</TitleId></Game>")
        for online, settings in ((False, {}), (True, {"xbl_game_events": False})):
            env = {}
            self.assertIsNone(gameevents.prepare(env, settings, self.game,
                                                 online, {}))
            self.assertNotIn("BOL_GAME_EVENT_LOG", env)


class EnvelopeTests(unittest.TestCase):
    def test_the_xsapi_cll_shape(self):
        line = gameevents.envelope(RECORD, TITLE, 7, 42, "2535458430309376")
        self.assertEqual(line["ver"], "2.1")
        self.assertEqual(line["name"],
                         "Microsoft.XboxLive.T896928775.AwardAchievement")
        self.assertEqual(line["iKey"], "P-XBL-T896928775")
        self.assertEqual(line["time"], RECORD["time"])
        self.assertEqual(line["seqNum"], 7)
        self.assertEqual(line["epoch"], "42")
        self.assertEqual(line["ext"]["android"]["tickets"],
                         ["2535458430309376"])
        data = line["data"]
        self.assertEqual(data["baseType"], "Microsoft.XboxLive.InGame")
        self.assertEqual(data["baseData"], {
            "name": "AwardAchievement",
            "serviceConfigId": RECORD["scid"],
            "playerSessionId": RECORD["session"],
            "titleId": "896928775",
            "userId": "2535458430309376",
            "properties": RECORD["dimensions"],
            "measurements": RECORD["measurements"],
        })

    def test_what_the_sdk_would_refuse_is_not_sent(self):
        for broken in ({**RECORD, "event": "1bad"}, {**RECORD, "xuid": "0"},
                       {**RECORD, "scid": ""}, "not a record"):
            self.assertIsNone(gameevents.envelope(broken, TITLE, 1, 1, "x"))


class ForwarderTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "game-events.jsonl"
        self.path.write_text("")
        self.posts = []
        self.status = (200, '{"acc":1,"rej":0}')
        self.minted = []
        tickets = _tickets()

        def mint(rp):
            self.minted.append(rp)
            return tickets[rp]

        def post(url, body, headers):
            self.posts.append((url, body, headers))
            return self.status

        self.forwarder = gameevents.Forwarder(self.path, TITLE, mint=mint,
                                              post=post)

    def _write(self, text):
        with open(self.path, "a") as handle:
            handle.write(text)

    def test_only_complete_lines_are_read(self):
        line = json.dumps(RECORD)
        self._write(line + "\n" + line[:20])
        self.assertEqual(self.forwarder.read_new(), 1)
        self._write(line[20:] + "\n")
        self.assertEqual(self.forwarder.read_new(), 1)
        self.assertEqual(self.forwarder.read_new(), 0)

    def test_an_upload_carries_both_tickets(self):
        self._write(json.dumps(RECORD) + "\n")
        self.forwarder.read_new()
        self.assertTrue(self.forwarder.flush())
        (url, body, headers), = self.posts
        self.assertEqual(url, gameevents.COLLECTOR_URL)
        self.assertEqual(headers["Content-Type"],
                         "application/x-json-stream; charset=utf-8")
        self.assertEqual(headers["X-AuthXToken"], "XBL3.0 x=111;uploader-token")
        self.assertEqual(headers["X-Tickets"],
                         '"2535458430309376"="x:XBL3.0 x=222;player-token"')
        sent = [json.loads(x) for x in body.decode().splitlines()]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["data"]["baseData"]["name"], "AwardAchievement")
        self.assertEqual((self.forwarder.sent, self.forwarder.awarded), (1, 1))
        self.assertIn("1 achievement report", self.forwarder.summary())

    def test_tickets_are_minted_once(self):
        for _ in range(3):
            self._write(json.dumps(RECORD) + "\n")
            self.forwarder.read_new()
            self.forwarder.flush()
        self.assertEqual(sorted(self.minted),
                         sorted([gameevents.PLAYER_RELYING_PARTY,
                                 gameevents.UPLOADER_RELYING_PARTY]))

    def test_a_refused_ticket_is_minted_again_and_nothing_is_lost(self):
        self._write(json.dumps(RECORD) + "\n")
        self.forwarder.read_new()
        self.status = (401, "")
        self.assertFalse(self.forwarder.flush())
        self.assertEqual(len(self.forwarder._pending), 1)
        self.status = (200, '{"acc":1,"rej":0}')
        self.assertTrue(self.forwarder.flush())
        self.assertEqual(len(self.minted), 4)
        self.assertEqual(self.forwarder.sent, 1)

    def test_no_network_keeps_the_events_for_later(self):
        self._write(json.dumps(RECORD) + "\n")
        self.forwarder.read_new()
        self.status = (None, "URLError")
        self.assertFalse(self.forwarder.flush())
        self.assertEqual(len(self.forwarder._pending), 1)
        self.assertIn("1 not sent (network error: URLError)",
                      self.forwarder.summary())

    def test_no_ticket_means_no_upload(self):
        forwarder = gameevents.Forwarder(self.path, TITLE,
                                         mint=lambda rp: None,
                                         post=lambda *a: self.fail("posted"))
        self._write(json.dumps(RECORD) + "\n")
        forwarder.read_new()
        self.assertFalse(forwarder.flush())

    def test_unreadable_lines_are_counted_not_sent(self):
        self._write("{not json\n" + json.dumps({**RECORD, "xuid": "0"}) + "\n")
        self.forwarder.read_new()
        self.assertTrue(self.forwarder.flush())
        self.assertEqual(self.posts, [])
        self.assertEqual(self.forwarder.dropped, 2)

    def test_the_ticket_achievements_unlocked_with_is_asked_for_first(self):
        asked = []

        def mint(rp, title_bound, errors, served=("plain", "title")):
            asked.append((rp, title_bound))
            if (("title" if title_bound else "plain") not in served):
                errors.append("HTTP 401")
                return None
            return {"token": "t"}

        with mock.patch("bol.auth.mint_xsts_from_preauth", mint):
            gameevents._mint("rp")
        self.assertEqual(asked, [("rp", False)])
        with mock.patch("bol.auth.mint_xsts_from_preauth",
                        lambda *a, **k: mint(*a, **k, served=("title",))):
            self.assertEqual(gameevents._mint("rp"), {"token": "t"})
        self.assertEqual(asked[1:], [("rp", False), ("rp", True)])
        with mock.patch("bol.auth.mint_xsts_from_preauth",
                        lambda *a, **k: mint(*a, **k, served=())):
            forwarder = gameevents.Forwarder(self.path, TITLE)
            self._write(json.dumps(RECORD) + "\n")
            forwarder.read_new()
            self.assertFalse(forwarder.flush())
        self.assertIn("no Xbox Live ticket: HTTP 401", forwarder.summary())

    def test_an_event_the_engine_could_not_name_is_the_accounts(self):
        self.forwarder.xuid = "77"
        self._write(json.dumps({**RECORD, "xuid": "0"}) + "\n")
        self.forwarder.read_new()
        self.assertTrue(self.forwarder.flush())
        self.assertIn('"77"="x:XBL3.0', self.posts[0][2]["X-Tickets"])

    def test_one_event_xbox_live_cannot_read_does_not_hold_the_rest(self):
        taken = []

        def post(_url, body, _headers):
            names = [json.loads(line)["data"]["baseData"]["name"]
                     for line in body.splitlines()]
            if "Bad" in names:
                return 400, ""
            taken.extend(names)
            return 200, json.dumps({"acc": len(names), "rej": 0})

        self.forwarder._post = post
        names = ["E%d" % i for i in range(60)]
        names[17] = "Bad"
        self._write("".join(json.dumps({**RECORD, "event": name}) + "\n"
                            for name in names))
        self.forwarder.read_new()
        self.assertTrue(self.forwarder.flush())
        self.assertEqual(taken, [name for name in names if name != "Bad"])
        self.assertEqual((self.forwarder.sent, self.forwarder.refused),
                         (59, 1))

    def test_a_collector_that_refuses_all_is_not_hammered(self):
        self.status = (400, "")
        self._write((json.dumps(RECORD) + "\n") * 200)
        self.forwarder.read_new()
        self.assertFalse(self.forwarder.flush())
        self.assertLess(len(self.posts), 12)
        self.assertGreater(len(self.forwarder._pending), 190)

    def test_the_player_is_told_what_xbox_live_unlocked(self):
        told = []
        account = {"1": ("Taking Inventory", "10")}
        forwarder = gameevents.Forwarder(
            self.path, TITLE, mint=_tickets().get, tell=told.extend,
            unlocked=lambda _title: dict(account))

        def post(*_args):
            account["42"] = ("Time to Farm!", "10")
            return 200, '{"acc":1,"rej":0}'

        forwarder._post = post
        with mock.patch.object(gameevents, "LAST_LOOK_SECONDS", 0.01), \
                mock.patch.object(gameevents, "info") as said:
            thread = forwarder.start()._thread
            self._write(json.dumps(RECORD) + "\n")
            forwarder.stop(timeout=10)
            thread.join(10)
        self.assertEqual(told, [("Time to Farm!", "10")])
        said.assert_not_called()

    def test_a_report_nothing_came_of_is_in_the_log(self):
        forwarder = gameevents.Forwarder(
            self.path, TITLE, mint=_tickets().get,
            post=lambda *_a: self.status, unlocked=lambda _title: {})
        with mock.patch.object(gameevents, "LAST_LOOK_SECONDS", 0.01), \
                mock.patch.object(gameevents, "info") as said:
            thread = forwarder.start()._thread
            self._write(json.dumps(RECORD) + "\n")
            forwarder.stop(timeout=10)
            thread.join(10)
        said.assert_called_once()
        self.assertIn("no new achievement", said.call_args.args[0])

    def test_a_list_that_could_not_be_read_again_says_nothing(self):
        # It read "no new achievement" with the network gone as well.
        answers = iter([{}])
        forwarder = gameevents.Forwarder(
            self.path, TITLE, mint=_tickets().get,
            post=lambda *_a: self.status,
            unlocked=lambda _title: next(answers, None))
        with mock.patch.object(gameevents, "LAST_LOOK_SECONDS", 0.01), \
                mock.patch.object(gameevents, "info") as said:
            thread = forwarder.start()._thread
            self._write(json.dumps(RECORD) + "\n")
            forwarder.stop(timeout=10)
            thread.join(10)
        self.assertEqual(forwarder.awarded, 1)
        said.assert_not_called()

    def test_the_accounts_unlocked_achievements(self):
        cache = Path(tempfile.mkdtemp()) / "device.json"
        cache.write_text(json.dumps({
            "achievements_token": "user-token", "achievements_uhs": "33",
            "achievements_expiry": "2999-01-01T00:00:00Z", "xbl_xuid": "7"}))
        asked = []

        def request(credentials, method, url, contract, language):
            asked.append((credentials.token, credentials.uhs, url, contract,
                          language))
            if language != "en-US":
                return 406, ""
            return 200, json.dumps({"achievements": [
                {"id": "42", "name": "Time to Farm!",
                 "progressState": "Achieved",
                 "rewards": [{"type": "Art", "value": "x"},
                             {"type": "Gamerscore", "value": "10"}]},
                {"id": "43", "name": "Bake Bread",
                 "progressState": "NotStarted", "rewards": []}]})

        with mock.patch.object(gameevents, "preauth_path",
                               return_value=cache), \
                mock.patch.object(gameevents, "_request", request), \
                mock.patch.object(gameevents, "get_language",
                                  return_value="pt_BR"):
            self.assertEqual(gameevents.unlocked_achievements(TITLE),
                             {"42": ("Time to Farm!", "10")})
            self.assertEqual([entry[-1] for entry in asked],
                             ["pt-BR", "en-US"])
            self.assertEqual(asked[0][:4], (
                "user-token", "33", "https://achievements.xboxlive.com/users/"
                "xuid(7)/achievements?titleId=896928775&maxItems=1000", "2"))
            cache.write_text("{}")
            self.assertIsNone(gameevents.unlocked_achievements(TITLE))
        with mock.patch.object(gameevents, "desktop_notify") as shown, \
                mock.patch.object(gameevents, "ok") as said:
            gameevents.announce([("Time to Farm!", "10"), ("MOAR Tools", "")])
        shown.assert_called_once_with("Time to Farm! (10 G)\nMOAR Tools",
                                      "Achievement unlocked")
        self.assertEqual(said.call_count, 2)

    def test_the_thread_sends_what_is_left_when_stopped(self):
        self.forwarder.start()
        self._write(json.dumps(RECORD) + "\n")
        self.forwarder.stop(timeout=10)
        self.assertEqual(self.forwarder.sent, 1)

    def test_without_a_title_it_is_inert(self):
        forwarder = gameevents.start_session(None, path=self.path)
        self.assertFalse(forwarder.active)
        forwarder.stop()
        self.assertIsNone(forwarder.summary())


class SlowCollector:
    """Xbox Live's event collector, here, answering ``delay`` seconds late.

    A real HTTP server on 127.0.0.1: the forwarder's own upload code is what
    waits on it. ``delay=None`` never answers until the test is over.
    """

    def __init__(self, delay):
        self.received = []
        self._lock = threading.Lock()
        self._over = threading.Event()
        collector = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length)
                collector._over.wait(delay)
                if collector._over.is_set() and delay is None:
                    return
                with collector._lock:
                    collector.received.append(body)
                lines = body.count(b"\n")
                answer = json.dumps({"acc": lines, "rej": 0}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *_args):
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                                       Handler)
        self._server.daemon_threads = True
        host, port = self._server.server_address
        self.url = "http://%s:%d/collect/v1" % (host, port)
        threading.Thread(target=self._server.serve_forever,
                         kwargs={"poll_interval": 0.01}, daemon=True).start()

    def events(self):
        with self._lock:
            return [json.loads(line)["data"]["baseData"]["name"]
                    for body in self.received
                    for line in body.decode().splitlines()]

    def close(self):
        self._over.set()
        self._server.shutdown()
        self._server.server_close()


class EndOfSessionTests(unittest.TestCase):
    """The end of a play session waited for the last upload, up to 5 s on a
    slow Xbox Live, before the launcher's window came back. The events now
    go in the background, and a launcher that exits first waits for them."""

    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "game-events.jsonl"
        self.path.write_text("")

    def collector(self, delay):
        collector = SlowCollector(delay)
        self.addCleanup(collector.close)
        patch = mock.patch.object(gameevents, "COLLECTOR_URL", collector.url)
        patch.start()
        self.addCleanup(patch.stop)
        return collector

    def test_the_window_does_not_wait_on_a_slow_xbox_live(self):
        collector = self.collector(delay=1.0)
        tickets = _tickets()
        forwarder = gameevents.Forwarder(self.path, TITLE, mint=tickets.get)
        forwarder.start()
        with open(self.path, "a") as handle:
            handle.write(json.dumps(RECORD) + "\n")
        with mock.patch.object(gameevents, "info") as said:
            started = time.monotonic()
            gameevents.stop_session(forwarder, background=True)
            self.assertLess(time.monotonic() - started, 0.5)
            self.assertEqual(collector.events(), [])
            said.assert_not_called()
            # What a launcher that exits now does before it is gone.
            gameevents._finish_at_exit()
        self.assertEqual(collector.events(), ["AwardAchievement"])
        self.assertEqual((forwarder.sent, forwarder.awarded), (1, 1))
        said.assert_called_once()
        self.assertIn("1 achievement report", said.call_args.args[0])

    def _exit_right_after(self, collector, timeout):
        """A launcher process that stops the session and exits at once,
        as the command line does when the game closes."""
        script = textwrap.dedent("""
            import json, sys
            sys.path.insert(0, sys.argv[1])
            from bol import gameevents
            gameevents.COLLECTOR_URL = sys.argv[2]
            tickets = json.loads(sys.argv[5])
            forwarder = gameevents.Forwarder(sys.argv[3], int(sys.argv[4]),
                                             mint=tickets.get)
            forwarder.start()
            with open(sys.argv[3], "a") as handle:
                handle.write(sys.argv[6] + "\\n")
            gameevents.stop_session(forwarder, timeout=float(sys.argv[7]),
                                    background=True)
        """)
        root = Path(__file__).resolve().parent.parent
        started = time.monotonic()
        subprocess.run(
            [sys.executable, "-c", script, str(root), collector.url,
             str(self.path), str(TITLE), json.dumps(_tickets()),
             json.dumps(RECORD), str(timeout)],
            check=True, timeout=60, stdout=subprocess.DEVNULL)
        return time.monotonic() - started

    def test_a_launcher_that_exits_at_once_still_sends_them(self):
        collector = self.collector(delay=0.5)
        self._exit_right_after(collector, timeout=gameevents
                               .STOP_TIMEOUT_SECONDS)
        self.assertEqual(collector.events(), ["AwardAchievement"])

    def test_the_wait_at_exit_has_an_end(self):
        # A collector that never answers: the upload alone would wait 20 s.
        collector = self.collector(delay=None)
        elapsed = self._exit_right_after(collector, timeout=0.5)
        self.assertLess(elapsed, 10)
        self.assertEqual(collector.events(), [])


if __name__ == "__main__":
    unittest.main()
