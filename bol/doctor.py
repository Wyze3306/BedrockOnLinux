"""bol.doctor — environment health checks."""
# SPDX-License-Identifier: MIT

import os
import shutil
import sys

from . import (
    cachyos,
    deps,
    discord,
    engine_arch,
    fixups,
    gamepad,
    hostarch,
    javaedition,
    presence,
    selinux,
    webview,
)
from .config import (
    DATA,
    DEFAULT_DATA,
    INSTALL_LOCATION_FILE,
    LEGACY_INSTALL_LOCATION_FILE,
    PRETTY,
    VERSION,
)
from .gpu_safety import (
    GpuSafetyAcknowledgementStatus,
    acknowledge_gpu_safety_incident,
    gpu_safety_acknowledgement_status,
    graphics_safety_problem,
)
from .hidraw import summary as hidraw_summary
from .locatepointer import ctrl_key_problem
from .locatepointer import summary as ctrl_key_summary
from .log import BolError, info, ok, warn
from .middlebutton import middle_button_problem
from .middlebutton import summary as middle_button_summary
from .ntsync import inproc_sync_problem, inproc_sync_summary
from .perfcheck import performance_problems, problems_summary
from .raytracing import ray_tracing_problem, ray_tracing_summary
from .util import custom_env_map, load_settings
from .waylanddrv import wayland_driver_summary


def gpu_crash_acknowledgement_status():
    """Return structured acknowledgement state for CLI or GUI callers."""

    # Import lazily to keep the ordinary doctor lightweight and avoid making
    # GPU safety state depend on the Wine/UMU modules at import time.
    from .prefix import active_prefix, prefix_processes

    running = prefix_processes(active_prefix())
    if running:
        return GpuSafetyAcknowledgementStatus(
            "active-prefix", False,
            "BedrockOnLinux still has "
            f"{len(running)} Wine/UMU process(es). Force-stop them before "
            "acknowledging GPU safety.",
        )
    return gpu_safety_acknowledgement_status()


def _acknowledge_gpu_crash():
    """Clear an interrupted-launch block only while PLAY is fully idle."""

    from .prefix import active_prefix, launch_lock, prefix_processes

    try:
        with launch_lock():
            running = prefix_processes(active_prefix())
            if running:
                warn(
                    "Cannot acknowledge GPU safety while BedrockOnLinux still "
                    f"has {len(running)} Wine/UMU process(es). Force-stop them "
                    "first."
                )
                return False
            status = acknowledge_gpu_safety_incident()
    except BolError as exc:
        warn(str(exc))
        return False
    details = []
    if status.marker_present:
        details.append("interrupted-launch marker cleared")
    if status.previous_boot_fault:
        details.append("previous-boot driver fault acknowledged")
    warn("GPU safety incident explicitly acknowledged for the current boot"
         + ("; " + ", ".join(details) + "." if details else "."))
    return True


def acknowledge_gpu_crash():
    """Public UI/CLI entry point for the guarded acknowledgement action."""
    return _acknowledge_gpu_crash()


def gui_toolkit_summary():
    """One line about the Qt toolkit: present, absent, or present and unable
    to load.

    Installed is not the same as usable. Qt loads its own shared libraries
    when PySide6 is imported, so a host missing one of them — libzstd.so.1 on
    NixOS, issue #205 — has the toolkit right there on the path and still
    cannot open a window. Import it here, and name what the loader could not
    find rather than reporting it as ready.
    """
    if not deps.have("PySide6"):
        return "auto-installed on launch"
    error = deps.gui_import_error()
    if not error:
        # Importing Qt does not load its X11 plugin, and a plugin that cannot
        # load aborts the launcher instead of raising (stock Ubuntu and Mint
        # have no libxcb-cursor0).
        library = deps.xcb_plugin_missing_library()
        if library:
            return (f"installed, but Qt's X11 plugin cannot load: this "
                    f"system has no {library}")
        return "OK (GUI)"
    library = deps.missing_shared_library(error)
    if library:
        return (f"installed, but Qt cannot load: this system has no "
                f"{library}")
    return f"installed, but Qt cannot load: {error}"


def data_folder_summary(environ=None, data=None, default=None,
                        pointers=None):
    """Where everything the launcher keeps is, and what put it there.

    Settings, logs, the engine, the game and the worlds all live in this
    one folder (#458): ~/.config only ever holds the pointer a move in
    Settings ▸ Storage writes, so a player looking for the launcher there
    finds nothing.
    """
    env = os.environ if environ is None else environ
    data = DATA if data is None else data
    default = DEFAULT_DATA if default is None else default
    if env.get("BOL_HOME", "").strip():
        return f"{data} (set by BOL_HOME)"
    if data == default:
        return str(data)
    candidates = pointers or (INSTALL_LOCATION_FILE,
                              LEGACY_INSTALL_LOCATION_FILE)
    pointer = next((path for path in candidates if path.is_file()),
                   candidates[0])
    return f"{data} (moved there; {pointer} records where)"


def _warn_about_community_engine():
    """With GDK-Proton-CachyOS in use, the game runs in its container; what
    the launcher starts beside the game with the same Wine does not (#532)."""
    problem = cachyos.host_problem() if cachyos.in_use() else None
    if problem:
        warn(problem)


def doctor(acknowledge_gpu_crash=False):
    if acknowledge_gpu_crash and not _acknowledge_gpu_crash():
        return False
    info(f"{PRETTY} {VERSION} — system check")
    manager, hint = next(((pm, h) for pm, h in (
        ("apt-get", "sudo apt install {}"), ("dnf", "sudo dnf install {}"),
        ("pacman", "sudo pacman -S {}"), ("zypper", "sudo zypper in {}"))
        if shutil.which(pm)), (None, "install: {}"))
    miss = []
    print(f"  {'data folder':12} : {data_folder_summary()}")
    print(f"  {'python3':12} : {sys.version.split()[0]}")
    # The game, the engine and xodus-cli are x86-64 programs (#250).
    print(f"  {'cpu':12} : {hostarch.summary()}")
    arch_problem = hostarch.problem()
    if arch_problem:
        warn(arch_problem)
    # Which engine runs, and whether FEX-Emu is inside it or the kernel's
    # binfmt emulator runs all of it (#250).
    print(f"  {'engine':12} : {engine_arch.summary()}")
    engine_notice = engine_arch.fallback_notice()
    if engine_notice:
        warn(engine_notice)
    _warn_about_community_engine()
    # A stock openSUSE refuses Wine execmod (#380).
    print(f"  {'selinux':12} : {selinux.summary()}")
    selinux_problem = selinux.problem()
    if selinux_problem:
        warn(selinux_problem)
    for tool, pkg in (("tar", "tar"), ("curl", "curl"), ("unzstd", "zstd")):
        have = shutil.which(tool)
        print(f"  {tool:12} : {'OK' if have else 'MISSING'}")
        if not have and not (tool == "curl" and shutil.which("wget")):
            miss.append(pkg)
    # PySide6 is not named in `miss`: bol.deps.ensure_gui_deps() fetches the
    # pinned PySide6-Essentials wheels on the first GUI launch, so a
    # portable .pyz or a bare checkout without it is ready even though the
    # import is not there yet. Reporting it as missing would also have to
    # name a package -- and there is no `python3-pyside6` to
    # install on Debian or Ubuntu, where it is split per Qt module
    # (python3-pyside6.qtcore, .qtgui, .qtwidgets).
    print(f"  {'PySide6':12} : {gui_toolkit_summary()}")
    # A toolkit that is there but cannot load is a missing package all the
    # same: libgthread-2.0 on a stock openSUSE, libxcb-cursor0 on Ubuntu.
    gui_library = None
    if deps.have("PySide6"):
        import_error = deps.gui_import_error()
        gui_library = deps.missing_shared_library(import_error) \
            if import_error else deps.xcb_plugin_missing_library()
    if gui_library:
        libraries = deps.missing_qt_libraries(gui_library)
        command = deps.install_hint(*libraries)
        # "sudo <manager> <verb> <package>..." -> the packages.
        miss.extend(command.split()[3:] if command and
                    command.startswith("sudo ") else libraries)
    cr_ok = deps.have("cryptography")
    print(f"  {'cryptography':12} : "
          f"{'OK (login)' if cr_ok else 'MISSING (login)'}")
    if not cr_ok:
        # Arch drops the "3": python3-cryptography is no package there.
        miss.append("python-cryptography" if manager == "pacman"
                    else "python3-cryptography")
    # Minecraft is downloaded from the Microsoft Store, and xodus-cli opens
    # that sign-in in an embedded WebKitGTK webview. Without the library it
    # cannot even start -- not the download and not an installed game, whose
    # executable stays encrypted -- so name it here rather than at the first
    # download. Hosts that cannot install it use the bundled runtime instead.
    webkit_summary, webkit_package = webview.status()
    print(f"  {'webkit2gtk':12} : {webkit_summary}")
    if webkit_package:
        miss.append(webkit_package)
    # Whether that sign-in is on file, and where. Never a missing dependency:
    # it is linked from the launcher, not installed. It is printed with its
    # path because losing it is expensive -- each fresh sign-in claims one of
    # the account's ten Microsoft Store devices (issue #198) -- so a report
    # that "it asks me to sign in every time" can be answered from here
    # instead of from inside the sandbox.
    from . import xodus

    print(f"  {'store acct':12} : "
          + ("linked" if xodus.signed_in() else "not linked")
          + f" ({xodus.XODUS_KEYRING})")
    # And how the last Xbox Live sign-in went: whose side a failure was on is
    # what a player asks next (#543).
    from .gamesetup import last_xbox_signin

    print(f"  {'xbox live':12} : "
          + (last_xbox_signin() or "no sign-in on record"))
    # And whether the installed build can still be decrypted. A Store package
    # keeps the game executable as ciphertext and the only copy of the plain
    # one is made, at every launch, out of the package file beside it -- so a
    # game directory that lost it is unplayable while looking complete.
    from .games import edition_exe, game_executable, is_bedrock, selected_edition

    settings = load_settings()
    game_dir = (settings.get("game_dir") or "").strip()
    edition = selected_edition(settings)
    game_exe = game_executable(game_dir, edition) if game_dir else None
    if not is_bedrock(edition):
        print(f"  {'title':12} : {edition['name']} (Minecraft for "
              "Windows' own checks are skipped)")
    if game_exe is not None and xodus.exe_is_encrypted(game_exe):
        print(f"  {'mc package':12} : "
              + ("OK" if not xodus.lost_package_cache(
                  game_dir, edition_exe(edition)) else
                 f"MISSING ({xodus.PACKAGE_CACHE} in {game_dir}) — "
                 "press PLAY to download this build again"))
    # Whether the installed build still carries the two HBUI patches that
    # keep the Servers tab reachable and hide the in-game Sign-in link. They
    # fail silently by nature -- a Minecraft build rebundles its minified UI
    # and the anchors stop matching -- and nothing else notices: the game
    # starts, setup reports success, and only the Play screen behaves as
    # though no patch had run (#227/#228/#229).
    if is_bedrock(edition):
        signin_summary, signin_problem = fixups.hbui_signin_gate_status(
            game_dir)
        print(f"  {'sign-in ui':12} : {signin_summary}")
        if signin_problem:
            warn(signin_problem)
    # Java Edition runs without any of the above (#460).
    print(f"  {'java edition':12} : {javaedition.summary()}")
    # Which controllers the launcher window itself can be driven with. The
    # game reads its own pad through GameInput inside the prefix, so a blank
    # here says nothing about playing -- only about navigating the launcher
    # with no mouse, which is how Steam Game Mode reaches PLAY.
    print(f"  {'controller':12} : {gamepad.summary()}")
    gpu_notes = []
    gpu_problem = graphics_safety_problem(notes=gpu_notes)
    print(f"  {'graphics':12} : "
          f"{'BLOQUÉ' if gpu_problem else 'OK (no unsafe state found)'}")
    if gpu_problem:
        warn("Unsafe graphics session: " + gpu_problem + ". Repair the host "
             "GPU driver and reboot; no Vulkan probe was attempted.")
    else:
        for note in gpu_notes:
            warn(note)
    # Wine 11 has no esync/fsync; without ntsync every wait is a wineserver
    # round-trip and the game behaves as if it were single-threaded. Import
    # lazily so the ordinary doctor keeps not depending on the Wine modules.
    from .proton import proton_path

    engine = proton_path()
    # Launch drops an inherited PROTON_NO_NTSYNC, so only the Advanced
    # custom-environment field can really disable the fast path; report on
    # the same basis rather than on this shell's environment.
    custom = custom_env_map(load_settings().get("custom_env") or "")
    print(f"  {'fast sync':12} : {inproc_sync_summary(engine, environ=custom)}")
    sync_problem = inproc_sync_problem(engine, environ=custom)
    if sync_problem:
        warn(sync_problem)
    # Whether BOL_INPUT=wayland has a driver it can actually use. Reported
    # without a warning: the launcher runs on XWayland by default, so an
    # unusable native driver is not a problem for anyone who never asks for
    # it — but it is the first thing to look at for anyone who did (#180).
    print(f"  {'wayland drv':12} : {wayland_driver_summary(engine)}")
    # A non-controller hidraw device Wine can open can crash its whole HID
    # stack, and the in-game mouse with it; name the ones PLAY keeps away.
    print(f"  {'hidraw':12} : {hidraw_summary()}")
    # A desktop option can take Left Ctrl before Wine sees it, and with it
    # every Ctrl shortcut in the game's text fields (#504).
    print(f"  {'left ctrl':12} : {ctrl_key_summary(engine=engine)}")
    ctrl_problem = ctrl_key_problem(engine=engine)
    if ctrl_problem:
        warn(ctrl_problem)
    # KDE can use the middle button to scroll, and Minecraft then never sees
    # it pressed: Pick Block does nothing (#497).
    print(f"  {'middle click':12} : {middle_button_summary()}")
    middle_problem = middle_button_problem()
    if middle_problem:
        warn(middle_problem)
    # What the graphics payload granted the game last time it ran: the tier
    # Minecraft's Ray Traced mode is gated on, read back from the launch log
    # rather than measured here, since answering it live would mean opening
    # the GPU device this check exists to avoid (#153).
    print(f"  {'ray tracing':12} : {ray_tracing_summary()}")
    rt_problem = ray_tracing_problem()
    if rt_problem:
        warn(rt_problem)
    # And which card that was. On a laptop both cards look busy while the
    # game runs, since the integrated one shows what the discrete one draws,
    # so only the engine's own record of the device it opened settles which
    # one Minecraft rendered on (#333).
    from .gpus import rendered_on_summary

    print(f"  {'rendered on':12} : {rendered_on_summary()}")
    # The same "it lags" report, from causes outside the engine entirely:
    # no memory, no disk, windowed vsync, a render distance past the main
    # thread. Prefix-scoped, so it is imported next to the other Wine module.
    from .prefix import active_prefix

    # With the settings it also names the card the last session drew on, a
    # cap of 30 FPS or less, the Legacy renderer and a power-saving mode.
    from .util import _screen_refresh_hz

    prefix = active_prefix()
    perf_problems = performance_problems(
        prefix, DATA, settings=load_settings(),
        refresh_probe=_screen_refresh_hz)
    print(f"  {'performance':12} : {problems_summary(perf_problems)}")
    for perf_problem in perf_problems:
        warn(perf_problem)
    # What Discord shows while you play. Nothing here can keep the game from
    # starting, but "my friends do not see it" has three separate answers --
    # switched off, Discord not running, or a build with no application id --
    # and only this line tells them apart.
    print(f"  {'discord':12} : {discord.presence_summary(load_settings())}")
    # And the half of "my friends do not see me" that is not Discord at all:
    # under Wine nothing in the game publishes Xbox Live presence, so the
    # launcher does it, and this says whether it will (#238, #243).
    print(f"  {'xbox friends':12} : "
          f"{presence.presence_summary(load_settings())}")
    presence_problem = presence.presence_problem(load_settings())
    if presence_problem:
        warn(presence_problem)
    if miss:
        warn("To install: " + hint.format(" ".join(sorted(set(miss)))))
        return False
    if gpu_problem or arch_problem:
        return False
    ok("System ready.")
    return True
