"""bol.log — console logging, the BolError exception and die()."""
# SPDX-License-Identifier: MIT

import os
import select
import shutil
import subprocess
import sys

IS_TTY = sys.stdout.isatty()
_LOG_SINK = None       # GUI hook: callable(str)

# The leading tag is the protocol consumed by the GUI log sink.
_LEVELS = {
    "::": ("info ", "\033[38;5;111m", "",               "#6ea8fe", "#aeb4bf"),
    "OK": ("ok   ", "\033[38;5;78m",  "",               "#5bc46a", "#aeb4bf"),
    "!!": ("warn ", "\033[38;5;179m", "\033[38;5;179m", "#e0b341", "#e6cd86"),
    "xx": ("error", "\033[38;5;167m", "\033[38;5;167m", "#e06c5b", "#f0a39a"),
}
_ANSI_RESET = "\033[0m"


def _reader_gone(fd):
    """Whether nothing reads ``fd`` any more.

    A pipe whose reader exited reports POLLERR, a terminal that hung up
    POLLHUP; a file, /dev/null or a live pipe reports neither.
    """
    try:
        poller = select.poll()
        poller.register(fd, select.POLLOUT)
        ready = poller.poll(0)
    except (OSError, ValueError):
        return False
    dead = select.POLLERR | select.POLLHUP | select.POLLNVAL
    return any(mask & dead for _fd, mask in ready)


def _detach_dead_console():
    """Point standard streams nobody reads any more at /dev/null.

    Later lines, the flush at interpreter exit and every child process that
    inherits the descriptors then write somewhere that accepts them, instead
    of failing on -- or, for a child, being killed by SIGPIPE from -- a pipe
    with no reader.
    """
    try:
        null = os.open(os.devnull, os.O_WRONLY)
    except OSError:
        return
    try:
        for stream in (sys.stdout, sys.stderr):
            try:
                fd = stream.fileno()
            except (AttributeError, OSError, ValueError):
                continue
            if _reader_gone(fd):
                os.dup2(null, fd)
    finally:
        os.close(null)


def _print(line):
    """Write one console line, surviving a console that has gone away.

    A desktop entry can start the launcher with its output on a pipe whose
    reader exits right after the launch -- gtk-launch does -- so this print
    raised BrokenPipeError and the PLAY worker that logged the line died with
    it, never reaching the sign-in dialog (#261). The GUI has already shown
    the line through its sink by then.
    """
    try:
        print(line, flush=True)
    except OSError:
        _detach_dead_console()


def _emit(tag, m):
    if _LOG_SINK:
        try:
            _LOG_SINK(f"{tag} {m}")
        except Exception:
            pass
    lvl = _LEVELS.get(tag)
    if not lvl:
        _print(f"{tag} {m}")
        return
    label, alab, amsg, _, _ = lvl
    if IS_TTY:
        tail = f"{amsg}{m}{_ANSI_RESET}" if amsg else m
        _print(f"{alab}{label}{_ANSI_RESET}  {tail}")
    else:
        _print(f"{label}  {m}")


def info(m): _emit("::", m)
def ok(m):   _emit("OK", m)
def warn(m): _emit("!!", m)
def err(m):  _emit("xx", m)


def desktop_notify(message, summary=None):
    """Put a message on screen for runs started without a visible terminal.

    A desktop or Steam shortcut discards stdout, so an unreported failure is
    indistinguishable from the launcher doing nothing at all.
    """
    notifier = shutil.which("notify-send")
    if not notifier:
        return False
    try:
        subprocess.run(
            [notifier, "--app-name", "BedrockOnLinux",
             summary or "BedrockOnLinux", str(message)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


class BolError(Exception):
    # A failure the player resolves themself, the steps being in the
    # message itself: a full disk, an account that does not own the game, a
    # system setting to change. The window shows it without offering
    # "Report a problem", which is for what the launcher got wrong; a report
    # of a message that already says what to do only meant the message did
    # not say it plainly enough.
    player_fixable = False


class Cancelled(BaseException):
    """The player stopped what PLAY was doing, a download most of all (#202).

    Not an Exception: the downloads retry on any Exception, from another
    mirror or after a pause, and a stop taken for one more failure is the
    download that "would not stop and just continued".
    """


def fixable(exc):
    """Mark ``exc`` as a failure the player fixes from its message alone."""
    exc.player_fixable = True
    return exc


def is_fixable(exc):
    """Whether ``exc`` was marked by fixable() or its class says so."""
    return bool(getattr(exc, "player_fixable", False))


def die(m, fixable=False):
    err(m)
    exc = BolError(m)
    exc.reported = True
    exc.player_fixable = fixable
    raise exc


class doing:
    """Name what is being done, for a system error that ends it (#502).

    An OSError with no words of its own -- not a BolError -- that leaves
    ``with doing("locking this profile's files"):`` carries that name from
    then on: the innermost block's, which knows best. failure_message()
    says it.
    """

    def __init__(self, what):
        self.what = what

    def __enter__(self):
        return self

    def __exit__(self, kind, exc, tb):
        if (isinstance(exc, OSError) and not isinstance(exc, BolError)
                and not getattr(exc, "bol_doing", None)):
            try:
                exc.bol_doing = self.what
            except AttributeError:
                pass
        return False


# What a system error means for the player, by errno, when it means more
# than its own words.
_ERRNO_HINTS = {
    "ENOSYS": "The file system these files are on, or this system, does not "
              "support it.",
    "EOPNOTSUPP": "The file system these files are on does not support it.",
    "ENOTSUP": "The file system these files are on does not support it.",
    "ENOSPC": "The drive is full: free some space, then try again.",
    "EDQUOT": "This account's disk quota is used up.",
    "EROFS": "The drive is read-only.",
    "EACCES": "This account may not do that there.",
    "EPERM": "This account may not do that there.",
    "EIO": "The drive reported an error reading or writing.",
}


def os_error_sentence(exc, what=None):
    """``exc``, a system error, said as a sentence naming ``what`` was being
    done: never the bare "[Errno 38] Function not implemented"."""
    import errno as errnos  # noqa: PLC0415 - only for a failure
    import urllib.error  # noqa: PLC0415 - only for a failure

    def said(detail):
        if what:
            return f"Could not finish {what}: {detail}"
        return detail[:1].upper() + detail[1:]

    if isinstance(exc, urllib.error.HTTPError):
        from .neterrors import busy  # noqa: PLC0415 - avoids a cycle
        answer = busy(exc)
        if answer:
            return said(answer)
        detail = f"the server answered HTTP {exc.code}"
        if exc.reason:
            detail += f" ({exc.reason})"
        return said(detail + ".")
    if isinstance(exc, urllib.error.URLError):
        from .neterrors import unreachable  # noqa: PLC0415 - avoids a cycle
        answer = unreachable(exc)
        if answer:
            return said(answer)
        reason = exc.reason
        if isinstance(reason, OSError):
            return os_error_sentence(reason, what)
        return said(f"the connection failed ({reason}).")
    code = errnos.errorcode.get(exc.errno) if exc.errno else None
    words = exc.strerror or (str(exc.args[0]) if exc.args else "") \
        or type(exc).__name__
    if exc.errno is None and exc.filename is None:
        # Raised with words of its own ("TLS handshake timed out after
        # 10s"), not by the system: they are the reason as they stand.
        return f"Could not finish {what}: {words.rstrip('.')}." if what \
            else words
    detail = f"the system answered “{words}”"
    if code:
        detail += f" ({code})"
    names = [str(name) for name in (exc.filename, exc.filename2)
             if name is not None]
    if names:
        detail += " for " + " and ".join(names)
    hint = _ERRNO_HINTS.get(code or "")
    return said(f"{detail}.") + (f" {hint}" if hint else "")


def failure_message(exc, doing=None):
    """What the player is shown when ``exc`` ended what they asked for.

    Its own words, when it has some. A system error has none worth showing
    alone: "[Errno 38] Function not implemented" was PLAY's whole error in
    #502. It is said as a sentence instead (os_error_sentence), naming what
    was being done: the innermost doing() it left, else ``doing``.
    """
    if isinstance(exc, BolError) or not isinstance(exc, OSError):
        return str(exc).strip() or type(exc).__name__
    what = getattr(exc, "bol_doing", None) or doing
    return os_error_sentence(exc, what)
