"""bol.cli — argument parsing and command dispatch (main)."""
# SPDX-License-Identifier: MIT

import argparse
import ipaddress
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import javaedition, supervision, windowless
from .auth import NativeAuth, msa_signed_in, msa_signed_out_by_update
from .config import APP, PRETTY, VERSION
from .content import cmd_import
from .doctor import doctor
from .games import (
    installed_builds,
    is_bedrock,
    list_editions,
    list_versions,
    remove_build,
    selected_build_unfinished,
    selected_edition,
)
from .gamesetup import do_setup, update_game_before_play
from .launch import (
    direct_launch_readiness,
    launch,
)
from .log import (
    IS_TTY,
    BolError,
    desktop_notify,
    die,
    err,
    failure_message,
    info,
    ok,
    warn,
)
from .neterrors import busy, unreachable
from .network import diagnose_network
from .playguard import AlreadyRunning, go_along
from .prefix import reset_prefix
from .profiles import (
    create_profile,
    list_profiles,
    play_launch_command,
    profile_launch_command,
    require_profile_shortcuts_supported,
    require_shortcuts_supported,
    write_play_shortcut,
    write_profile_shortcut,
)
from .update import check_for_update, self_update, update_kind
from .util import load_settings, save_settings


def _read_comment_file(path):
    """The text of ``report --comment-file``, or a sentence saying why it
    has none: Python's own words ("[Errno 2] No such file or directory")
    were the message, and a file that is not text stopped on a traceback.
    """
    try:
        return Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        die(f"There is no file {path}.")
    except IsADirectoryError:
        die(f"{path} is a folder: give the text file in it.")
    except PermissionError:
        die(f"{path} cannot be read by this account.")
    except (UnicodeDecodeError, ValueError):
        die(f"{path} is not a text file: the comment has to be plain text.")
    except OSError as exc:
        die(f"{path} cannot be read: {exc.strerror or exc}.")


def _host_ip(value):
    """``doctor --host``: an IP address, refused before anything runs.

    Anything else went through every system check and came out as one more
    failed check at the end ("Route target must be a literal IPv4 or IPv6
    address."), instead of an error in what was typed.
    """
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{value!r} is not an IP address. Give the address of the other "
            "device on your network, such as 192.168.1.20.") from None


def _run_network_diagnostics(host_ip=None):
    """Run and display the read-only connectivity checks."""
    healthy, checks = diagnose_network(host_ip)
    for check in checks:
        state = "OK" if check.ok is True else (
            "FAIL" if check.ok is False else "INFO"
        )
        print(
            f"  {check.kind:14} {check.target}: {state} — {check.detail}"
        )
    return healthy


def _fmt_size(size):
    value = float(size or 0)
    for unit in ("B", "KiB", "MiB"):
        if value < 1024:
            return f"{value:.0f} {unit}"
        value /= 1024
    return f"{value:.1f} GiB"


def _build_notes(build):
    notes = []
    if build["in_use"]:
        notes.append("in use")
    if not build["playable"]:
        notes.append("incomplete")
    if build["legacy"]:
        notes.append("installed before the move to the Store")
    if not build["managed"]:
        notes.append("your own folder")
    return notes


# Said by every command that lists or removes a build, because it is the one
# thing a player needs to know before deleting one and the one thing the
# folder name does not tell them.
_BUILDS_KEEP_NOTE = (
    "Worlds, settings, screenshots and packs are kept with your profile, not "
    "in these folders, so removing a build removes only the download."
)


def _build_label(build):
    """How 'versions' names one installable build.

    A title only the Store serves has a single entry, "current": the build
    the Store has today. Once it is installed, its own number says more.
    """
    from .xodus import STORE_BUILD

    if build.get("source") == "mojang":
        return "the version picked in Mojang's launcher"
    if build["version"] == STORE_BUILD:
        return build.get("build") or "latest from the Microsoft Store"
    return build["version"]


# How 'versions' marks a build the GdkLinks index does not list yet (#427).
_BUILD_SOURCES = {
    "store": "from the Microsoft Store, not in the index yet",
    "added": "added by you, not in the index yet",
}


def _add_build(links, edition_id=None):
    """'versions --add': keep a build the index does not list yet."""
    from . import extrabuilds  # noqa: PLC0415

    try:
        build = extrabuilds.add_build(links, edition_id)
    except extrabuilds.ExtraBuildError as exc:
        die(str(exc))
    name = (extrabuilds.edition(build["edition"]) or {}).get(
        "name", "Minecraft")
    ok(f"{name} {build['version']} added to the list of builds "
       f"({len(build['urls'])} link(s), {build['size'] / 2**30:.2f} GiB).")
    info(f"Install it with: setup --mc {build['edition']} "
         f"--version {build['version']}. Your account still has to own "
         "Minecraft: the download asks Microsoft for its licence.")


def _known_edition(name):
    """The edition ``name`` (an id such as "preview") stands for, or a
    refusal that lists the ids there are."""
    editions = list_editions(True)
    wanted = name.strip().lower()
    found = next((e for e in editions if e["id"] == wanted), None)
    if found is None:
        die(f"Unknown Minecraft edition '{name}'; expected "
            + " or ".join(e["id"] for e in editions) + ".")
    return found


def _versions_edition(a):
    """The edition 'versions --mc' names, checked, or None without one.

    A name that is no edition was ignored without a word by the list and
    --installed, and --remove or --forget then said no build matched it.
    An edition beside the list or --installed does not narrow it: --mc only
    says which edition --remove, --forget or --add means, and the player is
    told so instead of being left to think the list was narrowed.
    """
    if not (a.mc or "").strip():
        return None
    edition_id = _known_edition(a.mc)["id"]
    if not (a.add or a.forget or a.remove):
        warn("--mc only goes with --remove, --forget or --add, to say "
             "which edition they mean; every edition is listed.")
    return edition_id


def _forget_build(version, edition_id=None):
    """'versions --forget': drop a build added with --add."""
    from . import extrabuilds  # noqa: PLC0415

    editions = ([edition_id] if edition_id
                else [e["id"] for e in extrabuilds.indexed_editions()])
    gone = [e for e in editions if extrabuilds.forget_build(e, version)]
    if not gone:
        die(f"{version} is not a build added to the list.")
    ok(f"{version} taken off the list ({', '.join(gone)}). A build "
       "already installed stays installed.")


def _list_installed_builds():
    """Every Minecraft build on this machine, and what it takes up."""
    builds = installed_builds()
    if not builds:
        info("No Minecraft build is installed.")
        return
    total = 0
    for build in builds:
        total += build["size"] or 0
        notes = _build_notes(build)
        print(f"  {build['version']:<14}{_fmt_size(build['size']):>10}  "
              f"{build['name']}"
              + (f"  ({', '.join(notes)})" if notes else ""))
        print(f"      {build['path']}")
    info(f"{len(builds)} build(s), {_fmt_size(total)} in total. "
         + _BUILDS_KEEP_NOTE)


def _remove_installed_build(wanted, edition_id=None):
    """Delete one downloaded build, named by version or by folder."""
    builds = installed_builds(with_size=False)
    if "/" in wanted:
        target = Path(wanted).expanduser().resolve()
        matches = [b for b in builds if b["path"].resolve() == target]
    else:
        matches = [b for b in builds if b["version"] == wanted]
        if edition_id:
            matches = [b for b in matches if b["edition"] == edition_id]
    if not matches:
        die(f"No installed build matches '{wanted}'. See: {APP} versions "
            "--installed")
    if len(matches) > 1:
        die(f"'{wanted}' matches {len(matches)} installed builds. Name the "
            "edition with --mc, or pass the folder instead: "
            + ", ".join(str(b["path"]) for b in matches))
    build = matches[0]
    if not build["managed"]:
        die(f"{build['path']} is a folder you pointed the launcher at, so it "
            "is not the launcher's to delete.")
    freed = remove_build(build["path"])
    ok(f"Removed {build['name']} {build['version']} — {_fmt_size(freed)} "
       "freed.")
    info(_BUILDS_KEEP_NOTE)


def _chromeos_container(root=Path("/")):
    """Whether this runs in ChromeOS's Linux container (Crostini)."""
    return ((root / "dev/.cros_milestone").exists()
            or (root / "opt/google/cros-containers").is_dir())


def _prefer_x11_on_chromeos(environ=None, root=Path("/")):
    """Draw the window through XWayland in ChromeOS's Linux container.

    Qt's own Wayland backend crashed the launcher there, on ChromeOS's
    compositor, and XWayland always runs beside it: the reporter of #302
    got the window with QT_QPA_PLATFORM=xcb. A platform someone chose is
    left alone. True when it set one.
    """
    env = os.environ if environ is None else environ
    if (env.get("QT_QPA_PLATFORM") or "").strip():
        return False
    if not (env.get("DISPLAY") or "").strip():
        return False
    if not (_chromeos_container(root)
            or (env.get("SOMMELIER_VERSION") or "").strip()):
        return False
    env["QT_QPA_PLATFORM"] = "xcb"
    return True


GUI_DISPLAY_BACKEND_KEY = "gui_display_backend"
GUI_DISPLAY_BACKENDS = ("wayland", "xcb")
# The platform *we* derived from settings. An execv relaunch inherits
# QT_QPA_PLATFORM, and this marker tells our own value from one a user or
# the system set, so the Restart button can apply a newly saved backend.
_GUI_QPA_MARKER = "BOL_GUI_QPA_FROM_SETTINGS"

_GNOME_LOGICAL_MONITOR_RE = re.compile(
    r"\(\s*-?\d+\s*,\s*-?\d+\s*,\s*([0-9]+(?:\.[0-9]+)?)\s*,\s*uint32\s+\d+\s*,\s*(?:true|false)\b"
)
_KSCREEN_SCALE_RE = re.compile(r"\bScale:\s*([0-9]+(?:\.[0-9]+)?)\b")
_XFT_DPI_RE = re.compile(r"^\s*Xft\.dpi\s*:\s*([0-9]+(?:\.[0-9]+)?)\s*$", re.MULTILINE)


def _is_fractional_scale(scale: float) -> bool:
    """True when ``scale`` is a valid non-integer scaling factor (e.g. 1.25, 1.5)."""
    return scale > 0.0 and abs(scale - round(scale)) > 0.01


def _has_fractional_scale(scales) -> bool:
    return any(_is_fractional_scale(s) for s in scales)


def _parse_gnome_display_scales(text: str) -> list[float]:
    return [float(m.group(1)) for m in _GNOME_LOGICAL_MONITOR_RE.finditer(text or "")]


def _run_probe(cmd: list[str], timeout: float = 1.5) -> str:
    try:
        res = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False,
        )
        return res.stdout if res.returncode == 0 else ""
    except OSError:
        return ""
    except subprocess.SubprocessError:
        return ""


def _detect_display_scales(environ=None, runner=_run_probe) -> list[float]:
    """Best-effort probe of active desktop display scale factors before Qt starts."""
    env = os.environ if environ is None else environ

    # 1. GNOME Mutter DisplayConfig (Wayland & X11)
    out = runner([
        "gdbus", "call", "--session",
        "--dest", "org.gnome.Mutter.DisplayConfig",
        "--object-path", "/org/gnome/Mutter/DisplayConfig",
        "--method", "org.gnome.Mutter.DisplayConfig.GetCurrentState",
    ])
    scales = _parse_gnome_display_scales(out)
    if scales:
        return scales

    # 2. KDE Plasma kscreen-doctor
    out = runner(["kscreen-doctor", "-o"])
    scales = [float(m.group(1)) for m in _KSCREEN_SCALE_RE.finditer(out or "")]
    if scales:
        return scales

    # 3. Explicit toolkit scale env vars
    env_scales = []
    for key in ("QT_SCALE_FACTOR", "GDK_DPI_SCALE"):
        raw = (env.get(key) or "").strip()
        if raw:
            try:
                env_scales.append(float(raw))
            except ValueError:
                pass
    if env_scales:
        return env_scales

    # 4. Xresources Xft.dpi (e.g. 120 -> 1.25, 144 -> 1.5)
    out = runner(["xrdb", "-query"])
    m = _XFT_DPI_RE.search(out or "")
    if m:
        dpi = float(m.group(1))
        if dpi > 0:
            return [dpi / 96.0]

    return []


def _apply_gui_display_backend(
    environ=None,
    load_fn=load_settings,
    save_fn=save_settings,
    scale_detector=None,
):
    """Apply saved GUI display backend, auto-detecting once on first run.

    On first initialization (when ``gui_display_backend`` is not yet stored in
    settings), fractional display scaling (such as 125% / 150% on laptops)
    defaults to ``xcb`` (XWayland) to avoid blurry Qt Wayland scaling, while
    standard integer scaling (100%, 200%, ...) defaults to ``wayland``.
    Once written, subsequent launches strictly respect the saved preference
    and never override user changes. After an in-place restart the value we
    set last time is recognised and re-derived from the saved choice.
    """
    env = os.environ if environ is None else environ
    settings = load_fn()
    backend = (settings.get(GUI_DISPLAY_BACKEND_KEY) or "").strip().lower()
    if backend not in GUI_DISPLAY_BACKENDS:
        detector = scale_detector or (lambda: _detect_display_scales(env))
        scales = detector()
        backend = "xcb" if _has_fractional_scale(scales) else "wayland"
        settings[GUI_DISPLAY_BACKEND_KEY] = backend
        try:
            save_fn(settings)
        except Exception:
            pass

    inherited = (env.get("QT_QPA_PLATFORM") or "").strip()
    ours = (env.get(_GUI_QPA_MARKER) or "").strip()
    if inherited and inherited != ours:
        return backend  # chosen by the user / system / ChromeOS: leave it
    # Our own value from before an in-place restart (execv): re-derive it.
    env.pop(_GUI_QPA_MARKER, None)
    if inherited:
        env.pop("QT_QPA_PLATFORM", None)
    platform = None
    if backend == "xcb" and (env.get("DISPLAY") or "").strip():
        platform = "xcb"
    elif backend == "wayland" and (env.get("WAYLAND_DISPLAY") or "").strip():
        platform = "wayland"
    if platform:
        env["QT_QPA_PLATFORM"] = platform
        env[_GUI_QPA_MARKER] = platform
    return backend


def _open_gui():
    """Open the launcher window, loading Qt only when it is actually asked for.

    Importing bol.gui pulls the whole Qt stack in, which used to happen for
    every command on the way to `main()`. That made two failures much worse
    than they are: a toolkit that is not installed yet (portable .pyz, bare
    checkout) never reached the pip bootstrap below, and a host missing one of
    Qt's own shared libraries took every other command down with a traceback
    nobody could act on -- "ImportError: libzstd.so.1: cannot open shared
    object file" in place of a launcher (issue #205). Imported here, the GUI
    is the only thing that needs Qt, and what is missing gets a name.
    """
    from . import deps
    # Only the toolkit itself is worth stopping for, and only when it really
    # is absent: bol.gui bootstraps the rest (python-xlib) once it is
    # imported, and works without it.
    if not deps.have("PySide6"):
        # The toolkit is about to be downloaded, before any window exists to
        # say so: a terminal gets the list of hosts first, and the window's
        # own first-run notice is told what was already fetched.
        from . import netpolicy
        if not netpolicy.decided():
            netpolicy.choose_in_terminal()
            os.environ["BOL_BOOTSTRAP_FETCHED"] = "1"
    if not deps.have("PySide6") and "PySide6" in deps.ensure_gui_deps():
        die("The launcher window needs the Qt toolkit (PySide6), which is "
            "not installed here and could not be installed automatically. "
            "Install it with pip, or use the AppImage, Flatpak, .deb or .rpm "
            f"— each of those carries it. `{APP} play` needs none of it.")
    # The toolkit the launcher fetched itself also gets the system libraries
    # Qt links and this host lacks (libgthread-2.0 on openSUSE, the xcb-util
    # family on Ubuntu and Mint); a system or pip one is left as it is.
    deps.fill_qt_library_gaps()
    # Qt picks its platform when it starts, so before bol.gui is imported.
    _prefer_x11_on_chromeos()
    _apply_gui_display_backend()
    # And a plugin it cannot load is not an exception but an abort, with
    # nothing on screen when the menu started the launcher: Ubuntu and Mint
    # install no libxcb-cursor0, which a pip PySide6 needs.
    library = deps.xcb_plugin_missing_library() if deps.qt_will_use_xcb() \
        else None
    if library:
        _missing_gui_library(deps, library, " for Qt's X11 support")
    try:
        from .gui import gui
    except ImportError as exc:
        library = deps.missing_shared_library(exc)
        if library is None:
            raise
        _missing_gui_library(deps, library)
    gui()


def _missing_gui_library(deps, library, purpose=""):
    # Every one this host lacks, not only the one the loader stopped at.
    libraries = deps.missing_qt_libraries(library)
    hint = deps.install_hint(*libraries)
    if len(libraries) == 1:
        needs, them = f"the system library {library}{purpose}", "it"
        where = "the package your distribution ships it in"
    else:
        needs = (f"the system libraries {', '.join(libraries[:-1])} and "
                 f"{libraries[-1]}")
        them, where = "them", "the packages your distribution ships them in"
    message = (
        f"The launcher window needs {needs}, which this system does not "
        f"have. Install {f'{them} ({hint})' if hint else where}, then open "
        f"the launcher again — `{APP} play` and `{APP} doctor` keep working "
        f"without {them}.")
    if not IS_TTY:
        desktop_notify(message)
    die(message)


def _report_launch_failure(message):
    """Show why PLAY stopped when a shortcut left no terminal to print to."""
    if IS_TTY:
        return
    desktop_notify(f"Minecraft did not start.\n{message}")


def _list_instances():
    """Print the games that are running, across every profile."""
    from . import instances
    running = instances.list_instances()
    if not running:
        info("No Minecraft instance is running.")
        return
    rows = [("ID", "PROFILE", "GAME", "WINDOW", "UP", "PID")]
    for item in running:
        build = " ".join(part for part in (item.title, item.version) if part)
        rows.append((item.id, item.profile, build,
                     "hidden" if item.hidden else "visible",
                     instances.format_uptime(item.uptime()), str(item.pid)))
    widths = [max(len(row[column]) for row in rows)
              for column in range(len(rows[0]))]
    for row in rows:
        print("  ".join(cell.ljust(width)
                        for cell, width in zip(row, widths)).rstrip())


def _instance_targets(reference, everything):
    from . import instances
    if everything:
        return instances.list_instances()
    if not reference:
        die("Name the instance (its ID or its profile, see "
            f"'{APP} instances'), or pass --all.")
    return [instances.find(reference)]


def _cmd_instances(a, parser):
    from . import instances
    if a.instances_cmd in (None, "list"):
        _list_instances()
    elif a.instances_cmd in ("show", "hide"):
        hide = a.instances_cmd == "hide"
        targets = _instance_targets(a.instance, a.all)
        if not targets:
            info("No Minecraft instance is running.")
        for item in targets:
            changed = instances.set_hidden(item, hide)
            ok(f"{item.id}: {'hidden' if hide else 'shown'}"
               + ("" if changed else
                  " (no window yet; it will follow as soon as the game "
                  "opens one)" if hide else
                  " (it had no hidden window)"))
    elif a.instances_cmd == "close":
        targets = _instance_targets(a.instance, a.all)
        if not targets:
            info("No Minecraft instance is running.")
        for item in targets:
            info(f"Closing {item.id} ({item.profile}) …")
            result = instances.close_instance(item, force=a.force)
            ok(f"{item.id}: closed." if result == "closed" else
               f"{item.id}: stopped.")
    else:
        parser.print_help()


def _setup_java(a):
    """'setup' for Java Edition: Mojang's launcher, and nothing else."""
    if a.version:
        warn("--version is not for Java Edition: its versions are picked in "
             "Mojang's launcher.")
    javaedition.setup(force=a.force)
    javaedition.choose()


def _play_java(a):
    """'play' for Java Edition: until Mojang's launcher and the game it
    starts are both closed, as with any other game."""
    if a.editor:
        die("Bedrock Editor is part of Minecraft for Windows, not of "
            f"{javaedition.EDITION['name']}.")
    if a.hidden:
        warn("--hidden is not for Java Edition: Mojang's launcher is a "
             "window to click in.")
    javaedition.play()


def _play(a):
    """'play' for a game this launcher starts itself."""
    # First: another start of this profile may be getting it ready, and this
    # one has nothing to update or install then (#597).
    go_along()
    # Offline is a real way to play, so this warns and carries on --
    # but it says so here rather than letting Realms, servers and
    # friends come up missing in-game with nothing having mentioned
    # a sign-in (#240).
    if not msa_signed_in() and _plays_xbox_live():
        bedrock = is_bedrock(selected_edition())
        if msa_signed_out_by_update():
            # The account was there yesterday: say the update signed
            # it out, or its skin packs vanishing from the Dressing
            # Room reads as content lost (#396).
            warn("Signed out by this update: Xbox Live now signs in "
                 "another way, so the account an earlier version "
                 "linked has to sign in once more."
                 + (" Until then: no Realms, no servers, no friends, "
                    "no Marketplace and none of the skin packs the "
                    "account owns." if bedrock else ""))
        else:
            warn("Not signed in for online play: no Realms, no "
                 "servers, no friends, no Marketplace and none of "
                 "the skin packs the account owns."
                 if bedrock else
                 "Not signed in: the game cannot reach Xbox Live.")
        info(f"Sign in with:  {APP} login")
    # A poweroff or a stopped scope with the game running lets the
    # session finish its teardown before the launcher goes.
    supervision.install()
    update_game_before_play(always=a.update)
    # A build whose install did not finish, or whose last launch
    # found files of its own missing, is downloaded again into its
    # folder first, as PLAY in the window does (#524): started as it
    # is, it closes before its window opens.
    if selected_build_unfinished():
        do_setup()
    # Passed only when asked for: a visible launch is the call it
    # has always been.
    launch(editor=a.editor, **({"hidden": True} if a.hidden else {}))


def _plays_xbox_live():
    """Whether PLAY starts a game that signs in through Xbox Live."""
    from .games import uses_xbox_live
    from .util import load_settings
    return uses_xbox_live(load_settings().get("game_dir"))


def _before_network_command(cmd):
    """The first-run notice, then what the player's choice allows.

    Before `setup` or `play` connect to anything, a terminal is shown the
    full list of hosts once and asked how updates should be checked. In
    "auto" the signed data file is refreshed if it is due -- a few seconds
    at most, and a failure changes nothing -- and incident notices are
    printed. Nothing here can stop the command.
    """
    try:
        from . import feed, netpolicy
        from .util import load_settings
        netpolicy.choose_in_terminal()
        feed.refresh_if_due(timeout=4)
        for notice in feed.notices(
                minecraft=load_settings().get("mc_version")):
            line = notice["title"]
            if notice.get("text"):
                line += " — " + notice["text"]
            if notice.get("url"):
                line += f" ({notice['url']})"
            (warn if notice.get("level") != "info" else info)(line)
    except Exception:
        pass


def _cmd_network(a):
    from . import feed, netpolicy
    from .update import describe_install
    if a.mode:
        netpolicy.set_mode(a.mode)
        ok(f"Update checks: {netpolicy.MODE_LABELS[a.mode]}.")
        return
    print(netpolicy.disclosure_text())
    print()
    current = netpolicy.mode()
    print("Update checks: " + (netpolicy.MODE_LABELS[current] if current
                               else "not chosen yet (nothing is checked)"))
    for key in netpolicy.MODES:
        print(f"  {APP} network {key:<5} {netpolicy.MODE_HELP[key]}")
    print("Release channel: " + netpolicy.channel())
    print("This install: " + describe_install())
    state = feed.status()
    if not state["in_service"]:
        print("Data file: not in service in this build")
    elif state["serial"]:
        print(f"Data file: {state['serial']}")
    else:
        print("Data file: none fetched yet")


def _cmd_engine(a):
    """Show, list or choose the x86-64 game engine revision, or the
    community engine (Settings ▸ Advanced ▸ Game engine)."""
    from . import cachyos, engine_arch
    from .config import WINEGDK_BUILD_REV
    from .util import load_settings, save_settings
    if a.action == "list":
        from .winegdk import published_engines
        try:
            engines = published_engines(ignore_cache=True)
        except (OSError, ValueError) as exc:   # offline, or GitHub down
            die("Could not list the game engines: "
                f"{unreachable(exc) or exc}")
        if not engines:
            print("No published game engine found.")
        chosen = engine_arch.chosen_rev()
        for item in engines:
            notes = []
            if item["pinned"]:
                notes.append("recommended, what Automatic uses")
            elif item["newer"]:
                notes.append("newer, not tested with this launcher")
            else:
                notes.append("older")
            if item["rev"] == chosen:
                notes.append("chosen")
            print(f"  {item['rev']:<28} {item['date']}  ({', '.join(notes)})")
        if cachyos.problem() is None:
            notes = [f"{cachyos.NAME}, a community build without {PRETTY}'s "
                     "own Wine patches"]
            try:
                release = cachyos.lookup(ignore_cache=True)
            except (OSError, ValueError) as exc:
                release = None
                notes.append(f"release unknown: {unreachable(exc) or exc}")
            if release:
                notes.append(f"newest: {release.rev}")
            if chosen == engine_arch.COMMUNITY:
                notes.append("chosen")
            print(f"  {engine_arch.COMMUNITY:<28} "
                  f"{release.date if release else '':<10}  "
                  f"({', '.join(notes)})")
        return
    if a.action == "use":
        if not a.rev:
            die(f"Say which engine: {APP} engine use auto, or a revision "
                f"from {APP} engine list.")
        s = load_settings()
        if a.rev in ("auto", "automatic", WINEGDK_BUILD_REV):
            s.pop(engine_arch.REV_SETTING, None)
            save_settings(s)
            ok(f"Game engine: Automatic ({WINEGDK_BUILD_REV}).")
            return
        if cachyos.is_name(a.rev):
            reason = cachyos.problem()
            if reason:
                die(f"{reason} Nothing was changed.")
            try:
                release = cachyos.lookup(ignore_cache=True)
            except (OSError, ValueError) as exc:   # offline, or GitHub down
                why = unreachable(exc) or str(exc) or type(exc).__name__
                warn(f"Could not look for its newest release. {why} The next "
                     "PLAY looks again.")
            else:
                if release is None:
                    die(f"{cachyos.REPO} has no release this launcher can "
                        "check, so nothing was changed.")
            s[engine_arch.REV_SETTING] = engine_arch.COMMUNITY
            save_settings(s)
            ok(f"Game engine: {cachyos.NAME}, at the next PLAY instead of "
               f"{WINEGDK_BUILD_REV}. It is a community build, without "
               f"{PRETTY}'s own Wine patches. {APP} engine use auto goes "
               "back.")
            return
        rev = engine_arch.valid_rev(a.rev)
        if not rev:
            die(f"Not an engine revision: {a.rev!r}.")
        # A name typed by hand: one that was never published was saved all
        # the same, and the next PLAY failed to download it, saying to check
        # the network.
        from .winegdk import published_engines
        try:
            published = {item["rev"] for item in published_engines()}
        except (OSError, ValueError) as exc:   # offline, or GitHub down
            why = unreachable(exc) or str(exc) or type(exc).__name__
            warn(f"Could not check that {rev} is a published game engine. "
                 f"{why} If it is not, the next PLAY cannot download it.")
        else:
            if rev not in published:
                die(f"No published game engine is called {rev}, so nothing "
                    f"was changed. {APP} engine list shows them.")
        s[engine_arch.REV_SETTING] = rev
        save_settings(s)
        ok(f"Game engine: {rev}, at the next PLAY instead of "
           f"{WINEGDK_BUILD_REV}. {APP} engine use auto goes back.")
        return
    chosen = engine_arch.chosen_rev()
    if chosen == engine_arch.COMMUNITY:
        have = cachyos.installed()
        chosen = (f"{cachyos.NAME}, a community build, "
                  + (have.rev if have else "not installed yet"))
    print("Game engine: " + (f"{chosen} (chosen; Automatic would be "
                             f"{WINEGDK_BUILD_REV})" if chosen
                             else f"Automatic ({WINEGDK_BUILD_REV})"))
    print(f"  {APP} engine list         published engines")
    print(f"  {APP} engine use <rev>    play with another one")
    print(f"  {APP} engine use auto     back to this launcher's own")


def _cmd_update(a):
    """Check now. Asking for it is the consent for this one check; the
    first time, the list of hosts is shown before anything is contacted."""
    from . import feed, netpolicy
    if a.channel:
        netpolicy.set_channel(a.channel)
    if not netpolicy.decided():
        if netpolicy.choose_in_terminal() is None and IS_TTY:
            info("Update skipped.")
            return
    state, detail = feed.refresh()
    if state == "updated":
        ok(f"Data fixes updated ({detail}).")
    elif state == "error":
        warn(f"Data fixes could not be refreshed ({detail}); keeping what "
             "is installed.")
    if a.data_only:
        return
    try:
        rel = check_for_update(raise_errors=True)
    except Exception as exc:  # noqa: BLE001 - any of them, said as it is
        die("Could not check for a launcher update. "
            f"{unreachable(exc) or busy(exc) or exc}")
    if not rel:
        ok(f"{PRETTY} {VERSION} is up to date.")
        return
    info(f"Update available: v{rel['version']} (you have {VERSION}).")
    # git, a distribution's package, Flatpak and Nix only say who updates
    # them. Everything else installs, and only on a yes: without a terminal
    # to ask in, it used to install unasked -- from a script, a cron job,
    # or a terminal whose output went to a file.
    installs = update_kind() not in ("git", "system", "flatpak", "nix")
    if installs and not getattr(a, "yes", False):
        if not _can_ask():
            die(f"v{rel['version']} was not installed: there is no terminal "
                "to ask you in. To install it without being asked: "
                f"{APP} update --yes")
        try:
            answer = input(f"Install v{rel['version']} now? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() != "y":
            info("Update skipped.")
            return
    state, msg = self_update(rel)
    (ok if state == "ok" else warn)(msg)


def _can_ask():
    """Whether a question can be put to someone: a terminal shows it, and
    a terminal gives the answer."""
    try:
        return bool(IS_TTY and sys.stdin and sys.stdin.isatty())
    except (AttributeError, ValueError):
        return False


def _cmd_report(a, ask=input, out=print):
    """Collect a problem report, show what is in it, and send it on a yes.

    Nothing leaves before the confirmation: --preview and --output never
    send, and without a terminal the command stops unless --yes was given.
    """
    from . import report as problem

    info("Collecting system information and logs (nothing is sent yet) …")
    report = problem.collect()
    known = {piece.key.removeprefix("log:"): piece for piece in report.pieces}
    for name in a.without or ():
        piece = known.get(name)
        if piece is None:
            die(f"Unknown part '{name}'; this report has: "
                + ", ".join(sorted(known)))
        piece.included = False

    title, comment = a.title, a.comment
    if a.comment_file:
        comment = _read_comment_file(a.comment_file)
    asking = IS_TTY and not (a.preview or a.output or a.yes)
    if not title and asking:
        title = ask("Title (one line, what goes wrong): ")
    if comment is None and asking:
        comment = ask("What happened, and what did you expect? ")
    report.set_message(title or "", comment or "")

    out("")
    out("This report contains:")
    for piece in report.pieces:
        out(f"  [{'x' if piece.included else ' '}] "
            f"{piece.key.removeprefix('log:'):<22} {piece.title} "
            f"({len(piece.text):,} characters)")
    removed = report.removed()
    out("Removed before anything is shown or sent: "
        + (removed or "nothing personal was found") + ".")
    out("")
    if a.preview:
        out(report.full_text())
        info("Preview only: nothing was sent.")
        return
    if a.output:
        target = Path(a.output).expanduser()
        try:
            target.write_text(report.full_text(), encoding="utf-8")
        except OSError as exc:
            die(f"Cannot write {target}: {exc}")
        ok(f"Report saved to {target}. Nothing was sent.")
        return
    if not report.title:
        die("A report needs a title: --title \"what goes wrong\".")

    relay = None if a.browser else problem.relay_url()
    out(problem.destination() if relay else problem.destination(
        {problem.RELAY_ENV: "off"}))
    out(f"See all of it first with:  {APP} report --preview")
    if not a.yes:
        if not IS_TTY:
            die("Nothing was sent: confirm with --yes, or run this in a "
                "terminal.")
        answer = ask("Send this report? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            info("Nothing was sent.")
            return
    if relay:
        try:
            filed = problem.send(report, relay)
            if getattr(filed, "duplicate", False):
                ok("This problem has already been reported, so no new "
                   "issue was filed. Follow it here: " + filed)
            else:
                ok("Report filed: " + filed)
            return
        except problem.ReportError as exc:
            warn(f"{exc} Falling back to the browser.")
    path, url, opened = problem.open_in_browser(report)
    ok(f"Full report saved to {path}")
    if opened:
        info("Your browser is opening GitHub's new-issue form with the "
             "summary filled in. Attach that file there, then submit.")
    else:
        info("Open this address to file the issue, and attach that file:")
        out(url)
def _game_started_at():
    """When the running Minecraft process started (epoch seconds), or None."""
    from .prefix import active_prefix, prefix_processes
    try:
        boot = next(int(line.split()[1])
                    for line in Path("/proc/stat").read_text().splitlines()
                    if line.startswith("btime "))
        ticks = os.sysconf("SC_CLK_TCK")
    except (OSError, StopIteration, ValueError):
        return None
    for pid in prefix_processes(active_prefix()):
        try:
            if b"Minecraft.Windows.exe" not in Path(
                    f"/proc/{pid}/cmdline").read_bytes():
                continue
            # Field 22, counted after the parenthesised name, which may
            # itself hold spaces.
            stat = Path(f"/proc/{pid}/stat").read_text()
            return boot + int(stat.rsplit(")", 1)[1].split()[19]) / ticks
        except (OSError, IndexError, ValueError):
            continue
    return None


def _cmd_inject(dlls, wait=False, timeout=180.0):
    """Inject each DLL into the running game, in order.

    The launcher's own automatic injection takes a single DLL from Settings;
    this adds others (a test harness, a second tool) to a game started any
    way at all, without touching what the player configured. ``wait`` holds
    until the game is up and at its main menu, the moment a player injects by
    hand, so it can follow a ``play`` started in the background.
    """
    from .inject import _await_injection_moment, run_injector
    from .prefix import _mc_running
    if wait:
        deadline = time.monotonic() + timeout
        while not _mc_running():
            if time.monotonic() >= deadline:
                raise BolError(f"Minecraft did not start within "
                               f"{timeout:.0f} s.")
            time.sleep(0.5)
        since = _game_started_at() or time.time()
        if not _await_injection_moment(0, since):
            raise BolError("Minecraft exited before its main menu.")
    for dll in dlls:
        ok(f"Injected {run_injector(dll)} into Minecraft.")


def main():
    p = argparse.ArgumentParser(prog=APP, description=f"{PRETTY} {VERSION}")
    # Also what an update runs once before it replaces anything (bol.update).
    p.add_argument("--version", action="version",
                   version=f"{PRETTY} {VERSION}")
    # Taken off the command line by bol.__main__, which starts the command
    # again inside the profile; listed here so that --help shows it.
    p.add_argument("--profile", metavar="NAME", dest="profile_home",
                   help="run the command in the isolated profile NAME, "
                        "for instance from a Steam launch option")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("gui", help="open the launcher (default)")
    play = sub.add_parser("play", help="launch Minecraft")
    play.add_argument("--editor", action="store_true",
                      help="open Bedrock Editor instead of the game")
    play.add_argument("--hidden", action="store_true",
                      help="keep the game's window off the screen until it "
                           "is shown ('instances show'); for a game driven "
                           "by a tool rather than played")
    play.add_argument("--update", action="store_true",
                      help="install the newest Minecraft build first (always "
                           "done when Settings ▸ General has it switched on)")
    sp = sub.add_parser("setup", help="download & prepare Minecraft")
    sp.add_argument("--mc", metavar="EDITION",
                    help="edition to install: release, preview, education, "
                         "uwp (the UWP builds up to 1.21.114, on wine-uwp), "
                         "java (Mojang's own launcher for Java Edition), "
                         "or another Minecraft title of the Microsoft Store "
                         "(dungeons, dungeons2, legends); see 'versions'")
    sp.add_argument("--version", metavar="BUILD",
                    help="Bedrock build to install (default: the newest); "
                         "see 'versions'")
    sp.add_argument("--beta", action="store_true", help="allow beta editions")
    sp.add_argument("--force", action="store_true", help="re-download / rebuild")
    lv = sub.add_parser("versions", help="list installable Minecraft builds")
    lv.add_argument("--beta", action="store_true")
    lv.add_argument(
        "--installed", action="store_true",
        help="list the builds downloaded on this machine and what they take "
             "up, instead of what can be installed")
    lv.add_argument(
        "--remove", metavar="BUILD",
        help="delete a downloaded build, by version or by folder; worlds, "
             "settings and screenshots are kept")
    lv.add_argument(
        "--mc", metavar="EDITION",
        help="which edition --remove or --forget means, when a build is "
             "in more than one; with --add, the edition the link must be")
    lv.add_argument(
        "--refresh", action="store_true",
        help="check Microsoft's build index again instead of using the "
             "cached copy, which can be up to 12 hours old, and ask the "
             "Microsoft Store which build it serves now")
    lv.add_argument(
        "--add", metavar="LINK", nargs="+",
        help="add a build the list does not show yet, by its download "
             "link(s) on Microsoft's servers (http://assets1.xboxlive.com/"
             "….msixvc); it is listed until the index has it")
    lv.add_argument(
        "--forget", metavar="BUILD",
        help="take a build added with --add (or found on the Store) off "
             "the list; with --mc when it is in more than one edition")
    sub.add_parser("login", help="sign in to a Microsoft account")
    sub.add_parser(
        "store-login",
        help=("link the Microsoft account that owns Minecraft, so it can be "
              "downloaded from the Microsoft Store"),
    )
    ip = sub.add_parser("import",
                        help=("import .mcpack/.mcaddon/.mcworld/.mctemplate/"
                              ".mcskin, or a UWP build's own .appx/.msix "
                              "package"))
    ip.add_argument("files", nargs="+", metavar="FILE",
                    help="content file(s) to import")
    sub.add_parser("repair", help="reset the Wine prefix")
    ij = sub.add_parser(
        "inject",
        help="inject client DLL(s) into the running game, besides the one "
             "Settings injects automatically")
    ij.add_argument("dlls", nargs="+", metavar="DLL",
                    help="64-bit DLL(s) to load, in order")
    ij.add_argument("--wait", action="store_true",
                    help="wait for the game to start and reach its main "
                         "menu first (for use after a background 'play')")
    ij.add_argument("--timeout", type=float, default=180.0, metavar="S",
                    help="with --wait, how long to wait for the game to "
                         "start (default: 180)")
    dp = sub.add_parser("doctor", help="check host requirements")
    dp.add_argument(
        "--acknowledge-gpu-crash",
        action="store_true",
        help=("after repairing the graphics driver and rebooting, clear the "
              "interrupted-launch safety block"),
    )
    dp.add_argument(
        "--network",
        action="store_true",
        help="run read-only Xbox/Minecraft connectivity checks",
    )
    dp.add_argument(
        "--host",
        metavar="IP",
        type=_host_ip,
        help="also inspect the route to a LAN host IP (implies --network)",
    )
    pp = sub.add_parser(
        "profiles",
        help="create or list isolated Xbox account profiles",
    )
    profiles_sub = pp.add_subparsers(dest="profiles_cmd")
    profiles_create = profiles_sub.add_parser(
        "create",
        help="create an isolated profile and desktop shortcut",
    )
    profiles_create.add_argument("name", metavar="NAME")
    profiles_sub.add_parser("list", help="list isolated profiles")
    ins = sub.add_parser(
        "instances",
        help="list, hide, show or close the Minecraft instances that are "
             "running, across every profile",
    )
    instances_sub = ins.add_subparsers(dest="instances_cmd")
    instances_sub.add_parser("list", help="list running instances (default)")
    for name, text in (
            ("hide", "take an instance's window off the screen; the game "
                     "keeps running"),
            ("show", "put a hidden instance's window back on the screen"),
            ("close", "close an instance: its window is asked to close, and "
                      "the game is stopped if it does not")):
        one = instances_sub.add_parser(name, help=text)
        one.add_argument("instance", nargs="?", metavar="INSTANCE",
                         help="an ID from 'instances', the start of one, or "
                              "a profile name")
        one.add_argument("--all", action="store_true",
                         help="every running instance")
        if name == "close":
            one.add_argument("--force", action="store_true",
                             help="stop the game's processes without asking "
                                  "its window to close first")
    sc = sub.add_parser(
        "shortcut",
        help="create a desktop/Steam shortcut that launches Minecraft "
             "directly, without the launcher window",
    )
    sc.add_argument(
        "--profile",
        metavar="NAME",
        help="launch an isolated profile instead of the default installation",
    )
    from . import shortcuts
    shortcuts_parser = shortcuts.add_arguments(sub)
    up = sub.add_parser(
        "update", help="check for and install launcher updates and data "
                       "fixes")
    up.add_argument("--channel", choices=("stable", "prerelease"),
                    help="follow this release channel from now on")
    up.add_argument("--data-only", action="store_true",
                    help="refresh the signed data file only")
    up.add_argument("--yes", action="store_true",
                    help="install a launcher update without asking (from a "
                         "script: without a terminal, nothing is installed "
                         "otherwise)")
    np = sub.add_parser(
        "network",
        help="show every host the launcher contacts, and choose whether it "
             "checks for updates")
    np.add_argument("mode", nargs="?", choices=("auto", "ask", "off"),
                    help="auto: check at startup; ask: only on request; "
                         "off: never")

    ep = sub.add_parser(
        "engine",
        help="show or choose the game engine revision (Automatic follows "
             "the launcher)")
    ep.add_argument("action", nargs="?", choices=("list", "use"),
                    help="list: published engines; use: choose one")
    ep.add_argument("rev", nargs="?",
                    help="with use: a revision from the list, cachyos for "
                         "the community build GDK-Proton-CachyOS, or auto")

    rp = sub.add_parser(
        "report",
        help="report a problem: system information and logs, with personal "
             "data removed, filed as an issue once you confirm")
    rp.add_argument("--title", help="one line saying what goes wrong")
    rp.add_argument("--comment", help="what happened and what you expected")
    rp.add_argument("--comment-file", metavar="FILE",
                    help="read the comment from a file")
    rp.add_argument("--without", action="append", metavar="PART",
                    help="leave a part out, by the name the list shows "
                         "(settings, minecraft.log, …); repeatable")
    rp.add_argument("--preview", action="store_true",
                    help="print everything that would be sent, send nothing")
    rp.add_argument("--output", metavar="FILE",
                    help="save the full report to a file, send nothing")
    rp.add_argument("--browser", action="store_true",
                    help="open GitHub's issue form in your browser instead "
                         "of sending through the report relay")
    rp.add_argument("--yes", action="store_true",
                    help="send without asking for confirmation")

    sub.add_parser("changelog", help="display the launcher's release changelog history")

    brtx = sub.add_parser(
        "betterrtx", help="install or remove a BetterRTX shader preset")
    brtx.add_argument("action", choices=("list", "install", "restore", "status"))
    brtx.add_argument("target", nargs="?",
                      help="for install: a preset name from `list`, or a "
                           ".rtpack file")

    a = p.parse_args()
    # A game is started, by PLAY or a shortcut's menu entry: a failure is
    # also shown on screen, where there is no terminal to read it in.
    playing = a.cmd == "play" or (
        a.cmd == "shortcuts" and a.shortcuts_cmd == "run")
    try:
        # Before anything is read or written: as root, it would be root's.
        from .util import refuse_sudo
        refuse_sudo()
        # Migration must precede every write to the new XDG root.
        from .util import _ensure_xdg_storage
        _ensure_xdg_storage()
        if a.cmd and a.cmd != "gui":
            # A command was understood: the launcher an update installed
            # starts, so its predecessor is no longer needed (bol.rollback).
            from . import rollback
            rollback.confirm()
        # The shortcuts' menu and desktop files follow the launcher to
        # wherever it was started from (#392); one small read when it has
        # not moved.
        try:
            shortcuts.refresh()
        except Exception as exc:  # noqa: BLE001 - never stops a command
            warn(f"The shortcuts could not be updated: {exc}")
        if a.cmd in ("setup", "play") or playing:
            _before_network_command(a.cmd)
        if a.cmd == "setup":
            mc = _known_edition(a.mc) if a.mc else None
            if javaedition.is_java(mc) or \
                    (mc is None and javaedition.chosen(load_settings())):
                _setup_java(a)
            else:
                do_setup(mc_edition=mc, mc_version=a.version, force=a.force)
            ok(f"Done. Run:  {APP} play")
        elif a.cmd == "play" and javaedition.chosen(load_settings()):
            try:
                _play_java(a)
            except AlreadyRunning:
                return
        elif a.cmd == "play":
            # A game the player has Steam start hands Steam the link, and
            # nothing else: no build, no sign-in, no session (#467).
            from . import steamlaunch
            edition = selected_edition() or {}
            if steamlaunch.enabled(load_settings(), edition.get("id")):
                uri = steamlaunch.open_game(edition["id"])
                ok(f"Steam was asked to start {edition.get('name')} ({uri}). "
                   "Steam runs it from here: this launcher does not follow "
                   "it.")
                return
            with windowless.start():
                try:
                    _play(a)
                except AlreadyRunning:
                    # Its window is in front now, which is what was asked for.
                    return
        elif a.cmd == "shortcut":
            require_shortcuts_supported()
            profile = create_profile(a.profile) if a.profile else None
            entry = write_play_shortcut(
                profile_name=a.profile, profile_dir=profile)
            ok(f"Desktop shortcut: {entry}")
            print("Steam command: " + play_launch_command(profile))
            info("It starts Minecraft with no launcher window. Add it to "
                 "Steam with 'Add a Non-Steam Game' to play it from the "
                 "library, including Steam Deck Game Mode.")
            # A profile's own installation state lives under its BOL_HOME.
            for pending in ([] if profile else direct_launch_readiness()):
                warn(pending)
        elif a.cmd == "versions":
            edition_id = _versions_edition(a)
            if a.add:
                _add_build(a.add, edition_id)
            elif a.forget:
                _forget_build(a.forget.strip(), edition_id)
            elif a.remove:
                _remove_installed_build(a.remove, edition_id)
            elif a.installed:
                _list_installed_builds()
            else:
                # Whether any edition's list was read. A Store title's one
                # entry, "latest from the Microsoft Store", is there with
                # nothing read, offline too, and so is Java Edition's: they
                # do not count, or a computer with no network would still
                # exit 0.
                read_any = False
                for edition in list_editions(a.beta):
                    print(f"{edition['name']}  (--mc {edition['id']})")
                    # One source out of reach costs its own edition, not the
                    # others: Education comes from Windows Update, not Xodus.
                    try:
                        builds = list_versions(edition["id"],
                                               ignore_cache=a.refresh)
                    except Exception as exc:  # noqa: BLE001
                        # Why, as a sentence of its own: offline, which
                        # host and why. It was put in parentheses inside
                        # this one: "listed (Could not read the list of
                        # Minecraft builds (<urlopen error …>).)."
                        why = unreachable(exc) or str(exc) \
                            or type(exc).__name__
                        warn(f"{edition['name']}: the builds could not be "
                             f"listed. {why}")
                        continue
                    if edition.get("catalogue") not in ("store", "mojang"):
                        read_any = True
                    for build in builds:
                        notes = [_BUILD_SOURCES.get(build.get("source"))]
                        if build["installed"]:
                            notes.insert(0, "installed")
                        print(f"    {_build_label(build):<14}"
                              + ", ".join(n for n in notes if n))
                info("Builds are downloaded from Microsoft's own CDN with "
                     "your account, which must own Minecraft. Minecraft "
                     "Education comes from Windows Update and asks for a "
                     "school or work account when it starts. Java Edition "
                     "is Mojang's own launcher, with its own sign-in.")
                if not read_any:
                    # Each list's own line has said why; a script reading
                    # the exit code learns that nothing was listed.
                    sys.exit(1)
        elif a.cmd == "store-login":
            from . import xodus
            if xodus.signed_in():
                ok("A Microsoft account is already linked for the download.")
            else:
                xodus.login()
        elif a.cmd == "login":
            na = NativeAuth()
            if na.signed_in():
                ok("A Microsoft account is already linked.")
            else:
                na._flow(None, None)
                if not na.signed_in():
                    sys.exit(1)
        elif a.cmd == "doctor":
            system_healthy = doctor(a.acknowledge_gpu_crash)
            network_healthy = True
            if a.network or a.host:
                network_healthy = _run_network_diagnostics(a.host)
            sys.exit(0 if system_healthy and network_healthy else 1)
        elif a.cmd == "profiles":
            if a.profiles_cmd == "create":
                require_profile_shortcuts_supported()
                profile = create_profile(a.name)
                shortcut = write_profile_shortcut(
                    a.name,
                    profile_dir=profile,
                )
                ok(f"Profile: {profile}")
                ok(f"Desktop shortcut: {shortcut}")
                print("Steam command: " + profile_launch_command(profile))
            elif a.profiles_cmd == "list":
                profiles = list_profiles()
                if not profiles:
                    info("No isolated profiles.")
                for profile in profiles:
                    print(
                        f"  {profile['name']} ({profile['slug']}): "
                        f"{profile['path']}"
                    )
            else:
                pp.print_help()
        elif a.cmd == "instances":
            _cmd_instances(a, ins)
        elif a.cmd == "shortcuts":
            shortcuts.cli(a, shortcuts_parser)
        elif a.cmd == "update":
            _cmd_update(a)
        elif a.cmd == "network":
            _cmd_network(a)
        elif a.cmd == "engine":
            _cmd_engine(a)
        elif a.cmd == "report":
            _cmd_report(a)
        elif a.cmd == "import":
            cmd_import(a.files)
        elif a.cmd == "repair":
            reset_prefix()
        elif a.cmd == "inject":
            _cmd_inject(a.dlls, wait=a.wait, timeout=a.timeout)
        elif a.cmd == "betterrtx":
            from .betterrtx import cli as betterrtx_cli
            if a.action == "install" and not a.target:
                p.error("betterrtx install needs a preset name or a .rtpack")
            betterrtx_cli(a.action, a.target)
        elif a.cmd == "changelog":
            try:
                from .config import SELF_REPO
                from .util import gh_latest
                rel = gh_latest(SELF_REPO)
                if not rel:
                    print("No release found.")
                    return
                tag = rel.get("tag_name", "Unknown")
                date = (rel.get("published_at") or "").split("T")[0]
                body = rel.get("body") or ""
                print(f"Release {tag} ({date})")
                print("-" * (len(tag) + len(date) + 11))
                print(body.strip())
            except Exception as e:
                # A failure, not a changelog: it exited 0.
                die(f"Could not fetch the changelog: {unreachable(e) or e}")
        elif a.cmd == "gui":
            _open_gui()
        else:
            if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
                _open_gui()
            else:
                p.print_help()
    except BolError as exc:
        from .xodus import NotSignedIn
        if not getattr(exc, "reported", False):
            err(str(exc))
        if isinstance(exc, NotSignedIn):
            # The download's own account link, which the GUI offers with a
            # button. Name the command that does it rather than leaving the
            # terminal with a sign-in it cannot start.
            info(f"Sign in with:  {APP} store-login")
        if playing:
            info(f"Report it, logs included, with:  {APP} report")
            _report_launch_failure(str(exc))
        sys.exit(1)
    except OSError as exc:
        # A system error with no words of its own: said as what was being
        # done, never as a bare "[Errno 38] Function not implemented" or a
        # traceback (#502).
        message = failure_message(
            exc, "starting Minecraft" if playing
            else f"the '{a.cmd}' command" if a.cmd else None)
        err(message)
        if playing:
            info(f"Report it, logs included, with:  {APP} report")
            _report_launch_failure(message)
        sys.exit(1)
