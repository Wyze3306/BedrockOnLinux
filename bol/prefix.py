"""bol.prefix — Wine prefix and umu lifecycle: boot, kill, reset, options."""
# SPDX-License-Identifier: MIT

import fcntl
import hashlib
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse
from contextlib import contextmanager
from pathlib import Path

from . import container, engine_arch, filelock, hwcaps, selinux
from .archive import safe_extract_tar
from .config import (
    CACHE,
    COMPAT,
    DATA,
    FLATPAK_APP_ID,
    GAMES,
    HOME,
    LOGS,
    PFX,
    UMU_ARCHIVE_SHA256,
    UMU_ASSET,
    UMU_DIR,
    UMU_REPO,
    UMU_RUN_SHA256,
    UMU_VERSION,
    WINE_UWP_PREFIX,
    WINEGDK_ARM64_BUILD_REV,
    WINEGDK_ARM64_OUT,
    WINEGDK_BUILD_REV,
    WINEGDK_OUT,
)
from .log import BolError, die, info, ok, warn
from .perfcheck import find_game_data_dirs, find_options_files
from .proton import proton_path
from .util import (
    NETWORK_FAILURE_REASONS,
    _pause,
    download,
    download_failure_reason,
    download_said_plainly,
    https_proxy_in_use,
    open_folders_inside,
    sha256_file,
    steam_app_id,
)
from .xdg_migration import is_flatpak

# Records the engine revision a managed prefix was last built/refreshed with,
# so an engine upgrade can refresh the prefix's cached Windows system DLLs
# instead of running the new runtime against a stale, mixed prefix.
ENGINE_REV_MARKER = ".bol-engine-rev"
# Which kind of engine (bol.engine_arch.X86_64 or ARM64EC) made the prefix:
# written when a wineboot completes it, and kept when another engine refreshes
# it later, which ENGINE_REV_MARKER follows (#442).
ENGINE_MAKER_MARKER = ".bol-engine-maker"

# Engine DLL directory -> prefix system directory it populates.
_MANAGED_RUNTIME_ARCH_DIRS = (
    ("files/lib/wine/x86_64-windows", "drive_c/windows/system32"),
    ("files/lib/wine/i386-windows", "drive_c/windows/syswow64"),
)
# The ARM64EC engine's system32 holds its ARM64X/ARM64EC builds, as Proton's
# script lays it out (host_pe_arch "aarch64-windows"). One prefix serves both
# engines -- the player's worlds and sign-in are in it -- so switching engines
# refreshes these from whichever runs, through the revision marker below.
_MANAGED_RUNTIME_ARCH_DIRS_ARM64 = (
    ("files/lib/wine/aarch64-windows", "drive_c/windows/system32"),
    ("files/lib/wine/i386-windows", "drive_c/windows/syswow64"),
)

# Where an ARM64EC Wine looks for the x86-64 emulator it loads into each
# process, and for the WoW64 one 32-bit code runs through: the default value
# of these keys names a DLL in system32 (Wine's ntdll load_arm64ec_module and
# wow64 get_cpu_dll_name). Upstream Wine's wine.inf registers Microsoft's
# xtajit64.dll and xtajit.dll there and never overwrites a value; Valve's
# Wine registers FEX-Emu's DLLs instead. Our WineGDK is upstream Wine, and a
# prefix the x86-64 engine made has neither, so the launcher writes FEX's.
FEX_WOW64_REGISTRY = (
    (r"Software\Microsoft\Wow64\amd64", "libarm64ecfex.dll"),
    (r"Software\Microsoft\Wow64\x86", "libwow64fex.dll"),
)


def _same_path(a, b):
    try:
        return Path(a).resolve(strict=False) == Path(b).resolve(strict=False)
    except (OSError, RuntimeError, TypeError, ValueError):
        return False


def managed_engine(engine):
    """The managed engine whose tree ``engine`` is, or None for any other.

    Which one follows from the path, not from the setting, so a prefix is
    refreshed for the engine it is really about to run on.
    """
    if engine is None:
        return None
    if _same_path(engine, WINEGDK_OUT):
        # The revision the tree says it is: the pinned one, or one chosen
        # in Settings (bol.engine_arch.chosen_rev).
        return engine_arch.x86_engine_at(WINEGDK_OUT, WINEGDK_BUILD_REV)
    if WINEGDK_ARM64_BUILD_REV and _same_path(engine, WINEGDK_ARM64_OUT):
        return engine_arch.Engine(engine_arch.ARM64EC, WINEGDK_ARM64_BUILD_REV,
                                  "", WINEGDK_ARM64_OUT)
    # GDK-Proton-CachyOS, or None. Its revision is its release, so the
    # prefix is refreshed when it is switched to, updated and left.
    from . import cachyos
    return cachyos.engine_at(engine)


def _runtime_arch_dirs(eng):
    if eng is not None and eng.arch == engine_arch.ARM64EC:
        return _MANAGED_RUNTIME_ARCH_DIRS_ARM64
    return _MANAGED_RUNTIME_ARCH_DIRS

# What PLAY said was "umu-launcher archive SHA-256 mismatch (expected
# <64 hex digits>, got <64 more>)": the two sums go to the log now.
_UMU_CHANGED = (
    "The umu-launcher download is not the file it should be: something "
    "between this computer and GitHub (a Wi-Fi sign-in page, a proxy or a "
    "filtering antivirus) changed it on the way. It was deleted, so PLAY "
    "downloads it again; if this keeps happening, sign in to the network in "
    "a web browser first.")


# How long one PLAY waits, in seconds, for a connection that went away in the
# middle of it to come back.
NETWORK_WAIT = 180


def ensure_umu(force=False):
    binp = UMU_DIR / "umu-run"
    if binp.is_file() and not force:
        try:
            if hashlib.sha256(binp.read_bytes()).hexdigest() == UMU_RUN_SHA256:
                return binp
        except OSError:
            pass
        warn("Installed umu-launcher is stale or modified; repairing it.")
    url = (f"https://github.com/{UMU_REPO}/releases/download/"
           f"{UMU_VERSION}/{UMU_ASSET}")
    pkg = CACHE / UMU_ASSET
    expected_archive_hash = UMU_ARCHIVE_SHA256.lower()
    actual_archive_hash = None
    if pkg.is_file():
        try:
            actual_archive_hash = hashlib.sha256(pkg.read_bytes()).hexdigest()
        except OSError:
            pass
    if actual_archive_hash != expected_archive_hash:
        pkg.unlink(missing_ok=True)
        info("Downloading umu-launcher …")
        # The engine has just come through this connection. Without a name
        # server every try fails at once, so all five were over in half a
        # minute, and PLAY with them (#549).
        # download() has another way to the file, which a network that only
        # refuses the first name leaves open.
        host = urllib.parse.urlsplit(url).hostname

        def found():
            return _server_found(host) or _server_found("api.github.com")

        if not found():
            _wait_for_network(NETWORK_WAIT, host, "umu-launcher", found)
        with download_said_plainly("umu-launcher, which starts the game,",
                                   url):
            download(url, pkg, "umu-launcher")
        actual_archive_hash = hashlib.sha256(pkg.read_bytes()).hexdigest()
    if actual_archive_hash != expected_archive_hash:
        pkg.unlink(missing_ok=True)
        warn("umu-launcher archive SHA-256 mismatch (expected %s, got %s)" %
             (expected_archive_hash, actual_archive_hash))
        raise BolError(_UMU_CHANGED)
    UMU_DIR.mkdir(parents=True, exist_ok=True)
    staging = None
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".umu-run-", dir=UMU_DIR)
    os.close(tmp_fd)
    tmp_bin = Path(tmp_name)
    try:
        staging = Path(tempfile.mkdtemp(
            prefix=".umu-extract-", dir=UMU_DIR.parent))
        with tarfile.open(pkg) as archive:
            safe_extract_tar(archive, staging)
        source = next((p for p in staging.rglob("umu-run")
                       if p.is_file()), None)
        if not source:
            die("umu-run missing from the package.")
        source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        if source_hash != UMU_RUN_SHA256:
            raise ValueError(
                "umu-run SHA-256 mismatch (expected %s, got %s)" %
                (UMU_RUN_SHA256, source_hash))
        shutil.copy2(source, tmp_bin)
        os.chmod(tmp_bin, 0o755)
        tmp_bin.replace(binp)
    finally:
        tmp_bin.unlink(missing_ok=True)
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
    ok("umu-launcher ready")
    return binp


def active_prefix():
    """Return the isolated app prefix or an explicit ``BOL_WINEPREFIX``."""
    override = os.environ.get("BOL_WINEPREFIX", "").strip()
    return Path(override).expanduser() if override else PFX


# How many profile locks this process holds right now, by lock file. flock()
# conflicts between two descriptors of one process as between two
# processes, and every process that asks has the file open while it asks,
# so this is how a launcher tells its own hold from someone else's.
_HELD = {}
_HELD_LOCK = threading.Lock()


def held_here(path=None):
    """Whether this process holds the lock at ``path`` (this profile's
    launch lock by default)."""
    path = Path(path) if path is not None else DATA / ".launch.lock"
    with _HELD_LOCK:
        return _HELD.get(path, 0) > 0


@contextmanager
def _counted(path):
    with _HELD_LOCK:
        _HELD[path] = _HELD.get(path, 0) + 1
    try:
        yield
    finally:
        with _HELD_LOCK:
            _HELD[path] -= 1


def _open_lock(path):
    """A descriptor on the lock file ``path``, made private to this user,
    where it can be locked (:func:`bol.filelock.lock_path`)."""
    where = filelock.lock_path(path)
    fd = os.open(where, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        os.chmod(where, 0o600)
    except BaseException:
        os.close(fd)
        raise
    return fd


def shared_lock_path():
    """The lock every profile takes on the shared game and engine files."""
    return GAMES.resolve(strict=False).parent / ".shared-assets.lock"


@contextmanager
def prefix_operation_lock(operation="modify the Wine prefix"):
    """Serialize prefix mutations for the complete game session.

    When the lock is held, whoever holds it is looked up (see
    :func:`profile_lock_holder`): a session nothing is left of but what the
    game's wrapper still waits on is ended here, and anything else is
    refused with what is really holding it (#412, #421, #428). A start of
    the game with no launcher window answers for itself meanwhile
    (:mod:`bol.windowless`), for the PLAY that finds the lock held (#597).
    """
    from . import windowless
    DATA.mkdir(parents=True, exist_ok=True)
    path = DATA / ".launch.lock"
    fd = _open_lock(path)
    try:
        try:
            filelock.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, path)
        except BlockingIOError as exc:
            try:
                problem = profile_session_problem(operation, path=path)
            except Exception:  # noqa: BLE001 - the refusal must still come
                problem = busy_message(operation)
            try:
                if problem is not None:
                    raise BlockingIOError
                filelock.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, path)
            except BlockingIOError:
                raise BolError(problem or busy_message(operation)) from exc
        with _counted(path), windowless.answering(path.parent):
            yield fd
    finally:
        # Closing releases the lock when this is the last reference. PLAY
        # passes the descriptor to UMU, so an unexpected launcher exit does
        # not unlock setup/repair while the game wrapper is still alive.
        os.close(fd)


@contextmanager
def shared_assets_lock(operation, exclusive):
    """Coordinate shared game and engine assets across isolated profiles."""
    try:
        shared_root = GAMES.resolve(strict=False).parent
        shared_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BolError(
            f"Cannot locate the shared game-data root for {operation}: {exc}"
        ) from exc
    path = shared_root / ".shared-assets.lock"
    fd = _open_lock(path)
    try:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            filelock.flock(fd, mode | fcntl.LOCK_NB, path)
        except BlockingIOError as exc:
            try:
                ended = end_orphaned_sessions(path)
            except Exception:  # noqa: BLE001 - the refusal must still come
                ended = False
            try:
                if not ended:
                    raise BlockingIOError
                filelock.flock(fd, mode | fcntl.LOCK_NB, path)
            except BlockingIOError:
                raise BolError(shared_holder_message(operation, path)) \
                    from exc
        with _counted(path):
            yield fd
    finally:
        # Do not issue LOCK_UN: an inherited descriptor held by the game
        # wrapper must keep this shared-assets lock alive if Python crashes.
        os.close(fd)


@contextmanager
def build_install_lock(operation="install Minecraft"):
    """Serialize standalone build downloads across profiles without blocking
    running games.

    Running games hold ``shared_assets_lock(exclusive=False)``; standalone
    build installs take that same shared lock plus this exclusive download
    lock so a player can download another version into its own folder while
    playing, while still preventing two concurrent downloads from colliding
    on ``store-download.log`` or ``prune_unfinished_downloads``.
    """
    try:
        shared_root = GAMES.resolve(strict=False).parent
        shared_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BolError(
            f"Cannot locate the shared game-data root for {operation}: {exc}"
        ) from exc
    path = shared_root / ".build-install.lock"
    fd = _open_lock(path)
    try:
        try:
            filelock.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, path)
        except BlockingIOError as exc:
            from .i18n import tr  # noqa: PLC0415
            raise BolError(tr(
                "Another Minecraft build download is already in progress. "
                "Wait for it to finish, then try again."
            )) from exc
        with _counted(path):
            yield fd
    finally:
        os.close(fd)


def shared_assets_holder():
    """Who holds the shared files right now: None, "games" or "update".

    "games" is one or more games sharing them, which a game of an installed
    build can start beside. "update" is a hold nobody can share: an
    installation, an update or a repair, or a game still writing what it
    needs before it lets others in.

    A probe, not a lock: it takes each lock and lets go of it at once. A
    launch that skips setup on its answer still goes through
    :func:`launch_lock`, which settles any race with the real locks.
    """
    path = shared_lock_path()
    try:
        fd = os.open(filelock.lock_path(path), os.O_RDWR)
    except OSError:
        return None
    try:
        try:
            filelock.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, path)
            return None
        except BlockingIOError:
            pass
        try:
            filelock.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB, path)
            return "games"
        except BlockingIOError:
            return "update"
    finally:
        os.close(fd)


def shared_assets_busy():
    """Whether a game or an installation holds the shared files right now."""
    return shared_assets_holder() is not None


def profile_busy():
    """Whether this profile is installing, repairing or playing right now.

    The same probe on the profile's own lock (:func:`prefix_operation_lock`).
    An installation started from the Installations page holds it for the
    whole download, and a PLAY in the meantime used to be told that "other
    games" were running when there were none (#412).
    """
    return _lock_busy(DATA / ".launch.lock")


def _lock_busy(path):
    try:
        fd = os.open(filelock.lock_path(path), os.O_RDWR)
    except OSError:
        return False
    try:
        filelock.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, path)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)
    return False


def busy_message(operation):
    """What a held profile lock is said as when nothing more is known."""
    return (f"Cannot {operation}: another BedrockOnLinux setup, repair, or "
            "game session is already in progress. Close Minecraft or use "
            "'Force stop Minecraft' before trying again.")


def lock_holders(path, proc=Path("/proc")):
    """PIDs of the processes that have ``path`` open, this one included.

    flock() records no owner, and the lock belongs to every process that
    shares the open file -- the launcher and, once the game starts, the
    wrapper it hands its descriptors to (pass_fds), which outlives a
    launcher that crashes or is closed. So the holders are found the way
    fuser finds them, by the descriptors each process has open. Only this
    user's processes can be read, which are the only ones that open it.
    """
    return _having_open(filelock.lock_path(path), proc)


def _having_open(path, proc=Path("/proc")):
    """The processes of this account that have ``path`` open."""
    try:
        wanted = os.stat(path)
    except OSError:
        return []
    key = (wanted.st_dev, wanted.st_ino)
    found = []
    try:
        pids = [entry for entry in os.listdir(proc) if entry.isdigit()]
    except OSError:
        return []
    for pid in pids:
        fd_dir = Path(proc) / pid / "fd"
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                st = os.stat(fd_dir / fd)
            except OSError:
                continue
            if (st.st_dev, st.st_ino) == key:
                found.append(int(pid))
                break
    return sorted(found)


# What runs in a prefix besides the game: Wine's own services, Proton's
# steam.exe shim, and what the game leaves behind (bol.leftovers). Any
# other Windows program found there is taken for a game, so that nothing
# is ever stopped from under a player. A Linux process (umu-run, the
# runtime's container, wineserver, Wine's loaders) has no ".exe" image.
_NOT_A_GAME = frozenset({
    "conhost.exe", "explorer.exe", "plugplay.exe", "rpcss.exe",
    "rundll32.exe", "services.exe", "start.exe", "steam.exe",
    "svchost.exe", "tabtip.exe", "winedevice.exe", "wineboot.exe",
    "winemenubuilder.exe", "xalia.exe", "microsoftedgeupdate.exe",
    "msedgewebview2.exe", "crashlogger.exe",
})


def _argv0_executable(argv0: str) -> str:
    """The executable path from a Linux or Wine argv[0], without arguments.

    Wine may put a Windows command line (``exe /arg ...``) in argv[0] as a
    single NUL-terminated string, optionally quoting the executable path.
    """
    text = argv0.strip()
    if not text:
        return ""
    if text.startswith('"'):
        end = text.find('"', 1)
        if end > 1:
            return text[1:end]
    match = re.search(r"\.exe(?=\s)", text, re.IGNORECASE)
    if match:
        return text[:match.end()]
    return text


def _process_path(pid, proc=Path("/proc")):
    """A process's executable path from argv[0], lower-case, Windows separators."""
    try:
        argv0 = (Path(proc) / str(pid) / "cmdline").read_bytes().split(
            b"\0", 1)[0]
    except OSError:
        return ""
    exe = _argv0_executable(argv0.decode("utf-8", "replace"))
    return exe.replace("/", "\\").strip().lower()


def _process_image(pid, proc=Path("/proc")):
    """Lower-case file name of a process's argv[0], Windows paths included."""
    return _process_path(pid, proc).rsplit("\\", 1)[-1]


# Wine starts the programs of its own Windows directory from there: they
# are Wine's (or, in wine-uwp's prefix, the Windows files it borrows), never
# a game, whatever they are called.
_SYSTEM_DIR = "c:\\windows\\"


def _game_images(pids, image=_process_image, path=_process_path):
    """The game programs among ``pids``, by the program each one is.

    By argv[0], never by the whole command line: the umu-run wrapper names
    the game as an argument, and would read as the game itself for as long
    as it waits on what the game left behind.
    """
    games = []
    for pid in pids:
        name = image(pid)
        if not name.endswith(".exe") or name in _NOT_A_GAME:
            continue
        if path(pid).startswith(_SYSTEM_DIR):
            continue
        games.append(name)
    return games


def _session_prefixes():
    prefixes = [active_prefix()]
    if WINE_UWP_PREFIX.is_dir():
        prefixes.append(WINE_UWP_PREFIX)
    return prefixes


def _environ_prefix(pid, proc=Path("/proc")):
    """The WINEPREFIX a process was started with, or None."""
    try:
        environ = (Path(proc) / str(pid) / "environ").read_bytes()
    except OSError:
        return None
    for entry in environ.split(b"\0"):
        if entry.startswith(b"WINEPREFIX="):
            value = os.fsdecode(entry[len(b"WINEPREFIX="):]).rstrip("/")
            return Path(value) if value else None
    return None


def _managed_prefix(pfx):
    """Whether ``pfx`` is a prefix a BedrockOnLinux profile runs games in:
    this profile's, or another profile's <data>/compatdata/pfx or
    <data>/wine-uwp-prefix beside that profile's own launch lock."""
    pfx = Path(pfx)
    if any(_same_path(pfx, mine) for mine in _session_prefixes()):
        return True
    if pfx.name == "pfx" and pfx.parent.name == "compatdata":
        data = pfx.parent.parent
    elif pfx.name == "wine-uwp-prefix":
        data = pfx.parent
    else:
        return False
    return filelock.lock_path(data / ".launch.lock").is_file()


def _wrapper_like(pid, proc=Path("/proc")):
    """Whether a process is the game's wrapper or part of its Wine session,
    never a launcher: umu-run, Gamescope, the runtime's container, Wine
    and its Windows programs. A launcher started where WINEPREFIX happens
    to be exported must not read as a session to end."""
    try:
        argv = (Path(proc) / str(pid) / "cmdline").read_bytes()
    except OSError:
        return False
    if any(mark in argv for mark in (b"umu-run", b"umu_run", b"gamescope",
                                     b"pressure-vessel", b"proton")):
        return True
    image = _process_image(pid, proc)
    return image.endswith(".exe") or image.startswith("wine")


def lock_holder(path, mine=None, holders=None, scan=None, image=None,
                prefix_of=None, wrapper=None):
    """Who holds the lock file at ``path``: (kind, pids, prefixes).

    ``kind`` is one of

    - "self": this launcher, installing, repairing or playing;
    - "launcher": another BedrockOnLinux process (a second window, a
      shortcut's ``bol play``, a ``bol setup``, another profile's launcher);
    - "game": a game's wrapper whose launcher has gone, the game still up;
    - "leftover": that wrapper with the game gone. Proton's wrapper waits
      for every process in the prefix, and the WebView2 updater the game
      leaves behind never exits under Wine; the launcher closes it
      (bol.leftovers), but a launcher that crashed or was closed while the
      game ran is not there to. Both locks then stayed held until a reboot,
      with nothing on screen (#412, #421, #428, #430, #432, #435);
    - "unknown": nothing could be seen holding it.

    ``pids`` are the processes concerned; ``prefixes`` the Wine prefixes
    the wrappers run in. A wrapper is told by the prefix it was started
    with, which has to be one a BedrockOnLinux profile runs games in.
    """
    path = Path(path)
    if (held_here(path) if mine is None else mine):
        return ("self", [os.getpid()], [])
    holders = lock_holders(path) if holders is None else list(holders)
    # This process has the file open to ask, which is no hold.
    holders = [pid for pid in holders if pid != os.getpid()]
    if not holders:
        return ("unknown", [], [])
    scan = scan or prefix_processes
    image = image or _process_image
    prefix_of = prefix_of or _environ_prefix
    wrapper = wrapper or _wrapper_like
    wrappers = {}
    for pid in holders:
        pfx = prefix_of(pid)
        if pfx is not None and _managed_prefix(pfx) and wrapper(pid):
            wrappers[pid] = pfx
    others = [pid for pid in holders if pid not in wrappers]
    if others:
        return ("launcher", others, [])
    prefixes = list(dict.fromkeys(wrappers.values()))
    in_prefixes = []
    for pfx in prefixes:
        try:
            in_prefixes += scan(pfx)
        except Exception:
            # What cannot be looked at may be a game: never end it.
            return ("game", list(wrappers), prefixes)
    if _game_images(in_prefixes, image):
        return ("game", list(wrappers), prefixes)
    return ("leftover", list(wrappers), prefixes)


def _process_started(pid, proc=Path("/proc")):
    """When a process started, in seconds since the epoch, or None."""
    try:
        stat = (Path(proc) / str(pid) / "stat").read_text()
        # The command name may hold spaces and parentheses itself.
        ticks = int(stat.rsplit(")", 1)[1].split()[19])
        for line in (Path(proc) / "stat").read_text().splitlines():
            if line.startswith("btime "):
                return int(line.split()[1]) + ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        pass
    return None


def _launcher_description(pid, proc=Path("/proc")):
    """What another launcher process was started from, and when.

    A PID alone did not let the player of #478 and #479 find the launcher
    holding the locks: an older BedrockOnLinux, it seems, still downloading
    Minecraft hours later, which the window hand-over of newer ones cannot
    reach. "" when /proc shows nothing of it.
    """
    base = Path(proc) / str(pid)
    said = []
    try:
        environ = (base / "environ").read_bytes().split(b"\0")
    except OSError:
        environ = []
    appimage = next((entry[len(b"APPIMAGE="):] for entry in environ
                     if entry.startswith(b"APPIMAGE=")), b"")
    if appimage:
        said.append(os.fsdecode(appimage).rstrip("/").rsplit("/", 1)[-1])
    else:
        try:
            argv = (base / "cmdline").read_bytes().split(b"\0")
        except OSError:
            argv = []
        words = [os.fsdecode(arg).rsplit("/", 1)[-1] for arg in argv if arg]
        if words and words[0].startswith("python"):
            words = [word for word in words[1:] if not word.startswith("-")]
        if words:
            said.append(" ".join(words[:2])[:80])
    started = _process_started(pid, proc)
    if started is not None:
        when = time.localtime(started)
        if when[:3] == time.localtime()[:3]:
            said.append(time.strftime("started at %H:%M", when))
        else:
            said.append(time.strftime("started on %Y-%m-%d at %H:%M", when))
    return ", ".join(said)


def _launcher_label(pids):
    """The holder as the player can find it, as in
    PID 5878: BedrockOnLinux-2.3.1-x86_64.AppImage, started at 13:46

    Without its PID in a Flatpak, where it is the sandbox's own: outside, it
    is another program's.
    """
    if is_flatpak():
        described = _launcher_description(pids[0]) if len(pids) == 1 else ""
        return described or "in this Flatpak"
    who = ", ".join(str(pid) for pid in pids)
    if len(pids) == 1:
        described = _launcher_description(pids[0])
        if described:
            return f"PID {who}: {described}"
    return f"PID {who}"


def _end_it_advice(pids):
    if is_flatpak():
        return ("If none of its windows is open, end it with "
                f"'{_FLATPAK_KILL}' in a terminal, which closes this window "
                "too.")
    return ("If none of its windows is open, end it with 'kill "
            f"{' '.join(str(pid) for pid in pids)}' in a terminal.")


# Ends every sandbox of the launcher, from outside them.
_FLATPAK_KILL = f"flatpak kill {FLATPAK_APP_ID}"


def unseen_session_message(operation):
    """What a lock held by another Flatpak sandbox is said as, when nothing
    there answers for it: a session of a launcher from before
    :mod:`bol.sessionkeeper`, or one that no longer runs properly. 'Force
    stop Minecraft' reaches no other sandbox, so it is no way out here."""
    return (f"Cannot {operation}: a BedrockOnLinux started earlier still has "
            "this profile open, in a Flatpak sandbox this window cannot see "
            "into. Close Minecraft, or the other BedrockOnLinux window, if "
            "one is open. If there is none, run "
            f"'{_FLATPAK_KILL}' in a terminal, which closes this window too, "
            "then open BedrockOnLinux again.")


def profile_lock_holder(path=None, **probes):
    """Who holds this profile's launch lock (see :func:`lock_holder`)."""
    path = Path(path) if path is not None else DATA / ".launch.lock"
    return lock_holder(path, **probes)


def end_leftover_session(prefixes, stop=None):
    """Stop a session nothing is left of but what its game left in Wine,
    as 'Force stop Minecraft' would. None once done, else why not."""
    names = set()
    for pfx in prefixes:
        try:
            names.update(_process_image(pid) for pid in
                         prefix_processes(pfx))
        except Exception:
            continue
    names = sorted(name for name in names if name.endswith(".exe")) \
        or ["the game's wrapper"]
    try:
        for pfx in prefixes:
            (stop or stop_prefix_procs)(pfx)
    except BolError as exc:
        return str(exc)
    warn("Minecraft had closed, but what it left running in Wine "
         f"({', '.join(names[:6])}) still held its session: the "
         "launcher that started it stopped while it ran, and was not "
         "there to close them. Stopped them, so this can go ahead.")
    return None


def _parent(pid, proc=Path("/proc")):
    try:
        line = (Path(proc) / str(pid) / "stat").read_text(errors="replace")
        return int(line.rpartition(")")[2].split()[1])
    except (OSError, ValueError, IndexError):
        return None


def end_orphaned_sessions(path, holders=None, scan=None, image=None,
                          prefix_of=None, wrapper=None, parent=None,
                          stop=None):
    """End every session holding ``path`` that nothing is left of but
    what its game left in Wine, whichever profile it was. True if any was.

    The shared files' lock is held by every profile's session, so a
    wrapper whose launcher crashed or was closed while the game ran kept
    them held for every profile: an installation was refused as if games
    were running (#430), and a launch joining them could be refused on
    the profile's own lock (#432, #435). A wrapper is an orphan when no
    launcher holding the lock is among its parents; a prefix with a game
    program in it is never touched.
    """
    path = Path(path)
    holders = lock_holders(path) if holders is None else list(holders)
    holders = [pid for pid in holders if pid != os.getpid()]
    scan = scan or prefix_processes
    image = image or _process_image
    prefix_of = prefix_of or _environ_prefix
    wrapper = wrapper or _wrapper_like
    parent = parent or _parent
    wrappers = {}
    for pid in holders:
        pfx = prefix_of(pid)
        if pfx is not None and _managed_prefix(pfx) and wrapper(pid):
            wrappers[pid] = pfx
    launchers = {pid for pid in holders if pid not in wrappers}
    live = set()
    for pid in wrappers:
        seen, up = 0, parent(pid)
        while up and up > 1 and seen < 32:
            if up in launchers:
                live.add(wrappers[pid])
                break
            up, seen = parent(up), seen + 1
    ended = False
    for pfx in dict.fromkeys(wrappers.values()):
        if pfx in live:
            continue
        try:
            if _game_images(scan(pfx), image):
                continue
        except Exception:
            continue
        if end_leftover_session([pfx], stop) is None:
            ended = True
    return ended


def shared_holder_message(operation, path=None):
    """Why the shared game files cannot be had, with who holds them."""
    path = Path(path) if path is not None else shared_lock_path()
    generic = (f"Cannot {operation}: shared Minecraft files are in use by "
               "another BedrockOnLinux profile or are being updated.")
    try:
        kind, pids, _prefixes = lock_holder(path)
    except Exception:  # noqa: BLE001 - say what is known
        return generic
    if kind == "self":
        return (f"Cannot {operation}: shared Minecraft files are in use by "
                "a game, an installation or an update of this launcher. "
                "Wait for it to finish, or close the game, then try again.")
    if kind == "launcher":
        return (f"Cannot {operation}: shared Minecraft files are in use by "
                f"another BedrockOnLinux window or command "
                f"({_launcher_label(pids)}), which is installing, updating or "
                "playing Minecraft. Wait for it to finish, or close it, then "
                f"try again. {_end_it_advice(pids)}")
    if kind == "game":
        return (f"Cannot {operation}: shared Minecraft files are in use by "
                "a Minecraft still running from a launcher that has since "
                "closed. Close the game, or use 'Force stop Minecraft', then "
                "try again.")
    return generic


def _game_running_in_prefixes(scan=None, image=None):
    scan = scan or prefix_processes
    pids = []
    for pfx in _session_prefixes():
        try:
            pids += scan(pfx)
        except Exception:
            continue
    return bool(_game_images(pids, image or _process_image))


def _settled_elsewhere(operation, busy):
    from . import sessionkeeper
    return sessionkeeper.settle(operation, busy)


def _other_window_shown(ask=None):
    """Whether a launcher window open for this profile, in another process,
    was asked to come to the front and did."""
    if ask is None:
        from .launcherwindow import ask_to_show
        ask = ask_to_show
    try:
        return ask() == "shown"
    except Exception:  # noqa: BLE001 - only a better message is lost
        return False


def profile_session_problem(operation="start Minecraft", path=None,
                            holder=None, stop=None, running=None,
                            show_window=None, elsewhere=None):
    """Why this profile cannot be locked now, or None when it can.

    A session that has ended but is still held by what its game left behind
    is ended here, as 'Force stop Minecraft' would, and None is returned:
    nothing of the game is running, and no launcher is waiting on it. Every
    other holder is named, with the way out that fits it. A launcher window
    of this profile that is busy with it is brought to the front, where
    the player sees what it is doing: in a Flatpak it is the only way to
    find it, as each sandbox sees no other's processes (#440). A game's
    session in another sandbox is settled by the keeper that runs beside it
    (:mod:`bol.sessionkeeper`, #580).
    """
    path = Path(path) if path is not None else DATA / ".launch.lock"
    if not _lock_busy(path):
        return None
    kind, pids, prefixes = (holder or profile_lock_holder)(path)
    if kind == "leftover":
        failed = end_leftover_session(prefixes, stop)
        if failed:
            return (f"Cannot {operation}: Minecraft has closed, but what it "
                    "left running in Wine still holds its session and could "
                    f"not be stopped ({failed}). Use 'Force stop Minecraft', "
                    "then try again.")
        return None
    if kind == "unknown":
        settled = (elsewhere or _settled_elsewhere)(
            operation, lambda: _lock_busy(path))
        if settled is not None:
            return settled[1]
    game = (running or _game_running_in_prefixes)()
    if kind == "self":
        if game:
            return (f"Cannot {operation}: Minecraft is running from this "
                    "launcher. Close it, or use 'Force stop Minecraft', then "
                    "try again.")
        return (f"Cannot {operation}: this launcher is still installing, "
                "updating, repairing or starting Minecraft (a download on "
                "the Installations page counts). Wait for it to finish, or "
                "cancel it, then try again.")
    if kind in ("launcher", "unknown") and not game and \
            _other_window_shown(show_window):
        return (f"Cannot {operation}: BedrockOnLinux is open for this "
                "profile in another window, which is installing, updating or "
                "repairing Minecraft right now. That window was brought to "
                "the front: follow it there, and PLAY once it is done.")
    if kind == "launcher":
        label = _launcher_label(pids)
        if game:
            return (f"Cannot {operation}: Minecraft is running, started by "
                    f"another BedrockOnLinux window or command ({label}). "
                    "Close it, or use 'Force stop Minecraft', then try "
                    "again.")
        return (f"Cannot {operation}: another BedrockOnLinux window or "
                f"command ({label}) is installing, updating or repairing "
                "Minecraft for this profile. Wait for it to finish, or "
                f"close it, then try again. {_end_it_advice(pids)}")
    if kind == "game":
        return (f"Cannot {operation}: Minecraft is still running, from a "
                "launcher that has since closed. Close the game, or use "
                "'Force stop Minecraft', then try again.")
    if is_flatpak():
        return unseen_session_message(operation)
    return busy_message(operation)


# How long a launch waits for the shared files while another profile's launch
# prepares them. Preparing takes a few seconds; an installation or an update
# holds them for minutes, and is not waited for.
SHARED_FILES_WAIT_S = 90.0


class SessionLocks(tuple):
    """The (shared-assets, prefix) lock descriptors of one game session.

    A tuple, because that is what the game wrapper inherits. ``sole`` says
    whether the shared game and engine files are this session's alone -- no
    other profile is playing -- and so whether it may still write to them.
    """

    def __new__(cls, fds, sole=True):
        locks = super().__new__(cls, fds)
        locks.sole = sole
        return locks

    def share(self):
        """Let other profiles start beside this one, from now on.

        Called once everything this session writes to the shared files is
        written. An installation or an update still needs them exclusively
        and keeps being refused while any game runs.
        """
        if self.sole and self:
            filelock.flock(self[0], fcntl.LOCK_SH)


@contextmanager
def _joinable_shared_assets_lock(operation, wait=SHARED_FILES_WAIT_S):
    """The shared-assets lock for a game: alone if it can be, else beside
    the games already running. Yields (descriptor, sole)."""
    sleep, clock = time.sleep, time.monotonic
    try:
        shared_root = GAMES.resolve(strict=False).parent
        shared_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BolError(
            f"Cannot locate the shared game-data root for {operation}: {exc}"
        ) from exc
    path = shared_root / ".shared-assets.lock"
    fd = _open_lock(path)
    try:
        deadline = clock() + max(0.0, wait)
        announced = False
        looked = False
        while True:
            try:
                filelock.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, path)
                sole = True
                break
            except BlockingIOError:
                pass
            try:
                filelock.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB, path)
                sole = False
                break
            except BlockingIOError as exc:
                if not looked:
                    # A session whose launcher is gone is not "another
                    # profile preparing the files", and is not waited for.
                    looked = True
                    try:
                        if end_orphaned_sessions(path):
                            continue
                    except Exception:  # noqa: BLE001 - wait as before
                        pass
                if clock() >= deadline:
                    raise BolError(
                        shared_holder_message(operation, path)) from exc
            if not announced:
                announced = True
                info("Another profile is preparing the shared game files; "
                     "waiting for it …")
            sleep(0.25)
        with _counted(path):
            yield fd, sole
    finally:
        # As in shared_assets_lock: never LOCK_UN, the wrapper may hold it.
        os.close(fd)


@contextmanager
def launch_lock(join=False):
    """Serialize PLAY with setup/repair and without stale crash locks.

    By default nothing else may hold the shared game and engine files, which
    is what the doctor's acknowledgement needs. With ``join``, a game may
    start beside the games other profiles are running: the prefix lock is
    still this profile's alone, and the shared files are held together with
    those sessions (see :class:`SessionLocks`).
    """
    if not join:
        with shared_assets_lock(
                "start Minecraft", exclusive=True) as shared_fd, \
                prefix_operation_lock("start Minecraft") as prefix_fd:
            yield SessionLocks((shared_fd, prefix_fd))
        return
    # The profile's own lock first: a second PLAY in the same profile is
    # refused at once instead of after waiting for the shared files.
    with prefix_operation_lock("start Minecraft") as prefix_fd, \
            _joinable_shared_assets_lock("start Minecraft") as shared:
        shared_fd, sole = shared
        yield SessionLocks((shared_fd, prefix_fd), sole)


def _remove_empty_steam_dir(steam):
    """Take back the empty ~/.steam/steam that earlier launchers created.

    Steam's bootstrapper needs that path to be a symlink to its data
    directory. With a real directory in the way, every Steam installed
    afterwards fails with "Couldn't set up Steam data" (#265). Proton only
    ever read from the one the launcher made, so it is still empty, and that
    is what keeps this safe: rmdir refuses a directory holding any entry, so
    a real Steam installation is never touched.
    """
    if steam.is_symlink():
        return
    for path in (steam, steam.parent):
        try:
            path.rmdir()
        except OSError:
            return


def steam_compat_dir():
    """Return a writable Steam compatibility directory for UMU/Proton.

    Proton only reads the Steam client from it, so a Steam installation that
    is really there is handed over as it is. Everything else gets app-owned
    storage: Flatpak cannot follow Steam Deck's host symlink, and a
    ~/.steam/steam created on a host without Steam breaks the Steam installed
    after it (#265).
    """
    if "FLATPAK_ID" not in os.environ and not Path("/.flatpak-info").exists():
        steam = HOME / ".steam/steam"
        _remove_empty_steam_dir(steam)
        if steam.is_dir():
            return steam
    fallback = DATA / "steamcompat"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _prepare_managed_prefix_layout(prefix):
    """Remove the obsolete managed-prefix symlink without following it, and
    the Wine prefix an earlier ARM engine run made inside the prefix."""
    if prefix != PFX:
        return
    COMPAT.mkdir(parents=True, exist_ok=True)
    if PFX.is_symlink():
        PFX.unlink()
        for junk in ("pfx.lock", "version", "tracked_files", "config_info"):
            (COMPAT / junk).unlink(missing_ok=True)
    _set_aside_nested_prefix(PFX)


# Proton makes its Wine prefix in <STEAM_COMPAT_DATA_PATH>/pfx/. umu-launcher
# hands it the prefix itself, with this name in it linked to "." (see
# _proton_prefix_layout), so that Wine prefix is the prefix.
_PROTON_PFX_LINK = "pfx"
# Proton's record of that Wine prefix, kept in <STEAM_COMPAT_DATA_PATH>
# beside it. Proton reads it to tell whether the prefix is new and up to
# date (setup_prefix, upgrade_pfx).
_PROTON_PREFIX_RECORD = ("version", "config_info", "tracked_files")
# Beside COMPAT, where Repair, which deletes COMPAT, cannot reach it.
_NESTED_KEPT = "compatdata-pfx-nested-"


def _set_aside_nested_prefix(prefix):
    """Take out of the profile's prefix the Wine prefix Proton made in it.

    The ARM engine's direct runner of 3.0.1 and 3.0.2 gave Proton the prefix
    without umu's pfx link, so Proton made a pfx directory there and a whole
    Wine prefix inside it, one folder deeper than the launcher looks: setup
    stopped on "the prefix has no valid system.reg, user.reg and system32"
    (#515, #455). umu leaves a real directory of that name in place, so the
    x86-64 engine went on making its prefix in there too. The game never ran
    in it, since setup stopped first: it is deleted, and Wine makes the
    prefix where it belongs at the next run. One that holds Minecraft's
    folders all the same is not the launcher's to delete: it is moved beside
    the compatibility tree, and named. Either way Proton's record of it goes
    too (_forget_proton_prefix_record). Nothing is done while a process uses
    the prefix. Returns whether the nested prefix was taken out.
    """
    prefix = Path(prefix)
    nested = prefix / _PROTON_PFX_LINK
    if nested.is_symlink() or not nested.is_dir():
        return False
    if prefix_processes(prefix):
        return False
    try:
        holds_game_data = bool(_game_data_folders(nested))
    except (OSError, RuntimeError):
        return False
    # The profile's prefix is COMPAT/pfx: beside COMPAT is its parent's.
    beside = prefix.parent.parent
    if holds_game_data:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = beside / f"{_NESTED_KEPT}{stamp}"
        serial = 1
        while target.exists() or target.is_symlink():
            serial += 1
            target = beside / f"{_NESTED_KEPT}{stamp}-{serial}"
        try:
            os.rename(nested, target)
        except OSError as exc:
            warn("A second Wine prefix was made inside this one, in "
                 f"{nested}, and Wine cannot use it there; it holds Minecraft "
                 "worlds or settings and could not be moved aside "
                 f"({exc.strerror or exc}).")
            return False
        _forget_proton_prefix_record(prefix)
        warn(f"A second Wine prefix was made inside this one, in {nested}, "
             "where Wine cannot use it. It holds Minecraft worlds or "
             f"settings, so it was moved to {target}: copy what you need "
             "from it, then delete it. Wine makes the prefix again where it "
             "belongs.")
        return True
    # A rename first, so that a delete cut short leaves no pfx directory for
    # Proton to use, only a leftover the next Repair deletes.
    try:
        leftover = Path(tempfile.mkdtemp(prefix=_REPAIR_LEFTOVER, dir=beside))
    except OSError:
        leftover = None
    try:
        if leftover is not None:
            try:
                # Laid out as a repair leftover: <leftover>/pfx.
                os.rename(nested, leftover / prefix.name)
            except OSError:
                leftover.rmdir()
                leftover = None
        if leftover is None:
            shutil.rmtree(nested)
    except OSError as exc:
        warn(f"A second Wine prefix was made inside this one, in {nested}, "
             f"and it could not be removed ({exc.strerror or exc}); Wine "
             "cannot complete the prefix while it is there.")
        return False
    if leftover is not None:
        shutil.rmtree(leftover, ignore_errors=True)
    _forget_proton_prefix_record(prefix)
    info(f"Removed the second Wine prefix made inside this one ({nested}); "
         "Wine makes the prefix again where it belongs.")
    return True


def _forget_proton_prefix_record(prefix):
    """Delete Proton's record of the nested prefix just taken out. Left in
    place, it would describe the prefix Proton is about to make as the one
    it made before: Proton would skip the DLL setup it runs after a change
    (update_builtin_libs) and, after an engine downgrade, delete what that
    record lists. Without it the prefix is a new one to Proton."""
    for name in _PROTON_PREFIX_RECORD:
        try:
            (prefix / name).unlink(missing_ok=True)
        except OSError:
            pass


# How long umu-launcher waits for a server, in seconds. Its own 5 seconds
# (NET_TIMEOUT in umu_run.py) is all a read of the Steam Linux Runtime
# download may wait: a slow or unsteady connection that paused that long
# broke it, three breaks gave the whole runtime up ("umu has not been setup
# for the user"), and the first PLAY ended there (#492, #510, #527). The
# minute bol.util.download waits; umu reads it from UMU_HTTP_TIMEOUT.
UMU_HTTP_TIMEOUT = "60"


def proton_umu_cmd(exe, prefix=None):
    """Launch GDK-Proton through umu-launcher (Steam Linux Runtime). The GDK
    networking the LAN/server join needs only works inside that runtime, not
    with a bare `proton run`.

    The experimental ARM64EC engine is the exception: see
    _proton_direct_cmd for why it runs its proton script directly by
    default, with the same environment umu would have handed it.
    """
    if prefix is None:
        prefix = active_prefix()
    if prefix == PFX:
        _prepare_managed_prefix_layout(prefix)
    else:
        info(f"Using existing GDK prefix: {prefix}")
    steam_compat = steam_compat_dir()
    env = dict(os.environ)
    env.update({"PROTONPATH": str(proton_path()),
                "PROTON_VERB": "run", "WINEPREFIX": str(prefix),
                "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(steam_compat),
                # UMU appends "umu"; this resolves to the app-owned UMU_DIR.
                "UMU_FOLDERS_PATH": str(DATA),
                "UMU_RUNTIME_UPDATE": "0"})
    # A value the player set is theirs.
    env.setdefault("UMU_HTTP_TIMEOUT", UMU_HTTP_TIMEOUT)
    eng = managed_engine(env["PROTONPATH"])
    if eng is not None and not eng.community:
        # The ARM64EC engine's proton script picks bin-arm64 before it reads
        # this, so it means pure WoW64 for the x86-64 engine and nothing
        # for the other; set for both, as the managed engine always had it.
        # GDK-Proton-CachyOS ships the 32-bit Unix side and runs without it
        # by default, which is how its author tests it.
        env["PROTON_USE_WOW64"] = "1"
    # GAMEID selects protonfixes, but UMU also rebuilds the Steam session
    # identity from it: SteamAppId and SteamGameId inside the container become
    # whatever follows "umu-". Its own `umu-default` fallback therefore turns
    # a launch Steam started into the literal strings "SteamAppId=default"
    # and "SteamGameId=default" (#199). Hand it back the inherited application
    # ID so the container keeps the identity Steam gave this session, and keep
    # the neutral default for every launch that never had one.
    game_id = env.get("GAMEID", "").strip()
    app_id = steam_app_id(env)
    env["GAMEID"] = game_id or (f"umu-{app_id}" if app_id else "umu-default")
    if eng is not None and eng.arch == engine_arch.ARM64EC:
        register_fex_emulator(prefix)
        if engine_arch.runner(env) == engine_arch.DIRECT:
            return _proton_direct_cmd(exe, Path(env["PROTONPATH"]), env)
    # Without this, a system with a second C library for newer processors
    # has the container built with one this processor cannot run (#561).
    hwcaps.configure(env)
    return [sys.executable, str(ensure_umu()), exe], env


def _proton_direct_cmd(exe, engine, env):
    """Run the ARM64EC engine's proton script here, without a container.

    Its toolmanifest asks for Steam Linux Runtime 4 arm64 (appid 4185400),
    and umu-launcher cannot provide it yet: pressure-vessel exits with
    status 1 on aarch64 before Proton starts, and a second run stops on
    KeyError 'steamrt4-arm64' while updating it (umu#716). Running SLR 4
    arm64's pressure-vessel ourselves would mean reimplementing what umu
    does wrong, with no ARM machine here to see it work. GE-Proton aarch64,
    the base of this engine, runs when its script is started directly, so
    the launcher does that, as Proton's own `proton run` was designed to,
    and engine_arch.problem() requires the glibc its Unix side was built
    against (2.41, Steam Linux Runtime 4's) before the engine is offered.
    BOL_ARM64_RUNNER=umu takes the container path instead.

    What the container used to give is given here explicitly:
    - umu's environment contract: STEAM_COMPAT_DATA_PATH is the prefix, so
      the proton script finds the same <prefix>/pfx, the same version and
      tracked files, and the prefix stays one for both engines;
      UMU_ID/GAMEID, SteamAppId and SteamGameId the way umu derives them
      (#199); STEAM_COMPAT_INSTALL_PATH beside the game;
    - what umu does to the prefix before Proton runs (_proton_prefix_layout),
      without which that <prefix>/pfx was a second prefix (#515);
    - PROTON_USE_WOW64 and STEAM_COMPAT_CLIENT_INSTALL_PATH, set above;
    - the CA bundle: the game reads its own (bol.fixups installs it beside
      the game, #374), and Wine's crypt32 the system's root store, which a
      container used to hide; SSL_CERT_FILE/SSL_CERT_DIR are set from this
      system when not already, so any OpenSSL or GnuTLS in the engine finds
      the same roots the container's did.
    """
    env = dict(env)
    proton = engine / "proton"
    game_id = env.get("GAMEID") or "umu-default"
    env["UMU_ID"] = game_id
    numeric = re.match(r"^umu-([0-9A-Za-z_]+)$", game_id)
    app_id = numeric.group(1) if numeric else "0"
    env["STEAM_COMPAT_APP_ID"] = app_id
    env.setdefault("UMU_STEAM_GAME_ID", os.environ.get("SteamGameId", ""))
    env["SteamAppId"] = app_id
    env["SteamGameId"] = app_id
    prefix = env["WINEPREFIX"]
    _proton_prefix_layout(Path(prefix))
    env["STEAM_COMPAT_DATA_PATH"] = prefix
    env["STEAM_COMPAT_SHADER_PATH"] = str(Path(prefix) / "shadercache")
    env["STEAM_COMPAT_TOOL_PATHS"] = str(engine)
    env.setdefault("STORE", "")
    exe_path = Path(exe)
    if not env.get("STEAM_COMPAT_INSTALL_PATH"):
        env["STEAM_COMPAT_INSTALL_PATH"] = (
            str(exe_path.parent) if exe_path.is_absolute() else "")
    # Nothing here starts a runtime: these would only confuse a script that
    # looks for one.
    for key in ("UMU_FOLDERS_PATH", "UMU_RUNTIME_UPDATE", "PROTONPATH"):
        env.pop(key, None)
    for name, value in _system_ca_environment().items():
        env.setdefault(name, value)
    return [str(proton), env.get("PROTON_VERB") or "run", exe], env


def _proton_prefix_layout(prefix):
    """Prepare ``prefix`` as umu-launcher's setup_pfx does before it starts
    Proton (umu 1.4.3), for the runner that starts Proton without umu.

    Proton makes its Wine prefix in <STEAM_COMPAT_DATA_PATH>/pfx/, which
    umu gives the prefix itself with a <prefix>/pfx link to ".": the Wine
    prefix is then the prefix, the one the launcher checks and both engines
    use. Without the link, the ARM engine's proton script made a directory
    there and a second prefix inside it (#515). umu also makes, in a new
    prefix, drive_c/users/steamuser with drive_c/users/<login> linked to it,
    the folder Proton's script and the launcher keep the player's files in;
    and the shader cache and GStreamer folders the prefix's runs write to.
    All of it under Proton's own pfx.lock, as umu takes it, so that a Proton
    starting meanwhile never finds the link missing. A real directory named
    pfx is left as it is, as umu leaves it: the profile's own prefix has
    already lost its nested one (_set_aside_nested_prefix), and in a prefix
    the player named it is theirs.
    """
    root = Path(prefix)
    try:
        root.mkdir(parents=True, exist_ok=True)
        lock = os.open(root / "pfx.lock", os.O_CREAT | os.O_WRONLY, 0o644)
    except OSError as exc:
        warn(f"Could not prepare the Wine prefix {root} for Proton "
             f"({exc.strerror or exc}).")
        return
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
        except OSError:
            # A file system without locks, where Proton's own lock fails
            # too: it says so itself.
            pass
        for step in (_link_proton_prefix, _link_proton_user):
            try:
                step(root)
            except OSError as exc:
                warn(f"Could not prepare the Wine prefix {root} for Proton "
                     f"({exc.strerror or exc}).")
        for name in ("shadercache", "gstreamer-1.0"):
            try:
                (root / name).mkdir(exist_ok=True)
            except OSError:
                pass
        try:
            (root / "tracked_files").touch()
        except OSError:
            pass
    finally:
        os.close(lock)


def _link_proton_prefix(root):
    """<root>/pfx, linked to ".", unless a directory has that name."""
    link = root / _PROTON_PFX_LINK
    if link.is_symlink():
        try:
            ours = link.resolve(strict=True) == root.resolve(strict=True)
        except (OSError, RuntimeError):
            ours = False
        if ours:
            return
        link.unlink()
    if not os.path.lexists(link):
        link.symlink_to(".", target_is_directory=True)


def _link_proton_user(root):
    """drive_c/users/<login> and steamuser, one linked to the other, as
    umu's setup_pfx makes them: in a new prefix, <login> -> steamuser. In
    the Wine prefix Proton uses, <root>/pfx, which is the prefix itself once
    it is linked to "."; nothing is made where the link could not be."""
    import pwd

    wine_prefix = root / _PROTON_PFX_LINK
    if not wine_prefix.is_dir():
        return
    try:
        login = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return
    if not login or login == "steamuser" or "/" in login:
        return
    users = wine_prefix / "drive_c" / "users"
    steamuser = users / "steamuser"
    wineuser = users / login
    if not os.path.lexists(wineuser) and not os.path.lexists(steamuser):
        steamuser.mkdir(parents=True)
        wineuser.symlink_to("steamuser", target_is_directory=True)
    elif wineuser.is_dir() and not os.path.lexists(steamuser):
        steamuser.symlink_to(login, target_is_directory=True)
    elif not os.path.lexists(wineuser) and steamuser.is_dir():
        wineuser.symlink_to("steamuser", target_is_directory=True)


# Wine's own launcher: Proton starts a game it is given by its Unix path as
# `start.exe /unix <path>` (the run() of its proton script).
START_EXE = "c:\\windows\\system32\\start.exe"


def wait_for_game(cmd, exe, env):
    """``cmd``, with ``exe`` started so that the session ends on its status.

    Given a Unix path, Proton runs ``start.exe /unix <path>``, and start.exe
    returns as soon as the game has started. What came back through Proton,
    the container and umu-run was its 0, so a game that died before opening
    its window still read "Game closed (exit 0)" (#486). ``start.exe /wait``
    starts the game the same way, from the game's own directory, then stays
    until the game exits and leaves with its exit code, of which Wine's Unix
    process keeps the low byte.

    The command names start.exe by its Windows path, which Proton runs as it
    is given. umu-run cannot find that file ("Executable not found" in the
    log), so it learns where the game is from STEAM_COMPAT_INSTALL_PATH, set
    here to what it derives from an executable it does find: the container
    shares that directory and the disk it is on. ``cmd`` is returned as it
    is when its last word is not ``exe`` by a Unix path.
    """
    exe = str(exe)
    if not cmd or cmd[-1] != exe or not exe.startswith("/"):
        return list(cmd)
    if not env.get("STEAM_COMPAT_INSTALL_PATH"):
        env["STEAM_COMPAT_INSTALL_PATH"] = str(Path(exe).parent)
    return list(cmd[:-1]) + [START_EXE, "/wait", "/unix", exe]


# The system root store, in the places distributions keep it.
_CA_FILES = (
    "/etc/ssl/certs/ca-certificates.crt",   # Debian, Ubuntu, Arch, Gentoo
    "/etc/pki/tls/certs/ca-bundle.crt",     # Fedora, RHEL
    "/etc/ssl/ca-bundle.pem",               # openSUSE
    "/var/lib/ca-certificates/ca-bundle.pem",
    "/etc/ssl/cert.pem",                    # Alpine, NixOS
)
_CA_DIRS = ("/etc/ssl/certs", "/etc/pki/tls/certs")


def _system_ca_environment():
    """SSL_CERT_FILE/SSL_CERT_DIR for this system's root store, or {}."""
    found = {}
    for path in _CA_FILES:
        if os.path.isfile(path):
            found["SSL_CERT_FILE"] = path
            break
    for path in _CA_DIRS:
        if os.path.isdir(path):
            found["SSL_CERT_DIR"] = path
            break
    return found


def register_fex_emulator(prefix):
    """Point the prefix's ARM64EC and WoW64 emulators at FEX-Emu.

    Only possible once Wine has made the prefix; a new prefix gets it on
    the launch after the one that boots it, which is every PLAY. Returns
    whether a value changed. A failure is reported, not fatal: the engine
    then says itself that it has no emulator.
    """
    from .wine_registry import reg_sz, update_prefix_registry
    pfx = Path(prefix)
    if not prefix_ready(pfx):
        return False
    changes = [reg_sz(key, "", dll) for key, dll in FEX_WOW64_REGISTRY]
    try:
        return update_prefix_registry(pfx, machine=changes)
    except BolError as exc:
        warn(f"Could not register FEX-Emu in the Wine prefix: {exc}")
    except (OSError, ValueError) as exc:
        warn(f"Could not register FEX-Emu in the Wine prefix ({exc}).")
    return False


def prefix_ready(prefix: Path):
    """Return whether Wine completed the prefix, including both main hives."""
    prefix = Path(prefix)
    if not (prefix / "drive_c/windows/system32").is_dir():
        return False
    for name in ("system.reg", "user.reg"):
        try:
            with (prefix / name).open("rb") as hive:
                if not hive.read(64).startswith(b"WINE REGISTRY Version "):
                    return False
        except OSError:
            return False
    return True


def managed_bootstrap_prefix(prefix):
    """Whether this is the app's own prefix running on the app's own engine.

    Only that pair is ours to prepare before Wine has created it; an explicit
    ``BOL_WINEPREFIX`` or a user-supplied engine is left alone.
    """
    if os.environ.get("BOL_WINEPREFIX", "").strip():
        return False
    engine = proton_path()
    if engine is None:
        return False
    try:
        return (
            Path(prefix).resolve(strict=False) == PFX.resolve(strict=False)
            and managed_engine(engine) is not None
        )
    except (OSError, RuntimeError):
        return False


def seed_managed_bootstrap_cryptbase(prefix: Path):
    """Install native cryptbase before managed-prefix services start.

    GDK-Proton's advapi32 forwards SystemFunction036 to cryptbase, and until
    wineboot's own ``wine.inf`` pass materialises that DLL there is no
    ``cryptbase.dll`` in a brand-new prefix for the forward to resolve to — no
    ``WINEDLLOVERRIDES`` spelling substitutes for the file.  Every wineboot
    service then aborts on its first RtlGenRandom call and the prefix can only
    time out (#144).  Never materialise or modify an explicitly supplied
    prefix or a prefix used with a custom engine.
    """
    pfx = Path(prefix)
    if not managed_bootstrap_prefix(pfx):
        return False

    if pfx.is_symlink():
        raise BolError(
            "The managed Wine prefix is an unsafe symbolic link; "
            "run Install / Update to rebuild its local layout."
        )
    try:
        pfx.mkdir(parents=True, exist_ok=True)
        resolved_root = pfx.resolve(strict=True)
        current = pfx
        for component in ("drive_c", "windows", "system32"):
            child = current / component
            if child.is_symlink():
                raise BolError(
                    "The managed Wine prefix has an unsafe system32 layout; "
                    "run Install / Update to rebuild it."
                )
            child.mkdir(exist_ok=True)
            if not child.is_dir():
                raise BolError(
                    "The managed Wine prefix has an invalid system32 layout; "
                    "run Install / Update to rebuild it."
                )
            child.resolve(strict=True).relative_to(resolved_root)
            current = child
    except BolError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise BolError(
            "The managed Wine prefix has an unsafe system32 layout; "
            "run Install / Update to rebuild it."
        ) from exc

    # Import lazily: fixups imports active_prefix from this module.
    from .fixups import _install_cryptbase_in_prefix
    return _install_cryptbase_in_prefix(pfx)


def repair_bootstrap_cryptbase(prefix: Path):
    """Fetch the verified RNG payload when missing, then seed it again.

    Only used to recover a wineboot which already aborted on the unresolved
    ``advapi32.SystemFunction036`` forward: without a usable cryptbase.dll,
    every Wine service dies on its first RtlGenRandom call and the prefix can
    never complete.
    """
    from .fixups import ensure_openssl_xcurl_set
    try:
        ensure_openssl_xcurl_set()
    except Exception as exc:  # network/IO problems must not mask the retry
        warn(f"Could not refresh the verified RNG components ({exc}).")
    return seed_managed_bootstrap_cryptbase(prefix)


# Wine resolves advapi32.SystemFunction036 (RtlGenRandom) through cryptbase.
# Both spellings below mean the same thing: no usable cryptbase.dll, so every
# wineboot service aborts and the prefix initialisation can only time out.
_RNG_ABORT_SIGNATURE = re.compile(
    r"unimplemented function advapi32\.dll\.SystemFunction036|"
    r"(?:module|function) not found for forward "
    r"'cryptbase\.SystemFunction036'",
    re.IGNORECASE,
)


def _log_size(path: Path):
    try:
        return path.stat().st_size
    except OSError:
        return 0


# Wine's own budget for creating a prefix from Proton's template.
WINEBOOT_TIMEOUT = 300
# umu-launcher installs the Steam Linux Runtime the first time it is invoked,
# and it does so *inside* the process we are timing.  That is close to 900 MB
# to download, unpack and verify, so on an ordinary connection it alone can
# outlast Wine's budget and report a wineboot timeout for a wineboot that never
# even started (#144).  Give that one-time bootstrap its own allowance.
RUNTIME_SETUP_TIMEOUT = 1500


def runtime_setup_pending():
    """Whether the next umu run still has to install the Steam Linux Runtime.

    Mirrors umu-launcher's own check: it looks for an unpacked platform
    (``sniper_platform_*`` for Steam Linux Runtime 3) under the directory of
    the runtime the engine's toolmanifest asks for, and rebuilds the whole
    runtime when none is there. The ARM64EC engine started directly has no
    runtime to install; through umu, its runtime is Steam Linux Runtime 4
    arm64, unpacked as ``steamrt4_platform_*``.
    """
    engine = proton_path()
    eng = managed_engine(engine)
    if eng is not None and eng.arch == engine_arch.ARM64EC:
        if engine_arch.runner() == engine_arch.DIRECT:
            return False
        appid = engine_arch.SLR4_ARM64_APPID
    else:
        appid = engine_arch.steam_runtime(engine)
    runtime, platform_glob = engine_arch.STEAM_RUNTIMES.get(
        appid, engine_arch.STEAM_RUNTIMES[engine_arch.SLR3_APPID])
    try:
        return not any((UMU_DIR / runtime).glob(platform_glob))
    except OSError:
        return True


def _attempt_log(log_path: Path, offset=0, limit=4 << 20):
    """The start of this attempt's own section of the wineboot log."""
    try:
        with log_path.open("rb") as log:
            log.seek(max(0, offset))
            return log.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""


def _wineboot_hit_rng_abort(log_path: Path, offset=0):
    """Whether this attempt's own log section shows the cryptbase RNG abort.

    An aborting prefix repeats the same lines for its whole timeout, so only
    the beginning of this attempt's section is needed to recognise it.
    """
    try:
        with log_path.open("rb") as log:
            log.seek(max(0, offset))
            section = log.read(4 << 20)
    except OSError:
        return False
    return bool(_RNG_ABORT_SIGNATURE.search(
        section.decode("utf-8", "replace")))


# umu-launcher installs the Steam Linux Runtime before it starts Proton. When
# that download fails, it logs the error and still exits with status 0, since
# its __main__ logs every exception instead of raising it. wineboot never ran,
# and "wineboot finished" sent the player to report a Wine problem (#492).
_UMU_RUNTIME_UNSET = re.compile(
    r"umu has not been setup for the user|"
    r"An internet connection is required to setup umu")
# The network errors under it. The last one in the section is the one that
# ended the download: a read timeout often comes before the DNS failure.
_RUNTIME_NETWORK_REASONS = NETWORK_FAILURE_REASONS
_RUNTIME_HOST = re.compile(r"host='([^'\s]+)'")
_RUNTIME_SERVER = "repo.steampowered.com"
# Two more ways for the runtime not to come, which umu-launcher logs and goes
# on from: it then starts Proton without its container, and the last error is
# a toolmanifest.vdf that is not there.
_RUNTIME_REFUSED = re.compile(
    re.escape(_RUNTIME_SERVER) + r" returned the status: (\d{3})")
_RUNTIME_SPOILED = re.compile(r"Digest mismatched: SteamLinuxRuntime")
# How many tries in a row that bring nothing new end a failed runtime
# download within one PLAY. umu-launcher keeps what it downloaded and
# resumes from there, so each try only has the rest to fetch, and a try
# that took it further is not counted, as in bol.util.download (#519); the
# waits match that one's too.
RUNTIME_DOWNLOAD_RETRIES = 4
RUNTIME_NETWORK_WAIT = NETWORK_WAIT
# umu-launcher's name for a runtime download that is not finished.
_RUNTIME_PARTS = "SteamLinuxRuntime_*.parts"


def _umu_cache(environ=None):
    """Where umu-launcher looks for a download to resume."""
    environ = os.environ if environ is None else environ
    return Path(environ.get("XDG_CACHE_HOME")
                or Path.home() / ".cache") / "umu"


def _runtime_download_saved(environ=None):
    """How many bytes of the Steam Linux Runtime umu-launcher keeps for its
    next try: the ".parts" files a failed download leaves in its cache
    (umu_runtime._install_umu moves them to $XDG_CACHE_HOME/umu "for future
    resumption", and resumes from them on its next run). 0 when there is
    none, or none can be read."""
    try:
        parts = list(_umu_cache(environ).glob(_RUNTIME_PARTS))
    except (OSError, RuntimeError):
        return 0
    saved = 0
    for part in parts:
        try:
            saved += part.stat().st_size
        except OSError:
            pass
    return saved


def _stray_runtime_parts():
    """Unfinished downloads of the Steam Linux Runtime that umu-launcher
    left where it does not look for them, the largest first.

    It resumes from its cache alone, and brings a download there only when
    the connection breaks while the file is coming. Stopped in the middle, it
    leaves the file in the folder of its own it was writing it in, under /tmp
    or that cache. And a download it resumes is moved out of the cache before
    it asks for the rest: a server that cannot be found at that moment loses
    all there was (umu_runtime._install_umu in 1.4.3), and the next try
    starts over (#586).
    """
    strays = []
    try:
        places = ((_umu_cache(), "*"), (Path(tempfile.gettempdir()), "tmp*"))
        found = [part for folder, own in places
                 for part in folder.glob(f"{own}/{_RUNTIME_PARTS}")]
    except (OSError, RuntimeError):
        return strays
    for part in found:
        try:
            state = part.lstat()
        except OSError:
            continue
        if stat.S_ISREG(state.st_mode) and state.st_uid == os.getuid():
            strays.append((state.st_size, part))
    return [part for _size, part in sorted(strays, reverse=True)]


def _gather_runtime_download(spoiled=False):
    """Bring what umu-launcher left of a runtime download back where its
    next run resumes it from; with ``spoiled``, remove all of it instead,
    since resuming a file that is wrong brings the same wrong file.

    An umu-launcher that is still downloading is left alone: this launcher's
    holds umu's lock, and another program's has the file open.
    """
    strays = _stray_runtime_parts()
    try:
        cache = _umu_cache()
        kept = list(cache.glob(_RUNTIME_PARTS)) if spoiled else []
        if not strays and not kept:
            return
        cache.mkdir(parents=True, exist_ok=True)
        with (UMU_DIR / "umu.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for part in strays + kept:
                if _having_open(part):
                    continue
                resumed = cache / part.name
                if spoiled or (resumed.exists() and resumed.stat().st_size
                               >= part.stat().st_size):
                    part.unlink()
                else:
                    shutil.move(str(part), str(resumed))
                if part.parent != cache:
                    try:
                        part.parent.rmdir()
                    except OSError:
                        pass
    except (OSError, RuntimeError):
        # What could not be moved is downloaded again.
        return


def _server_found(host):
    """Whether ``host`` can be looked up. A proxy does that itself, so behind
    one there is nothing to be told by it."""
    if https_proxy_in_use():
        return True
    try:
        socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    return True


def _runtime_server_found():
    return _server_found(_RUNTIME_SERVER)


def _wait_for_network(seconds, host=_RUNTIME_SERVER,
                      what="the Steam Linux Runtime", found=None):
    """Wait until ``host`` can be looked up again, to go on with ``what``,
    ``seconds`` at most. What is left of them once it can, 0 when it still
    cannot.

    Without a name server every try fails at once: the five of one PLAY were
    over in half a minute, on connections that come and go (#586).
    """
    warn(f"{host} could not be found, so this computer looks "
         "offline; waiting for the connection to come back, "
         f"{round(seconds / 60) or 1} min at most …")
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        _pause(5)
        if (found or _runtime_server_found)():
            info(f"The connection is back; going on with {what} …")
            return max(end - time.monotonic(), 1)
    return 0


def _runtime_download_failure(section):
    """Why umu-launcher could not install the Steam Linux Runtime, from one
    attempt's section of the log; None when it did not fail there."""
    refusals = list(_RUNTIME_REFUSED.finditer(section))
    spoiled = _RUNTIME_SPOILED.search(section)
    if not _UMU_RUNTIME_UNSET.search(section) and not (
            (refusals or spoiled) and runtime_setup_pending()):
        return None
    if spoiled:
        return (f"what came from {_RUNTIME_SERVER} is not the file it should "
                "be, as when something on the network changes or cuts "
                "downloads")
    hosts = _RUNTIME_HOST.findall(section)
    host = hosts[-1] if hosts else _RUNTIME_SERVER
    # Without any network error, umu stopped before downloading: its own
    # connectivity check found no network.
    reason, where = "no network connection was found", -1
    for pattern, said in _RUNTIME_NETWORK_REASONS:
        for match in pattern.finditer(section):
            if match.start() > where:
                reason, where = said.format(host=host), match.start()
    for match in refusals:
        if match.start() > where:
            reason = download_failure_reason(
                f"HTTP Error {match.group(1)}", _RUNTIME_SERVER)
            where = match.start()
    return reason


# The least the Steam Linux Runtime can be installed with. umu-launcher moves
# the archive (186 MiB) into UMU_DIR and unpacks it beside itself (843 MiB,
# December 2026): short of both together, so no smaller one is ever refused.
RUNTIME_MIN_ROOM = 900 << 20
# A drive with less than this left is full, whatever was written there.
_FULL_DRIVE = 32 << 20
_NO_ROOM = re.compile(r"No space left on device|\[Errno 28\]")
_NO_QUOTA = re.compile(r"Disk quota exceeded|\[Errno 122\]")
# What Wine's first start leaves on the drive, in GiB: its Windows folder,
# and the runtime when that is still to come.
_PREFIX_GIB = 2
_RUNTIME_GIB = 1


def _free_room(path):
    """Bytes free where ``path`` is, or is about to be made; None when the
    drive cannot be asked."""
    path = Path(path)
    for place in (path, *path.parents):
        try:
            return shutil.disk_usage(str(place)).free
        except FileNotFoundError:
            continue
        except OSError:
            return None
    return None


def _full_drive_sentence(where, free):
    pending = runtime_setup_pending()
    needed = _PREFIX_GIB + (_RUNTIME_GIB if pending else 0)
    what = ("the container Wine runs in and its Windows folder" if pending
            else "Wine's Windows folder")
    return (f"The drive holding {where} is full: {free // (1 << 20)} MiB is "
            f"free, and the first start needs about {needed} GiB there for "
            f"{what}.")


def _runtime_room_problem():
    """Why the Steam Linux Runtime cannot be installed for want of room, or
    "": known before it is downloaded, not once it does not fit (#557)."""
    free = _free_room(UMU_DIR)
    if free is None or free + _runtime_download_saved() >= RUNTIME_MIN_ROOM:
        return ""
    return _full_drive_sentence(UMU_DIR, free)


def _full_drive_problem(pfx, section):
    """Why this attempt could not write what it had to, or "".

    ``section`` is its part of the log. umu-launcher logs a full drive and
    still exits with status 0, so all that was said was that the prefix is
    incomplete, over the traceback of the runtime that was not there (#557).
    """
    if _NO_QUOTA.search(section):
        return "This account's disk quota is used up."
    rooms = [(_free_room(place), place) for place in (UMU_DIR, pfx)]
    # The download goes through one of these two, and only that: they are to
    # blame when they are full, not when they are small.
    cache = Path(os.environ.get("XDG_CACHE_HOME") or HOME / ".cache")
    rooms += [(free, place) for free, place in (
                  (_free_room(place), place)
                  for place in (cache / "umu", Path(tempfile.gettempdir())))
              if free is not None and free < _FULL_DRIVE]
    rooms = [room for room in rooms if room[0] is not None]
    if not rooms:
        return ""
    free, where = min(rooms, key=lambda room: room[0])
    # The same words also stand for a system limit that ran out, on a drive
    # with all the room in the world.
    short = free < (_PREFIX_GIB + _RUNTIME_GIB) << 30
    if free < _FULL_DRIVE or (short and _NO_ROOM.search(section)):
        return _full_drive_sentence(where, free)
    return ""


def _drop_unfinished_runtimes():
    """Remove what an interrupted install of the Steam Linux Runtime left.

    umu-launcher unpacks it in a hidden folder of UMU_DIR, which it removes
    itself unless it is killed -- the computer turned off, the launcher
    closed during the first start -- and which nothing reads again: up to a
    gigabyte for each time. An install that is running holds umu's lock.
    """
    try:
        left = [folder for folder in UMU_DIR.glob(".*")
                if folder.is_dir() and not folder.is_symlink()
                and any(folder.glob("SteamLinuxRuntime_*"))]
        if not left:
            return
        with (UMU_DIR / "umu.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for folder in left:
                shutil.rmtree(folder, ignore_errors=True)
    except OSError:
        return
    info("Removed what an interrupted install of the Steam Linux Runtime "
         "had left.")


# The hives wineserver loads when it starts. It leaves one it cannot parse
# out of the hives it saves, so Wine never writes that file again: the prefix
# stays unfinished at every launch, however often wineboot runs (#470).
_HIVES = ("system.reg", "user.reg", "userdef.reg")
_HIVE_HEADER = b"WINE REGISTRY Version 2"


def _hive_problem(path: Path):
    """Why wineserver would refuse to load this hive, or None.

    A missing hive is no problem: Wine creates it. wineserver reads the
    first line and wants exactly the header, carriage return allowed.
    """
    try:
        with path.open("rb") as hive:
            head = hive.read(256)
    except IsADirectoryError:
        return "is a folder, not a file"
    except OSError:
        # Wine cannot open it either, so it writes a new one over it.
        return None
    if not head:
        return "is empty"
    if not head.strip(b"\0"):
        # What a file the system never finished writing often holds.
        return "starts with zero bytes, not the Wine registry header"
    first = head.split(b"\n", 1)[0].rstrip(b"\r")
    if first == _HIVE_HEADER:
        return None
    return "does not start with the Wine registry header"


def _own_prefix(pfx):
    """Whether ``pfx`` is this profile's own prefix, not one the user named
    with ``BOL_WINEPREFIX``."""
    if os.environ.get("BOL_WINEPREFIX", "").strip():
        return False
    try:
        return Path(pfx).resolve(strict=False) == PFX.resolve(strict=False)
    except (OSError, RuntimeError):
        return False


def _set_aside_invalid_hives(pfx: Path):
    """Move each hive wineserver would refuse out of the way.

    ``wineboot -u`` installs wine.inf again whatever the timestamp says, so
    the next run rebuilds a missing hive with Wine's defaults, and the values
    the launcher sets are written again before every launch. Wine never
    loaded anything from the refused file; it is kept beside the prefix so
    nothing is lost. Returns the names set aside.
    """
    moved = []
    for name in _HIVES:
        path = pfx / name
        problem = _hive_problem(path)
        if problem is None:
            continue
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = pfx / f"{name}.bol-invalid-{stamp}"
        serial = 1
        while target.exists() or target.is_symlink():
            serial += 1
            target = pfx / f"{name}.bol-invalid-{stamp}-{serial}"
        try:
            os.rename(path, target)
        except OSError as exc:
            warn(f"{name} in the Wine prefix {problem}, so Wine can never "
                 f"load or rewrite it, and it could not be moved aside "
                 f"({exc.strerror or exc}).")
            continue
        warn(f"{name} in the Wine prefix {problem}, so Wine could never load "
             f"or rewrite it. It was moved to {target.name}, and Wine "
             "rebuilds it now.")
        moved.append(name)
    return moved


def _prefix_gaps(pfx: Path):
    """What keeps prefix_ready() false, in words."""
    gaps = []
    if not (pfx / "drive_c/windows/system32").is_dir():
        gaps.append("drive_c/windows/system32 is missing")
    for name in ("system.reg", "user.reg"):
        path = pfx / name
        problem = _hive_problem(path)
        if problem is None:
            try:
                with path.open("rb"):
                    pass
            except FileNotFoundError:
                problem = "is missing"
            except OSError as exc:
                problem = f"cannot be read ({exc.strerror or exc})"
        if problem:
            gaps.append(f"{name} {problem}")
    return gaps


def _run_wineboot(pfx: Path, log_path: Path, native_cryptbase):
    """Run one ``wineboot -u``; return None, or why it did not complete."""
    cmd, env = proton_umu_cmd("wineboot", prefix=pfx)
    cmd.append("-u")
    env = headless_setup_env(env, native_cryptbase=native_cryptbase)
    # Wine's errors, not its fixmes: "-all" also silenced the one line that
    # says why a prefix could not be made, and a wineboot that exits with
    # status 1 then leaves nothing in the log to go on (#380).
    env.setdefault("WINEDEBUG", "fixme-all")
    timeout = WINEBOOT_TIMEOUT
    if runtime_setup_pending():
        # This first run pays for the Steam Linux Runtime as well as for Wine.
        timeout += RUNTIME_SETUP_TIMEOUT
        info("Downloading the Steam Linux Runtime for the first prefix "
             "(close to 900 MB) — this run takes much longer than later ones.")
    failure = None
    try:
        with log_path.open("a") as log:
            try:
                completed = subprocess.run(
                    cmd, env=env, stdout=log, stderr=subprocess.STDOUT,
                    timeout=timeout)
            except subprocess.TimeoutExpired:
                failure = f"timed out after {timeout} seconds"
            except Exception as exc:
                failure = f"raised {type(exc).__name__}: {exc}"
            else:
                if completed.returncode != 0:
                    failure = f"exited with status {completed.returncode}"
            if failure:
                log.write(f"\nBedrockOnLinux: wineboot {failure}.\n")
                log.flush()
    except OSError as exc:
        failure = (f"could not write its diagnostic log "
                   f"({type(exc).__name__}: {exc})")
    finally:
        # Offline registry updates require wineboot services to be gone.
        stop_prefix_procs(pfx, grace=5)
    return failure


# Why the last boot_prefix() returned False, in a sentence; "" otherwise.
LAST_BOOT_PROBLEM = ""
# Whether that cause is a system setting the player changes themself (the
# AppArmor and SELinux rules below), the command being in the sentence.
LAST_BOOT_FIXABLE = False
# What the player does about it, when that is not changing the setting named
# in LAST_BOOT_PROBLEM; "" otherwise.
LAST_BOOT_ACTION = ""


def _log_tail(path, lines=6, width=200):
    """The last meaningful lines of a log, for an error dialog."""
    try:
        with open(path, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - 16384))
            text = stream.read().decode("utf-8", "replace")
    except OSError:
        return []
    kept = [line.strip()[:width] for line in text.splitlines()
            if line.strip() and not line.startswith("BedrockOnLinux: wineboot")]
    return kept[-lines:]


def boot_failure_message(what):
    """The error for a prefix that could not be created: what stopped, why,
    the end of the log, and what to send."""
    log_path = LOGS / "native-login.log"
    parts = [f"Could not initialise the Wine prefix, so {what}."]
    if LAST_BOOT_PROBLEM:
        parts.append(LAST_BOOT_PROBLEM)
    # A cause named with what to do about it needs no traceback under it.
    tail = [] if LAST_BOOT_ACTION else _log_tail(log_path)
    if tail:
        parts.append("Last lines of the log:\n" + "\n".join(tail))
    if LAST_BOOT_ACTION:
        parts.append(f"Full log: {log_path}. {LAST_BOOT_ACTION}")
    elif LAST_BOOT_FIXABLE:
        parts.append(f"Full log: {log_path}. Change the setting named above, "
                     "then click PLAY again.")
    else:
        parts.append(f"Full log: {log_path}. Use 'Report a problem' to send "
                     "it with your system details, then try PLAY again.")
    return "\n\n".join(parts)


def _community_runtime_pending():
    """Whether GDK-Proton-CachyOS is about to run on a runtime that is not
    here yet: Steam Linux Runtime 4, where this launcher's own engine uses
    3, so a player who switches to it has everything but that."""
    eng = managed_engine(proton_path())
    return eng is not None and eng.community and runtime_setup_pending()


def _boot_stopped_by_full_drive(problem):
    """Record a full drive as why boot_prefix() returns False."""
    global LAST_BOOT_PROBLEM, LAST_BOOT_FIXABLE, LAST_BOOT_ACTION
    LAST_BOOT_PROBLEM = problem
    LAST_BOOT_FIXABLE = True
    LAST_BOOT_ACTION = "Free some space, then click PLAY again."
    warn(f"Wine prefix initialisation stopped: {problem}")
    return False


def boot_prefix(prefix=None):
    """Ensure Wine created system32 and its persistent registry hives."""
    global LAST_BOOT_PROBLEM, LAST_BOOT_FIXABLE, LAST_BOOT_ACTION
    LAST_BOOT_PROBLEM = ""
    LAST_BOOT_FIXABLE = False
    LAST_BOOT_ACTION = ""
    pfx = Path(prefix or active_prefix())
    _prepare_managed_prefix_layout(pfx)
    if prefix_ready(pfx):
        # Before a refresh for another engine rewrites the revision marker
        # it is told by, for a prefix from before the maker's own marker.
        _record_prefix_maker_if_managed(pfx, prefix_made_by(pfx))
        if managed_prefix_engine_is_stale(pfx):
            # The engine changed since this prefix was built; its cached
            # Windows system DLLs no longer match the managed runtime.
            refresh_managed_prefix_runtime(pfx)
            _record_managed_engine_rev_if_managed(pfx)
        # Also for a prefix refreshed by an earlier release, which kept them.
        prune_engine_dll_backups(pfx)
        repair_managed_prefix_user32(pfx)
        ready = not _community_runtime_pending()
    else:
        ready = False
    if ready:
        # Only a rule known to apply: inside the Flatpak the boolean cannot
        # be read, and a warning at every PLAY of a working game is noise.
        if selinux.execmod_state() == selinux.DENIED:
            warn(selinux.problem())
        return True
    # Refuse a known-bad graphics session before Wine can open a device.
    from .gpu_safety import require_safe_graphics_session
    require_safe_graphics_session()
    if prefix_ready(pfx):
        # The prefix is fine, and only the container is missing. Left to the
        # game's own start, its download would have none of the retries and
        # time below, and no way back to the other engine.
        info("Setting up the Steam Linux Runtime this game engine runs in "
             "(first run) …")
    else:
        info("Initialising the Wine prefix (first run) …")
    selinux_problem = selinux.problem()
    if selinux_problem:
        warn(selinux_problem)
    native_cryptbase = seed_managed_bootstrap_cryptbase(pfx)
    if _own_prefix(pfx):
        _set_aside_invalid_hives(pfx)
    LOGS.mkdir(parents=True, exist_ok=True)
    log_path = LOGS / "native-login.log"
    full = ""
    if runtime_setup_pending():
        _drop_unfinished_runtimes()
        saved = _runtime_download_saved()
        _gather_runtime_download()
        if _runtime_download_saved() > saved:
            info("Steam Linux Runtime: going on from the "
                 f"{_runtime_download_saved() / (1 << 20):.0f} MiB an "
                 "earlier download had left.")
        full = _runtime_room_problem()
    if full:
        return _boot_stopped_by_full_drive(full)
    retried = False
    rng_abort = False
    runtime_retries = 0
    network_wait = RUNTIME_NETWORK_WAIT
    runtime_furthest = _runtime_download_saved()
    while True:
        attempt_offset = _log_size(log_path)
        failure = _run_wineboot(pfx, log_path, native_cryptbase)
        section = _attempt_log(log_path, attempt_offset)
        full = _full_drive_problem(pfx, section)
        runtime_failure = (None if full
                           else _runtime_download_failure(section))
        slow = bool(failure and failure.startswith("timed out")
                    and runtime_setup_pending())
        if not full and (runtime_failure or slow):
            _gather_runtime_download(
                spoiled=bool(_RUNTIME_SPOILED.search(section)))
            if slow and _runtime_download_saved() > runtime_furthest:
                # Stopped by its time limit, not by Wine: a slow connection
                # was still bringing it.
                runtime_failure = "it takes long on this connection"
        if runtime_failure:
            saved = _runtime_download_saved()
            if saved > runtime_furthest:
                # Further than any try before it: not counted, and the next
                # one goes on from there after the shortest wait.
                runtime_furthest, runtime_retries = saved, 0
                network_wait = RUNTIME_NETWORK_WAIT
                wait = 2
                warn(f"Steam Linux Runtime: download interrupted at "
                     f"{saved / (1 << 20):.0f} MiB ({runtime_failure}); "
                     f"resuming from there in {wait}s …")
            elif not _runtime_server_found():
                # Asking again is no use before the connection is back. The
                # time is for all the breaks between two tries that brought
                # something, or a name server that comes and goes would keep
                # this turning for good.
                network_wait = (_wait_for_network(network_wait)
                                if network_wait > 1 else 0)
                if not network_wait:
                    break
                continue
            else:
                if runtime_retries >= RUNTIME_DOWNLOAD_RETRIES:
                    break
                runtime_retries += 1
                wait = min(2 ** runtime_retries, 15)
                warn(f"Steam Linux Runtime: download interrupted "
                     f"({runtime_failure}); resuming in {wait}s "
                     f"[{runtime_retries}/{RUNTIME_DOWNLOAD_RETRIES}] …")
            _pause(wait)
            continue
        if not failure:
            end = time.time() + 30
            while time.time() < end and not prefix_ready(pfx):
                time.sleep(1)
            if prefix_ready(pfx):
                _record_managed_engine_rev_if_managed(pfx)
                _record_prefix_maker_if_managed(pfx)
                repair_managed_prefix_user32(pfx)
                return True
        if full:
            return _boot_stopped_by_full_drive(full)
        rng_abort = _wineboot_hit_rng_abort(log_path, attempt_offset)
        if retried or not rng_abort:
            break
        retried = True
        # The engine's first run creates the prefix from Proton's template and
        # can replace a file seeded before it existed, so re-seed and retry
        # once instead of leaving a prefix that can only time out.
        warn("Wine could not resolve its random-number generator "
             "(advapi32.SystemFunction036 → cryptbase). Reinstalling the "
             "verified RNG component and retrying the prefix once.")
        native_cryptbase = repair_bootstrap_cryptbase(pfx)
        if not native_cryptbase:
            if managed_bootstrap_prefix(pfx):
                warn("No verified cryptbase.dll is available for this prefix. "
                     "Connect to the network and re-run 'Install / Update' so "
                     "the online-login components can be downloaded.")
            else:
                # Nothing the launcher can repair: seeding a prefix or engine
                # the user supplied is exactly what this path refuses to do.
                warn("This Wine prefix or engine is user-supplied, so the "
                     "launcher will not write to its system32. Copy a "
                     "cryptbase.dll exporting SystemFunction036 (a Wine or "
                     "Proton build ships one under "
                     "files/lib/wine/x86_64-windows/, or aarch64-windows/ "
                     "in an ARM build) into drive_c/windows/system32, or "
                     "switch back to the managed engine and prefix.")
            break
    if runtime_failure:
        LAST_BOOT_PROBLEM = (
            "umu-launcher could not download the Steam Linux Runtime, the "
            "container Wine runs in (close to 900 MB): "
            f"{runtime_failure}. Wine was never started. "
            + ("It was deleted, and the next try downloads it again."
               if _RUNTIME_SPOILED.search(section) else
               "What was downloaded is kept, and the next try resumes from "
               "there."))
        LAST_BOOT_FIXABLE = True
        LAST_BOOT_ACTION = ("Check the internet connection, then click PLAY "
                            "again.")
        warn(f"Wine prefix initialisation stopped: {LAST_BOOT_PROBLEM} "
             f"Details: {log_path}")
        return False
    if failure:
        cause = ""
        if rng_abort:
            # A bare "timed out" sent this failure's reporters chasing Wine
            # packages and file-descriptor limits (#144); name what aborted.
            cause = (" Wine aborted every prefix service on the unresolved "
                     "advapi32.SystemFunction036 (RtlGenRandom → cryptbase) "
                     "forward, so the prefix could never finish.")
        else:
            # What keeps bubblewrap from building the runtime container
            # does so before Wine runs at all (#384, #561, #567).
            container_problem = container.problem(section)
            # A stock openSUSE refuses Wine execmod, and Proton's first
            # process dies on it without a word (#380).
            selinux_problem = ("" if container_problem
                               else selinux.problem(failed=True))
            if container_problem:
                cause = " " + container_problem
            elif selinux_problem:
                cause = " " + selinux_problem
            LAST_BOOT_FIXABLE = bool(container_problem or selinux_problem)
        LAST_BOOT_PROBLEM = f"wineboot {failure}.{cause}"
        warn(f"Wine prefix initialisation failed: wineboot {failure}.{cause} "
             f"Details: {log_path}")
        return False
    gaps = _prefix_gaps(pfx) or [
        "it has no valid system.reg, user.reg and system32"]
    LAST_BOOT_PROBLEM = ("wineboot finished, but the prefix is still "
                         f"incomplete: {'; '.join(gaps)}.")
    if not _own_prefix(pfx) and any(
            _hive_problem(pfx / name) for name in ("system.reg", "user.reg")):
        # A prefix the player named is theirs to change, not the launcher's.
        LAST_BOOT_FIXABLE = True
        LAST_BOOT_ACTION = (f"Move the file named above out of {pfx}, so "
                            "Wine can rebuild it, then click PLAY again.")
    warn("Wine prefix initialisation finished, but the prefix is still "
         f"incomplete: {'; '.join(gaps)}. Details: {log_path}")
    return False


def _environ_uses_prefix(environ, prefix):
    """Whether a process's NUL-delimited environment names this prefix.

    The launcher's own processes (umu-run, the Steam Linux Runtime container)
    carry ``WINEPREFIX=<prefix>`` exactly. Proton takes that path as its
    compatdata folder and points Wine itself at ``<prefix>/pfx/``, trailing
    slash included, so Minecraft and everything it starts carry that one.
    Matching only the first saw the wrappers and never the game: the
    leftover reaper never learnt Minecraft had run and left WebView2's
    updater holding the session open, and force-stop and the "prefix still
    busy" checks missed every Wine process.

    umu also resolves the path before it hands it on (umu_run.py,
    ``Path(env["WINEPREFIX"]).expanduser().resolve()``). Where a symbolic
    link leads to the launcher's data -- /home is one to /var/home on Fedora
    Atomic and Bazzite, and players link the folder to another drive -- the
    game's spelling is not the launcher's, and only the wrappers matched by
    text: there, 3.0.3 never found a running game to inject into (#540). So
    a value that is spelled differently is compared by where it leads.
    """
    base = os.fsencode(str(prefix)).rstrip(b"/")
    wanted = (base, base + b"/pfx")
    for entry in environ.split(b"\0"):
        if entry.startswith(b"WINEPREFIX="):
            value = entry[len(b"WINEPREFIX="):].rstrip(b"/")
            if value in wanted:
                return True
            if os.path.isabs(value):
                real = os.path.realpath(base)
                if os.path.realpath(value) in (
                        real, os.path.join(real, b"pfx")):
                    return True
    return False


def prefix_processes(prefix: Path):
    """Return live PIDs carrying this exact ``WINEPREFIX`` environment."""
    found = []
    for pdir in Path("/proc").glob("[0-9]*"):
        try:
            if _environ_uses_prefix(
                    pdir.joinpath("environ").read_bytes(), prefix):
                pid = int(pdir.name)
                if pid != os.getpid():
                    found.append(pid)
        except Exception:
            continue
    return sorted(set(found))


def require_prefix_idle(prefix: Path, action="modify the Wine prefix"):
    """Fail before an offline mutation while wineserver still owns the hive."""
    live = prefix_processes(Path(prefix))
    if live:
        raise BolError(
            f"Cannot {action}: {len(live)} Wine/Proton process(es) still use "
            "this prefix. Close Minecraft or use 'Force stop Minecraft' first."
        )
    return True


def repair_managed_prefix_user32(prefix=None):
    """Restore the managed prefix's 64-bit user32 from the verified engine."""
    if os.environ.get("BOL_WINEPREFIX", "").strip():
        return False
    pfx = Path(prefix or PFX)
    engine = proton_path()
    if engine is None:
        return False
    eng = managed_engine(engine)
    try:
        if pfx.resolve(strict=False) != PFX.resolve(strict=False) \
                or eng is None:
            return False
    except (OSError, RuntimeError):
        return False

    source = Path(engine) / eng.host_pe_dir / "user32.dll"
    target = pfx / "drive_c/windows/system32/user32.dll"
    if not source.is_file() or source.is_symlink():
        raise BolError(
            "The verified managed engine has no usable 64-bit user32.dll; "
            "run Install / Update again."
        )
    if pfx.is_symlink():
        raise BolError(
            "The managed Wine prefix is an unsafe symbolic link; "
            "run Install / Update to rebuild its local layout."
        )
    try:
        resolved_root = pfx.resolve(strict=True)
        resolved_parent = target.parent.resolve(strict=True)
        resolved_parent.relative_to(resolved_root)
    except (OSError, RuntimeError, ValueError) as exc:
        raise BolError(
            "The managed Wine prefix has an unsafe system32 layout; "
            "run Install / Update to rebuild it."
        ) from exc
    if target.parent.is_symlink():
        raise BolError(
            "The managed Wine prefix has an unsafe system32 link; "
            "run Install / Update to rebuild it."
        )

    source_hash = sha256_file(source)
    if target.is_file() and not target.is_symlink():
        try:
            if sha256_file(target) == source_hash:
                return False
        except OSError:
            pass

    require_prefix_idle(pfx, "repair the managed Wine runtime")
    backup = target.with_name(target.name + ".bol-managed-backup")
    if not (backup.exists() or backup.is_symlink()):
        if target.is_symlink():
            backup.symlink_to(os.readlink(target))
        elif target.exists():
            if not target.is_file():
                raise BolError(
                    "The managed prefix user32.dll path is not a regular file."
                )
            shutil.copy2(target, backup, follow_symlinks=False)

    fd, staged_name = tempfile.mkstemp(
        prefix=".user32.dll-", dir=target.parent)
    os.close(fd)
    staged = Path(staged_name)
    try:
        shutil.copy2(source, staged, follow_symlinks=False)
        if sha256_file(staged) != source_hash:
            raise BolError(
                "The managed user32.dll repair copy failed integrity checking."
            )
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)
    ok("Managed Wine runtime repaired (user32.dll).")
    return True


def _managed_runtime_guards(pfx, engine):
    """True only for the managed prefix paired with the managed engine."""
    if os.environ.get("BOL_WINEPREFIX", "").strip():
        return False
    if engine is None:
        return False
    try:
        return Path(pfx).resolve(strict=False) == PFX.resolve(strict=False) \
            and managed_engine(engine) is not None
    except (OSError, RuntimeError):
        return False


def _engine_rev_marker(pfx):
    return Path(pfx) / ENGINE_REV_MARKER


def read_managed_engine_rev(pfx):
    """Return the engine revision recorded in the prefix, or None."""
    try:
        return _engine_rev_marker(pfx).read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _write_managed_engine_rev(pfx, rev):
    try:
        _engine_rev_marker(pfx).write_text(rev + "\n", encoding="utf-8")
    except OSError:
        pass


def _record_managed_engine_rev_if_managed(pfx):
    engine = proton_path()
    if _managed_runtime_guards(pfx, engine):
        _write_managed_engine_rev(pfx, managed_engine(engine).build_rev)


def prefix_made_by(pfx):
    """The kind of engine whose wineboot made ``pfx``: bol.engine_arch's
    X86_64 or ARM64EC, or None while no engine is known to have made it.

    Automatic keeps the x86-64 engine for a prefix it made (#442): a setup
    that works is not moved onto another engine. A prefix from before the
    maker's marker is told by its revision marker, and a complete one with
    neither predates the ARM engine. One no wineboot completed has no maker.
    """
    pfx = Path(pfx)
    try:
        made = (pfx / ENGINE_MAKER_MARKER).read_text(encoding="utf-8").strip()
    except OSError:
        made = ""
    if made in engine_arch.CHOICES:
        return made
    if not prefix_ready(pfx):
        return None
    return engine_arch.arch_of_rev(read_managed_engine_rev(pfx))


def _record_prefix_maker_if_managed(pfx, arch=None):
    """Record which kind of engine made ``pfx``, the engine about to run on
    it unless ``arch`` says otherwise. The first record stays."""
    engine = proton_path()
    if not _managed_runtime_guards(pfx, engine):
        return
    marker = Path(pfx) / ENGINE_MAKER_MARKER
    try:
        if marker.read_text(encoding="utf-8").strip() in engine_arch.CHOICES:
            return
    except OSError:
        pass
    arch = arch or managed_engine(engine).arch
    try:
        marker.write_text(arch + "\n", encoding="utf-8")
    except OSError:
        pass


def managed_prefix_engine_is_stale(prefix=None):
    """Whether the managed prefix was built by a different engine revision.

    A missing marker counts as stale so installs upgraded in place (whose
    prefix predates the marker) are refreshed once. Custom prefixes and custom
    engines are never considered stale and are left untouched.
    """
    pfx = Path(prefix or PFX)
    engine = proton_path()
    if not _managed_runtime_guards(pfx, engine):
        return False
    # The two engines have different revisions, so a switch between them
    # counts as stale too, and refreshes system32 for the one about to run.
    return read_managed_engine_rev(pfx) != managed_engine(engine).build_rev


def _dll_differs(source, target):
    if target.is_symlink() or not target.is_file():
        return True
    try:
        return sha256_file(target) != sha256_file(source)
    except OSError:
        return True


# Wine marks every DLL it builds right after the DOS header, and the copies
# wineboot puts into a prefix keep that mark: "Wine builtin DLL" for a real
# one, "Wine placeholder DLL" for the stub that stands in for a DLL Wine loads
# from the engine directory instead.
_WINE_DLL_MARKS = (b"Wine builtin DLL", b"Wine placeholder DLL")
_DOS_HEADER_SIZE = 0x40
_RUNTIME_BACKUP_SUFFIX = ".bol-runtime-backup"


def _is_wine_built_dll(path):
    """Whether ``path`` is a DLL that any Wine engine builds again.

    Anything else -- a DXVK or vkd3d-proton copy, a redistributable, a DLL
    the player put there -- did not come from the engine, and cannot be
    had back from it.
    """
    try:
        with open(path, "rb") as stream:
            head = stream.read(_DOS_HEADER_SIZE + 32)
    except OSError:
        return False
    return head[_DOS_HEADER_SIZE:].startswith(_WINE_DLL_MARKS)


def _replace_managed_dll(source, target):
    """Atomically refresh one prefix DLL from the engine; return if changed."""
    source_hash = sha256_file(source)
    if target.is_file() and not target.is_symlink():
        try:
            if sha256_file(target) == source_hash:
                return False
        except OSError:
            pass
    backup = target.with_name(target.name + _RUNTIME_BACKUP_SUFFIX)
    # A DLL the engine built is what any engine builds again, so a copy of the
    # old one only costs its size: across system32 and syswow64 that came to
    # more than a gigabyte, kept for good and never read back (#289). Only
    # what did not come from an engine is worth keeping.
    if not (backup.exists() or backup.is_symlink()) \
            and not _is_wine_built_dll(target):
        if target.is_symlink():
            backup.symlink_to(os.readlink(target))
        elif target.exists():
            if not target.is_file():
                raise BolError(
                    "The managed prefix has a non-regular runtime file: "
                    "%s" % target.name)
            shutil.copy2(target, backup, follow_symlinks=False)
    fd, staged_name = tempfile.mkstemp(
        prefix=".bol-runtime-", dir=target.parent)
    os.close(fd)
    staged = Path(staged_name)
    try:
        shutil.copy2(source, staged, follow_symlinks=False)
        if sha256_file(staged) != source_hash:
            raise BolError(
                "The managed runtime refresh failed integrity checking for "
                "%s." % target.name)
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)
    return True


def refresh_managed_prefix_runtime(prefix=None):
    """Refresh the managed prefix's Windows system DLLs from the engine.

    An engine upgrade swaps the WineGDK tree but reuses the existing prefix,
    whose cached system32/syswow64 DLLs were populated by the previous engine.
    Running the new pure-WoW64 runtime against those stale DLLs faults
    Minecraft's account/menu path with an unhandled page fault (issue #135).
    Copy every DLL the current engine ships over the prefix's existing system
    DLLs, leaving the user profile (drive_c/users — worlds, settings, login)
    untouched. Only the managed prefix on the managed engine is modified.
    """
    engine = proton_path()
    pfx = Path(prefix or PFX)
    if not _managed_runtime_guards(pfx, engine):
        return False
    if pfx.is_symlink():
        raise BolError(
            "The managed Wine prefix is an unsafe symbolic link; "
            "run Install / Update to rebuild its local layout.")
    try:
        resolved_root = pfx.resolve(strict=True)
        operations = []
        for engine_rel, prefix_rel in _runtime_arch_dirs(
                managed_engine(engine)):
            src_dir = Path(engine) / engine_rel
            dst_dir = pfx / prefix_rel
            if not src_dir.is_dir() or not dst_dir.is_dir():
                continue
            if dst_dir.is_symlink():
                raise BolError(
                    "The managed Wine prefix has an unsafe system link; "
                    "run Install / Update to rebuild it.")
            dst_dir.resolve(strict=True).relative_to(resolved_root)
            # Deliberate boundary: only refresh DLLs the prefix ALREADY has.
            # The engine's windows dir holds Wine's full builtin set; a
            # prefix's system dir is the subset wineboot installed, and Wine
            # loads the rest straight from the engine dir. Injecting
            # engine-only DLLs here would disturb that redirection, so a DLL
            # the prefix lacks is intentionally left absent (issue #135).
            for source in sorted(src_dir.glob("*.dll")):
                target = dst_dir / source.name
                if (target.exists() or target.is_symlink()) \
                        and _dll_differs(source, target):
                    operations.append((source, target))
    except BolError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise BolError(
            "The managed Wine prefix has an unsafe system layout; "
            "run Install / Update to rebuild it.") from exc

    if not operations:
        return False
    require_prefix_idle(pfx, "refresh the managed Wine runtime")
    changed = False
    for source, target in operations:
        changed |= _replace_managed_dll(source, target)
    if changed:
        ok("Managed Wine runtime refreshed to %s." %
           managed_engine(engine).build_rev)
    return changed


def prune_engine_dll_backups(prefix=None):
    """Delete the refresh's copies of DLLs any Wine engine builds again.

    An engine update used to leave a copy of every system DLL it replaced
    beside it -- some 1,100 of Wine's own DLLs, over a gigabyte -- which
    nothing ever restored (#289). Copies of anything that did not come from an
    engine stay. Only the managed prefix is touched. Returns the bytes freed.
    """
    pfx = Path(prefix or PFX)
    if not _managed_runtime_guards(pfx, proton_path()) or pfx.is_symlink():
        return 0
    freed = 0
    try:
        resolved_root = pfx.resolve(strict=True)
    except (OSError, RuntimeError):
        return 0
    for _engine_rel, prefix_rel in _MANAGED_RUNTIME_ARCH_DIRS:
        folder = pfx / prefix_rel
        try:
            if folder.is_symlink() or not folder.is_dir():
                continue
            folder.resolve(strict=True).relative_to(resolved_root)
            backups = sorted(folder.glob("*" + _RUNTIME_BACKUP_SUFFIX))
        except (OSError, RuntimeError, ValueError):
            continue
        for backup in backups:
            if backup.is_symlink() or not backup.is_file() \
                    or not _is_wine_built_dll(backup):
                continue
            try:
                size = backup.stat().st_size
                backup.unlink()
            except OSError:
                continue
            freed += size
    if freed:
        info("Removed %d MB of old Wine DLL copies from the Wine prefix."
             % round(freed / 1024 ** 2))
    return freed


def stop_prefix_procs(prefix: Path, grace=5, kill_grace=2):
    """Stop a prefix, including children spawned during shutdown.

    A one-shot PID snapshot misses services which wineserver/explorer creates
    while their parents are exiting. Keep rescanning through both TERM and KILL
    phases, and do not let an offline registry writer proceed until the prefix
    is demonstrably idle.
    """
    prefix = Path(prefix)
    seen = set()
    term_sent = set()
    deadline = time.monotonic() + max(0, grace)

    while True:
        live = set(prefix_processes(prefix))
        if not live:
            return len(seen), 0
        seen.update(live)
        for pid in live - term_sent:
            try:
                os.kill(pid, 15)
            except (ProcessLookupError, PermissionError):
                pass
            term_sent.add(pid)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.1, remaining))

    forced = set()
    kill_deadline = time.monotonic() + max(0, kill_grace)
    while True:
        live = set(prefix_processes(prefix))
        if not live:
            return len(seen), len(forced)
        seen.update(live)
        for pid in live:
            try:
                os.kill(pid, 9)
            except (ProcessLookupError, PermissionError):
                pass
            else:
                forced.add(pid)
        remaining = kill_deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.1, remaining))

    live = prefix_processes(prefix)
    if live:
        raise BolError(
            f"Could not stop {len(live)} Wine/Proton process(es) for this "
            "prefix; refusing unsafe offline changes."
        )
    return len(seen), len(forced)


def headless_setup_env(env, native_cryptbase=False):
    """Prevent non-graphical Wine setup helpers from initialising a GPU."""
    result = dict(env)
    result.pop("DISPLAY", None)
    result.pop("WAYLAND_DISPLAY", None)
    result.pop("XAUTHORITY", None)
    result.pop("PROTON_ENABLE_WAYLAND", None)
    result["SDL_VIDEODRIVER"] = "dummy"
    setup_keys = {"cryptbase", "winevulkan", "dxgi", "d3d11", "d3d12",
                  "mscoree"}
    current = [
        item for item in result.get("WINEDLLOVERRIDES", "").split(";")
        if item and item.partition("=")[0].strip().lower() not in setup_keys
    ]
    # Prefer only the verified, self-contained native RNG seeded above. Older
    # native implementations could recurse through advapi32, so retain the
    # builtin-only behavior when no safe DLL was staged.
    cryptbase = "cryptbase=n,b" if native_cryptbase else "cryptbase=b"
    # The managed engine ships no Wine Mono from native24 on, and a prefix
    # being created would otherwise stop to download and install one.
    overrides = [cryptbase, "winevulkan=", "dxgi=", "d3d11=", "d3d12=",
                 "mscoree="]
    result["WINEDLLOVERRIDES"] = ";".join(overrides + current)
    return result


# How many times kill_wine() was asked for in this process. A launch that
# would start the game again by itself does not once it was, even when there
# was nothing left to stop (bol.launch, #526).
kill_requests = 0


def kill_wine():
    """Explicit GUI action: stop only this application's Wine prefixes --
    the GDK engine's and the one the UWP builds run in (bol.uwp).

    Returns how many processes it stopped.
    """
    global kill_requests
    kill_requests += 1
    stopped, forced = stop_prefix_procs(active_prefix())
    if WINE_UWP_PREFIX.is_dir():
        more, more_forced = stop_prefix_procs(WINE_UWP_PREFIX)
        stopped += more
        forced += more_forced
    if stopped:
        ok(f"Stopped {stopped} BedrockOnLinux process(es)"
           + (f" ({forced} forced)." if forced else "."))
        return stopped
    # In a Flatpak, the game of a launcher that has since closed runs in a
    # sandbox of its own, out of reach from here (#580).
    from . import sessionkeeper
    if (sessionkeeper.ask("stop") or {}).get("stopped"):
        ok("Stopped the Minecraft session of another Flatpak sandbox.")
    elif is_flatpak() and _lock_busy(DATA / ".launch.lock") \
            and profile_lock_holder()[0] == "unknown":
        warn(unseen_session_message("stop Minecraft"))
    else:
        info("No BedrockOnLinux Wine process is running.")
    return stopped


# What Minecraft keeps inside the prefix for the player: every world, pack,
# skin and screenshot, and the game's own settings, one folder per edition.
# Dungeons II's saves are where the engine keeps them (xgameruntime patches
# 0044 and 0045). Wine rebuilds everything else around them.
_GAME_DATA_GLOBS = (
    "drive_c/users/*/AppData/Roaming/Minecraft Bedrock*",
    "drive_c/users/*/AppData/Local/XGameSave",
    "drive_c/users/*/AppData/Local/PersistentLocalStorage",
)
# Beside COMPAT, so that setting the old tree aside is a rename.
_REPAIR_LEFTOVER = ".compatdata-repair-"


def _game_data_folders(prefix):
    """Minecraft's folders inside ``prefix``, as paths relative to it.

    Only a path with no symlink anywhere in it counts. Proton links
    drive_c/users/<login> to steamuser, and the same folder reached through
    that link is not a second one to move; a folder a link leads out of the
    prefix is not at risk either, since rmtree never follows a link.
    """
    prefix = Path(prefix)
    if prefix.is_symlink() or not prefix.is_dir():
        return []
    root = prefix.resolve(strict=True)
    found = []
    for folder in sorted(folder for pattern in _GAME_DATA_GLOBS
                         for folder in prefix.glob(pattern)):
        relative = folder.relative_to(prefix)
        if folder.is_symlink() or not folder.is_dir() \
                or folder.resolve(strict=True) != root / relative:
            continue
        found.append(relative)
    return found


def _discard_repair_leftovers():
    """Delete what an interrupted repair left beside COMPAT.

    A leftover still holding Minecraft's folders was interrupted before they
    moved, so it is named instead of deleted.
    """
    for leftover in COMPAT.parent.glob(_REPAIR_LEFTOVER + "*"):
        try:
            if leftover.is_symlink() or not leftover.is_dir():
                continue
            if _game_data_folders(leftover / PFX.relative_to(COMPAT)):
                warn("An interrupted repair left Minecraft worlds and "
                     f"settings in {leftover}; it was not deleted.")
                continue
        except (OSError, RuntimeError):
            continue
        open_folders_inside(leftover)
        shutil.rmtree(leftover, ignore_errors=True)


def _reset_compat_keeping_game_data():
    """Delete the compatibility tree except Minecraft's own folders.

    Returns the folders kept. The worlds, packs and settings live inside the
    prefix, and Repair is for Wine's part of it: deleting them along with it
    cost players their worlds, while the button promised to keep them
    (#253). Everything that decides whether a world survives is a rename
    done before any delete: the old tree moves aside, Minecraft's folders
    move into an otherwise empty new prefix, which Wine completes around them
    on the next launch, and only then is the rest deleted. The GUI repairs on
    a daemon thread, so closing the launcher during that long delete must
    cost no world either.
    """
    _discard_repair_leftovers()
    try:
        keep = _game_data_folders(PFX)
        # Repair is for Wine's part: the engine that made the setup is still
        # the one Automatic keeps (#442).
        maker = prefix_made_by(PFX)
        old = Path(tempfile.mkdtemp(prefix=_REPAIR_LEFTOVER,
                                    dir=COMPAT.parent))
    except (OSError, RuntimeError) as exc:
        die("Repair stopped before deleting anything: the Wine prefix "
            f"could not be read ({exc}).")
    try:
        os.rename(COMPAT, old)
    except OSError as exc:
        old.rmdir()
        die("Repair stopped before deleting anything: the Wine prefix "
            f"could not be set aside ({exc}).")
    old_pfx = old / PFX.relative_to(COMPAT)
    moved = []
    try:
        for relative in keep:
            (PFX / relative).parent.mkdir(parents=True, exist_ok=True)
            os.rename(old_pfx / relative, PFX / relative)
            moved.append(relative)
    except OSError as exc:
        try:
            for relative in reversed(moved):
                os.rename(PFX / relative, old_pfx / relative)
            # Only the empty folders made for them are left in the new tree.
            for path, _dirs, _files in os.walk(COMPAT, topdown=False):
                os.rmdir(path)
            os.rename(old, COMPAT)
        except OSError:
            die(f"Repair stopped half-way ({exc}). Nothing was deleted: the "
                f"old Wine prefix is in {old}, and the Minecraft folders "
                f"already moved out of it are in {PFX}.")
        die("Repair stopped before deleting anything: Minecraft's worlds "
            f"and settings could not be moved into the new prefix ({exc}).")
    if maker:
        try:
            PFX.mkdir(parents=True, exist_ok=True)
            (PFX / ENGINE_MAKER_MARKER).write_text(maker + "\n",
                                                   encoding="utf-8")
        except OSError:
            pass
    # A read-only folder in it made a repair that was done read as one that
    # had failed, and left the old prefix on the drive for good.
    open_folders_inside(old)
    shutil.rmtree(old)
    return keep


def reset_prefix():
    # Repair must never delete an explicit third-party prefix.
    with prefix_operation_lock("repair the Wine prefix"):
        stop_prefix_procs(PFX)
        require_prefix_idle(PFX, "repair the Wine prefix")
        kept = []
        if COMPAT.is_symlink() or (
                COMPAT.exists() and not COMPAT.is_dir()):
            # Never follow a damaged or dangling compatibility-tree link.
            COMPAT.unlink()
        elif COMPAT.exists():
            kept = _reset_compat_keeping_game_data()
        ok("Wine prefix reset — rebuilt on next launch."
           + (" Minecraft worlds and settings were kept." if kept else ""))


OPTIONS_REL = ("drive_c/users/steamuser/AppData/Roaming/Minecraft Bedrock/"
               "Users/Shared/games/com.mojang/minecraftpe/options.txt")

# Minecraft saves options.txt by truncating the file and streaming the whole
# thing back. A crash in that window — and the game does crash on Wine with an
# unhandled page fault — leaves the file cut off mid-write, and every setting
# past the cut silently reads as its default next time (#175). The tail is
# where the graphics mode, the tutorial flags and the entire keyboard-mapping
# block live, which is why those are the ones players notice losing. The write
# is the game's, so it cannot be made atomic from here; keep a copy of the last
# intact file instead and put it back when the game leaves a torn one behind.
OPTIONS_BACKUP_SUFFIX = ".bol-backup"

_MULTIPLAYER_WARNING_KEY = b"do_not_show_multiplayer_online_safety_warning"


def _options_backup_path(options_path: Path) -> Path:
    return options_path.with_name(options_path.name + OPTIONS_BACKUP_SUFFIX)


def _read_bytes(path: Path):
    """The file's contents, or None when it cannot be read at all."""
    try:
        return path.read_bytes()
    except OSError:
        return None


def _options_intact(data) -> bool:
    """Whether *data* is a finished options.txt rather than a cut-off write.

    Minecraft terminates every line it writes, so a file that stops without a
    line ending stopped in the middle of being written. Demanding at least one
    parsed ``key:value`` on top of that keeps an empty or shredded file from
    being mistaken for a good copy worth keeping.
    """
    if not data or not data.endswith(b"\n"):
        return False
    return any(b":" in line for line in data.splitlines())


def _write_file_atomically(path: Path, data: bytes) -> bool:
    """Replace *path* with *data* in one step, or leave it exactly as it was.

    Writing in place is what produces a half-file if anything interrupts the
    write; a rename cannot be observed halfway through.
    """
    tmp = None
    try:
        handle_fd, name = tempfile.mkstemp(
            dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        tmp = Path(name)
        with os.fdopen(handle_fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(tmp), str(path))
        return True
    except OSError:
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass
        return False


def _options_files(prefix=None):
    """Every settings file the game may be using, across accounts."""
    root = active_prefix() if prefix is None else Path(prefix)
    try:
        return find_options_files(root)
    except OSError:
        return []


def _prefix_is_idle(prefix_idle=None) -> bool:
    """Whether nothing in the prefix can still be writing the settings file.

    Callers that have already waited for the prefix to settle pass their
    answer in rather than paying for a second scan.
    """
    if prefix_idle is not None:
        return bool(prefix_idle)
    try:
        return not prefix_processes(active_prefix())
    except OSError:
        return False


def snapshot_game_options(prefix=None) -> int:
    """Keep a copy of each intact options.txt before the game rewrites it.

    Only an intact file may replace a kept copy. If the previous session
    already left a torn one behind, the good copy from before it is the whole
    point and has to survive.
    """
    kept = 0
    for path in _options_files(prefix):
        data = _read_bytes(path)
        if not _options_intact(data):
            continue
        backup = _options_backup_path(path)
        if _read_bytes(backup) == data:
            kept += 1
            continue
        if _write_file_atomically(backup, data):
            kept += 1
    return kept


def restore_truncated_game_options(prefix=None, prefix_idle=None):
    """Put back any options.txt the game left cut off mid-write (#175).

    Deliberately narrow: it restores only from a copy this launcher took
    itself, and only over a file that cannot be a finished save. A settings
    file the game wrote to the end is never touched, however much it changed.
    """
    restored = []
    for path in _options_files(prefix):
        if _options_intact(_read_bytes(path)):
            continue
        kept = _read_bytes(_options_backup_path(path))
        if not _options_intact(kept):
            continue
        if not _prefix_is_idle(prefix_idle):
            # The game is still shutting down and may yet finish its save.
            return restored
        if _write_file_atomically(path, kept):
            restored.append(path)
    if restored:
        warn("Minecraft was interrupted while saving its settings and left "
             "options.txt cut off — the last complete copy has been restored. "
             "Settings changed during that session may need setting again.")
    return restored


def _set_option_line(data: bytes, key: bytes, value: bytes):
    """*data* with one ``key:value`` line set, or None when already set.

    Rewrites only the line it owns. Every other byte — the file's CRLF
    terminators, the key order, and any line this launcher does not
    understand — is carried over untouched, because Minecraft's own writer
    produced them and is the only thing that should be changing them.
    """
    newline = b"\r\n" if b"\r\n" in data else b"\n"
    lines = data.splitlines(keepends=True)
    for index, line in enumerate(lines):
        body = line.rstrip(b"\r\n")
        name, separator, current = body.partition(b":")
        if separator and name.strip() == key:
            if current.strip() == value:
                return None
            lines[index] = key + b":" + value + (line[len(body):] or newline)
            return b"".join(lines)
    return data + key + b":" + value + newline


def patch_options(prefix_idle=None):
    """Turn off Minecraft's repeated online-multiplayer safety warning.

    This runs once the game has exited, so it has to be sure the game is
    really gone first: two processes truncating and rewriting the same
    settings file is precisely how one ends up cut in half (#175).
    """
    # Every settings file, not only the signed-out one: a signed-in game
    # reads its account's own, and Preview keeps a folder of its own.
    changed = False
    for opt in _options_files(PFX) or [PFX / OPTIONS_REL]:
        data = _read_bytes(opt)
        if not _options_intact(data):
            continue
        updated = _set_option_line(data, _MULTIPLAYER_WARNING_KEY, b"1")
        if updated is None:
            continue
        if not _prefix_is_idle(prefix_idle):
            return
        changed = _write_file_atomically(opt, updated) or changed
    if changed:
        ok("Multiplayer warning disabled")


# Up to 3.0.0 the launcher switched Minecraft's own Max Framerate off for each
# session, since under Wine it spins a core (#173): the player's value waited
# in this file beside options.txt, the setting read Unlimited, and the value
# went back once the game had exited. The launcher now paces the game just
# under that limit instead and leaves the file alone (#202), but a value an
# interrupted session of an older version left here still goes back.
FRAME_LIMIT_SUFFIX = ".bol-max-framerate"

_MAX_FRAMERATE_KEY = b"gfx_max_framerate"


def _frame_limit_path(options_path: Path) -> Path:
    return options_path.with_name(options_path.name + FRAME_LIMIT_SUFFIX)


def _option_line_int(data, key: bytes):
    """One ``key:value`` line of a settings file as an int, or None."""
    for line in (data or b"").splitlines():
        name, separator, value = line.partition(b":")
        if separator and name.strip() == key:
            try:
                return int(value.strip())
            except ValueError:
                return None
    return None


def _held_frame_limit(options_path: Path):
    """The Max Framerate an older session set aside and never put back."""
    try:
        value = int((_read_bytes(_frame_limit_path(options_path))
                     or b"").strip())
    except ValueError:
        return None
    return value if value > 0 else None


def game_frame_limit(options_path):
    """The player's own Max Framerate in one settings file, or None.

    A value an older version set aside still counts while the file reads
    Unlimited: that session ended before it could put it back — the launcher
    was killed, or the machine went down with the game.
    """
    if not options_path:
        return None
    path = Path(options_path)
    value = _option_line_int(_read_bytes(path), _MAX_FRAMERATE_KEY)
    if value is not None and value > 0:
        return value
    return _held_frame_limit(path) if value == 0 else None


def restore_game_frame_limits(prefix=None, prefix_idle=None):
    """Put back every Max Framerate an older version's session set aside.

    Runs before each game starts and after it exits. A file that still reads
    Unlimited gets the player's value back; one that reads anything else was
    changed in game since, and that newer choice is the one kept. A torn file
    is left for restore_truncated_game_options and retried after the next
    game.
    """
    restored = []
    for path in _options_files(prefix):
        held = _held_frame_limit(path)
        side = _frame_limit_path(path)
        if held is None:
            if side.exists():
                # Unreadable or not a limit: nothing in it can be put back.
                try:
                    side.unlink()
                except OSError:
                    pass
            continue
        if not _prefix_is_idle(prefix_idle):
            # The game may still be saving; the value waits for next time.
            return restored
        data = _read_bytes(path)
        if not _options_intact(data):
            continue
        if not _option_line_int(data, _MAX_FRAMERATE_KEY):
            updated = _set_option_line(data, _MAX_FRAMERATE_KEY,
                                       b"%d" % held)
            if updated is not None and not _write_file_atomically(path,
                                                                  updated):
                continue
            restored.append(path)
        try:
            side.unlink()
        except OSError:
            pass
    return restored


# The Servers tab keeps the player's own server list beside options.txt, in
# the same per-account folder (#188): one
# "<id>:<name>:<host>:<port>:<added>" line per server, in no particular
# order. Minecraft has no way to import a server, so a server every player
# should find there has to be written into that list before the game reads it.
SERVERS_FILE = "external_servers.txt"

# Records which defaults a list has already been offered, so a player who
# deletes one has deleted it for good.
SERVERS_SEEDED_SUFFIX = ".bol-seeded"

# The folder the game reads while nobody is signed in, and the only one that
# exists before the first launch.
SHARED_GAME_DATA_REL = OPTIONS_REL.rsplit("/", 1)[0]

# (name, host, port) of the servers this launcher puts in the Servers tab.
# The name is what the tile reads until the server itself answers.
DEFAULT_SERVERS = (
    ("Linesia", "play.linesia.net", 19132),
)


def _server_address(host, port):
    """One server's address, in the form the lists are compared by."""
    return "%s:%s" % (str(host).strip().lower(), str(port).strip())


def _server_entries(data):
    """The id and address of every server already in a Servers-tab list.

    A server's name is free to hold a colon of its own, so the address is
    read from the end of the line rather than by counting fields from the
    start. An id that cannot be read counts as none: it must not keep the
    address it belongs to from being seen as already listed.
    """
    entries = []
    for line in (data or b"").decode("utf-8", "replace").splitlines():
        fields = line.strip().split(":")
        if len(fields) < 5:
            continue
        try:
            index = int(fields[0])
        except ValueError:
            index = 0
        entries.append((index, _server_address(fields[-3], fields[-2])))
    return entries


def _server_line(index, name, host, port):
    """One external_servers.txt entry, as the game writes them."""
    # A colon in the name would read as the start of the address.
    label = str(name).replace(":", " ").strip()
    return ("%d:%s:%s:%s:%d\n"
            % (index, label, host, port, int(time.time()))).encode("utf-8")


def _servers_seed_path(path: Path) -> Path:
    return path.with_name(path.name + SERVERS_SEEDED_SUFFIX)


def _seed_servers_file(path: Path, servers):
    """Offer *servers* in one Servers-tab list; returns the names added."""
    data = _read_bytes(path) or b""
    if data and not data.endswith(b"\n"):
        # Never let a list the game left unterminated swallow the new entry.
        data += b"\n"
    entries = _server_entries(data)
    listed = {address for _index, address in entries}
    offered = set((_read_bytes(_servers_seed_path(path))
                   or b"").decode("utf-8", "replace").split())
    index = max([number for number, _address in entries] or [0])
    added, newly_offered = [], False
    for name, host, port in servers:
        address = _server_address(host, port)
        if address in offered:
            continue
        offered.add(address)
        newly_offered = True
        if address in listed:
            # The player added this server themselves: their own name for it
            # and their own place in the list stay as they are.
            continue
        index += 1
        data += _server_line(index, name, host, port)
        added.append(name)
    if not newly_offered:
        return []
    path.parent.mkdir(parents=True, exist_ok=True)
    if added and not _write_file_atomically(path, data):
        return []
    _write_file_atomically(_servers_seed_path(path),
                           ("\n".join(sorted(offered)) + "\n").encode("utf-8"))
    return added


def seed_default_servers(prefix=None, prefix_idle=None,
                         servers=DEFAULT_SERVERS):
    """Put the servers this launcher ships with in the game's Servers tab.

    This writes into a file the player edits in-game, so it may only ever add
    what that list has never been offered: a default that was deleted stays
    deleted, and a server the player added themselves keeps the name they
    gave it. Runs before the game starts, while nothing else can be writing
    the list — the game rewrites the whole file whenever the list changes.
    """
    root = active_prefix() if prefix is None else Path(prefix)
    if not servers or not _prefix_is_idle(prefix_idle):
        return []
    try:
        folders = find_game_data_dirs(root)
    except OSError:
        return []
    if not folders:
        # Before the first launch the game has created none of them; the
        # signed-out profile is the one it reads until an account is added.
        folders = [root / SHARED_GAME_DATA_REL]
    added = []
    for folder in sorted(folders):
        try:
            added += _seed_servers_file(folder / SERVERS_FILE, servers)
        except OSError:
            continue
    for name in dict.fromkeys(added):
        ok(f"{name} added to the Servers tab")
    return added


def _game_process_names():
    """The executable names a running game shows in its command line.

    Minecraft.Windows.exe always, and the selected build's own executable
    when it is another title of the family (Minecraft Dungeons, Dungeons II, Legends).
    Minecraft Dungeons II's is the game behind Unreal's bootstrap, which is
    what the launcher starts in its place (#501).
    """
    names = {b"Minecraft.Windows.exe"}
    try:
        from .games import game_executable, selected_edition, unreal_game
        from .util import load_settings

        settings = load_settings()
        game_dir = settings.get("game_dir")
        if game_dir:
            exe = game_executable(game_dir, selected_edition(settings))
            if exe is not None:
                names.add(exe.name.encode())
                unreal = unreal_game(game_dir, exe)
                if unreal:
                    names.add(unreal[0].name.encode())
    except Exception:
        pass
    return names


def _game_pids(proc=Path("/proc")):
    """The processes that are the game itself, in a managed prefix.

    Match only each process's own executable image (argv[0]), never the whole
    command line: launch wrappers such as umu-run, bwrap/pressure-vessel,
    proton, xodus-cli and Wine's start.exe carry the game's path as an
    argument before the game starts (and while lingering after it exits).
    Taking a wrapper for the game caused bol.virtual_desktop's
    desktop-bridge.exe to launch on the host ahead of Proton, starting
    wineserver without Proton's environment (including winebth.sys=d and
    ntsync/fsync), leaving Wine's HID stack unloaded and GameInput without a
    mouse.
    """
    names = {name.decode("utf-8", "replace").lower()
             for name in _game_process_names()}
    pids = prefix_processes(active_prefix())
    if WINE_UWP_PREFIX.is_dir():
        pids += prefix_processes(WINE_UWP_PREFIX)
    return [pid for pid in pids if _process_image(pid, proc) in names]


def _mc_running(proc=Path("/proc")):
    """Whether a real game executable is running in a managed prefix, and
    not only a wrapper that names it (_game_pids)."""
    return bool(_game_pids(proc))


def programs_seen(proc=Path("/proc")):
    """One line on what runs in the game's prefix, for a log.

    Written where a running Minecraft was expected and none was found: a
    game that runs and is not recognised then says why. Either its program
    has another name, or it is in a prefix the launcher does not take for
    its own (#540).
    """
    try:
        inside = set(prefix_processes(active_prefix()))
        names = sorted({_process_image(pid, proc) or "?" for pid in inside})
        said = ("programs in its Wine prefix: "
                + (", ".join(names) if names else "none"))
        wanted = {name.decode("utf-8", "replace").lower()
                  for name in _game_process_names()}
        for entry in sorted(Path(proc).glob("[0-9]*")):
            pid = int(entry.name)
            if pid in inside or _process_image(pid, proc) not in wanted:
                continue
            other = _environ_prefix(pid, proc)
            said += (f"; {_process_image(pid, proc)} runs outside it, "
                     + (f"in {other}" if other is not None
                        else "in a prefix that cannot be read"))
        return said
    except Exception as error:
        return f"programs in its Wine prefix: unknown ({error})"
