"""bol.fastdl — Multi-segment work-stealing HTTP downloader.

Inspired by IDM / GaGaDown's dynamic segment-splitting architecture:
- Splits a large HTTP Range-capable file across parallel HTTP/1.1 keep-alive
  workers (default 16 for multi-hundred-MiB packages).
- Preallocates the ``.part`` file and writes each worker's chunks lock-free via
  ``os.pwrite`` at 64 KiB aligned offsets.
- Whenever a worker finishes its range, it steals the upper half of whichever
  active segment has the longest estimated remaining time (``left / speed``),
  eliminating slow-tail stalls.
- A lightweight controller thread monitors per-worker EMA speeds, evicts
  stalled or straggling connections so fresh connections reclaim their range,
  and checkpoints remaining byte holes to a ``.meta`` file for exact resume.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import socket
import ssl
import statistics
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from .config import APP
from .log import BolError, Cancelled

ALIGN = 64 * 1024
DEFAULT_WORKERS = 16
MIN_SPLIT_LARGE = 1024 * 1024
MIN_SPLIT_SMALL = 512 * 1024
READ_CHUNK = 64 * 1024
FLUSH_AT = 512 * 1024
SOCKET_TIMEOUT = 8.0
STALL_TIMEOUT = 12.0
STRAGGLER_GRACE = 6.0
STRAGGLER_RATIO = 0.15
STRAGGLER_MIN_MEDIAN = 256 * 1024
STRAGGLER_MIN_LEFT = 2 * 1024 * 1024
MAX_REDIRECTS = 10
MAX_WORKER_RETRIES = 12

_CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$", re.I)


class FastDownloadError(BolError):
    """Multi-segment download could not complete."""


@dataclass
class Segment:
    start: int
    pos: int
    done: int
    end: int
    worker: Optional[int] = None
    claimed_at: float = 0.0
    last_data_at: float = 0.0
    window: int = 0
    speed: float = 0.0
    abort: bool = False

    def left(self) -> int:
        return max(0, self.end - self.pos)

    def finished(self) -> bool:
        return self.done >= self.end


class SegmentTable:
    """IDM-style work-stealing byte-range partition."""

    def __init__(self, size: int, segs: list[Segment]):
        self.size = int(size)
        self.segs = segs
        self.splits = 0

    @classmethod
    def fresh(cls, size: int, parts: int, min_split: int = MIN_SPLIT_LARGE) -> "SegmentTable":
        size = int(size)
        if size <= 0:
            return cls(0, [])
        max_parts = max(1, size // max(1, min_split))
        count = max(1, min(int(parts), max_parts))
        step = size // count
        segs: list[Segment] = []
        start = 0
        for i in range(count):
            if i + 1 == count:
                end = size
            else:
                aligned = ((start + step) // ALIGN) * ALIGN
                end = min(size, max(start + 1, aligned))
            if end > start:
                segs.append(Segment(start=start, pos=start, done=start, end=end))
                start = end
        if start < size:
            segs.append(Segment(start=start, pos=start, done=start, end=size))
        return cls(size, segs)

    @classmethod
    def from_remaining(cls, size: int, remaining: Sequence[tuple[int, int]]) -> "SegmentTable":
        size = int(size)
        holes = sorted(
            (int(a), int(b))
            for a, b in remaining
            if 0 <= int(a) < int(b) <= size
        )
        segs: list[Segment] = []
        cur = 0
        for a, b in holes:
            a = max(a, cur)
            if a >= b:
                continue
            if a > cur:
                segs.append(Segment(start=cur, pos=a, done=a, end=a))
            segs.append(Segment(start=a, pos=a, done=a, end=b))
            cur = b
        if cur < size:
            segs.append(Segment(start=cur, pos=size, done=size, end=size))
        return cls(size, segs)

    def remaining(self) -> list[tuple[int, int]]:
        out = [(s.done, s.end) for s in self.segs if not s.finished()]
        out.sort()
        return out

    def downloaded(self) -> int:
        return sum(s.done - s.start for s in self.segs)

    def complete(self) -> bool:
        return all(s.finished() for s in self.segs)

    def has_work(self, min_split: int) -> bool:
        return any(s.worker is None and not s.finished() for s in self.segs) or any(
            s.worker is not None and s.left() >= 2 * min_split for s in self.segs
        )

    def claim(self, worker_id: int, min_split: int, now: Optional[float] = None) -> Optional[int]:
        now = time.monotonic() if now is None else now
        idle_idx = None
        idle_bytes = -1
        for i, seg in enumerate(self.segs):
            if seg.worker is None and not seg.finished():
                rem = seg.end - seg.done
                if rem > idle_bytes:
                    idle_bytes = rem
                    idle_idx = i
        if idle_idx is not None:
            seg = self.segs[idle_idx]
            seg.worker = worker_id
            seg.pos = seg.done
            seg.claimed_at = now
            seg.last_data_at = now
            seg.abort = False
            seg.window = 0
            seg.speed = 0.0
            return idle_idx

        # Work stealing: split the active segment with the longest remaining ETA.
        victim_idx = None
        worst_eta = -1.0
        for i, seg in enumerate(self.segs):
            if seg.worker is not None and seg.left() >= 2 * min_split:
                eta = seg.left() / max(seg.speed, 1.0)
                if eta > worst_eta:
                    worst_eta = eta
                    victim_idx = i
        if victim_idx is None:
            return None

        victim = self.segs[victim_idx]
        mid = victim.pos + (victim.left() // 2)
        aligned = (mid // ALIGN) * ALIGN
        if aligned > victim.pos + (min_split // 2):
            mid = aligned
        if mid <= victim.pos or mid >= victim.end:
            return None
        old_end = victim.end
        victim.end = mid
        stolen = Segment(
            start=mid,
            pos=mid,
            done=mid,
            end=old_end,
            worker=worker_id,
            claimed_at=now,
            last_data_at=now,
        )
        self.segs.append(stolen)
        self.splits += 1
        return len(self.segs) - 1

    def reserve(self, idx: int, length: int, now: Optional[float] = None) -> tuple[int, bool, bool]:
        seg = self.segs[idx]
        take = min(int(length), seg.left())
        seg.pos += take
        seg.window += take
        if take > 0:
            seg.last_data_at = time.monotonic() if now is None else now
        return take, seg.pos >= seg.end, seg.abort

    def commit(self, idx: int, length: int):
        seg = self.segs[idx]
        seg.done = min(seg.end, seg.done + int(length))

    def release(self, idx: int):
        seg = self.segs[idx]
        seg.worker = None
        seg.pos = seg.done
        seg.claimed_at = 0.0
        seg.last_data_at = 0.0
        seg.abort = False
        seg.window = 0
        seg.speed = 0.0


def _pwrite_all(fd: int, data: bytes, offset: int):
    view = memoryview(data)
    written = 0
    total = len(view)
    while written < total:
        n = os.pwrite(fd, view[written:], offset + written)
        if n <= 0:
            raise OSError("short pwrite to download file")
        written += n


def _preallocate(fd: int, size: int):
    if size <= 0:
        return
    try:
        os.posix_fallocate(fd, 0, size)
    except (AttributeError, OSError):
        os.ftruncate(fd, size)


def _proxy_for_url(url: str) -> Optional[str]:
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname or ""
    if host and urllib.request.proxy_bypass(host):
        return None
    proxies = urllib.request.getproxies()
    scheme = parsed.scheme.lower()
    candidate = proxies.get(scheme) or proxies.get("http")
    if not candidate:
        return None
    # http.client only tunnels over HTTP/HTTPS proxies; ignore SOCKS entries here.
    p_scheme = urllib.parse.urlsplit(candidate).scheme.lower()
    if p_scheme not in ("http", "https"):
        return None
    return candidate


def _proxy_auth_header(proxy_url: str) -> Optional[str]:
    parsed = urllib.parse.urlsplit(proxy_url)
    if not parsed.username:
        return None
    user = urllib.parse.unquote(parsed.username)
    password = urllib.parse.unquote(parsed.password or "")
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


def _tune_socket(conn: http.client.HTTPConnection):
    sock = getattr(conn, "sock", None)
    if sock is None:
        return
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 512 * 1024)
    except OSError:
        pass


def _open_connection(url: str, timeout: float = SOCKET_TIMEOUT) -> tuple[http.client.HTTPConnection, str, dict[str, str]]:
    """Create an HTTP(S) connection honoring proxy env vars; return (conn, target, extra_headers)."""
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    host = parsed.hostname
    if not host:
        raise FastDownloadError(f"Invalid download URL: {url}")
    port = parsed.port or (443 if scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    proxy_url = _proxy_for_url(url)
    extra_headers: dict[str, str] = {}

    if proxy_url:
        pp = urllib.parse.urlsplit(proxy_url)
        p_host = pp.hostname
        p_port = pp.port or (443 if pp.scheme.lower() == "https" else 80)
        auth = _proxy_auth_header(proxy_url)
        if scheme == "https":
            ctx = ssl.create_default_context()
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                p_host, p_port, timeout=timeout, context=ctx)
            tunnel_headers = {"Proxy-Authorization": auth} if auth else None
            conn.set_tunnel(host, port, headers=tunnel_headers)
            target = path
        else:
            conn = http.client.HTTPConnection(p_host, p_port, timeout=timeout)
            target = url
            if auth:
                extra_headers["Proxy-Authorization"] = auth
    else:
        if scheme == "https":
            ctx = ssl.create_default_context()
            conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        target = path

    return conn, target, extra_headers


def _probe_url(url: str, timeout: float = 15.0) -> tuple[str, int, bool]:
    """Resolve redirects and probe ``(final_url, size, supports_range)`` via a 1-byte GET."""
    current = url
    for _ in range(MAX_REDIRECTS):
        conn, target, extra = _open_connection(current, timeout=timeout)
        try:
            headers = {
                "User-Agent": APP,
                "Range": "bytes=0-0",
                "Accept-Encoding": "identity",
                "Connection": "close",
            }
            headers.update(extra)
            conn.request("GET", target, headers=headers)
            resp = conn.getresponse()
            status = resp.status
            loc = resp.getheader("Location")
            if status in (301, 302, 303, 307, 308) and loc:
                resp.read(1024)
                current = urllib.parse.urljoin(current, loc)
                continue
            if status == 206:
                cr = resp.getheader("Content-Range") or ""
                resp.read(64)
                match = _CONTENT_RANGE_RE.match(cr.strip())
                if match and match.group(3).isdigit():
                    return current, int(match.group(3)), True
                return current, 0, False
            if status == 200:
                cl = resp.getheader("Content-Length") or "0"
                ar = (resp.getheader("Accept-Ranges") or "").lower()
                total = int(cl) if cl.isdigit() else 0
                return current, total, ("bytes" in ar and total > 0)
            raise FastDownloadError(f"Server returned HTTP {status} for {current}")
        finally:
            try:
                conn.close()
            except OSError:
                pass
    raise FastDownloadError(f"Too many redirects for {url}")


def _meta_path(part_path: Path) -> Path:
    return part_path.with_name(part_path.name + ".meta")


def _load_meta(meta: Path, expected_size: int) -> Optional[list[tuple[int, int]]]:
    try:
        payload = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("size") != expected_size:
        return None
    raw = payload.get("remaining")
    if not isinstance(raw, list):
        return None
    holes: list[tuple[int, int]] = []
    for pair in raw:
        # Skipping a bad range would mark those bytes as downloaded.
        if not isinstance(pair, list) or len(pair) != 2:
            return None
        a, b = pair
        if type(a) is not int or type(b) is not int or not 0 <= a < b <= expected_size:
            return None
        holes.append((a, b))
    return holes


def _save_meta(meta: Path, size: int, remaining: Sequence[tuple[int, int]]):
    payload = json.dumps({"size": int(size), "remaining": list(remaining)})
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=".meta-", dir=meta.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_name, meta)
        finally:
            Path(tmp_name).unlink(missing_ok=True)
    except OSError:
        pass


def download_segmented(
    urls: Sequence[str] | str,
    dest: Path,
    *,
    expected_size: int = 0,
    workers: int = DEFAULT_WORKERS,
    progress: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    keep_part_on_error: bool = True,
) -> Path:
    """Download ``urls`` (equivalent mirrors) to ``dest`` using dynamic segments.

    Raises ``Cancelled`` when ``cancel_event`` is triggered, or
    ``FastDownloadError`` if no mirror can serve the file with Range requests.
    """
    candidates = [urls] if isinstance(urls, str) else [str(u) for u in urls if u]
    if not candidates:
        raise FastDownloadError("No download URL provided.")

    cancel = cancel_event or threading.Event()
    if cancel.is_set():
        raise Cancelled("Download cancelled.")

    resolved_urls: list[str] = []
    total_size = int(expected_size or 0)
    last_probe_err: Optional[Exception] = None
    for candidate in candidates:
        if cancel.is_set():
            raise Cancelled("Download cancelled.")
        try:
            final_url, probed_size, supports_range = _probe_url(candidate)
        except Exception as exc:
            last_probe_err = exc
            continue
        if supports_range and probed_size > 0:
            if total_size <= 0:
                total_size = probed_size
            if probed_size == total_size:
                resolved_urls.append(final_url)

    if not resolved_urls or total_size <= 0:
        raise FastDownloadError(
            f"Range download unavailable ({last_probe_err or 'no mirror supports byte ranges'})."
        )

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    meta = _meta_path(part)

    min_split = MIN_SPLIT_LARGE if total_size >= 64 * 1024 * 1024 else MIN_SPLIT_SMALL
    worker_count = max(1, min(int(workers), max(1, total_size // min_split)))

    resumed_holes = None
    if part.is_file() and meta.is_file():
        try:
            if part.stat().st_size == total_size:
                resumed_holes = _load_meta(meta, total_size)
        except OSError:
            resumed_holes = None

    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
    if resumed_holes is not None:
        table = SegmentTable.from_remaining(total_size, resumed_holes)
    else:
        meta.unlink(missing_ok=True)
        flags |= os.O_TRUNC
        table = SegmentTable.fresh(total_size, worker_count, min_split=min_split)

    fd = os.open(str(part), flags, 0o644)
    lock = threading.Lock()
    stop_event = threading.Event()
    fatal_error: list[Exception] = []
    last_progress_at = [0.0]

    def report_progress(force: bool = False):
        if not progress:
            return
        now = time.monotonic()
        if not force and (now - last_progress_at[0]) < 0.1:
            return
        last_progress_at[0] = now
        with lock:
            done = table.downloaded()
        try:
            progress(min(done, total_size), total_size)
        except Cancelled:
            cancel.set()
            stop_event.set()
        except Exception:
            pass

    try:
        if resumed_holes is None:
            _preallocate(fd, total_size)
            _save_meta(meta, total_size, table.remaining())
        report_progress(force=True)

        if not table.complete():
            def worker_fn(worker_id: int):
                mirror_idx = worker_id % len(resolved_urls)
                conn: Optional[http.client.HTTPConnection] = None
                conn_url = ""
                retries = 0

                def close_conn():
                    nonlocal conn, conn_url
                    if conn is not None:
                        try:
                            conn.close()
                        except OSError:
                            pass
                        conn = None
                        conn_url = ""

                try:
                    while not stop_event.is_set() and not cancel.is_set():
                        with lock:
                            idx = table.claim(worker_id, min_split)
                            if idx is None:
                                return
                            seg = table.segs[idx]
                            req_start = seg.done
                            req_end = seg.end - 1

                        if req_start > req_end:
                            with lock:
                                table.release(idx)
                            continue

                        url = resolved_urls[mirror_idx % len(resolved_urls)]
                        try:
                            if conn is None or conn_url != url:
                                close_conn()
                                conn, target, extra = _open_connection(url, timeout=SOCKET_TIMEOUT)
                                conn_url = url
                            else:
                                parsed = urllib.parse.urlsplit(url)
                                proxy_url = _proxy_for_url(url)
                                extra = {}
                                if proxy_url and parsed.scheme.lower() == "http":
                                    target = url
                                    auth = _proxy_auth_header(proxy_url)
                                    if auth:
                                        extra["Proxy-Authorization"] = auth
                                else:
                                    target = parsed.path or "/"
                                    if parsed.query:
                                        target = f"{target}?{parsed.query}"

                            headers = {
                                "User-Agent": APP,
                                "Range": f"bytes={req_start}-{req_end}",
                                "Accept-Encoding": "identity",
                                "Connection": "keep-alive",
                            }
                            headers.update(extra)
                            conn.request("GET", target, headers=headers)
                            _tune_socket(conn)
                            resp = conn.getresponse()

                            if resp.status != 206:
                                status = resp.status
                                close_conn()
                                if status in (403, 404, 410):
                                    raise FastDownloadError(
                                        f"Mirror returned HTTP {status} for {url}")
                                raise OSError(f"unexpected HTTP {status}")

                            cr = resp.getheader("Content-Range") or ""
                            match = _CONTENT_RANGE_RE.fullmatch(cr.strip())
                            if not match or match.groups() != (
                                    str(req_start), str(req_end), str(total_size)):
                                raise FastDownloadError(f"Unexpected Content-Range: {cr!r}")

                            write_off = req_start
                            buf = bytearray()
                            truncated = False

                            seg_complete = False
                            while not stop_event.is_set() and not cancel.is_set():
                                raw = resp.read(READ_CHUNK)
                                if not raw:
                                    break
                                with lock:
                                    take, seg_complete, aborted = table.reserve(idx, len(raw))
                                if take > 0:
                                    buf.extend(raw[:take])
                                    if len(buf) >= FLUSH_AT or seg_complete or aborted:
                                        chunk = bytes(buf)
                                        buf.clear()
                                        _pwrite_all(fd, chunk, write_off)
                                        write_off += len(chunk)
                                        with lock:
                                            table.commit(idx, len(chunk))
                                        retries = 0
                                        report_progress()
                                if seg_complete:
                                    # If another worker stole our tail, the server still
                                    # has bytes queued on this response; drop the socket
                                    # cleanly instead of draining megabytes.
                                    if take < len(raw) or write_off <= req_end:
                                        truncated = True
                                    break
                                if aborted:
                                    truncated = True
                                    break

                            if buf:
                                chunk = bytes(buf)
                                buf.clear()
                                _pwrite_all(fd, chunk, write_off)
                                write_off += len(chunk)
                                with lock:
                                    table.commit(idx, len(chunk))
                                retries = 0
                                report_progress()

                            if not seg_complete and not truncated:
                                raise OSError("Mirror closed before the end of the range")
                            if truncated or resp.will_close:
                                close_conn()
                            with lock:
                                table.release(idx)

                        except Cancelled:
                            close_conn()
                            with lock:
                                table.release(idx)
                            cancel.set()
                            stop_event.set()
                            return
                        except Exception as exc:
                            close_conn()
                            with lock:
                                table.release(idx)
                            if cancel.is_set() or stop_event.is_set():
                                return
                            retries += 1
                            mirror_idx += 1
                            if retries > MAX_WORKER_RETRIES:
                                with lock:
                                    if not fatal_error:
                                        fatal_error.append(exc)
                                stop_event.set()
                                return
                            backoff = min(0.5 * (2 ** min(retries - 1, 4)), 4.0)
                            stop_event.wait(backoff)
                finally:
                    close_conn()

            def controller_fn():
                last_tick = time.monotonic()
                last_meta = last_tick
                while not stop_event.wait(1.0):
                    if cancel.is_set():
                        stop_event.set()
                        return
                    now = time.monotonic()
                    dt = max(0.2, now - last_tick)
                    last_tick = now
                    with lock:
                        active_speeds: list[float] = []
                        for seg in table.segs:
                            if seg.worker is not None and not seg.finished():
                                inst = seg.window / dt
                                seg.window = 0
                                seg.speed = inst if seg.speed <= 0 else (0.6 * seg.speed + 0.4 * inst)
                                if seg.speed > 0:
                                    active_speeds.append(seg.speed)
                        median = statistics.median(active_speeds) if len(active_speeds) >= 2 else 0.0
                        for seg in table.segs:
                            if seg.worker is None or seg.finished() or seg.abort:
                                continue
                            idle_for = now - seg.last_data_at
                            if idle_for >= STALL_TIMEOUT:
                                seg.abort = True
                                continue
                            if (
                                median >= STRAGGLER_MIN_MEDIAN
                                and (now - seg.claimed_at) >= STRAGGLER_GRACE
                                and seg.left() >= STRAGGLER_MIN_LEFT
                                and seg.speed < median * STRAGGLER_RATIO
                            ):
                                seg.abort = True
                        snapshot = table.remaining() if (now - last_meta) >= 2.0 else None
                    if snapshot is not None:
                        last_meta = now
                        _save_meta(meta, total_size, snapshot)
                    report_progress()

            ctrl = threading.Thread(target=controller_fn, name="bol-fastdl-ctrl", daemon=True)
            ctrl.start()
            threads = [
                threading.Thread(target=worker_fn, args=(i,), name=f"bol-fastdl-{i}", daemon=True)
                for i in range(worker_count)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            stop_event.set()
            ctrl.join(timeout=2.0)

        if not cancel.is_set() and not fatal_error and table.complete():
            report_progress(force=True)
        if cancel.is_set():
            raise Cancelled("Download cancelled.")
        if fatal_error:
            _save_meta(meta, total_size, table.remaining())
            raise FastDownloadError(f"Segmented download failed: {fatal_error[0]}") from fatal_error[0]
        if not table.complete():
            _save_meta(meta, total_size, table.remaining())
            raise FastDownloadError("Segmented download ended before all segments completed.")

        os.fsync(fd)
    except Cancelled:
        try:
            os.close(fd)
            fd = -1
        except OSError:
            pass
        part.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)
        raise
    except Exception:
        try:
            os.close(fd)
            fd = -1
        except OSError:
            pass
        if not keep_part_on_error:
            part.unlink(missing_ok=True)
            meta.unlink(missing_ok=True)
        raise
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass

    if part.stat().st_size != total_size:
        raise FastDownloadError(
            f"Downloaded size mismatch (expected {total_size}, got {part.stat().st_size})."
        )
    part.replace(dest)
    meta.unlink(missing_ok=True)
    return dest
