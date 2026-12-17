"""A connection that failed, said in plain words.

urllib hands its failures back as "<urlopen error [Errno -3] Temporary
failure in name resolution>", and that is what the Mods page, What's new,
the engine list in Settings and PLAY's notice showed the player.
``unreachable()`` says instead which host could not be reached, and why:
this computer has no connection, the name did not resolve, the host did
not answer in time, refused the connection or cut it. The raw error goes
to the log.

The functions that fetch (bol.util.http_json, bol.mods) note on the error
the host they were reaching, so that the sentence can name it wherever the
error ends up being shown.
"""
# SPDX-License-Identifier: MIT

import errno
import functools
import socket
import urllib.error
import urllib.parse

from . import log
from .i18n import tr
from .log import BolError

_HOST = "bol_host"
_NO_CONNECTION = frozenset({errno.ENETUNREACH, errno.ENETDOWN,
                            errno.EHOSTUNREACH})


def note_host(exc, url):
    """Note on ``exc`` the host of ``url``, the one it failed to reach.
    The first host noted stays: it is the one the request went to."""
    try:
        host = urllib.parse.urlsplit(str(url)).hostname
    except ValueError:
        host = None
    if host and getattr(exc, _HOST, None) is None:
        try:
            setattr(exc, _HOST, host)
        except AttributeError:
            pass
    return exc


def _chain(exc):
    """``exc``, the socket error a URLError wraps, and the errors it was
    raised from."""
    seen = set()
    while isinstance(exc, BaseException) and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        if (isinstance(exc, urllib.error.URLError)
                and not isinstance(exc, urllib.error.HTTPError)
                and isinstance(exc.reason, BaseException)):
            exc = exc.reason
        elif exc.__cause__ is not None or exc.__suppress_context__:
            exc = exc.__cause__
        else:
            exc = exc.__context__


def _kind(error):
    if isinstance(error, urllib.error.HTTPError):
        return "answered"           # the host is there and said no
    if isinstance(error, socket.gaierror):
        return "unresolved"
    if isinstance(error, TimeoutError):     # socket.timeout as well
        return "timeout"
    if isinstance(error, ConnectionRefusedError):
        return "refused"
    if isinstance(error, (ConnectionResetError, ConnectionAbortedError,
                          BrokenPipeError)):
        return "cut"                # http.client.RemoteDisconnected too
    if isinstance(error, OSError) and error.errno in _NO_CONNECTION:
        return "offline"
    return None


def unreachable(exc, host=None):
    """Why ``host`` could not be reached, as a sentence for the player, from
    the error ``exc`` it ended on; None when ``exc`` is not a connection
    that failed (an HTTP error the host answered with, a damaged file…) or
    no host is known. ``host`` defaults to the one noted on the error."""
    kind = None
    for error in _chain(exc):
        host = host or getattr(error, _HOST, None)
        kind = kind or _kind(error)
    if kind in (None, "answered") or not host:
        return None
    if kind == "unresolved":
        return tr("{host} could not be found, so this computer looks "
                  "offline.", host=host)
    if kind == "offline":
        return tr("This computer has no network connection, so {host} "
                  "could not be reached.", host=host)
    if kind == "timeout":
        return tr("{host} did not answer in time.", host=host)
    if kind == "refused":
        return tr("{host} refused the connection.", host=host)
    return tr("The connection to {host} was cut.", host=host)


# What a server answers when it is there but cannot serve for now: too many
# requests, or overloaded or briefly down behind its front (#499).
BUSY_STATUSES = frozenset({429, 500, 502, 503, 504})


def busy(exc, host=None):
    """That ``host`` is busy, as a sentence for the player, when ``exc`` is
    its answer saying so (BUSY_STATUSES); None for anything else."""
    for error in _chain(exc):
        host = host or getattr(error, _HOST, None)
        if isinstance(error, urllib.error.HTTPError) and \
                error.code in BUSY_STATUSES:
            host = host or getattr(note_host(error, error.url), _HOST, None)
            if host:
                return tr("{host} is busy right now (HTTP {code}). Nothing "
                          "is wrong on this computer: try again later.",
                          host=host, code=error.code)
            return tr("The server is busy right now (HTTP {code}). Nothing "
                      "is wrong on this computer: try again later.",
                      code=error.code)
    return None


def said_plainly(fn):
    """``fn``, raising a connection that failed as a BolError that says so
    in plain words, with the raw error written to the log. For work run
    off the UI thread (bol.gui.Worker), which shows the player str(exc)."""
    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            said = unreachable(exc) or busy(exc)
            if said is None:
                raise
            host = next((getattr(e, _HOST) for e in _chain(exc)
                         if getattr(e, _HOST, None)), "")
            log.warn(f"{host}: {exc}")
            raise BolError(said) from exc
    return run
