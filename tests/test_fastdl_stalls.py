"""What bol.fastdl does when connections open and then carry nothing (#542).

The servers here hang for real, and the timeouts are cut to fractions of a
second: no test waits out one of the launcher's own.
"""
# SPDX-License-Identifier: MIT

import http.server
import os
import re
import socket
import socketserver
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bol import fastdl, proxy
from bol.log import Cancelled

KIB = 1024
MIB = 1024 * 1024


class _Server:
    """A range server that does what ``plan(self, start, end)`` says with
    each range but the 1-byte probe's: a number of bytes to send before it
    goes quiet, connection left open (0: not even headers), or None to send
    them all. ``step`` is (bytes, seconds) to send them slowly; with more
    than ``most`` connections at once, every one of them goes quiet."""

    def __init__(self, payload, plan=None, *, address=("127.0.0.1", 0),
                 step=None, delay=0.0, most=0):
        self.payload = payload
        self.ranges = []
        self.probes = 0
        self.at_once = 0
        self.lock = threading.Lock()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _fmt, *_args):
                pass

            def do_GET(self):
                total = len(outer.payload)
                start, end = map(int, re.match(
                    r"bytes=(\d+)-(\d+)", self.headers["Range"]).groups())
                probe = (start, end) == (0, 0)
                with outer.lock:
                    outer.at_once += 1
                    if probe:
                        outer.probes += 1
                    else:
                        outer.ranges.append((start, end))
                try:
                    limit = None if probe or not plan else plan(
                        outer, start, end)
                    if limit == 0:
                        self._until_they_hang_up()
                        self.close_connection = True
                        return
                    if delay and not probe:
                        time.sleep(delay)
                    self.send_response(206)
                    self.send_header("Content-Range",
                                     f"bytes {start}-{end}/{total}")
                    self.send_header("Content-Length", str(end + 1 - start))
                    self.end_headers()
                    body = outer.payload[start:end + 1][:limit]
                    size, pause = step or (len(body) or 1, 0)
                    for at in range(0, len(body), size):
                        if most and outer.at_once > most:
                            body = b""
                            break
                        self.wfile.write(body[at:at + size])
                        self.wfile.flush()
                        if pause:
                            time.sleep(pause)
                    if len(body) < end + 1 - start:
                        self._until_they_hang_up()
                        self.close_connection = True
                except OSError:
                    self.close_connection = True
                finally:
                    with outer.lock:
                        outer.at_once -= 1

            def _until_they_hang_up(self):
                self.connection.settimeout(20)
                self.connection.recv(1)

        class Threaded(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True

        self._srv = Threaded(address, Handler)
        self.address = self._srv.server_address
        self.url = "http://{}:{}/pkg.msixvc".format(*self.address)
        self._thread = threading.Thread(
            target=self._srv.serve_forever, args=(0.05,), daemon=True)
        self._thread.start()

    def close(self):
        self._srv.shutdown()
        self._srv.server_close()
        self._thread.join(timeout=2)


_QUICK = {"SOCKET_TIMEOUT": 0.3, "CONNECT_TIMEOUT": 0.2, "BACKOFF": 0.01,
          "CONTROLLER_TICK": 0.05, "DRY_BYTES": 4 * KIB,
          "DRY_SPELL": 0.4, "DRY_LIMIT": 1.5,
          "DRY_LIMIT_MOVING": 3.0, "GROW_EVERY": 0.2}


class _StallCase(unittest.TestCase):
    def setUp(self):
        for patch in (
                mock.patch.dict(os.environ, {
                    key: "" for key in proxy.PROXY_ENV_KEYS}),
                mock.patch.multiple(fastdl, **_QUICK)):
            patch.start()
            self.addCleanup(patch.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name) / "game.msixvc"
        self.part = Path(tmp.name) / "game.msixvc.part"

    def _serve(self, *args, **options):
        server = _Server(*args, **options)
        self.addCleanup(server.close)
        return server

    def _download(self, urls, payload, within=12.0, **options):
        started = time.monotonic()
        fastdl.download_segmented(urls, self.dest, **options)
        self.assertLess(time.monotonic() - started, within)
        self.assertEqual(self.dest.read_bytes(), payload)


class StallRecoveryTests(_StallCase):
    def test_what_came_before_a_connection_went_quiet_is_kept(self):
        # Every connection carries 100 KB and then nothing more. The bytes
        # received were thrown away with the connection that brought them,
        # so no attempt got further than the one before.
        payload = os.urandom(MIB)
        server = self._serve(payload, lambda *_: 100_000)
        self._download(server.url, payload, workers=4)

    def test_one_range_that_keeps_failing_does_not_stop_the_others(self):
        # Thirteen timeouts in a row of one worker ended the download for
        # all of them, whatever the others were bringing in.
        payload = os.urandom(3 * MIB)
        refused = []

        def plan(_server, start, end):
            if end == len(payload) - 1 and len(refused) < 16:
                refused.append(start)
                return 0
            return None

        server = self._serve(payload, plan)
        with mock.patch.object(fastdl, "SOCKET_TIMEOUT", 0.05):
            self._download(server.url, payload, workers=3)
        self.assertEqual(len(refused), 16)

    def test_too_many_connections_at_once_become_fewer(self):
        # A router, a provider or a filter that carries only so many, and
        # with more than that carries none.
        payload = os.urandom(4 * MIB)
        server = self._serve(payload, most=2, step=(64 * KIB, 0.01))
        self._download(server.url, payload, workers=8)

    def test_a_mirror_that_hangs_is_left_for_the_other(self):
        payload = os.urandom(2 * MIB)
        hangs = self._serve(payload, lambda *_: 0)
        serves = self._serve(payload)
        self._download([hangs.url, serves.url], payload, within=3.0,
                       workers=4)
        # Two of the four workers started there; none came back to it.
        self.assertLessEqual(len(hangs.ranges), 2)

    def test_a_dead_address_is_left_for_another_of_the_same_name(self):
        # One name, two addresses, and the first connects and then carries
        # nothing: a broken IPv6 path, or one dead server of the CDN. Both
        # mirrors have it, so changing mirrors alone stayed on it.
        payload = os.urandom(2 * MIB)
        hangs = self._serve(payload, lambda *_: 0)
        try:
            serves = self._serve(payload,
                                 address=("127.0.0.2", hangs.address[1]))
        except OSError as exc:
            self.skipTest(f"no second loopback address here ({exc})")
        found = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", s.address)
                 for s in (hangs, serves)]
        with mock.patch.object(fastdl.socket, "getaddrinfo",
                               return_value=found):
            port = hangs.address[1]
            self._download([f"http://assets1.test:{port}/p.msixvc",
                            f"http://assets2.test:{port}/p.msixvc"],
                           payload, within=3.0, workers=4)
        self.assertLessEqual(len(hangs.ranges), 4)
        self.assertTrue(serves.ranges)

    def test_a_connection_slow_to_open_is_not_closed_once_it_answers(self):
        # Its clock ran from before it opened, so past STALL_TIMEOUT it was
        # marked as stalled, read once and opened all over again.
        payload = os.urandom(MIB)
        server = self._serve(payload, delay=0.6, step=(64 * KIB, 0.02))
        with mock.patch.object(fastdl, "SOCKET_TIMEOUT", 3.0), \
                mock.patch.object(fastdl, "STALL_TIMEOUT", 0.3):
            self._download(server.url, payload, workers=1)
        self.assertEqual(len(server.ranges), 1)

    def test_a_crawl_moves_to_a_mirror_that_does_better(self):
        # 8 KB/s or so from every connection, for ever: nothing was stalled
        # and nothing was slower than the rest, so it was left at that.
        payload = os.urandom(2 * MIB)
        crawls = self._serve(payload, step=(KIB, 0.12))
        serves = self._serve(payload)
        with mock.patch.multiple(fastdl, CRAWL_AFTER=0.3, CRAWL_EVERY=0.1,
                                 STRAGGLER_GRACE=0.1):
            self._download(crawls.url, payload, workers=4,
                           spares=[serves.url])
        self.assertTrue(serves.ranges)


    def test_a_trickle_that_never_times_out_is_left_too(self):
        # A few bytes a second: each read is answered in time, and together
        # they are worth nothing.
        payload = os.urandom(MIB)
        trickles = self._serve(payload, step=(16, 0.1))
        serves = self._serve(payload)
        self._download(trickles.url, payload, workers=4,
                       spares=[serves.url])
        self.assertTrue(serves.ranges)


class LastPieceTests(_StallCase):
    """All of a package but one hole too small for two workers (#569)."""

    def _resume_with_a_hole(self, size=4 * MIB, hole=900 * KIB):
        payload = os.urandom(size)
        start = 2 * MIB
        kept = bytearray(payload)
        kept[start:start + hole] = bytes(hole)
        self.part.write_bytes(kept)
        fastdl._save_meta(fastdl._meta_path(self.part), size,
                          [(start, start + hole)])
        return payload

    def test_the_last_hole_is_asked_for_in_smaller_pieces(self):
        # One connection had it, and asked for the very same range until the
        # download gave up: here a request that long never gets an answer.
        payload = self._resume_with_a_hole()
        server = self._serve(
            payload, lambda _s, start, end: 0 if end - start >= 256 * KIB
            else None)
        self._download(server.url, payload, workers=8)
        self.assertGreater(len({start for start, _end in server.ranges}), 3)

    def test_the_others_stay_for_a_piece_one_of_them_cannot_get(self):
        # They were gone once nothing was left to split, and the one worker
        # that still had a piece waited out its own pauses by itself.
        payload = self._resume_with_a_hole(hole=64 * KIB)
        first = []

        def plan(_server, start, _end):
            first.append(start)
            return 0 if len(first) == 1 else None

        server = self._serve(payload, plan)
        with mock.patch.object(fastdl, "BACKOFF", 20.0):
            self._download(server.url, payload, within=5.0, workers=4)
        self.assertEqual(len(server.ranges), 2)

    def test_an_answer_that_takes_long_is_waited_for_in_the_end(self):
        # Behind a proxy or a line this slow, every request timed out.
        payload = self._resume_with_a_hole(hole=64 * KIB)
        server = self._serve(payload, delay=0.7)
        with mock.patch.multiple(fastdl, SOCKET_TIMEOUT=0.2, DRY_LIMIT=6.0):
            self._download(server.url, payload, workers=2)


class SpareMirrorTests(_StallCase):
    def test_spares_are_asked_when_the_mirrors_run_dry(self):
        payload = os.urandom(2 * MIB)
        hangs = self._serve(payload, lambda *_: 0)
        spare = self._serve(payload)
        self._download(hangs.url, payload, workers=4, spares=[spare.url])
        self.assertTrue(spare.ranges)

    def test_spares_are_left_alone_while_the_mirrors_deliver(self):
        payload = os.urandom(2 * MIB)
        serves, spare = self._serve(payload), self._serve(payload)
        self._download(serves.url, payload, workers=4, spares=[spare.url])
        self.assertEqual((spare.probes, spare.ranges), (0, []))

    def test_a_spare_starts_the_download_when_no_mirror_answers(self):
        payload = os.urandom(MIB)
        gone = self._serve(payload)
        gone.close()
        spare = self._serve(payload)
        self._download(gone.url, payload, workers=2, spares=[spare.url])

    def test_a_spare_of_another_size_is_not_used(self):
        payload = os.urandom(2 * MIB)
        hangs = self._serve(payload, lambda *_: 100_000)
        other = self._serve(os.urandom(2 * MIB + 1))
        self._download(hangs.url, payload, workers=4, spares=[other.url],
                       within=20.0)


class DryDownloadTests(_StallCase):
    def test_a_fault_of_the_launcher_s_own_is_not_waited_out(self):
        # No mirror and no retry changes it, and the streaming download may
        # well work.
        server = self._serve(os.urandom(MIB))
        started = time.monotonic()
        with mock.patch.object(fastdl, "_pwrite_all",
                               side_effect=AttributeError("pwrite")), \
                self.assertRaises(fastdl.FastDownloadError) as raised:
            self._download(server.url, b"")
        self.assertNotIsInstance(raised.exception, fastdl.DownloadStalled)
        self.assertLess(time.monotonic() - started, 1.0)

    def test_a_dry_download_stops_and_keeps_what_it_has(self):
        payload = os.urandom(2 * MIB)
        serving = threading.Event()
        serving.set()
        server = self._serve(
            payload,
            lambda _s, start, _e: None if start == 0 or not serving.is_set()
            else 0)
        told, lines = [], []
        started = time.monotonic()
        with mock.patch.object(fastdl, "DRY_LIMIT_MOVING", 1.5), \
                self.assertRaisesRegex(fastdl.DownloadStalled,
                                       "Nothing arrived for") as raised:
            fastdl.download_segmented(
                server.url, self.dest, workers=2, on_dry=told.append,
                note=lines.append)
        self.assertLess(time.monotonic() - started, 8)
        self.assertEqual(len(told), 1, told)
        self.assertTrue(raised.exception.starved)
        self.assertIn("timeouts", lines[0])
        held, size = fastdl.kept(self.part)
        # What is missing, which "1.9 GiB of 1.9 GiB" does not say (#569),
        # and from which servers.
        self.assertIn(f"{fastdl._size_text(size - held)} still missing in ",
                      lines[0])
        self.assertRegex(lines[0], r"failures by server: 127\.0\.0\.1 \d+")
        self.assertEqual(size, len(payload))
        self.assertGreaterEqual(held, MIB)

        # The next go asks only for what is missing.
        serving.clear()
        server.ranges.clear()
        self._download(server.url, payload, workers=2)
        self.assertGreaterEqual(min(server.ranges)[0], held)

    def test_mirrors_that_never_answer_are_a_stall_too(self):
        server = self._serve(b"abc")
        server.close()
        with self.assertRaises(fastdl.DownloadStalled) as raised:
            fastdl.download_segmented(server.url, self.dest)
        self.assertFalse(raised.exception.starved)

    def test_a_cancel_does_not_wait_for_a_connection_that_hangs(self):
        payload = os.urandom(2 * MIB)
        server = self._serve(payload, lambda *_: 0)
        cancel = threading.Event()
        threading.Timer(0.5, cancel.set).start()
        started = time.monotonic()
        with mock.patch.object(fastdl, "SOCKET_TIMEOUT", 15.0), \
                self.assertRaises(Cancelled):
            fastdl.download_segmented(server.url, self.dest, workers=4,
                                      cancel_event=cancel)
        self.assertLess(time.monotonic() - started, 3)

    def test_nothing_is_kept_without_a_checkpoint_that_fits(self):
        self.assertEqual(fastdl.kept(self.part), (0, 0))
        self.part.write_bytes(b"abcdef")
        self.assertEqual(fastdl.kept(self.part), (0, 0))
        fastdl._save_meta(fastdl._meta_path(self.part), 6, [(4, 6)])
        self.assertEqual(fastdl.kept(self.part), (4, 6))
        fastdl._save_meta(fastdl._meta_path(self.part), 7, [(4, 6)])
        self.assertEqual(fastdl.kept(self.part), (0, 0))


class _FakeSocket:
    """Connects to anything but the addresses in ``dead``, and says to
    which it was asked to and with how long to do it."""

    asked = []
    dead = ()

    def __init__(self, family, _kind, _proto):
        self.family, self.timeout = family, None

    def settimeout(self, seconds):
        self.timeout = seconds

    def connect(self, where):
        self.asked.append((where[0], self.timeout))
        if where[0] in self.dead:
            raise TimeoutError("timed out")

    def close(self):
        pass


class RouteTests(unittest.TestCase):
    V6, V6B, V4 = "2001:db8::1", "2001:db8::2", "192.0.2.1"

    def setUp(self):
        _FakeSocket.asked = []
        _FakeSocket.dead = ()
        found = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (ip, 80, 0, 0))
                 for ip in (self.V6, self.V6B)]
        found.append((socket.AF_INET, socket.SOCK_STREAM, 6, "",
                      (self.V4, 80)))
        for patch in (
                mock.patch.object(fastdl.socket, "getaddrinfo",
                                  return_value=found),
                mock.patch.object(fastdl.socket, "socket", _FakeSocket)):
            patch.start()
            self.addCleanup(patch.stop)
        self.routes = fastdl._Routes()

    def _connect(self):
        conn = mock.Mock(spec=["bol_route"], bol_route=["direct"])
        self.routes.connect(conn, ("assets1.test", 80), 8.0)
        return conn

    def test_ipv6_that_leads_nowhere_costs_one_short_wait(self):
        _FakeSocket.dead = (self.V6, self.V6B)
        self._connect()
        # The other IPv6 address is on the same dead path: IPv4 comes first.
        self.assertEqual([ip for ip, _t in _FakeSocket.asked],
                         [self.V6, self.V4])
        self.assertEqual(_FakeSocket.asked[0][1], fastdl.CONNECT_TIMEOUT)
        self._connect()
        self.assertEqual(_FakeSocket.asked[-1][0], self.V4)
        self.assertEqual(len(_FakeSocket.asked), 3)

    def test_ipv6_that_carries_nothing_is_left_for_ipv4(self):
        conn = self._connect()
        self.assertEqual(_FakeSocket.asked[-1][0], self.V6)
        self.routes.blame("http://assets1.test/p", conn,
                          TimeoutError("timed out"))
        self._connect()
        self.assertEqual(_FakeSocket.asked[-1][0], self.V4)

    def test_a_server_that_refuses_is_not_the_address_s_fault(self):
        conn = self._connect()
        self.routes.blame("http://assets1.test/p", conn,
                          fastdl._BadStatus(503, "http://assets1.test/p"))
        self._connect()
        self.assertEqual(_FakeSocket.asked[-1][0], self.V6)
        self.assertEqual(self.routes.mirror(
            ["http://assets1.test/p", "http://assets2.test/p"], 0),
            "http://assets2.test/p")

    def test_a_lookup_that_fails_goes_by_the_last_answer(self):
        self._connect()
        with mock.patch.object(fastdl.socket, "getaddrinfo",
                               side_effect=socket.gaierror(-3, "try again")):
            self._connect()
            with self.assertRaises(socket.gaierror):
                fastdl._Routes().connect(mock.Mock(bol_route=[]),
                                         ("assets1.test", 80), 8.0)


class ProxyRouteTests(_StallCase):
    """A proxy that does not get the download through (#525): one the
    launcher only guessed is left out, one the player set is not."""

    def _through_dead_proxy(self, source):
        dead = self._serve(b"abc")
        dead.close()
        payload = os.urandom(MIB)
        serves = self._serve(payload)
        address = "http://{}:{}".format(*dead.address)
        state = proxy.DetectedProxy(http=address, https=address,
                                    source=source)
        with mock.patch.dict(os.environ, {"http_proxy": address,
                                          "HTTP_PROXY": address}), \
                mock.patch.object(fastdl.urllib.request, "proxy_bypass",
                                  return_value=False), \
                mock.patch.object(proxy, "current_status",
                                  return_value=state):
            self._download([serves.url, serves.url + "?2"], payload)

    def test_a_proxy_the_launcher_guessed_is_left_out(self):
        self._through_dead_proxy("probe")

    def test_a_proxy_the_player_set_is_never_gone_round(self):
        for source in ("environment", "gnome", "kde"):
            with self.subTest(source=source), \
                    self.assertRaises(fastdl.DownloadStalled):
                self._through_dead_proxy(source)


if __name__ == "__main__":
    unittest.main()
