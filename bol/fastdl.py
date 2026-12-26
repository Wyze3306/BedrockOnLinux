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
- No single connection ends the download: it goes on with fewer connections,
  other addresses (IPv4 for a dead IPv6) and spare mirrors, and stops only
  once nothing has arrived from any of them for a while. What has arrived is
  always kept.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import base64
import errno
import functools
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
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import proxy
from .config import APP
from .log import BolError, Cancelled

ALIGN = 64 * 1024
DEFAULT_WORKERS = 16
MIN_SPLIT_LARGE = 1024 * 1024
MIN_SPLIT_SMALL = 512 * 1024
# What is left while nothing arrives is split down to this, so that several
# connections ask several mirrors for a piece each: one last hole smaller than
# twice the usual split was one connection's, and the same request again and
# again until the download gave up on it (#569).
MIN_SPLIT_DRY = 64 * 1024
READ_CHUNK = 64 * 1024
FLUSH_AT = 512 * 1024
SOCKET_TIMEOUT = 8.0
# How long a mirror may take to answer once nothing arrives any more: a proxy
# or a line that always needs longer than SOCKET_TIMEOUT failed every request.
PATIENT_TIMEOUT = 30.0
STALL_TIMEOUT = 12.0
STRAGGLER_GRACE = 6.0
STRAGGLER_RATIO = 0.15
STRAGGLER_MIN_MEDIAN = 256 * 1024
STRAGGLER_MIN_LEFT = 2 * 1024 * 1024
MAX_REDIRECTS = 10
# How long a server's address has to accept a connection when its name has
# another one to try: IPv6 that leads nowhere is left for IPv4 after this.
CONNECT_TIMEOUT = 4.0
CONNECT_TRIES = 3
# A worker's pause after a failure, doubled each time up to eight times this.
BACKOFF = 0.5
# Received bytes reach the part file at least this often, so that a slow
# connection shows its progress and a checkpoint has it.
FLUSH_EVERY = 1.0
# The download is dry when less than DRY_BYTES arrived, from every mirror
# together. Each DRY_SPELL of it halves the connections -- a router or a
# provider that carries only so many starves them all -- and asks the spare
# mirrors too; each GROW_EVERY that data flows gives one connection back.
DRY_BYTES = 64 * 1024
DRY_SPELL = 15.0
GROW_EVERY = 5.0
# How long it may stay dry: short when nothing has arrived in this run, as
# another way of downloading may do better, and long once it has, as an
# outage passes and nothing resumes a download as cheaply as this one.
DRY_LIMIT = 75.0
DRY_LIMIT_MOVING = 300.0
# Every connection together slower than CRAWL_SPEED for CRAWL_AFTER: the
# slowest one is opened again somewhere else every CRAWL_EVERY. Where that
# somewhere is faster, the others follow; where the line itself is slow it
# costs a few reconnections, and stops at two for each worker.
CRAWL_SPEED = 64 * 1024
CRAWL_AFTER = 20.0
CRAWL_EVERY = 3.0
# How often the controller looks at the workers, and how often it records
# what is left to fetch.
CONTROLLER_TICK = 1.0
CHECKPOINT_EVERY = 5.0

_CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$", re.I)


class FastDownloadError(BolError):
    """Multi-segment download could not complete."""


class DownloadStalled(FastDownloadError):
    """Nothing arrives from any mirror. The mirrors do serve the file, or
    could not be asked: what has arrived is kept, and a later go resumes.
    ``starved`` is for mirrors that were reached and then sent nothing more,
    rather than ones that could not be reached or turned the request down."""

    starved = False


class _WrongRange(FastDownloadError):
    """A mirror answered with another range than the one asked for."""


class _CutShort(OSError):
    """A mirror closed the connection before the end of the range."""


class _WriteFailed(FastDownloadError):
    """The part file refused a write: no mirror and no retry helps."""


class _BadStatus(OSError):
    """A mirror answered a range request with something other than 206."""

    def __init__(self, status: int, url: str):
        super().__init__(f"Mirror returned HTTP {status} for {url}")
        self.status = status
        self.url = url


class _NoRanges(_BadStatus):
    """A mirror answered a range request with the whole file (200) or with
    "Range Not Satisfiable" (416): it does not serve this file by ranges,
    and asking it again only gets the same answer."""

    def __init__(self, status: int, url: str):
        super().__init__(status, url)
        self.args = (f"Mirror does not serve byte ranges (HTTP {status} "
                     f"for {url})",)


# What a connection that failed raises: another one may do better.
# ValueError is http.client's for an answer it cannot make sense of.
_PASSING = (OSError, http.client.HTTPException, FastDownloadError, ValueError)


def _trouble_kind(exc: BaseException) -> str:
    """What a worker's failed request was, as the download log counts it."""
    if isinstance(exc, _WriteFailed):
        return "failed writes"
    if isinstance(exc, _WrongRange):
        return "answers for the wrong range"
    if isinstance(exc, _CutShort):
        return "answers cut short"
    if isinstance(exc, _BadStatus):
        return f"HTTP {exc.status} answers"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "timeouts"
    return "connection errors"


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
        return len(self.segs) - 1

    def reserve(self, idx: int, length: int, now: Optional[float] = None) -> tuple[int, bool, bool]:
        seg = self.segs[idx]
        take = min(int(length), seg.left())
        seg.pos += take
        seg.window += take
        if take > 0:
            seg.last_data_at = time.monotonic() if now is None else now
        return take, seg.pos >= seg.end, seg.abort

    def answered(self, idx: int, now: Optional[float] = None):
        """The mirror has answered: the segment's clocks start here.

        They ran from the claim, so a connection that took longer than
        STALL_TIMEOUT to open -- two dead IPv6 addresses before the IPv4
        one -- was marked as stalled before its first byte, and closed
        right after it, every time.
        """
        seg = self.segs[idx]
        seg.claimed_at = seg.last_data_at = (
            time.monotonic() if now is None else now)
        seg.abort = False
        seg.window = 0
        seg.speed = 0.0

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


def _pwrite_all(fd: int, data: bytearray, offset: int):
    view = memoryview(data)
    written = 0
    total = len(view)
    while written < total:
        n = os.pwrite(fd, view[written:], offset + written)
        if n <= 0:
            raise OSError("short pwrite to download file")
        written += n


# What a file system says when it cannot reserve space at all, rather than
# when it has none left.
_NO_FALLOCATE = {errno.EOPNOTSUPP, errno.ENOSYS, errno.EINVAL,
                 getattr(errno, "ENOTSUP", errno.EOPNOTSUPP)}


def _preallocate(fd: int, size: int):
    if size <= 0:
        return
    try:
        os.posix_fallocate(fd, 0, size)
    except AttributeError:
        os.ftruncate(fd, size)
    except OSError as exc:
        # Only a file system that cannot reserve space gets a sparse file.
        # One that is out of space says so now: a sparse file in its place
        # downloaded until the disk was full, and then failed every write.
        if exc.errno not in _NO_FALLOCATE:
            raise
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


def _hang_up(conn: http.client.HTTPConnection):
    """End a connection another thread is waiting on, so that it stops
    waiting: a stop took as long as the read it had to sit out."""
    sock = getattr(conn, "sock", None)
    if sock is None:
        return
    try:
        # Not SSLSocket's own, which takes the TLS state from under the
        # thread that is reading.
        socket.socket.shutdown(sock, socket.SHUT_RDWR)
    except (OSError, ValueError):
        pass


class _Routes:
    """Which mirror, and which address of it, the next connection goes to.

    A connection that fails, stalls or crawls is counted against its mirror,
    its address and its address family, and the next one goes to whatever
    has the fewest: a mirror that hangs is left for the other one, and an
    IPv6 path that opens connections and then carries nothing -- every
    mirror has an IPv6 address, so changing mirrors stayed on it -- is left
    for IPv4. Nothing is ruled out for good: a route is asked again once the
    others have failed as often.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._faults: dict = {}
        self._known: dict = {}

    def fault(self, *keys):
        with self._lock:
            for key in keys:
                self._faults[key] = self._faults.get(key, 0) + 1

    def faults(self, *keys) -> int:
        with self._lock:
            return sum(self._faults.get(key, 0) for key in keys)

    def mirror(self, urls: Sequence[str], turn: int) -> str:
        """The mirror with the fewest faults; equal ones take turns."""
        counts = [self.faults(url) for url in urls]
        best = [url for url, n in zip(urls, counts) if n == min(counts)]
        return best[turn % len(best)]

    def blame(self, url: str, conn, exc: Optional[BaseException] = None):
        """Count a connection that failed, or ``exc`` that ended it."""
        keys = [url]
        # A server that answered, if only to refuse, was reached: the way to
        # it is not at fault.
        if not isinstance(exc, (_BadStatus, _WrongRange)):
            keys += getattr(conn, "bol_route", ())
        self.fault(*keys)

    def failed(self, urls: Sequence[str]) -> str:
        """How often each server of ``urls`` failed, for the download log."""
        hosts: dict[str, int] = {}
        for url in dict.fromkeys(urls):
            host = urllib.parse.urlsplit(url).hostname or url
            hosts[host] = hosts.get(host, 0) + self.faults(url)
        return ", ".join(f"{host} {n}" for host, n in hosts.items() if n)

    def past_proxy(self) -> bool:
        """Whether to leave out the proxy the launcher guessed: one it found
        listening on this computer, which nobody asked it to use, and which
        has failed more often than going straight to the server."""
        return (proxy.guessed()
                and self.faults("proxy") > self.faults("direct"))

    def _resolve(self, host: str, port: int) -> list:
        try:
            found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError:
            # A lookup that fails while the download runs: the addresses it
            # gave a moment ago still stand.
            with self._lock:
                found = self._known.get((host, port))
            if not found:
                raise
            return found
        with self._lock:
            self._known[(host, port)] = found
        return found

    def connect(self, conn, address, timeout, source_address=None):
        """Open ``conn``'s socket: http.client's create_connection(), with
        the addresses in the order of their faults."""
        host, port = address
        left = list(self._resolve(host, port))
        failed: Optional[OSError] = None
        for _ in range(CONNECT_TRIES):
            if not left:
                break
            best = min(left, key=lambda a: self.faults(a[4][0], a[0]))
            left.remove(best)
            family, kind, proto, _name, where = best
            sock = None
            try:
                sock = socket.socket(family, kind, proto)
                sock.settimeout(min(timeout, CONNECT_TIMEOUT) if left
                                else timeout)
                if source_address:
                    sock.bind(source_address)
                sock.connect(where)
                sock.settimeout(timeout)
                conn.bol_route = [*getattr(conn, "bol_route", ())[:1],
                                  where[0], family]
                return sock
            except OSError as exc:
                failed = exc
                self.fault(where[0], family)
                if sock is not None:
                    sock.close()
        raise failed or OSError(f"{host} has no address to connect to")


def _open_connection(url: str, timeout: float = SOCKET_TIMEOUT,
                     routes: Optional[_Routes] = None,
                     ) -> tuple[http.client.HTTPConnection, str, dict[str, str]]:
    """Create an HTTP(S) connection honoring proxy env vars; return (conn, target, extra_headers)."""
    routes = routes or _Routes()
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
    if proxy_url and routes.past_proxy():
        proxy_url = None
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

    conn.bol_route = ["proxy" if proxy_url else "direct"]
    conn._create_connection = functools.partial(routes.connect, conn)
    return conn, target, extra_headers


def _probe_url(url: str, timeout: float = 15.0,
               routes: Optional[_Routes] = None) -> tuple[str, int, bool]:
    """Resolve redirects and probe ``(final_url, size, supports_range)`` via a 1-byte GET."""
    routes = routes or _Routes()
    current = url
    for _ in range(MAX_REDIRECTS):
        conn, target, extra = _open_connection(current, timeout, routes)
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
        except (OSError, http.client.HTTPException) as exc:
            routes.blame(url, conn, exc)
            raise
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


def kept(part_path: Path) -> tuple[int, int]:
    """``(bytes, size)`` of the download ``part_path`` can resume: what it
    already holds and what the whole file weighs, (0, 0) when it holds none."""
    meta = _meta_path(Path(part_path))
    try:
        size = Path(part_path).lstat().st_size
    except OSError:
        return 0, 0
    holes = _load_meta(meta, size)
    if holes is None:
        return 0, 0
    return SegmentTable.from_remaining(size, holes).downloaded(), size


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


def _checkpoint(fd: int, meta: Path, size: int,
                remaining: Sequence[tuple[int, int]]):
    """Record ``remaining`` as what is left to fetch, once every byte it
    counts as fetched is on the disk.

    A resume trusts the checkpoint for every byte outside its holes, and
    the part file is preallocated: a byte written but still in the page
    cache when the computer crashes or loses power reads back as zero after
    the reboot. A checkpoint saved before that write reached the disk would
    resume over a block of zeros and call the package whole -- the shape of
    issue #468, which xodus-cli then refused to unpack. If the sync fails,
    the previous checkpoint stays, and asks for more than it needs to.
    """
    try:
        getattr(os, "fdatasync", os.fsync)(fd)
    except OSError:
        return
    _save_meta(meta, size, remaining)


def _size_text(n: int) -> str:
    for unit, scale in (("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10)):
        if n >= scale:
            return f"{n / scale:.1f} {unit}"
    return f"{n} bytes"


@dataclass
class _Progress:
    """How a download's connections do together."""
    allowed: int                     # connections at once, at most
    ceiling: int                     # what that may grow back to
    active: int = 0                  # connections at work on a segment
    received: int = 0                # bytes in from every mirror
    last_error: Optional[BaseException] = None
    # The controller's own: what it last saw, and since when.
    seen: int = 0
    rate: float = 0.0
    wet_bytes: int = 0
    wet_at: float = field(default_factory=time.monotonic)
    moved: bool = False
    spells: int = 0
    grown_at: float = field(default_factory=time.monotonic)
    brisk_at: float = field(default_factory=time.monotonic)
    moved_on: int = 0
    moved_on_at: float = 0.0
    open: dict = field(default_factory=dict)


def download_segmented(
    urls: Sequence[str] | str,
    dest: Path,
    *,
    expected_size: int = 0,
    workers: int = DEFAULT_WORKERS,
    progress: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    keep_part_on_error: bool = True,
    note: Optional[Callable[[str], None]] = None,
    spares: Sequence[str] = (),
    on_dry: Optional[Callable[[float], None]] = None,
) -> Path:
    """Download ``urls`` (equivalent mirrors) to ``dest`` using dynamic segments.

    Raises ``Cancelled`` when ``cancel_event`` is triggered,
    ``DownloadStalled`` once nothing has arrived from any mirror for a while,
    or ``FastDownloadError`` if no mirror can serve the file with Range
    requests or the part file cannot be written. ``note`` is handed one line
    saying what the download ran into -- a resume, answers cut short or for
    the wrong range, stalled connections -- when it ran into anything.
    ``spares`` are mirrors asked only when ``urls`` do not deliver. ``on_dry``
    is told, once each time it happens, for how many seconds nothing has
    arrived while the download keeps trying.
    """
    candidates = [urls] if isinstance(urls, str) else [str(u) for u in urls if u]
    if not candidates:
        raise FastDownloadError("No download URL provided.")

    cancel = cancel_event or threading.Event()
    routes = _Routes()
    resolved_urls: list[str] = []
    # Mirrors that did not answer the probe, then the spares: asked once the
    # others run dry. Every answer is checked against the size of the whole
    # file, so one that was not probed cannot serve another file.
    standby: list[str] = []
    total_size = int(expected_size or 0)
    last_probe_err: Optional[Exception] = None
    for candidate in dict.fromkeys([*candidates, *spares]):
        if cancel.is_set():
            break
        if resolved_urls and candidate not in candidates:
            standby.append(candidate)
            continue
        try:
            final_url, probed_size, supports_range = _probe_url(
                candidate, routes=routes)
        except Exception as exc:
            last_probe_err = exc
            standby.append(candidate)
            continue
        if supports_range and probed_size > 0:
            if total_size <= 0:
                total_size = probed_size
            if probed_size == total_size:
                resolved_urls.append(final_url)

    if cancel.is_set():
        raise Cancelled("Download cancelled.")
    if not resolved_urls or total_size <= 0:
        silent = isinstance(last_probe_err,
                            (OSError, http.client.HTTPException))
        raise (DownloadStalled if silent else FastDownloadError)(
            f"Range download unavailable ({last_probe_err or 'no mirror supports byte ranges'})."
        )

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    meta = _meta_path(part)

    min_split = MIN_SPLIT_LARGE if total_size >= 64 * 1024 * 1024 else MIN_SPLIT_SMALL
    worker_count = max(1, min(int(workers), max(1, total_size // min_split)))

    resumed_holes = None
    try:
        # Never written through: a link here is not a download this code
        # started, and O_NOFOLLOW below would refuse it outright.
        if part.is_symlink():
            part.unlink()
        if part.is_file() and meta.is_file():
            if part.stat().st_size == total_size:
                resumed_holes = _load_meta(meta, total_size)
    except OSError:
        resumed_holes = None

    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
    if resumed_holes is not None:
        table = SegmentTable.from_remaining(total_size, resumed_holes)
    else:
        flags |= os.O_TRUNC
        table = SegmentTable.fresh(total_size, worker_count, min_split=min_split)
    resumed_bytes = table.downloaded()

    try:
        if resumed_holes is None:
            # Gone before the part is emptied: a checkpoint left beside a
            # truncated part would resume over its zeros.
            meta.unlink(missing_ok=True)
        fd = os.open(str(part), flags, 0o644)
    except OSError as exc:
        raise FastDownloadError(f"Could not write {part}: {exc}") from exc
    lock = threading.Lock()
    stop_event = threading.Event()
    fatal_error: list[Exception] = []
    # Mirrors that answered a range with 200 or 416: no worker asks them
    # again. They were retried as passing faults, about 40 s per worker
    # before the download gave up on them.
    no_ranges: set[str] = set()
    last_progress_at = [0.0]
    trouble: dict[str, int] = {}

    def count(kind: str):
        with lock:
            trouble[kind] = trouble.get(kind, 0) + 1

    def tell():
        if not note:
            return
        parts = []
        if resumed_bytes:
            parts.append(f"resumed {_size_text(resumed_bytes)} from the last "
                         "attempt")
        with lock:
            counted = sorted(trouble.items(), key=lambda item: -item[1])
        if counted:
            parts.append(", ".join(f"{kind}: {n}" for kind, n in counted))
        if fatal_error and isinstance(fatal_error[0], DownloadStalled):
            missing = table.remaining()
            parts.append(
                f"{_size_text(sum(b - a for a, b in missing))} still missing "
                f"in {len(missing)} piece(s)")
            failed = routes.failed([*candidates, *resolved_urls, *standby])
            if failed:
                parts.append(f"failures by server: {failed}")
        if parts:
            try:
                note("-- fast download: " + "; ".join(parts))
            except Exception:
                pass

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
            try:
                _preallocate(fd, total_size)
            except OSError as exc:
                raise FastDownloadError(
                    f"Could not reserve {_size_text(total_size)} for {part}: "
                    f"{exc}") from exc
            _save_meta(meta, total_size, table.remaining())
        report_progress(force=True)

        if not table.complete():
            # What the workers and the controller share, all of it under
            # ``lock``. Its clocks start here, past a slow preallocation.
            state = _Progress(worker_count, worker_count)

            def live_mirrors() -> list[str]:
                """The mirrors to ask now; called with ``lock`` held."""
                live = [u for u in resolved_urls if u not in no_ranges]
                if not live and standby:
                    call_in_spares()
                    live = [u for u in resolved_urls if u not in no_ranges]
                return live

            def call_in_spares():
                resolved_urls.extend(standby)
                standby.clear()

            def worker_fn(worker_id: int):
                conn: Optional[http.client.HTTPConnection] = None
                url = ""
                retries = 0

                def close_conn():
                    nonlocal conn
                    if conn is not None:
                        with lock:
                            state.open.pop(worker_id, None)
                        try:
                            conn.close()
                        except OSError:
                            pass
                        conn = None

                def store(idx: int, buf: bytearray, offset: int) -> int:
                    """Write ``buf`` at ``offset``; where the next one goes."""
                    nonlocal retries
                    if not buf:
                        return offset
                    try:
                        _pwrite_all(fd, buf, offset)
                    except OSError as exc:
                        raise _WriteFailed(
                            f"Could not write {part}: {exc}") from exc
                    offset += len(buf)
                    with lock:
                        table.commit(idx, len(buf))
                    buf.clear()
                    retries = 0
                    report_progress()
                    return offset

                def leave(idx: int):
                    with lock:
                        table.release(idx)
                        state.active -= 1
                        if table.complete():
                            # Whoever waits for a piece waits for nothing.
                            stop_event.set()

                try:
                    while not stop_event.is_set() and not cancel.is_set():
                        with lock:
                            idx = None
                            if state.active < state.allowed:
                                idx = table.claim(
                                    worker_id, MIN_SPLIT_DRY if state.spells
                                    else min_split)
                            patience = max(SOCKET_TIMEOUT, min(
                                PATIENT_TIMEOUT,
                                SOCKET_TIMEOUT * state.spells))
                            if idx is not None:
                                state.active += 1
                                seg = table.segs[idx]
                                req_start = seg.done
                                req_end = seg.end - 1
                            elif table.complete():
                                return
                        if idx is None:
                            # One connection too many for now, or nothing
                            # left to split. Not kept open meanwhile, as
                            # connections are what there may be too many of;
                            # not gone for good either: a worker that left
                            # could not take over from one that gets nothing.
                            close_conn()
                            stop_event.wait(0.25)
                            continue

                        try:
                            if conn is None:
                                with lock:
                                    live = live_mirrors()
                                if not live:
                                    # The download is already stopping.
                                    raise FastDownloadError(
                                        "No mirror serves byte ranges.")
                                url = routes.mirror(live, worker_id + retries)
                                conn, target, extra = _open_connection(
                                    url, patience, routes)
                                with lock:
                                    state.open[worker_id] = conn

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

                            if resp.status in (200, 416):
                                raise _NoRanges(resp.status, url)
                            if resp.status != 206:
                                raise _BadStatus(resp.status, url)

                            cr = resp.getheader("Content-Range") or ""
                            match = _CONTENT_RANGE_RE.fullmatch(cr.strip())
                            if not match or match.groups() != (
                                    str(req_start), str(req_end), str(total_size)):
                                raise _WrongRange(f"Unexpected Content-Range: {cr!r}")

                            with lock:
                                table.answered(idx)
                            write_off = req_start
                            buf = bytearray()
                            flushed_at = time.monotonic()
                            evicted = False
                            while not stop_event.is_set() and not cancel.is_set():
                                # What has arrived, not a whole chunk: a read
                                # that waits for READ_CHUNK bytes kept a cancel
                                # waiting a minute on a mirror sending 1 KiB a
                                # second, and waited for bytes that never come
                                # past the end of a range whose Content-Length
                                # promised more than it holds.
                                try:
                                    raw = resp.read1(READ_CHUNK)
                                except Exception:
                                    # A connection that went quiet or broke
                                    # still brought what came before. Thrown
                                    # away with it, up to FLUSH_AT each time,
                                    # a network that stalls every connection
                                    # early never got a byte further (#542).
                                    store(idx, buf, write_off)
                                    raise
                                now = time.monotonic()
                                with lock:
                                    take, seg_complete, aborted = table.reserve(
                                        idx, len(raw), now)
                                    state.received += take
                                buf.extend(raw[:take])
                                if (raw and not seg_complete and not aborted
                                        and len(buf) < FLUSH_AT
                                        and now - flushed_at < FLUSH_EVERY):
                                    continue
                                write_off = store(idx, buf, write_off)
                                flushed_at = now
                                if seg_complete or aborted:
                                    evicted = aborted and not seg_complete
                                    break
                                if not raw:
                                    raise _CutShort("Mirror closed before the end of the range")
                            store(idx, buf, write_off)

                            if evicted:
                                routes.blame(url, conn)
                            # A stolen tail can leave megabytes unread on the socket.
                            if resp.will_close or not resp.isclosed():
                                close_conn()
                            leave(idx)

                        except Cancelled:
                            close_conn()
                            leave(idx)
                            cancel.set()
                            stop_event.set()
                            return
                        except Exception as exc:
                            if not isinstance(exc, _WriteFailed) and url:
                                routes.blame(url, conn, exc)
                            close_conn()
                            leave(idx)
                            if cancel.is_set() or stop_event.is_set():
                                return
                            count(_trouble_kind(exc))
                            if isinstance(exc, _NoRanges):
                                # Not a fault that passes: that mirror is
                                # left at once, and with none left the
                                # download stops for the streaming one.
                                with lock:
                                    no_ranges.add(exc.url)
                                    left = live_mirrors()
                                    if not left:
                                        if not fatal_error:
                                            fatal_error.append(exc)
                                        stop_event.set()
                                if not left:
                                    return
                                continue
                            # A full disk was retried as a network fault:
                            # 12 times per worker, 40 s before it gave up.
                            # Nor does a fault of this code's own pass.
                            if (isinstance(exc, _WriteFailed)
                                    or not isinstance(exc, _PASSING)):
                                with lock:
                                    if not fatal_error:
                                        fatal_error.append(exc)
                                stop_event.set()
                                return
                            # Never the end of the download by itself: one
                            # worker that ran out of retries stopped the
                            # fifteen others, and all they were bringing.
                            # The controller decides, on what they all bring.
                            with lock:
                                state.last_error = exc
                            retries += 1
                            stop_event.wait(BACKOFF * 2 ** min(retries - 1, 3))
                finally:
                    close_conn()

            def controller_fn():
                last_tick = time.monotonic()
                last_meta = last_tick
                try:
                    while not stop_event.wait(CONTROLLER_TICK):
                        if cancel.is_set():
                            stop_event.set()
                            return
                        now = time.monotonic()
                        dt = max(0.2, now - last_tick)
                        last_tick = now
                        with lock:
                            evict_stragglers(now, dt)
                            told = watch_flow(now, dt)
                            due = (now - last_meta) >= CHECKPOINT_EVERY
                            snapshot = table.remaining() if due else None
                        if told and on_dry:
                            try:
                                on_dry(told)
                            except Exception:
                                pass
                        if snapshot is not None:
                            last_meta = now
                            _checkpoint(fd, meta, total_size, snapshot)
                        report_progress()
                finally:
                    # Whoever still waits on a mirror waits for nothing now.
                    with lock:
                        waiting = list(state.open.values())
                    for conn in waiting:
                        _hang_up(conn)

            def mark(seg: Segment, kind: str):
                seg.abort = True
                trouble[kind] = trouble.get(kind, 0) + 1

            def evict_stragglers(now: float, dt: float):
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
                    if now - seg.last_data_at >= STALL_TIMEOUT:
                        mark(seg, "stalled connections")
                    elif (
                        median >= STRAGGLER_MIN_MEDIAN
                        and (now - seg.claimed_at) >= STRAGGLER_GRACE
                        and seg.left() >= STRAGGLER_MIN_LEFT
                        and seg.speed < median * STRAGGLER_RATIO
                    ):
                        mark(seg, "slow connections")

            def watch_flow(now: float, dt: float) -> float:
                """What to do about all the connections together bringing
                nothing, or next to nothing. Returns for how long it has been
                nothing, the one time per dry spell the player is told."""
                state.rate = (0.7 * state.rate
                              + 0.3 * (state.received - state.seen) / dt)
                state.seen = state.received
                if state.received - state.wet_bytes >= DRY_BYTES:
                    state.wet_bytes, state.wet_at = state.received, now
                    state.moved = True
                    state.spells = 0
                dry = now - state.wet_at
                refused = isinstance(state.last_error,
                                     (_BadStatus, _WrongRange))
                if dry >= (DRY_LIMIT_MOVING if state.moved and not refused
                           else DRY_LIMIT):
                    if not fatal_error:
                        stalled = DownloadStalled(
                            f"Nothing arrived for {int(dry)} seconds "
                            f"({state.last_error or 'no answer'}).")
                        stalled.starved = not refused
                        fatal_error.append(stalled)
                    stop_event.set()
                    return 0.0
                if dry >= DRY_SPELL * (state.spells + 1):
                    if not state.spells:
                        # As many as this starved: never as many again.
                        state.ceiling = max(1, state.allowed - 1)
                    state.spells += 1
                    state.allowed = max(1, state.allowed // 2)
                    trouble["spells without data"] = (
                        trouble.get("spells without data", 0) + 1)
                    call_in_spares()
                    # A trickle never times out, so it would hold on to its
                    # worker to the end: opened again, somewhere else.
                    for seg in table.segs:
                        if seg.worker is not None and not seg.finished():
                            seg.abort = True
                    if state.spells == 2:
                        return dry
                elif not state.spells and now - state.grown_at >= GROW_EVERY:
                    state.grown_at = now
                    state.allowed = min(state.ceiling, state.allowed + 1)
                if state.rate >= CRAWL_SPEED or state.spells:
                    state.brisk_at = now
                    if state.rate >= CRAWL_SPEED:
                        state.moved_on = 0
                elif (now - state.brisk_at >= CRAWL_AFTER
                        and now - state.moved_on_at >= CRAWL_EVERY
                        and state.moved_on < 2 * worker_count):
                    settled = [seg for seg in table.segs
                               if seg.worker is not None and not seg.abort
                               and not seg.finished()
                               and now - seg.claimed_at >= STRAGGLER_GRACE]
                    if settled:
                        state.moved_on += 1
                        state.moved_on_at = now
                        call_in_spares()
                        mark(min(settled, key=lambda seg: seg.speed),
                             "slow connections")
                return 0.0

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
        tell()
        if fatal_error:
            _checkpoint(fd, meta, total_size, table.remaining())
            if isinstance(fatal_error[0], DownloadStalled):
                raise fatal_error[0]
            raise FastDownloadError(f"Segmented download failed: {fatal_error[0]}") from fatal_error[0]
        if not table.complete():
            _checkpoint(fd, meta, total_size, table.remaining())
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
    except Exception as exc:
        try:
            os.close(fd)
            fd = -1
        except OSError:
            pass
        if not keep_part_on_error:
            part.unlink(missing_ok=True)
            meta.unlink(missing_ok=True)
        # The part file could not be grown, written or synced: the
        # streaming download is still worth a try, and says what the disk
        # is short of in its own words.
        if isinstance(exc, OSError):
            raise FastDownloadError(f"Segmented download failed: {exc}") from exc
        raise
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass

    try:
        size = part.stat().st_size
        if size != total_size:
            raise FastDownloadError(
                f"Downloaded size mismatch (expected {total_size}, got {size}).")
        part.replace(dest)
    except OSError as exc:
        raise FastDownloadError(f"Segmented download failed: {exc}") from exc
    meta.unlink(missing_ok=True)
    return dest
