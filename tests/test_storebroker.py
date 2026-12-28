"""bol.storebroker: the Store questions a running title asks the launcher."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bol import storebroker

TOKEN = "eyJhbGciOiJSUzI1NiJ9.eyJhIjoxfQ.c2ln-_bmF0dXJl"
DUNGEONS = {"title": "dungeons", "product": "9P8MK4NC0LJB"}
DUNGEONS2 = {"title": "dungeons2", "product": "9P5786PJB9RP"}


def request(products=("9P8MK4NC0LJB",), string="nonce"):
    return "\n".join(
        ["license-token", str(len(products)), *products, string]).encode()


class ParseTests(unittest.TestCase):
    def test_products_and_the_titles_string(self):
        self.assertEqual(storebroker.parse(request(("A1", "B2"), "x")),
                         (["A1", "B2"], "x"))

    def test_the_titles_string_is_kept_as_it_is(self):
        string = ' {"a": 1}\r\nnext\n é \n'
        self.assertEqual(storebroker.parse(request(string=string))[1], string)

    def test_what_the_engine_never_writes_is_refused(self):
        for data in (b"", b"license-token", b"other\n1\nA\nx",
                     b"license-token\n0\nx", b"license-token\n-1\nA\nx",
                     b"license-token\n2\nA\nx", b"license-token\n1\nA\n",
                     b"license-token\n999\nA\nx",
                     b"license-token\n1\n--help\nx",
                     b"license-token\n1\nA\n\xff\xfe"):
            with self.subTest(data=data), \
                    self.assertRaises(storebroker.BadRequest):
                storebroker.parse(data)


class LicenseTokenTests(unittest.TestCase):
    def _ask(self, **result):
        done = subprocess.CompletedProcess(
            [], result.pop("code", 0), result.pop("out", b""),
            result.pop("err", b""))
        with mock.patch("bol.xodus.ensure_cli", return_value=Path("/x/cli")), \
                mock.patch("bol.xodus._env", return_value={"HOME": "/h"}), \
                mock.patch.object(storebroker.subprocess, "run",
                                  return_value=done) as run:
            return storebroker.license_token("P1", ["A", "B"], "é\n"), run

    def test_the_string_goes_over_standard_input(self):
        answer, run = self._ask(out=TOKEN.encode() + b"\n")
        self.assertEqual(answer, (TOKEN, None))
        self.assertEqual(run.call_args.args[0],
                         ["/x/cli", "license-token", "P1", "A", "B"])
        self.assertEqual(run.call_args.kwargs["input"], "é\n".encode())

    def test_a_refusal_says_why(self):
        (token, why), _ = self._ask(code=1, err=b"note\nHTTP 403: refused\n")
        self.assertIsNone(token)
        self.assertEqual(why, "HTTP 403: refused")

    def test_what_is_no_token_is_not_passed_on(self):
        for out in (b"", b"hello", b"a.b", TOKEN.encode() + b"\nmore"):
            with self.subTest(out=out):
                self.assertIsNone(self._ask(out=out)[0][0])

    def test_no_answer_in_time(self):
        with mock.patch("bol.xodus.ensure_cli", return_value=Path("/x/cli")), \
                mock.patch("bol.xodus._env", return_value={}), \
                mock.patch.object(
                    storebroker.subprocess, "run",
                    side_effect=subprocess.TimeoutExpired("cli", 1)):
            token, why = storebroker.license_token("P1", ["A"], "x")
        self.assertIsNone(token)
        self.assertIn("did not answer", why)


class BrokerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "store"
        self.folder.mkdir()
        self.asked = []
        self.answer = (TOKEN, None)
        self.said = []
        for name in ("info", "warn"):
            patch = mock.patch.object(storebroker, name, self.said.append)
            patch.start()
            self.addCleanup(patch.stop)
        self.broker = storebroker.Broker(self.folder, "P1", self._ask)

    def _ask(self, *asked):
        self.asked.append(asked)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def _leave(self, name="12-1.request", data=None):
        (self.folder / name).write_bytes(request() if data is None else data)

    def _files(self):
        return sorted(path.name for path in self.folder.iterdir())

    def test_a_token_is_handed_over(self):
        self._leave()
        self.broker.answer_waiting()
        self.assertEqual(self.asked, [("P1", ["9P8MK4NC0LJB"], "nonce")])
        self.assertEqual(self._files(), ["12-1.answer"])
        answer = self.folder / "12-1.answer"
        self.assertEqual(answer.read_bytes(), b"ok\n" + TOKEN.encode())
        self.assertEqual(answer.stat().st_mode & 0o077, 0)

    def test_the_token_and_the_string_stay_out_of_the_log(self):
        self._leave()
        self.broker.answer_waiting()
        self.answer = (None, "refused")
        self._leave("12-2.request")
        self.broker.answer_waiting()
        self.assertEqual(len(self.said), 2)
        for line in self.said:
            self.assertNotIn(TOKEN, line)
            self.assertNotIn("nonce", line)

    def test_every_failure_is_answered(self):
        for answer in ((None, "HTTP 403"), RuntimeError("no session")):
            with self.subTest(answer=answer):
                self.answer = answer
                self._leave()
                self.broker.answer_waiting()
                self.assertEqual((self.folder / "12-1.answer").read_bytes(),
                                 b"error\n")

    def test_a_damaged_request_is_answered_without_asking(self):
        self._leave(data=b"junk")
        self._leave("12-2.request",
                    data=b"x" * (storebroker.MAX_REQUEST + 1))
        self.broker.answer_waiting()
        self.assertEqual(self.asked, [])
        self.assertEqual(self._files(), ["12-1.answer", "12-2.answer"])

    def test_a_link_is_not_followed(self):
        outside = self.folder.parent / "outside"
        outside.write_bytes(request())
        os.symlink(outside, self.folder / "12-1.request")
        self.broker.answer_waiting()
        self.assertEqual(self.asked, [])
        self.assertTrue(outside.exists())

    def test_other_files_are_left_alone(self):
        self._leave("12-1.request.new")
        self._leave("other")
        self.broker.answer_waiting()
        self.assertEqual(self._files(), ["12-1.request.new", "other"])

    def test_a_session_answers_until_it_is_stopped(self):
        self.broker.start()
        self._leave()
        answer = self.folder / "12-1.answer"
        deadline = time.monotonic() + 5
        while not answer.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(answer.exists())
        self.broker.stop()
        self.assertFalse(self.folder.exists())
        self.broker._thread.join(5)
        self.assertFalse(self.broker._thread.is_alive())


class PrepareTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(storebroker, "DATA", Path(folder.name))
        patch.start()
        self.addCleanup(patch.stop)

    def test_dungeons_gets_a_folder_of_its_own(self):
        env = {}
        broker = storebroker.prepare(env, DUNGEONS, True)
        self.addCleanup(broker.stop)
        self.assertEqual(broker.product, "9P8MK4NC0LJB")
        self.assertEqual(broker.folder.stat().st_mode & 0o077, 0)
        self.assertEqual(env[storebroker.VARIABLE],
                         "Z:" + str(broker.folder).replace("/", "\\"))

    def test_dungeons_ii_asks_for_all_its_products(self):
        # #537: the request names the game and its add-ons, and the account
        # is asked about under the game's own product.
        env, asked = {}, []
        broker = storebroker.prepare(env, DUNGEONS2, True)
        self.addCleanup(broker.stop)
        self.assertIn(storebroker.VARIABLE, env)
        broker._ask = lambda *ask: asked.append(ask) or (TOKEN, None)
        (broker.folder / "7-1.request").write_bytes(
            request(("9P5786PJB9RP", "9N0000000001"), "a string"))
        with mock.patch.object(storebroker, "info"):
            broker.answer_waiting()
        self.assertEqual(asked, [("9P5786PJB9RP", ["9P5786PJB9RP",
                                                   "9N0000000001"],
                                  "a string")])
        self.assertTrue((broker.folder / "7-1.answer").exists())

    def test_a_killed_launcher_s_folder_goes_and_a_live_one_s_stays(self):
        live = storebroker.prepare({}, DUNGEONS, True)
        self.addCleanup(live.stop)
        left, new = (live.folder.parent / name
                     for name in ("store-left", "store-new"))
        for folder in (left, new):
            folder.mkdir()
        (left / "12-1.answer").write_bytes(b"error\n")
        for folder in (left, live.folder):
            os.utime(folder, (1, 1))
        second = storebroker.prepare({}, DUNGEONS, True)
        self.addCleanup(second.stop)
        self.assertFalse(left.exists())
        self.assertTrue(new.exists())
        self.assertTrue(live.folder.exists())
        live.stop()
        self.assertFalse(live.folder.exists())

    def test_nothing_for_other_titles_or_offline(self):
        for edition, online in ((DUNGEONS, False), (None, True),
                                ({"title": "bedrock", "product": "X"}, True)):
            with self.subTest(edition=edition, online=online):
                env = {}
                broker = storebroker.prepare(env, edition, online)
                broker.start()
                broker.stop()
                self.assertEqual(env, {})
                self.assertIsNone(broker._thread)


if __name__ == "__main__":
    unittest.main()
