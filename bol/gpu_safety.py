"""Fail-closed graphics checks which never open a GPU device.

The launcher must not call Vulkan/OpenGL merely to decide whether Vulkan is
safe: on a broken proprietary driver, that probe itself can panic the kernel.
Everything here is obtained from the existing X server, sysfs, or text logs.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

from . import filelock
from .config import DATA, GAMES, WINEGDK_BUILD_REV
from .log import BolError, die, warn
from .util import env_flag, launcher_command, steam_app_id

try:
    # ``games`` is shared by isolated profiles. Following that link back to
    # its parent keeps the interlock global to every profile while preserving
    # the normal and relocated main-data roots.
    _GPU_STATE_ROOT = GAMES.resolve(strict=False).parent
except (OSError, RuntimeError) as exc:
    raise BolError(
        f"Cannot locate the shared GPU-safety state directory: {exc}"
    ) from exc

GPU_LAUNCH_MARKER = _GPU_STATE_ROOT / ".gpu-launch-in-progress.json"
GPU_SAFETY_ACK = _GPU_STATE_ROOT / ".gpu-safety-ack.json"
_STATE_VERSION = 2
_LEGACY_MARKER_VERSION = 1


@dataclass(frozen=True)
class GpuSafetyAcknowledgementStatus:
    code: str
    can_acknowledge: bool
    message: str
    marker_present: bool = False
    previous_boot_fault: bool = False


def acknowledge_gpu_crash_command() -> str:
    """The acknowledgement command line for the running installation."""
    return launcher_command("doctor", "--acknowledge-gpu-crash")


def unsafe_gpu_override_command(
        environ: Optional[Mapping[str, str]] = None) -> str:
    """A command line that starts this installation with the override set.

    The variable has to reach the launcher's own process. The Advanced
    custom-environment setting only reaches the game, and the bare
    "BOL_ALLOW_UNSAFE_GPU=1" this message used to end on is a shell
    assignment that reached no program at all (#301). ``env`` rather than a
    shell assignment: it means the same in every shell. ``flatpak run``
    passes the caller's environment on, but ``--env`` says it explicitly.
    """
    command = launcher_command(environ=environ)
    flatpak = "flatpak run "
    if command.startswith(flatpak):
        return (flatpak + "--env=BOL_ALLOW_UNSAFE_GPU=1 "
                + command[len(flatpak):])
    return "env BOL_ALLOW_UNSAFE_GPU=1 " + command


def _steam_shortcut_override_hint(env: Mapping[str, str]) -> str:
    """Where the override goes when Steam starts the launcher.

    Steam takes a shortcut's Target as one program path: a Target of
    "env BOL_ALLOW_UNSAFE_GPU=1 <launcher>" names a file that does not
    exist, and nothing starts. The variable belongs in the launch options,
    in front of %command%. Only said when Steam started this launcher.
    """
    if not steam_app_id(env):
        return ""
    return (" In a Steam shortcut, keep Target as the program alone and "
            "start its launch options with 'BOL_ALLOW_UNSAFE_GPU=1 "
            "%command%' (for example 'BOL_ALLOW_UNSAFE_GPU=1 %command% "
            "play'); take it out again after that start.")


class InterruptedLaunchProblem(str):
    """A refusal that comes from the interrupted-launch marker.

    It reads as the plain message everywhere. require_safe_graphics_session
    tells it apart from a driver or display fault, whose advice (repair the
    driver, reboot) does not fit a game that was open at shutdown.
    """


def _x11_session(env: Mapping[str, str]) -> bool:
    session = (env.get("XDG_SESSION_TYPE") or "").strip().lower()
    if session:
        return session == "x11"
    return bool(env.get("DISPLAY")) and not bool(env.get("WAYLAND_DISPLAY"))


# Root-window properties that steamcompmgr itself writes on the Xwayland
# server it runs. GAMESCOPECTRL_* and the other GAMESCOPE* names are a control
# channel that the Steam client writes on whatever display it is on, an
# ordinary desktop included, and they stay on the root until that X server
# exits. Matching those took a KDE or GNOME desktop that had run Steam for a
# Game Mode session and hid the launcher whenever the game started (#293).
_GAMESCOPE_COMPOSITOR_ATOMS = frozenset({
    b"GAMESCOPE_FOCUSABLE_APPS",
    b"GAMESCOPE_FOCUSABLE_WINDOWS",
    b"GAMESCOPE_FOCUSED_APP",
    b"GAMESCOPE_FOCUSED_APP_GFX",
    b"GAMESCOPE_FOCUSED_WINDOW",
    b"GAMESCOPE_XWAYLAND_SERVER_ID",
})


def _gamescope_root_atoms(env: Mapping[str, str]) -> bool:
    """True when the X display's root window carries Gamescope's own atoms.

    The compositor identifies itself on the root window of the Xwayland server
    it runs (see _GAMESCOPE_COMPOSITOR_ATOMS). This is protocol only: it opens
    no GPU, exactly like the RandR probe beside it.

    Reading them matters because the environment is not a reliable witness. A
    Flatpak sandbox does not forward ``GAMESCOPE_WAYLAND_DISPLAY``, so in Steam
    Deck Game Mode the packaged launcher saw an ordinary X11 session reporting
    zero RandR providers and refused to start, while the AppImage on the same
    Deck was fine. Connecting an external monitor made a provider appear and
    was the only known way out (issue #127).
    """

    if not (env.get("DISPLAY") or "").strip():
        return False
    try:
        import ctypes

        xlib = ctypes.cdll.LoadLibrary("libX11.so.6")
        xlib.XOpenDisplay.restype = ctypes.c_void_p
        xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        xlib.XDefaultRootWindow.restype = ctypes.c_ulong
        xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        xlib.XListProperties.restype = ctypes.POINTER(ctypes.c_ulong)
        xlib.XListProperties.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_int)]
        xlib.XGetAtomName.restype = ctypes.c_void_p
        xlib.XGetAtomName.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        xlib.XFree.argtypes = [ctypes.c_void_p]
        xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    except (OSError, AttributeError):
        return False

    display = xlib.XOpenDisplay(str(env["DISPLAY"]).encode())
    if not display:
        return False
    display = ctypes.c_void_p(display)
    try:
        count = ctypes.c_int(0)
        atoms = xlib.XListProperties(
            display, xlib.XDefaultRootWindow(display), ctypes.byref(count))
        if not atoms:
            return False
        try:
            for index in range(count.value):
                name = xlib.XGetAtomName(display, atoms[index])
                if not name:
                    continue
                try:
                    if ctypes.string_at(name) in _GAMESCOPE_COMPOSITOR_ATOMS:
                        return True
                finally:
                    xlib.XFree(ctypes.c_void_p(name))
        finally:
            xlib.XFree(ctypes.cast(atoms, ctypes.c_void_p))
    except Exception:
        return False
    finally:
        xlib.XCloseDisplay(display)
    return False


def _nested_gamescope_session(env: Mapping[str, str], atom_probe=None) -> bool:
    """True only for an explicitly identified nested Gamescope session.

    Gamescope's Xwayland server legitimately reports zero RandR providers even
    while the compositor is presenting through a healthy DRM/Vulkan device.
    Generic Steam or Steam Deck flags are deliberately insufficient: they can
    also be present on an ordinary direct-Xorg desktop, where zero providers
    remains a useful failure signal.

    The environment is checked first because it costs nothing; the root-window
    atoms are what still identify the session once a sandbox has dropped those
    variables.
    """

    if (env.get("GAMESCOPE_WAYLAND_DISPLAY") or "").strip():
        return True
    for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP",
                "DESKTOP_SESSION"):
        value = (env.get(key) or "").strip().lower()
        parts = re.split(r"[:;,\s]+", value)
        if any(part == "gamescope" or part.startswith("gamescope-")
               for part in parts):
            return True
    probe = _gamescope_root_atoms if atom_probe is None else atom_probe
    return bool(probe(env))


def in_gamescope_session(environ: Optional[Mapping[str, str]] = None,
                         atom_probe=None) -> bool:
    """Whether this process is running inside a nested Gamescope session.

    Steam Game Mode is the case that matters to callers: it shows one
    application window at a time, so a launcher window there stands between
    Steam and the game.
    """
    env = os.environ if environ is None else environ
    return _nested_gamescope_session(env, atom_probe)


def _xrandr_provider_count(env: Mapping[str, str], runner=None) -> Optional[int]:
    binary = shutil.which("xrandr")
    # Supplying a runner is the unit-test seam; it must not depend on whether
    # the test host happens to install xrandr.
    if not binary and runner is not None:
        binary = "xrandr"
    if not binary:
        return None
    runner = runner or subprocess.run
    try:
        result = runner(
            [binary, "--listproviders"],
            env=dict(env),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=4,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if getattr(result, "returncode", 1) != 0:
        return None
    match = re.search(r"Providers:\s*number\s*:\s*(\d+)",
                      getattr(result, "stdout", ""), re.IGNORECASE)
    return int(match.group(1)) if match else None


def _randr_provider_count(env: Mapping[str, str]) -> Optional[int]:
    """The X server's RandR provider count, asked through libXrandr.

    It is the request ``xrandr --listproviders`` makes, for systems that have
    the library but not that program. The Flatpak's GNOME runtime is one:
    without this, the packaged launcher could verify a provider on no X11
    session at all, so a healthy desktop was refused, and Steam Deck Game Mode
    never reached the Gamescope exemption, which only a counted zero gets
    (#259). Protocol only, like the root-window probe: it opens no GPU.
    """

    display_name = (env.get("DISPLAY") or "").strip()
    if not display_name:
        return None
    try:
        import ctypes

        class ProviderResources(ctypes.Structure):
            _fields_ = [("timestamp", ctypes.c_ulong),
                        ("nproviders", ctypes.c_int),
                        ("providers", ctypes.POINTER(ctypes.c_ulong))]

        xlib = ctypes.cdll.LoadLibrary("libX11.so.6")
        xrandr = ctypes.cdll.LoadLibrary("libXrandr.so.2")
        xlib.XOpenDisplay.restype = ctypes.c_void_p
        xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        xlib.XDefaultRootWindow.restype = ctypes.c_ulong
        xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
        two_ints = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
                    ctypes.POINTER(ctypes.c_int)]
        xrandr.XRRQueryExtension.argtypes = two_ints
        xrandr.XRRQueryVersion.argtypes = two_ints
        xrandr.XRRGetProviderResources.restype = ctypes.POINTER(
            ProviderResources)
        xrandr.XRRGetProviderResources.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong]
        xrandr.XRRFreeProviderResources.argtypes = [
            ctypes.POINTER(ProviderResources)]
    except (OSError, AttributeError):
        return None

    display = xlib.XOpenDisplay(display_name.encode())
    if not display:
        return None
    display = ctypes.c_void_p(display)
    try:
        major, minor = ctypes.c_int(0), ctypes.c_int(0)
        if not xrandr.XRRQueryExtension(
                display, ctypes.byref(major), ctypes.byref(minor)):
            return None
        if not xrandr.XRRQueryVersion(
                display, ctypes.byref(major), ctypes.byref(minor)):
            return None
        # Providers arrived in RandR 1.4. An older server answers the request
        # with an X error, and Xlib's default handler exits the process.
        if (major.value, minor.value) < (1, 4):
            return None
        resources = xrandr.XRRGetProviderResources(
            display, xlib.XDefaultRootWindow(display))
        if not resources:
            return None
        try:
            return max(0, int(resources.contents.nproviders))
        finally:
            xrandr.XRRFreeProviderResources(resources)
    except Exception:
        return None
    finally:
        xlib.XCloseDisplay(display)


def _boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def _sync_parent(path: Path) -> None:
    try:
        fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _read_state(path: Path) -> Optional[dict]:
    """Read a small regular JSON state file, rejecting links/oversized data."""

    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        with path.open("r", encoding="utf-8") as stream:
            raw = stream.read(65_537)
    except (OSError, UnicodeError):
        return None
    if len(raw) > 65_536:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _write_state_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    staged = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(staged, 0o600)
        os.replace(staged, path)
        _sync_parent(path)
    finally:
        staged.unlink(missing_ok=True)


def _pid_alive(pid) -> bool:
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _process_start(pid) -> Optional[int]:
    """When ``pid`` started, in clock ticks after boot, or None if unknown."""
    try:
        line = Path(f"/proc/{pid}/stat").read_text(errors="replace")
    except OSError:
        return None
    # Field 22. The command name before it is parenthesised and may itself
    # hold spaces or parentheses, so count from the last ')'.
    fields = line.rpartition(")")[2].split()
    try:
        return int(fields[19])
    except (IndexError, ValueError):
        return None


def _launcher_alive(state: dict) -> bool:
    """Whether the launcher that wrote a marker is still running.

    Its PID alone does not say. A Flatpak or a container starts every
    session in a PID namespace of its own, so the launcher of the next
    session tends to get the very PID the previous one recorded -- it can
    be the process asking -- and a launch whose launcher was killed with
    its container read as one still running, to be closed or force-stopped
    although nothing was left to stop (#299). Markers record the process's
    start time too; one written before that keeps the PID-only answer.
    """
    pid = state.get("launcher_pid")
    if not _pid_alive(pid):
        return False
    if "launcher_start" not in state:
        # Written by an older launcher: this process would have recorded
        # its start time, so its own PID there can only be a recycled one.
        return pid != os.getpid()
    started = state.get("launcher_start")
    if started is None:
        return True
    return _process_start(pid) == started


def _written_here(state: dict) -> bool:
    """Whether this very launcher process wrote a marker.

    By PID and start time both: a marker without the start time predates
    it, and its PID can only be a recycled one (see _launcher_alive).
    """
    if state.get("launcher_pid") != os.getpid() or "launcher_start" not in \
            state:
        return False
    return state.get("launcher_start") == _process_start(os.getpid())


def _held_here() -> bool:
    from .prefix import held_here
    return held_here()


def session_running_here(path: Optional[Path] = None) -> bool:
    """Whether a game session of this launcher is going on right now.

    Its marker says "running", this process wrote it, and this process
    holds the profile's lock. A problem report written meanwhile read that
    marker as one to close or force-stop (#418): it is the game being
    played.
    """
    marker = Path(path) if path is not None else GPU_LAUNCH_MARKER
    boot = _boot_id()
    for candidate in _all_markers(marker):
        state = _read_state(candidate)
        if (state and state.get("version") == _STATE_VERSION
                and state.get("phase") == "running" and boot
                and state.get("boot_id") == boot and _written_here(state)):
            return _held_here()
    return False


_TOKEN = re.compile(r"[0-9a-f]{32}")


def _session_markers(marker: Path) -> list:
    """The records of sessions that started while another one was running.

    Profiles can play at the same time, each in its own launcher process, and
    a record names one launcher. The first session keeps the marker's own
    name, as every release has written it; each further one writes
    ``<name>.<token>.json`` beside it.
    """
    stem = marker.name[:-len(".json")] if marker.name.endswith(".json") \
        else marker.name
    try:
        return sorted(marker.parent.glob(f"{stem}.*.json"))
    except OSError:
        return []


def _all_markers(marker: Path) -> list:
    return [marker] + _session_markers(marker)


def _session_marker(marker: Path, token: str) -> Path:
    stem = marker.name[:-len(".json")] if marker.name.endswith(".json") \
        else marker.name
    return marker.with_name(f"{stem}.{token}.json")


def _marker_for_token(marker: Path, token: str) -> Path:
    """The file holding the record ``token`` owns: the marker or a sibling."""
    state = _read_state(marker)
    if state and secrets.compare_digest(str(state.get("token", "")), token):
        return marker
    if _TOKEN.fullmatch(str(token)):
        return _session_marker(marker, token)
    return marker


def _concurrent_session(state: Optional[dict]) -> bool:
    """Whether a record is another launcher's session, running right now.

    That is another profile playing, not an incident: this boot, still in
    its running phase, written by a launcher that is alive and is not this
    process. Anything else about a record keeps meaning what it always has.
    """
    if not state or state.get("version") != _STATE_VERSION:
        return False
    if state.get("phase") != "running":
        return False
    boot = _boot_id()
    if not boot or state.get("boot_id") != boot:
        return False
    if state.get("launcher_pid") == os.getpid():
        return False
    return _launcher_alive(state)


def _home_session_over(home) -> bool:
    """Whether the profile at ``home`` has no game session left.

    A session holds its profile's launch lock from before the game starts,
    and hands it to the game's wrapper, which keeps it for as long as it
    runs. A lock that can be taken is a session that is over.
    """
    path = Path(home) / ".launch.lock"
    try:
        fd = os.open(filelock.lock_path(path), os.O_RDWR)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        filelock.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, path)
    except OSError:
        return False
    finally:
        os.close(fd)
    return True


def interrupted_launch_problem(path: Optional[Path] = None,
                               journal_runner=None) -> Optional[str]:
    """Describe a launch which never returned to the launcher.

    Presence is authoritative even if the JSON was torn by a power loss.  This
    is deliberately conservative: a stale marker is removed only by the
    explicit doctor acknowledgement after a reboot and inspection, by PLAY
    once nothing of its session is left in this boot, or by PLAY when the
    journal shows that its boot ended in a shutdown and no GPU fault. The
    record of another profile's session that is running now is not a
    problem.
    """

    marker = Path(path) if path is not None else GPU_LAUNCH_MARKER
    for candidate in _all_markers(marker):
        problem = _marker_problem(candidate, journal_runner)
        if problem:
            return problem
    return None


def _marker_problem(marker: Path, journal_runner=None) -> Optional[str]:
    command = acknowledge_gpu_crash_command()
    try:
        marker.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        return (
            "the launcher cannot inspect its persistent GPU safety marker; "
            f"repair the data-directory permissions, then run '{command}'"
        )
    state = _read_state(marker)
    if not state:
        # The acknowledgement cannot vouch for a record it cannot read, so
        # it is not the way out here (#299).
        return (
            "an interrupted Minecraft launch marker exists but is unreadable; "
            "once the graphics driver works, remove "
            f"'{marker}', or start once with BOL_ALLOW_UNSAFE_GPU=1"
        )
    if _concurrent_session(state):
        return None
    if state.get("version") == _LEGACY_MARKER_VERSION:
        # Schema 1 predates the durable wrapper-return phase. It cannot prove
        # whether Wine merely crashed in userspace (as in issue #31) or the GPU
        # session contributed to a hard lock, so never delete it implicitly.
        same_boot = bool(_boot_id() and state.get("boot_id") == _boot_id())
        if same_boot and _launcher_alive(state):
            return (
                "a legacy Minecraft GPU session is still marked active in "
                "this launcher; close or force-stop it instead of starting a "
                "second session"
            )
        when = ("during this boot" if same_boot
                else "before the last reboot/power loss")
        return (
            f"a legacy Minecraft GPU session did not return cleanly {when}; "
            "the old marker cannot distinguish a Wine crash from a graphics-"
            "driver failure, so after checking the driver and rebooting run "
            f"'{command}' once to acknowledge it"
        )
    if state.get("version") != _STATE_VERSION:
        return (
            "an interrupted Minecraft launch marker has an unsupported format; "
            "once the graphics driver works, remove "
            f"'{marker}', or start once with BOL_ALLOW_UNSAFE_GPU=1"
        )
    same_boot = bool(_boot_id() and state.get("boot_id") == _boot_id())
    if same_boot and _launcher_alive(state):
        return (
            "a Minecraft GPU session is still marked active in this launcher; "
            "close or force-stop it instead of starting a second session"
        )
    if same_boot:
        # PLAY retires this marker itself (retire_idle_current_boot_marker),
        # so the acknowledgement is not the next step for it.
        return (
            "the previous Minecraft GPU session did not return cleanly during "
            "this boot; once nothing of that session is left running, the "
            "next PLAY clears this record by itself — reboot first if the "
            "screen froze or the graphics misbehaved"
        )
    # This is already a new boot: "reboot before retrying" was no advice.
    ending = _previous_boot_ending(state, journal_runner)
    if ending.settled:
        # PLAY clears it (settle_previous_boot_markers): nothing to refuse.
        return None
    if ending.kind == "fault":
        return (
            "the previous Minecraft GPU session did not return cleanly before "
            "the last reboot, and the graphics driver reported a fault during "
            f"that boot (kernel: \"{ending.fault[:160]}\"); after repairing/"
            f"updating the driver, run '{command}' once to acknowledge it"
        )
    if ending.kind == "abrupt":
        return (
            "the previous Minecraft GPU session was still open when the "
            "computer stopped without shutting down (the system journal of "
            "that boot ends with no shutdown), as when it freezes, is forced "
            "off or loses power; if the screen froze, repair the graphics "
            f"driver first; otherwise run '{command}' once to acknowledge the "
            "interrupted launch"
        )
    return (
        "the previous Minecraft GPU session did not return cleanly before the "
        "last reboot/power loss, as when the computer is shut down with "
        "Minecraft still open; if the screen froze or the computer had to be "
        "forced off, repair the graphics driver first; otherwise run "
        f"'{command}' once to acknowledge the interrupted launch"
    )


# How systemd says a boot ended in a shutdown: the system manager reaching
# its shutdown targets, logind starting one, and the player's own service
# manager leaving with the session. Who logged a line is read from the
# fields the journal itself fills in (_PID, _COMM, _UID), which no program
# can set.
_SYSTEM_SHUTDOWN_UNITS = frozenset({
    "shutdown.target", "final.target", "poweroff.target", "reboot.target",
    "halt.target", "kexec.target", "soft-reboot.target",
    "systemd-poweroff.service", "systemd-reboot.service",
    "systemd-halt.service", "systemd-kexec.service",
    "systemd-soft-reboot.service",
})
_USER_EXIT_UNITS = frozenset({
    "shutdown.target", "exit.target", "systemd-exit.service",
})
_LOGIND_SHUTDOWN = re.compile(
    r"^system is (?:powering down|rebooting|halting|soft-rebooting)\b")
_JOURNAL_TAIL_FIELDS = ("MESSAGE,UNIT,USER_UNIT,JOB_TYPE,JOB_RESULT,"
                        "_PID,_UID,_COMM")
# Enough for the whole of a shutdown: it ends the boot, and the system
# manager logs a few hundred lines through it at most.
_JOURNAL_TAIL_ENTRIES = 600


@dataclass(frozen=True)
class _BootEnding:
    """How the boot a previous-boot marker was written in came to an end.

    ``kind`` is "fault" (the kernel logged a GPU fault in it, ``fault``
    holds the line), "stopped" (the system asked the launcher to stop
    while the game ran: the marker says so), "shutdown" (its journal ends
    in a shutdown after the game started), "abrupt" (its journal ends with
    none) or "unknown" (no journal of that boot to read).
    """
    kind: str
    fault: Optional[str] = None
    kernel_read: bool = False

    @property
    def settled(self) -> bool:
        return self.kind in ("stopped", "shutdown")


def _journal_field(entry: dict, name: str) -> str:
    value = entry.get(name)
    if isinstance(value, str):
        return value
    # journalctl writes a value that is not valid UTF-8 as a list of bytes.
    if isinstance(value, list) and all(
            isinstance(byte, int) and 0 <= byte < 256 for byte in value):
        return bytes(value).decode("utf-8", "replace")
    return ""


def _journal_entries(binary: str, runner, boot: str,
                     args: list) -> Optional[list]:
    """The entries of boot ``boot`` that journalctl gives for ``args``.

    None when journalctl failed. Every entry is checked to belong to that
    boot: given a boot it has no journal of, journalctl can answer with the
    entries of the current one and exit with 0.
    """
    try:
        result = runner(
            [binary, "-b", boot, *args, "--no-pager", "-o", "json"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if getattr(result, "returncode", 1) != 0:
        return None
    entries = []
    for line in (getattr(result, "stdout", "") or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and _journal_field(
                entry, "_BOOT_ID") == boot:
            entries.append(entry)
    return entries


def _ends_session(entry: dict) -> bool:
    """Whether a journal entry is the system or this user shutting down."""
    message = _journal_field(entry, "MESSAGE").strip().lower()
    pid = _journal_field(entry, "_PID")
    comm = _journal_field(entry, "_COMM")
    done = (_journal_field(entry, "JOB_TYPE") == "start"
            and _journal_field(entry, "JOB_RESULT") == "done")
    if pid == "1":
        if done and _journal_field(entry, "UNIT") in _SYSTEM_SHUTDOWN_UNITS:
            return True
        return message == "shutting down."
    if comm == "systemd-logind":
        return bool(_LOGIND_SHUTDOWN.match(message))
    if comm == "systemd" and _journal_field(entry, "_UID") == str(
            os.getuid()):
        return done and _journal_field(
            entry, "USER_UNIT") in _USER_EXIT_UNITS
    return False


def _realtime_us(entry: dict) -> Optional[int]:
    try:
        return int(_journal_field(entry, "__REALTIME_TIMESTAMP"))
    except ValueError:
        return None


def _previous_boot_ending(state: dict, journal_runner=None) -> _BootEnding:
    """Read how the boot of a previous-boot marker ended (see _BootEnding).

    The marker of a session still open when the computer went down stays
    behind whatever the reason, and it used to refuse PLAY until the player
    acknowledged it by hand, which a shutdown with Minecraft open did at
    every boot (#500). What the gate exists for is a session that froze the
    computer (#314): a shutdown asks the launcher to stop and ends the
    journal in a shutdown, a freeze does neither, and a driver fault leaves
    its kernel line.
    """
    stop = state.get("stop_requested")
    stopped = (isinstance(stop, int) and not isinstance(stop, bool)
               and stop >= 0)
    raw_boot = state.get("boot_id")
    boot = (raw_boot.replace("-", "").strip().lower()
            if isinstance(raw_boot, str) else "")
    binary = shutil.which("journalctl")
    if not binary and journal_runner is not None:
        binary = "journalctl"
    tail = None
    if binary and _TOKEN.fullmatch(boot):
        runner = journal_runner or subprocess.run
        tail = _journal_entries(
            binary, runner, boot,
            ["-n", str(_JOURNAL_TAIL_ENTRIES),
             f"--output-fields={_JOURNAL_TAIL_FIELDS}"])
    kernel_read = False
    if tail:
        kernel = _journal_entries(
            binary, runner, boot,
            ["-k", "-n", "5000", "--output-fields=MESSAGE"])
        if kernel:
            kernel_read = True
            line = _gpu_fault_line("\n".join(
                _journal_field(entry, "MESSAGE") for entry in kernel))
            if line is not None:
                return _BootEnding("fault", line, True)
    if stopped:
        return _BootEnding("stopped", kernel_read=kernel_read)
    if not tail:
        return _BootEnding("unknown")
    created = state.get("created")
    since = (created * 1_000_000 if isinstance(created, int)
             and not isinstance(created, bool) else None)
    for entry in tail:
        when = _realtime_us(entry)
        if (since is not None and when is not None and when >= since
                and _ends_session(entry)):
            return _BootEnding("shutdown", kernel_read=kernel_read)
    return _BootEnding("abrupt", kernel_read=kernel_read)


def _settleable_previous_boot_marker(state: Optional[dict]) -> bool:
    """A well-formed record of a session from an earlier boot."""
    if not state or state.get("version") != _STATE_VERSION:
        return False
    if state.get("phase") not in ("running", "wrapper_returned"):
        return False
    boot = _boot_id()
    marker_boot = state.get("boot_id")
    if (not boot or not isinstance(marker_boot, str) or not marker_boot
            or marker_boot == boot):
        return False
    token = state.get("token")
    created = state.get("created")
    return (isinstance(token, str) and bool(_TOKEN.fullmatch(token))
            and isinstance(created, int) and not isinstance(created, bool)
            and created >= 0)


def settle_previous_boot_markers(path: Optional[Path] = None,
                                 journal_runner=None) -> bool:
    """Clear the record of a session a shutdown ended, as PLAY starts.

    Only where the evidence says the computer shut down rather than froze:
    the system asked the launcher to stop while the game ran, or the
    journal of that boot ends in a shutdown; and its kernel log, when it
    can be read, holds no GPU fault. A boot whose journal ends with no
    shutdown, a GPU fault, and a boot nothing can be read about keep the
    refusal and its acknowledgement. Kernel and display checks still run
    after this.
    """
    marker = Path(path) if path is not None else GPU_LAUNCH_MARKER
    settled = False
    for candidate in _all_markers(marker):
        state = _read_state(candidate)
        if not _settleable_previous_boot_marker(state):
            continue
        ending = _previous_boot_ending(state, journal_runner)
        if not ending.settled or not disarm_gpu_launch(
                state["token"], candidate):
            continue
        settled = True
        when = time.strftime("%Y-%m-%d %H:%M",
                             time.localtime(state["created"]))
        if ending.kind == "stopped":
            why = ("the computer asked the launcher to stop while the game "
                   "ran, which a frozen one cannot do")
            if ending.kernel_read:
                why += ", and that boot's kernel log holds no graphics-" \
                       "driver fault"
        elif ending.kernel_read:
            why = ("the system journal of that boot ends in a normal "
                   "shutdown and holds no graphics-driver fault")
        else:
            why = "the journal of that boot ends in a normal shutdown"
        warn("Cleared the record of the Minecraft session started on "
             f"{when} that was still open when the computer shut down: "
             f"{why}. Kernel and display checks still apply.")
    return settled


def _replace_marker_under_override(marker: Path) -> None:
    """Remove the marker an overridden launch would otherwise stop at.

    BOL_ALLOW_UNSAFE_GPU=1 let require_safe_graphics_session through, and
    then arming this launch's own marker met the old one and refused anyway:
    the documented override could never get past an interrupted launch,
    which is what it was being used for ("even the env does not work").
    It is replaced here, at the moment this launch records its own, so a
    launch that fails before the game starts leaves the incident as it was.
    The caller holds the launch lock and proved the prefix idle, so no
    session can still own it.
    """
    try:
        info = marker.lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise BolError(
            f"The GPU safety marker '{marker}' cannot be inspected ({exc})."
        ) from exc
    if stat.S_ISDIR(info.st_mode):
        raise BolError(
            f"The GPU safety marker '{marker}' is a directory; remove it by "
            "hand.")
    state = _read_state(marker) or {}
    if not state:
        what = "an unreadable record"
    else:
        boot = _boot_id()
        when = ("this boot" if boot and state.get("boot_id") == boot
                else "an earlier boot")
        what = f"a record from {when} (phase {state.get('phase', 'unknown')})"
    marker.unlink()
    _sync_parent(marker)
    warn("BOL_ALLOW_UNSAFE_GPU=1: replaced the interrupted Minecraft launch "
         f"marker ({what}) with this launch's own. This start is at your "
         "own risk.")


def arm_gpu_launch(path: Optional[Path] = None,
                   environ: Optional[Mapping[str, str]] = None) -> str:
    """Durably mark a GPU launch immediately before spawning its process.

    Without the override, an existing marker refuses the launch, unless it
    is the record of another profile's session running right now: this
    session then records itself beside it. With BOL_ALLOW_UNSAFE_GPU=1, a
    marker that is not such a session is replaced by this launch's own.
    """

    marker = Path(path) if path is not None else GPU_LAUNCH_MARKER
    env = os.environ if environ is None else environ
    marker.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(16)
    payload = {
        "version": _STATE_VERSION,
        "engine_rev": WINEGDK_BUILD_REV,
        "phase": "running",
        "token": token,
        "boot_id": _boot_id(),
        "launcher_pid": os.getpid(),
        "launcher_start": _process_start(os.getpid()),
        "created": int(time.time()),
        # Whose session this is: its launch lock says when it is over.
        "home": str(DATA),
    }
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
    target = marker
    try:
        if env_flag(env.get("BOL_ALLOW_UNSAFE_GPU")):
            for stale in _all_markers(marker):
                if not _concurrent_session(_read_state(stale)):
                    _replace_marker_under_override(stale)
        try:
            fd = os.open(marker, flags, 0o600)
        except FileExistsError:
            if not _concurrent_session(_read_state(marker)):
                raise
            target = _session_marker(marker, token)
            fd = os.open(target, flags, 0o600)
    except FileExistsError as exc:
        raise BolError(
            "A previous Minecraft GPU launch is still marked interrupted. "
            "After inspecting the interrupted session and rebooting, run "
            f"'{acknowledge_gpu_crash_command()}' if no current graphics "
            "fault remains."
        ) from exc
    marker = target
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(marker, 0o600)
        _sync_parent(marker)
    except Exception:
        marker.unlink(missing_ok=True)
        raise
    return token


def disarm_gpu_launch(token: str, path: Optional[Path] = None) -> bool:
    """Clear only the marker owned by a GPU process which returned normally."""

    marker = Path(path) if path is not None else GPU_LAUNCH_MARKER
    marker = _marker_for_token(marker, token)
    state = _read_state(marker)
    if not state or not secrets.compare_digest(str(state.get("token", "")), token):
        return False
    try:
        marker.unlink()
    except OSError:
        return False
    _sync_parent(marker)
    return True


def mark_gpu_wrapper_returned(
        token: str, path: Optional[Path] = None) -> bool:
    """Persist that UMU returned before checking Wine's final teardown."""

    marker = Path(path) if path is not None else GPU_LAUNCH_MARKER
    marker = _marker_for_token(marker, token)
    state = _read_state(marker)
    if (not state or state.get("version") != _STATE_VERSION
            or state.get("phase") != "running"
            or not secrets.compare_digest(str(state.get("token", "")), token)):
        return False
    payload = dict(state)
    payload["phase"] = "wrapper_returned"
    payload["wrapper_returned"] = int(time.time())
    try:
        _write_state_atomic(marker, payload)
    except OSError:
        return False
    return True


def record_gpu_stop_request(token: str, path: Optional[Path] = None) -> bool:
    """Persist that the system asked the launcher to stop while the game ran.

    A computer that is shutting down sends SIGTERM to the launcher; a frozen
    one, or one forced off, sends nothing. When the game then fails to return
    within the stop grace, or the shutdown ends the launcher before its
    teardown, this is what tells the next boot that the session ended in a
    shutdown rather than a freeze (settle_previous_boot_markers).
    """

    marker = Path(path) if path is not None else GPU_LAUNCH_MARKER
    marker = _marker_for_token(marker, token)
    state = _read_state(marker)
    if (not state or state.get("version") != _STATE_VERSION
            or state.get("phase") not in ("running", "wrapper_returned")
            or not secrets.compare_digest(str(state.get("token", "")), token)):
        return False
    if "stop_requested" in state:
        return True
    payload = dict(state)
    payload["stop_requested"] = int(time.time())
    try:
        _write_state_atomic(marker, payload)
    except OSError:
        return False
    return True


def retire_idle_current_boot_marker(path: Optional[Path] = None) -> bool:
    """Clear an orphan marker only after the caller proved the prefix idle.

    UMU can return just before Wine's last helper or wineserver finishes its
    normal shutdown.  If that exceeds the launcher's grace period, retaining
    the marker is correct while those processes are live but must not turn
    into a permanent same-boot block after the prefix has stopped. The launch
    lock and idle-prefix check are owned by the caller.

    A marker left "running" goes too once the launcher that wrote it is gone:
    one killed with its terminal, its Flatpak or its container while the game
    ran. Nothing of that session is left -- the caller holds the launch lock,
    which the game's wrapper keeps for as long as it runs, and found the
    prefix idle -- and the machine never stopped, since this is the same
    boot. It used to block every launch until a reboot, which is what made a
    Guix container user delete the marker by hand (#299). An old-boot marker,
    a running marker whose launcher is still alive, malformed state, and
    token races remain untouched. Kernel, journal, and display-provider
    checks still run immediately after this recovery.

    The caller's lock and idle prefix are its own profile's. The record of
    another profile's session goes only once that profile's launch lock is
    free, which its game's wrapper holds for as long as it runs.
    """

    marker = Path(path) if path is not None else GPU_LAUNCH_MARKER
    retired = False
    for candidate in _all_markers(marker):
        retired = _retire_idle_marker(candidate) or retired
    return retired


def _retire_idle_marker(marker: Path) -> bool:
    state = _read_state(marker)
    if not state or state.get("version") != _STATE_VERSION:
        return False
    phase = state.get("phase")
    expected_fields = {
        "version", "engine_rev", "phase", "token", "boot_id",
        "launcher_pid", "created",
    }
    if phase == "wrapper_returned":
        expected_fields.add("wrapper_returned")
    elif phase != "running":
        return False
    # Markers written before the launcher's start time was recorded lack it,
    # and only a session asked to stop has a stop request.
    if (set(state) - {"launcher_start", "home", "stop_requested"}
            != expected_fields):
        return False
    home = state.get("home")
    foreign = False
    if home is not None:
        if not isinstance(home, str) or not home:
            return False
        try:
            foreign = Path(home).resolve() != Path(DATA).resolve()
        except (OSError, RuntimeError):
            return False
        if foreign and not _home_session_over(home):
            return False
    launcher_start = state.get("launcher_start")
    if launcher_start is not None and (
            isinstance(launcher_start, bool)
            or not isinstance(launcher_start, int) or launcher_start < 0):
        return False
    boot = _boot_id()
    if not boot or state.get("boot_id") != boot:
        return False
    pid = state.get("launcher_pid")
    created = state.get("created")
    wrapper_returned = state.get("wrapper_returned")
    engine_rev = state.get("engine_rev")
    token = state.get("token")
    if (isinstance(pid, bool) or not isinstance(pid, int) or pid <= 1
            or isinstance(created, bool) or not isinstance(created, int)
            or created < 0 or not isinstance(engine_rev, str)
            or not engine_rev or not isinstance(token, str)
            or not re.fullmatch(r"[0-9a-f]{32}", token)):
        return False
    if phase == "wrapper_returned":
        if (isinstance(wrapper_returned, bool)
                or not isinstance(wrapper_returned, int)
                or wrapper_returned < created):
            return False
    elif _launcher_alive(state):
        # This launcher's own record, left "running" by a session whose
        # teardown never got to it (an error while it waited on the game):
        # the caller holds the profile's lock, which a session of this
        # process would still hold, so that session is over. It used to
        # stay "still marked active in this launcher" until the launcher
        # was restarted.
        if foreign or not (_written_here(state) and _held_here()):
            return False
        if not disarm_gpu_launch(token, marker):
            return False
        warn("Cleared the record of an earlier Minecraft session of this "
             "launcher that ended without clearing it; nothing of it is "
             "left running. Kernel and display-server safety checks still "
             "apply.")
        return True
    if not disarm_gpu_launch(token, marker):
        return False
    if phase == "wrapper_returned":
        warn(
            "Removed an orphaned current-boot GPU marker after confirming the "
            "Wine prefix is idle; kernel and display-server safety checks "
            "still apply."
        )
    else:
        warn(
            "Cleared the record of a Minecraft session whose launcher stopped "
            "during this boot while the game ran (closed with its terminal, "
            "Flatpak or container): nothing of it is left running. Kernel "
            "and display-server safety checks still apply."
        )
    return True


def _acknowledgement_marker_scope(marker: Path) -> str:
    """Classify the markers as none/previous/current/active/unknown.

    With several records, the answer is the one that asks for the most care:
    a session still running, then a record that cannot be read, then one of
    this boot. "previous" means every record there is dates from before it.
    """

    scopes = {_one_marker_scope(candidate)
              for candidate in _all_markers(marker)}
    for scope in ("active", "unknown", "current", "previous"):
        if scope in scopes:
            return scope
    return "none"


def _one_marker_scope(marker: Path) -> str:
    try:
        marker.lstat()
    except FileNotFoundError:
        return "none"
    except OSError:
        return "unknown"
    state = _read_state(marker)
    boot = _boot_id()
    marker_boot = state.get("boot_id") if state else None
    if not boot or not isinstance(marker_boot, str) or not marker_boot:
        return "unknown"
    if marker_boot != boot:
        return "previous"
    if _launcher_alive(state):
        return "active"
    return "current"


def acknowledge_gpu_safety_incident(
        marker_path: Optional[Path] = None,
        ack_path: Optional[Path] = None,
        journal_runner=None) -> GpuSafetyAcknowledgementStatus:
    """Acknowledge one verified previous-boot incident, never a blank state.

    The caller must serialize this with PLAY (the doctor command uses the same
    launch lock). Eligibility is re-evaluated immediately before the durable
    write, so a current-boot launch marker or kernel fault cannot be cleared.
    """

    marker = Path(marker_path) if marker_path is not None else GPU_LAUNCH_MARKER
    ack = Path(ack_path) if ack_path is not None else GPU_SAFETY_ACK
    status = gpu_safety_acknowledgement_status(marker, journal_runner)
    if not status.can_acknowledge:
        raise BolError(status.message)
    _write_state_atomic(ack, {
        "version": _STATE_VERSION,
        "boot_id": _boot_id(),
        "acknowledged": int(time.time()),
        "marker": status.marker_present,
        "previous_boot_fault": status.previous_boot_fault,
    })
    if status.marker_present:
        try:
            for candidate in _all_markers(marker):
                candidate.unlink(missing_ok=True)
        except OSError:
            # Leaving the marker in place remains fail-closed. The caller can
            # report the filesystem error instead of pretending it was clear.
            raise BolError(
                "The previous-boot GPU incident was acknowledged, but its "
                "interrupted-launch marker could not be removed."
            )
        _sync_parent(marker)
    return status


def _previous_boot_fault_acknowledged(path: Optional[Path] = None) -> bool:
    ack = Path(path) if path is not None else GPU_SAFETY_ACK
    state = _read_state(ack)
    boot = _boot_id()
    return bool(boot and state and state.get("version") == _STATE_VERSION
                and state.get("boot_id") == boot
                and state.get("previous_boot_fault") is True)


def _xorg_software_fallback() -> bool:
    """Best-effort confirmation when RandR is unavailable.

    Require several independent markers to avoid rejecting a healthy session
    because an old log merely mentioned fbdev during driver discovery.
    """

    candidates = (
        Path.home() / ".local/share/xorg/Xorg.0.log",
        Path("/var/log/Xorg.0.log"),
    )
    for path in candidates:
        try:
            text = path.read_text(errors="ignore")
        except OSError:
            continue
        if ("FBDEV(0):" in text
                and "DRISWRAST GL provider" in text
                and "Failed to open DRM device" in text):
            return True
    return False


def _nvidia_device_with_mesa_glx() -> bool:
    """Recognise Debian/Mint's particularly dangerous split-driver state."""

    nvidia = False
    for vendor_path in Path("/sys/class/drm").glob("card*/device/vendor"):
        try:
            vendor = vendor_path.read_text().strip().lower()
            driver = vendor_path.parent.joinpath("driver").resolve().name
        except OSError:
            continue
        if vendor == "0x10de" and driver == "nvidia":
            nvidia = True
            break
    if not nvidia:
        return False
    try:
        target = os.readlink("/etc/alternatives/glx")
    except OSError:
        return False
    return "mesa-diverted" in target


# amdgpu reports a hung ring, then resets that ring or the whole GPU, and
# says whether the reset worked. Since kernel 6.12 most hangs end in "ring
# gfx_0.0.0 reset succeeded" or "GPU reset(2) succeeded!", the desktop goes
# on, and so can the game: only a hang no reset came back from is a fault.
# Refusing PLAY until a reboot for one that recovered is what #456 reported
# on RDNA 3 and 4 cards.
_AMDGPU_TROUBLE = re.compile(
    r"\bamdgpu\b.*(?:gpu reset begin|ring\s+\S+\s+timeout|"
    r"asic reset failed|reset failed|failed to reset|gpu recovery failed|"
    r"reset end with ret\s*=\s*-|gpu fault)")
_AMDGPU_RECOVERED = re.compile(
    r"\bamdgpu\b.*(?:gpu reset\(\d+\) succeeded|reset succeeded|"
    r"recovered through reset)")
# amdgpu_job_timedout() first tries to get the ring back without a reset,
# and says so on the timeout line itself: "ring gfx_0.0.0 timeout, but soft
# recovered". Nothing follows it, so it read as a hang that never recovered
# and refused PLAY until a reboot.
_AMDGPU_SOFT_RECOVERED = re.compile(
    r"\bamdgpu\b.*ring\s+\S+\s+timeout,?\s+but\s+soft\s+recovered")
# GCN 1 to 3 cards (Polaris among them) report a shader reading memory it
# has no mapping for as "GPU fault detected: 147 0x0a68c802" (gmc_v6/7/8).
# That is no hang: the read is answered with a dummy page and the GPU goes
# on. When the wave then loops until its ring times out, the timeout that
# follows says how the driver got the ring back, and a soft recovery or a
# reset that succeeded settles the fault with it (#508). A page fault no
# timeout follows held nothing up, and is no fault either: newer cards log
# the same read as "[gfxhub] page fault", which was never one (#533).
_AMDGPU_VM_FAULT = re.compile(r"\bamdgpu\b.*\bgpu fault detected\b")
# Words of a failed reset about something that draws nothing, and whose
# result the driver itself passes over. Whatever hung a ring is said by the
# ring's own lines, so none of these is trouble, before a hang or after one.
#   "VPE queue reset failed": vpe_hw_fini() stopping the video processing
#   engine, which only scales and converts video, for a suspend, a shutdown
#   or the full reset under way. A hung VPE ring is not reported with it but
#   as "ring vpe timeout" then "Ring vpe reset failed", like VCN, JPEG and
#   SDMA rings. On Ryzen AI laptops each suspend can log it (#564).
#   "Failed to reset ACP": the audio co-processor of Carrizo and Stoney.
#   "Failed to reset to default!": the clock levels of GCN 3 and 4 cards.
#   "Failed to reset error counter", "... grace period": ECC counts, ROCm.
_AMDGPU_NOT_A_HANG = re.compile(
    r"\bamdgpu\b.*(?:\bvpe queue reset failed|failed to reset (?:acp\b|"
    r"to default\b|error counter\b|grace period\b))")


def _amdgpu_hang_state(lines) -> tuple[Optional[str], Optional[str]]:
    """``("fault", line)``, ``("recovered", line)`` or ``(None, None)``.

    The line is the last trouble the driver reported.
    """
    pending = None
    # Whether ``pending`` is a page fault, which no timeout has followed.
    pending_vm_fault = False
    recovered = None
    for line in lines:
        if _AMDGPU_NOT_A_HANG.search(line):
            continue
        if _AMDGPU_SOFT_RECOVERED.search(line):
            # Recovered as it was reported; an earlier hang still waiting
            # for its reset is not. A page fault before it is no hang, and
            # this is the ring it held up coming back.
            if pending is None or pending_vm_fault:
                recovered, pending = line, None
        elif _AMDGPU_RECOVERED.search(line):
            if pending is not None:
                recovered, pending = pending, None
        elif _AMDGPU_TROUBLE.search(line):
            # An earlier hang still waiting for its reset stays the one to
            # name: a page fault after it does not replace it.
            vm_fault = bool(_AMDGPU_VM_FAULT.search(line))
            if not (vm_fault and pending is not None
                    and not pending_vm_fault):
                pending, pending_vm_fault = line, vm_fault
    if pending is not None and not pending_vm_fault:
        return "fault", pending
    if recovered is not None:
        return "recovered", recovered
    return None, None


def _gpu_fault_in_text(text: str) -> bool:
    """Recognise a kernel GPU failure without conflating unrelated messages."""
    return _gpu_fault_line(text) is not None


def _gpu_fault_line(text: str) -> Optional[str]:
    """The kernel line that shows a GPU failure, or None."""

    lines = text.lower().splitlines()
    direct = (
        re.compile(r"\bnvrm:.*gpu has fallen off the bus"),
        re.compile(r"\bnvrm:.*\bxid\b.*\b(?:79|119|120)\b"),
        # Not a bare "GPU HANG": i915 logs one for every hang, then resets
        # the engine or the whole GPU and carries on. A reset that fails
        # leaves the GPU wedged, and that is the fault; see
        # _recovered_gpu_hang_in_text for the rest (#301).
        re.compile(r"\b(?:i915|xe)\b.*(?:wedged|reset.*failed|"
                   r"failed to reset)"),
    )
    for line in lines:
        if any(pattern.search(line) for pattern in direct):
            return line.strip()
    state, line = _amdgpu_hang_state(lines)
    if state == "fault":
        return line.strip()

    # Kernel oops/lockup headers and the responsible module are frequently on
    # different stack-trace lines. Correlate them in a small neighbourhood;
    # seeing routine "amdgpu" boot chatter and an unrelated network-driver oops
    # somewhere else in a large journal must not blame the GPU.
    generic = re.compile(
        r"bug:\s*kernel null pointer dereference|"
        r"watchdog.*(?:hard|soft)\s+lockup|"
        r"kernel panic|general protection fault"
    )
    # "traps: wineserver[4242] general protection fault ip:… in libc.so.6"
    # is the kernel reporting a *program* that crashed, not a fault of its
    # own. Wine and games produce them; next to ordinary amdgpu or i915
    # chatter, one used to read as a GPU failure and refuse PLAY until a
    # reboot.
    user_trap = re.compile(r"\btraps:\s+\S.*\[\d+\]\s+general protection fault")
    vendor = re.compile(r"\[nvidia\]|\bnvrm:|\bamdgpu\b|\bi915\b|\bxe\b")
    for index, line in enumerate(lines):
        if not generic.search(line) or user_trap.search(line):
            continue
        lo, hi = max(0, index - 40), min(len(lines), index + 41)
        if any(vendor.search(candidate) for candidate in lines[lo:hi]):
            return line.strip()
    return None


_RECOVERED_INTEL_HANG = re.compile(r"\b(?:i915|xe)\b.*\bgpu hang\b")

RECOVERED_HANG_NOTE = (
    "The Intel GPU hung and was reset during this boot (\"GPU HANG\" in the "
    "kernel log). Its driver recovered, so the launch goes ahead. If "
    "Minecraft is what hung it and it happens again, update Mesa, or turn on "
    "Settings ▸ Advanced ▸ Legacy compatibility renderer.")


RECOVERED_AMD_HANG_NOTE = (
    "The AMD GPU hung during this boot (a ring timeout in the kernel log), "
    "and its driver recovered it, so the launch goes ahead. If Minecraft is "
    "what hung it and it happens again, update Mesa and the kernel.")


def _recovered_hang_notes(text: str) -> list:
    """The notes for GPU hangs of this boot that the driver came back from."""
    notes = []
    if _recovered_gpu_hang_in_text(text):
        notes.append(RECOVERED_HANG_NOTE)
    if _amdgpu_hang_state(text.lower().splitlines())[0] == "recovered":
        notes.append(RECOVERED_AMD_HANG_NOTE)
    return notes


def _recovered_gpu_hang_in_text(text: str) -> bool:
    """An Intel GPU hang the driver reset its way out of.

    Such a hang blocked every launch until a reboot, as a "fatal kernel
    fault", although nothing was left broken: on a UHD 610 the reporter of
    #301 could not get past it with any setting. A failed reset is still a
    fault (see _gpu_fault_in_text); this is only the hang it recovered from.
    """
    return any(_RECOVERED_INTEL_HANG.search(line)
               for line in text.lower().splitlines())


def _kernel_journal_text(binary: str, runner, boot: int) -> Optional[str]:
    args = [binary, "-k", "-b", str(boot), "--no-pager", "-o", "cat"]
    # Keep the tail for the whole selected boot. A current-boot fault must not
    # become launchable merely because the user waited fifteen minutes, and a
    # relative --since value would not refer to the selected previous boot.
    args += ["-n", "5000"]
    try:
        result = runner(
            args,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if getattr(result, "returncode", 1) != 0:
        return None
    return (getattr(result, "stdout", "") + "\n"
            + getattr(result, "stderr", ""))[-2_000_000:]


def _previous_boot_clean_stamp() -> Optional[Path]:
    """Where "the previous boot's journal holds no GPU fault" is kept.

    Under ``$XDG_RUNTIME_DIR``: memory that the system empties at every
    boot, and that only this user can write.
    """
    runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if not runtime or not os.path.isabs(runtime):
        return None
    return Path(runtime) / "bedrock-on-linux" / "previous-boot-clean"


def _previous_boot_known_clean() -> bool:
    """Whether this boot already read the previous boot's journal as clean.

    That journal is finished: nothing is added to it once the machine has
    restarted, so reading it again at every PLAY answers the same question
    with the same text, and a persistent journal can take a second to open.
    Only a clean reading is remembered, under this boot's own identifier; a
    fault, an unreadable journal and the current boot are read every time.
    """
    stamp = _previous_boot_clean_stamp()
    boot = _boot_id()
    if stamp is None or not boot:
        return False
    try:
        return stamp.read_text().strip() == boot
    except OSError:
        return False


def _remember_previous_boot_clean() -> None:
    stamp = _previous_boot_clean_stamp()
    boot = _boot_id()
    if stamp is None or not boot:
        return
    try:
        stamp.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        stamp.write_text(boot + "\n")
    except OSError:
        pass


def _kernel_driver_fault_scope(runner=None, notes=None,
                               evidence=None) -> Optional[str]:
    """Return ``current``/``previous`` for an unacknowledged kernel fault.

    A recovered GPU hang during this boot is no fault, but it is worth a
    word: it goes on ``notes`` when a list is given. The kernel line of a
    fault goes on ``evidence`` when a list is given.
    """

    binary = shutil.which("journalctl")
    if not binary and runner is not None:
        binary = "journalctl"
    if not binary:
        return None
    real_journal = runner is None
    runner = runner or subprocess.run
    current = _kernel_journal_text(binary, runner, 0)
    line = _gpu_fault_line(current) if current is not None else None
    if line is not None:
        if evidence is not None:
            evidence.append(line)
        return "current"
    if notes is not None and current is not None:
        notes.extend(_recovered_hang_notes(current))
    if _previous_boot_fault_acknowledged():
        return None
    if real_journal and _previous_boot_known_clean():
        return None
    previous = _kernel_journal_text(binary, runner, -1)
    line = _gpu_fault_line(previous) if previous is not None else None
    if line is not None:
        if evidence is not None:
            evidence.append(line)
        return "previous"
    if real_journal and previous is not None:
        _remember_previous_boot_clean()
    return None


def gpu_safety_acknowledgement_status(
        marker_path: Optional[Path] = None,
        journal_runner=None) -> GpuSafetyAcknowledgementStatus:
    """Return whether an explicit previous-boot acknowledgement is valid.

    This read-only helper is suitable for deciding whether a GUI should offer
    an acknowledgement action. The mutating function always rechecks it under
    the launch lock, so callers must not treat a previously returned value as
    authorization to delete state.
    """

    marker = Path(marker_path) if marker_path is not None else GPU_LAUNCH_MARKER
    marker_scope = _acknowledgement_marker_scope(marker)
    if marker_scope == "active":
        return GpuSafetyAcknowledgementStatus(
            "active-launch", False,
            "The marked Minecraft launch is still active; stop it before "
            "acknowledging a GPU safety incident.",
            marker_present=True,
        )
    if marker_scope == "current":
        return GpuSafetyAcknowledgementStatus(
            "current-boot-launch", False,
            "The interrupted Minecraft launch happened during this boot. "
            "PLAY clears it by itself once nothing of that session is left "
            "running; reboot first if the graphics misbehaved.",
            marker_present=True,
        )
    if marker_scope == "unknown":
        return GpuSafetyAcknowledgementStatus(
            "unreadable-marker", False,
            "The interrupted-launch marker cannot prove that it belongs to a "
            "previous boot; it cannot be acknowledged safely.",
            marker_present=True,
        )

    fault_scope = _kernel_driver_fault_scope(journal_runner)
    if fault_scope == "current":
        return GpuSafetyAcknowledgementStatus(
            "current-boot-fault", False,
            "The graphics driver reported a fatal fault during this boot. "
            "Reboot before acknowledging any previous incident.",
            marker_present=marker_scope == "previous",
        )

    previous_marker = marker_scope == "previous"
    previous_fault = fault_scope == "previous"
    if previous_marker or previous_fault:
        if not _boot_id():
            return GpuSafetyAcknowledgementStatus(
                "boot-id-unavailable", False,
                "The current boot cannot be identified, so a previous GPU "
                "incident cannot be acknowledged safely.",
                marker_present=previous_marker,
                previous_boot_fault=previous_fault,
            )
        details = []
        if previous_marker:
            details.append("an interrupted Minecraft launch")
        if previous_fault:
            details.append("a fatal graphics-driver event")
        return GpuSafetyAcknowledgementStatus(
            "previous-boot-incident", True,
            "Previous-boot GPU incident available to acknowledge: "
            + " and ".join(details) + ".",
            marker_present=previous_marker,
            previous_boot_fault=previous_fault,
        )

    return GpuSafetyAcknowledgementStatus(
        "none", False,
        "No previous-boot GPU safety incident is available to acknowledge.",
    )


def graphics_safety_problem(
        environ: Optional[Mapping[str, str]] = None,
        xrandr_runner=None,
        journal_runner=None,
        atom_probe=None,
        provider_probe=None,
        notes=None,
        include_interrupted=True) -> Optional[str]:
    """Return an actionable reason to refuse launch, or ``None``.

    No Vulkan, OpenGL, ``nvidia-smi`` or DRM ioctl is performed here.
    Advisories that do not refuse the launch go on ``notes`` when given.
    ``include_interrupted=False`` skips the interrupted-launch marker, to
    find what else a refusal for it was hiding.
    """

    env = os.environ if environ is None else environ
    if include_interrupted:
        interrupted = interrupted_launch_problem(
            journal_runner=journal_runner)
        if interrupted:
            return InterruptedLaunchProblem(interrupted)
    evidence = []
    fault_scope = _kernel_driver_fault_scope(journal_runner, notes, evidence)
    # The kernel's own words, so a report says which fault it was.
    seen = f" (kernel: \"{evidence[0][:160]}\")" if evidence else ""
    if fault_scope == "current":
        return (
            "the graphics driver has already reported a fatal kernel fault "
            f"during this boot{seen}; reboot before starting another GPU "
            "process"
        )
    if fault_scope == "previous":
        return (
            "the graphics driver reported a fatal kernel fault before the last "
            f"reboot{seen}; after repairing/updating the driver, acknowledge "
            "it with "
            f"'{acknowledge_gpu_crash_command()}'"
        )
    # Inside muvm (Apple silicon under Asahi, #250) DISPLAY is muvm's bridge
    # to the host's display server, and the game draws on the microVM's
    # virtual GPU, which no RandR provider of that server stands for.
    if _x11_session(env) and not env.get("BOL_IN_MUVM"):
        providers = _xrandr_provider_count(env, xrandr_runner)
        if providers is None:
            probe = (_randr_provider_count if provider_probe is None
                     else provider_probe)
            providers = probe(env)
        if providers == 0:
            if _nested_gamescope_session(env, atom_probe):
                return None
            problem = (
                "the X11 session exposes zero RandR GPU providers and is "
                "running on a fallback framebuffer/software renderer"
            )
            if _nvidia_device_with_mesa_glx():
                problem += (
                    "; the NVIDIA kernel device is loaded while Debian's GLX "
                    "alternative points to mesa-diverted"
                )
            return problem
        if providers is None:
            if _xorg_software_fallback():
                problem = (
                    "Xorg failed to open its DRM device and fell back to "
                    "FBDEV/software rendering"
                )
                if _nvidia_device_with_mesa_glx():
                    problem += (
                        "; the NVIDIA kernel device is loaded while Debian's "
                        "GLX alternative points to mesa-diverted"
                    )
                return problem
            return (
                "the launcher could not verify any X11 hardware provider "
                "through RandR without opening the GPU"
            )
    return None


def require_safe_graphics_session(
        environ: Optional[Mapping[str, str]] = None) -> None:
    """Refuse a launch which could turn a known driver fault into a hard lock."""

    env = os.environ if environ is None else environ
    # A session the computer's shutdown ended is no incident to refuse.
    settle_previous_boot_markers()
    notes = []
    problem = graphics_safety_problem(env, notes=notes)
    if not problem:
        for note in notes:
            warn(note)
        return
    marker_problem = isinstance(problem, InterruptedLaunchProblem)
    if env_flag(env.get("BOL_ALLOW_UNSAFE_GPU")):
        bypassed = [problem]
        if marker_problem:
            # The marker is checked first and hides every check after it;
            # the override skips those too, so say what they found.
            hidden = graphics_safety_problem(
                env, notes=notes, include_interrupted=False)
            if hidden:
                bypassed.append(hidden)
        warn("BOL_ALLOW_UNSAFE_GPU=1 bypasses the graphics safety block: "
             + "; and ".join(bypassed) + ".")
        return
    advice = "" if marker_problem else (
        " Repair/reinstall the host GPU driver, ensure the desktop uses the "
        "hardware DRM provider, then reboot.")
    die("Unsafe graphics session: " + problem + ". BedrockOnLinux did not "
        "start Wine, Vulkan, or Minecraft." + advice + " Advanced override "
        "(at your own risk): start the launcher itself with "
        "BOL_ALLOW_UNSAFE_GPU=1, as in "
        f"'{unsafe_gpu_override_command(env)}' — the custom environment "
        "variables in Settings only reach the game."
        + _steam_shortcut_override_hint(env))
