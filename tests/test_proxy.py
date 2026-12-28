"""Unit tests for bol.proxy — local network proxy detection and wiring."""
# SPDX-License-Identifier: MIT

import os
import socket
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from bol import proxy


def _start_tcp_responder(response: bytes):
    """Run a one-shot local TCP server on an ephemeral 127.0.0.1 port."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]
    stop = threading.Event()

    def _serve():
        srv.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                try:
                    conn.settimeout(0.3)
                    conn.recv(512)
                    if response:
                        conn.sendall(response)
                except OSError:
                    pass
        try:
            srv.close()
        except OSError:
            pass

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()
    return port, stop, thread


class ProxySettingsTests(unittest.TestCase):
    def test_enabled_by_default(self):
        self.assertTrue(proxy.enabled({}, environ={}))
        self.assertTrue(proxy.enabled({"auto_detect_proxy": None}, environ={}))
        self.assertFalse(proxy.enabled({"auto_detect_proxy": False}, environ={}))

    def test_env_flag_overrides_settings(self):
        self.assertFalse(
            proxy.enabled({"auto_detect_proxy": True},
                          environ={proxy.ENV: "0"}))
        self.assertTrue(
            proxy.enabled({"auto_detect_proxy": False},
                          environ={proxy.ENV: "1"}))


class ProxyDetectionTests(unittest.TestCase):
    def test_inherited_environment_wins(self):
        env = {"https_proxy": "http://127.0.0.1:9999", "no_proxy": "localhost"}
        detected = proxy.detect(env, probe_ports=False)
        self.assertEqual(detected.source, "environment")
        self.assertEqual(detected.https, "http://127.0.0.1:9999")
        self.assertEqual(detected.address, "http://127.0.0.1:9999")

    def test_gnome_manual_proxy_detected_even_when_http_enabled_is_false(self):
        stdout = "\n".join([
            "org.gnome.system.proxy mode 'manual'",
            "org.gnome.system.proxy use-same-proxy true",
            "org.gnome.system.proxy ignore-hosts ['localhost', '127.0.0.1', '10.0.0.0/8']",
            "org.gnome.system.proxy.http enabled false",
            "org.gnome.system.proxy.http host '127.0.0.1'",
            "org.gnome.system.proxy.http port 7897",
            "org.gnome.system.proxy.https host '127.0.0.1'",
            "org.gnome.system.proxy.https port 7897",
            "org.gnome.system.proxy.socks host '127.0.0.1'",
            "org.gnome.system.proxy.socks port 7897",
        ])

        def fake_run(_cmd, **_kw):
            return subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")

        detected = proxy.detect(
            {}, probe_ports=False, runner=fake_run,
            reachable=lambda h, p: (h, p) == ("127.0.0.1", 7897))
        self.assertEqual(detected.source, "gnome")
        self.assertEqual(detected.http, "http://127.0.0.1:7897")
        self.assertEqual(detected.https, "http://127.0.0.1:7897")
        self.assertIn("10.0.0.0/8", detected.no_proxy)
        self.assertIn("::1", detected.no_proxy)

    def test_gnome_unreachable_proxy_is_skipped(self):
        stdout = "\n".join([
            "org.gnome.system.proxy mode 'manual'",
            "org.gnome.system.proxy.http host '127.0.0.1'",
            "org.gnome.system.proxy.http port 7897",
        ])

        def fake_run(_cmd, **_kw):
            return subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")

        detected = proxy.detect(
            {}, probe_ports=False, runner=fake_run,
            config_home="/nonexistent-bol-test",
            reachable=lambda _h, _p: False)
        self.assertFalse(detected.active)
        self.assertEqual(detected.source, "none")

    def test_kde_kioslaverc_manual_proxy(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "kioslaverc").write_text(
                "[Proxy Settings]\n"
                "ProxyType=1\n"
                "httpProxy=127.0.0.1 7890\n"
                "NoProxyFor=localhost,192.168.0.0/16\n",
                encoding="utf-8",
            )
            no_gnome = lambda _cmd, **_kw: subprocess.CompletedProcess(
                [], 1, stdout="", stderr="")
            detected = proxy.detect(
                {}, probe_ports=False, runner=no_gnome, config_home=tmp,
                reachable=lambda h, p: (h, p) == ("127.0.0.1", 7890))
        self.assertEqual(detected.source, "kde")
        self.assertEqual(detected.http, "http://127.0.0.1:7890")
        self.assertEqual(detected.https, "http://127.0.0.1:7890")
        self.assertIn("192.168.0.0/16", detected.no_proxy)

    def test_http_proxy_probe_accepts_proxy_and_rejects_web_server(self):
        proxy_port, stop1, t1 = _start_tcp_responder(
            b"HTTP/1.1 200 Connection established\r\n\r\n")
        web_port, stop2, t2 = _start_tcp_responder(
            b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
        socks_port, stop3, t3 = _start_tcp_responder(b"\x05\xff")
        try:
            self.assertTrue(proxy._is_http_proxy("127.0.0.1", proxy_port))
            self.assertFalse(proxy._is_http_proxy("127.0.0.1", web_port))
            self.assertFalse(proxy._is_http_proxy("127.0.0.1", socks_port))
            found = proxy._detect_local_ports(
                ports=(web_port, socks_port, proxy_port))
            self.assertIsNotNone(found)
            self.assertEqual(found.source, "probe")
            self.assertEqual(found.http, f"http://127.0.0.1:{proxy_port}")
        finally:
            stop1.set()
            stop2.set()
            stop3.set()
            t1.join(timeout=1)
            t2.join(timeout=1)
            t3.join(timeout=1)


class ProxyApplyToggleTests(unittest.TestCase):
    def setUp(self):
        proxy._reset_for_tests()

    def tearDown(self):
        proxy._reset_for_tests()

    def test_apply_on_and_off_toggles_cleanly(self):
        clean_env = {k: v for k, v in os.environ.items()
                     if k not in proxy.PROXY_ENV_KEYS and k != proxy.ENV}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            proxy._reset_for_tests()
            no_gnome = lambda _cmd, **_kw: subprocess.CompletedProcess(
                [], 1, stdout="", stderr="")
            on_state = proxy.apply(
                settings={"auto_detect_proxy": True},
                runner=no_gnome,
                config_home="/nonexistent-bol-test",
                prober=lambda _h, p: p == 7897,
            )
            self.assertEqual(on_state.source, "probe")
            self.assertTrue(proxy.guessed())
            self.assertEqual(os.environ.get("http_proxy"), "http://127.0.0.1:7897")
            self.assertEqual(os.environ.get("HTTPS_PROXY"), "http://127.0.0.1:7897")

            off_state = proxy.apply(settings={"auto_detect_proxy": False})
            self.assertFalse(off_state.active)
            self.assertFalse(proxy.guessed())
            self.assertNotIn("http_proxy", os.environ)
            self.assertNotIn("HTTPS_PROXY", os.environ)

    def test_apply_never_overwrites_inherited_proxy(self):
        base = {k: v for k, v in os.environ.items()
                if k not in proxy.PROXY_ENV_KEYS and k != proxy.ENV}
        base["http_proxy"] = "http://127.0.0.1:8888"
        with mock.patch.dict(os.environ, base, clear=True):
            proxy._reset_for_tests()
            state = proxy.apply(
                settings={"auto_detect_proxy": False},
                prober=lambda _h, _p: True,
            )
            self.assertEqual(state.source, "environment")
            self.assertFalse(proxy.guessed())
            self.assertEqual(os.environ.get("http_proxy"), "http://127.0.0.1:8888")

    def test_apply_to_env_drops_injected_proxy_when_disabled(self):
        clean_env = {k: v for k, v in os.environ.items()
                     if k not in proxy.PROXY_ENV_KEYS and k != proxy.ENV}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            proxy._reset_for_tests()
            no_gnome = lambda _cmd, **_kw: subprocess.CompletedProcess(
                [], 1, stdout="", stderr="")
            proxy.apply(
                settings={"auto_detect_proxy": True},
                runner=no_gnome,
                config_home="/nonexistent-bol-test",
                prober=lambda _h, p: p == 7897,
            )
            child = dict(os.environ)
            self.assertEqual(child.get("HTTP_PROXY"), "http://127.0.0.1:7897")
            res = proxy.apply_to_env(child, settings={"auto_detect_proxy": False})
            self.assertFalse(res.active)
            self.assertNotIn("HTTP_PROXY", child)
            self.assertNotIn("http_proxy", child)


class GuessedProxyCase(unittest.TestCase):
    """A proxy client that listens on this computer."""

    URL = "https://login.example.test/"

    def setUp(self):
        clean = {k: v for k, v in os.environ.items()
                 if k not in proxy.PROXY_ENV_KEYS and k != proxy.ENV}
        self.listening = [10808]
        self.said = []
        for patch in (
                mock.patch.dict(os.environ, clean, clear=True),
                mock.patch.object(proxy, "_detect_gnome", return_value=None),
                mock.patch.object(proxy, "_detect_kde", return_value=None),
                mock.patch.object(proxy, "_tcp_reachable",
                                  lambda _host, port, *_a, **_kw:
                                  port in self.listening),
                mock.patch.object(proxy, "_is_http_proxy",
                                  lambda _host, port, *_a, **_kw:
                                  port in self.listening),
                mock.patch.object(proxy.time, "monotonic",
                                  lambda: self.clock),
                mock.patch.object(proxy.time, "sleep", self._pass),
                mock.patch.object(proxy, "info", self.said.append)):
            patch.start()
            self.addCleanup(patch.stop)
        proxy._reset_for_tests()
        self.addCleanup(proxy._reset_for_tests)

    clock = 0

    def _pass(self, seconds):
        self.clock += seconds

    def _leave(self, *working):
        """Run leave_dead_guess() where only ``working`` ways get through."""
        self.asked = []

        def answers(_url, through, _timeout):
            self.asked.append(through)
            return through in working
        return proxy.leave_dead_guess(self.URL, answers=answers)


class DeadGuessTests(GuessedProxyCase):
    """One with no working server behind it (#584)."""

    def test_a_guess_that_does_not_get_through_is_left_out(self):
        proxy.apply(settings={})
        self.assertIn("https_proxy", os.environ)
        self.assertTrue(self._leave(None))
        self.assertNotIn("https_proxy", os.environ)
        # And not found again by what starts next, the sign-in window first.
        child = {}
        proxy.apply_to_env(child, settings={})
        self.assertEqual(child, {})
        self.assertIn("port 10808", self.said[0])
        self.assertIn("login.example.test", self.said[0])

    def test_the_other_port_of_the_same_client_goes_too(self):
        self.listening = [10808, 10809]
        self.assertTrue(self._leave(None))
        self.assertFalse(proxy.guessed())
        # The connection without a proxy is only asked about once.
        self.assertEqual(self.asked.count(None), 1)

    def test_a_guess_that_works_is_kept(self):
        self.assertFalse(self._leave("http://127.0.0.1:10808", None))
        self.assertTrue(proxy.guessed())
        self.assertEqual(self.asked, ["http://127.0.0.1:10808"])

    def _leave_when(self, *through_it, takes=0):
        """What comes of a guess that answers so, one request after another,
        each after ``takes`` seconds. The connection without it works."""
        left = list(through_it)

        def answers(_url, through, _timeout):
            if through is None:
                return True
            self._pass(takes)
            return left.pop(0)
        dropped = proxy.leave_dead_guess(self.URL, answers=answers)
        self.assertEqual(left, [])
        return dropped

    def test_one_connection_that_was_cut_does_not_leave_it_out(self):
        self.assertFalse(self._leave_when(False, True))
        self.assertTrue(proxy.guessed())
        self.assertEqual(self.clock, 2)
        # It is one that never gets through that goes.
        self.assertTrue(self._leave_when(False, False))

    def test_one_that_hangs_is_not_waited_for_twice(self):
        self.assertTrue(self._leave_when(False, takes=10))
        self.assertEqual(self.clock, 10)

    def test_a_guess_is_kept_when_nothing_gets_through(self):
        # Offline, or a country where only the proxy will ever get there.
        self.assertFalse(self._leave())
        self.assertTrue(proxy.guessed())
        self.assertEqual(self.said, [])

    def test_a_proxy_the_player_set_is_not_even_asked_about(self):
        os.environ["https_proxy"] = "http://127.0.0.1:10808"
        proxy._reset_for_tests()
        proxy.apply(settings={})
        self.assertFalse(self._leave(None))
        self.assertEqual(self.asked, [])
        self.assertEqual(os.environ["https_proxy"], "http://127.0.0.1:10808")

    def test_the_setting_turned_off_and_on_looks_again(self):
        # The client was still connecting when it was left out.
        self.assertTrue(self._leave(None))
        self.assertFalse(proxy.apply(settings={}).active)
        proxy.apply(settings={proxy.SETTING: False})
        self.assertTrue(proxy.apply(settings={}).active)

    def _restart_in_place(self):
        """What an update, a language or a profile does: the same process
        starts over with the environment it had."""
        kept = dict(os.environ)
        proxy._reset_for_tests()
        os.environ.clear()
        os.environ.update(kept)

    def test_a_restart_in_place_does_not_make_it_the_players(self):
        os.environ["no_proxy"] = "intranet"
        proxy.apply(settings={})
        self.assertIn("https_proxy", os.environ)
        self._restart_in_place()
        proxy.apply(settings={})
        self.assertTrue(proxy.guessed())
        self.assertTrue(self._leave(None))
        self.assertNotIn("https_proxy", os.environ)
        self.assertEqual(os.environ["no_proxy"], "intranet")

    def test_one_the_player_sets_after_that_is_theirs(self):
        proxy.apply(settings={})
        self._restart_in_place()
        for key in ("https_proxy", "HTTPS_PROXY"):
            os.environ[key] = "http://192.0.2.1:3128"
        proxy.apply(settings={})
        self.assertFalse(proxy.guessed())
        self.assertEqual(os.environ["https_proxy"], "http://192.0.2.1:3128")


class OwnRequestsTests(GuessedProxyCase):
    """urllib reads the proxies at its first request, and keeps them."""

    def setUp(self):
        super().setUp()
        kept = urllib.request._opener
        self.addCleanup(urllib.request.install_opener, kept)
        urllib.request.install_opener(None)

    def _goes_to(self):
        """The host and port a request of the launcher's connects to."""
        went = []

        def connect(address, *_a, **_kw):
            went.append(address)
            raise ConnectionRefusedError

        with mock.patch.object(socket, "create_connection", connect), \
                self.assertRaises(OSError):
            urllib.request.urlopen("http://site.example.test/", timeout=1)
        return went[0]

    DIRECT = ("site.example.test", 80)

    def test_a_proxy_found_after_the_first_request_is_used(self):
        self.assertEqual(self._goes_to(), self.DIRECT)
        desktop = proxy.DetectedProxy(http="http://127.0.0.1:3128",
                                      https="http://127.0.0.1:3128",
                                      source="gnome")
        with mock.patch.object(proxy, "_detect_gnome", return_value=desktop):
            proxy.apply(settings={})
        self.assertEqual(self._goes_to(), ("127.0.0.1", 3128))
        # And no longer once the player turns it off in the settings.
        proxy.apply(settings={proxy.SETTING: False})
        self.assertEqual(self._goes_to(), self.DIRECT)

    def test_a_guess_is_used_once_it_was_seen_to_work(self):
        self.assertEqual(self._goes_to(), self.DIRECT)
        proxy.apply(settings={})
        self.assertEqual(self._goes_to(), self.DIRECT)
        self._leave("http://127.0.0.1:10808", None)
        self.assertEqual(self._goes_to(), ("127.0.0.1", 10808))

    def test_a_guess_that_is_left_out_is_left_by_them_too(self):
        proxy.apply(settings={})
        self.assertEqual(self._goes_to(), ("127.0.0.1", 10808))
        self.assertTrue(self._leave(None))
        self.assertEqual(self._goes_to(), self.DIRECT)


class AnswersTests(unittest.TestCase):
    def _through(self, response, url):
        port, stop, thread = _start_tcp_responder(response)
        try:
            return proxy._answers(url, f"http://127.0.0.1:{port}", 5)
        finally:
            stop.set()
            thread.join(2)

    def test_a_tunnel_that_opens_and_leads_nowhere_is_no_answer(self):
        # What the port probe takes for a working proxy.
        self.assertFalse(self._through(
            b"HTTP/1.1 200 Connection established\r\n\r\n",
            "https://login.example.test/"))

    def test_a_refused_tunnel_is_no_answer(self):
        self.assertFalse(self._through(
            b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n",
            "https://login.example.test/"))

    def test_any_answer_of_the_site_counts(self):
        for status in (b"200 OK", b"403 Forbidden",
                       b"302 Found\r\nLocation: http://elsewhere.test/"):
            with self.subTest(status=status):
                self.assertTrue(self._through(
                    b"HTTP/1.1 " + status + b"\r\nContent-Length: 0\r\n\r\n",
                    "http://login.example.test/"))


if __name__ == "__main__":
    unittest.main()
