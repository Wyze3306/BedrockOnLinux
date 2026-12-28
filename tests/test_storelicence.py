"""bol.storelicence: the Store's licence tokens for a running game (#537)."""
import os
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bol import storelicence, xodus

GAME = "9P5786PJB9RP"


class Request(unittest.TestCase):
    def test_a_request_is_a_string_then_products(self):
        self.assertEqual(
            storelicence.read_request(f"a-b\n{GAME}\n9NBLGGH2JHXJ\n"),
            ("a-b", [GAME, "9NBLGGH2JHXJ"]))
        self.assertEqual(storelicence.read_request(f"\n{GAME}\n"),
                         ("", [GAME]))

    def test_anything_else_is_refused(self):
        for text in ("", "a\n", "a\n--help\n", "a\n../../etc/pas\n",
                     f"a\x1b\n{GAME}\n", "a" * 1025 + f"\n{GAME}\n",
                     "a\n" + f"{GAME}\n" * 33):
            with self.subTest(text=text[:20]):
                self.assertIsNone(storelicence.read_request(text))


class Ask(unittest.TestCase):
    def ask(self, **result):
        done = subprocess.CompletedProcess([], **result)
        with mock.patch.object(xodus, "_env", return_value={}), \
                mock.patch.object(storelicence.subprocess, "run",
                                  return_value=done) as run:
            answer = storelicence.ask(GAME, [GAME], "--parent")
        self.command = run.call_args[0][0]
        return answer

    def test_the_token_is_microsoft_s(self):
        self.assertEqual(
            self.ask(returncode=0, stdout='{"license_token": "abc"}\n',
                     stderr=""), ("abc", None))
        # A game's string cannot be read as an option.
        self.assertEqual(self.command[1:],
                         ["license-token", "--custom=--parent", GAME, GAME])

    def test_a_refusal_gives_no_token_and_says_why(self):
        token, why = self.ask(
            returncode=1, stdout="secret",
            stderr="the licensing service refused the request (HTTP 401): x")
        self.assertIsNone(token)
        self.assertIn("HTTP 401", why)
        self.assertNotIn("secret", why)

    def test_an_answer_without_a_token_is_none(self):
        for out in ("", "[]", '{"license_token": ""}', '{"license_token": 3}'):
            with self.subTest(out=out):
                token, why = self.ask(returncode=0, stdout=out, stderr="")
                self.assertIsNone(token)
                self.assertTrue(why)


class Broker(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, value in (("DATA", self.root), ("LOGS", self.root)):
            patch = mock.patch.object(storelicence, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.env = {}
        self.path = storelicence.prepare(self.env, {"product": GAME})

    def answer(self, ask, text=f"me\n{GAME}\n"):
        (self.path / "license-7-1.request").write_text(text)
        storelicence.Broker(self.path, GAME, ask).tick()
        return {item.name for item in self.path.iterdir()}

    def test_the_engine_is_told_a_private_folder(self):
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o700)
        self.assertEqual(self.env["WINEGDK_STORE_BROKER"],
                         "Z:" + str(self.path).replace("/", "\\"))

    def test_a_title_the_store_does_not_sell_gets_none(self):
        env = {}
        self.assertIsNone(storelicence.prepare(env, None))
        self.assertEqual(env, {})

    def test_a_request_is_answered_with_the_token(self):
        ask = mock.Mock(return_value=("the-token", None))
        self.assertEqual(self.answer(ask), {"license-7-1.token"})
        ask.assert_called_once_with(GAME, [GAME], "me")
        token = self.path / "license-7-1.token"
        self.assertEqual(token.read_text(), "the-token")
        self.assertEqual(stat.S_IMODE(token.stat().st_mode), 0o600)
        self.assertNotIn("the-token",
                         (self.root / storelicence.LOG_NAME).read_text())

    def test_every_failure_is_an_error_never_a_token(self):
        for ask, text in ((mock.Mock(return_value=(None, "no")), None),
                          (mock.Mock(side_effect=ValueError), None),
                          (mock.Mock(return_value=("t", None)), "x\n--help\n")):
            with self.subTest(ask=ask):
                self.assertEqual(
                    self.answer(ask, text or f"me\n{GAME}\n"),
                    {"license-7-1.error"})
                storelicence.prepare({}, {"product": GAME})

    def test_no_token_outlives_the_session(self):
        broker = storelicence.start_session(self.path, {"product": GAME})
        (self.path / "license-7-1.token").write_text("t")
        broker.stop()
        self.assertEqual(list(self.path.iterdir()), [])

    def test_the_thread_answers(self):
        broker = storelicence.Broker(
            self.path, GAME, lambda *_: ("t", None)).start()
        self.addCleanup(broker.stop)
        (self.path / "license-7-2.request").write_text(f"\n{GAME}\n")
        end = time.monotonic() + 5
        while not (self.path / "license-7-2.token").exists():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.05)
        self.assertEqual((self.path / "license-7-2.token").read_text(), "t")


if __name__ == "__main__":
    unittest.main()
