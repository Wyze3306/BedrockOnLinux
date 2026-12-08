"""bol.reportsig — when two problem reports are the very same problem.

Players press "Report a problem…" on the error box the launcher showed them,
and the relay used to file one issue per press: the same automatic error, on
the same launcher, five times over. This module decides when a new report is
exactly one that is already open, so the relay can point the player at it
instead of filing it again.

Only one kind of report is ever a candidate: the one the launcher wrote by
itself, "The launcher showed this error: …", with nothing of the player's
own. Its signature is that error with whatever differs from one machine to
the next taken out -- paths, versions, build numbers, process ids, counts,
the edition and profile names -- and whatever changes what the error means
kept in: an engine rev, an HTTP status, an exit status, an errno, an
HRESULT, the last line of a Python traceback. The launcher version and the
title are part of it too. When in doubt, two reports differ.

Standard library only: the relay imports this file as it is (it is copied
beside relay/report_relay.py, like bol/scrub.py), so the launcher, the relay
and the tests all compute the same signature.
"""
# SPDX-License-Identifier: MIT

import hashlib
import re

# Bump when the normalization changes: a signature computed one way is never
# compared with one computed another way.
SCHEME = "1"

# What the launcher puts before an error it offers to report (bol/gui.py,
# MainWindow.error_box).
AUTO_PREFIX = "The launcher showed this error:"

# Hidden in an issue's body: what the relay looks for among open issues.
MARKER = "bol-signature"
MARKER_RE = re.compile(r"<!--\s*" + MARKER + r":\s*([0-9a-f]{8,64})\s*-->")

# The editions' display names (bol.config.MC_PRODUCTS; tests/test_reportsig
# keeps the two in step). Longest first, so "Minecraft Dungeons II" is not
# read as "Minecraft Dungeons" followed by "II".
EDITIONS = (
    "Minecraft Preview for Windows", "Minecraft for Windows (UWP)",
    "Minecraft for Windows",
    "Minecraft Dungeons II", "Minecraft Dungeons", "Minecraft Legends",
    "Minecraft Education",
)

# Kept as they are: each of these changes what the error means.
_KEEP = [
    # Engine revs and their archives: native29 and native30 are not the
    # same engine, nor -p14 and -p15 the same patch level.
    re.compile(r"\b(?:GDK-Proton-xuser-)?(?:[\w]+-)*native\d+(?:-p\d+)?"
               r"(?:\.tar\.\w+)?\b"),
    re.compile(r"\b[0-9a-f]{12}-p\d+\b"),          # XODUS_REV
    # An HTTP status, said the ways Python and the launcher say it.
    re.compile(r"\b(?:HTTP(?:\s+Error)?|status(?:\s+code)?|answered|"
               r"returned|responded(?:\s+with)?)\s*:?\s*[1-5]\d\d\b",
               re.IGNORECASE),
    # An exit status or a signal.
    re.compile(r"\b(?:exit(?:ed)?(?:\s+(?:code|status))?|"
               r"exit\s+status|signal|code)\s*:?\s*-?\d+\b", re.IGNORECASE),
    re.compile(r"\[(?:Errno|WinError)\s+-?\d+\]"),
    # A Windows HRESULT or NTSTATUS: 0x8…/0xC… and eight digits. A pointer
    # is longer, or does not start that way.
    re.compile(r"\b0x[89A-Fa-fCc][0-9A-Fa-f]{7}\b(?![0-9A-Fa-f])"),
]

_PATH = re.compile(
    r"(?<![\w>])(?:~|<\w+>|\.{1,2})?/(?:[^\s'\"`,;()\[\]<>\x00]|<\w+>)+"
    r"|\b[A-Za-z]:\\[^\s'\"`,;()\[\]\x00]*")
_QUOTED_PROFILE = re.compile(
    r"(\bprofile\s+)(?:'[^'\n]*'|\"[^\"\n]*\"|“[^”\n]*”)", re.IGNORECASE)
_URL = re.compile(r"\bhttps?://([\w.-]+)[^\s'\"`)]*")
# A hash, a pointer, an id: eight hex digits or more, some of them digits.
_HEX = re.compile(r"\b(?:0x)?(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{8,}\b")
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b")
_VERSION = re.compile(r"\bv?\d+(?:\.\d+)+(?:[-+~][\w.]+)?\b")
# A number on its own or with its unit (a count, a pid, a line number,
# 1500ms). Digits inside a name -- wow64, d3d12, x86_64 -- stay.
_NUMBER = re.compile(r"(?<!\w)\d+(?!\d)")
_SPACE = re.compile(r"[ \t]+")
_TRACEBACK = "Traceback (most recent call last):"
# The line a traceback ends on: "ssl.SSLError: …", "TimeoutError", …
_RAISED = re.compile(r"^(?:[A-Za-z_][\w.]*\.)?[A-Z]\w*(?:Error|Exception|Exit|"
                     r"Interrupt|Warning|Timeout|Failure)\b(?::.*)?$")


def automatic_error(comment):
    """The error text, if `comment` is the launcher's own automatic one;
    None for anything else."""
    text = str(comment or "").replace("\r\n", "\n").strip()
    if not text.startswith(AUTO_PREFIX):
        return None
    error = text[len(AUTO_PREFIX):].strip()
    return error or None


def _protect(text):
    kept = []

    def hold(match):
        kept.append(match.group(0))
        # No digit in the placeholder: nothing below may touch it.
        return "\x00" + chr(0xE000 + len(kept) - 1) + "\x00"

    for pattern in _KEEP:
        text = pattern.sub(hold, text)
    return text, kept


def _restore(text, kept):
    return re.sub("\x00([\ue000-\uf8ff])\x00",
                  lambda m: kept[ord(m.group(1)) - 0xE000], text)


def normalize(text):
    """`text` with what differs between machines taken out."""
    text = str(text or "").replace("\r\n", "\n")
    # The relay fences what it files and turns ``` into ''' on the way: the
    # same text, wherever it is read from.
    text = text.replace("```", "'''")
    for name in EDITIONS:
        text = text.replace(name, "<edition>")
    text = _QUOTED_PROFILE.sub(r"\1<profile>", text)
    text = _URL.sub(lambda m: f"<url:{m.group(1).lower()}>", text)
    text, kept = _protect(text)
    text = _PATH.sub("<path>", text)
    text = _UUID.sub("<id>", text)
    text = _VERSION.sub("<v>", text)
    text = _HEX.sub("<hex>", text)
    text = _NUMBER.sub("#", text)
    text = _restore(text, kept)
    lines = [_SPACE.sub(" ", line).strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line)


def last_raised(error):
    """The last line of a Python traceback in `error`, numbers and all (only
    paths and pointers out); "" when there is no traceback."""
    if _TRACEBACK not in error:
        return ""
    tail = error.rsplit(_TRACEBACK, 1)[1]
    for line in reversed(tail.replace("\r\n", "\n").split("\n")):
        line = line.strip()
        if _RAISED.match(line):
            protected, kept = _protect(line)
            protected = _PATH.sub("<path>", protected)
            protected = re.sub(r"\b0x[0-9a-fA-F]{9,}\b", "<hex>", protected)
            return _restore(protected, kept)
    # Cut short before the exception was named: what the frames say is all
    # there is, and two cut tracebacks are only the same when they match.
    return "(cut)"


def signature(launcher, title, comment):
    """The signature of a report, or None when it may not be merged with
    another one (it is not the launcher's automatic error)."""
    error = automatic_error(comment)
    launcher = str(launcher or "").strip()
    if error is None or not launcher:
        return None
    parts = [
        "bol-report-signature/" + SCHEME,
        launcher,
        normalize(" ".join(str(title or "").split())),
        normalize(error),
        last_raised(error),
    ]
    return hashlib.sha256("\n\x1e\n".join(parts).encode("utf-8")
                          ).hexdigest()[:32]


def marker(sig):
    """What the relay hides in an issue it files."""
    return f"<!-- {MARKER}: {sig} -->"


def found_in(body):
    """The signature an issue's body carries, or None. Only at the very top,
    where the relay puts it: one quoted further down, inside what a sender
    wrote, is not the issue's."""
    match = MARKER_RE.match(str(body or ""))
    return match.group(1) if match else None
