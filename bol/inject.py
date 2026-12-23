"""Inject client DLLs through the game's Wine prefix.

Flatpak is unsupported because its sandbox isolates the game's wineserver.
"""
# SPDX-License-Identifier: MIT

import hashlib
import os
import subprocess
import threading
import time
from pathlib import Path

from . import cachyos, winehelper
from .config import CACHE, LOGS, VERSION
from .log import BolError, desktop_notify, fixable
from .prefix import (
    _game_pids,
    _mc_running,
    active_prefix,
    prefix_processes,
    programs_seen,
)
from .proton import proton_path
from .winehelper import engine_env, engine_wine


def _cmdline_has_winedbg(cmdline):
    """Match Wine's debugger as an argv entry, not a parent-folder substring."""
    for argument in cmdline.lower().split(b"\0"):
        normalized = argument.replace(b"\\", b"/").rstrip(b"/")
        basename = normalized.rsplit(b"/", 1)[-1]
        if basename in (b"winedbg", b"winedbg.exe"):
            return True
    return False


def _wine_debugger_running():
    """Return whether this prefix has entered Wine's crash debugger."""
    for pid in prefix_processes(active_prefix()):
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            continue
        if _cmdline_has_winedbg(cmdline):
            return True
    return False


def _post_injection_failure(timeout=3.0, interval=0.1):
    """Observe asynchronous DLL startup long enough to catch an immediate crash.

    LoadLibrary returning successfully only proves that Windows mapped the DLL.
    Client initialization commonly continues on another thread, so a bad
    game/client version can still enter winedbg just after the injector exits.
    """
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        if _wine_debugger_running():
            return (
                "Minecraft entered Wine's crash debugger immediately after "
                "the DLL was loaded (winedbg)"
            )
        if not _mc_running():
            return "Minecraft exited immediately after the DLL was loaded"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        time.sleep(min(max(0.01, interval), remaining))


def _extract_injector():
    """Materialize the bundled injector.exe for Wine."""
    injector = winehelper.extract("injector.exe", CACHE)
    if injector is None:
        raise BolError("Bundled injector.exe is missing from this install.")
    return injector


# What injector.exe's exit code says about how far it got (src/injector.c).
_INJECTOR_STEPS = {
    0: "Windows loaded the DLL into the game",
    2: "the injector was started without a DLL",
    3: "the injector found no Minecraft.Windows.exe in this Wine session",
    4: "Wine did not let the injector open the game's process",
    5: "the DLL's path could not be written into the game's memory",
    6: "the thread that loads the DLL could not be started in the game",
    7: "the game's LoadLibrary refused the DLL",
    8: "the game's LoadLibrary did not come back",
    9: "the game's answer to LoadLibrary could not be read",
}


def _log_line(message):
    """One dated line in injector.log, which problem reports carry."""
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        with open(LOGS / "injector.log", "a", encoding="utf-8",
                  errors="replace") as log:
            log.write(f"{time.strftime('%F %T')} {message}\n")
    except OSError:
        pass


def log_game_not_found():
    """Write down why an injection asked for by hand did not start: no
    running Minecraft was found, and this is what runs instead (#540)."""
    _log_line("not injected: no running Minecraft was found; "
              + programs_seen())


def _in_game_memory(dll, proc=Path("/proc")):
    """Whether the running game has ``dll`` loaded, or None if unknown.

    Wine maps the header of a DLL from its file, so a loaded one is in the
    process's /proc/<pid>/maps. It is found there by inode and file name:
    the game runs in a container, where the folder may have another path,
    and a Btrfs subvolume another device number than stat() gives. A file
    replaced since is still loaded from its old copy, under the same path.
    """
    try:
        wanted = str(os.stat(dll).st_ino).encode()
        path = os.fsencode(os.path.realpath(dll))
        name = b"/" + os.path.basename(path)
        pids = _game_pids(proc)
    except OSError:
        return None
    known = None
    for pid in pids:
        try:
            maps = (Path(proc) / str(pid) / "maps").read_bytes()
        except OSError:
            continue
        known = False
        for line in maps.splitlines():
            # address perms offset dev inode path
            fields = line.split(None, 5)
            if len(fields) == 6 and (
                    fields[4] == wanted and fields[5].endswith(name)
                    or fields[5] == path + b" (deleted)"):
                return True
    return known


def run_injector(dll_path):
    """Inject the given client .dll into the running Minecraft and wait for the
    outcome. The game must already be running (main menu reached). Returns the
    .dll's file name on success; raises BolError with a user-facing reason."""
    dll = Path(dll_path).expanduser()
    if not dll.is_file():
        raise BolError(f"DLL not found: {dll}")
    if dll.suffix.lower() != ".dll":
        raise BolError(f"Not a .dll: {dll.name}")
    if not _mc_running():
        log_game_not_found()
        raise BolError("Start Minecraft first and wait for the main menu, then "
                       "inject.")
    if _wine_debugger_running():
        raise BolError(
            "Minecraft is already stopped in Wine's crash debugger. Close the "
            "debugger, restart Minecraft, and do not inject the same DLL again."
        )
    pp = proton_path()
    if not pp:
        raise BolError("The game engine is not installed yet. Click PLAY once, "
                       "which installs it, then inject.")
    wine = engine_wine(pp)
    if not wine.exists():
        raise BolError(f"Engine wine binary not found ({wine}).")
    reason = cachyos.host_problem(pp)
    if reason:
        raise fixable(BolError(reason))
    inj = _extract_injector()
    # The DLL path as Wine sees it: a host /a/b.dll maps to Z:\a\b.dll.
    wpath = "Z:" + str(dll.resolve()).replace("/", "\\")
    env = dict(os.environ)
    env.update({"WINEESYNC": "1", "WINEFSYNC": "1",
                "WINEPREFIX": str(active_prefix()),
                "WINEDEBUG": os.environ.get("WINEDEBUG", "-all")})
    engine_env(pp, env)
    already = _in_game_memory(dll)
    LOGS.mkdir(parents=True, exist_ok=True)
    began = time.monotonic()
    with open(LOGS / "injector.log", "a", encoding="utf-8",
              errors="replace") as log:
        log.write(f"\n--- inject {dll} ---\n"
                  f"{time.strftime('%F %T')} launcher {VERSION}, "
                  f"engine {Path(pp).name}\n")
        log.flush()
        try:
            r = subprocess.run(
                [str(wine), str(inj), wpath, "Minecraft.Windows.exe"],
                env=env, stdout=log, stderr=subprocess.STDOUT, timeout=60)
        except subprocess.TimeoutExpired:
            log.write("ERR the injector itself did not finish within 60 s\n")
            raise BolError("Injection timed out — is the game still running?")
        # Wine's own exit codes are not the injector's: anything else than
        # these is a wine that did not get as far as running it.
        step = _INJECTOR_STEPS.get(
            r.returncode, "wine ended before the injector said anything")
        log.write(f"exit code {r.returncode} after "
                  f"{time.monotonic() - began:.1f} s: {step}\n")
    if r.returncode == 8:
        raise BolError(
            "Injection timed out while the DLL was being loaded. Minecraft "
            "was left running and the remote path buffer was retained safely; "
            f"details are in {LOGS / 'injector.log'}."
        )
    if r.returncode == 7:
        raise BolError(
            "Injection failed because LoadLibrary could not load the DLL "
            "(code 7). Check that it is 64-bit and its dependencies are "
            f"present — details in {LOGS / 'injector.log'}."
        )
    if r.returncode != 0:
        raise BolError(
            f"Injection infrastructure failed (code {r.returncode}) while "
            "accessing Minecraft or starting the remote loader. The game may "
            f"have exited; details are in {LOGS / 'injector.log'}."
        )
    post_failure = _post_injection_failure()
    if post_failure:
        _log_line(f"ERR post-injection: {post_failure}")
        raise BolError(
            f"{dll.name} was loaded, but {post_failure}. Use a client release "
            "made for the exact Minecraft version shown in the launcher; a "
            "client's GitHub 'latest' release may target an older game line. "
            f"Details: {LOGS / 'injector.log'}."
        )
    if already:
        # LoadLibrary answers a DLL the process has with the copy it has: the
        # DLL's own start-up code is not run a second time.
        _log_line(f"{dll.name} was in the game's memory already: nothing in "
                  "it was started again")
        raise BolError(
            f"{dll.name} was already loaded in this Minecraft session, and "
            "Windows does not start a DLL twice. Close Minecraft and start "
            "it again to inject it anew."
        )
    loaded = _in_game_memory(dll)
    if loaded is not None:
        _log_line(f"{dll.name} is still in the game's memory" if loaded else
                  f"{dll.name} is not in the game's memory any more: it "
                  "unloaded itself")
    return dll.name


# The game's X window exists long before its main menu does, so a window
# sighting is a floor for the wait and never a shortcut through it: what the
# player configured is what decides when the DLL goes in.
_AUTO_INJECT_WINDOW_SETTLE = 1.5
# A Wayland-backend session gives the game no X window at all, so the wait
# for one is capped rather than open-ended.
_AUTO_INJECT_WINDOW_CEILING = 30.0
# What a launch starts first is xodus-cli, the Steam runtime and Proton: the
# game's own process follows them, by seconds on a warm start and by minutes
# where a container, a licence or a prefix has to be fetched or brought up to
# date. So the wait lasts as long as the session does; the ceiling is for a
# caller that has no session to ask, and past the note the log says what runs
# instead of the game.
_AUTO_INJECT_PROCESS_CEILING = 120.0
_AUTO_INJECT_PROCESS_NOTE = 60.0
_AUTO_INJECT_POLL = 0.25

# The window is up long before the game is: it opens on the loading screen,
# and the main menu follows 13 s later on a warm start and over a minute on a
# cold one. Injected at the window, a client lands mid-startup, which a manual
# injection -- done from the menu -- never does. (Flarial losing the mouse
# after an automatic injection was not this but the focus: see
# bol.gameinput.builtin_gameinput_override, #281/#359.) The
# game says when its menu is up by writing the feature flags it fetches right
# after drawing it: measured on 1.26.52 at 0 to 8 s after the menu appeared,
# never before. A session that never writes them is injected anyway, this
# long after its window.
_MENU_MARKERS = ("Flighting/currentTreatments",
                 "bootstrapStorage/bootstrap_settings.json")
_GAME_DATA_DIRS = ("Minecraft Bedrock", "Minecraft Bedrock Preview")
_AUTO_INJECT_MENU_CEILING = 150.0


def _auto_inject_failed(message, detail=None):
    _log_line(f"Auto-inject failed: {detail or message}")
    desktop_notify(message, "DLL Injector")


def auto_inject_download_path(url):
    """Where a downloaded client DLL is cached, named after its own URL.

    ``download`` resumes an interrupted transfer from the partial file beside
    its destination, so one name shared by every URL splices the tail of one
    DLL onto the head of another — a chimera that is the right length, passes
    the transfer's own integrity check, and is then handed to LoadLibrary.
    Hashing the URL keeps each one to itself and leaves resumption working
    for the URL that started it.
    """
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    return CACHE / f"auto-inject-{digest}.dll"


def _auto_inject_dll(settings):
    """Resolve the DLL to inject, or None once the failure has been reported."""
    if settings.get("injector_dll_type", "file") == "url":
        url = (settings.get("injector_dll_url") or "").strip()
        if not url:
            _auto_inject_failed("Auto-inject failed: DLL URL is empty.")
            return None
        try:
            from .util import download
            dest = auto_inject_download_path(url)
            download(url, dest, label="Auto-inject DLL", refuse_empty=True)
            return dest
        except Exception as error:
            _auto_inject_failed(f"Auto-inject download failed:\n{error}",
                                detail=f"download: {error}")
            return None
    path = ((settings.get("injector_dll_path") or "").strip()
            or (settings.get("injector_dll") or "").strip())
    if not path:
        _auto_inject_failed("Auto-inject failed: Local DLL path is empty.")
        return None
    return Path(path)


def _await_game_process(alive=None):
    """Wait for the game to appear; False once its absence has been reported.

    ``alive`` says whether the session the game is started in still runs.
    Until 3.0.3 the first wrapper naming the game ended this wait; now that
    only the game itself does (_game_pids), 30 seconds were not enough for a
    start that has something to fetch first, and the DLL was never injected.
    """
    started = time.monotonic()
    noted = False
    while True:
        if _mc_running():
            _log_line("Auto-inject: Minecraft's process is there after "
                      f"{time.monotonic() - started:.0f} s")
            return True
        waited = time.monotonic() - started
        if not noted and waited >= _AUTO_INJECT_PROCESS_NOTE:
            noted = True
            _log_line(f"Auto-inject: no Minecraft process after "
                      f"{waited:.0f} s, still waiting; {programs_seen()}")
        if alive is not None and not alive():
            break
        if alive is None and waited >= _AUTO_INJECT_PROCESS_CEILING:
            break
        time.sleep(1.0 if noted else 0.2)
    detail = f"no Minecraft process was seen in {waited:.0f} s."
    if alive is not None and not noted:
        # A launch that failed at once says so itself.
        _log_line(f"Auto-inject: the session ended; {detail}")
    else:
        _auto_inject_failed(
            "Auto-inject failed: Minecraft process did not start.",
            detail=detail)
    return False


def _game_window_present():
    try:
        from .x11 import find_presentable_window
        return bool(find_presentable_window("minecraft.windows.exe"))
    except Exception:
        return False


def _menu_reached(since, prefix=None):
    """Whether the game wrote what it writes once its main menu is up."""
    try:
        users = Path(prefix or active_prefix()) / "drive_c" / "users"
        homes = [home for home in users.iterdir() if home.is_dir()]
    except OSError:
        return False
    for home in homes:
        for data in _GAME_DATA_DIRS:
            for marker in _MENU_MARKERS:
                try:
                    path = home / "AppData" / "Roaming" / data / marker
                    if path.stat().st_mtime >= since:
                        return True
                except OSError:
                    continue
    return False


def _await_delay(delay):
    """Hold for ``delay`` seconds of a running game; False if it exited."""
    started = time.monotonic()
    while time.monotonic() - started < delay:
        if not _mc_running():
            return False
        time.sleep(_AUTO_INJECT_POLL)
    return _mc_running()


def _await_injection_moment(delay, since=None):
    """Hold until the game is ready to be injected into; False if it exited.

    Three conditions have to hold. The configured delay has to have run out —
    it is the only control the player has over a client that loads too early,
    so nothing detected ever cuts it short. The game has to have opened a
    window, because a DLL loaded into a game that has not drawn anything yet
    lands mid-startup; that wait is capped, since a Wayland session has no X
    window to find. And the game has to have reached its main menu, where a
    player injects by hand; that wait is capped too, after the window, for a
    session that never says so.
    """
    since = time.time() if since is None else since
    started = time.monotonic()
    window_seen_at = None
    while True:
        now = time.monotonic()
        if not _mc_running():
            return False
        if window_seen_at is None and _game_window_present():
            window_seen_at = now
        waited = now - started >= delay
        menu = _menu_reached(since)
        if window_seen_at is not None:
            settled = now - window_seen_at >= _AUTO_INJECT_WINDOW_SETTLE
            if waited and settled and menu:
                return True
            if waited and now - window_seen_at >= _AUTO_INJECT_MENU_CEILING:
                _log_line("The game never said its menu was up; "
                          "injecting anyway.")
                return True
        elif waited and now - started >= _AUTO_INJECT_WINDOW_CEILING and (
                menu or now - started >= _AUTO_INJECT_MENU_CEILING):
            return True
        time.sleep(_AUTO_INJECT_POLL)


def perform_auto_inject(settings, alive=None):
    """Inject the configured DLL once the game it was launched for is ready.

    ``alive`` says whether the launch this belongs to still runs."""
    settings = settings or {}
    try:
        # Now, and not minutes later at the menu: see winehelper.extract.
        _extract_injector()
    except Exception as error:
        _log_line(f"Auto-inject: the injector could not be prepared: {error}")
    dll_path = _auto_inject_dll(settings)
    if dll_path is None:
        return
    # Everything the launcher writes is written before the game starts, so
    # a marker newer than this is the game's.
    since = time.time()
    if not _await_game_process(alive):
        return
    delay = float(settings.get("injector_delay", 5))
    if settings.get("injector_early", False):
        # Some DLLs patch what the game sets up while it loads, and do
        # nothing once the menu is up (ForceCloseOreUI, #390): those go in
        # once the delay has run out, loading screen or not.
        ready = _await_delay(delay)
    else:
        ready = _await_injection_moment(delay, since)
    if not ready:
        _log_line("Auto-inject: Minecraft closed before it was ready; "
                  "nothing was injected")
        return
    try:
        name = run_injector(dll_path)
    except Exception as error:
        _auto_inject_failed(f"Could not inject:\n{error}", detail=str(error))
        return
    desktop_notify(f"Injected {name} into Minecraft. ✓", "DLL Injector")


# Where client DLLs keep their own settings: %APPDATA%\Minecraft Bedrock\mods,
# which here is in the game's Wine prefix, not in the folder the Mods page
# opens. ForceCloseOreUI writes mods\ForceCloseOreUI\config.json there the
# first time its hook runs, for Minecraft and Minecraft Preview alike: every
# OreUI screen it knows, false for "keep the old screen" (#399).
DLL_SETTINGS_REL = Path("drive_c/users/steamuser/AppData/Roaming/"
                        "Minecraft Bedrock/mods")


def dll_settings_dir(dll=None, prefix=None, create=False):
    """The folder client DLLs keep their settings in, or None.

    With ``dll``, the folder of that DLL's own name in it once the DLL has
    made one (``mods/ForceCloseOreUI`` for ForceCloseOreUI.dll), and the
    ``mods`` folder until then. ``create`` makes the ``mods`` folder, never
    the prefix: None means the game has not been started yet, so there is
    no %APPDATA% to put it in.
    """
    prefix = Path(prefix) if prefix is not None else Path(active_prefix())
    if not (prefix / "drive_c" / "users").is_dir():
        return None
    folder = prefix / DLL_SETTINGS_REL
    if dll:
        own = folder / Path(str(dll).replace("\\", "/")).stem
        if own.is_dir():
            return own
    if create:
        folder.mkdir(parents=True, exist_ok=True)
    return folder


def start_auto_inject(settings, alive=None):
    """Start this launch's auto-injection watcher, if the player asked for one.

    ``alive`` says whether the launch still runs: its watcher waits for the
    game that long. Returns the thread it started, or None when the setting
    is off, so every launch path can call this the same way.
    """
    if not (settings or {}).get("injector_auto_enable", False):
        return None
    watcher = threading.Thread(target=perform_auto_inject,
                               args=(settings, alive),
                               name="auto-inject", daemon=True)
    watcher.start()
    return watcher
