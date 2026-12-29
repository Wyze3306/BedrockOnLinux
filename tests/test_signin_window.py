"""A sign-in window that shows nothing of its page (#584, #585)."""
# SPDX-License-Identifier: MIT

import contextlib
import ctypes
import io
import itertools
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from bol import auth, webview, xodus

WHITE = "#ffffff"
FIRST_PAGE = ("Sign-in page loaded: "
              "https://login.live.com/ppsecure/InlineLogin.srf\n")
NEXT_PAGE = "Sign-in page loaded: https://login.live.com/ppsecure/post.srf\n"
OURS = {webview._RENDERER: "1", webview._PAINT: "1"}
# What each process of the window says of font files newer than its fontconfig.
FONT_RULES = ['Fontconfig warning: "/usr/share/fontconfig/conf.avail/'
              f'49-sansserif.conf", line {line}: invalid constant used : math\n'
              for line in range(60)]


class _RendererCase(unittest.TestCase):
    """The renderer a session starts from, and an X11 session."""

    def setUp(self):
        webview._DRAWING["webkit"] = False
        self.addCleanup(webview._DRAWING.update, webkit=False)
        self.session = {k: v for k, v in os.environ.items() if k not in OURS}
        self.session["DISPLAY"] = ":0"
        self._patch(mock.patch.dict(os.environ, self.session, clear=True))
        self._patch(mock.patch.object(webview, "host_webkit_version",
                                      return_value=(2, 54)))
        self.said = []
        for module in (webview, xodus, auth):
            self._patch(mock.patch.object(module, "info", self.said.append))

    def _patch(self, patch):
        patch.start()
        self.addCleanup(patch.stop)


class RendererChoiceTests(_RendererCase):
    def test_a_blank_window_changes_the_renderer_of_the_next_ones(self):
        env = {}
        webview.portable_renderer(env)
        self.assertEqual(env, OURS)
        self.assertTrue(webview.draw_differently(env))
        self.assertEqual(env, {})
        webview.portable_renderer(env)
        self.assertEqual(env, {})

    def test_with_neither_drawing_the_next_sign_in_starts_over(self):
        self.assertTrue(webview.draw_differently(dict(OURS)))
        self.assertFalse(webview.draw_differently({}))
        env = {}
        webview.portable_renderer(env)
        self.assertEqual(env, OURS)

    def test_a_renderer_the_session_set_is_kept(self):
        # As in #584, started with WEBKIT_DISABLE_DMABUF_RENDERER=1 by hand.
        with mock.patch.dict(os.environ, {webview._RENDERER: "1"}):
            env = dict(OURS)
            self.assertFalse(webview.draw_differently(env))
        self.assertEqual(env, OURS)

    def test_the_log_names_the_library_and_the_renderer(self):
        self.assertEqual(
            webview.drawing(OURS),
            "WebKitGTK 2.54, WEBKIT_DISABLE_DMABUF_RENDERER=1 "
            "WEBKIT_SKIA_ENABLE_CPU_RENDERING=1")
        self.assertEqual(webview.drawing({}), "WebKitGTK 2.54, its own "
                                              "renderer")


class WindowWatchTests(_RendererCase):
    def _watch(self, looks, env=None):
        """Feed ``looks``, (colour, pages loaded by then) in turn."""
        self.closed = []
        self.env = dict(OURS) if env is None else env
        watch = webview.WindowWatch(1, self.env,
                                    lambda: self.closed.append(1))
        for colour, pages in looks:
            while watch._pages < pages:
                watch.page_loaded()
            if watch._look(colour, pages):
                break
        return watch

    def test_a_loaded_page_that_never_shows_closes_the_window(self):
        watch = self._watch([(WHITE, 1)] * 5)
        self.assertEqual((watch.blank, self.closed), (WHITE, [1]))
        self.assertEqual(self.env, {})
        self.assertIn("shows nothing of it (#ffffff all over)", self.said[0])

    def test_a_page_that_takes_a_moment_to_show_is_left_alone(self):
        watch = self._watch([(WHITE, 1), (WHITE, 1), ("", 1), (WHITE, 1),
                             (WHITE, 1), ("", 1)])
        self.assertEqual((watch.blank, self.closed), ("", []))
        self.assertEqual(self.env, OURS)
        self.assertIn("showing something", watch.said()[0])

    def test_a_page_still_loading_is_waited_for(self):
        watch = self._watch([(WHITE, 0)] * 10)
        self.assertEqual(self.closed, [])
        self.assertRegex(watch.said()[0], r"blank \(#ffffff all over\)")

    def test_a_sign_in_under_way_is_never_closed(self):
        # The page that hands over the tokens is an empty one, and #584's
        # window went white after the code: closing it loses the sign-in.
        watch = self._watch([("", 1), *[(WHITE, 2)] * 10])
        self.assertEqual((watch.blank, self.closed), ("", []))
        self.assertEqual(len(watch.said()), 1)

    def test_a_window_that_cannot_be_seen_is_left_alone(self):
        watch = self._watch([(None, 1)] * 10)
        self.assertEqual((watch.blank, self.closed, watch.said()),
                         ("", [], []))

    def test_blank_with_both_renderers_leaves_the_window_open(self):
        webview._DRAWING["webkit"] = True
        watch = self._watch([(WHITE, 1)] * 10, env={})
        self.assertEqual((watch.blank, self.closed), ("", []))

    def _run(self, looks):
        """How often a watch that starts by itself looks."""
        asked = []

        def look(_pid):
            asked.append(1)
            return next(looks)

        watch = webview.WindowWatch(1, {}, mock.Mock())
        with mock.patch.object(webview, "window_colour", look), \
                mock.patch.object(webview.WindowWatch, "EVERY", 0):
            watch._run()
        return len(asked)

    def test_a_window_never_found_is_not_looked_for_for_ever(self):
        # Every Wayland window.
        self.assertEqual(self._run(itertools.repeat(None)),
                         webview.WindowWatch.BLIND_LOOKS)

    def test_no_x_server_no_look(self):
        del os.environ["DISPLAY"]
        with mock.patch.object(webview.threading, "Thread") as thread:
            webview.WindowWatch(1, {}, mock.Mock()).start()
        thread.assert_not_called()


class _Window:
    """A sign-in process: what it prints, then open until it is closed."""

    _pids = itertools.count(5000)

    def __init__(self, lines, ends=False):
        self.pid = next(self._pids)
        self.returncode = None
        self._lines = queue.Queue()
        for line in lines:
            self._lines.put(line)
        self.stdout = self
        self._gone = threading.Event()
        if ends:
            self.end(0)

    def end(self, code):
        if self.returncode is None:
            self.returncode = code
            self._lines.put(None)
            self._gone.set()

    def __iter__(self):
        return iter(self._lines.get, None)

    def close(self):
        pass

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if not self._gone.wait(timeout or 20):
            raise subprocess.TimeoutExpired("xodus-cli", timeout)
        return self.returncode


class SignInAgainTests(_RendererCase):
    """Both sign-ins open their window again, drawn another way."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.root = Path(tmp)
        self.log = self.root / "store-login.log"
        self.opened, self.resets = [], []
        self.blank_with = OURS
        self.said = []
        windows = {}

        def popen(_command, env, **_kw):
            drawn = {k: v for k, v in env.items() if k in OURS}
            blank = drawn == self.blank_with
            window = _Window([FIRST_PAGE] if blank else
                             [FIRST_PAGE, NEXT_PAGE, *self.said],
                             ends=not blank)
            self.opened.append(drawn)
            windows[window.pid] = (window, WHITE if blank else "")
            return window

        def close(proc, _timeout):
            proc.end(-15)

        for patch in (
                mock.patch.object(webview, "window_colour",
                                  lambda pid: windows[pid][1]),
                mock.patch.object(webview.WindowWatch, "EVERY", 0.01),
                mock.patch.object(xodus.subprocess, "Popen", popen),
                mock.patch.object(xodus, "_end_process_group", close),
                mock.patch.object(xodus, "reset_webview_state",
                                  lambda *home: self.resets.append(home)),
                mock.patch.object(xodus, "LOGIN_LOG", self.log),
                mock.patch.object(xodus, "warn"),
                mock.patch.object(xodus, "ok")):
            self._patch(patch)

    def _env(self):
        env = {}
        webview.portable_renderer(env)
        return env

    def _store(self):
        pages = []
        with mock.patch.object(
                xodus, "_prepare_login_window",
                side_effect=lambda: ("xodus-cli", self._env())), \
                mock.patch.object(xodus, "_announce_device_registration"), \
                mock.patch.object(xodus, "_link_xbox_live_from_store"), \
                mock.patch.object(xodus, "signed_in", return_value=True):
            done = xodus.login(on_page=lambda: pages.append(1))
        self.assertTrue(done)
        return pages

    def test_font_rules_do_not_push_the_pages_out_of_the_log(self):
        # #603: the 40 lines kept were all about fonts.
        self.blank_with, self.said = None, FONT_RULES
        self._store()
        log = self.log.read_text(encoding="utf-8")
        self.assertIn(FIRST_PAGE + NEXT_PAGE, log)
        self.assertNotIn("Fontconfig", log)
        self.assertIn(FIRST_PAGE + NEXT_PAGE, self._xbox())

    def test_a_line_is_handed_over_as_soon_as_it_is_printed(self):
        # The window is still open: nothing more may come for minutes.
        def printed():
            yield FONT_RULES[0]
            yield FIRST_PAGE
            self.fail("read on before handing the page over")

        self.assertEqual(next(xodus.sign_in_lines(printed())),
                         FIRST_PAGE.rstrip())

    def test_the_store_sign_in_finishes_in_a_second_window(self):
        self._store()
        self.assertEqual(self.opened, [OURS, {}])
        # Half a sign-in left by the first window must not be resumed (#214).
        self.assertEqual(len(self.resets), 1)
        log = self.log.read_text(encoding="utf-8")
        self.assertIn("store sign-in: linked", log)
        self.assertIn("Sign-in window: WebKitGTK 2.54, its own renderer", log)

    def test_the_next_sign_in_starts_from_the_renderer_that_drew(self):
        self._store()
        self._store()
        self.assertEqual(self.opened, [OURS, {}, {}])

    def test_a_window_that_draws_is_opened_once(self):
        self.blank_with = None
        self._store()
        self.assertEqual(self.opened, [OURS])

    def _xbox(self):
        """What the Xbox Live sign-in's log says once it is over."""
        epoch = "d" * 32
        online = mock.Mock()
        native = auth.NativeAuth()
        for folder in ("msa", "winegdk-preauth"):
            (self.root / folder).mkdir()
        (self.root / "winegdk-preauth" / ".account-epoch").write_text(
            epoch + "\n")
        tickets = {"user_token": "ut", "device_rps": "dr"}
        with mock.patch.object(auth, "DATA", self.root), \
                mock.patch.object(auth, "LOGS", self.root / "logs"), \
                mock.patch.object(auth, "MSA_DIR", self.root / "msa"), \
                mock.patch.object(auth, "_prepare_xbl_window",
                                  lambda: ("xodus-cli", self._env())), \
                mock.patch.object(auth, "_xodus_xbl_tickets",
                                  return_value=(tickets, None)), \
                mock.patch.object(auth, "msa_save_for_account_epoch",
                                  return_value=True), \
                mock.patch.object(xodus, "_protect_keyring"), \
                mock.patch.object(xodus, "signed_in", return_value=True), \
                mock.patch.object(auth, "ok"):
            native._flow(None, online, epoch, on_page=mock.Mock())
            log = (self.root / "logs" / auth.XBL_LOGIN_LOG_NAME).read_text(
                encoding="utf-8")
        online.assert_called_once_with()
        return log

    def test_the_xbox_sign_in_finishes_in_a_second_window(self):
        log = self._xbox()
        self.assertEqual(self.opened, [OURS, {}])
        self.assertEqual(self.resets, [(auth.XBL_XODUS_HOME,)])
        self.assertIn("xbox sign-in: linked", log)


class _Function:
    """A library function: takes argtypes and restype, as ctypes' own do."""

    def __init__(self, call):
        self._call = call

    def __call__(self, *args):
        return self._call(*args)


class _X11:
    """libX11 in front of one 600 x 800 window, for _WINDOW_PROBE."""

    ROOT, WINDOW, OTHER = 1, 7, 8
    ATOMS = {b"_NET_CLIENT_LIST": 100, b"_NET_WM_PID": 101}

    def __init__(self, paint, pid=4242, at=(100, 50), viewable=True,
                 screen=(1920, 1080)):
        self.paint, self.pid, self.at = paint, pid, at
        self.viewable, self.screen = viewable, screen
        self.read = None
        self._kept = []

    def __getattr__(self, name):
        if not name.startswith("X"):
            raise AttributeError(name)
        function = _Function(getattr(self, "_" + name[1:]))
        setattr(self, name, function)
        return function

    def _SetErrorHandler(self, handler):
        return None

    def _OpenDisplay(self, name):
        return 0x1000

    def _DefaultRootWindow(self, display):
        return self.ROOT

    def _InternAtom(self, display, name, only_if_exists):
        return self.ATOMS[name]

    def _GetWindowProperty(self, display, window, atom, offset, length,
                           delete, wanted, kind, form, count, rest, data):
        values = {(self.ROOT, 100): [self.OTHER, self.WINDOW],
                  (self.OTHER, 101): [1],
                  (self.WINDOW, 101): [self.pid]}.get((window, atom))
        if values is None:
            return 1
        array = (ctypes.c_ulong * len(values))(*values)
        self._kept.append(array)
        form._obj.value, count._obj.value = 32, len(values)
        data._obj.contents = ctypes.c_ulong.from_buffer(array)
        return 0

    def _GetGeometry(self, display, window, root, x, y, wide, high, border,
                     depth):
        wide._obj.value, high._obj.value = (
            self.screen if window == self.ROOT else (600, 800))
        return 1

    def _TranslateCoordinates(self, display, window, root, x, y, left, top,
                              child):
        left._obj.value, top._obj.value = self.at
        return 1

    def _GetImage(self, display, window, x, y, wide, high, planes, form):
        if not self.viewable:
            return None
        self.read = (x, y, wide, high)
        stride = wide * 4
        pixels = ctypes.create_string_buffer(
            b"".join(self.paint(x + i, y + j)
                     for j in range(high) for i in range(wide)))
        self._kept.append(pixels)
        image = self.XGetImage.restype._type_(
            wide, high, 0, form, ctypes.addressof(pixels), 0, 32, 0, 32, 24,
            stride, 32)
        self._kept.append(image)
        return ctypes.pointer(image)


def _page(x, y):
    """White, with a field in the middle, and noise in the unused byte."""
    inside = 200 <= x < 400 and 350 <= y < 380
    return bytes((0x10, 0x20, 0x30) if inside else (255, 255, 255)) \
        + bytes([(x * y) % 251])


def _white(x, y):
    return b"\xff\xff\xff" + bytes([(x * y) % 251])


def _title_bar(x, y):
    return b"\x30\x20\x10\x00" if y < 60 or x < 5 else b"\x24\x25\x26\x00"


class WindowProbeTests(unittest.TestCase):
    def _probe(self, x11, pid="4242"):
        """What the probe's program ends with and prints, run against x11."""
        said = io.StringIO()
        with mock.patch.object(ctypes, "CDLL", return_value=x11), \
                mock.patch.object(sys, "argv", ["-c", pid]), \
                contextlib.redirect_stdout(said), \
                self.assertRaises(SystemExit) as end:
            exec(compile(webview._WINDOW_PROBE, "probe", "exec"),
                 {"__name__": "__main__"})
        return end.exception.code, said.getvalue().strip()

    def test_a_window_with_a_page_in_it_is_drawn(self):
        self.assertEqual(self._probe(_X11(_page)), (0, "drawn"))

    def test_a_white_window_is_one_colour(self):
        self.assertEqual(self._probe(_X11(_white)), (0, WHITE))

    def test_the_title_bar_gtk_draws_does_not_count(self):
        self.assertEqual(self._probe(_X11(_title_bar)), (0, "#262524"))

    def test_only_what_is_on_the_screen_is_read(self):
        # Asking for more is an error, and no image.
        x11 = _X11(_white, at=(-60, 700), screen=(1280, 1000))
        self.assertEqual(self._probe(x11), (0, WHITE))
        self.assertEqual(x11.read, (60, 120, 510, 180))

    def test_a_window_that_is_not_there_is_no_answer(self):
        self.assertEqual(self._probe(_X11(_white), pid="9")[0], 2)
        self.assertEqual(self._probe(_X11(_white, viewable=False)), (2, ""))
        self.assertEqual(self._probe(_X11(_white, at=(0, 1070))), (2, ""))

    def _answer(self, **result):
        with mock.patch.object(webview.subprocess, "run",
                               **result) as run:
            answer = webview.window_colour(12)
        self.assertEqual(run.call_args.args[0][-1], "12")
        return answer

    def test_what_the_program_says_is_read_strictly(self):
        def done(code, out):
            return {"return_value": subprocess.CompletedProcess([], code, out)}
        self.assertEqual(self._answer(**done(0, "#ffffff\n")), WHITE)
        self.assertEqual(self._answer(**done(0, "drawn\n")), "")
        for code, out in ((2, ""), (1, "#ffffff"), (0, "white"), (0, "")):
            self.assertIsNone(self._answer(**done(code, out)))
        self.assertIsNone(self._answer(side_effect=OSError("no python")))
        self.assertIsNone(self._answer(
            side_effect=subprocess.TimeoutExpired("python", 10)))


# A 400 x 500 white window, listed the way a window manager lists it, with a
# field drawn into it once a line arrives.
_CLIENT = """
import ctypes, os, sys
from ctypes import c_char_p, c_int, c_uint, c_ulong, c_void_p
x = ctypes.CDLL("libX11.so.6")
x.XOpenDisplay.argtypes, x.XOpenDisplay.restype = [c_char_p], c_void_p
x.XDefaultRootWindow.argtypes = [c_void_p]
x.XDefaultRootWindow.restype = c_ulong
x.XCreateSimpleWindow.argtypes = [c_void_p, c_ulong, c_int, c_int, c_uint,
                                  c_uint, c_uint, c_ulong, c_ulong]
x.XCreateSimpleWindow.restype = c_ulong
x.XInternAtom.argtypes = [c_void_p, c_char_p, c_int]
x.XInternAtom.restype = c_ulong
x.XChangeProperty.argtypes = [c_void_p, c_ulong, c_ulong, c_ulong, c_int,
                              c_int, c_void_p, c_int]
x.XMapWindow.argtypes = [c_void_p, c_ulong]
x.XCreateGC.argtypes = [c_void_p, c_ulong, c_ulong, c_void_p]
x.XCreateGC.restype = c_void_p
x.XFillRectangle.argtypes = [c_void_p, c_ulong, c_void_p, c_int, c_int,
                             c_uint, c_uint]
x.XSync.argtypes = [c_void_p, c_int]
display = x.XOpenDisplay(None)
root = x.XDefaultRootWindow(display)
window = x.XCreateSimpleWindow(display, root, 50, 60, 400, 500, 0, 0,
                               0xffffff)
for owner, name, kind, value in (
        (window, b"_NET_WM_PID", 6, os.getpid()),
        (root, b"_NET_CLIENT_LIST", 33, window)):
    x.XChangeProperty(display, owner, x.XInternAtom(display, name, 0), kind,
                      32, 0, ctypes.byref(c_ulong(value)), 1)
x.XMapWindow(display, window)
x.XSync(display, 0)
print("up", flush=True)
sys.stdin.readline()
x.XFillRectangle(display, window, x.XCreateGC(display, window, 0, None),
                 150, 200, 100, 30)
x.XSync(display, 0)
print("drawn", flush=True)
sys.stdin.readline()
"""


@unittest.skipUnless(shutil.which("Xvfb"), "needs Xvfb")
class RealXServerTests(unittest.TestCase):
    """The probe against an X server, which no stand-in can answer for."""

    def test_a_white_window_and_a_drawn_one_are_told_apart(self):
        server = subprocess.Popen(
            ["Xvfb", "-displayfd", "1", "-screen", "0", "1000x800x24",
             "-nolisten", "tcp"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(server.stdout.close)
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        number = server.stdout.readline().strip()
        if not number:
            self.skipTest("Xvfb did not start")
        with mock.patch.dict(os.environ, {"DISPLAY": f":{number}"}):
            client = subprocess.Popen(
                [sys.executable, "-c", _CLIENT], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, text=True)
            with client:
                self.assertEqual(client.stdout.readline().strip(), "up")
                self.assertEqual(webview.window_colour(client.pid), WHITE)
                client.stdin.write("\n")
                client.stdin.flush()
                self.assertEqual(client.stdout.readline().strip(), "drawn")
                self.assertEqual(webview.window_colour(client.pid), "")
                client.stdin.write("\n")
            self.assertIsNone(webview.window_colour(client.pid))


if __name__ == "__main__":
    unittest.main()
