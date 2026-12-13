"""What a first sign-in downloads before its window opens (#481).

xodus-cli, and the WebKitGTK runtime where the system has none, are fetched
the first time either sign-in runs. That happened behind one unchanging
"Starting sign-in…", with a button that ignored clicks, for as long as the
network took -- five and a half minutes to fail behind a proxy that answers
nothing -- and a stop asked for meanwhile was lost: the window opened a minute
later all the same. These cover what the player hears while it runs, how a
stop is heard, two of them at once, and what a failure says.
"""
# SPDX-License-Identifier: MIT

import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from bol import util
from bol.log import BolError, Cancelled


class _Body:
    """A response that serves ``chunks``, calling ``on_read`` before each."""

    def __init__(self, chunks, on_read=None):
        self.status = 200
        self.headers = {"Content-Length": str(sum(map(len, chunks)))}
        self._chunks = list(chunks)
        self._on_read = on_read

    def read(self, _size=-1):
        if self._on_read:
            self._on_read()
        return self._chunks.pop(0) if self._chunks else b""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


URL = "https://github.com/Wyze3306/BedrockOnLinux/releases/download/files/x.tgz"
class DownloadHooksTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = Path(self.tmp.name) / "xodus-cli.tar.gz"

    def test_a_stop_ends_the_download_and_keeps_what_it_has(self):
        reads, stop = [], threading.Event()

        def on_read():
            reads.append(1)
            if len(reads) == 2:
                stop.set()

        body = _Body([b"x" * 65536] * 4, on_read)
        with mock.patch.object(util.urllib.request, "urlopen",
                               return_value=body), \
                util.download_hooks(cancelled=stop.is_set), \
                self.assertRaises(Cancelled):
            util.download(URL, self.dest, "Xodus downloader")
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.dest.with_suffix(".gz.part").stat().st_size,
                         2 * 65536)

    def test_a_stop_is_heard_while_waiting_to_try_again(self):
        # The waits between attempts add up to half a minute.
        sleeps, stop = [], threading.Event()

        def sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) == 3:
                stop.set()

        unreachable = urllib.error.URLError(OSError(101, "Network is "
                                                         "unreachable"))
        with mock.patch.object(util.urllib.request, "urlopen",
                               side_effect=unreachable), \
                mock.patch.object(util.time, "sleep", sleep), \
                mock.patch.object(util, "warn"), \
                util.download_hooks(cancelled=stop.is_set), \
                self.assertRaises(Cancelled):
            util.download(URL, self.dest, "Xodus downloader")
        self.assertEqual(len(sleeps), 3)

    def test_without_hooks_the_waits_are_what_they_were(self):
        sleeps = []
        unreachable = urllib.error.URLError(OSError(101, "Network is "
                                                         "unreachable"))
        with mock.patch.object(util.urllib.request, "urlopen",
                               side_effect=unreachable), \
                mock.patch.object(util.time, "sleep", sleeps.append), \
                mock.patch.object(util, "warn"), \
                mock.patch.object(util, "die", side_effect=BolError("gone")), \
                self.assertRaises(BolError):
            util.download(URL, self.dest, "Xodus downloader")
        self.assertEqual(sleeps, [2, 4, 8, 15])

    def test_progress_and_retries_reach_whoever_waits(self):
        got, retried = [], []
        attempts = [urllib.error.URLError(TimeoutError("timed out")),
                    _Body([b"x" * 1000, b"y" * 500])]

        def urlopen(*args, **kwargs):
            answer = attempts.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch.object(util.urllib.request, "urlopen", urlopen), \
                mock.patch.object(util.time, "sleep"), \
                mock.patch.object(util, "warn"), \
                util.download_hooks(
                    on_progress=lambda done, total: got.append((done, total)),
                    on_retry=lambda *args: retried.append(args)):
            util.download(URL, self.dest, "Xodus downloader")
        self.assertEqual(got, [(1000, 1500), (1500, 1500)])
        self.assertEqual(retried, [("github.com", 1, 4)])

    def test_a_download_with_a_progress_of_its_own_keeps_it(self):
        own, hooked = [], []
        with mock.patch.object(util.urllib.request, "urlopen",
                               return_value=_Body([b"x" * 10])), \
                util.download_hooks(on_progress=lambda *a: hooked.append(a)):
            util.download(URL, self.dest, "Engine",
                          progress=lambda *a: own.append(a))
        self.assertEqual((own, hooked), ([(10, 10)], []))

    def test_a_stop_is_not_reported_as_a_dropped_connection(self):
        stop = threading.Event()

        def urlopen(*args, **kwargs):
            stop.set()
            raise ConnectionResetError("Connection reset by peer")

        with mock.patch.object(util.urllib.request, "urlopen", urlopen), \
                mock.patch.object(util, "warn") as warned, \
                util.download_hooks(cancelled=stop.is_set), \
                self.assertRaises(Cancelled):
            util.download(URL, self.dest, "Xodus downloader")
        warned.assert_not_called()

    def test_hooks_end_with_their_block(self):
        with util.download_hooks(cancelled=lambda: True):
            with self.assertRaises(Cancelled):
                util.stop_if_cancelled()
        util.stop_if_cancelled()


class InstallLockTests(unittest.TestCase):
    def test_the_second_waits_for_the_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "x.lock"
            order = []

            def second():
                with util.install_lock(lock):
                    order.append("second")

            with util.install_lock(lock):
                order.append("first")
                thread = threading.Thread(target=second)
                thread.start()
                time.sleep(0.5)
                order.append("first done")
            thread.join(5)
            self.assertEqual(order, ["first", "first done", "second"])

    def test_a_stop_is_heard_while_waiting(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "x.lock"
            raised = []

            def second():
                try:
                    with util.download_hooks(cancelled=lambda: True), \
                            util.install_lock(lock):
                        raised.append("entered")
                except Cancelled:
                    raised.append("stopped")

            with util.install_lock(lock):
                thread = threading.Thread(target=second)
                thread.start()
                thread.join(5)
            self.assertEqual(raised, ["stopped"])


class RunUntilCancelledTests(unittest.TestCase):
    def test_what_the_call_returns_or_raises_is_handed_back(self):
        with util.download_hooks(cancelled=lambda: False):
            self.assertEqual(util.run_until_cancelled(lambda: 7), 7)
            with self.assertRaises(BolError):
                util.run_until_cancelled(
                    lambda: (_ for _ in ()).throw(BolError("x")))

    def test_a_stop_gives_up_on_a_call_stuck_on_the_network(self):
        # A DNS server or a proxy that never answers: the download would
        # hear the stop only when its connection timed out.
        stuck, stop = threading.Event(), threading.Event()
        threading.Timer(0.2, stop.set).start()
        began = time.monotonic()
        try:
            with util.download_hooks(cancelled=stop.is_set), \
                    self.assertRaises(Cancelled):
                util.run_until_cancelled(lambda: stuck.wait(30))
            self.assertLess(time.monotonic() - began, 5)
        finally:
            stuck.set()

    def test_the_call_hears_the_same_hooks(self):
        heard = []
        with util.download_hooks(cancelled=lambda: False,
                                 on_progress=lambda *a: heard.append(a)):
            util.run_until_cancelled(
                lambda: util._download_hooks()[1](1, 2))
        self.assertEqual(heard, [(1, 2)])


if __name__ == "__main__":
    unittest.main()
