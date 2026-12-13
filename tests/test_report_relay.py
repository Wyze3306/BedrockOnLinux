"""The relay, against a fake GitHub on loopback. No real issue is ever filed."""
# SPDX-License-Identifier: MIT

import json
import tempfile
import unittest
import urllib.error
import urllib.request

from tests import reportharness
from tests.test_scrub import SECRETS, TRAPPED

relay_module = reportharness.load_relay()


def _report(**changes):
    report = {
        "v": 1, "launcher": "3.0.0",
        "title": "FPS drops when breaking blocks",
        "comment": "It stutters every time.",
        "summary": "== System ==\nkernel : Linux 6.16.12",
        "attachments": [{"name": "Game log (minecraft.log)",
                         "text": "ntsync: up and running."}],
    }
    report.update(changes)
    return report


def _post(url, payload, raw=None, headers=None):
    data = raw if raw is not None else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, method="POST",
                                     headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


class ParseTests(unittest.TestCase):
    def parse(self, **changes):
        return relay_module.parse_report(json.dumps(_report(**changes)).encode())

    def refused(self, status, **changes):
        with self.assertRaises(relay_module.Refused) as caught:
            self.parse(**changes)
        self.assertEqual(caught.exception.status, status)

    def test_a_well_formed_report_is_accepted(self):
        report = self.parse()
        self.assertEqual(report["title"], "FPS drops when breaking blocks")
        self.assertEqual(report["attachments"],
                         [("Game log (minecraft.log)", "ntsync: up and running.")])

    def test_what_is_not_a_report_is_refused(self):
        self.refused(400, v=2)
        self.refused(400, launcher="<script>")
        self.refused(400, title="")
        self.refused(400, title=["a"])
        self.refused(413, title="x" * 1000)
        self.refused(413, comment="x" * 9000)
        self.refused(400, attachments="log")
        self.refused(400, attachments=[{"name": "a", "text": "b"}] * 17)
        self.refused(400, comment="", summary="", attachments=[])
        with self.assertRaises(relay_module.Refused):
            relay_module.parse_report(b"not json")

    def test_everything_received_is_scrubbed_again(self):
        """A launcher that did not clean its report -- an old one, a forged
        one -- still files nothing personal."""
        report = self.parse(
            title="crash for bob@example.org on 82.66.142.17",
            comment="see the log", summary=TRAPPED,
            attachments=[{"name": "minecraft.log", "text": TRAPPED}])
        body, comments = relay_module.compose(report)
        filed = "\n".join([report["title"], body, *comments]).lower()
        for what in ("xuid", "e-mail", "msa refresh token", "jwt",
                     "xsts header", "bearer", "device id", "device token",
                     "cookie", "ipv4", "lan ipv4", "ipv6", "mac", "serial",
                     "machine id", "password", "github token", "other user"):
            self.assertNotIn(SECRETS[what].lower(), filed, what)
        self.assertNotIn("bob@example.org", filed)
        self.assertNotIn("82.66.142.17", filed)

    def test_a_title_keeps_the_build_its_summary_names(self):
        """#444 was filed as "... on <ip> (native31 and native30)". The
        summary names 1.26.70.3 as the build in use, so the title keeps it;
        an address beside it still goes."""
        title = ("Unhandled page fault 00006FFFFC9184C2 on 1.26.70.3 "
                 "(native31 and native30)")
        summary = ("== Minecraft ==\n"
                   "installed build : Minecraft version 1.26.70.3\n"
                   "builds on disk  : release version 1.26.70.3 (in use)")
        self.assertEqual(self.parse(title=title, summary=summary)["title"],
                         title)
        self.assertEqual(
            self.parse(title="crash on 1.26.70.3 joining 1.36.188.20",
                       summary=summary)["title"],
            "crash on 1.26.70.3 joining <ip>")
        # Nothing in the report names it a build: an address, in doubt.
        self.assertEqual(self.parse(title=title)["title"],
                         title.replace("1.26.70.3", "<ip>"))


AUTO = ("The launcher showed this error:\nCannot start Minecraft: another "
        "BedrockOnLinux setup, repair, or game session is already in "
        "progress. Close Minecraft or use 'Force stop Minecraft' before "
        "trying again.")


def _automatic(**changes):
    """What a launcher sends when the player pressed "Report a problem…" on
    an error box and wrote nothing of their own."""
    return _report(**{"title": "Minecraft could not start", "comment": AUTO,
                      "auto": True, **changes})


class SignatureTests(unittest.TestCase):
    def parse(self, **changes):
        return relay_module.parse_report(
            json.dumps(_automatic(**changes)).encode())

    def test_what_the_launcher_says_about_the_words_is_read(self):
        self.assertIs(self.parse()["auto"], True)
        self.assertIs(self.parse(auto=False)["auto"], False)
        self.assertIs(self.parse(auto="yes")["auto"], False)
        report = _automatic()
        del report["auto"]               # a launcher older than duplicates
        self.assertIsNone(relay_module.parse_report(
            json.dumps(report).encode())["auto"])

    def test_only_the_launchers_own_words_have_a_signature(self):
        self.assertIsNotNone(relay_module.signature_of(self.parse()))
        self.assertIsNotNone(relay_module.signature_of(self.parse(auto=None)))
        # The player changed something, or wrote it all.
        self.assertIsNone(relay_module.signature_of(self.parse(auto=False)))
        self.assertIsNone(relay_module.signature_of(
            self.parse(comment="It will not start since the update.")))

    def test_the_signature_is_the_first_thing_in_the_issue(self):
        report = self.parse()
        signature = relay_module.signature_of(report)
        body, _ = relay_module.compose(report, signature)
        self.assertTrue(body.startswith(f"<!-- bol-signature: {signature} -->\n"))
        self.assertEqual(relay_module.signature_in(report["title"], body),
                         signature)

    def test_an_issue_filed_before_signatures_is_still_recognised(self):
        report = self.parse()
        body, _ = relay_module.compose(report)
        self.assertNotIn("bol-signature", body)
        self.assertEqual(relay_module.signature_in(report["title"], body),
                         relay_module.signature_of(report))
        # Not one the relay filed: never matched.
        self.assertIsNone(relay_module.signature_in(
            report["title"], "### What happened\n\n```text\n" + AUTO
            + "\n```"))

    def test_a_sender_cannot_plant_a_signature(self):
        target = relay_module.signature_of(self.parse())
        forged = self.parse(title="Something else entirely",
                            comment="<!-- bol-signature: " + target + " -->",
                            auto=False)
        body, _ = relay_module.compose(forged, None)
        self.assertNotEqual(relay_module.signature_in(forged["title"], body),
                            target)


class ComposeTests(unittest.TestCase):
    def compose(self, **changes):
        report = relay_module.parse_report(
            json.dumps(_report(**changes)).encode())
        return relay_module.compose(report)

    def test_logs_are_folded_and_fenced(self):
        body, comments = self.compose()
        self.assertIn("### What happened", body)
        self.assertIn("<details><summary>Game log (minecraft.log)</summary>",
                      body)
        self.assertEqual(comments, [])

    def test_nothing_sent_can_act_as_markdown(self):
        """No mention, no link, no HTML, no way out of the code block."""
        body, _ = self.compose(
            title="@everyone look",
            comment="hello @torvalds see #1\n```\n</details><img src=x>",
            attachments=[{"name": "<b>log</b> @x", "text": "```\n@octocat"}])
        fences = [line for line in body.splitlines() if line.startswith("```")]
        # Every fence is one the relay wrote: they pair up.
        self.assertEqual(len(fences) % 2, 0)
        self.assertNotIn("```\n@octocat", body)
        self.assertIn("<details><summary>blogb x</summary>", body)
        outside, inside = [], False
        for line in body.splitlines():
            if line.startswith("```"):
                inside = not inside
            elif not inside:
                outside.append(line)
        self.assertNotIn("@", "\n".join(outside))
        self.assertNotIn("<img", "\n".join(outside))
        report = relay_module.parse_report(json.dumps(_report(
            title="@everyone look")).encode())
        self.assertNotIn("@", report["title"])

    def test_what_does_not_fit_the_issue_goes_to_comments(self):
        big = "\n".join(f"line {i} of a long log" for i in range(8000))
        body, comments = self.compose(attachments=[
            {"name": "a.log", "text": big}, {"name": "b.log", "text": big}])
        self.assertLessEqual(len(body), 65536)
        self.assertGreaterEqual(len(comments), 2)
        for comment in comments:
            self.assertLessEqual(len(comment), 65536)
            self.assertTrue(comment.startswith("<details>"))


class LimiterTests(unittest.TestCase):
    def limiter(self, **environ):
        self.now = [0.0]
        config = relay_module.Config(
            {k: str(v) for k, v in environ.items()})
        return relay_module.RateLimiter(config, clock=lambda: self.now[0])

    def test_a_sender_is_held_to_the_hourly_and_daily_limits(self):
        limiter = self.limiter(BOL_RELAY_PER_SENDER_HOUR=2,
                               BOL_RELAY_PER_SENDER_DAY=3)
        limiter.accept("a")
        limiter.accept("a")
        with self.assertRaises(relay_module.Refused):
            limiter.accept("a")
        limiter.accept("b")              # someone else is not held back
        self.now[0] += 3700
        limiter.accept("a")
        self.now[0] += 3700
        with self.assertRaises(relay_module.Refused):
            limiter.accept("a")          # the daily limit
        self.now[0] += 86400
        limiter.accept("a")

    def test_the_daily_total_holds_whoever_sends(self):
        limiter = self.limiter(BOL_RELAY_TOTAL_DAY=2)
        limiter.accept("a")
        limiter.accept("b")
        with self.assertRaises(relay_module.Refused):
            limiter.accept("c")

    def test_addresses_are_not_kept(self):
        limiter = self.limiter()
        limiter.attempt("82.66.142.17")
        limiter.accept("82.66.142.17")
        self.assertNotIn("82.66.142.17", repr(vars(limiter)))


class ConfigTests(unittest.TestCase):
    def test_a_relay_without_credentials_does_not_start(self):
        problems = relay_module.Config({}).problems()
        self.assertEqual(len(problems), 3)
        self.assertEqual(relay_module.Config(
            {"BOL_RELAY_DRY_RUN": "1"}).problems(), [])

    def test_the_key_comes_from_systemd_credentials(self):
        config = relay_module.Config({"CREDENTIALS_DIRECTORY": "/run/creds"})
        self.assertEqual(config.private_key, "/run/creds/app-key.pem")


@unittest.skipUnless(reportharness.HAVE_OPENSSL, "needs the openssl command")
class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # One throwaway key for the class: generating RSA keys is the slow
        # part, and nothing here depends on a fresh one.
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        reportharness.make_key(cls.directory.name)

    def relay(self, **environ):
        return reportharness.running_relay(self.directory.name, **environ)

    def test_a_report_becomes_one_issue(self):
        with self.relay() as (url, _relay, github):
            status, answer = _post(url, _report())
            self.assertEqual(status, 200, answer)
            self.assertEqual(
                answer, {"number": 401, "url":
                         "https://github.com/Wyze3306/BedrockOnLinux/issues/401"})
            self.assertEqual(len(github.issues), 1)
            issue = github.issues[0]
            self.assertEqual(issue["path"],
                             "/repos/Wyze3306/BedrockOnLinux/issues")
            self.assertEqual(issue["title"], "FPS drops when breaking blocks")
            self.assertEqual(issue["labels"], ["user-report"])
            self.assertIn("It stutters every time.", issue["body"])

    def test_the_token_is_signed_and_narrowed(self):
        with self.relay() as (url, _relay, github):
            _post(url, _report())
            _post(url, _report(title="A second, different problem"))
            # One installation token serves both: it is cached.
            self.assertEqual(len(github.token_requests), 1)
            request = github.token_requests[0]
            self.assertEqual(request["path"],
                             "/app/installations/7890/access_tokens")
            self.assertTrue(github.jwt_is_valid(request["jwt"]))
            self.assertEqual(request["body"], {
                "repositories": ["BedrockOnLinux"],
                "permissions": {"issues": "write"}})

    def test_the_same_report_twice_is_one_issue(self):
        with self.relay() as (url, _relay, github):
            first = _post(url, _report())
            second = _post(url, _report())
            self.assertEqual(first, second)
            self.assertEqual(len(github.issues), 1)

    def test_too_many_reports_are_refused(self):
        with self.relay(BOL_RELAY_PER_SENDER_HOUR="2") as (url, _r, github):
            for index in range(2):
                status, _ = _post(url, _report(title=f"Problem number {index}"))
                self.assertEqual(status, 200)
            status, answer = _post(url, _report(title="Problem number 3"))
            self.assertEqual(status, 429)
            self.assertIn("browser", answer["error"])
            self.assertEqual(len(github.issues), 2)

    def test_too_large_a_report_is_refused_unread(self):
        with self.relay(BOL_RELAY_MAX_BYTES="2000") as (url, _r, github):
            status, _ = _post(url, _report(comment="x" * 3000))
            self.assertEqual(status, 413)
            self.assertEqual(github.issues, [])

    def test_garbage_and_wrong_paths_are_refused(self):
        with self.relay() as (url, _relay, github):
            self.assertEqual(_post(url, None, raw=b"{")[0], 400)
            self.assertEqual(_post(url.replace("/v1/report", "/admin"),
                                   _report())[0], 404)
            self.assertEqual(github.issues, [])
            with urllib.request.urlopen(
                    url.replace("/v1/report", "/healthz"), timeout=10) as r:
                self.assertEqual(json.loads(r.read()), {"ok": True})

    def test_a_github_failure_is_an_answer_not_a_crash(self):
        with self.relay() as (url, _relay, github):
            github.fail_issues = 403
            status, answer = _post(url, _report())
            self.assertEqual(status, 502)
            self.assertIn("browser", answer["error"])

    def test_a_paused_relay_files_nothing(self):
        with self.relay(BOL_RELAY_PAUSED="1") as (url, _relay, github):
            self.assertEqual(_post(url, _report())[0], 503)
            self.assertEqual(github.issues, [])

    def test_the_sender_behind_the_proxy_is_the_one_counted(self):
        with self.relay(BOL_RELAY_PER_SENDER_HOUR="1") as (url, _r, _github):
            for index, sender in enumerate(("203.0.113.5", "203.0.113.6")):
                status, _ = _post(
                    url, _report(title=f"Problem from sender {index}"),
                    headers={"X-Forwarded-For": sender})
                self.assertEqual(status, 200)
            status, _ = _post(url, _report(title="One more from the first"),
                              headers={"X-Forwarded-For": "203.0.113.5"})
            self.assertEqual(status, 429)

    # ----------------------------------------------------------- duplicates
    URL = "https://github.com/Wyze3306/BedrockOnLinux/issues/"

    def test_the_same_automatic_error_twice_is_one_issue(self):
        with self.relay() as (url, _relay, github):
            first = _post(url, _automatic())
            self.assertEqual(first, (200, {"number": 401,
                                           "url": self.URL + "401"}))
            self.assertIn("<!-- bol-signature: ", github.issues[0]["body"])
            # Another machine: another system, other logs, no "auto" field
            # (a 3.0.0 launcher), and still the very same error.
            other = _automatic(summary="== System ==\nos : Fedora 43",
                               attachments=[])
            del other["auto"]
            status, answer = _post(url, other,
                                   headers={"X-Forwarded-For": "203.0.113.9"})
            self.assertEqual((status, answer), (200, {
                "number": 401, "url": self.URL + "401", "duplicate": True}))
            self.assertEqual(len(github.issues), 1)
            comment, = github.comments
            self.assertTrue(comment["path"].endswith("/issues/401/comments"))
            self.assertIn("<details><summary>System of this report</summary>",
                          comment["body"])
            self.assertIn("Fedora 43", comment["body"])

    def test_the_players_own_words_are_always_filed(self):
        with self.relay() as (url, _relay, github):
            _post(url, _automatic())
            status, answer = _post(url, _automatic(
                auto=False, summary="== System ==\nos : Fedora 43"))
            self.assertEqual((status, answer.get("duplicate")), (200, None))
            status, answer = _post(url, _automatic(
                comment=AUTO + "\nIt happens after every reboot."))
            self.assertEqual((status, answer.get("duplicate")), (200, None))
            self.assertEqual(len(github.issues), 3)
            self.assertEqual(github.comments, [])

    def test_another_error_is_another_issue(self):
        with self.relay(BOL_RELAY_PER_SENDER_HOUR="9") as (url, _r, github):
            _post(url, _automatic())
            _post(url, _automatic(comment=(
                "The launcher showed this error:\nNo verified game-engine "
                "archive is available for wow64-archs-native30.")))
            _post(url, _automatic(comment=(
                "The launcher showed this error:\nNo verified game-engine "
                "archive is available for wow64-archs-native29.")))
            _post(url, _automatic(launcher="3.0.1"))
            self.assertEqual(len(github.issues), 4)

    def test_an_issue_filed_before_signatures_is_found(self):
        with self.relay() as (url, _relay, github):
            old = relay_module.parse_report(json.dumps(_automatic()).encode())
            body, _ = relay_module.compose(old)       # no signature in it
            github.known.append({"number": 412, "title": old["title"],
                                 "body": body, "state": "open",
                                 "labels": [{"name": "user-report"}]})
            status, answer = _post(url, _automatic())
            self.assertEqual(answer, {"number": 412, "url": self.URL + "412",
                                      "duplicate": True})
            self.assertEqual(github.issues, [])

    def test_a_closed_issue_is_no_longer_a_match(self):
        with self.relay(BOL_RELAY_DEDUP_CACHE_SECONDS="0") as (url, _r, github):
            _post(url, _automatic())
            github.issue(401)["state"] = "closed"
            status, answer = _post(url, _automatic(summary="other machine"))
            self.assertEqual(answer, {"number": 402, "url": self.URL + "402"})

    def test_a_closed_issue_still_in_the_cache_is_checked(self):
        with self.relay() as (url, _r, github):
            _post(url, _automatic())
            github.issue(401)["state"] = "closed"
            status, answer = _post(url, _automatic(summary="other machine"))
            self.assertEqual(answer["number"], 402)

    def test_the_open_issues_are_read_once_in_a_while(self):
        with self.relay() as (url, _relay, github):
            for index in range(4):
                _post(url, _automatic(summary=f"machine {index}"),
                      headers={"X-Forwarded-For": f"203.0.113.{index}"})
            self.assertEqual(len(github.listings), 1)
            self.assertEqual(github.listings[0]["labels"], "user-report")
            self.assertEqual(github.listings[0]["state"], "open")

    def test_a_failed_lookup_files_the_report(self):
        with self.relay() as (url, _relay, github):
            github.fail_listing = 500
            status, answer = _post(url, _automatic())
            self.assertEqual((status, answer["number"]), (200, 401))

    def test_comments_on_an_issue_are_few(self):
        with self.relay(BOL_RELAY_DUPLICATE_COMMENTS_PER_ISSUE_DAY="2"
                        ) as (url, _relay, github):
            for index in range(5):
                status, answer = _post(
                    url, _automatic(summary=f"machine {index}"),
                    headers={"X-Forwarded-For": f"203.0.113.{index}"})
                self.assertEqual((status, answer["number"]), (200, 401))
            self.assertEqual(len(github.issues), 1)
            self.assertEqual(len(github.comments), 2)

    def test_a_duplicate_is_counted_against_its_sender(self):
        with self.relay(BOL_RELAY_PER_SENDER_HOUR="1") as (url, _r, github):
            _post(url, _automatic())
            # Over the sender's limit: told it is a duplicate all the same,
            # and nothing is written.
            status, answer = _post(url, _automatic(summary="again"))
            self.assertEqual((status, answer.get("duplicate")), (200, True))
            self.assertEqual(github.comments, [])

    def test_duplicates_can_be_turned_off(self):
        with self.relay(BOL_RELAY_DEDUP="0") as (url, _relay, github):
            _post(url, _automatic())
            _post(url, _automatic(summary="other machine"))
            self.assertEqual(len(github.issues), 2)
            self.assertEqual(github.listings, [])

    def test_a_3_0_0_launcher_accepts_the_duplicate_answer(self):
        """3.0.0's bol.report.send reads only "url", and takes it when it is
        a link into the project's issues: then it shows that link."""
        with self.relay() as (url, _relay, _github):
            _post(url, _automatic())
            _, answer = _post(url, _automatic(summary="other machine"))
        issue = str(answer.get("url") or "")
        self.assertRegex(issue, r"\Ahttps://github\.com/Wyze3306/"
                                r"BedrockOnLinux/issues/\d+\Z")
        self.assertEqual(answer["number"], 401)

    def test_a_dry_run_files_nothing(self):
        with self.relay(BOL_RELAY_DRY_RUN="1") as (url, _relay, github):
            status, answer = _post(url, _report())
            self.assertEqual((status, answer["number"]), (200, 0))
            self.assertEqual(github.issues, [])


if __name__ == "__main__":
    unittest.main()
