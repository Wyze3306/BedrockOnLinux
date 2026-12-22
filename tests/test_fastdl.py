"""Unit tests for bol.fastdl and its integration with bol.xodus."""
# SPDX-License-Identifier: MIT

import errno
import hashlib
import http.server
import os
import re
import socketserver
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bol import fastdl, xodus
from bol.log import Cancelled


class _RangeServer:
    """In-process threaded HTTP Range server for offline fastdl tests."""

    def __init__(self, payload: bytes, *, support_range: bool = True,
                 fail_status: int = 0, first_segment=None, overstate: int = 0,
                 trickle=None, range_status: int = 0):
        """``overstate`` adds that many bytes to the Content-Length of each
        range it sends, which never come; ``trickle`` is (bytes, seconds):
        a range sent that many bytes at a time with a pause between;
        ``range_status`` answers every range but the 1-byte probe's with
        that status instead of 206: the whole file for 200."""
        self.payload = payload
        self.support_range = support_range
        self.fail_status = fail_status
        self.range_status = range_status
        self.requests = 0
        self.clients = set()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _fmt, *_args):
                pass

            def do_GET(self):
                outer.requests += 1
                outer.clients.add(self.client_address)
                if outer.fail_status:
                    self.send_response(outer.fail_status)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                total = len(outer.payload)
                rng = self.headers.get("Range")
                if outer.range_status and rng and rng != "bytes=0-0":
                    status = outer.range_status
                    body = outer.payload if status == 200 else b""
                    self.send_response(status)
                    if status == 416:
                        self.send_header("Content-Range", f"bytes */{total}")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if outer.support_range and rng:
                    match = re.match(r"bytes=(\d+)-(\d*)", rng)
                    if match:
                        start = int(match.group(1))
                        end = int(match.group(2)) if match.group(2) else total - 1
                        end = min(end, total - 1)
                        chunk = outer.payload[start:end + 1]
                        content_range = f"bytes {start}-{end}/{total}"
                        if first_segment is not None and outer.requests == 2:
                            content_range, chunk = first_segment
                        probe = rng == "bytes=0-0"
                        extra = 0 if probe else overstate
                        self.send_response(206)
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Range", content_range)
                        self.send_header("Content-Length", str(len(chunk) + extra))
                        self.end_headers()
                        if trickle and not probe:
                            step, pause = trickle
                            try:
                                for at in range(0, len(chunk), step):
                                    self.wfile.write(chunk[at:at + step])
                                    self.wfile.flush()
                                    time.sleep(pause)
                            except OSError:
                                pass
                            return
                        self.wfile.write(chunk)
                        return
                self.send_response(200)
                self.send_header("Content-Length", str(total))
                self.end_headers()
                self.wfile.write(outer.payload)

        class _Threaded(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._srv = _Threaded(("127.0.0.1", 0), Handler)
        self.port = self._srv.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/pkg.msixvc"
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    def close(self):
        self._srv.shutdown()
        self._srv.server_close()
        self._thread.join(timeout=2)


class SegmentTableTests(unittest.TestCase):
    def test_work_stealing_preserves_exact_partition(self):
        table = fastdl.SegmentTable.fresh(10 * 1024 * 1024, 2, min_split=256 * 1024)
        a = table.claim(0, 256 * 1024)
        b = table.claim(1, 256 * 1024)
        self.assertIsNotNone(a)
        self.assertIsNotNone(b)
        self.assertNotEqual(a, b)
        c = table.claim(2, 256 * 1024)
        self.assertIsNotNone(c)
        self.assertEqual(len(table.segs), 3)

        ranges = sorted((s.start, s.end) for s in table.segs)
        self.assertEqual(ranges[0][0], 0)
        for prev, nxt in zip(ranges, ranges[1:]):
            self.assertEqual(prev[1], nxt[0])
        self.assertEqual(ranges[-1][1], table.size)

        take, complete, _aborted = table.reserve(c, 1 << 30)
        self.assertTrue(complete)
        self.assertEqual(take, table.segs[c].end - table.segs[c].start)

    def test_remaining_checkpoint_roundtrip(self):
        table = fastdl.SegmentTable.from_remaining(1000, [(100, 200), (500, 1000)])
        self.assertEqual(table.remaining(), [(100, 200), (500, 1000)])
        self.assertEqual(table.downloaded(), 400)
        self.assertFalse(table.complete())


class SegmentedDownloadTests(unittest.TestCase):
    def setUp(self):
        self._no_proxy = mock.patch.dict(
            os.environ,
            {k: "" for k in ("http_proxy", "HTTP_PROXY", "https_proxy",
                             "HTTPS_PROXY", "all_proxy", "ALL_PROXY")},
        )
        self._no_proxy.start()
        self.addCleanup(self._no_proxy.stop)

    def test_parallel_download_matches_sha256(self):
        payload = os.urandom(3 * 1024 * 1024 + 12345)
        expected = hashlib.sha256(payload).hexdigest()
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        seen_progress = []

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "game.msixvc"
            fastdl.download_segmented(
                server.url,
                dest,
                workers=6,
                progress=lambda d, t: seen_progress.append((d, t)),
            )
            self.assertTrue(dest.is_file())
            self.assertEqual(hashlib.sha256(dest.read_bytes()).hexdigest(), expected)
            self.assertFalse((Path(tmp) / "game.msixvc.part").exists())
            self.assertFalse((Path(tmp) / "game.msixvc.part.meta").exists())
        self.assertTrue(seen_progress)
        self.assertEqual(seen_progress[-1], (len(payload), len(payload)))

    def test_resumes_only_remaining_holes(self):
        payload = os.urandom(2 * 1024 * 1024)
        server = _RangeServer(payload)
        self.addCleanup(server.close)

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "resume.msixvc"
            part = dest.with_name(dest.name + ".part")
            meta = fastdl._meta_path(part)
            # Pre-populate first 1.5 MiB and mark only last 512 KiB as remaining.
            half = len(payload) - (512 * 1024)
            part.write_bytes(payload[:half] + b"\x00" * (len(payload) - half))
            fastdl._save_meta(meta, len(payload), [(half, len(payload))])

            progress = []
            fastdl.download_segmented(server.url, dest, workers=4,
                                      progress=lambda done, total: progress.append(done))
            self.assertEqual(progress[0], half)
            self.assertEqual(dest.read_bytes(), payload)

    def test_one_connection_can_fill_several_holes_with_short_writes(self):
        payload = b"abcdefghij"
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        pwrite = os.pwrite

        def short_write(fd, data, offset):
            return pwrite(fd, data[:2], offset)

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "game"
            part = Path(tmp) / "game.part"
            part.write_bytes(b"....efg...")
            fastdl._save_meta(fastdl._meta_path(part), len(payload), [(0, 4), (7, 10)])
            with mock.patch.object(os, "pwrite", short_write):
                fastdl.download_segmented(server.url, dest, workers=1)
            self.assertEqual(dest.read_bytes(), payload)
            self.assertEqual(server.requests, 3)
            self.assertEqual(len(server.clients), 2)  # Probe and one keep-alive connection.

    def test_a_bad_checkpoint_restarts_the_whole_download(self):
        payload = b"abcdef"
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "game"
            part = Path(tmp) / "game.part"
            for bad in ([2, 7], [2], [2, None], [2, "six"], [2, 5.5], [False, 6]):
                with self.subTest(bad=bad):
                    part.write_bytes(bytes(len(payload)))
                    fastdl._save_meta(fastdl._meta_path(part), len(payload),
                                      [(0, 2), bad])
                    fastdl.download_segmented(server.url, dest)
                    self.assertEqual(dest.read_bytes(), payload)

    def test_a_larger_part_file_does_not_leave_a_tail(self):
        payload = b"new"
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "game"
            (Path(tmp) / "game.part").write_bytes(b"old package")
            fastdl.download_segmented(server.url, dest)
            self.assertEqual(dest.read_bytes(), payload)

    def test_mirror_failover_uses_healthy_mirror(self):
        payload = os.urandom(1536 * 1024)
        bad = _RangeServer(payload, fail_status=503)
        good = _RangeServer(payload)
        self.addCleanup(bad.close)
        self.addCleanup(good.close)

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "mirror.msixvc"
            fastdl.download_segmented([bad.url, good.url], dest, workers=4)
            self.assertEqual(dest.read_bytes(), payload)

    def test_a_mirror_without_ranges_is_left_at_once(self):
        """A mirror that answers a range request with the whole file (200)
        or with "Range Not Satisfiable" (416) does not serve ranges: each
        worker retried it about 40 s before the download gave up and the
        streaming download could start."""
        payload = os.urandom(1536 * 1024)
        for status in (200, 416):
            with self.subTest(status=status):
                server = _RangeServer(payload, range_status=status)
                self.addCleanup(server.close)
                notes = []
                with tempfile.TemporaryDirectory() as tmp:
                    started = time.monotonic()
                    with self.assertRaisesRegex(
                            fastdl.FastDownloadError,
                            "does not serve byte ranges"):
                        fastdl.download_segmented(
                            server.url, Path(tmp) / "game", workers=4,
                            note=notes.append)
                    self.assertLess(time.monotonic() - started, 5)
                # The probe, then at most one range per worker.
                self.assertLessEqual(server.requests, 1 + 4)
                self.assertTrue(any(f"HTTP {status} answers" in line
                                    for line in notes), notes)

    def test_the_other_mirror_takes_over_from_one_without_ranges(self):
        payload = os.urandom(1536 * 1024)
        for status in (200, 416):
            with self.subTest(status=status):
                bad = _RangeServer(payload, range_status=status)
                good = _RangeServer(payload)
                self.addCleanup(bad.close)
                self.addCleanup(good.close)
                with tempfile.TemporaryDirectory() as tmp:
                    dest = Path(tmp) / "game"
                    started = time.monotonic()
                    fastdl.download_segmented([bad.url, good.url], dest,
                                              workers=4)
                    self.assertLess(time.monotonic() - started, 5)
                    self.assertEqual(dest.read_bytes(), payload)
                self.assertLessEqual(bad.requests, 1 + 4)

    def test_an_empty_segment_counts_as_a_failure(self):
        server = _RangeServer(b"abcdef", first_segment=("bytes 0-5/6", b""))
        self.addCleanup(server.close)
        lines = []
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "game"
            fastdl.download_segmented(server.url, dest, note=lines.append)
            self.assertEqual(dest.read_bytes(), b"abcdef")
        # Asked again after a pause, not at once and for ever.
        self.assertEqual(server.requests, 3)
        self.assertEqual(lines, ["-- fast download: answers cut short: 1"])

    def test_a_mirror_sending_the_wrong_range_is_skipped_on_resume(self):
        payload = b"abcdef"
        bad = _RangeServer(payload, first_segment=("bytes 0-2/6", b"abc"))
        good = _RangeServer(payload)
        self.addCleanup(bad.close)
        self.addCleanup(good.close)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "game"
            part = Path(tmp) / "game.part"
            part.write_bytes(b"abc\x00\x00\x00")
            fastdl._save_meta(fastdl._meta_path(part), len(payload), [(3, 6)])
            fastdl.download_segmented([bad.url, good.url], dest)
            self.assertEqual(dest.read_bytes(), payload)
            self.assertEqual(good.requests, 2)

    def test_a_short_read_keeps_the_prefix_and_switches_mirrors(self):
        bad = _RangeServer(b"abcdef", first_segment=("bytes 0-5/6", b"abc"))
        good = _RangeServer(b"XYZdef")
        self.addCleanup(bad.close)
        self.addCleanup(good.close)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "game"
            fastdl.download_segmented([bad.url, good.url], dest)
            self.assertEqual(dest.read_bytes(), b"abcdef")
            self.assertEqual(good.requests, 2)

    def test_a_range_is_done_once_its_bytes_are_in(self):
        # A mirror or proxy whose Content-Length promises more than it sends,
        # the connection left open: the worker had every byte of its range
        # and still waited for a whole chunk, until the socket timed out --
        # at every retry, so the download never got past that range.
        payload = os.urandom(300 * 1024)
        server = _RangeServer(payload, overstate=5000)
        self.addCleanup(server.close)
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(fastdl, "SOCKET_TIMEOUT", 2.0):
            dest = Path(tmp) / "game"
            fastdl.download_segmented(server.url, dest, workers=1)
            self.assertEqual(dest.read_bytes(), payload)
        self.assertEqual(server.requests, 2)

    def test_a_cancel_is_not_held_up_by_a_slow_mirror(self):
        # 1 KiB every 50 ms: a worker that waited for a whole 64 KiB chunk
        # before looking at the cancel kept it waiting three seconds here,
        # and a minute from a mirror sending 1 KiB a second.
        payload = os.urandom(1024 * 1024)
        server = _RangeServer(payload, trickle=(1024, 0.05))
        self.addCleanup(server.close)
        cancel = threading.Event()
        timer = threading.Timer(0.3, cancel.set)
        self.addCleanup(timer.cancel)
        with tempfile.TemporaryDirectory() as tmp:
            started = time.monotonic()
            timer.start()
            with self.assertRaises(Cancelled):
                fastdl.download_segmented(server.url, Path(tmp) / "game",
                                          workers=1, cancel_event=cancel)
            self.assertLess(time.monotonic() - started, 1.5)

    def test_a_checkpoint_is_saved_only_once_its_bytes_are_on_disk(self):
        # A resume trusts every byte outside the checkpoint's holes, in a
        # preallocated file: a checkpoint saved before its bytes reached the
        # disk resumes a crash over zeros and calls the package whole (#468).
        server = _RangeServer(b"abcdef", first_segment=("bytes 0-5/6", b"abc"))
        self.addCleanup(server.close)
        events = []
        real_sync = getattr(os, "fdatasync", os.fsync)
        real_save = fastdl._save_meta

        def sync(fd):
            events.append("sync")
            return real_sync(fd)

        def save(meta, size, remaining):
            events.append(("save", [tuple(hole) for hole in remaining]))
            return real_save(meta, size, remaining)

        def progress(done, _total):
            if done:    # The three bytes are in: the mirror goes away.
                server.fail_status = 503

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(fastdl, "CONTROLLER_TICK", 0.05), \
                mock.patch.object(fastdl, "DRY_LIMIT", 0.5), \
                mock.patch.object(fastdl, "DRY_LIMIT_MOVING", 0.5), \
                mock.patch.object(fastdl.os, "fdatasync", sync, create=True), \
                mock.patch.object(fastdl, "_save_meta", save):
            with self.assertRaises(fastdl.DownloadStalled):
                fastdl.download_segmented(server.url, Path(tmp) / "game",
                                          progress=progress)
            left = fastdl._load_meta(
                fastdl._meta_path(Path(tmp) / "game.part"), 6)
        self.assertEqual(left, [(3, 6)])
        saves = [i for i, event in enumerate(events) if event != "sync"]
        # The one written with the preallocation claims nothing yet.
        self.assertEqual(events[saves[0]], ("save", [(0, 6)]))
        self.assertGreater(len(saves), 1)
        for i in saves[1:]:
            self.assertEqual(events[i - 1], "sync")

    def test_a_checkpoint_that_cannot_be_synced_is_not_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            meta = Path(tmp) / "game.part.meta"
            fastdl._save_meta(meta, 6, [(0, 6)])
            with mock.patch.object(fastdl.os, "fdatasync", create=True,
                                   side_effect=OSError(5, "I/O error")):
                fastdl._checkpoint(0, meta, 6, [(3, 6)])
            self.assertEqual(fastdl._load_meta(meta, 6), [(0, 6)])

    def test_a_part_file_that_is_a_link_is_replaced_not_written_through(self):
        payload = b"abcdef"
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        with tempfile.TemporaryDirectory() as tmp:
            elsewhere = Path(tmp) / "elsewhere"
            elsewhere.write_bytes(b"keep me")
            dest = Path(tmp) / "game"
            (Path(tmp) / "game.part").symlink_to(elsewhere)
            fastdl.download_segmented(server.url, dest)
            self.assertEqual(dest.read_bytes(), payload)
            self.assertFalse(dest.is_symlink())
            self.assertEqual(elsewhere.read_bytes(), b"keep me")

    def test_a_part_file_that_cannot_be_written_is_a_fast_download_error(self):
        # The caller falls back to the streaming download on this error
        # alone; a bare OSError ended the whole install instead.
        server = _RangeServer(b"abcdef")
        self.addCleanup(server.close)
        real_open = os.open

        def refuse(path, flags, *args, **kwargs):
            if str(path).endswith(".part"):
                raise PermissionError(13, "Permission denied", str(path))
            return real_open(path, flags, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(fastdl.os, "open", refuse):
            with self.assertRaises(fastdl.FastDownloadError):
                fastdl.download_segmented(server.url, Path(tmp) / "game")

    def test_a_disk_without_room_is_said_before_anything_downloads(self):
        # The failed preallocation used to fall back to a sparse file: the
        # download then ran until the disk was full and failed every write.
        server = _RangeServer(os.urandom(1024 * 1024))
        self.addCleanup(server.close)
        no_room = OSError(errno.ENOSPC, "No space left on device")
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(fastdl.os, "posix_fallocate",
                                  side_effect=no_room):
            with self.assertRaises(fastdl.FastDownloadError) as caught:
                fastdl.download_segmented(server.url, Path(tmp) / "game")
        self.assertIn("No space left on device", str(caught.exception))
        self.assertIn("1.0 MiB for", str(caught.exception))
        self.assertEqual(server.requests, 1)    # The probe alone.

    def test_a_file_system_that_cannot_preallocate_still_downloads(self):
        payload = os.urandom(1024 * 1024)
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(fastdl.os, "posix_fallocate",
                                  side_effect=OSError(errno.EOPNOTSUPP,
                                                      "Not supported")):
            dest = Path(tmp) / "game"
            fastdl.download_segmented(server.url, dest)
            self.assertEqual(dest.read_bytes(), payload)

    def test_a_write_the_disk_refuses_stops_the_download_at_once(self):
        # It was retried like a network fault, by every worker: 40 s of
        # requests before giving up, and counted as connection errors.
        server = _RangeServer(os.urandom(1024 * 1024))
        self.addCleanup(server.close)
        lines = []
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(fastdl.os, "pwrite", side_effect=OSError(
                    errno.ENOSPC, "No space left on device")):
            with self.assertRaises(fastdl.FastDownloadError) as caught:
                fastdl.download_segmented(server.url, Path(tmp) / "game",
                                          workers=1, note=lines.append)
        self.assertIn("No space left on device", str(caught.exception))
        self.assertIn("game.part", str(caught.exception))
        self.assertEqual(server.requests, 2)    # The probe and one range.
        self.assertEqual(lines, ["-- fast download: failed writes: 1"])

    def test_the_note_says_what_the_download_ran_into(self):
        bad = _RangeServer(b"abcdef", first_segment=("bytes 0-5/6", b"abc"))
        good = _RangeServer(b"abcdef")
        self.addCleanup(bad.close)
        self.addCleanup(good.close)
        with tempfile.TemporaryDirectory() as tmp:
            lines = []
            fastdl.download_segmented([bad.url, good.url], Path(tmp) / "a",
                                      note=lines.append)
            self.assertEqual(lines, ["-- fast download: answers cut short: 1"])

            lines.clear()
            fastdl.download_segmented(good.url, Path(tmp) / "b",
                                      note=lines.append)
            self.assertEqual(lines, [])

            part = Path(tmp) / "c.part"
            part.write_bytes(b"abc\x00\x00\x00")
            fastdl._save_meta(fastdl._meta_path(part), 6, [(3, 6)])
            fastdl.download_segmented(good.url, Path(tmp) / "c",
                                      note=lines.append)
            self.assertEqual(
                lines, ["-- fast download: resumed 3 bytes from the last attempt"])

    def test_server_without_range_raises_fast_download_error(self):
        payload = b"hello" * 1000
        server = _RangeServer(payload, support_range=False)
        self.addCleanup(server.close)

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(fastdl.FastDownloadError):
                fastdl.download_segmented(server.url, Path(tmp) / "out.msixvc")

    def test_cancel_event_stops_cleanly(self):
        payload = os.urandom(1024 * 1024)
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        cancel = threading.Event()
        cancel.set()

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "cancelled.msixvc"
            with self.assertRaises(Cancelled):
                fastdl.download_segmented(server.url, dest, cancel_event=cancel)
            self.assertFalse(dest.exists())

    def test_cancelling_during_the_last_probe_skips_preallocation_and_fallback(self):
        cancel = threading.Event()

        def probe(url, **_kw):
            cancel.set()
            return url, 1024, supports_range

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(fastdl, "_probe_url", probe), \
                mock.patch.object(fastdl, "_preallocate") as allocate:
            dest = Path(tmp) / "game"
            for supports_range in (True, False):
                cancel.clear()
                with self.subTest(supports_range=supports_range), self.assertRaises(Cancelled):
                    fastdl.download_segmented("http://mirror.invalid/pkg", dest,
                                              cancel_event=cancel)
            allocate.assert_not_called()

    def test_cancelled_raised_inside_progress_callback_stops_without_thread_crash(self):
        payload = os.urandom(2 * 1024 * 1024)
        server = _RangeServer(payload)
        self.addCleanup(server.close)
        thread_errors = []
        orig_hook = threading.excepthook
        threading.excepthook = lambda args: thread_errors.append(args)
        self.addCleanup(setattr, threading, "excepthook", orig_hook)

        def cancelling_progress(done, _total):
            if done > 0:
                raise Cancelled("Installation cancelled.")

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "cancelled-cb.msixvc"
            with self.assertRaises(Cancelled):
                fastdl.download_segmented(
                    server.url, dest, workers=4, progress=cancelling_progress)
            self.assertFalse(dest.exists())
        self.assertEqual(thread_errors, [])


class XodusFastInstallIntegrationTests(unittest.TestCase):
    def test_fresh_install_uses_fastdl_then_local_file_streaming(self):
        cid = "7792d9ce-355a-493c-afbd-768f4a77c3b0"
        url = f"http://assets1.xboxlive.com/14/abc/{cid}/1.26.70.3/pkg.msixvc"
        stream_cmds = []
        stages = []

        def fake_dl(urls, dest, **kw):
            stages.append(("dl", xodus.download_stage()))
            Path(dest).write_bytes(b"fake-msixvc")
            if kw.get("progress"):
                kw["progress"](100, 100)
            if kw.get("note"):
                kw["note"]("-- fast download: answers cut short: 2")
            return Path(dest)

        def fake_stream(cmd, progress=None, record=None, **_kw):
            stages.append(("stream", xodus.download_stage()))
            stream_cmds.append(cmd)
            target = Path(cmd[3])
            (target / "Minecraft.Windows.exe").write_bytes(b"MZ")
            (target / "appxmanifest.xml").write_text("<Package/>")
            (target / xodus.PACKAGE_CACHE).write_bytes(b"cache")
            return 0, ["Complete"]

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.70.3"
            with mock.patch.object(xodus, "DOWNLOAD_LOG", Path(tmp) / "dl.log"), \
                    mock.patch.object(xodus, "ensure_cli", return_value=Path("/bin/true")), \
                    mock.patch.object(xodus, "signed_in", return_value=True), \
                    mock.patch.object(xodus, "_package_size", return_value=2 << 30), \
                    mock.patch.object(xodus, "_free_space", return_value=20 << 30), \
                    mock.patch.object(xodus, "require_licence", return_value=True) as lic, \
                    mock.patch.object(fastdl, "download_segmented", side_effect=fake_dl) as dl, \
                    mock.patch.object(xodus, "_run_streaming", side_effect=fake_stream):
                result = xodus.install([url], dest)

            self.assertEqual(result, dest)
            self.assertIn("-- fast download: answers cut short: 2",
                          (Path(tmp) / "dl.log").read_text())
            self.assertEqual(stages, [("dl", "downloading"), ("stream", "installing")])
            self.assertEqual(xodus.download_stage(), "")
            lic.assert_called_once()
            dl.assert_called_once()
            self.assertEqual(len(stream_cmds), 1)
            self.assertTrue(stream_cmds[0][2].startswith("file://"))
            self.assertEqual(stream_cmds[0][-2:], ["-p", str(xodus._LOCAL_EXTRACT_PARALLEL)])
            self.assertFalse((dest / xodus._DOWNLOAD_STAGE).exists())

    def _install_with_unpack_answer(self, answer):
        """Install one build with the fast download, the local unpack
        answering ``answer`` (exit code, lines) and the mirrors installing.

        Returns (sources streamed, whether the staged package was there for
        each, warnings, the exception install raised or None)."""
        cid = "7792d9ce-355a-493c-afbd-768f4a77c3b0"
        url = f"http://assets1.xboxlive.com/14/abc/{cid}/1.26.70.3/pkg.msixvc"
        streamed, staged, warnings = [], [], []

        def fake_dl(urls, dest, **_kw):
            Path(dest).write_bytes(b"fake-msixvc")
            return Path(dest)

        def fake_stream(cmd, progress=None, record=None, **_kw):
            target = Path(cmd[3])
            streamed.append(cmd[2])
            staged.append((target / xodus._DOWNLOAD_STAGE).exists())
            if cmd[2].startswith("file://"):
                return answer
            (target / "Minecraft.Windows.exe").write_bytes(b"MZ")
            (target / "appxmanifest.xml").write_text("<Package/>")
            (target / xodus.PACKAGE_CACHE).write_bytes(b"cache")
            return 0, ["Complete"]

        raised = None
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.70.3"
            with mock.patch.object(xodus, "DOWNLOAD_LOG", Path(tmp) / "dl.log"), \
                    mock.patch.object(xodus, "ensure_cli", return_value=Path("/bin/true")), \
                    mock.patch.object(xodus, "signed_in", return_value=True), \
                    mock.patch.object(xodus, "_package_size", return_value=2 << 30), \
                    mock.patch.object(xodus, "_free_space", return_value=20 << 30), \
                    mock.patch.object(xodus, "require_licence", return_value=True), \
                    mock.patch.object(xodus, "warn", side_effect=warnings.append), \
                    mock.patch.object(fastdl, "download_segmented", side_effect=fake_dl), \
                    mock.patch.object(xodus, "_run_streaming", side_effect=fake_stream):
                try:
                    self.assertEqual(xodus.install([url], dest), dest)
                except xodus.XodusError as exc:
                    raised = exc
            local = f"file://{dest / xodus._DOWNLOAD_STAGE}"
        return [local if s.startswith("file://") else s for s in streamed], \
            staged, warnings, raised, local, url

    def test_a_package_that_cannot_be_unpacked_is_downloaded_again(self):
        # #468: the package came down at its full size, and xodus-cli found
        # zeros where an NTFS file record belongs. The install used to stop
        # there; a fresh download is what fixes it.
        streamed, staged, warnings, raised, local, url = \
            self._install_with_unpack_answer((101, [
                "thread 'main' (2104) panicked at "
                "crates/xodus-cli/src/commands/streaming.rs:280:14:",
                "ok: InvalidFileSignature { position: NtfsPosition("
                "Some(23973888)), expected: [70, 73, 76, 69], "
                "actual: [0, 0, 0, 0] }",
                "note: run with `RUST_BACKTRACE=1` environment variable to "
                "display a backtrace"]))
        self.assertIsNone(raised)
        self.assertEqual(streamed, [local, url])
        # Gone before the download starts again, not left beside the game.
        self.assertEqual(staged, [True, False])
        self.assertTrue(any(
            "package could not be unpacked (ok: InvalidFileSignature" in w
            and "downloaded again" in w for w in warnings), warnings)

    def test_a_refusal_while_unpacking_is_not_downloaded_again(self):
        # Another copy of the package cannot change Microsoft's answer.
        streamed, _staged, _warnings, raised, local, _url = \
            self._install_with_unpack_answer(
                (0, ["not entitled to this content: <guid>"]))
        self.assertIsInstance(raised, xodus.NotOwned)
        self.assertEqual(streamed, [local])

    def test_fastdl_failure_falls_back_to_parallel_streaming(self):
        cid = "7792d9ce-355a-493c-afbd-768f4a77c3b0"
        url = f"http://assets1.xboxlive.com/14/abc/{cid}/1.26.70.3/pkg.msixvc"
        stream_cmds = []

        def fake_stream(cmd, progress=None, record=None):
            stream_cmds.append(cmd)
            target = Path(cmd[3])
            (target / "Minecraft.Windows.exe").write_bytes(b"MZ")
            (target / "appxmanifest.xml").write_text("<Package/>")
            (target / xodus.PACKAGE_CACHE).write_bytes(b"cache")
            return 0, ["Complete"]

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.70.3"
            with mock.patch.object(xodus, "DOWNLOAD_LOG", Path(tmp) / "dl.log"), \
                    mock.patch.object(xodus, "ensure_cli", return_value=Path("/bin/true")), \
                    mock.patch.object(xodus, "signed_in", return_value=True), \
                    mock.patch.object(xodus, "_package_size", return_value=2 << 30), \
                    mock.patch.object(xodus, "_free_space", return_value=20 << 30), \
                    mock.patch.object(xodus, "require_licence", return_value=True), \
                    mock.patch.object(fastdl, "download_segmented",
                                      side_effect=fastdl.FastDownloadError("no range")), \
                    mock.patch.object(xodus, "_run_streaming", side_effect=fake_stream):
                xodus.install([url], dest)

            self.assertEqual(len(stream_cmds), 1)
            self.assertEqual(stream_cmds[0][2], url)
            self.assertEqual(stream_cmds[0][-2:], ["-p", str(xodus._STREAMING_PARALLEL)])

    def test_a_fallback_leaves_no_part_file_next_to_the_game(self):
        cid = "7792d9ce-355a-493c-afbd-768f4a77c3b0"
        url = f"http://assets1.xboxlive.com/14/abc/{cid}/1.26.70.3/pkg.msixvc"

        def half_done(urls, dest, **_kw):
            # What a failed segmented run leaves: the preallocated part file
            # and its checkpoint.
            Path(str(dest) + ".part").write_bytes(b"\0" * 4096)
            Path(str(dest) + ".part.meta").write_text("{}")
            raise fastdl.FastDownloadError("mirror went away")

        def fake_stream(cmd, progress=None, record=None):
            target = Path(cmd[3])
            (target / "Minecraft.Windows.exe").write_bytes(b"MZ")
            (target / "appxmanifest.xml").write_text("<Package/>")
            (target / xodus.PACKAGE_CACHE).write_bytes(b"cache")
            return 0, ["Complete"]

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.70.3"
            with mock.patch.object(xodus, "DOWNLOAD_LOG", Path(tmp) / "dl.log"), \
                    mock.patch.object(xodus, "ensure_cli", return_value=Path("/bin/true")), \
                    mock.patch.object(xodus, "signed_in", return_value=True), \
                    mock.patch.object(xodus, "_package_size", return_value=2 << 30), \
                    mock.patch.object(xodus, "_free_space", return_value=20 << 30), \
                    mock.patch.object(xodus, "require_licence", return_value=True), \
                    mock.patch.object(fastdl, "download_segmented", side_effect=half_done), \
                    mock.patch.object(xodus, "_run_streaming", side_effect=fake_stream):
                xodus.install([url], dest)

            left = sorted(p.name for p in dest.iterdir() if "xodus-download" in p.name)
            self.assertEqual(left, [])

    def _install_over_a_killed_attempt(self, url, free_after_part, dl=None):
        """Install into a folder where a killed launcher left a fast
        download's part file and checkpoint, with ``free_after_part``
        bytes free beside them on the disk.

        Returns (whether the fast download ran, what the folder holds of
        the stage afterwards, the exception install raised or None)."""
        package = 256 * 1024
        ran = []

        def fake_dl(urls, dest, **_kw):
            ran.append(Path(str(dest) + ".part").is_file())
            Path(str(dest) + ".part.meta").unlink()
            Path(str(dest) + ".part").replace(dest)
            return Path(dest)

        def fake_stream(cmd, progress=None, record=None, **_kw):
            target = Path(cmd[3])
            (target / "Minecraft.Windows.exe").write_bytes(b"MZ")
            (target / "appxmanifest.xml").write_text("<Package/>")
            (target / xodus.PACKAGE_CACHE).write_bytes(b"cache")
            return 0, ["Complete"]

        raised = None
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.70.3"
            dest.mkdir()
            part = dest / (xodus._DOWNLOAD_STAGE + ".part")
            part.write_bytes(os.urandom(package))
            with open(part, "rb+") as handle:
                os.fsync(handle.fileno())
            fastdl._save_meta(fastdl._meta_path(part), package,
                              [(package // 2, package)])
            free = xodus._room_needed(package) + free_after_part
            with mock.patch.object(xodus, "DOWNLOAD_LOG", Path(tmp) / "dl.log"), \
                    mock.patch.object(xodus, "ensure_cli", return_value=Path("/bin/true")), \
                    mock.patch.object(xodus, "signed_in", return_value=True), \
                    mock.patch.object(xodus, "_package_size", return_value=package), \
                    mock.patch.object(xodus, "_free_space", return_value=free), \
                    mock.patch.object(xodus, "require_licence", return_value=True), \
                    mock.patch.object(fastdl, "download_segmented",
                                      side_effect=dl or fake_dl), \
                    mock.patch.object(xodus, "_run_streaming", side_effect=fake_stream):
                try:
                    xodus.install([url], dest)
                except xodus.XodusError as exc:
                    raised = exc
            left = sorted(p.name for p in dest.iterdir()
                          if "xodus-download" in p.name)
        return ran, left, raised

    _CDN = ("http://assets1.xboxlive.com/14/abc/"
            "7792d9ce-355a-493c-afbd-768f4a77c3b0/1.26.70.3/pkg.msixvc")

    def test_a_part_left_by_a_killed_launcher_is_resumed(self):
        # Exactly the room for a fresh fast download, once the part's own
        # room is counted: the part went unused, and stayed beside the
        # game once the streaming download had installed it.
        ran, left, raised = self._install_over_a_killed_attempt(
            self._CDN, free_after_part=0)
        self.assertIsNone(raised)
        self.assertEqual(ran, [True])
        self.assertEqual(left, [])

    def test_a_part_left_by_a_killed_launcher_does_not_refuse_the_install(self):
        # Room for the streaming download once the part is gone: counted
        # as taken, the part refused it as "not enough room".
        ran, left, raised = self._install_over_a_killed_attempt(
            self._CDN, free_after_part=-4096)
        self.assertIsNone(raised)
        self.assertEqual(ran, [])
        self.assertEqual(left, [])

    def test_a_part_left_beside_a_streamed_install_is_removed(self):
        # A package the fast download does not take: nothing resumes the
        # part, and it stayed beside the game, the size of the package.
        ran, left, raised = self._install_over_a_killed_attempt(
            "http://assets1.xboxlive.com/14/a.msixvc", free_after_part=2 << 30)
        self.assertIsNone(raised)
        self.assertEqual(ran, [])
        self.assertEqual(left, [])
    def _install_cut_off(self, tmp, dl, stream_ok, free=None):
        """One install whose fast download is ``dl`` and whose streaming
        download installs the build when ``stream_ok``; returns the
        exception install raised, or None."""
        def fake_stream(cmd, progress=None, record=None, **_kw):
            if not stream_ok:
                return 1, ["error: the mirror went away"]
            target = Path(cmd[3])
            (target / "Minecraft.Windows.exe").write_bytes(b"MZ")
            (target / "appxmanifest.xml").write_text("<Package/>")
            (target / xodus.PACKAGE_CACHE).write_bytes(b"cache")
            return 0, ["Complete"]

        dest = Path(tmp) / "1.26.70.3"
        room = (mock.patch.object(xodus, "_free_space", side_effect=free)
                if free else
                mock.patch.object(xodus, "_free_space", return_value=20 << 30))
        with mock.patch.object(xodus, "DOWNLOAD_LOG", Path(tmp) / "dl.log"), \
                mock.patch.object(xodus, "ensure_cli", return_value=Path("/bin/true")), \
                mock.patch.object(xodus, "signed_in", return_value=True), \
                mock.patch.object(xodus, "_package_size", return_value=2 << 30), \
                room, \
                mock.patch.object(xodus, "require_licence", return_value=True), \
                mock.patch.object(xodus, "warn"), \
                mock.patch.object(fastdl, "download_segmented", side_effect=dl), \
                mock.patch.object(xodus, "_run_streaming", side_effect=fake_stream):
            try:
                xodus.install([self._CDN], dest)
            except xodus.XodusError as exc:
                return exc
        return None

    @staticmethod
    def _cut_off(urls, dest, **_kw):
        # What the fast download leaves when the network goes away: the
        # part, and the checkpoint saying what it holds.
        part = Path(str(dest) + ".part")
        part.write_bytes(b"abc\0\0\0")
        fastdl._save_meta(fastdl._meta_path(part), 6, [(3, 6)])
        raise fastdl.FastDownloadError(
            "Segmented download failed: [Errno 101] Network is unreachable")

    def test_a_download_the_network_cut_off_is_resumed_next_time(self):
        resumed = []

        def resume(urls, dest, **_kw):
            part = Path(str(dest) + ".part")
            resumed.append(fastdl._load_meta(fastdl._meta_path(part), 6))
            Path(dest).write_bytes(b"abcdef")
            part.unlink(missing_ok=True)
            fastdl._meta_path(part).unlink(missing_ok=True)
            return Path(dest)

        with tempfile.TemporaryDirectory() as tmp:
            raised = self._install_cut_off(tmp, self._cut_off, stream_ok=False)
            self.assertIsInstance(raised, xodus.XodusError)
            self.assertIsNone(self._install_cut_off(tmp, resume, stream_ok=True))
            left = sorted(p.name for p in (Path(tmp) / "1.26.70.3").iterdir()
                          if "xodus-download" in p.name)
        self.assertEqual(resumed, [[(3, 6)]])
        self.assertEqual(left, [])

    def test_a_cut_off_part_in_the_way_of_the_streaming_download_goes(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.70.3"
            part = dest / (xodus._DOWNLOAD_STAGE + ".part")
            needed = xodus._room_needed(2 << 30)

            def free(_path):
                # The part takes the package's room on the disk.
                return needed - 1 if part.exists() else needed + (2 << 30)

            raised = self._install_cut_off(tmp, self._cut_off, stream_ok=False,
                                           free=free)
            self.assertIsInstance(raised, xodus.XodusError)
            self.assertFalse(part.exists())
            self.assertFalse(fastdl._meta_path(part).exists())


if __name__ == "__main__":
    unittest.main()
