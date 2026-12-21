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

import contextlib
import errno
import io
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from bol import auth, report, util, xodus
from bol.log import BolError, Cancelled, is_fixable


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
DNS = ("Download failed after 5 attempts: " + URL + "\n<urlopen error "
       "[Errno -3] Temporary failure in name resolution>")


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
                    on_progress=lambda *args: got.append(args),
                    on_retry=lambda *args: retried.append(args)):
            util.download(URL, self.dest, "Xodus downloader")
        # With what it is, for whoever shows it (#481).
        self.assertEqual(got, [(1000, 1500, "Xodus downloader"),
                               (1500, 1500, "Xodus downloader")])
        self.assertEqual(retried, [("github.com", 1, 4)])

    def test_where_it_goes_is_said_before_the_first_byte(self):
        # On a network that answers nothing, the first byte -- or the first
        # failure -- is a minute away, and the line said nothing until then.
        heard = []
        attempts = [urllib.error.URLError(TimeoutError("timed out")),
                    _Body([b"x" * 10])]

        def urlopen(*args, **kwargs):
            heard.append("open")
            answer = attempts.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch.object(util.urllib.request, "urlopen", urlopen), \
                mock.patch.object(util.time, "sleep"), \
                mock.patch.object(util, "warn"), \
                util.download_hooks(
                    on_connect=lambda host: heard.append(("connect", host)),
                    on_retry=lambda host, *a: heard.append(("retry", host))):
            util.download(URL, self.dest, "Xodus downloader")
        # Once, ahead of the first attempt: each later one is a retry.
        self.assertEqual(heard, [("connect", "github.com"), "open",
                                 ("retry", "github.com"), "open"])

    def test_a_download_stopped_before_it_starts_goes_nowhere(self):
        heard = []
        with util.download_hooks(cancelled=lambda: True,
                                 on_connect=heard.append), \
                self.assertRaises(Cancelled):
            util.download(URL, self.dest, "Xodus downloader")
        self.assertEqual(heard, [])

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

        def call():
            _cancelled, on_progress, _on_retry, on_connect = \
                util._download_hooks()
            on_connect("github.com")
            on_progress(1, 2)

        with util.download_hooks(cancelled=lambda: False,
                                 on_progress=lambda *a: heard.append(a),
                                 on_connect=heard.append):
            util.run_until_cancelled(call)
        self.assertEqual(heard, ["github.com", (1, 2)])


class FailureReasonTests(unittest.TestCase):
    def test_reasons_are_said_in_plain_words(self):
        for text, said in (
                (DNS, "github.com could not be found, so this computer looks "
                      "offline"),
                ("<urlopen error [Errno 101] Network is unreachable>",
                 "the network is unreachable"),
                ("<urlopen error timed out>",
                 "the connection to github.com timed out"),
                ("<urlopen error Tunnel connection failed: 502 Bad Gateway>",
                 "the proxy this session uses refused to connect to "
                 "github.com"),
                # A server that cannot serve for now: waited out (#499).
                ("HTTP Error 503: Service Unavailable",
                 "github.com is busy right now (HTTP error 503), so try "
                 "again later"),
                ("HTTP Error 404: Not Found",
                 "github.com answered with HTTP error 404")):
            self.assertEqual(util.download_failure_reason(text, "github.com"),
                             said, text)

    def test_the_last_cause_named_is_the_one_that_ended_it(self):
        text = ("connection dropped (timed out)\n<urlopen error [Errno -3] "
                "Temporary failure in name resolution>")
        self.assertIn("could not be found",
                      util.download_failure_reason(text, "github.com"))

    def test_an_unknown_cause_is_not_guessed(self):
        self.assertIsNone(util.download_failure_reason("odd", "github.com"))

    def test_an_error_in_the_session_language_is_read_by_its_number(self):
        """The window runs in the player's locale, and so do the system's
        words for an errno: "[Errno 104] Förbindelse borttagen av partnern"
        was a reset connection that no English pattern read (#525)."""
        for code, words, said in (
                (errno.ECONNRESET, "Förbindelse borttagen av partnern",
                 "the connection to github.com was cut"),
                (errno.ENETUNREACH, "Nätverket kan inte nås",
                 "the network is unreachable"),
                (errno.ECONNREFUSED, "Förbindelsen vägrades",
                 "github.com refused the connection"),
                (errno.ETIMEDOUT, "Förbindelsens tidsgräns överskreds",
                 "the connection to github.com timed out")):
            text = f"<urlopen error [Errno {code}] {words}>"
            self.assertEqual(util.download_failure_reason(text, "github.com"),
                             said, text)

    def test_a_name_that_did_not_resolve_is_read_by_its_number(self):
        if socket.EAI_AGAIN >= 0:
            self.skipTest("getaddrinfo() errors are negative on glibc only")
        text = (f"<urlopen error [Errno {socket.EAI_AGAIN}] Tillfälligt fel "
                "vid namnuppslagning>")
        self.assertIn("could not be found",
                      util.download_failure_reason(text, "github.com"))

    def test_what_python_says_of_a_cut_or_an_intercepted_connection(self):
        for text, said in (
                # The connection closed before the end of the file (#519).
                ("IncompleteRead(0 bytes read, 336139319 more expected)",
                 "the connection to github.com was cut"),
                ("<urlopen error [SSL: UNEXPECTED_EOF_WHILE_READING] EOF "
                 "occurred in violation of protocol (_ssl.c:1000)>",
                 "the connection to github.com was cut"),
                # What answered does not speak TLS (#525).
                ("<urlopen error [SSL: WRONG_VERSION_NUMBER] wrong version "
                 "number (_ssl.c:1001)>",
                 "the secure connection to github.com was answered by "
                 "something else than github.com, so a proxy, a VPN, a "
                 "filtering antivirus or router, or a captive portal on this "
                 "network is in the way")):
            self.assertEqual(util.download_failure_reason(text, "github.com"),
                             said, text)

    def test_an_errno_of_another_meaning_is_not_read_as_a_network_one(self):
        self.assertIsNone(util.download_failure_reason(
            f"[Errno {errno.ENOENT}] No such file or directory", "github.com"))


class HelperDownloadFailureTests(unittest.TestCase):
    """What the sign-in's error box said: download()'s last words, a URL and
    urllib's "<urlopen error [Errno -3] ...>"."""

    def _failure(self, environ=None):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "xodus"
            with mock.patch.object(xodus, "XODUS_REV", "testrev"), \
                    mock.patch.object(xodus, "XODUS_ARCHIVE_SHA256", "ab" * 32), \
                    mock.patch.object(xodus, "XODUS_DIR", target), \
                    mock.patch.object(xodus, "XODUS_BIN", target / "xodus-cli"), \
                    mock.patch.object(xodus, "CACHE", base / "cache"), \
                    mock.patch.object(xodus.sys, "argv",
                                      [str(base / "none" / "launcher")]), \
                    mock.patch.dict(os.environ, environ or {}, clear=False), \
                    mock.patch.object(xodus, "download",
                                      side_effect=BolError(DNS)), \
                    self.assertRaises(xodus.XodusError) as raised:
                os.environ.pop("APPIMAGE", None)
                xodus.ensure_cli()
            return raised.exception

    def test_the_player_is_told_what_failed_and_why(self):
        exc = self._failure({"https_proxy": "", "HTTPS_PROXY": ""})
        message = str(exc)
        self.assertTrue(message.startswith(
            "xodus-cli, the program that signs in to Microsoft and downloads "
            "Minecraft, could not be downloaded: github.com could not be "
            "found, so this computer looks offline."), message)
        self.assertNotIn("urlopen", message)
        self.assertTrue(is_fixable(exc))

    def test_a_proxy_in_the_way_is_named(self):
        exc = self._failure({"https_proxy": "http://127.0.0.1:9"})
        self.assertIn("proxy (https_proxy)", str(exc))


class DownloadNotSavedTests(unittest.TestCase):
    """A download its drive cannot take was "[Errno 28] No space left on
    device", with no word of which drive or what to do, and a folder this
    account may not write in a bare "[Errno 13] Permission denied"."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name) / "cache" / "xodus-cli.tar.gz"

    def _download(self, error, *, at="open"):
        body = _Body([b"x" * 1024])
        patches = [mock.patch.object(util.urllib.request, "urlopen",
                                     return_value=body),
                   mock.patch.object(util, "_pause")]
        if at == "open":
            patches.append(mock.patch("bol.util.open", create=True,
                                      side_effect=error))
        else:
            patches.append(mock.patch.object(Path, "mkdir",
                                             side_effect=error))
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            with self.assertRaises(BolError) as raised:
                util.download(URL, self.dest, "Minecraft's downloader")
        return raised.exception

    def test_a_full_drive_is_said_in_a_sentence(self):
        for code in (errno.ENOSPC, errno.EDQUOT):
            with self.subTest(errno.errorcode[code]):
                exc = self._download(OSError(code, os.strerror(code)))
                self.assertEqual(
                    str(exc), "Minecraft's downloader could not be saved: "
                    f"the drive holding {self.dest.parent} is full. Free "
                    "some space, then try again: the download goes on from "
                    "where it stopped.")
                # Still an OSError with its cause, for whoever sorts them.
                self.assertIsInstance(exc, OSError)
                self.assertEqual(exc.__cause__.errno, code)

    def test_a_folder_it_may_not_write_in_is_said_in_a_sentence(self):
        part = str(self.dest) + ".part"
        exc = self._download(PermissionError(errno.EACCES, "denied", part))
        self.assertIn(f"may not write in {part}", str(exc))
        exc = self._download(OSError(errno.EROFS, "read-only"))
        self.assertIn("is on a drive that is read-only", str(exc))
        exc = self._download(PermissionError(errno.EACCES, "denied",
                                             str(self.dest.parent)),
                             at="mkdir")
        self.assertIn(f"may not write in {self.dest.parent}", str(exc))

    def test_the_downloader_says_it_as_it_is_not_as_the_networks(self):
        full = util.DownloadNotSaved(
            "Minecraft's downloader could not be saved: the drive holding "
            "/x is full.")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "xodus"
            with mock.patch.object(xodus, "XODUS_REV", "testrev"), \
                    mock.patch.object(xodus, "XODUS_ARCHIVE_SHA256",
                                      "ab" * 32), \
                    mock.patch.object(xodus, "XODUS_DIR", target), \
                    mock.patch.object(xodus, "XODUS_BIN",
                                      target / "xodus-cli"), \
                    mock.patch.object(xodus, "CACHE", base / "cache"), \
                    mock.patch.object(xodus.sys, "argv",
                                      [str(base / "none" / "launcher")]), \
                    mock.patch.object(xodus, "download", side_effect=full), \
                    self.assertRaises(BolError) as raised:
                os.environ.pop("APPIMAGE", None)
                xodus.ensure_cli()
        self.assertIs(raised.exception, full)
        self.assertNotIn("internet connection", str(raised.exception))


class StoreSignInBeforeItsWindowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.popen = mock.Mock(side_effect=AssertionError("window opened"))
        for patch in (
                mock.patch.object(xodus, "XODUS_HOME", base / "home"),
                mock.patch.object(xodus, "LOGIN_LOG", base / "login.log"),
                mock.patch.object(xodus, "reset_webview_state"),
                mock.patch.object(xodus, "_env", return_value={}),
                mock.patch.object(xodus, "_announce_device_registration"),
                mock.patch.object(xodus.subprocess, "Popen", self.popen)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(xodus._LOGIN.update, proc=None, attempt=None,
                        cancelled=False)

    def _login_in_thread(self, **kwargs):
        outcome = {}

        def run():
            try:
                outcome["value"] = xodus.login(**kwargs)
            except BaseException as exc:  # noqa: BLE001 - examined below
                outcome["error"] = exc

        thread = threading.Thread(target=run)
        thread.start()
        return thread, outcome

    def test_cancel_before_the_window_stops_it_and_opens_nothing(self):
        downloading, release = threading.Event(), threading.Event()

        def ensure_cli():
            downloading.set()
            release.wait(30)
            return Path("/nonexistent/xodus-cli")

        try:
            with mock.patch.object(xodus, "ensure_cli", ensure_cli):
                thread, outcome = self._login_in_thread()
                self.assertTrue(downloading.wait(5))
                # The launcher sees a sign-in on, and can stop it.
                self.assertTrue(xodus.login_running())
                self.assertTrue(xodus.cancel_login())
                thread.join(5)
                self.assertFalse(thread.is_alive())
        finally:
            release.set()
        self.assertIsInstance(outcome.get("error"), xodus.LoginCancelled)
        self.assertFalse(xodus.login_running())
        time.sleep(0.2)
        self.popen.assert_not_called()

    def test_a_second_sign_in_is_refused_while_the_first_downloads(self):
        downloading, release = threading.Event(), threading.Event()

        def ensure_cli():
            downloading.set()
            release.wait(30)
            raise xodus.XodusError("offline")

        with mock.patch.object(xodus, "ensure_cli", ensure_cli):
            thread, _outcome = self._login_in_thread()
            try:
                self.assertTrue(downloading.wait(5))
                with self.assertRaises(xodus.XodusError) as raised:
                    xodus.login()
                self.assertIn("already open", str(raised.exception))
            finally:
                release.set()
                thread.join(5)

    def test_the_downloads_say_how_far_they_are(self):
        lines = []

        def ensure_cli():
            with mock.patch.object(util.urllib.request, "urlopen",
                                   return_value=_Body([b"x" * 600_000] * 2)):
                util.download(URL, Path(self.tmp_dir()) / "x.tgz", "Xodus")
            raise xodus.XodusError("stop here")

        with mock.patch.object(xodus, "ensure_cli", ensure_cli), \
                self.assertRaises(xodus.XodusError):
            xodus.login(on_status=lines.append)
        self.assertEqual(lines, [
            "Connecting to github.com…",
            "Downloading what the sign-in needs… 0.6 of 1.2 MB",
            "Downloading what the sign-in needs… 1.2 of 1.2 MB"])

    def test_the_window_starting_ends_the_download_lines(self):
        lines = []
        proc = mock.Mock(pid=0, stdout=io.StringIO(""))
        proc.poll.return_value = 0
        proc.wait.return_value = 1
        self.popen.side_effect = None
        self.popen.return_value = proc
        with mock.patch.object(xodus, "ensure_cli",
                               return_value=Path("/nonexistent/xodus-cli")), \
                mock.patch.object(xodus, "signed_in", return_value=False), \
                self.assertRaises(xodus.XodusError):
            xodus.login(on_status=lines.append)
        self.assertEqual(lines, [""])

    def tmp_dir(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, True))
        return tmp


class XboxLiveSignInBeforeItsWindowTests(unittest.TestCase):
    def setUp(self):
        self.popen = mock.Mock(side_effect=AssertionError("window opened"))
        for patch in (
                mock.patch.object(auth, "msa_signed_in", return_value=False),
                mock.patch.object(auth, "_xodus_xbl_env", return_value={}),
                mock.patch.object(auth, "_record_xbl_login"),
                mock.patch.object(xodus, "reset_webview_state"),
                mock.patch.object(auth.subprocess, "Popen", self.popen)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_stopped_sign_in_never_opens_its_window(self):
        # Not even once a new one has started: the stop used to be one flag,
        # which the new start() set back to False (#481).
        first_downloading, release = threading.Event(), threading.Event()
        calls, failed = [], []

        def ensure_cli():
            calls.append(1)
            if len(calls) == 1:
                first_downloading.set()
                release.wait(30)
                return Path("/nonexistent/xodus-cli")
            raise xodus.XodusError("offline")

        na = auth.NativeAuth()
        try:
            with mock.patch.object(xodus, "ensure_cli", ensure_cli):
                na.start(on_failed=failed.append)
                self.assertTrue(first_downloading.wait(5))
                na.stop()
                na.start(on_failed=failed.append)
                deadline = time.monotonic() + 5
                while not failed and time.monotonic() < deadline:
                    time.sleep(0.02)
                release.set()
                time.sleep(0.5)
        finally:
            release.set()
        self.assertEqual(failed, ["offline"])
        self.popen.assert_not_called()

    def test_the_downloads_say_how_far_they_are(self):
        lines, failed = [], []

        def ensure_cli():
            with tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(util.urllib.request, "urlopen",
                                      return_value=_Body([b"x" * 300_000])):
                util.download(URL, Path(tmp) / "x.tgz", "Xodus")
            raise xodus.XodusError("offline")

        na = auth.NativeAuth()
        with mock.patch.object(xodus, "ensure_cli", ensure_cli):
            na._flow(None, None, account_epoch=0, on_failed=failed.append,
                     on_progress=lines.append)
        self.assertEqual(lines, [
            "Connecting to github.com…",
            "Downloading what the sign-in needs… 0.3 of 0.3 MB"])
        self.assertEqual(failed, ["offline"])


class ReportTests(unittest.TestCase):
    def test_a_download_stopped_part_way_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(report, "CACHE", Path(tmp)):
            self.assertEqual(report._not_installed("xodus-cli-*.tar.gz.part"),
                             "not installed")
            (Path(tmp) / "xodus-cli-abc-p15.tar.gz.part").write_bytes(
                b"x" * 1_250_000)
            self.assertEqual(
                report._not_installed("xodus-cli-*.tar.gz.part"),
                "not installed (a download stopped part-way: 1.2 MB in the "
                "cache)")


if __name__ == "__main__":
    unittest.main()
