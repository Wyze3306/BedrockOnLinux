"""bol.xodus — Minecraft acquisition through the Xodus CLI.

Xodus (https://github.com/xodus-gaming/xodus, GPL-3.0) is how the launcher gets
Minecraft: it signs in to the user's own Microsoft account, asks Microsoft's
licensing service for the title license — which carries the content key — then
streams the MSIXVC package from the official Xbox CDN and decrypts it on the
fly. It replaced a third-party repository that redistributed a DRM-stripped
copy of the game, so the account now has to actually own Minecraft.

Everything here shells out to the ``xodus-cli`` binary; no Xodus code is
linked. See third_party/xodus/README.md for the pin and the licensing note.
"""
# SPDX-License-Identifier: MIT

import fcntl
import hashlib
import html
import http
import ipaddress
import json
import os
import pty
import re
import select
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import termios
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import fastdl, hostarch, proxy, webview, xboxstatus
from .archive import safe_extract_tar
from .config import (
    APP,
    CACHE,
    GDK_LINKS_URL,
    LEGACY_XODUS_KEYRING,
    LOGS,
    MC_PRODUCTS,
    XODUS_ARCHIVE_SHA256,
    XODUS_ARM64_ARCHIVE_SHA256,
    XODUS_BIN,
    XODUS_DIR,
    XODUS_HOME,
    XODUS_KEYRING,
    XODUS_REV,
)
from .log import BolError, Cancelled, err, fixable, info, ok, warn
from .util import (
    DOWNLOAD_CANCELLED_MESSAGE,
    AssetMissing,
    DownloadNotSaved,
    _fetch_with_fallback,
    download,
    download_failure_reason,
    download_first,
    download_hooks,
    files_url,
    https_proxy_in_use,
    install_lock,
    release_asset_url,
    run_until_cancelled,
    stop_if_cancelled,
)


class XodusError(BolError):
    """Xodus could not do what was asked."""


class NotSignedIn(XodusError):
    """No Microsoft account is linked to Xodus."""


class SessionRefused(NotSignedIn):
    """Microsoft refused the saved Microsoft Store session that the download
    and the game's licence are fetched with (#367). The launcher has signed
    it out by then (_drop_refused_session), so what is left is the sign-in
    that makes a new one -- which every caller of NotSignedIn offers, rather
    than a sign-out the player had to find for themselves (#512)."""


class NotOwned(XodusError):
    """The linked account does not own the requested edition."""

    player_fixable = True


class LoginCancelled(XodusError):
    """The sign-in was closed from the launcher rather than by Microsoft."""


class _AllSourcesFailed(XodusError):
    """Every source of a download was tried and none installed the build.

    Not one of the refusals _raise_unretryable names -- no licence, no room,
    no session -- which no other source could change: ``line`` is what the
    last attempt printed, and another source may still get through.
    ``network`` is whether it was the connection that failed, which another
    go may find back.
    """

    def __init__(self, message, line="", network=False):
        super().__init__(message)
        self.line = line
        self.network = network


# Named, because it is also how the window tells a cancellation from a
# failure: a worker thread carries the message across and not the exception.
LOGIN_CANCELLED_MESSAGE = "The Microsoft sign-in was cancelled."


# "Package was not found, is it owned by the user?" is what xodus prints when
# GetBasePackage refuses; it is by far the most common real-world failure, and
# it means something the user can act on rather than a bug. "not entitled to
# this content" is the same answer from the licensing service, which is the
# one a download started from a CDN URL gets -- and it arrives with exit
# code 0, so it used to be reported as "installed no game".
_NOT_OWNED = re.compile(
    r"package was not found|is it owned by the user|"
    r"not entitled to this content", re.I)
# The token failures are quoted from xodus-cli, typo included ("Unspported
# user token"), because that is what has to be matched.
_NO_CREDENTIALS = re.compile(
    r"unable to initialize credentials|invalid sts token|"
    r"no user token|not logged in|didn't log in|"
    r"un(sup|sp)ported (user )?token|failed to get exchange ms token", re.I)
# The saved sessions were sent and Microsoft answered with a SOAP Fault: it
# no longer takes them. On the download path this is the first request
# signed with the device's session, so a device session Microsoft refuses
# lands here too -- and a sign-in alone keeps that device session, so the
# download failed the same way after it and the launcher asked for the
# sign-in again, round and round (#412). Expired sessions do not get this
# far: xodus-cli reads their lifetime first and says "not logged in".
_SESSION_FAULT = re.compile(r"failed to get exchange ms token", re.I)
_SESSION_FAULT_MESSAGE = (
    "Microsoft no longer accepts the saved sign-in for the Minecraft "
    "download, so the launcher cleared it. Sign in again.")
# This computer's Microsoft Store session, refused (#367). xodus-cli up to
# 64d39eb87a56-p8 panicked on the refusal ("Exchange token supports only
# singular token right now Fault(Fault)"); later ones sign the device in
# again and try once more, and report the second refusal. Signing out of the
# Store account drops that session and keeps the device, so the next sign-in
# starts a new one without using up one of the account's ten devices.
_SESSION_REFUSED = re.compile(
    r"Exchange token supports only singular token[^\n]*Fault|"
    r"Microsoft session was refused again after signing it in afresh", re.I)
# A failure that got no answer at all is the network's, not a refusal or an
# expired token. Keep TLS/EOF/timeout/reset errors here so transient proxy or
# network drops never trigger a false NotSignedIn / re-login prompt. Not
# "reqwest::Error" alone: reqwest names an HTTP refusal that way too
# ("reqwest::Error { kind: Status(401) ..."), and that one is an answer.
_NO_NETWORK = re.compile(
    r"Error making a request|error sending request|dns error|"
    r"failed to lookup address|Connection refused|Connection reset|"
    r"Network is unreachable|tls handshake|UnexpectedEof|"
    r"timed out|ConnectError|Connect,",
    re.I)


def session_refused_message():
    """What a download Microsoft refused the Store session of says, once the
    launcher has signed that session out (_raise_unretryable)."""
    from .i18n import tr  # noqa: PLC0415
    return tr(
        "Microsoft no longer accepts this computer's Microsoft Store "
        "session, which the download is signed with, so the launcher signed "
        "it out. Sign in to Download Minecraft again: the new sign-in starts "
        "a new session.")


# Out of room, said outright: "not enough free disk space on /home: need
# 2182632068 bytes, have 4096 bytes (files: 2182632068)". xodus-cli prints it
# and returns -- exiting 0 -- before a single game file is written.
_NO_ROOM = re.compile(
    r"not enough free disk space|failed to determine available space", re.I)
# The download racing its own package cache, which is what most reports of a
# failed install turn out to be (#217). xodus-cli streams the package through
# ".xodus-streaming-tmp.msixvc" in the destination and reads it back through a
# second handle to parse the package layout out of it -- but it counts the
# bytes tokio *accepted*, and tokio reports a file write accepted as soon as it
# has handed it to a blocking thread. A read dispatched to that same pool can
# overtake the write it is waiting for, find the file short, and take that for
# a corrupt package:
#   ok: Header(Io(Custom { kind: UnexpectedEof,
#                          error: "cache ended before cached_len" }))
# Measured against the pinned build, the cache claimed as much as 17 KiB more
# than the file held, on an idle disk with room to spare. A disk with no room
# left produces the same short read, so the two are told apart by the
# arithmetic below rather than by the message.
_CACHE_SHORT = re.compile(r"cache ended before cached_len", re.I)
# How many extra goes that race is worth. It is lost on a small fraction of
# the reads that land on a boundary, so a second attempt usually gets through
# and a third almost always does; past that the destination is telling us
# something else is wrong with it.
_CACHE_RACE_RETRIES = 3
# Microsoft licenses Store content to a device, and an account may hold ten of
# them at once. Until issue #198 every restart of the Flatpak claimed another,
# so an account can arrive here with its ten devices taken by a bug rather than
# by ten machines -- and Microsoft's own sentence says nothing about where they
# are given back.
_DEVICE_LIMIT = re.compile(r"device group is full", re.I)
# The licence Microsoft issues for the content, and xodus-cli refusing to read
# it. LicenseInfo/@Type names the kind of entitlement it was granted for, and
# the deserializer names four of them -- Microsoft also issues "Trial", for an
# entitlement that is time limited rather than owned outright, and a licence
# carrying it takes the download down from inside the library:
#   called `Result::unwrap()` on an `Err` value: Custom("unknown variant
#     `Trial`, expected one of `Device`, `User`, `Full`, `KeyHolder`")
# Nothing in xodus reads that field -- the content key travels in the
# SPLicenseBlock beside it -- so third_party/xodus/patches/0002 keeps a type it
# cannot name instead of refusing the licence, and 0003 turns whatever else a
# licence can fail to be into the sentence matched on the second line here
# rather than a panic. Both are matched: the patched binary is what the
# launcher downloads only once its rev is published and pinned, and until then
# this is the one thing that can say what happened.
_LICENSE_UNREADABLE = re.compile(
    r"unknown variant `[^`]*`, expected one of[^\n]*`(KeyHolder|Offline)`|"
    r"the license could not be read", re.I)
# The download server's name not resolving, as reqwest reports it:
#   url: "http://assets1.xboxlive.com/Z/…", source: hyper_util::client::legacy::
#   Error(Connect, ConnectError("dns error", Custom { kind: Uncategorized,
#   error: "failed to lookup address information: Name or service not known" }))
# By then the account has signed in through other Microsoft servers, so what
# fails is this one name -- a DNS filter blocking xboxlive.com, typically --
# and the raw error was all players got to go on (#252). Every mirror is
# still tried: they are different names.
_DNS_FAILURE = re.compile(
    r'ConnectError\("dns error"|failed to lookup address information', re.I)
# A connection that dropped or never answered: the network, not the
# mirror or the account. #443 lost a whole install to one such drop on each
# of the two mirrors, a few seconds apart; a later round usually gets through.
_NETWORK_HICCUP = re.compile(
    r"TimedOut|timed out|Connection reset|ConnectionReset|"
    r"upstream ended before|connection closed before|broken pipe|"
    r"Network is (?:unreachable|down)|os error (?:100|101|104|110|113)\b",
    re.I)
# No route to the server at all: the connection was refused before a packet
# left (ENETUNREACH, ENETDOWN, EHOSTUNREACH), as reqwest reports it:
#   ConnectError("tcp connect error", <ip>:80, Os { code: 101,
#     kind: NetworkUnreachable, message: "Network is unreachable" })
# By then reqwest has tried every address of the name, IPv6 and IPv4 alike
# (hyper-util's happy eyeballs report the last one to fail), and #475 got
# the same answer from github.com, which has no IPv6 address at all: the
# computer was offline, not short of one address family.
_NO_ROUTE = re.compile(
    r"Network is (?:unreachable|down)|No route to host|NetworkUnreachable|"
    r"NetworkDown|HostUnreachable|os error (?:100|101|113)\b", re.I)
_NO_ROUTE_REASON = re.compile(
    r'message: "((?:Network is|No route)[^"]*)"', re.I)
# A connection refused outright (ECONNREFUSED), as reqwest reports it:
#   ConnectError("tcp connect error", 0.0.0.0:80, Os { code: 111,
#     kind: ConnectionRefused, message: "Connection refused" })
# Not a drop that another round waits out: something answered, and said no.
# The address is where the connection went: the proxy this session goes
# through, or nowhere at all (0.0.0.0) for a name a DNS blocker answered.
_REFUSED = re.compile(r"Connection refused|ConnectionRefused|os error 111\b",
                      re.I)
_REFUSED_AT = re.compile(r'ConnectError\("[^"]*", \[?([0-9A-Fa-f.:]+?)\]?:\d+,')
# How many more rounds through the mirrors such a drop is worth, and the
# pause before each.
_NETWORK_ROUNDS = 2
_NETWORK_PAUSE = 15
# A download server that answered, and would not serve the package for now:
# Microsoft's CDN overloaded or briefly down, as reqwest reports it (#499):
#   reqwest::Error { kind: Status(503, None),
#     url: "http://assets2.xboxlive.com/14/…/Microsoft.MinecraftUWP_….msixvc" }
# Both mirrors said it, a few seconds apart, and that was the install's end
# with the Debug dump as its message. It passes: every mirror is asked
# again after a pause, each longer than the last.
_SERVER_BUSY = re.compile(
    r"Status\((?:429|50[0234])\b|HTTP (?:Error |status )?(?:429|50[0234])\b|"
    r"\b(?:429 Too Many Requests|50[0234] (?:Internal Server Error|Bad "
    r"Gateway|Service Unavailable|Gateway Time-?out))\b", re.I)
_SERVER_STATUS = re.compile(
    r"Status\((\d{3})|HTTP (?:Error |status )?(\d{3})|\b(\d{3}) (?:Too Many|"
    r"Internal Server|Bad Gateway|Service Unavailable|Gateway Time)", re.I)
_BUSY_PAUSES = (15, 45, 90)
_STATUS_NAMES = {429: "Too Many Requests", 500: "Internal Server Error",
                 502: "Bad Gateway", 503: "Service Unavailable",
                 504: "Gateway Timeout"}
# A download server that answered, and would not hand the package over at
# all, as reqwest reports it -- in #513, assets1.xboxlive.cn, the server of
# Microsoft's China CDN the Store named first for Dungeons II:
#   reqwest::Error { kind: Status(403, None),
#     url: "…/Microsoft.MinecraftDungeons2_1.2.2.0_x64__8wekyb3d8bbwe.msixvc" }
# An answer about the package rather than the load: unlike a busy server's
# it is not waited out, and the next mirror, when there is one, is asked.
_PACKAGE_REFUSED = re.compile(
    r'Status\((40[34]|410)\b[^}]*?url: "https?://([^/":]+)[^"]*\.msixvc"',
    re.I)
# xodus-cli asks each server the Store lists for the package in turn
# (64d39eb87a56-p16), printing why each one it passed did not open it, and
# says this once none did. Without it, a refusal it printed was a server it
# passed for the next one, which then served the package.
_NONE_SERVED = re.compile(r"No download server served the package")
_REFUSAL_NAMES = {403: "Forbidden", 404: "Not Found", 410: "Gone"}
_DNS_HOST = re.compile(r'(?:url: "https?://|Domain\(")([^/":)\s]+)')
_DNS_REASON = re.compile(r'failed to lookup address information: ([^"}]+)')
# The licensing service turning the licence request down, as xodus-cli
# reports it (third_party/xodus/patches): the HTTP status, then the reason --
# the inner error of the service's JSON answer, or else the first 300
# characters of whatever came back. An error page from a gateway on the way
# is HTML, over several lines, and its last one -- "</html>" -- was all the
# player got to read, as if it were the service's answer about the account
# (#514).
_LICENCE_REFUSED = re.compile(
    r"the licensing service refused the request \(HTTP (\d{3})\):[ \t]*(.*)",
    re.I | re.S)
_HTML_PAGE = re.compile(r"<\s*(?:!doctype\s+html|html|head|body|title)\b",
                        re.I)
_HTML_HEADING = re.compile(
    r"<title[^>]*>(.*?)</title\s*>|<h1[^>]*>(.*?)</h1\s*>", re.I | re.S)
_HTML_TAG = re.compile(r"<[^>]*>")
# Statuses that say the service is overloaded or briefly down rather than
# anything about the account: asked again after each pause, then said as
# such. The same ones as _SERVER_BUSY, which a download's own rounds go by.
_LICENCE_BUSY = frozenset({429, 500, 502, 503, 504})
_LICENCE_PAUSES = (5, 15)
_LICENSING_HOST = "licensing.mp.microsoft.com"

# indicatif renders "  12.34 MiB/ 862.00 MiB"; the total bar is the one whose
# message is the launcher-visible stage rather than a file name.
_PROGRESS = re.compile(
    r"^\s*(?P<msg>\S[^\d]*?)\s+"
    r"(?P<done>[\d.]+)\s*(?P<du>[KMGT]?i?B)\s*/\s*"
    r"(?P<total>[\d.]+)\s*(?P<tu>[KMGT]?i?B)")
_UNITS = {"B": 1, "KiB": 1 << 10, "MiB": 1 << 20, "GiB": 1 << 30,
          "TiB": 1 << 40}
# Only the label is checked, and it has to be the *whole* label: a per-file
# or per-segment bar can be captioned "Downloading <name>", and a prefix
# match would take that for the aggregate bar too. Its own total is a single
# file, almost always small next to the whole package, so for one frame the
# launcher would report progress against the wrong denominator entirely --
# a percentage that has nothing to do with the real download -- until the
# next line carrying the real "Downloading" bar corrects it (#223).
_TOTAL_BAR = re.compile(r"^(initializing|downloading)\s*$", re.I)
# One whole redrawn frame: label, bytes, rate, the bar and its percentage.
# indicatif redraws every bar it has many times a second, all of them on one
# line separated by cursor moves rather than newlines, while xodus-cli prints
# onto the same stream from another thread -- so a message can arrive with a
# redraw around it, and dropping the whole line drops the only sentence
# saying what went wrong ("installed no game and printed no reason for it",
# #242). Taking the frames out leaves exactly what was not a bar.
#
# The label is bounded rather than kept clear of digits the way _PROGRESS's
# is: these are file names, "hurt_land1.fsb" among them, and indicatif
# truncates each one to the 30 columns the template gives it.
_BAR_FRAME = re.compile(
    r"\S.{0,29}?\s{2,}[\d.]+\s*[KMGT]?i?B\s*/\s*[\d.]+\s*[KMGT]?i?B"
    r"[^\[\]]*\[[^\]]*\]\s*\d+\s*%")
# What is left of a frame the read happened to cut in half. Sizes written the
# way a bar writes them, which no sentence xodus-cli prints ever is: its own
# out-of-room line counts in plain bytes.
_BAR_REMNANT = re.compile(r"[\d.]+\s*[KMGT]?i?B\s*/\s*[\d.]+\s*[KMGT]?i?B")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# No line xodus-cli means to print is anywhere near this long, and one that is
# has been run together with a redraw rather than written.
_LINE_CAP = 1000
# ld.so, not Xodus: "…/xodus-cli: error while loading shared libraries:
# libwebkit2gtk-4.1.so.0: cannot open shared object file: No such file or
# directory" is all a host without WebKitGTK ever gets to print.
_LOADER_ERROR = re.compile(
    r"error while loading shared libraries:\s*([^:\s]+)")

# Failures that would otherwise be repeated by every refresh of a window.
_WARNED = {}


# The one "version" of a title the Store alone serves: the build it serves
# today. Its folder is games/<edition>/current/, updated in place.
STORE_BUILD = "current"


def edition(edition_id):
    """The MC_PRODUCTS entry for an edition id, or None."""
    return next((e for e in MC_PRODUCTS if e["id"] == edition_id), None)


def list_editions():
    """The editions Xodus can install."""
    return [dict(e) for e in MC_PRODUCTS]


def version_key(version):
    """Sort key for a Bedrock version string, tolerant of odd entries."""
    parts = []
    for piece in str(version).split("."):
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def _indexed_url(edition_entry, url):
    """Accept an indexed CDN URL, or return None with the reason logged.

    GetBasePackage only answers with the current build, so older ones come
    from a third-party index of CDN locations. The index carries no game data,
    but it decides what gets downloaded, so each entry has to look like what it
    claims: Microsoft's own asset host, this edition's content id, and an
    MSIXVC package.
    """
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return None
    host = parsed.hostname or ""
    if not (host == "xboxlive.com" or host.endswith(".xboxlive.com")):
        return None
    if not parsed.path.lower().endswith(".msixvc"):
        return None
    if edition_entry["content_id"].lower() not in parsed.path.lower():
        return None
    return url


def version_catalogue(edition_id, ignore_cache=False):
    """Installable builds for an edition, newest first.

    Each entry is ``{"version": "1.26.44.3", "urls": [...]}``. Network failures
    fall back to the cached copy, so an offline launcher still lists what it
    listed last time instead of offering nothing. A build the index does not
    list yet carries ``"source"``: "store" (the Store serves it now) or
    "added" (the player gave its link).
    """
    entry = edition(edition_id)
    if entry is None:
        return []
    if entry.get("catalogue") == "store":
        # No index knows these titles, and none is needed: the Store serves
        # one build, GetBasePackage names it, and `xodus-cli streaming
        # <product-id>` downloads it -- or the delta to it, over the build
        # already in the folder. So there is one entry, the product itself.
        return [{"version": STORE_BUILD, "urls": [entry["product"]]}]
    from . import extrabuilds  # noqa: PLC0415

    # The index runs about a day behind the Store (#427). The builds it has
    # not listed yet -- the one the Store serves now, and any the player
    # added by link -- come from bol.extrabuilds, until the index lists them.
    try:
        out = _index_builds(entry, ignore_cache)
    except XodusError:
        extra = extrabuilds.merge(edition_id, [], index_ok=False,
                                  force=ignore_cache)
        if not extra:
            raise
        out = extra
    else:
        out = extrabuilds.merge(edition_id, out, force=ignore_cache)
    out.sort(key=lambda item: version_key(item["version"]), reverse=True)
    return out


def _index_builds(entry, ignore_cache=False):
    """The builds the GdkLinks index lists for an edition."""
    try:
        payload = _fetch_with_fallback(
            "gdk-links.json", GDK_LINKS_URL,
            ttl=0 if ignore_cache else 43200)
    except Exception as exc:
        raise XodusError(
            f"Could not read the list of Minecraft builds ({exc})."
        ) from exc
    channel = (payload or {}).get(entry["channel"])
    if not isinstance(channel, dict):
        raise XodusError(
            f"The list of Minecraft builds has no '{entry['channel']}' "
            "section.")

    out = []
    for version, urls in channel.items():
        if not isinstance(urls, list):
            continue
        usable = [u for u in (_indexed_url(entry, str(candidate))
                              for candidate in urls) if u]
        if usable:
            out.append({"version": str(version), "urls": usable})
    return out


# ---------------------------------------------------------------- binary


def cli_available():
    return XODUS_BIN.is_file() and os.access(XODUS_BIN, os.X_OK)


# The aarch64 build of the same revision (#250): released under its own tag,
# xodus-<rev>-aarch64, as xodus-cli-<rev>-aarch64.tar.gz.
ARM64_SUFFIX = "-aarch64"


def _release_urls(rev, asset):
    """Where `asset` of xodus build `rev` is served: the launcher's file
    store, else the release of its own builds had before the store."""
    return (files_url(asset), release_asset_url(f"xodus-{rev}", asset))


def _arm64_build():
    """(marker, sha256, urls, asset) of the native aarch64 xodus-cli, or None
    where it is not used (bol.hostarch.native_helpers).

    The data feed names x86-64 builds only, so an ARM computer keeps to the
    pinned one; the marker carries the suffix, so an x86-64 xodus-cli an
    earlier launcher installed here is replaced by the native one.
    """
    if not hostarch.native_helpers():
        return None
    asset = f"xodus-cli-{XODUS_REV}{ARM64_SUFFIX}.tar.gz"
    return (XODUS_REV + ARM64_SUFFIX, XODUS_ARM64_ARCHIVE_SHA256,
            _release_urls(XODUS_REV + ARM64_SUFFIX, asset), asset)


def effective_rev():
    """The downloader revision in force: the data feed's, else the pinned."""
    if _arm64_build():
        return XODUS_REV
    from . import feed
    return feed.resolve("xodus", XODUS_REV, XODUS_ARCHIVE_SHA256)[0]


def ensure_cli():
    """Fetch + unpack the pinned xodus-cli into XODUS_DIR on first use.

    Mirrors fixups.ensure_openssl_xcurl_set(), except that a failure here is
    fatal: without xodus-cli there is no way to install the game at all.

    The signed data feed (bol.feed) may name a newer build than the one this
    launcher was released with. It is tried first and never trusted further
    than its SHA-256; when it cannot be installed the embedded pin is, so a
    feed can add a fix but cannot take the downloader away.
    """
    arm64 = _arm64_build()
    if arm64:
        marker, sha256, urls, asset = arm64
        return _ensure_cli(marker, sha256, urls, asset=asset)
    from . import feed
    rev, sha256, url = feed.resolve("xodus", XODUS_REV, XODUS_ARCHIVE_SHA256)
    if rev != XODUS_REV:
        try:
            return _ensure_cli(rev, sha256, (url,) if url else None,
                               attempts=2)
        except BolError as exc:
            warn(f"The updated Minecraft downloader ({rev}) could not be "
                 f"installed ({exc}); using the one this launcher shipped "
                 "with.")
    return _ensure_cli(XODUS_REV, XODUS_ARCHIVE_SHA256, None)


def _ensure_cli(rev, pinned_sha256, urls, attempts=5, asset=None):
    marker = XODUS_DIR / ".rev"

    def ready():
        return cli_available() and marker.exists() and \
            marker.read_text().strip() == rev

    if ready():
        return XODUS_BIN
    # One download at a time, in this process and any other: a sign-in and a
    # PLAY that fetched it together wrote into the same .part file, and PLAY
    # failed on a file the sign-in had already renamed (#481).
    with install_lock(CACHE / ".xodus-cli.lock"):
        if ready():
            return XODUS_BIN
        return _install_cli(rev, pinned_sha256, urls, attempts, asset, marker)


def _cli_download_failed(exc):
    """What to say when xodus-cli could not be downloaded (#481).

    download() ends on "Download failed after 5 attempts: <url>" and
    urllib's own words, "<urlopen error [Errno -3] Temporary failure in
    name resolution>", which is what the sign-in showed as its error. Those
    stay in the activity log; the player is told what they mean, and what
    the download is.
    """
    reason = download_failure_reason(str(exc), "github.com")
    if not reason:
        lines = [line.strip() for line in str(exc).splitlines()
                 if line.strip()]
        reason = ("the download failed ("
                  + (lines[-1] if lines else type(exc).__name__) + ")")
    proxy = (" This session sends its connections through a proxy "
             "(https_proxy): check that it is running and lets github.com "
             "through." if https_proxy_in_use() else "")
    return ("xodus-cli, the program that signs in to Microsoft and downloads "
            f"Minecraft, could not be downloaded: {reason}. It is downloaded "
            f"once, from github.com.{proxy} Check the internet connection, "
            "then try again.")


def _install_cli(rev, pinned_sha256, urls, attempts, asset, marker):
    asset = asset or f"xodus-cli-{rev}.tar.gz"
    # Unreleased candidates carry the reviewed asset beside the launcher, like
    # the engine archive, so local testing needs nothing published.
    anchors = []
    appimage = os.environ.get("APPIMAGE", "").strip()
    if appimage:
        anchors.append(Path(appimage).expanduser().resolve().parent)
    try:
        anchors.append(Path(sys.argv[0]).expanduser().resolve().parent)
    except (OSError, RuntimeError):
        pass
    tar = next((anchor / asset for anchor in anchors
                if (anchor / asset).is_file()), None)
    local_archive = tar is not None

    if not local_archive:
        tar = CACHE / asset
        if not tar.is_file():
            info("Downloading the Minecraft downloader (one-time) …")
            try:
                download_first(urls or _release_urls(rev, asset), tar,
                               CLI_LABEL, attempts=attempts,
                               fetch=download, missing_ok=True)
            except AssetMissing as exc:
                raise XodusError(
                    f"The Xodus downloader '{asset}' has not been published "
                    "yet.") from exc
            except DownloadNotSaved:
                raise
            except BolError as exc:
                raise fixable(XodusError(_cli_download_failed(exc))) from exc

    expected = pinned_sha256.strip().lower()
    if not expected:
        raise XodusError(
            "XODUS_ARCHIVE_SHA256 is unset, so the Xodus downloader cannot be "
            "verified. Publish a build with .github/workflows/build-xodus.yml "
            "and pin its SHA-256 in bol/config.py.")
    actual = hashlib.sha256(tar.read_bytes()).hexdigest()
    if actual != expected:
        # Never keep bytes that failed the pin: a cached bad archive would make
        # every later retry fail before download() could fetch a good one.
        if not local_archive:
            tar.unlink(missing_ok=True)
        raise XodusError(
            f"Xodus downloader SHA-256 mismatch (expected {expected}, got "
            f"{actual}); it was not installed."
            + ("" if local_archive else
               " Try again: it is downloaded afresh. If this happens again, "
               "something on this network or computer changes downloads, "
               "such as a proxy or an antivirus."))

    XODUS_DIR.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".xodus-dl-", dir=XODUS_DIR.parent))
    try:
        with tarfile.open(tar) as archive:
            safe_extract_tar(archive, staging)
        binary = staging / "xodus-cli"
        if not binary.is_file():
            raise XodusError("The Xodus archive contains no xodus-cli binary.")
        binary.chmod(0o755)
        XODUS_DIR.mkdir(parents=True, exist_ok=True)
        for item in staging.iterdir():
            if item.is_file() and not item.is_symlink():
                target = XODUS_DIR / item.name
                fd, tmp_name = tempfile.mkstemp(
                    prefix="." + item.name + "-", dir=XODUS_DIR)
                os.close(fd)
                tmp = Path(tmp_name)
                try:
                    shutil.copy2(item, tmp)
                    tmp.replace(target)
                finally:
                    tmp.unlink(missing_ok=True)
        marker.write_text(rev + "\n", encoding="utf-8")
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    ok(f"Minecraft downloader ready (xodus {rev})")
    return XODUS_BIN


# ---------------------------------------------------------------- account


def home():
    """The HOME xodus-cli is run with, created if it is not there yet.

    Xodus writes its keyring to ``$HOME/.xodus-keyring.ron``, and $HOME is the
    wrong place for it. Inside the Flatpak that directory is a tmpfs the
    sandbox throws away on exit, so the sign-in lasted exactly as long as the
    window it was made in (issue #198). Losing it is worse than a sign-out:
    every Xodus command that needs an identity calls provision_device() when
    the keyring has no device credentials, so each restart claimed *another*
    Microsoft Store device, and an account may hold ten before the licensing
    service stops handing out the game — "Device group is full, please remove
    a device and try again", with the remedy on a web page rather than here.

    A directory of the launcher's own avoids all of it: it is inside DATA, so
    it persists exactly as long as the installed game does, in every packaging,
    and it needs no Flatpak permission because that is already the app's own
    storage. Nothing but Xodus is put in it — the user's real home is neither
    read nor written.
    """
    try:
        XODUS_HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        # Once per run: signed_in() asks for this directory every time a
        # window refreshes, and one that cannot be created stays that way.
        if not _WARNED.get("home"):
            _WARNED["home"] = True
            warn(f"Could not create {XODUS_HOME} for the Microsoft Store "
                 f"sign-in ({exc}).")
        return XODUS_HOME
    _adopt_legacy_keyring()
    return XODUS_HOME


def _write_keyring(keyring, blob):
    """Put ``blob`` in place as a keyring, whole and private."""
    keyring.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, staged = tempfile.mkstemp(prefix=".keyring-", dir=keyring.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(blob)
        # The tokens are the account. mkstemp() already makes the copy 0600;
        # say so, since Xodus itself writes the file 0644 (#379).
        os.chmod(staged, 0o600)
        os.replace(staged, keyring)
    finally:
        Path(staged).unlink(missing_ok=True)


def _adopt_legacy_keyring():
    """Take along a keyring written before the launcher owned Xodus's home.

    Anyone who signed in before this release has their tokens in
    ``$HOME/.xodus-keyring.ron``, and starting that session over is not free:
    it spends one of the account's ten Store devices. So the file comes with
    them. It is copied rather than moved, like every other migration here, so
    an older launcher on the same machine keeps the session it wrote; logout()
    removes the copy left behind, so unlinking the account still leaves no
    live tokens in the user's home directory.

    Costs two stat() calls and touches nothing once there is a keyring in the
    new place, which is what lets signed_in() ask for it on every refresh.
    """
    if XODUS_KEYRING.exists() or not LEGACY_XODUS_KEYRING.is_file():
        return False
    try:
        _write_keyring(XODUS_KEYRING, LEGACY_XODUS_KEYRING.read_bytes())
    except OSError as exc:
        # Once per run, like home(): this is asked again at every refresh.
        if not _WARNED.get("adopt"):
            _WARNED["adopt"] = True
            warn(f"Could not copy the Microsoft Store sign-in into "
                 f"{XODUS_HOME} ({exc}); you may have to sign in again.")
        return False
    info("Kept the existing Microsoft Store sign-in "
         f"({LEGACY_XODUS_KEYRING} → {XODUS_KEYRING}).")
    return True


# The keyring entries `xodus-cli login` writes for the account it signs in.
_USER_ENTRIES = (b'"user-tokens"', b'"user-DA"')


def signed_in():
    """True when Xodus holds a usable Microsoft *user* session.

    Xodus is built with --features key-chain-file, so its tokens live in a
    single RON file instead of a D-Bus secret service (which does not exist in
    a Steam Deck Game Mode session or inside a Flatpak sandbox); home() says
    where that file is now kept. This is also where a keyring left in the
    user's own home by an earlier release is taken over, because it is the
    question every window asks before it offers anyone a sign-in.

    The file existing proves nothing: every command that needs an identity
    provisions device credentials first, which creates the keyring with only a
    'device-tokens' entry. Downloading needs what `xodus-cli login` stores for
    the account: its tokens under 'user-tokens' and the account itself under
    'user-DA'. Every license request reads both, and a keyring holding the
    first without the second ended the download on "called
    `Result::unwrap()` on an `Err` value: NotFound" instead of asking anyone to
    sign in (#260).
    """
    _adopt_legacy_keyring()
    try:
        blob = XODUS_KEYRING.read_bytes()
    except OSError:
        return False
    return all(entry in blob for entry in _USER_ENTRIES)


# The account itself, as keyring-core's file store writes the 'user-DA'
# entry: xodus-cli's JSON {"puid", "username"} as a RON list of byte values,
# pretty-printed one value to a line.
_ACCOUNT_ENTRY = re.compile(
    rb'user:\s*"user-DA"\s*,?\s*\)\s*:\s*\{\s*"[^"]*"\s*:\s*\(\s*'
    rb'secret:\s*\[([\d,\s]*)\]')


def keyring_account(keyring=None):
    """The Microsoft account a keyring is signed in to, or None.

    A dict with the account's "puid" and "username" (its sign-in name), read
    from what `xodus-cli login` stored for it. ``keyring`` is the file to
    read; the default is the download's. The Xbox Live session keeps its own
    keyring, so this is how the launcher tells whether the game plays as the
    account that downloads it (#463).
    """
    if keyring is None:
        _adopt_legacy_keyring()
        keyring = XODUS_KEYRING
    try:
        blob = Path(keyring).read_bytes()
    except OSError:
        return None
    if not all(entry in blob for entry in _USER_ENTRIES):
        return None
    match = _ACCOUNT_ENTRY.search(blob)
    if not match:
        return None
    try:
        raw = bytes(int(value) for value in re.findall(rb"\d+", match.group(1)))
        account = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(account, dict):
        return None
    return {key: str(account.get(key) or "") for key in ("puid", "username")}


# The keyring entry xodus-cli writes once it has registered this PC as a
# Microsoft Store device. Every command that needs an identity registers one
# first when it is missing, `xodus-cli login` included.
_DEVICE_ENTRY = b'"dev_license"'

# Registering is where the password prompt of issue #297 comes from: xodus-cli
# puts the firmware's SMBIOS system-information record in the request, as
# Windows does, and only root can read it, so it asks through pkexec. A refusal
# is not an error to it: the device is registered without the record. That is
# what always happens in the Flatpak, which has no pkexec at all.
DEVICE_REGISTRATION_NOTICE = (
    "Your system may ask for your password now. The first sign-in registers "
    "this PC as a Microsoft Store device, as Windows does, and xodus-cli "
    "reads the firmware's system information for it (manufacturer, model, "
    "serial number and UUID) through pkexec. Cancelling that prompt is fine: "
    "the PC is then registered without it, as it always is in the Flatpak.")


def device_registered():
    """Whether xodus-cli has already registered this PC with Microsoft."""
    _adopt_legacy_keyring()
    try:
        return _DEVICE_ENTRY in XODUS_KEYRING.read_bytes()
    except OSError:
        return False


# That entry whole, as keyring-core's file store writes it: its key, and the
# one credential under it.
_DEVICE_CREDENTIAL = re.compile(
    rb'\(\s*service:\s*"[^"]*"\s*,\s*user:\s*"dev_license"\s*,?\s*\)\s*:\s*'
    rb'\{\s*"[^"]*"\s*:\s*\(\s*secret:\s*\[[\d,\s]*\][^{}]*\}')


def _xodus_homes():
    """Every Xodus home of this installation: the download's and the Xbox
    Live sign-in's, here, then in the main installation and its profiles."""
    from . import auth, profiles
    yield XODUS_HOME
    yield auth.XBL_XODUS_HOME
    base = profiles._profile_base()
    for root in (base, *(p["path"] for p in profiles.list_profiles(base))):
        yield Path(root) / XODUS_HOME.name
        yield Path(root) / auth.XBL_XODUS_HOME.name


def share_device(target):
    """Have a first sign-in in ``target`` use the device this PC already is.

    A device is the PC, not the account: Windows registers one for everybody
    who signs in to it. xodus-cli registers one wherever it finds none, so
    the same PC was one device for the download, another for Xbox Live when
    that was signed in to second, and new ones in each profile, whose
    downloads each took one more of the ten an account may hold (#553). What
    is written is what `xodus-cli logout` leaves: the device and no account,
    which a sign-in goes on from.

    Best effort: with nothing to copy, the sign-in registers one as before.
    """
    keyring = Path(target) / ".xodus-keyring.ron"
    _adopt_legacy_keyring()
    if keyring.exists():
        return False
    try:
        for other in _xodus_homes():
            try:
                blob = (other / ".xodus-keyring.ron").read_bytes()
            except OSError:
                continue
            device = _DEVICE_CREDENTIAL.search(blob)
            if device:
                _write_keyring(keyring, b"{\n    " + device.group() + b",\n}\n")
                info("This PC is already registered with the Microsoft "
                     "Store; the sign-in uses that registration.")
                return True
    except (OSError, BolError) as exc:
        warn(f"Could not reuse this PC's Microsoft Store registration "
             f"({exc}); the sign-in makes a new one.")
    return False


def _announce_device_registration(env):
    """Say why a password prompt is coming, before xodus-cli raises it.

    A game launcher asking for root out of nowhere is rightly alarming, and
    nothing on screen said what wanted it or why (#297).
    """
    if device_registered():
        return
    if not shutil.which("pkexec", path=env.get("PATH")):
        return
    info(DEVICE_REGISTRATION_NOTICE)


# The one command the launcher cannot see inside: xodus-cli opens Microsoft's
# own sign-in page in a webview, and when that page stops making progress --
# the "Please wait" screen of issue #214 -- it prints nothing and never
# exits. Run through subprocess.run(capture_output=True) that is a launcher
# hung for ever on a window it cannot close, holding output nobody will read
# because it only arrives when the process ends. So the process is kept: it
# can be closed from the launcher, and what it printed is written out either
# way.
# "attempt" is the sign-in still before its window: the downloads it needs
# first. Each sign-in has its own, so a stop meant for one cannot be undone
# by the next one starting (#481).
_LOGIN = {"proc": None, "cancelled": False, "attempt": None}
_LOGIN_LOCK = threading.Lock()
LOGIN_LOG = LOGS / "store-login.log"

# What xodus-cli prints when the sign-in window is closed before it got a
# token -- exit code 0 and all. It is the ordinary "changed my mind", and it
# deserves the sentence for that rather than the one for a failure.
_LOGIN_ABANDONED = re.compile(r"didn'?t log in", re.I)


def login_running():
    """Whether a sign-in this launcher started is still on: its window up,
    or the downloads ahead of the window still running (#481)."""
    with _LOGIN_LOCK:
        proc = _LOGIN["proc"]
        attempt = _LOGIN["attempt"]
    if proc is not None:
        return proc.poll() is None
    return attempt is not None and not attempt["cancelled"]


def cancel_login(timeout=5):
    """Close a sign-in that is not going to finish; True if one was open.

    The window is not one process: WebKitGTK runs its network and its web
    content in children of xodus-cli, and signalling only the parent leaves
    those behind still holding the window. login() therefore starts it in a
    session of its own, which is what makes the whole group addressable here.
    """
    with _LOGIN_LOCK:
        proc = _LOGIN["proc"]
        attempt = _LOGIN["attempt"]
        if proc is None and attempt is not None \
                and not attempt["cancelled"]:
            # Still before its window. The download it is on stops at its
            # next step, and no window opens after it: the window used to
            # open a minute later all the same (#481).
            attempt["cancelled"] = True
            return True
        if proc is None or proc.poll() is not None:
            return False
        _LOGIN["cancelled"] = True
    _end_process_group(proc, timeout)
    return True


def _end_process_group(proc, timeout):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(os.getpgid(proc.pid), sig)
        except OSError:
            # Already gone, or never had a session of its own to signal.
            try:
                proc.kill()
            except OSError:
                pass
            return
        try:
            proc.wait(timeout)
            return
        except subprocess.TimeoutExpired:
            continue


# xodus-cli's note (patch 0008) on a host call of Microsoft's page that its
# window does not answer: the page believes it runs in Windows' own sign-in
# host, CloudExperienceHost. It says why a window that never finishes is
# stuck. On a sign-in that went on to finish it is noise, and in a report it
# read as the reason sign-in broke: "waiting for a host that does not appear
# to exist" (#506).
_HOST_CALL_UNANSWERED = re.compile(
    r"^Sign-in page is waiting on (\S+), which this host does not answer\s*$")


def finished_sign_in_lines(lines):
    """``lines`` of a sign-in that finished, its unanswered host calls said
    as the harmless notes they were."""
    said = []
    for line in lines:
        found = _HOST_CALL_UNANSWERED.match(_ANSI.sub("", line).strip())
        said.append(
            f"Sign-in page called {found.group(1)}, which this sign-in window "
            "does not provide (harmless: the sign-in finished)"
            if found else line)
    return said


def _record_login_output(lines, outcome):
    """Keep what the sign-in printed, for the bug report that follows it.

    capture_output() held every line until the process exited, and a sign-in
    stuck on Microsoft's page never does -- so the one thing that could say
    which step stalled was discarded exactly when it was wanted (#214). An
    empty log is an answer too: it means the window went up and Microsoft's
    page never got far enough for xodus-cli to have anything to say.
    """
    try:
        LOGIN_LOG.parent.mkdir(parents=True, exist_ok=True)
        LOGIN_LOG.write_text(
            f"{time.strftime('%Y-%m-%d %H:%M:%S')} store sign-in: {outcome}\n"
            + ("\n".join(lines) + "\n" if lines else
               "(the sign-in printed nothing)\n"),
            encoding="utf-8")
    except OSError:
        pass


# download()'s label for xodus-cli, by which PLAY's bar tells it from the
# game's own download (#481).
CLI_LABEL = "Xodus downloader"


class SignInDownloadStatus:
    """The line a sign-in shows while the downloads ahead of its window run.

    xodus-cli, and the WebKitGTK runtime where the system has none, are
    downloaded the first time a sign-in runs. That happened behind one
    unchanging "Starting sign-in…" for as long as it took -- minutes on a
    slow or blocked network, with nothing to say whether anything moved
    (#481). ``emit`` is handed the line to show, at most four times a second.
    """

    def __init__(self, emit):
        self._emit = emit
        self._last = None

    def progress(self, got, total, label=None):
        now = time.monotonic()
        if self._last is not None and now - self._last < 0.25 \
                and not (total and got >= total):
            return
        self._last = now
        from .i18n import tr
        done = f"{got / 1e6:.1f}"
        if total:
            text = tr("Downloading what the sign-in needs… {done} of "
                      "{size} MB", done=done, size=f"{total / 1e6:.1f}")
        else:
            text = tr("Downloading what the sign-in needs… {done} MB",
                      done=done)
        self._emit(text)

    def retry(self, host, attempt, attempts):
        from .i18n import tr
        self._emit(tr("Could not reach {host}. Trying again ({attempt} of "
                      "{attempts})…", host=host, attempt=attempt,
                      attempts=attempts))

    def connect(self, host):
        # Said as the download starts: on a network that answers nothing,
        # its first byte, or its first failure, is a minute away.
        from .i18n import tr
        self._emit(tr("Connecting to {host}…", host=host))


def sign_in_never_opened(exc, record):
    """Say why a sign-in failed before its window opened, and keep it.

    ``record`` is the sign-in's own log writer (_record_login_output, or
    the Xbox Live one), called as ``record(lines, outcome)``. The error box
    was the only place that said it: the activity log showed nothing of
    the attempt and the sign-in's log was never written, so a report sent
    once the box was closed carried no trace of a sign-in at all (#481).
    """
    message = str(exc).strip() or type(exc).__name__
    if not getattr(exc, "reported", False):
        err(f"The Microsoft sign-in window did not open: {message}")
        try:
            exc.reported = True
        except AttributeError:
            pass
    record([message], "the window did not open")


# What xodus-cli's sign-in window prints once a page has loaded in it: the
# window is on screen from then on.
SIGN_IN_PAGE_LOADED = re.compile(r"^Sign-in page loaded:")

# What xodus-cli prints when Microsoft took the password and then answered
# the token exchange with a refusal that names no next page. It goes on to
# print "Didn't log in" and to exit 0, like a window closed by hand.
_LOGIN_REFUSED = re.compile(
    r"token exchange returned a fault without inline auth", re.I)

# A page of Microsoft's account site (account.live.com) that sent the
# sign-in back to its first page (#459): the account has something to
# settle there -- a security check, a recovery step, an agreement -- that a
# hosted sign-in window is not allowed to show, so the page cancels itself
# and every new try ends the same way.
_ACCOUNT_SITE_PAGE = re.compile(
    r"^Sign-in page loaded: https://account\.live\.com/", re.I)
_FIRST_SIGN_IN_PAGE = re.compile(
    r"^Sign-in page loaded: https://login\.live\.com/ppsecure/"
    r"InlineLogin\.srf", re.I)

ACCOUNT_SITE_MESSAGE = (
    "Microsoft stopped this sign-in on a page of its account site "
    "(account.live.com) and sent it back to the start. That page asks "
    "something of the account itself, such as a security check or a "
    "recovery step, which a sign-in window inside an application is not "
    "allowed to show, so signing in here again ends the same way.\n\n"
    "Sign in once at https://account.microsoft.com in your web browser with "
    "the same account and do what it asks there, then click Sign in here "
    "again.")

LOGIN_REFUSED_MESSAGE = (
    "Microsoft accepted the password but did not let this sign-in finish, "
    "and named no further step. Sign in once at "
    "https://account.microsoft.com in your web browser to see whether the "
    "account has something to settle, then click Sign in here again.")


class SignInBounced:
    """Watches the pages a sign-in loads for the account-site bounce."""

    def __init__(self):
        self.seen_account_site = False
        self.bounced = False

    def feed(self, line):
        """Whether ``line`` completes the bounce: an account.live.com page,
        then the sign-in's first page again."""
        line = _ANSI.sub("", line).strip()
        if _ACCOUNT_SITE_PAGE.search(line):
            self.seen_account_site = True
        elif self.seen_account_site and _FIRST_SIGN_IN_PAGE.search(line):
            self.bounced = True
        return self.bounced


def sign_in_ended_without_account(output):
    """Why a sign-in that exited without an account did, as a message, or
    None when its output does not say. xodus-cli exits 0 either way, so the
    exit code cannot tell."""
    if _LOGIN_REFUSED.search(output or ""):
        return LOGIN_REFUSED_MESSAGE
    return None


# Said once for every rule of the computer's font files that is newer than the
# sign-in window's own fontconfig, by each of its processes: dozens of them,
# which pushed what the window did out of the lines its log keeps (#603).
_FONT_RULE_UNKNOWN = re.compile(r"Fontconfig warning: ")


def sign_in_lines(printed):
    """The lines of a sign-in worth keeping, each as soon as it is printed."""
    for raw in printed:
        line = _ANSI.sub("", raw).rstrip()
        if line and not _FONT_RULE_UNKNOWN.match(line):
            yield line


def sign_in_log(tail, env, watch):
    """What a sign-in's log keeps of its window: how it was told to draw, what
    it printed, and whether it was blank in the end."""
    return [f"Sign-in window: {webview.drawing(env)}",
            *(tail or ["(the sign-in printed nothing)"]), *watch.said()]


def watch_window(proc, env):
    """Look after a sign-in window that shows nothing of its page (#585)."""
    return webview.WindowWatch(
        proc.pid, env, lambda: _end_process_group(proc, 5)).start()


def read_sign_in(proc, on_page, bounce=None, watch=None):
    """Everything a sign-in process prints, calling ``on_page`` once, when
    its window has loaded its first page (#413).

    With ``bounce`` (a SignInBounced), a sign-in that Microsoft's account
    site sends back to its first page is closed there: it would only loop.
    ``watch`` (watch_window) is told of the pages that load.
    """
    lines, told = [], False
    for raw in proc.stdout:
        lines.append(raw)
        if SIGN_IN_PAGE_LOADED.search(_ANSI.sub("", raw)):
            if watch is not None:
                watch.page_loaded()
            try:
                if on_page and not told:
                    on_page()
            except Exception:  # noqa: BLE001 - only a courtesy to the caller
                pass
            told = True
        if bounce is not None and bounce.feed(raw):
            _end_process_group(proc, 5)
            break
    proc.wait()
    return "".join(lines)


def login(on_line=None, on_page=None, on_status=None):
    """Run the interactive Xodus sign-in.

    This is a *separate* account link from bol.auth's device-code flow, which
    stays as-is for the in-game sign-in: Xodus needs a device-bound legacy RPS
    token to talk to the licensing service, which a device-code OAuth token
    cannot stand in for. Opens Xodus's own webview window, so it needs a
    display and libwebkit2gtk-4.1 -- from the host, or from the runtime
    bol.webview installs where the host has none.

    ``on_line`` is called with each line the sign-in prints, for a caller that
    wants to show them; every line is written to LOGIN_LOG regardless.
    ``on_page`` is called once, when the window has loaded its first page.
    ``on_status`` is handed, in the player's words, what the downloads the
    sign-in needs before its window are doing (SignInDownloadStatus), and
    "" once they are over and the window is starting.
    """
    attempt = {"cancelled": False}
    with _LOGIN_LOCK:
        # Checked and taken at once: two sign-ins started together must not
        # both find the way clear.
        proc, other = _LOGIN["proc"], _LOGIN["attempt"]
        busy = (proc.poll() is None if proc is not None else
                other is not None and not other["cancelled"])
        if not busy:
            _LOGIN["attempt"] = attempt
            _LOGIN["cancelled"] = False
    if busy:
        raise XodusError(
            "A Microsoft sign-in window is already open. Finish it, or "
            "cancel it, before starting another.")
    try:
        return _login(attempt, on_line, on_page, on_status)
    finally:
        with _LOGIN_LOCK:
            if _LOGIN["attempt"] is attempt:
                _LOGIN["attempt"] = None


def _prepare_login_window():
    """xodus-cli, and the environment its sign-in window runs in."""
    binary = ensure_cli()
    proxy.leave_dead_guess()
    # A sign-in stopped by now must not wipe the state of the next one.
    stop_if_cancelled()
    reset_webview_state()
    share_device(XODUS_HOME)
    return binary, _env(binary)


def _login(attempt, on_line, on_page, on_status):
    status = SignInDownloadStatus(on_status) if on_status else None
    try:
        # cancel_login() is heard from here on: the downloads stop at their
        # next step, and the window never opens.
        with download_hooks(
                cancelled=lambda: attempt["cancelled"],
                on_progress=status.progress if status else None,
                on_retry=status.retry if status else None,
                on_connect=status.connect if status else None):
            binary, env = run_until_cancelled(_prepare_login_window)
    except Cancelled as exc:
        _record_login_output([], "cancelled before its window opened")
        raise LoginCancelled(LOGIN_CANCELLED_MESSAGE) from exc
    except Exception as exc:
        sign_in_never_opened(exc, _record_login_output)
        raise
    if attempt["cancelled"]:
        _record_login_output([], "cancelled before its window opened")
        raise LoginCancelled(LOGIN_CANCELLED_MESSAGE)
    info("Sign in to the Microsoft account that owns Minecraft …")
    _announce_device_registration(env)
    while not _login_window(attempt, binary, env, on_line, on_page,
                            on_status):
        # Its window showed nothing, and was closed to be opened again.
        reset_webview_state()
    return True


def _login_window(attempt, binary, env, on_line, on_page, on_status):
    """One window of _login(): True once the account is linked, False when it
    showed nothing of its page and ``env`` now asks for the other renderer."""
    try:
        proc = subprocess.Popen(
            [str(binary), "login"], env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, errors="replace",
            # Its own session, so cancel_login() can take the webview's
            # children with it.
            start_new_session=True,
            # The sign-in is what creates the keyring, and Xodus writes it
            # with a plain fs::write: 0644 under the usual umask, with the
            # device credentials and the account's Passport session in it
            # (#379). Only here, not on `xodus-cli run`: the game would
            # inherit the umask and write every file of its own 0600.
            umask=0o077)
    except OSError as exc:
        failure = XodusError(f"Could not start the Microsoft sign-in: {exc}")
        sign_in_never_opened(failure, _record_login_output)
        raise failure from exc
    with _LOGIN_LOCK:
        _LOGIN["proc"] = proc
        # A stop asked for after the check above, while the window started.
        late = attempt["cancelled"]
        if late:
            _LOGIN["cancelled"] = True
    if late:
        _end_process_group(proc, 5)
    elif on_status:
        on_status("")
    tail = []
    blank = None
    bounce = SignInBounced()
    watch = watch_window(proc, env)
    try:
        for line in sign_in_lines(proc.stdout):
            tail.append(line)
            del tail[:-40]
            if bounce.feed(line):
                warn("Microsoft's account site sent the sign-in back to its "
                     "first page; closed the window instead of letting it "
                     "loop.")
                _end_process_group(proc, 5)
                break
            if on_line:
                on_line(line)
            if SIGN_IN_PAGE_LOADED.search(line):
                watch.page_loaded()
                page, on_page = on_page, None
                try:
                    if page:
                        page()
                except Exception:  # noqa: BLE001 - only a courtesy
                    pass
            drew_nothing = webview.EGL_ABORT.search(line)
            if drew_nothing:
                # The page process is gone and the window will stay blank
                # until someone closes it; nothing comes after this.
                blank = (f"the {drew_nothing.group(1) or 'default'} EGL "
                         f"display did not open ({drew_nothing.group(2)})")
                _end_process_group(proc, 5)
                break
        code = proc.wait()
    except BaseException:
        # Ctrl-C at a terminal, most of all. The sign-in runs in a session of
        # its own so that cancel_login() can reach the webview's children,
        # and that is exactly what keeps it from receiving the interrupt with
        # us -- so it has to be closed here, or the window outlives the
        # command that opened it with nothing left to close it.
        _end_process_group(proc, 5)
        raise
    finally:
        watch.stop()
        try:
            proc.stdout.close()
        except OSError:
            pass
        with _LOGIN_LOCK:
            if _LOGIN["proc"] is proc:
                _LOGIN["proc"] = None
            cancelled = _LOGIN["cancelled"]
    output = "\n".join(tail)
    said = sign_in_log(tail, env, watch)
    if cancelled:
        _record_login_output(said, "cancelled from the launcher")
        raise LoginCancelled(LOGIN_CANCELLED_MESSAGE)
    if watch.blank:
        return False
    if blank:
        _record_login_output(said, f"blank window: {blank}")
        raise XodusError(webview.egl_message(blank))
    if bounce.bounced:
        _record_login_output(said, "sent back to the start by account.live.com")
        raise fixable(XodusError(ACCOUNT_SITE_MESSAGE))
    if code == 0 and signed_in():
        _record_login_output(finished_sign_in_lines(said), "linked")
        ok("Microsoft account linked for the Minecraft download.")
        _SESSION["refused"] = False
        _link_xbox_live_from_store()
        return True
    _record_login_output(said, f"not linked (exit {code})")
    refused = sign_in_ended_without_account(output)
    if refused:
        raise fixable(XodusError(refused))
    if _LOGIN_ABANDONED.search(output):
        raise XodusError(
            "The Microsoft sign-in window was closed before the account was "
            "linked. Open it again and finish signing in with the account "
            "that owns Minecraft.")
    raise XodusError(
        _format_login_failure(
            "Microsoft sign-in for the Minecraft download did not complete",
            output, tail, log_path=LOGIN_LOG)
    )


def _link_xbox_live_from_store():
    """Link Xbox Live to the account just signed in for the download.

    The first sign-in links both, so a new player signs in once (#386);
    an Xbox Live account already linked is left alone. Best effort: the
    download is what this sign-in was for, and it is done.
    """
    from . import auth
    try:
        if auth.msa_signed_in():
            return False
        if not auth._copy_xodus_keyring(XODUS_HOME, auth.XBL_XODUS_HOME):
            return False
        epoch = auth._account_cache_epoch(auth.DATA / "winegdk-preauth")
        tickets, error = auth._xodus_xbl_tickets()
        if error or not tickets:
            warn(f"Xbox Live was not linked to this account ({error}); "
                 "use 'Sign in' to link it.")
            return False
        return auth.msa_save_for_account_epoch({
            "refresh_token": auth.XODUS_XBL_TOKEN,
            "access_token": tickets["user_token"],
            "device_rps": tickets["device_rps"],
            "obtained": int(time.time()),
        }, epoch)
    except Exception as exc:  # noqa: BLE001 - the download sign-in is done
        warn(f"Xbox Live was not linked to this account ({exc}); use "
             "'Sign in' to link it.")
        return False


def logout(device=False):
    _SESSION["refused"] = False
    binary = ensure_cli()
    cmd = [str(binary), "logout"] + (["--device"] if device else [])
    subprocess.run(cmd, env=_env(binary), capture_output=True, text=True)
    # The tokens are gone; the sign-in page's own memory of the account is
    # not, and it is what makes the next sign-in open on a session that no
    # longer exists here. Unlinking has to mean both.
    reset_webview_state()
    # xodus-cli only knows about the keyring it was pointed at. The one
    # _adopt_legacy_keyring() copied from is still lying in the user's home
    # with live tokens in it, and "unlink this account" has to mean that one
    # too.
    if XODUS_KEYRING.exists():
        try:
            LEGACY_XODUS_KEYRING.unlink(missing_ok=True)
        except OSError:
            pass


def _loader_failure(text):
    """The message to show when xodus-cli died in the dynamic loader.

    _env() installs the bundled WebKitGTK before that can happen, so reaching
    here means the library it found was unusable -- report the missing library
    rather than "No such file or directory", which is what the loader says and
    what issue #184 is about. A C library older than the binary is not a
    missing library, and no WebKitGTK package fixes it (#264).
    """
    too_old = webview.glibc_too_old_message(text)
    if too_old:
        return too_old
    match = _LOADER_ERROR.search(text or "")
    if not match:
        return None
    return webview.missing_message(
        "The Minecraft downloader could not start: it needs "
        f"{match.group(1)}, which this system does not have.")


def _xdg_dirs(base=None):
    """The XDG directories xodus-cli is given, inside its own home.

    $HOME alone does not decide where the sign-in window's state lands: glib
    reads XDG_DATA_HOME and XDG_CACHE_HOME first and only falls back to $HOME
    when they are unset, so on a desktop session that sets either -- and
    plenty do -- WebKitGTK put the login page's cache and localStorage in the
    user's real ~/.local/share/xodus-cli. That is the directory issue #198
    moved Xodus out of, and it is the state reset_webview_state() has to be
    able to find. Pinned here, both are true wherever the launcher runs.
    """
    base = Path(base if base is not None else home())
    return {
        "XDG_DATA_HOME": base / ".local" / "share",
        "XDG_CACHE_HOME": base / ".cache",
        "XDG_STATE_HOME": base / ".local" / "state",
    }


def webview_state_dirs(base=None):
    """Where the sign-in window keeps its cache and its page storage.

    WebKitGTK names them after the program, which is why they are xodus-cli's
    and not the launcher's.
    """
    return [parent / "xodus-cli" for parent in _xdg_dirs(base).values()]


def reset_webview_state(base=None):
    """Throw away what the sign-in page left behind last time.

    None of it is the account -- the tokens are in the keyring, and this is
    the login page's own cache and localStorage. What it can be is a sign-in
    abandoned half-way, which the next one resumes into: Microsoft's page
    picks its state back up, decides it is mid-flow, and shows a screen that
    loads for ever with nothing on it to click (#214). Starting each sign-in
    from nothing costs one page load and takes that failure off the table.
    """
    cleared = False
    for path in webview_state_dirs(base):
        try:
            shutil.rmtree(path)
        except FileNotFoundError:
            continue
        except OSError as exc:
            warn(f"Could not clear the sign-in window's saved state in "
                 f"{path} ({exc}).")
        else:
            cleared = True
    return cleared


def _env(binary=None, base=None):
    """The environment xodus-cli runs in.

    xodus-cli cannot start at all without WebKitGTK -- the login webview is
    linked into every subcommand -- so hosts that ship none get the bundled
    runtime added here rather than at the sign-in alone.

    ``base`` is the Xodus home to run it in, home() unless given: the Xbox
    Live sign-in keeps a keyring of its own (bol.auth), and needs everything
    else here just the same.
    """
    env = os.environ.copy()
    # xodus-cli always turns on reqwest's connection_verbose, so at trace
    # level it logs request bodies after TLS decryption -- the RST2.srf token
    # exchanges included -- and its output goes to logs/store-*.log, which
    # people attach to issues (#379). A XODUS_LOG left in the user's shell
    # is not a request for that; BOL_XODUS_LOG is, and stops at debug.
    env.pop("XODUS_LOG", None)
    level = _xodus_log_level(env.get("BOL_XODUS_LOG"))
    if level:
        env["XODUS_LOG"] = level
    # Xodus writes its file keyring under $HOME, so $HOME is what decides
    # whether the sign-in outlives the window it was made in: see home().
    if base is None:
        base = home()
        _protect_keyring()
    else:
        base = Path(base)
        _protect_keyring(base / ".xodus-keyring.ron")
    env["HOME"] = str(base)
    for name, path in _xdg_dirs(base).items():
        env[name] = str(path)
    proxy.apply_to_env(env)
    webview.apply(binary if binary is not None else XODUS_BIN, env)
    return env


def _xodus_log_level(value):
    """``value`` (an EnvFilter directive list) with trace lowered to debug.

    The reqwest records that carry decrypted request bodies are only emitted
    at trace, so every directive is capped one level below it -- a bare
    ``trace`` as well as ``reqwest=trace``. Returns None for an empty value.
    """
    value = (value or "").strip()
    if not value:
        return None
    return re.sub(r"\btrace\b", "debug", value, flags=re.IGNORECASE)


def _protect_keyring(keyring=None):
    """Make the keyring 0600 if it is readable by anyone else.

    Xodus writes it with a plain fs::write, so a keyring made by a launcher
    older than #379 -- or by a command other than the sign-in, which is the
    only one started under a 0077 umask -- is 0644. fs::write keeps the mode
    of a file it overwrites, so tightening it once holds for later rewrites.
    The file is not created when missing: Xodus fails to parse an empty one.
    """
    keyring = XODUS_KEYRING if keyring is None else Path(keyring)
    try:
        mode = keyring.stat().st_mode
    except OSError:
        return
    if mode & 0o077:
        try:
            os.chmod(keyring, 0o600)
        except OSError as exc:
            if not _WARNED.get("keyring-mode"):
                _WARNED["keyring-mode"] = True
                warn(f"Could not make {keyring} private ({exc}).")


# ---------------------------------------------------------------- install

# What xodus-cli names the package it keeps beside the game once a download
# completed. It is not a leftover: the segments a GDK title flags
# KEEP_ENCRYPTED_ON_DISK -- the game executable -- are only ever stored in
# here, so it is read again at every launch as well as by the next delta.
PACKAGE_CACHE = ".xodus-streaming.msixvc"
_PACKAGE_CACHE_TMP = ".xodus-streaming-tmp*.msixvc"
_DOWNLOAD_STAGE = ".xodus-download.msixvc"
_STREAMING_PARALLEL = 32
_LOCAL_EXTRACT_PARALLEL = 16
_UUID_SEGMENT = re.compile(
    r"/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/", re.I)


def _bytes(value, unit):
    try:
        return int(float(value) * _UNITS.get(unit, 1))
    except (TypeError, ValueError):
        return 0


BEDROCK_EXE = "Minecraft.Windows.exe"
_MANIFESTS = ("appxmanifest.xml", "AppxManifest.xml")
_GAME_CONFIGS = ("MicrosoftGame.config", "microsoftgame.config")
# <Executable Name="Minecraft.Windows.exe" Id="Game" .../> in MicrosoftGame
# .config, the file every GDK package carries and the one the Gaming Services
# read to start a title. Attribute order is not fixed.
_EXECUTABLE = re.compile(r"<Executable\b[^>]*?\bName\s*=\s*\"([^\"]+)\"",
                         re.I | re.S)
_APPX_EXECUTABLE = re.compile(
    r"<Application\b[^>]*?\bExecutable\s*=\s*\"([^\"]+)\"", re.I | re.S)


def declared_executable(folder):
    """The executable a package says it starts, relative to ``folder``.

    MicrosoftGame.config first, which is what a GDK title is started from,
    then the Appx manifest's <Application Executable=...>. Returned with
    forward slashes, or None when neither file names one. A Bedrock build
    always says Minecraft.Windows.exe; the point of reading it is the titles
    whose executable nothing else here can know in advance.
    """
    folder = Path(folder)
    for names, pattern in ((_GAME_CONFIGS, _EXECUTABLE),
                           (_MANIFESTS, _APPX_EXECUTABLE)):
        for name in names:
            try:
                text = (folder / name).read_text(encoding="utf-8",
                                                 errors="ignore")
            except OSError:
                continue
            match = pattern.search(text)
            if match:
                relative = match.group(1).strip().replace("\\", "/")
                relative = relative.lstrip("/")
                if relative and ".." not in relative.split("/"):
                    return relative
    return None


def _manifest_folders(dest):
    # Most packages put the manifest at the top, above the entire content tree.
    if any((dest / name).is_file() for name in _MANIFESTS):
        yield dest
    nested = (path.parent for name in _MANIFESTS for path in dest.rglob(name)
              if path.parent != dest)
    yield from sorted(nested, key=lambda folder: len(folder.parts))


def game_root(dest, exe=BEDROCK_EXE):
    """Folder of a complete build under ``dest``, else None.

    This is the shape ``xodus-cli streaming`` leaves behind, so it lives here
    rather than in the caller: a bare exe with no manifest beside it is a
    truncated install, not a build.

    ``exe`` is the executable that marks a build -- Minecraft.Windows.exe for
    Bedrock. None means the one the package declares (declared_executable),
    for a title whose executable is only known from its own files: then the
    folder holding the manifest is the build, provided what it declares is
    really there.
    """
    dest = Path(dest)
    if not dest.exists():
        return None
    if exe is None:
        for folder in _manifest_folders(dest):
            declared = declared_executable(folder)
            if declared and (folder / declared).is_file():
                return folder
        return None
    for found in dest.rglob(exe):
        if any((found.parent / m).exists() for m in _MANIFESTS):
            return found.parent
    return None


def game_executable(game_dir, exe=BEDROCK_EXE):
    """The executable to start in a build folder (``exe`` as for game_root)."""
    game_dir = Path(game_dir)
    if exe is None:
        declared = declared_executable(game_dir)
        return game_dir / declared if declared else None
    return game_dir / exe


def has_package_cache(directory):
    """Whether the package a build is decrypted from sits in ``directory``.

    ``xodus-cli run`` reads the cache and the ciphertext segments out of the
    single directory it is handed, so "beside the game" is literal: the
    launcher cannot point it at a copy kept anywhere else.
    """
    try:
        return (Path(directory) / PACKAGE_CACHE).is_file()
    except OSError:
        return False


def lost_package_cache(game_dir, exe=BEDROCK_EXE):
    """Whether ``game_dir`` holds a build it can no longer decrypt.

    A Store build keeps its executable as ciphertext and the package beside it
    is the only thing that can turn it back into a program, at every launch --
    so a directory that lost that file looks like a complete install and is
    not one. Until issue #216 nothing acted on that: the folder still had an
    exe and a manifest, so it counted as installed, the download was skipped
    as unnecessary and the launch died on the missing package every time. The
    only way out was to delete the build by hand.

    A build from before the move to the Store carries a plaintext executable
    and needs no package at all, so it is never reported here.
    """
    game_dir = Path(game_dir)
    exe = game_executable(game_dir, exe)
    if exe is None or not exe.is_file() or not exe_is_encrypted(exe):
        return False
    return not has_package_cache(game_dir)


def _drop_cache(dest, exe=BEDROCK_EXE):
    """Delete the package cache xodus-cli left behind in ``dest``.

    xodus-cli caches the encrypted package beside the game -- as
    ".xodus-streaming-tmp.msixvc" while a download runs, renamed to
    ".xodus-streaming.msixvc" once one completed -- and re-opens it on the next
    run. A short one is therefore permanent: every retry seeks into it, reads
    past its end and panics ("cache ended before cached_len"), or concludes the
    delta is empty and installs nothing. Deleting it is what makes a retry an
    actual retry rather than three replays of the same failure.

    The completed cache is not spare data -- ``xodus-cli run`` decrypts the
    keep_encrypted segments out of it at every launch -- so it only goes when
    ``dest`` holds no playable build for it to belong to.
    """
    dest = Path(dest)
    stale = list(dest.glob(_PACKAGE_CACHE_TMP))
    if game_root(dest, exe) is None:
        stale += list(dest.glob(PACKAGE_CACHE))
    for path in stale:
        try:
            path.unlink()
        except OSError:
            pass


_LICENSE_UNREADABLE_MESSAGE = (
    "Microsoft answered with a Minecraft licence this downloader cannot "
    "read, and the download cannot go on without the content key that "
    "licence carries. It is not the account: the licence exists, and the "
    "same request has been answered with an ordinary licence minutes later. "
    "Leave it a few minutes and start the download again.")

_DEVICE_LIMIT_MESSAGE = (
    "Microsoft will not license Minecraft to this machine: the account has "
    "reached its limit of ten Microsoft Store download devices. They have a "
    "list of their own, apart from the devices your account shows first: "
    "remove the ones you no longer use at "
    "https://account.microsoft.com/devices/content, then try again.")


DOWNLOAD_LOG = LOGS / "store-download.log"


def _open_download_log(dest):
    """Start a fresh record of what the downloader prints, or None.

    _run_streaming keeps the last forty lines in memory for the error
    message, which is enough to classify a failure and not enough to
    understand one: issue #242 arrived as "installed no game and printed no
    reason for it" three times over, with nothing left anywhere to say what
    the downloader had actually been doing. This is that missing file, in the
    same place and shape as the sign-in's (LOGIN_LOG). It holds one install --
    every attempt of it -- and is rewritten by the next.
    """
    try:
        DOWNLOAD_LOG.parent.mkdir(parents=True, exist_ok=True)
        handle = open(DOWNLOAD_LOG, "w", encoding="utf-8")
        handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} store download "
                     f"into {dest}\n")
        handle.flush()
    except OSError:
        return None
    return handle


def _record_to(handle):
    """A line sink for _run_streaming, or None when there is nowhere to put it."""
    if handle is None:
        return None

    def record(line):
        _note(handle, line)
    return record


def _note(handle, text):
    """Put one line in the download log, if there is one to put it in."""
    if handle is None:
        return
    try:
        handle.write(text + "\n")
        handle.flush()
    except OSError:
        pass


def _human(size):
    """A size a sentence can carry."""
    value = float(size)
    for unit in ("B", "KiB", "MiB"):
        if value < 1024:
            return f"{value:.0f} {unit}"
        value /= 1024
    return f"{value:.1f} GiB"


def _free_space(path):
    """Bytes free where ``path`` lives, or None when that cannot be read."""
    try:
        return shutil.disk_usage(str(path)).free
    except OSError:
        return None


def _package_size(sources):
    """What the CDN says the package weighs, or 0 when it will not say.

    One HEAD against the same URL xodus-cli is about to stream from, so the
    answer describes the exact build being installed rather than an average.
    Anything that goes wrong -- a mirror that refuses HEAD, no network yet, a
    product id rather than a URL -- returns 0 and the caller simply does not
    check, because a size we could not read is not a reason to refuse an
    install that might well fit.
    """
    for source in sources:
        url = str(source)
        if not url.lower().startswith(("http://", "https://")):
            continue
        try:
            request = urllib.request.Request(
                url, method="HEAD", headers={"User-Agent": APP})
            with urllib.request.urlopen(request, timeout=15) as response:
                length = int(response.headers.get("Content-Length") or 0)
        except (OSError, ValueError):
            continue
        if length > 0:
            return length
    return 0


# What a Bedrock download needs when the CDN would not say how big it is: no
# build has ever come close to being this small, so a destination with less
# than this left is out of room whatever the exact figure turns out to be.
_MIN_ROOM = 1 << 30


def _room_needed(package):
    """What a first install of a package that size takes in ``dest``.

    The build decrypted out of the package is about the size of the package
    itself, and the prefix xodus-cli caches beside it is not free either: for
    1.26.44.3 the CDN reports 2.32 GiB and what stays on disk is 2.32 GiB of
    game plus a 187 MiB cache. Measuring the package alone would wave through
    a disk that then fills up mid-download, which is the failure this check
    exists to prevent, so the figure carries the cache and a little slack.
    """
    if not package:
        return 0
    return package + max(package // 8, 256 << 20)


def _short_of_room(needed, free):
    """Whether ``free`` bytes cannot hold this download."""
    if free is None:
        return False
    return free < (needed or _MIN_ROOM)


def _no_room_message(dest, needed, free):
    """Say how much room the download wants and how much there is."""
    where = f"There is not enough room to download Minecraft into {dest}"
    if needed:
        return (
            f"{where}: it needs about {_human(needed)} free — the "
            f"package is streamed through a cache beside the game and the "
            f"build is decrypted out of it — and "
            + (f"only {_human(free)} is left. " if free is not None else
               "there is less than that. ")
            + "Free up some space, or install to another drive, and try "
              "again.")
    return (
        f"{where}"
        + (f": only {_human(free)} is left there. " if free is not None
           else ". ")
        + "Free up some space, or install to another drive, and try again.")


def _cache_short_clause(dest, needed, free):
    """Why a download died on its own cache, without the Rust wording."""
    short = (f"the package cache in {dest} read back shorter than what had "
             "been written to it")
    if not _short_of_room(needed, free):
        # The downloader outran its own write rather than ran out of disk, so
        # say which of the two it was; the disk is the first thing anyone
        # suspects, and here it is the one thing that was fine.
        return short + (
            f" — the downloader read it back before the write landed, not for "
            f"want of room ({_human(free)} is free there)"
            if free is not None else
            " — the downloader read it back before the write landed")
    room = f"{_human(free)} free"
    if needed:
        room += f", and the download needs about {_human(needed)}"
    return f"{short}, which is what a disk with no room left does ({room})"


def _host_names(hosts):
    """``hosts`` as a sentence names them: "a, b or c"."""
    if len(hosts) > 1:
        return ", ".join(hosts[:-1]) + " or " + hosts[-1]
    return "".join(hosts) or "Microsoft's download server"


def _unresolved_clause(text, hosts):
    """The download server names that did not resolve, and why, briefly."""
    reason = _DNS_REASON.search(text)
    return (f"this computer could not look up {_host_names(hosts)}"
            + (f" ({reason.group(1).strip()})" if reason else ""))


def _no_route_clause(text, hosts):
    """The download servers this computer had no route to, briefly."""
    reason = _NO_ROUTE_REASON.search(text)
    return (f"this computer could not reach {_host_names(hosts)}"
            + (f" ({reason.group(1).strip()})" if reason else ""))


_NO_ROUTE_ADVICE = (
    "This computer had no route to the internet at that moment: the "
    "connection was down, a VPN dropped, or a firewall is in the way. "
    "Nothing is wrong with the account or the game. Once this computer is "
    "online again, click PLAY again.")


def _unresolved_advice(hosts):
    """Where to look once the download server's name did not resolve."""
    lead = ""
    if hosts:
        lead = ("Those are the Microsoft servers" if len(hosts) > 1
                else "That is the Microsoft server")
        lead += " Minecraft is downloaded from. "
    return (lead + "The lookup failed in this computer's DNS, not in the "
            "account or the game: check that the internet connection works, "
            "then look for something filtering xboxlive.com — a DNS ad "
            "blocker (Pi-hole, AdGuard Home, NextDNS), the router's parental "
            "controls or a VPN. Allowing *.xboxlive.com there, or using "
            "another DNS server, lets the download through.")


def _failing_host(text, source):
    """The download server a failure names, else the one it came from."""
    if _LICENCE_REFUSED.search(text):
        # Busy, as the only refusal that gets this far: the licence's
        # server, which every mirror asks for the same licence.
        return _LICENSING_HOST
    host = _DNS_HOST.search(text)
    return host.group(1) if host else urllib.parse.urlsplit(source).hostname


def _cut_clause(text, hosts):
    """How the connection to the download servers failed, briefly."""
    names = _host_names(hosts)
    return (download_failure_reason(text, names)
            or f"the connection to {names} was cut")


_CUT_ADVICE = (
    "Each of Microsoft's download servers was tried again after a pause, and "
    "the connection failed every time: it was too unsteady at that moment, "
    "or a firewall, VPN or proxy on the way cuts it. Nothing is wrong with "
    "the account or the game. Once the connection is steadier, click PLAY "
    "again; a cable rather than Wi-Fi helps.")


# What _run_streaming puts last when it stopped a silent download.
_STALLED = re.compile(r"Nothing reached the download for ")
_STALLED_ADVICE = (
    "Nothing came from any of Microsoft's download servers: the connection "
    "was down, or something on the way holds the download back, such as a "
    "VPN, a proxy, a firewall or the network's own filtering. Nothing is "
    "wrong with the account or the game. Click PLAY again once the "
    "connection is steadier, or from another network (a phone's hotspot).")


def _busy_status(text):
    """The HTTP status a busy download server answered with, or None."""
    match = _SERVER_STATUS.search(text or "")
    if not match:
        return None
    return int(next(group for group in match.groups() if group))


def _busy_clause(hosts, statuses):
    """The download servers that were too busy to serve, briefly."""
    names = (" and ".join([", ".join(hosts[:-1]), hosts[-1]])
             if len(hosts) > 1 else "".join(hosts)
             or "Microsoft's download server")
    codes = ", ".join(
        f"HTTP {code}" + (f" {_STATUS_NAMES[code]}" if code in _STATUS_NAMES
                          else "")
        for code in sorted(set(statuses)))
    verb = "answer" if len(hosts) > 1 else "answers"
    return ("Microsoft's download servers are busy right now ("
            f"{names} {verb} {codes or 'that it cannot serve the package'})")


def _turned_away_clause(hosts, statuses):
    """The download servers that would not serve the package, briefly."""
    names = (" and ".join([", ".join(hosts[:-1]), hosts[-1]])
             if len(hosts) > 1 else "".join(hosts))
    codes = ", ".join(f"HTTP {code} {_REFUSAL_NAMES[code]}"
                      for code in sorted(set(statuses)))
    who = (f"Microsoft's download server{'s' if len(hosts) > 1 else ''} "
           f"{names}" if names else "Microsoft's download server")
    return f"{who} would not serve the package ({codes})"


def _busy_advice(waited):
    """What to do once every mirror stayed busy for ``waited`` seconds."""
    again = (f"Every mirror was asked again over {_duration(int(waited))}, "
             "and they stayed busy. " if waited else "")
    return (again + "Nothing is wrong with the account, the connection or "
            "this computer: Microsoft's servers are overloaded or briefly "
            "down. Try again later.")


def _download_proxy(source):
    """The network proxy the download from ``source`` goes through.

    As host:port, never with the name and password its address may carry,
    and whether the launcher found it itself, which Settings ▸ Network turns
    off; (None, False) when the download goes straight to the server.
    """
    state = proxy.current_status()
    if state is None or not state.active:
        return None, False
    url = ((state.https if source.startswith("https:") else state.http)
           or state.all)
    if not url:
        return None, False
    where = urllib.parse.urlsplit(url if "//" in url else "//" + url).netloc
    return (where.rpartition("@")[2] or None,
            state.source in ("gnome", "kde", "probe"))


def _stalled_advice(source):
    """What to do once a download got nothing more from any server."""
    via, detected = _download_proxy(source)
    if not via:
        return _STALLED_ADVICE
    return (_STALLED_ADVICE + f" This session sends the download through the "
            f"network proxy {via}: that is the first thing to try without."
            + (" Settings ▸ Network turns it off." if detected else ""))


def _kept_clause(held, whole):
    """What a stopped download leaves for the next try, as a sentence.

    By what is missing once that is the smaller part: a package short of its
    last MiB was "1.9 GiB of 1.9 GiB", which reads as a finished one (#569).
    """
    missing = whole - held
    have = (f"All but {_human(missing)} of the {_human(whole)}"
            if missing < held else f"{_human(held)} of {_human(whole)}")
    return f"{have} is already here, and the next try goes on from there."


def _sinkhole(address):
    """Whether ``address`` is where a blocked name is sent: nowhere (0.0.0.0,
    ::) or this computer itself."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.is_unspecified or ip.is_loopback


def _refused_clause(text, hosts, via=None):
    """Who refused the connection to the download servers, briefly."""
    names = _host_names(hosts)
    if via:
        return f"the network proxy {via} refused the connection to {names}"
    at = _REFUSED_AT.search(text)
    if at and _sinkhole(at.group(1)):
        return f"{names} led to {at.group(1)}, where nothing answers"
    return f"the connection to {names} was refused"


def _refused_advice(text, via=None, detected=False):
    """What to do once every download server's connection was refused."""
    if via:
        return ("This session sends its connections through that proxy: "
                "check that it is running and lets *.xboxlive.com through, "
                "then click PLAY again."
                + (" Settings ▸ Network turns the proxy off." if detected
                   else "")
                + " Nothing is wrong with the account or the game.")
    at = _REFUSED_AT.search(text)
    if at and _sinkhole(at.group(1)):
        return (f"{at.group(1)} is not a Microsoft server: it is the answer a "
                "DNS blocker gives for a name it blocks (Pi-hole, AdGuard "
                "Home, NextDNS, the router's parental controls), or a line in "
                "/etc/hosts. Nothing is wrong with the account or the game. "
                "Allowing *.xboxlive.com there, or using another DNS server, "
                "lets the download through.")
    return ("Something between this computer and Microsoft refused it: a "
            "firewall or security software on this computer, or the "
            "network's own filtering (a school or work network, the router's "
            "parental controls). Nothing is wrong with the account or the "
            "game. Allow *.xboxlive.com there, then click PLAY again.")


# The games of their own (#429): owning Minecraft does not include them, and
# what counts as a Windows copy of Minecraft says nothing about theirs.
_OTHER_GAME_TITLES = frozenset(
    entry["name"] for entry in MC_PRODUCTS
    if entry.get("title") in ("dungeons", "dungeons2", "legends"))


def not_owned_reasons():
    """The copies of Minecraft that are not a Windows one, as bullet lines.

    A player who owns Minecraft on a console, a phone or as Java Edition
    read "not owned" as the launcher being wrong (#529): the dialogs that
    say it show these too, not only the log.
    """
    from .i18n import tr  # noqa: PLC0415

    return tr(
        "\u2022 A copy for Xbox, PlayStation, Switch, Android or iPhone does "
        "not include the Windows one.\n"
        "\u2022 Minecraft: Java Edition counts only when the account shows "
        "\"Minecraft: Java & Bedrock Edition for PC\" at "
        "https://www.minecraft.net/msaprofile.")


def not_owned_message(title=None):
    """What to do when Microsoft says the account owns no copy (#381, #382).

    "Buy or redeem it" alone sent people who do own Minecraft to "Report a
    problem": almost always the copy is on another Microsoft account, or is
    one for a console, a phone or Java that does not include Windows. The
    other account is signed in with the Download Minecraft row's "Use
    another account": that row has no sign-out to send players to (#529).
    """
    from .i18n import tr  # noqa: PLC0415

    other_game = title in _OTHER_GAME_TITLES
    if other_game:
        lines = [tr(
            "The Microsoft account you signed in with under Download "
            "Minecraft does not own {game} for Windows, so Microsoft will "
            "not let it be downloaded. Nothing is wrong with the launcher or "
            "your computer.", game=title)]
    else:
        # Also for "Minecraft for Windows", which said "for Windows" twice.
        lines = [tr(
            "The Microsoft account you signed in with under Download "
            "Minecraft does not own this edition of Minecraft for Windows, "
            "so Microsoft will not let it be downloaded. Nothing is wrong "
            "with the launcher or your computer.")]
    lines += ["", tr(
        "\u2022 Bought it with another Microsoft account? Open the account "
        "menu, click \"Use another account\" next to Download Minecraft, "
        "and sign in with that one.")]
    if not other_game:
        lines.append(not_owned_reasons())
    lines += ["", tr(
        "Otherwise buy or redeem it on that account, then click PLAY again.")]
    return "\n".join(lines)


def require_licence(content_id, title=None, timeout=120, log=None):
    """Raise unless the signed-in Store account owns ``content_id``.

    For a build that carries no licence of its own: the UWP packages of
    Minecraft for Windows are served by Windows Update to anyone, and
    wine-uwp answers "full licence" to whatever asks it (#387), so the only
    proof of a copy is the one the Store gives the account. That is the
    question ``xodus-cli license`` asks Microsoft's licensing service, as the
    Store does before it installs the game: it answers with the content keys
    of a copy the account owns, and with "not entitled to this content"
    otherwise. The keys are of no use here -- nothing is decrypted -- so they
    are written to a private folder that is deleted the moment the answer is
    read.
    """
    from .i18n import tr  # noqa: PLC0415

    binary = ensure_cli()
    if not signed_in():
        raise NotSignedIn(tr(
            "These builds of Minecraft are played with your own copy: sign in "
            "to Download Minecraft with the Microsoft account that owns "
            "Minecraft for Windows, so the launcher can check it."))
    game = title or "Minecraft"
    text = ""
    pauses = list(_LICENCE_PAUSES)
    network_retried = False
    attempt = 0
    while True:
        attempt += 1
        env = _env(binary)
        _announce_device_registration(env)
        with tempfile.TemporaryDirectory(prefix="bol-licence-") as folder:
            keys = Path(folder) / "keys"
            try:
                proc = subprocess.run(
                    [str(binary), "license", str(content_id), str(keys)],
                    env=env, capture_output=True, text=True, errors="replace",
                    timeout=timeout, cwd=folder)
            except subprocess.TimeoutExpired as exc:
                _note(log, f"-- licence check timed out (attempt {attempt})")
                raise XodusError(tr(
                    "Microsoft's licensing service did not answer, so the "
                    "launcher could not check that this account owns {title}. "
                    "Try again in a moment.", title=game)) from exc
            granted = proc.returncode == 0 and _holds_keys(keys)
        text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if granted and not _NOT_OWNED.search(text):
            return True
        _note(log, f"-- licence check exit {proc.returncode} (attempt {attempt})")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped:
                _note(log, f"   {stripped[:300]}")
        # A refusal that is not the service being busy ends here, said by
        # what it was rather than as "not owned".
        _raise_unretryable(text, title=title)
        refusal = _licence_refusal(text)
        if refusal is not None:
            # The service answered, busy: not the network's doing.
            if pauses:
                wait = pauses.pop(0)
                _note(log, f"-- {refusal[1]} from the licensing service; "
                           f"asking again in {wait}s")
                _licence_pause(wait)
                continue
            raise _licence_refused(refusal, title)
        if not network_retried and _NO_NETWORK.search(text):
            # A cold-start proxy/TLS hiccup on the first request is often
            # transient; re-evaluate _env() (including proxy state) once.
            network_retried = True
            continue
        break
    if _NO_NETWORK.search(text):
        raise XodusError(tr(
            "Microsoft's licensing service could not be reached, so the "
            "launcher could not check that this account owns {title}. "
            "Check the network connection and try again.", title=game))
    detail = _licence_failure_line(text) or "no answer"
    raise XodusError(tr(
        "Microsoft's licensing service did not confirm that this account "
        "owns {title} ({detail}).", title=game, detail=detail[:300]))


def _licence_refused(refusal, title=None):
    """The error for the licensing service turning the licence down.

    ``refusal`` is what _licence_refusal() read. None of these is an answer
    about the account -- that one is "not entitled", NotOwned -- so none of
    them may read like one (#514).
    """
    from .i18n import tr  # noqa: PLC0415

    status, detail, page = refusal
    game = title or "Minecraft"
    if status in _LICENCE_BUSY:
        # Nothing the player can change but the time: no report to file.
        return fixable(XodusError(tr(
            "Microsoft's licensing service is having trouble right now "
            "({detail}), so the launcher could not check that this account "
            "owns {title}. Nothing is wrong with the account or this "
            "computer: try again in a few minutes.",
            title=game, detail=detail)))
    if page:
        return XodusError(tr(
            "Microsoft's licensing service sent back an error page "
            "({detail}) instead of an answer, so the launcher could not "
            "check that this account owns {title}. This says nothing about "
            "the account. Try again in a few minutes, without a VPN or proxy "
            "if this computer uses one.", title=game, detail=detail))
    return XodusError(tr(
        "Microsoft's licensing service did not confirm that this account "
        "owns {title} ({detail}).", title=game, detail=detail))


def _licence_refusal(text):
    """Microsoft's licensing service turning the licence request down.

    ``(status, detail, page)``, or None when the request got no such answer.
    ``detail`` says it in one line -- "HTTP 502 Bad Gateway", "HTTP 401:
    InvalidMsaTicketFormat: ..." -- and ``page`` is whether the answer was
    an HTML error page rather than the service's own JSON: what a gateway, a
    proxy or a filter on the way sends.
    """
    match = _LICENCE_REFUSED.search(text or "")
    if not match:
        return None
    status = int(match.group(1))
    reason = match.group(2).strip()
    try:
        phrase = http.HTTPStatus(status).phrase
    except ValueError:
        phrase = ""
    named = f"HTTP {status} {phrase}" if phrase else f"HTTP {status}"
    page = bool(_HTML_PAGE.search(reason))
    if page:
        words = _html_heading(reason)
        # An error page is titled with its status: "502 Bad Gateway".
        if words.startswith(str(status)):
            words = words[len(str(status)):].strip()
        if not words or words.casefold() == phrase.casefold():
            detail = named
        else:
            detail = f"{named}: {words}"
    else:
        words = " ".join(reason.splitlines()[0].split()) if reason else ""
        detail = f"HTTP {status}: {words}" if words else named
    return status, detail[:300], page


def _html_heading(page):
    """The words an HTML error page is titled with, or ""."""
    found = _HTML_HEADING.search(page or "")
    words = next((group for group in found.groups() if group), "") \
        if found else ""
    return " ".join(html.unescape(_HTML_TAG.sub(" ", words)).split())


def _licence_failure_line(text):
    """The line worth showing out of what a licence check printed.

    An HTML page is said by its title: its last line, "</html>", says
    nothing (#514).
    """
    text = text or ""
    if _HTML_PAGE.search(text):
        heading = _html_heading(text)
        if heading:
            return heading
        text = html.unescape(_HTML_TAG.sub(" ", text))
    return _failure_line(text.splitlines())


def _licence_pause(seconds):
    """Wait before asking the licensing service again; a stop ends it."""
    deadline = time.monotonic() + seconds
    while True:
        stop_if_cancelled()
        if _download_cancelled():
            raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE)
        left = deadline - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(0.25, left))


def _holds_keys(keys):
    """Whether ``xodus-cli license`` wrote a content key at ``keys``: a
    folder of ``<key id>.cik`` files, one per key the licence carries. The
    size of the folder itself says nothing -- it is never 0."""
    try:
        if keys.is_dir():
            return any(item.suffix == ".cik" and item.stat().st_size > 0
                       for item in keys.iterdir())
        return keys.stat().st_size > 0
    except OSError:
        return False


def _drop_refused_session():
    """Forget the sessions Microsoft refused, so the next sign-in makes new
    ones. ``xodus-cli logout`` without --device drops the device's session
    and the account's, and keeps the device itself, so it does not use up
    one of the account's ten devices. Best effort: the sign-in is asked for
    either way."""
    try:
        logout()
    except Exception as exc:  # noqa: BLE001 - the sign-in is still asked for
        warn(f"Could not clear the refused Microsoft sign-in ({exc}).")
    # After logout(), which forgets it: what the account menu says until the
    # next sign-in (session_refused).
    _SESSION["refused"] = True


# Whether the launcher signed out a Store session Microsoft refused, since
# the last sign-in or sign-out. Without it the account menu read as an
# account never linked, or -- when the sign-out failed -- as one ready to
# download, with no button: the message said to sign out from a menu that
# had no Sign out (#512).
_SESSION = {"refused": False}


def session_refused():
    """True from the sign-out of a session Microsoft refused (#512) to the
    next sign-in or sign-out."""
    return _SESSION["refused"]


def _raise_unretryable(text, dest=None, needed=0, title=None):
    """Raise for the download failures another mirror cannot fix."""
    if _DEVICE_LIMIT.search(text):
        raise fixable(XodusError(_DEVICE_LIMIT_MESSAGE))
    if _NOT_OWNED.search(text):
        raise NotOwned(not_owned_message(title))
    refused = _SESSION_REFUSED.search(text) or _SESSION_FAULT.search(text)
    if refused and not _NO_NETWORK.search(text):
        # An empty fault is all login.live.com says when it refuses and when
        # it fails, and what follows signs the account out.
        outage = xboxstatus.outage_message()
        if outage:
            raise XodusError(outage)
    if _SESSION_REFUSED.search(text) and not _NO_NETWORK.search(text):
        # Signed out here, as the refused exchange just below is (#412): the
        # player was told to sign out from an account menu that has no such
        # button for this account (#512).
        _drop_refused_session()
        raise SessionRefused(session_refused_message())
    if _SESSION_FAULT.search(text) and not _NO_NETWORK.search(text):
        _drop_refused_session()
        raise NotSignedIn(_SESSION_FAULT_MESSAGE)
    if _NO_CREDENTIALS.search(text):
        if _NO_NETWORK.search(text):
            raise XodusError(
                "Could not reach Microsoft's servers to verify the download "
                "session. Your saved sign-in is still intact — check your "
                "network or proxy settings and try again.")
        raise NotSignedIn(
            "The Microsoft session for the download expired. Sign in again.")
    # Every mirror carries the same package, and the licence for it comes from
    # the licensing service rather than from any of them, so asking the next
    # one buys nothing but another header download.
    if _LICENSE_UNREADABLE.search(text):
        raise XodusError(_LICENSE_UNREADABLE_MESSAGE)
    # The same goes for the licensing service turning the licence down. Only
    # its being busy is worth asking again, after a pause: require_licence()
    # does, and a download's busy servers are asked again below it.
    refusal = _licence_refusal(text)
    if refusal is not None and refusal[0] not in _LICENCE_BUSY:
        raise _licence_refused(refusal, title)
    if dest is not None:
        free = _free_space(dest)
        # xodus-cli measured the room itself, so this one is settled.
        if _NO_ROOM.search(text):
            raise fixable(XodusError(_no_room_message(dest, needed, free)))
        # A short cache is what a full disk looks like from inside the parse,
        # and only the arithmetic can tell that from a write that failed for
        # some other reason -- so it is fatal only when the room really is
        # missing, and otherwise stays worth asking another mirror about.
        if _CACHE_SHORT.search(text) and _short_of_room(needed, free):
            raise fixable(XodusError(_no_room_message(dest, needed, free)))
    loader = _loader_failure(text)
    if loader:
        raise XodusError(loader)


def _note_proxy(log):
    """Say which proxy the download goes through, when the launcher found one."""
    state = proxy.current_status()
    if state is None or not state.active:
        return
    _note(log, f"== network proxy: {state.address} ({state.source})")
    found = {"gnome": "in GNOME's proxy settings",
             "kde": "in KDE's proxy settings",
             "probe": "running on this computer"}.get(state.source)
    if found:
        info(f"Downloading through the network proxy {state.address}, found "
             f"{found} (Settings ▸ Network turns this off).")


def _drop_download_stage(dest, keep_part=False):
    """Remove temporary whole-package download files from ``dest``.

    ``keep_part`` keeps the part file and its checkpoint, which the next
    fast download resumes, and removes only a whole package: nothing ever
    reads one again once the unpack it was downloaded for has ended.
    """
    dest = Path(dest)
    names = [_DOWNLOAD_STAGE]
    if not keep_part:
        names += [_DOWNLOAD_STAGE + ".part", _DOWNLOAD_STAGE + ".part.meta"]
    for name in names:
        try:
            (dest / name).unlink(missing_ok=True)
        except OSError:
            pass


def _resumable_part(dest):
    """Whether ``dest`` holds a part file with the checkpoint that lets the
    fast download resume it."""
    part = Path(dest) / (_DOWNLOAD_STAGE + ".part")
    try:
        return (stat.S_ISREG(part.lstat().st_mode)
                and fastdl._meta_path(part).is_file())
    except OSError:
        return False


def _part_room(dest):
    """The bytes a part file left in ``dest`` takes on the disk.

    The download gets them back either way: the fast download resumes the
    part where it is, and anything else removes it first.
    """
    try:
        info = (Path(dest) / (_DOWNLOAD_STAGE + ".part")).lstat()
    except OSError:
        return 0
    return info.st_blocks * 512 if stat.S_ISREG(info.st_mode) else 0


def _content_id_for_sources(sources):
    """Extract the Store ContentId UUID from a Microsoft CDN package URL."""
    for source in sources:
        lower = str(source).lower()
        for entry in MC_PRODUCTS:
            cid = str(entry.get("content_id") or "").lower()
            if cid and cid in lower:
                return entry["content_id"]
    for source in sources:
        parsed = urllib.parse.urlsplit(str(source))
        match = _UUID_SEGMENT.search(parsed.path or "")
        if match:
            return match.group(1)
    return None


def _fast_download_candidates(sources):
    return [
        str(s) for s in sources
        if str(s).lower().startswith(("http://", "https://"))
        and urllib.parse.urlsplit(str(s)).path.lower().endswith(".msixvc")
    ]


# Hosts of Microsoft's asset CDN that serve the very same package files at the
# same paths: compared on 2026-12-22 on six builds, the oldest and the newest
# the index lists among them -- same sizes, same ETag, same bytes. The index
# only names assets1 and assets2; these are on other networks (Fastly, and a
# second name on Akamai), so a filter or a fault that starves both of those
# may well leave these alone (#542).
_ASSET_HOSTS = ("assets1.xboxlive.com", "assets2.xboxlive.com")
_SPARE_ASSET_HOSTS = ("d1.xboxlive.com", "xvcf1.xboxlive.com")


def _spare_mirrors(sources):
    """The package's address on the asset hosts ``sources`` do not name."""
    named = {urllib.parse.urlsplit(str(s)).hostname for s in sources}
    spares = []
    for source in _fast_download_candidates(sources):
        parts = urllib.parse.urlsplit(source)
        if parts.netloc not in _ASSET_HOSTS:
            continue
        for host in _SPARE_ASSET_HOSTS:
            url = parts._replace(netloc=host).geturl()
            if host not in named and url not in spares:
                spares.append(url)
    return spares


def _can_fast_download(sources, package_size, needed, free):
    """Whether a fresh install should use multi-segment download + local unpack."""
    if package_size <= 0:
        return False
    if str(os.environ.get("BOL_NO_FAST_DOWNLOAD", "")).strip().lower() in {
            "1", "true", "yes", "on"}:
        return False
    http_sources = _fast_download_candidates(sources)
    if not http_sources or _content_id_for_sources(http_sources) is None:
        return False
    if free is None or free < (needed + package_size):
        return False
    return True


def _install_via_fast_download(binary, dest, http_sources, package_size,
                               races_left, needed, progress, log,
                               cancel_event, exe=BEDROCK_EXE, title=None,
                               licensed=False):
    """Download the full .msixvc with work-stealing segments, then unpack locally.

    Avoids issuing ~14,000 individual HTTP Range requests over high-RTT links:
    the package downloads at full multi-connection speed and is decrypted/unpacked
    locally from SSD via ``xodus-cli streaming file://...``.

    ``licensed`` is for a go that takes up an earlier one of the same
    install: the licence was checked then.
    """
    _set_download_stage("preparing")
    content_id = (None if licensed
                  else _content_id_for_sources(http_sources))
    if content_id:
        _note(log, f"== verifying licence for {content_id}")
        require_licence(content_id, title=title, log=log)
        if _download_cancelled():
            raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE)

    staged_pkg = dest / _DOWNLOAD_STAGE
    _set_download_stage("downloading")
    _note(log, f"== fast multi-segment download ({_human(package_size)}) from "
               f"{len(http_sources)} mirror(s)")
    started = time.monotonic()

    try:
        fastdl.download_segmented(
            http_sources,
            staged_pkg,
            expected_size=package_size,
            progress=progress,
            cancel_event=cancel_event,
            # What it met on the way: a package that downloads whole by its
            # size and still cannot be unpacked (#468) is otherwise a log
            # with nothing between "started" and "complete".
            note=lambda line: _note(log, line),
            spares=_spare_mirrors(http_sources),
            on_dry=_say_download_is_dry,
        )
    except Cancelled:
        _drop_download_stage(dest)
        raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE) from None

    elapsed = max(0.01, time.monotonic() - started)
    _note(log, f"-- fast download complete in {elapsed:.1f}s "
               f"({_human(package_size / elapsed)}/s)")

    _set_download_stage("installing")
    if progress:
        progress(0, 0)

    best_extract = [0]

    def extract_progress(done, total):
        if progress and total > 0:
            done = max(best_extract[0], min(done, total))
            best_extract[0] = done
            progress(done, total)

    try:
        return _stream_until_installed(
            binary, dest, [f"file://{staged_pkg}"], races_left, needed,
            extract_progress, log, exe=exe, title=title,
            ignore_init_progress=True)
    finally:
        _drop_download_stage(dest)


def _say_download_is_dry(seconds):
    """Tell the player the fast download is waiting, not hung."""
    warn(f"Nothing has reached the Minecraft download for "
         f"{_duration(int(seconds))}. It keeps asking every Microsoft mirror "
         "on its own, and goes on from where it is when the connection comes "
         "back.")


def install(product, dest: Path, progress=None, exe=BEDROCK_EXE, title=None,
            repair=False):
    """Download + decrypt an edition into ``dest``.

    ``product`` is a Store product id, a CDN package URL, or the list of mirror
    URLs the index carries for one build. The mirrors are the same package on
    different Microsoft asset hosts, so a body one of them cuts short is worth
    asking the next one for.

    ``xodus-cli streaming`` is incremental and commits atomically on its own:
    it compares the local segment hashes against the remote package, fetches
    only the changed files, and renames its work package into place at the end.
    So there is deliberately no staging/rollback dance around it here — adding
    one would defeat the delta and re-download the whole 2+ GiB every time.
    What it does need is _drop_cache(): the delta is a shortcut only while the
    cache it reads belongs to a build that is really there.

    A fresh install is also measured against the free space first. Everything
    xodus-cli needs lands in ``dest``: the package it streams through, and the
    build decrypted out of it -- 2.32 GiB of game beside a 187 MiB cache for
    1.26.44.3 -- so the package's own Content-Length is a fair figure for
    both, and it is one HEAD away. Without that check a disk with a few
    hundred MiB left produced two failures that named neither the disk nor the
    room: the cache write was refused mid-parse and xodus-cli panicked on the
    short read, and once the cache was dropped the next attempt got as far as
    xodus-cli's own space check, which prints its verdict and exits 0.

    A short cache read on a disk that has the room is not the disk at all but
    xodus-cli racing its own write (see _CACHE_SHORT), and that is worth
    simply running again: a fresh attempt re-reads only the prefix the parse
    needs rather than the whole build.

    ``repair`` is for a build in ``dest`` that is not whole: its download
    stopped before the end, or a launch found files of its own missing from
    it (bol.games, #524). It is installed again over itself, as a fresh
    install is. xodus-cli writes every file of the package that differs from
    the package its completed cache holds -- not from the files on disk --
    so that cache goes first: left, a file the build lacks that the package
    did not change would never be written again. What is in ``dest`` that
    is not the package's stays: xodus-cli only ever writes the package's own
    files.
    """
    binary = ensure_cli()
    if not signed_in():
        raise NotSignedIn(
            "Minecraft is downloaded from Microsoft with your own account, so "
            "you have to sign in before it can be installed.")
    sources = ([product] if isinstance(product, str)
               else [str(source) for source in product])
    if not sources:
        raise XodusError("This Minecraft build has no download location.")
    created = not dest.exists()
    dest.mkdir(parents=True, exist_ok=True)

    # A package cache with no build beside it is what an attempt that never
    # finished leaves behind, and xodus-cli resumes from it: nothing here can
    # be resumed -- it truncates its work cache at every start -- so all it
    # can still do is make the delta look empty, which is a download that
    # "succeeds" and installs nothing at all.
    _drop_cache(dest, exe)
    if repair:
        try:
            (dest / PACKAGE_CACHE).unlink(missing_ok=True)
        except OSError:
            pass

    # Only for a download of the whole package: an update to a build already
    # here fetches a delta of unknown size, and refusing that on the whole
    # package's figure would block updates that fit perfectly well. A build
    # that lost its package is not an update -- there is no cache left to
    # delta against, so the entire 2+ GiB comes down again (issue #216).
    needed = 0
    package_size = 0
    free = None
    fresh_install = (repair or game_root(dest, exe) is None
                     or lost_package_cache(dest, exe))
    # What a launcher killed during an earlier attempt left: the package it
    # was unpacking, and the part file of a fast download. The part stays
    # until it is known whether the fast download resumes it, and its room
    # counts as free meanwhile -- it is the package's own. Counted as taken,
    # a part of the whole package refused the install for want of room, or
    # sent it to the streaming download, which left it beside the game.
    _drop_download_stage(dest, keep_part=True)
    spares = _spare_mirrors(sources)
    part = dest / (_DOWNLOAD_STAGE + ".part")
    if fresh_install:
        # No answer is not the end of a part file: it knows the size of the
        # package it is a part of. Without one the streaming download took
        # over, from the first byte, and the part was thrown away.
        package_size = (_package_size(sources) or fastdl.kept(part)[1]
                        or _package_size(spares))
        needed = _room_needed(package_size)
        free = _free_space(dest)
        if free is not None:
            free += _part_room(dest)
        if _short_of_room(needed, free):
            raise fixable(XodusError(_no_room_message(dest, needed, free)))
    fast = fresh_install and _can_fast_download(
        sources, package_size, needed, free)
    if not fast:
        _drop_download_stage(dest)

    # Every mirror once, plus a few goes at whichever one loses the cache
    # race, which is the same package either way.
    plan = list(sources)
    races_left = _CACHE_RACE_RETRIES
    log = _open_download_log(dest)
    _note_proxy(log)
    cancel_event = threading.Event()
    with _DOWNLOAD_LOCK:
        _DOWNLOAD.update(active=True, proc=None, cancelled=False,
                         cancel_event=cancel_event, stage="preparing")
    try:
        http_sources = _fast_download_candidates(sources)
        # The most the part file has held, and what the streaming download
        # in between two goes of the fast one ended on.
        most_held, streaming_failed = 0, None
        licensed = False
        while True:
            resumes = False
            if fast:
                try:
                    return _install_via_fast_download(
                        binary, dest, http_sources, package_size, races_left,
                        needed, progress, log, cancel_event, exe=exe,
                        title=title, licensed=licensed)
                except fastdl.FastDownloadError as exc:
                    licensed = True
                    _note(log, f"-- fast download fallback: {exc}")
                    # What the part holds is the next attempt's to resume: a
                    # network that went away mid-download fails the streaming
                    # download too, and removed here, the whole package came
                    # down again from the first byte. It goes once the build
                    # is installed (below), or now if it is no use to resume
                    # or stands in the streaming download's way on the disk.
                    resumes = _resumable_part(dest) and not _short_of_room(
                        needed, _free_space(dest))
                    if not resumes:
                        _drop_download_stage(dest)
                    held, whole = fastdl.kept(part)
                    resumes = resumes and isinstance(
                        exc, fastdl.DownloadStalled)
                    # The streaming download starts over at the first byte.
                    # With most of the package here that is the long way
                    # round for the piece that is missing, over the same
                    # connection: it kept a player waiting twenty minutes
                    # more for the last MiB (#569). It still gets its go when
                    # the servers cannot be reached or turn the request down:
                    # it waits a busy one out, and names what is in the way.
                    mostly = resumes and held > whole - held
                    further = held > most_held
                    if resumes and not further and (
                            streaming_failed or mostly and exc.starved):
                        failure = streaming_failed or _AllSourcesFailed(
                            f"The {title or 'Minecraft'} download failed: "
                            f"{str(exc).rstrip('.')}. "
                            + _stalled_advice(http_sources[0]), network=True)
                        if held:
                            failure.args = (
                                f"{failure} {_kept_clause(held, whole)}",)
                        raise failure
                    most_held = max(most_held, held)
                    if mostly and further:
                        warn(f"The {title or 'Minecraft'} download stopped "
                             f"with {_human(whole - held)} still to come. "
                             f"{str(exc).rstrip('.')}. Asking for the rest "
                             f"again in {_NETWORK_PAUSE} seconds …")
                        _pause_download(_NETWORK_PAUSE)
                        if _download_cancelled():
                            raise Cancelled(
                                DOWNLOAD_CANCELLED_MESSAGE) from None
                        continue
                    warn("Fast multi-segment download unavailable "
                         f"({str(exc).rstrip('.')}); falling back to "
                         "streaming download …"
                         + (f" The {_human(held)} it has is kept."
                            if resumes and held else ""))
                except _AllSourcesFailed as exc:
                    # The package came down at its full size and still could
                    # not be installed from: #468 found zeros where NTFS
                    # keeps its file records. The range checks and synced
                    # checkpoints close the causes found in the fast
                    # download, not every cause there can be -- a mirror or
                    # proxy that sends wrong bytes under the right headers
                    # looks like a good one -- so the copy is gone
                    # (_install_via_fast_download dropped it) and the build
                    # is streamed from the mirrors, which never read it,
                    # instead of the install stopping on it.
                    label = title or "Minecraft"
                    _note(log, "-- the downloaded package could not be "
                               "installed from; streaming the build from the "
                               "mirrors")
                    warn(f"The downloaded {label} package could not be "
                         "unpacked"
                         + (f" ({exc.line})" if exc.line else "")
                         + f". It was deleted, and {label} is downloaded "
                           "again straight from Microsoft's servers …")
            try:
                installed = _stream_until_installed(
                    binary, dest, list(plan), races_left, needed, progress,
                    log, exe=exe, title=title, once=resumes,
                    # The fast download has asked them already.
                    spares=() if fast else spares)
            except _AllSourcesFailed as exc:
                if not (resumes and exc.network):
                    raise
                # Back to the fast download, which goes on from what it has
                # where this one starts over, and which asks more servers in
                # more ways. A connection that failed at once gets a pause.
                streaming_failed = exc
                _note(log, "-- the streaming download got nothing either; "
                           "back to the fast download")
                warn("The streaming download could not get through either. "
                     "Going back to the fast download"
                     + (f", which goes on from {_human(most_held)}"
                        if most_held else "") + " …")
                if not _STALLED.match(exc.line):
                    _pause_download(_NETWORK_PAUSE)
                if _download_cancelled():
                    raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE) from None
                continue
            # The streaming download does not read the part, and nothing will
            # resume it now: left, it would sit beside the game for good.
            _drop_download_stage(dest)
            return installed
    except Cancelled:
        # What a stopped download leaves cannot be resumed (see _drop_cache),
        # and a build that was not here before it started is not here now:
        # leave no folder the version list could take for one.
        _drop_download_stage(dest)
        _drop_cache(dest, exe)
        if created and game_root(dest, exe) is None:
            shutil.rmtree(dest, ignore_errors=True)
        raise
    finally:
        with _DOWNLOAD_LOCK:
            _DOWNLOAD.update(active=False, proc=None, cancelled=False,
                             cancel_event=None, stage="")
        if log:
            try:
                log.close()
            except OSError:
                pass


def _stream_until_installed(binary, dest, plan, races_left, needed, progress,
                            log, exe=BEDROCK_EXE, title=None,
                            ignore_init_progress=False, spares=(),
                            once=False):
    """Run the mirrors in ``plan`` until one of them installs the build.

    ``spares`` are asked once every mirror went silent. ``once`` asks each
    mirror once and leaves a dropped connection to the caller, who has a
    better way to go on than the first byte again.
    """
    failure = line = ""
    attempt = 0
    label = title or "Minecraft"
    record = _record_to(log)
    unresolved = []
    unreachable = []
    cut_off = []
    refusing = []
    busy_hosts = []
    busy_statuses = []
    turned_hosts = []
    turned_statuses = []
    dns_failed = no_route = cut = refused = busy = turned_away = False
    stalled = False
    spares = list(spares)
    via, detected = None, False
    mirrors = [source for source in plan if not source.startswith("file://")]
    network_rounds = 0 if once else _NETWORK_ROUNDS
    busy_pauses = list(_BUSY_PAUSES)
    busy_waited = 0
    while plan:
        source = plan.pop(0)
        attempt += 1
        _set_download_stage("installing" if source.startswith("file://")
                            else "downloading")
        parallel = (_LOCAL_EXTRACT_PARALLEL if source.startswith("file://")
                    else _STREAMING_PARALLEL)
        cmd = [str(binary), "streaming", source, str(dest), "-p", str(parallel)]
        _note(log, f"\n== attempt {attempt}: {source}")
        if ignore_init_progress:
            code, tail = _run_streaming(
                cmd, progress, record, ignore_init_progress=True)
        else:
            code, tail = _run_streaming(cmd, progress, record)
        _note(log, f"-- exit {code}")
        if _download_cancelled():
            _note(log, "-- stopped from the launcher")
            raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE)
        root = game_root(dest, exe)
        if code == 0 and root is not None and has_package_cache(dest):
            _note(log, "-- installed")
            return dest
        _drop_cache(dest, exe)
        text = "\n".join(tail)
        line = _failure_line(tail)
        # Whatever it exited with. Most of the paths that end a download early
        # -- no licence, no room, an expired session -- print their reason and
        # then exit 0 anyway, so classifying only the non-zero exits reported
        # an account that does not own Minecraft as "installed no game".
        _raise_unretryable(text, dest, needed, title)
        name = _failing_host(text, source)
        dns_failed = bool(_DNS_FAILURE.search(text))
        if dns_failed:
            if name and name not in unresolved:
                unresolved.append(name)
            line = _unresolved_clause(text, unresolved)
        # Offline rather than refused: said as such instead of reqwest's
        # Debug dump (#475), and still worth the rounds below.
        no_route = not dns_failed and bool(_NO_ROUTE.search(text))
        if no_route:
            if name and name not in unreachable:
                unreachable.append(name)
            line = _no_route_clause(text, unreachable)
        # A connection that timed out or was cut, which the rounds below wait
        # out, or one that was refused, which they would not: said in plain
        # words too, where the player saw reqwest's Debug dump (#443). The
        # dump itself stays in the download log.
        cut = (not dns_failed and not no_route
               and not _CACHE_SHORT.search(text)
               and bool(_NETWORK_HICCUP.search(text)))
        if cut:
            if name and name not in cut_off:
                cut_off.append(name)
            line = _cut_clause(text, cut_off)
        refused = (not dns_failed and not no_route and not cut
                   and bool(_REFUSED.search(text)))
        if refused:
            if name and name not in refusing:
                refusing.append(name)
            via, detected = _download_proxy(source)
            line = _refused_clause(text, refusing, via)
        stalled = bool(_STALLED.match(line))
        # The server is there and said "not now" (#499): not the network.
        busy = (not dns_failed and not no_route and not cut and not refused
                and not _CACHE_SHORT.search(text)
                and bool(_SERVER_BUSY.search(text)))
        if busy:
            if name and name not in busy_hosts:
                busy_hosts.append(name)
            status = _busy_status(text)
            if status is not None:
                busy_statuses.append(status)
            line = _busy_clause(busy_hosts, busy_statuses)
        # It answered, and would not serve the package (#513): said in plain
        # words where the player saw reqwest's Debug dump, which stays in the
        # download log. Every server that said it is named: xodus-cli asks
        # each one the Store lists before it gives up. One that panicked on
        # the first refusal instead (64d39eb87a56-p15 and before) said it in
        # the panic's message.
        refusals = [] if (dns_failed or no_route or cut or refused or busy
                          or _CACHE_SHORT.search(text)) else list(
            _PACKAGE_REFUSED.finditer(
                text if _NONE_SERVED.search(text) else line))
        turned_away = bool(refusals)
        if turned_away:
            for refusal in refusals:
                if refusal.group(2) not in turned_hosts:
                    turned_hosts.append(refusal.group(2))
                turned_statuses.append(int(refusal.group(1)))
            line = _turned_away_clause(turned_hosts, turned_statuses)
        raced = False
        if _CACHE_SHORT.search(text):
            free = _free_space(dest)
            line = _cache_short_clause(dest, needed, free)
            raced = not _short_of_room(needed, free)
        # Xodus also exits 0 having installed nothing at all, when the cache it
        # resumed from makes the delta look empty. Treat that as the failure it
        # is, or the caller starts a game directory that was never written.
        if code == 0 and root is None:
            failure = (f"The {label} download installed no game"
                       + (f": {line}" if line else
                          f" and printed no reason for it — what it did print "
                          f"is in {DOWNLOAD_LOG}."))
        elif code == 0:
            # Every path that ends the download early -- no licence, no disk
            # space -- returns before xodus-cli renames its package into
            # place, and still exits 0. With an older build already unpacked
            # here that used to read as a finished install, and the game only
            # failed hours later, at launch, on the package that was never
            # written. It is not installed until it can be decrypted.
            failure = (f"The {label} download did not complete"
                       + (f": {line}" if line else
                          ", so the game cannot be decrypted."))
        else:
            failure = f"The {label} download failed" + (
                f": {line}" if line else ".")
        said = failure if failure.endswith(".") else failure + "."
        if raced and races_left:
            races_left -= 1
            plan.insert(0, source)
            warn(f"{said} Starting it again …")
        elif plan:
            warn(f"{said} Retrying from another Microsoft mirror …")
        elif stalled and spares:
            plan.extend(spares)
            spares = []
            warn(f"{said} Asking Microsoft's other download servers …")
        elif (mirrors and network_rounds and not dns_failed
              and not _CACHE_SHORT.search(text)
              and _NETWORK_HICCUP.search(text)):
            network_rounds -= 1
            plan.extend(mirrors)
            warn(f"{said} The connection dropped; trying the Microsoft "
                 f"mirrors again in {_NETWORK_PAUSE} seconds …")
            _note(log, f"-- network dropped; another round in "
                       f"{_NETWORK_PAUSE}s")
            _pause_download(_NETWORK_PAUSE)
            if _download_cancelled():
                raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE)
        elif mirrors and busy and busy_pauses:
            # Longer each time: a CDN that is overloaded is not helped by
            # being asked again at once, and is usually back in minutes.
            pause = busy_pauses.pop(0)
            busy_waited += pause
            plan.extend(mirrors)
            warn(f"{said} Trying every Microsoft mirror again in {pause} "
                 "seconds …")
            _note(log, f"-- servers busy; another round in {pause}s")
            _pause_download(pause)
            if _download_cancelled():
                raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE)
    if dns_failed:
        failure += ". " + _unresolved_advice(unresolved)
    elif no_route:
        failure += ". " + _NO_ROUTE_ADVICE
    elif cut:
        failure += ". " + _CUT_ADVICE
    elif refused:
        failure += ". " + _refused_advice(text, via, detected)
    elif busy:
        # Nothing the player can change but the time: no report to file.
        failure += ". " + _busy_advice(busy_waited)
        raise fixable(_AllSourcesFailed(failure, line, network=True))
    elif turned_away:
        failure += "."
    elif stalled:
        failure += " " + _stalled_advice(source)
    raise _AllSourcesFailed(
        failure, line, network=dns_failed or no_route or cut or stalled)


def _failure_line(tail):
    """The line worth showing the user out of what the download printed.

    A Rust panic ends with "note: run with RUST_BACKTRACE=1", so taking the
    last line reports the least informative one and hides the actual cause on
    the line above.
    """
    lines = [line.strip() for line in tail if line.strip()]
    for index, line in enumerate(lines):
        if "panicked at" in line:
            message = next((later for later in lines[index + 1:]
                            if not later.startswith("note:")), "")
            return message or line
    return next((line for line in reversed(lines)
                 if not line.startswith("note:")), "")


_NETWORK_FAILURE_HINTS = (
    "tls handshake",
    "unexpectedeof",
    "connection refused",
    "connection reset",
    "timed out",
    "dns error",
    "failed to lookup",
    "network is unreachable",
    "temporary failure in name resolution",
)


def _format_login_failure(prefix, output, tail, log_path=None):
    """Turn raw xodus login output into a clear, actionable error message."""
    loader = _loader_failure(output or "")
    if loader:
        return f"{loader}\n\nDetails: {log_path}" if log_path else loader
    from .i18n import tr
    cause = _failure_line(tail)
    low = (cause or output or "").lower()
    parts = []
    if any(token in low for token in _NETWORK_FAILURE_HINTS):
        parts.append(
            tr("Could not establish a secure network connection to Microsoft. "
               "Check your internet connection or proxy settings and try again."))
    else:
        parts.append(tr(prefix))
    if cause:
        parts.append(cause)
    if log_path is not None:
        parts.append(tr("Log file: {path}").format(path=log_path))
    return "\n\n".join(parts)


def _drawable_term(env):
    """Name a terminal indicatif is willing to draw its bars on.

    A pty is necessary but not sufficient: indicatif also stays silent when
    TERM says the terminal cannot be drawn on, and a launcher started from a
    desktop entry, Steam or Game Mode passes no TERM at all. That is the
    ordinary case, so the whole multi-gigabyte download used to arrive without
    a single progress line and the launcher could only sweep a busy bar.

    A TERM the session already set is left alone -- it describes the terminal
    someone is actually watching.
    """
    if (env.get("TERM") or "").strip().lower() in ("", "dumb", "unknown"):
        env["TERM"] = "xterm-256color"
    return env


# A download that has stopped moving looks exactly like one that is about to
# finish: the bar sits on its last value -- 93% in #304 -- and nothing else is
# said. xodus-cli redraws its bars whenever a byte arrives, so silence on its
# terminal means nothing arrived. It gives a stalled connection five seconds
# and then asks for the same range again, for ever, without a word; and when
# it cannot write a file it says so and tries again every 30 seconds, for
# ever, on a terminal nobody reads. After _STALL_NOTICE seconds of silence the
# player is told; after _STALL_LIMIT the attempt is stopped, and the next
# mirror gets its turn.
_STALL_NOTICE = 90
_STALL_LIMIT = 600
# The same for a mirror that has not sent _WORTH_WAITING_FOR yet: there is next
# to nothing to lose by asking another one, and ten minutes of silence on
# each of the two were twenty before the player read that it had failed (#542).
_STALL_START_LIMIT = 120
_WORTH_WAITING_FOR = 64 << 20

# The download running now, so the window's KILL can stop it (#202). KILL used
# to stop only Wine, and a download is not Wine: a build picked by mistake went
# on downloading in front of the player. "active" spans the whole run of
# mirrors, not just one xodus-cli, so a stop between two attempts holds too.
_DOWNLOAD = {"active": False, "proc": None, "cancelled": False,
             "cancel_event": None, "stage": ""}
_DOWNLOAD_LOCK = threading.Lock()


def download_stage():
    """Current transfer stage: 'preparing', 'downloading', 'installing', or ''."""
    with _DOWNLOAD_LOCK:
        return _DOWNLOAD.get("stage", "")


def _set_download_stage(stage):
    with _DOWNLOAD_LOCK:
        _DOWNLOAD["stage"] = stage


def cancel_download():
    """Stop the download in progress; whether there was one to stop."""
    with _DOWNLOAD_LOCK:
        if not _DOWNLOAD["active"]:
            return False
        _DOWNLOAD["cancelled"] = True
        proc = _DOWNLOAD["proc"]
        cancel_event = _DOWNLOAD.get("cancel_event")
    if cancel_event is not None:
        cancel_event.set()
    if proc is not None and proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
    return True


def _download_cancelled():
    with _DOWNLOAD_LOCK:
        return _DOWNLOAD["cancelled"]


def _pause_download(seconds):
    """Wait ``seconds``, or less when the download is stopped meanwhile."""
    with _DOWNLOAD_LOCK:
        event = _DOWNLOAD.get("cancel_event")
    if event is not None:
        event.wait(seconds)
        return
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not _download_cancelled():
        time.sleep(0.25)
_WRITE_ERROR = re.compile(r"Error write file (?P<error>.+?) waiting \d+s")


def _duration(seconds):
    if seconds >= 120:
        return f"{seconds // 60} minutes"
    return f"{seconds} seconds"


def _write_error_message(dest, error):
    """What to tell the player when xodus-cli cannot write the game."""
    lowered = error.lower()
    if "no space left" in lowered or "os error 28" in lowered:
        remedy = ("The disk is full: free some space on it and the download "
                  "carries on by itself.")
    elif "quota" in lowered or "os error 122" in lowered:
        remedy = ("Your disk quota is used up: free some of it and the "
                  "download carries on by itself.")
    else:
        remedy = "It tries again every 30 seconds."
    return (f"Minecraft could not be written to {dest} ({error}). The "
            f"download is waiting, not finished. {remedy}")


def _run_streaming(cmd, progress=None, record=None, ignore_init_progress=False):
    """Run xodus-cli and translate its progress bars into progress(done, total).

    indicatif hides its bars entirely when stderr is not a terminal, so the
    child gets a pty; without one there would be no progress to report at all.

    ``record`` is called with every line that is not a progress frame, so a
    download that fails leaves more behind than the last forty lines held in
    memory.

    A write error is reported the moment xodus-cli prints it, and a download
    silent for _STALL_LIMIT seconds is stopped; see _STALL_NOTICE. One from
    a mirror is stopped after _STALL_START_LIMIT until _WORTH_WAITING_FOR
    bytes are in.
    """
    from_mirror = not str(cmd[2]).startswith("file://")
    brought = [0]

    def watched(done, total):
        brought[0] = max(brought[0], done)
        if progress:
            progress(done, total)

    def limit():
        if from_mirror and brought[0] < _WORTH_WAITING_FOR:
            return min(_STALL_START_LIMIT, _STALL_LIMIT)
        return _STALL_LIMIT

    tail = []
    dest = cmd[3] if len(cmd) > 3 else cmd[-1]
    write_errors = set()

    def recorded(line):
        match = _WRITE_ERROR.search(line)
        if match and match.group("error") not in write_errors:
            write_errors.add(match.group("error"))
            warn(_write_error_message(dest, match.group("error")))
        if record:
            record(line)

    env = _drawable_term(_env(cmd[0]))
    master, slave = pty.openpty()
    # A pty starts out reporting no size at all, and indicatif pads every
    # frame it draws to the width it is told: one redraw of three bars
    # measured here arrived as 16 MiB of NUL padding around 438 characters of
    # bars. An ordinary window keeps a download's output the size of its
    # output.
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ,
                    struct.pack("HHHH", 24, 120, 0, 0))
    except OSError:
        pass
    try:
        proc = subprocess.Popen(cmd, stdout=slave, stderr=slave, stdin=slave,
                                env=env, close_fds=True)
    except OSError as exc:
        os.close(master)
        os.close(slave)
        raise XodusError(f"Could not start the Minecraft downloader: {exc}") \
            from exc
    os.close(slave)
    with _DOWNLOAD_LOCK:
        _DOWNLOAD["proc"] = proc
        stop = _DOWNLOAD["cancelled"]
    if stop:
        proc.kill()
    buffer = ""
    # A process that has exited is not a stream that has ended: what it wrote
    # on its way out is still in the pty, and a panic message is written
    # exactly there. Once it is gone, keep draining until a read comes back
    # with nothing rather than leaving on the first idle poll.
    exited = False
    heard = time.monotonic()
    noticed = stalled = False
    try:
        while True:
            ready, _, _ = select.select([master], [], [], 0 if exited else 0.5)
            if ready:
                try:
                    chunk = os.read(master, 65536)
                except OSError:
                    chunk = b""
                if not chunk:
                    break
                heard = time.monotonic()
                noticed = False
                buffer += chunk.decode("utf-8", "replace")
                # indicatif redraws with \r and ANSI cursor moves rather than
                # newlines, so split on both.
                parts = re.split(r"[\r\n]", buffer)
                buffer = parts.pop()
                for line in parts:
                    _consume(_ANSI.sub("", line), tail, watched, recorded,
                             ignore_init_progress=ignore_init_progress)
                continue
            if exited:
                break
            exited = proc.poll() is not None
            silent = time.monotonic() - heard
            if exited or stalled:
                continue
            if silent >= limit():
                stalled = limit()
                proc.kill()
            elif silent >= _STALL_NOTICE and not noticed:
                noticed = True
                warn(f"Nothing has reached the Minecraft download for "
                     f"{_duration(_STALL_NOTICE)}. It keeps asking on its "
                     "own and carries on when the connection comes back; "
                     f"after {_duration(limit())} without anything, it "
                     "starts again from another Microsoft mirror.")
    except BaseException:
        # A stop raised from the progress callback, or anything else leaving
        # early: wait() below would otherwise sit out the rest of the download.
        proc.kill()
        raise
    finally:
        os.close(master)
        proc.wait()
        with _DOWNLOAD_LOCK:
            _DOWNLOAD["proc"] = None
    if buffer:
        _consume(_ANSI.sub("", buffer), tail, watched, recorded,
                 ignore_init_progress=ignore_init_progress)
    if stalled:
        line = (f"Nothing reached the download for {_duration(stalled)}, "
                "so this attempt was stopped.")
        recorded(line)
        tail.append(line)
    return proc.returncode, tail


def _consume(line, tail, progress, record=None, ignore_init_progress=False):
    # NULs are padding rather than output: one redraw measured here carried
    # 16 MiB of them around 438 characters of bars, and they are what a
    # message arriving in the middle of a frame gets buried in.
    line = line.replace("\x00", "").rstrip()
    if not line:
        return
    match = _PROGRESS.match(line)
    # Only the total bar drives the launcher's progress; the per-file bars
    # would make it jump backwards on every new file.
    if match and progress:
        bar_label = match.group("msg").strip()
        if _TOTAL_BAR.match(bar_label) and not (
                ignore_init_progress and bar_label.lower() == "initializing"):
            done = _bytes(match.group("done"), match.group("du"))
            total = _bytes(match.group("total"), match.group("tu"))
            if total:
                progress(min(done, total), total)
    line = _after_bars(line)
    if not line:
        return
    if record:
        record(line)
    tail.append(line)
    del tail[:-40]


def _after_bars(line):
    """What a redraw says once every bar frame in it has been taken out."""
    line = _BAR_FRAME.sub(" ", line).strip()
    if not line or _BAR_REMNANT.search(line):
        return ""
    return line[:_LINE_CAP]


# ---------------------------------------------------------------- launching


def exe_is_encrypted(exe: Path):
    """True when the game executable is still ciphertext on disk.

    Xodus keeps the segments the package flags KEEP_ENCRYPTED_ON_DISK — the
    game executable on GDK titles — encrypted at rest, exactly like Windows,
    and decrypts them into anonymous memory at launch. Whether that applies to
    a given build is a property of the package, so detect it instead of
    assuming: a plaintext PE starts with "MZ".
    """
    try:
        with open(exe, "rb") as stream:
            return stream.read(2) != b"MZ"
    except OSError:
        return False


def staging_dir(environ=None, info_path=Path("/.flatpak-info")):
    """Return the RAM-backed directory the decrypted image is staged in.

    Wine opens that file from inside the Steam Linux Runtime container, so the
    directory has to be one the container can reach. /dev/shm is, except under
    Flatpak: pressure-vessel builds the container as a *new* app instance and
    says so itself -- "/dev/shm not shared between app instances
    (flatpak#4214)" -- so the image staged by the launcher was simply not
    there, the loader fell through to the ciphertext on disk, and the game
    died on "ShellExecuteEx failed: File not found" (issue #193).

    $XDG_RUNTIME_DIR is the way through: Flatpak binds one tmpfs per
    application at that same path in every instance of it, so a file written
    here is readable -- and unlinkable -- inside the container. It is RAM like
    /dev/shm and mode 0700, so nothing about the handoff weakens.
    """
    source = os.environ if environ is None else environ
    if source.get("FLATPAK_ID") or Path(info_path).is_file():
        runtime = (source.get("XDG_RUNTIME_DIR") or "").strip()
        if runtime:
            return Path(runtime) / APP
    return Path("/dev/shm")


def _sweep_staged_images(older_than=60, directories=None):
    """Drop staged images a previous launch left behind.

    The loader unlinks its copy within milliseconds of opening it, and the
    wrapper execs and never returns, so anything still named here is from a
    launch that died before the image was mapped. Each one is the size of the
    game executable and both staging directories are RAM, so they cannot be
    left to accumulate. Sweep every location the launcher stages in, not just
    today's: which one that is depends on how the launcher was installed.
    """
    cutoff = time.time() - older_than
    if directories is None:
        directories = [staging_dir(), Path("/dev/shm")]
    leftovers = []
    for directory in dict.fromkeys(Path(d) for d in directories):
        try:
            leftovers += list(directory.glob("bol-*"))
        except OSError:
            continue
    for path in leftovers:
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            pass


_WRAPPER = '''\
#!{interpreter}
"""Generated by BedrockOnLinux — do not edit; it is rewritten on every launch.

`xodus-cli run` decrypts the game executable into an anonymous memfd, clears
FD_CLOEXEC on it, publishes it through WINE_DLL_FILE_MAP and then execs this
script. Standing here, in between, is what lets the launcher keep its own
launch command -- and what converts the map.

The game runs inside the Steam Linux Runtime container, where a descriptor
number means nothing: Wine reported "sendmsg: Bad file descriptor" and died.
So each descriptor is copied into a private file the container can open and
the map hands over that path instead. STAGE_DIR is RAM -- /dev/shm, or the
application's $XDG_RUNTIME_DIR under Flatpak, where /dev/shm is not shared
with the container (see bol.xodus.staging_dir) -- the copy is created 0600,
and the loader unlinks it the instant it opens it, so the decrypted image
carries a name for milliseconds and never reaches durable storage.
"""
import json
import os
import shutil
import sys
import tempfile

ARGV = json.loads({argv!r})
# What the game itself is asked for, after its executable: the Editor's
# protocol URI, for one.
GAME_ARGS = json.loads({game_args!r})
LAUNCHER_PATH = {launcher_path!r}
# The executable's path under the game directory, component by component and
# lower-cased, as the package's map would spell its tail.
EXE_PATH = json.loads({exe_path!r})
# Whether the staged copy gets Minecraft's 16 MB stack reserve (#27). Only
# Minecraft's own executable does: another title's is its own, and one that
# checks itself reads an edited header as a tampered file -- Minecraft Dungeons
# stopped on Themida's "File corrupted!" dialog (#383).
RAISE_STACK_RESERVE = {raise_stack_reserve!r}
STAGE_DIR = {stage_dir!r}
PYCACHE_PREFIX = {pycache_prefix!r}
# What the game's environment looked like before it was adjusted for
# `xodus-cli run`: the bundled WebKitGTK runtime, where the host has none, and
# the Xodus home the licence is read from. Neither belongs to the game. Wine
# and the Steam Linux Runtime bring their own libraries, so a stray
# LD_LIBRARY_PATH would put ours in front of them, and both keep state of
# their own under $HOME.
WEBVIEW_ENV = json.loads({webview_env!r})

ENTRIES = []
for entry in (os.environ.get("WINE_DLL_FILE_MAP") or "").split("|"):
    fd_text, _, mapped = entry.partition(":")
    if fd_text.isdigit() and mapped:
        ENTRIES.append((int(fd_text), mapped))

# Pick the game executable out of the map by its path. Naming it to xodus-cli
# instead would mean guessing how the package spells its own segment keys, and
# a wrong guess is fatal there ("Could not find .exe"); here the path is known
# for certain. The name alone is not enough: Minecraft Dungeons holds two
# Dungeons.exe, Unreal's 190 KB bootstrap at the root and the game itself
# under Dungeons/Binaries/Win64, and the bootstrap that ran instead looked
# for a Dungeons-Win64-Shipping.exe the Store build does not have and quit
# with 45 (#420). So the entry that shares the most trailing components with
# EXE_PATH wins, and the name has to match at the very least. chr(92) is the
# NT separator -- a literal backslash would have to survive both this
# template and the generated file.
def _trailing_match(mapped):
    parts = mapped.replace("/", chr(92)).lower().split(chr(92))
    score = 0
    for want, have in zip(reversed(EXE_PATH), reversed(parts)):
        if want != have:
            break
        score += 1
    return score


target = max(ENTRIES, key=lambda e: _trailing_match(e[1]), default=None)
if target is not None and _trailing_match(target[1]) == 0:
    target = None
nt_name = target[1] if target else (sys.argv[1] if len(sys.argv) > 1 else None)
if not nt_name:
    sys.exit("no NT executable name was passed by xodus-cli run")


def stage(fd_number):
    """Copy an inherited descriptor into a file the container can open."""
    os.makedirs(STAGE_DIR, mode=0o700, exist_ok=True)
    handle, path = tempfile.mkstemp(prefix="bol-", dir=STAGE_DIR)
    try:
        os.fchmod(handle, 0o600)
        os.lseek(fd_number, 0, os.SEEK_SET)
        with open(fd_number, "rb", closefd=False) as source, \
                open(handle, "wb", closefd=False) as target:
            shutil.copyfileobj(source, target, length=1 << 22)
    finally:
        os.close(handle)
    return path


staged = {{}}
try:
    for fd_number, mapped in ENTRIES:
        staged[mapped] = stage(fd_number)
except OSError as exc:
    for path in staged.values():
        try:
            os.unlink(path)
        except OSError:
            pass
    sys.exit("could not stage the decrypted game in %s: %s" % (STAGE_DIR, exc))

# Every image now has its staged copy, and that copy is what Wine maps. The
# descriptors came without FD_CLOEXEC, so the exec below would hand them to
# umu-run, which lives as long as the game does: the decrypted executable,
# 300 to 400 MB of it, held in memory a second time for the whole session,
# and unswappable where the game's scope forbids swap (bol.swapguard).
for fd_number, _mapped in ENTRIES:
    try:
        os.close(fd_number)
    except OSError:
        pass

# Raise the PE stack reserve exactly as the plaintext path does (issue #27).
# The loader reads the field when it maps the image, so it has to happen
# before the exec below. Never fatal: a game that starts with a 1 MB stack
# still beats one that does not start at all.
if RAISE_STACK_RESERVE:
    try:
        sys.path.insert(0, LAUNCHER_PATH)
        # Where the launcher keeps its bytecode when it is installed
        # read-only (see the bedrock-on-linux script), so this import is not
        # a compilation.
        if PYCACHE_PREFIX:
            sys.pycache_prefix = PYCACHE_PREFIX
        from bol.fixups import _raise_stack_reserve

        if nt_name in staged:
            with open(staged[nt_name], "r+b") as image:
                _raise_stack_reserve(image.fileno())
    except Exception as exc:                              # noqa: BLE001
        print("bol: could not raise the stack reserve: %s" % exc,
              file=sys.stderr)

if staged:
    os.environ["WINE_DLL_FILE_MAP"] = "|".join(
        "%s:%s" % (path, mapped) for mapped, path in staged.items())
for name, value in WEBVIEW_ENV.items():
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value
os.execvp(ARGV[0], ARGV + [nt_name] + GAME_ARGS)
'''


def _wrapper_interpreter(executable=None):
    """The Python that runs the wrapper: this launcher's own.

    "/usr/bin/env python3" is the host's, which the AppImage does not need
    and so cannot count on: its AppRun starts the bundled interpreter by its
    path and puts nothing on PATH. The launcher is running for as long as the
    game is, so its interpreter is there to use -- unless its path cannot be
    written in a #! line, which takes no spaces and only so many bytes.
    """
    path = str(executable if executable is not None else sys.executable)
    if (path.startswith("/") and len(path) < 120
            and not any(c.isspace() for c in path)
            and os.access(path, os.X_OK)):
        return path
    return "/usr/bin/env python3"


def _exe_components(exe, game_dir):
    """The executable's path under ``game_dir``, lower-cased, by component.

    That is what tells one ``Dungeons.exe`` from the other in the package's
    map (#420). An executable outside the game directory is known by its name
    alone, as it always was.

    Both paths are compared resolved: the launcher names the executable
    under DATA/content, a link to the build, and xodus-cli names the map's
    entries after the build's canonical path. Compared as written they
    shared nothing but the file name, so of Minecraft Dungeons' two
    Dungeons.exe the first in the map won, in the order of a Rust HashMap.
    """
    exe = Path(exe)
    parts = (exe.name,)
    for base, path in (
            (Path(game_dir), exe),
            (Path(os.path.realpath(game_dir)),
             Path(os.path.realpath(exe.parent)) / exe.name)):
        try:
            parts = path.relative_to(base).parts
        except ValueError:
            continue
        break
    return [part.lower() for part in parts] or [exe.name.lower()]


def wrap_encrypted_launch(argv, game_dir: Path, work_dir: Path,
                          launcher_path=None, env=None, game_args=(),
                          raise_stack_reserve=True):
    """Turn a launch command into one that can start an encrypted executable.

    The returned command runs ``xodus-cli run`` outermost. It holds the license
    and the XVD decryption, which live in Xodus's Rust crates and are not
    reimplementable here, and it hands the plaintext to Wine as a descriptor
    rather than a file. ``argv``'s last element is the executable path, which
    the wrapper replaces with the NT name Xodus assigns; ``game_args`` go to
    the game after it.

    ``raise_stack_reserve`` gives the decrypted image Minecraft's 16 MB stack
    reserve (#27), and is for Minecraft's executable alone: the image is then
    no longer the one the package holds, and a title that checks its own
    integrity refuses to start over that edited header (#383).

    ``env`` is the environment the game will be started with. Since xodus-cli
    is the outermost process, a host without WebKitGTK needs the bundled
    runtime in *that* environment -- and so does the Xodus home holding the
    licence. Both are added here and taken back out by the wrapper, one exec
    before the game.
    """
    if not signed_in():
        # The licence for an encrypted build is fetched at every launch, so a
        # lost or unlinked session does not fail at the next download -- it
        # fails here, and it used to do it as a Rust panic on a missing
        # keyring entry (issue #198). Name what is missing instead: the
        # launcher has a button for exactly this.
        raise NotSignedIn(
            "Minecraft is decrypted with the Microsoft account that owns it, "
            "so it cannot start until that account is linked again.")
    if not has_package_cache(game_dir):
        # The other half of the same story: the account is linked, but the
        # package the executable is decrypted *from* is not there. xodus-cli
        # opens it unconditionally and unwraps the error, so what reached the
        # player was a Rust panic naming a line of Rust
        # ("run.rs:133 ... Os { code: 2, kind: NotFound }") and a launcher
        # that died with it. Say which file is missing, and that only a fresh
        # download brings it back: the segments it holds exist nowhere else
        # on disk.
        # Name something that exists, too: this used to send the player to
        # "Install / Update", which is a CLI verb the launcher window has no
        # tab for, and there was no way to reinstall a build from it anyway
        # (issue #216). PLAY is the answer now — a build that lost its
        # package no longer counts as installed, so setup fetches it again.
        raise XodusError(
            f"Minecraft's encrypted package ({PACKAGE_CACHE}) is missing "
            f"from {game_dir}. The game executable there is ciphertext and "
            "that package is what decrypts it, so this build cannot start "
            "until it is downloaded again. Open the launcher and press "
            "PLAY: it downloads a build whose package went missing.")
    binary = ensure_cli()
    _sweep_staged_images()
    _protect_keyring()
    if env is not None:
        proxy.apply_to_env(env)
    restore = webview.apply(binary, env) if env is not None else None
    if env is not None:
        # `xodus-cli run` reads the licence out of the same keyring the
        # download signed in to, so it needs the launcher's Xodus home too --
        # and the game below must not inherit it: Wine, umu and the Steam
        # runtime all keep state of their own under $HOME.
        restore = dict(restore or {})
        restore["HOME"] = env.get("HOME")
        env["HOME"] = str(home())
    work_dir.mkdir(parents=True, exist_ok=True)
    wrapper = work_dir / "xodus-launch-wrapper.py"
    if launcher_path is None:
        launcher_path = str(Path(__file__).resolve().parent.parent)
    stage_dir = staging_dir()
    if not stage_dir.is_dir():
        # Only ever created, never adjusted: /dev/shm is the system's, and the
        # one under $XDG_RUNTIME_DIR is born 0700 like everything else there.
        # Not fatal either -- the wrapper creates it too, and it is the one
        # whose failure has to stop the launch, holding the plaintext.
        try:
            stage_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as exc:
            warn(f"Could not create {stage_dir} for the decrypted game: {exc}")
    wrapper.write_text(
        _WRAPPER.format(interpreter=_wrapper_interpreter(),
                        argv=json.dumps(list(argv[:-1])),
                        game_args=json.dumps([str(a) for a in game_args]),
                        launcher_path=launcher_path,
                        exe_path=json.dumps(_exe_components(argv[-1],
                                                            game_dir)),
                        raise_stack_reserve=bool(raise_stack_reserve),
                        stage_dir=str(stage_dir),
                        pycache_prefix=sys.pycache_prefix,
                        webview_env=json.dumps(restore or {})),
        encoding="utf-8")
    wrapper.chmod(0o755)
    return [str(binary), "run", str(game_dir), str(wrapper)]
