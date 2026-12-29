"""bol.javaedition — Minecraft: Java Edition, through Mojang's own launcher (#460).

Java Edition runs on Linux by itself, so nothing here goes near Wine, a
prefix, the engine, xodus or the checks made for them. Mojang publishes a
Linux launcher, and that is what PLAY starts: sign-in, the purchase check,
versions, skins and mods are its business, and this launcher neither asks
for an account nor holds one for it.

An official launcher already on this computer is used as it is: the
``minecraft-launcher`` command of Mojang's .deb and of the packages made
from it, or the com.mojang.Minecraft Flatpak. Otherwise PLAY fetches
Mojang's archive once, over HTTPS from Mojang's own host, and keeps the one
program it holds under this launcher's data folder. That program is a small
bootstrap: it downloads the launcher proper into ~/.minecraft and keeps
itself up to date, so its bytes may change once it has run, and no SHA-256
can be pinned for it. Mojang publishes none either. What is checked instead
is that the archive reads to its end (gzip carries a checksum of its own),
that it holds exactly that program, and that the program is a complete
x86-64 one. A copy that is missing, cut short, or that dies as it starts is
fetched again by the same PLAY.

Looked at on 2026-12-22: https://launcher.mojang.com/download/Minecraft.tar.gz
answers with 1.1 MB, no redirect; it holds minecraft-launcher/minecraft-launcher,
an x86-64 program for glibc that needs GTK 3. There is no build for ARM.

Inside Flatpak neither the host's launcher nor the host's ~/.minecraft can
be reached, so Mojang's launcher runs in this sandbox, with the options
Flathub's own package of it uses, and keeps its files in the .minecraft
folder of this application.

The bootstrap hands over to other processes, the game among them, and may
be gone long before the player is done. Each one inherits MARK from it, and
that is how a session is followed, and stopped by KILL.
"""
# SPDX-License-Identifier: MIT

import errno
import gzip
import os
import re
import shutil
import signal
import stat
import struct
import subprocess
import tarfile
import time
import zlib
from pathlib import Path

from . import hostarch
from .config import DATA, LOGS
from .i18n import tr
from .log import BolError, fixable, info, ok, warn
from .steamlaunch import in_flatpak
from .util import (
    download,
    download_said_plainly,
    install_lock,
    progress_step,
    remove_path,
)

ID = "java"
#: The launcher's entry for the edition, in the shape of config.MC_PRODUCTS.
#: No product, content id or package family: Java Edition is not in the
#: Microsoft Store's catalogue, and has no folder under games/.
EDITION = {
    "id": ID,
    "name": "Minecraft: Java Edition",
    "beta": False,
    "title": ID,
    "catalogue": "mojang",
    "short": "Java Edition",
    "exe": None,
    "xbox_live": False,
    "gameinput": False,
}
#: What stands for a version in the lists of builds: Mojang's launcher picks
#: the real one.
VERSION_TAG = "current"

URL = "https://launcher.mojang.com/download/Minecraft.tar.gz"
PROGRAM = "minecraft-launcher"
_MEMBER = f"{PROGRAM}/{PROGRAM}"
#: Many times what the program takes today, and small enough that a damaged
#: archive cannot fill the drive.
_MAX_BYTES = 64 << 20
FOLDER = DATA / "java-launcher"
LAUNCHER = FOLDER / PROGRAM
LOG = LOGS / "java-launcher.log"
#: The name of the fetch, for what shows its progress (util.progress_step).
STEP = "java-launcher"

FLATPAK_ID = "com.mojang.Minecraft"
#: Where Flatpak puts a command for each application, system and user.
FLATPAK_COMMANDS = (Path("/var/lib/flatpak/exports/bin"),
                    Path.home() / ".local/share/flatpak/exports/bin")
#: The loader every x86-64 glibc program names, which NixOS, Guix and musl
#: distributions do not have there.
LOADER = Path("/lib64/ld-linux-x86-64.so.2")

#: Set in the environment of Mojang's launcher; what it starts inherits it.
MARK = "BOL_JAVA_EDITION"
# What a session is made of. The launcher also opens the browser, which
# inherits the mark as well and is not the game's to keep alive or to stop.
_SESSION_PROGRAMS = frozenset({PROGRAM, "java", "javaw"})

#: A launcher that ends with an error this soon never opened.
FAILS_WITHIN_S = 10.0
#: How long it has to stay up to count as started.
STARTED_AFTER_S = 3.0
#: What KILL gives a process to close by itself.
STOP_GRACE_S = 5.0


class _Broken(BolError):
    """A file that is not Mojang's launcher, whole."""


class _Died(BolError):
    """Mojang's launcher ended as it started, for no reason known here."""


# ---------------------------------------------------------------- the edition

def is_java(edition):
    """Whether ``edition`` (an entry or an id) is Java Edition."""
    if isinstance(edition, dict):
        edition = edition.get("id")
    return str(edition or "").strip().lower() == ID


def chosen(settings):
    """Whether Java Edition is what ``play`` starts: the last game set up or
    played. It has no build folder, so it is not in ``game_dir``."""
    return is_java((settings or {}).get("mc_edition"))


def choose():
    """Make Java Edition the game ``play`` starts next. The build of
    Minecraft Bedrock in use stays where it is, for when that is chosen."""
    from .util import load_settings, save_settings
    settings = load_settings()
    if not chosen(settings):
        settings["mc_edition"] = ID
        save_settings(settings)


def version_entry():
    """The one entry Java Edition has in the lists of builds."""
    return {"version": VERSION_TAG, "urls": [], "source": "mojang",
            "installed": installed()}


# ------------------------------------------------------------- which launcher

def system_launcher(which=shutil.which):
    """The official launcher installed on this computer, or None."""
    found = which(PROGRAM)
    if found:
        return Path(found)
    if in_flatpak():
        return None     # the host's Flatpaks cannot be started from here
    for folder in FLATPAK_COMMANDS:
        command = Path(folder) / FLATPAK_ID
        if os.access(command, os.X_OK):
            return command
    return None


def installed():
    """Whether PLAY has nothing to fetch."""
    return system_launcher() is not None or _damage(LAUNCHER) is None


def problem():
    """Why Java Edition cannot be played on this computer, as a sentence for
    the player, or None when it can."""
    if system_launcher() is not None:
        return None
    if not hostarch.native():
        return tr("Mojang makes its Linux launcher for x86-64 computers "
                  "only, and this one is {machine}. Java Edition cannot be "
                  "played from here.",
                  machine=hostarch.machine() or "?")
    if not LOADER.exists():
        return _missing(LOADER)
    return None


def _missing(what):
    return tr("Mojang's launcher needs {what}, which this system does not "
              "have. Install it with the system's package manager, or "
              "install the Flatpak {flatpak}: PLAY then uses that one.",
              what=what, flatpak=FLATPAK_ID)


# ---------------------------------------------------------------- the program

def _damage(path):
    """What is wrong with ``path`` as a complete x86-64 program, or None.

    Read from the file's own tables: each part it says it has must be inside
    it, which a copy cut short fails whatever was cut.
    """
    try:
        with open(path, "rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            head = stream.read(64)
            if len(head) < 64 or head[:4] != b"\x7fELF":
                return "it is not a Linux program"
            if head[4:6] != b"\x02\x01" or \
                    struct.unpack_from("<H", head, 18)[0] != 62:
                return "it is not an x86-64 program"
            segments, sections = struct.unpack_from("<QQ", head, 32)
            entry, count = struct.unpack_from("<HH", head, 54)
            section, sections_count = struct.unpack_from("<HH", head, 58)
            if not count or entry < 56 or segments + entry * count > size \
                    or sections + section * sections_count > size:
                return "it is cut short"
            stream.seek(segments)
            table = stream.read(entry * count)
            for index in range(count):
                offset, _v, _p, held = struct.unpack_from(
                    "<QQQQ", table, index * entry + 8)
                if offset + held > size:
                    return "it is cut short"
    except (OSError, struct.error) as exc:
        return str(exc) or type(exc).__name__
    return None


def _unpack(archive, dest):
    """Take the program out of Mojang's ``archive`` and put it at ``dest``.

    Only the one file asked for is read, by its name, and written under a
    name of this function's own: nothing the archive says decides where
    anything goes.
    """
    staged = dest.with_name(f".{dest.name}.{os.getpid()}.new")
    try:
        with tarfile.open(archive, "r:gz") as tar:
            member = next((item for item in tar if item.isreg()
                           and item.name.removeprefix("./") == _MEMBER), None)
            if member is None:
                raise _Broken(f"it holds no {_MEMBER}")
            if member.size > _MAX_BYTES:
                raise _Broken(f"its {PROGRAM} is {member.size} bytes long")
            with tar.extractfile(member) as source, \
                    open(staged, "wb") as target:
                shutil.copyfileobj(source, target)
                target.flush()
                os.fsync(target.fileno())
            while tar.fileobj.read(1 << 16):
                pass        # to the end, where gzip's own checksum is
        damage = _damage(staged)
        if damage:
            raise _Broken(f"in its {PROGRAM}, {damage}")
        os.chmod(staged, 0o755)
        os.replace(staged, dest)
    except (tarfile.TarError, gzip.BadGzipFile, EOFError,
            zlib.error) as exc:
        raise _Broken(f"it cannot be unpacked: {exc}") from exc
    finally:
        staged.unlink(missing_ok=True)


def fetch(again=False):
    """Mojang's launcher in this launcher's data folder, fetched unless a
    sound copy is there already (or, with ``again``, whatever is there)."""
    with install_lock(FOLDER / ".lock"):
        damage = _damage(LAUNCHER)
        if damage is None and not again:
            if not os.access(LAUNCHER, os.X_OK):
                os.chmod(LAUNCHER, 0o755)
            return LAUNCHER
        if damage and LAUNCHER.exists():
            warn(f"The copy of Mojang's launcher here is damaged ({damage}); "
                 "fetching it again.")
        archive = FOLDER / "Minecraft.tar.gz"
        for last in (False, True):
            info("Fetching Mojang's launcher for Java Edition …")
            try:
                with progress_step(STEP), \
                        download_said_plainly("Mojang's launcher", URL):
                    download(URL, archive, "Mojang's launcher",
                             refuse_empty=True)
                _unpack(archive, LAUNCHER)
                break
            except _Broken as exc:
                warn(f"What Mojang's server sent is not its launcher: {exc}.")
                if last:
                    raise BolError(tr(
                        "What {host} sent is not Mojang's launcher. Try "
                        "again later.", host="launcher.mojang.com")) from exc
            finally:
                remove_path(archive)
        ok(f"Mojang's launcher is in {LAUNCHER}.")
        return LAUNCHER


def setup(force=False):
    """Have a launcher PLAY can start, and return it: the one installed on
    this computer, or else the copy kept here, fetched if need be."""
    why = problem()
    if why:
        raise fixable(BolError(why))
    program = system_launcher()
    if program is None:
        return fetch(again=force)
    info(f"Mojang's launcher is installed on this computer: {program}")
    return program


# ---------------------------------------------------------------- the session

def _name(pid, proc):
    """The program a process runs, by its command line."""
    try:
        words = (proc / str(pid) / "cmdline").read_bytes().split(b"\0")
    except OSError:
        return ""
    return os.path.basename(os.fsdecode(words[0]))


def running(proc=Path("/proc")):
    """The processes of a Java Edition session, whichever launcher window
    started it."""
    mark = os.fsencode(f"{MARK}=1")
    found = []
    try:
        entries = list(proc.iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            environ = (entry / "environ").read_bytes()
        except OSError:
            continue        # another user's, or gone
        if mark in environ.split(b"\0") and \
                _name(entry.name, proc) in _SESSION_PROGRAMS:
            found.append(int(entry.name))
    return sorted(found)


def _signal(pids, signum, kill=os.kill):
    for pid in pids:
        try:
            kill(pid, signum)
        except OSError:
            pass            # gone meanwhile


def stop(find=running, kill=os.kill, sleep=time.sleep,
         clock=time.monotonic):
    """Close Mojang's launcher and the game it started; how many processes
    that was. Each is asked first, and ended if it stays."""
    pids = find()
    _signal(pids, signal.SIGTERM, kill)
    deadline = clock() + STOP_GRACE_S
    left = pids
    while left and clock() < deadline:
        sleep(0.2)
        left = find()
    if left:
        _signal(left, getattr(signal, "SIGKILL", signal.SIGTERM), kill)
    return len(pids)


def _bring_forward(pids):
    from . import x11
    try:
        return x11.bring_instance_windows_forward(PROGRAM, pids)
    except Exception:  # noqa: BLE001 - Wayland, or no display to ask
        return 0


def _environment():
    """This process's environment, for a program that is not part of it."""
    env = dict(os.environ)
    # The certificates this launcher uses, which in the AppImage are files of
    # a mount that goes away with it. Mojang's launcher has its own way.
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE"):
        env.pop(name, None)
    env[MARK] = "1"
    return env


def _command(program):
    """How to start Mojang's launcher."""
    # Its windows are Chromium's. With some graphics cards the sign-in one
    # ends on an error Mojang's launcher does not catch: it opens empty and
    # goes away. Its Flathub package starts it this way for that reason
    # (flathub/com.mojang.Minecraft#176); #601 looks the same. The game is
    # another program and keeps the card.
    command = [str(program), "--disable-gpu"]
    if in_flatpak():
        # What com.mojang.Minecraft starts the same program with. Of this
        # sandbox's home only the application's own folder outlives it.
        data = os.environ.get("XDG_DATA_HOME") or \
            str(Path.home() / ".local/share")
        command += ["--workDir", str(Path(data).parent / ".minecraft")]
    return command


def _said():
    """The end of what Mojang's launcher wrote as it started."""
    try:
        return LOG.read_text(errors="replace")[-4000:].strip()
    except OSError:
        return ""


def _why_it_died(code):
    """The error for a launcher that ended with ``code`` as it started."""
    said = _said()
    if not in_flatpak():    # whose runtime has them all, and no installing
        library = re.search(
            r"error while loading shared libraries: ([^:\s]+)", said)
        if library:
            return fixable(BolError(_missing(library.group(1))))
        if code == 127:
            # NixOS has a loader that only says it runs no such program.
            return fixable(BolError(_missing(LOADER)))
    message = tr("Mojang's launcher closed as soon as it started (code "
                 "{code}).", code=code)
    last = "\n".join(said.splitlines()[-6:])
    return _Died(f"{message}\n\n{last}" if last else message)


def _start(program):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(LOG, "wb") as out:
            return subprocess.Popen(
                _command(program), env=_environment(),
                cwd=str(Path.home()), stdin=subprocess.DEVNULL, stdout=out,
                stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM) and \
                stat.S_IMODE(os.stat(program).st_mode) & 0o100:
            raise fixable(BolError(tr(
                "{folder} is on a drive that lets no program run, so "
                "Mojang's launcher cannot start from it. Install Mojang's "
                "launcher on this computer: PLAY then uses that one.",
                folder=Path(program).parent))) from exc
        if exc.errno == errno.ENOENT:
            # The kernel's answer when the program's loader is not there.
            raise fixable(BolError(_missing(LOADER))) from exc
        raise


def _follow(process, on_started, stopped, find, sleep, clock):
    """Stay until the session is over. ``process`` is None for one that was
    running already. Raises when the launcher died as it started."""
    began = clock()
    told = False
    stopping = False
    while True:
        code = process.poll() if process is not None else 0
        if code is not None and not find():
            break
        if not told and (process is None
                         or clock() - began >= STARTED_AFTER_S):
            told = True
            if on_started:
                on_started()
        if stopped and stopped() and not stopping:
            stopping = True
            stop(find, sleep=sleep, clock=clock)
            if process is not None and process.poll() is None:
                process.terminate()
        # While its first process is there, waiting for it costs nothing;
        # after that each look reads /proc.
        sleep(0.25 if code is None else 1.0)
    if code and not stopping and clock() - began < FAILS_WITHIN_S:
        raise _why_it_died(code)


def play(on_started=None, stopped=None, attach=False,
         find=running, sleep=time.sleep, clock=time.monotonic):
    """Start Mojang's launcher and return once it and its game are closed.

    ``on_started`` is called when it is up, ``stopped()`` answering True
    closes it. A session already running is brought to the front instead of
    being started twice: with ``attach`` it is then followed like one started
    here, which gives a window opened since its KILL button back, and
    without it playguard's AlreadyRunning is raised.
    """
    pids = find()
    if pids:
        _bring_forward(pids)
        message = tr("Minecraft: Java Edition is already running.")
        info(message)
        if not attach:
            from .playguard import AlreadyRunning
            raise AlreadyRunning(message)
        _follow(None, on_started, stopped, find, sleep, clock)
        return
    had = _damage(LAUNCHER) is None
    program = setup()
    ours = program == LAUNCHER
    if stopped and stopped():
        return
    info("Starting Mojang's launcher …")
    try:
        _follow(_start(program), on_started, stopped, find, sleep, clock)
    except _Died as exc:
        if not (ours and had):
            raise
        # The copy kept here from an earlier day: a new one settles whether
        # the copy was the trouble.
        warn(f"{exc}\nFetching Mojang's launcher again.")
        _follow(_start(fetch(again=True)), on_started, stopped, find, sleep,
                clock)
    ok("Mojang's launcher closed.")


def summary():
    """For ``doctor``: what PLAY starts for Java Edition."""
    found = system_launcher()
    if found is not None:
        return f"OK (Mojang's launcher, {found})"
    if not hostarch.native():
        return (f"not available (Mojang's launcher is x86-64 only, this is "
                f"{hostarch.machine() or 'another processor'})")
    if not LOADER.exists():
        return f"not available (no {LOADER})"
    if _damage(LAUNCHER) is None:
        return f"OK (Mojang's launcher, {LAUNCHER})"
    return "Mojang's launcher is fetched by PLAY"
