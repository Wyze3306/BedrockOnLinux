"""bol.perfcheck — name the conditions behind "the game lags" before launch.

Every check here answers the same report, and none of them leaves a trace in
a Wine, Proton or vkd3d log, which is why they get blamed on the GPU:

* the host has no memory left, so the kernel pages the game out and every
  chunk the player walks into comes back through a major fault;
* the data directory is nearly full, so the shader cache cannot grow and
  vkd3d recompiles pipelines that should have been reused;
* Minecraft presents with vsync into a window, so a compositing desktop adds
  a frame of latency on top of the game's own and the pacing wobbles;
* the render distance is set past what the main thread can feed — by a wide
  margin the largest frame-time cost in Bedrock, since the chunk ring the
  main thread walks grows with the square of the distance.

Minecraft's own *Max Framerate* used to be on this list — it waits by polling
for window messages, which under Wine holds the main thread at a full CPU
core — until the launcher started holding that limit itself
(bol.launch._configure_frame_rate_limit), so nothing is left to report.

Detection is cheap and side-effect free, in the same spirit as bol.ntsync and
bol.dgc: two ``/proc/meminfo`` fields, one ``statvfs``, and Minecraft's own
options.txt parsed out of the prefix. No Wine process is started, no Vulkan
or GPU is touched and nothing is written, so this can run before every
launch.

Every threshold below is deliberately set past the values people actually
play at: an advisory that fires on a healthy machine is one users learn to
ignore, and then it is worth nothing on the machine that really is starved.
"""
# SPDX-License-Identifier: MIT

import ctypes
import math
import os
import re
import shutil
from pathlib import Path

MEMINFO = "/proc/meminfo"

# Minecraft settles near 2.5 GiB resident at an ordinary render distance, and
# the prefix and umu container want a few hundred MiB more. Below this the
# game still starts — it starts and then spends the session fighting the page
# cache, which is what the player feels.
LOW_MEMORY_MIB = 3072

# One game update is ~2.5 GiB, and the prefix, the world saves and the shader
# caches all grow on top of it. Under this, writes begin to fail at the least
# convenient moment.
LOW_DISK_MIB = 5120

# Bedrock stores the render distance in blocks; its slider moves in chunks.
CHUNK_BLOCKS = 16

# Past this the main thread is the frame limiter on any CPU. Set well above
# the 16-24 chunks most people play at so this only ever names extreme values.
EXTREME_RENDER_CHUNKS = 32

# Desktops that composite unconditionally in their shipped configuration.
# XFCE, MATE and LXQt are deliberately absent: there the compositor is a
# setting, so the honest answer for them is "cannot tell" rather than a guess.
_ALWAYS_COMPOSITED_DESKTOPS = (
    "cinnamon", "gnome", "kde", "plasma", "deepin", "pantheon", "cosmic",
    "unity",
)

# Minecraft has kept its settings in the Roaming path since the GDK build; the
# Local/Packages path is where a UWP-layout install of the same game puts it.
# The Users/* wildcard matters: the game keeps one settings file per signed-in
# account, plus a shared one for playing signed out. Preview keeps a Roaming
# folder of its own in the same prefix (see bol.saves.DATA_FOLDERS).
_ROAMING_FOLDERS = {
    "release": "Minecraft Bedrock",
    "preview": "Minecraft Bedrock Preview",
}
_ROAMING_OPTIONS = ("drive_c/users/*/AppData/Roaming/%s/Users/*/games/"
                    "com.mojang/minecraftpe/options.txt")
_UWP_OPTIONS = ("drive_c/users/*/AppData/Local/Packages/"
                "Microsoft.MinecraftUWP_8wekyb3d8bbwe/LocalState/games/"
                "com.mojang/minecraftpe/options.txt")


def _options_globs(edition=None):
    """The settings-file patterns of one edition, or of both when None."""
    if edition is None:
        return tuple(_ROAMING_OPTIONS % folder
                     for folder in _ROAMING_FOLDERS.values()) + (_UWP_OPTIONS,)
    folder = _ROAMING_FOLDERS.get(edition, _ROAMING_FOLDERS["release"])
    globs = (_ROAMING_OPTIONS % folder,)
    return globs + (_UWP_OPTIONS,) if edition != "preview" else globs


_OPTIONS_GLOBS = _options_globs()

_SILENCE = "Silence this notice with BOL_SKIP_PERF_CHECK=1."


def _meminfo_mib(field, meminfo_path=None):
    """One /proc/meminfo field in MiB, or None when it cannot be read."""
    path = Path(meminfo_path) if meminfo_path is not None else Path(MEMINFO)
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return None
    match = re.search(r"^%s:\s+(\d+)\s+kB\s*$" % re.escape(field),
                      text, re.MULTILINE)
    return int(match.group(1)) // 1024 if match else None


def available_memory_mib(meminfo_path=None):
    """What the kernel says a new workload can take without swapping.

    MemAvailable, not MemFree: reclaimable page cache is available to the
    game, and reading MemFree instead would fire on every healthy machine.
    """
    return _meminfo_mib("MemAvailable", meminfo_path)


def total_memory_mib(meminfo_path=None):
    """The machine's RAM as the kernel counts it, or None if unreadable."""
    return _meminfo_mib("MemTotal", meminfo_path)


def swap_used_mib(meminfo_path=None):
    """How much has already been pushed to swap, or None if unreadable."""
    total = _meminfo_mib("SwapTotal", meminfo_path)
    free = _meminfo_mib("SwapFree", meminfo_path)
    if total is None or free is None:
        return None
    return max(0, total - free)


def low_memory_problem(meminfo_path=None, threshold_mib=LOW_MEMORY_MIB):
    """Actionable message when the host cannot hold the game in memory."""
    available = available_memory_mib(meminfo_path)
    if available is None or available >= threshold_mib:
        return None
    swapped = swap_used_mib(meminfo_path)
    detail = ""
    if swapped:
        detail = (" %.1f GiB is already in swap, which is where the game's "
                  "own pages go next." % (swapped / 1024.0))
    return (
        "Only %d MiB of memory is available, and Minecraft settles around "
        "%d MiB once a world is loaded.%s The game will start and then stall "
        "every time the kernel has to fetch a paged-out chunk back from disk "
        "— the freezes and lag spikes that get blamed on the GPU. Close what "
        "you are not using before playing (browsers and Electron apps are "
        "usually the largest holders), or lower the render distance to "
        "shrink the game's own footprint. %s"
        % (available, threshold_mib, detail, _SILENCE))


def free_disk_problem(path, threshold_mib=LOW_DISK_MIB):
    """Actionable message when the data directory has no room left."""
    if not path:
        return None
    try:
        usage = shutil.disk_usage(str(path))
    except OSError:
        return None
    free_mib = usage.free // (1 << 20)
    if free_mib >= threshold_mib:
        return None
    used_percent = (100.0 * (usage.total - usage.free) / usage.total
                    if usage.total else 0.0)
    return (
        "Only %d MiB is free where the game lives (%s, %.0f%% full). The "
        "shader cache cannot grow there, so vkd3d recompiles pipelines every "
        "session instead of reusing them — that is stutter on first sight of "
        "each new effect, every time you play — and a world save or a game "
        "update can fail outright. Free a few GiB before playing. %s"
        % (free_mib, path, used_percent, _SILENCE))


def _unique(paths):
    """``paths`` without the second sight of a folder through Proton's
    users/<login> -> steamuser link, which every users/* glob crosses."""
    seen, unique = set(), []
    for path in paths:
        try:
            key = path.resolve()
        except OSError:
            key = path
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def find_options_files(prefix, edition=None):
    """Every Minecraft options.txt inside a prefix, in no particular order.

    A prefix holds one per account the player has signed in with, and code
    that guards the files rather than reading a setting has to see all of
    them: the game picks which one it uses at sign-in time, not at launch.
    Both editions' files unless ``edition`` names one.
    """
    if not prefix:
        return []
    root = Path(prefix)
    found = []
    for pattern in _options_globs(edition):
        try:
            found.extend(item for item in root.glob(pattern) if item.is_file())
        except OSError:
            continue
    return _unique(found)


def find_game_data_dirs(prefix):
    """Every com.mojang/minecraftpe folder inside a prefix.

    The same one-per-account rule as the settings files: everything the game
    keeps per profile — its settings, its server list — sits together in
    these folders, so anything writing one has to find them all.
    """
    if not prefix:
        return []
    root = Path(prefix)
    found = []
    for pattern in _OPTIONS_GLOBS:
        folder = pattern.rsplit("/", 1)[0]
        try:
            found.extend(item for item in root.glob(folder) if item.is_dir())
        except OSError:
            continue
    return _unique(found)


def _launched_edition():
    try:
        from .saves import launched_build
        return launched_build()[0]
    except Exception:
        return None


def game_data_folder(edition=None):
    """The Roaming folder name of ``edition``, by default the one PLAY starts."""
    edition = edition or _launched_edition() or "release"
    return _ROAMING_FOLDERS.get(edition, _ROAMING_FOLDERS["release"])


def find_options_file(prefix, edition=None):
    """The most recently written options.txt of the edition PLAY starts.

    Stable and Preview share the prefix but not their settings: reading the
    other edition's file capped Preview at the stable game's Max Framerate,
    and set aside the wrong file's limit. ``edition`` defaults to the one
    PLAY starts, and to the stable game when that is unknown. Returns None
    when the game has never written one, which is the normal state before
    the first launch and must stay silent.
    """
    edition = edition or _launched_edition() or "release"
    found = find_options_files(prefix, edition)
    if not found:
        return None
    try:
        return max(found, key=lambda item: item.stat().st_mtime)
    except OSError:
        return found[0]


def read_game_options(path):
    """Minecraft's options.txt as a mapping; empty when it cannot be read.

    The format is one ``key:value`` per line. Values holding a colon of their
    own keep it, since only the first separator delimits the key.
    """
    options = {}
    if not path:
        return options
    try:
        text = Path(path).read_text(errors="replace")
    except OSError:
        return options
    for line in text.splitlines():
        key, separator, value = line.partition(":")
        if separator and key.strip():
            options[key.strip()] = value.strip()
    return options


def _option_int(options, key):
    """One options.txt value as an int, or None when absent or malformed."""
    try:
        return int(str(options.get(key, "")).strip())
    except (TypeError, ValueError):
        return None


def render_distance_chunks(options):
    """The configured render distance in chunks, or None when unset."""
    blocks = _option_int(options, "gfx_viewdistance")
    if blocks is None or blocks <= 0:
        return None
    return blocks // CHUNK_BLOCKS


def render_distance_problem(options, threshold_chunks=EXTREME_RENDER_CHUNKS):
    """Actionable message when the render distance outruns the main thread."""
    chunks = render_distance_chunks(options)
    if chunks is None or chunks <= threshold_chunks:
        return None
    return (
        "Minecraft's render distance is set to %d chunks. Bedrock builds and "
        "streams that ring on its main thread, and the work grows with the "
        "square of the distance, so past roughly %d chunks the main thread "
        "becomes the frame limiter and the GPU idles no matter how fast it "
        "is. If the game feels slow, this is the first setting to lower — "
        "16 to 24 chunks costs little to look at and gives most of the frame "
        "rate back. %s" % (chunks, threshold_chunks, _SILENCE))


def vsync_is_on(options):
    """Whether Minecraft's own settings ask it to wait for the display."""
    return _option_int(options, "gfx_vsync") == 1


def frame_rate_is_unlimited(options):
    """Whether Minecraft's own settings leave the render loop unpaced.

    Two settings can bound it, and the game needs neither: ``gfx_vsync`` makes
    it wait for the display, and ``gfx_max_framerate`` is its own limit in
    frames per second, where 0 is the *Unlimited* end of the slider. With
    vsync off and the slider on Unlimited nothing stops Minecraft from drawing
    as fast as the machine physically can, and the main menu — a still image
    over a panorama, the cheapest frame the game ever draws — is where that
    goes furthest: measured at ~1800 FPS on an RTX 4060, for 60-70% of the
    card and the fan noise and heat that come with it (issue #150).

    Answers False unless ``gfx_max_framerate`` was positively read as 0. A
    settings file that predates the slider, or one Minecraft has never
    written, is "cannot tell" and must not be treated as unlimited.
    """
    limit = _option_int(options, "gfx_max_framerate")
    if limit is None or limit > 0:
        return False
    return _option_int(options, "gfx_vsync") != 1


def session_is_composited(environ=None):
    """Whether the desktop certainly composites; None when it cannot be told.

    Environment only, no X11 round-trip: a compositing manager owns the
    ``_NET_WM_CM_S0`` selection, which cannot be queried without an X
    connection, and guessing from a process list would be worse than saying
    nothing. Wayland always composites, and the desktops listed above ship a
    compositor that cannot be turned off; everything else answers None and
    stays silent.
    """
    source = os.environ if environ is None else environ
    session = (source.get("XDG_SESSION_TYPE") or "").strip().lower()
    if session == "wayland" or source.get("WAYLAND_DISPLAY"):
        return True
    desktop = (source.get("XDG_CURRENT_DESKTOP") or "").strip().lower()
    if any(name in desktop for name in _ALWAYS_COMPOSITED_DESKTOPS):
        return True
    return None


def windowed_vsync_problem(options, environ=None):
    """Actionable message when vsync and a window stack two frame queues.

    A fullscreen window is normally handed straight to the display, bypassing
    the compositor; a windowed one is not, so the game waits on its own vsync
    and then on the desktop's. Silent unless the desktop is known to
    composite, since on a bare window manager the pairing is harmless.
    """
    vsync = _option_int(options, "gfx_vsync")
    fullscreen = _option_int(options, "gfx_fullscreen")
    if vsync != 1 or fullscreen != 0:
        return None
    if not session_is_composited(environ):
        return None
    return (
        "Minecraft has vsync on while running in a window, and this desktop "
        "composites every window. The game waits for its own vsync and the "
        "desktop then holds the frame for its next refresh, which adds "
        "latency and makes the frame times uneven — it reads as lag even "
        "when the frame rate is fine. Play fullscreen, so the window goes "
        "straight to the display, or turn vsync off. %s" % _SILENCE)


# pressure-vessel always wants en_US.UTF-8 in the container, besides the
# player's own locale. When the host lacks one of them it generates every
# locale the game needs into a temporary directory, on every launch: measured
# 3 to 6 seconds more before the game window on a French desktop with only
# fr_FR.UTF-8 installed. Locales present on the host are used as they are,
# and since bol.slr_locales the launcher keeps the generated ones, so only a
# copy it could not build costs anything.
_CONTAINER_LOCALES = ("en_US.UTF-8",)
_LOCALE_VARIABLES = ("LC_ALL", "LC_CTYPE", "LANG")


def locale_available(name, _libc=[]):
    """Whether glibc can load locale ``name``; None when that is unknown.

    newlocale() builds a locale object without touching the process's own
    locale, so asking costs no subprocess and is safe beside other threads.
    """

    if not _libc:
        try:
            libc = ctypes.CDLL(None)
            libc.newlocale.restype = ctypes.c_void_p
            libc.newlocale.argtypes = [ctypes.c_int, ctypes.c_char_p,
                                       ctypes.c_void_p]
            libc.freelocale.argtypes = [ctypes.c_void_p]
        except (OSError, AttributeError):
            libc = None
        _libc.append(libc)
    libc = _libc[0]
    if libc is None:
        return None
    # LC_CTYPE is category 0 in glibc, so its mask is 1 << 0.
    handle = libc.newlocale(1, name.encode("utf-8", "replace"), None)
    if not handle:
        return False
    libc.freelocale(handle)
    return True


def container_locale_problem(environ=None, available=None,
                             flatpak_info=Path("/.flatpak-info"),
                             kept_state=None):
    """Advice when the Steam Linux Runtime will build locales at each launch.

    Not under Flatpak: there the locales come from the Flatpak runtime, which
    the player does not manage with the system's tools. Nor when the launcher
    keeps a copy of them (bol.slr_locales), or will build one at the next
    launch: only a copy it failed to build leaves the cost at every launch.
    ``kept_state`` stands in for slr_locales.state() in tests.
    """
    source = os.environ if environ is None else environ
    if source.get("PRESSURE_VESSEL_GENERATE_LOCALES") == "0":
        return None
    try:
        if flatpak_info.exists():
            return None
    except OSError:
        return None
    wanted = list(_CONTAINER_LOCALES)
    for variable in _LOCALE_VARIABLES:
        value = (source.get(variable) or "").strip()
        if value:
            wanted.append(value)
            break
    available = available or locale_available
    missing = []
    for name in wanted:
        if name.upper() in ("C", "POSIX") or name.upper().startswith("C."):
            continue
        found = available(name)
        if found is None:
            return None
        if not found and name not in missing:
            missing.append(name)
    if not missing:
        return None
    if kept_state is None:
        from . import slr_locales
        kept_state = slr_locales.state(source, available=available)
    if kept_state != "failed":
        return None
    names = " and ".join(missing)
    return (
        f"Every launch waits a few seconds longer than it needs to: this "
        f"system has no {names} locale, and the launcher could not keep the "
        f"copy the Steam Linux Runtime builds (see slr-locales.log), so it "
        f"builds it again each time the game starts. Add it once at system "
        f"level — on Debian, Ubuntu and Mint with 'sudo dpkg-reconfigure "
        f"locales', on Arch by enabling it in /etc/locale.gen and running "
        f"'sudo locale-gen', on Fedora with its glibc-langpack package. "
        f"{_SILENCE}")


# Renderer setting values that hand Direct3D to WineD3D (bol.launch).
WINED3D_RENDERERS = frozenset({"opengl", "wined3d", "legacy"})


def legacy_renderer_sources(settings):
    """What turns the Legacy renderer on: "custom", "setting", both, or ().

    The custom-environment field has the last word over the Renderer
    setting, as it does at launch, and is read the way Proton reads it: any
    value but empty or "0" turns WineD3D on, and "0" turns it off whatever
    the setting says. An inherited variable does not count, since the launch
    drops it.
    """
    from .util import custom_env_map
    settings = settings or {}
    custom = custom_env_map(settings.get("custom_env") or "")
    from_setting = (str(settings.get("renderer", "auto")).strip().lower()
                    in WINED3D_RENDERERS)
    if "PROTON_USE_WINED3D" in custom:
        if custom["PROTON_USE_WINED3D"] in ("", "0"):
            return ()
        return ("custom", "setting") if from_setting else ("custom",)
    return ("setting",) if from_setting else ()


def legacy_renderer_problem(settings):
    """Advice when the game draws through WineD3D instead of vkd3d-proton.

    The Legacy renderer exists for graphics cards without Vulkan 1.3, and is
    turned on in two places: the switch in Settings, and PROTON_USE_WINED3D
    in the custom environment, which is how answers to old issues phrase it,
    and gets copied from them onto cards that never needed it (#493).
    """
    sources = legacy_renderer_sources(settings)
    if not sources:
        return None
    if sources == ("custom",):
        where = ("PROTON_USE_WINED3D in the custom environment (Settings ▸ "
                 "Advanced) turns it on")
        remedy = "remove PROTON_USE_WINED3D from the custom environment"
    elif sources == ("setting",):
        where = ("its switch in Settings ▸ Advanced ▸ Graphics turns it "
                 "on")
        remedy = "turn that switch off"
    else:
        where = ("both its switch in Settings ▸ Advanced ▸ Graphics and "
                 "PROTON_USE_WINED3D in the custom environment turn it on")
        remedy = ("turn the switch off and remove PROTON_USE_WINED3D from the "
                  "custom environment")
    return (
        "Minecraft runs on the Legacy compatibility renderer: %s. Legacy "
        "draws through WineD3D and OpenGL instead of vkd3d-proton and "
        "Vulkan, as a last resort for graphics cards without Vulkan 1.3, and "
        "it is slower on any card that has it, without ray tracing. Unless "
        "this card lacks Vulkan 1.3, %s. %s" % (where, remedy, _SILENCE))


# Firmware power profiles that lower the processor's power limits, which
# power-profiles-daemon (the Power Saver mode of GNOME's and KDE's battery
# menus) and tuned switch.
_SLOW_PLATFORM_PROFILES = ("low-power", "quiet", "cool")

# The cpufreq drivers whose "powersave" governor still raises the clock
# under load. With any other driver the generic powersave governor holds
# every core at its lowest frequency.
_SELF_GOVERNING_DRIVERS = ("intel_pstate", "amd-pstate-epp")

# A clock held under this share of its top speed is held there on purpose.
_CAPPED_CLOCK_SHARE = 0.6


def _sys_text(path):
    try:
        return Path(path).read_text(errors="replace").strip()
    except OSError:
        return None


def _sys_int(path):
    try:
        return int(_sys_text(path) or "")
    except ValueError:
        return None


def on_battery(sys_root="/sys"):
    """Whether the system's battery is discharging; None without one.

    Batteries whose scope is "Device" belong to a mouse or a gamepad.
    """
    root = Path(sys_root)
    seen = False
    for supply in sorted(root.glob("class/power_supply/*")):
        if _sys_text(supply / "type") != "Battery":
            continue
        if (_sys_text(supply / "scope") or "").lower() == "device":
            continue
        seen = True
        if (_sys_text(supply / "status") or "").lower() == "discharging":
            return True
    return False if seen else None


def _graphics_cards(root):
    """Each DRM card's sysfs folder once, connectors left out."""
    seen, cards = set(), []
    for card in sorted(root.glob("class/drm/card*")):
        if "-" in card.name:
            continue
        try:
            key = card.resolve()
        except OSError:
            key = card
        if key not in seen:
            seen.add(key)
            cards.append(card)
    return cards


def power_saving_reasons(sys_root="/sys"):
    """What holds the processor or the graphics card to slow clocks.

    Read from sysfs only, the files power-profiles-daemon, TLP, tuned,
    auto-cpufreq and cpupower write: the firmware power profile, the
    processor's energy preference, a powersave governor that really pins
    the clock, turbo turned off, a ceiling well under the top clock, and an
    AMD or Intel graphics card held to its lowest clocks.
    """
    root = Path(sys_root)
    reasons = []
    profile = _sys_text(root / "firmware/acpi/platform_profile")
    if profile and profile.lower() in _SLOW_PLATFORM_PROFILES:
        reasons.append('the power profile is "%s"' % profile)
    policies = sorted(root.glob("devices/system/cpu/cpufreq/policy*"))
    preferences = {_sys_text(p / "energy_performance_preference")
                   for p in policies} - {None}
    if preferences == {"power"}:
        reasons.append('the processor\'s energy preference is "power"')
    governors = {(_sys_text(p / "scaling_governor"),
                  _sys_text(p / "scaling_driver")) for p in policies}
    if governors and all(governor == "powersave"
                         and driver not in _SELF_GOVERNING_DRIVERS
                         for governor, driver in governors):
        reasons.append('the "powersave" governor of the %s driver holds every '
                       'core at its lowest clock'
                       % (next(iter(governors))[1] or "cpufreq"))
    turbo_off = (_sys_text(root / "devices/system/cpu/intel_pstate/no_turbo")
                 == "1"
                 or _sys_text(root / "devices/system/cpu/cpufreq/boost") == "0")
    if turbo_off:
        reasons.append("the processor's turbo boost is turned off")
    else:
        shares = []
        for policy in policies:
            ceiling = _sys_int(policy / "scaling_max_freq")
            top = _sys_int(policy / "cpuinfo_max_freq")
            if ceiling and top:
                shares.append(ceiling / top)
        percent = _sys_int(root / "devices/system/cpu/intel_pstate/"
                                  "max_perf_pct")
        if percent:
            shares.append(percent / 100.0)
        if shares and max(shares) < _CAPPED_CLOCK_SHARE:
            reasons.append("the processor is held to %d%% of its top clock"
                           % round(100 * max(shares)))
    for card in _graphics_cards(root):
        level = _sys_text(card / "device/power_dpm_force_performance_level")
        if level == "low":
            reasons.append("the AMD graphics card is forced to its lowest "
                           "clocks")
            continue
        for ceiling_file, top_file in (
                ("gt_max_freq_mhz", "gt_RP0_freq_mhz"),
                ("device/tile0/gt0/freq0/max_freq",
                 "device/tile0/gt0/freq0/rp0_freq")):
            ceiling = _sys_int(card / ceiling_file)
            top = _sys_int(card / top_file)
            if ceiling and top and ceiling < _CAPPED_CLOCK_SHARE * top:
                reasons.append("the Intel graphics are held to %d of their "
                               "%d MHz" % (ceiling, top))
                break
    return reasons


def power_saving_problem(sys_root="/sys"):
    """Advice when the system saves power at the game's expense.

    On a laptop, a power-saving mode is the usual reason Linux draws far
    fewer frames than Windows did on the same machine (#493): the desktop's
    battery menu, TLP or tuned set it, often for the battery only, and
    nothing in the game or its logs says so.
    """
    reasons = power_saving_reasons(sys_root)
    if not reasons:
        return None
    battery = " (this laptop is on battery)" if on_battery(sys_root) else ""
    return (
        "This computer saves power at Minecraft's expense%s: %s. That lowers "
        "the clocks the game's main thread and the graphics card run at, "
        "which on a laptop can halve the frame rate. Switch the power mode "
        "to Balanced or Performance in the desktop's battery menu (or "
        "'powerprofilesctl set balanced'), or change the setting in the "
        "power tool that made it (TLP, tuned, auto-cpufreq). %s"
        % (battery, "; ".join(reasons), _SILENCE))


# A limit at or under this is the "stuck at 30 FPS" of #493.
LOW_FRAME_CAP_FPS = 30
# Displays driven under this rate hold a vsynced game to it.
LOW_REFRESH_HZ = 50

_FRAME_RATE_KEYS = ("BOL_FRAME_RATE", "VKD3D_FRAME_RATE")
# What separates MangoHud's options in MANGOHUD_CONFIG (see bol.mangohud).
_MANGOHUD_SEPARATORS = re.compile(r"[,:;]")


def _positive_rate(value):
    try:
        rate = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return rate if math.isfinite(rate) and rate > 0 else None


def _mangohud_fps_limit(environ, config_home=None):
    """The frame-rate limit MangoHud applies, or None.

    Only while MangoHud is on (MANGOHUD=1). MANGOHUD_CONFIG replaces the
    config file unless it starts with read_cfg; the first value of an
    ``fps_limit`` list is the one in force.
    """
    if str(environ.get("MANGOHUD", "")).strip() != "1":
        return None
    inline = str(environ.get("MANGOHUD_CONFIG", "") or "")
    texts = []
    if not inline.strip() or "read_cfg" in inline:
        path = environ.get("MANGOHUD_CONFIGFILE")
        if not path:
            home = config_home or environ.get("XDG_CONFIG_HOME") or (
                Path(environ.get("HOME") or Path.home()) / ".config")
            path = Path(home) / "MangoHud" / "MangoHud.conf"
        try:
            texts.append(Path(path).read_text(errors="replace"))
        except OSError:
            pass
    texts.append(_MANGOHUD_SEPARATORS.sub("\n", inline))
    limit = None
    for text in texts:
        for line in text.splitlines():
            key, _, value = line.split("#", 1)[0].partition("=")
            if key.strip() == "fps_limit":
                first = value.strip().split("+")[0]
                limit = _positive_rate(first)
    return limit


def low_frame_cap_problem(options, settings=None, environ=None,
                          refresh_probe=None, config_home=None):
    """Advice when something holds the game at 30 FPS or less.

    A "30 FPS whatever I lower" report (#493) is most often a limit someone
    set and forgot: BOL_FRAME_RATE or VKD3D_FRAME_RATE copied from an issue,
    the game's own Max Framerate slider, MangoHud's fps_limit, or vsync on a
    display driven at 30 Hz (a television over an old HDMI link). The
    display's rate is only asked for when vsync, or the launcher's cap at
    the display's rate, would hold the game to it.
    """
    from .util import custom_env_map
    settings = settings or {}
    source = os.environ if environ is None else environ
    custom = custom_env_map(settings.get("custom_env") or "")
    merged = dict(source)
    merged.update(custom)
    caps = []
    for key in _FRAME_RATE_KEYS:
        rate = _positive_rate(merged.get(key))
        if rate is not None and rate <= LOW_FRAME_CAP_FPS:
            where = ("the custom environment (Settings ▸ Advanced)"
                     if key in custom else "the launcher's environment")
            caps.append("%s=%s in %s" % (key, str(merged[key]).strip(),
                                         where))
    own = _option_int(options, "gfx_max_framerate")
    if own and 0 < own <= LOW_FRAME_CAP_FPS:
        caps.append("Minecraft's Max Framerate of %d FPS in its Video "
                    "settings" % own)
    mango = _mangohud_fps_limit(merged, config_home)
    if mango is not None and mango <= LOW_FRAME_CAP_FPS:
        caps.append("MangoHud's fps_limit of %g FPS" % mango)
    # The launcher's own cap at the display's rate, as
    # bol.launch._configure_frame_rate_limit decides it: not when a rate was
    # asked for by hand, nor on Legacy, which has no vkd3d-proton to hold it.
    capped_by_launcher = (frame_rate_is_unlimited(options)
                          and settings.get("limit_frame_rate", True)
                          and not any(str(merged.get(key, "")).strip()
                                      for key in _FRAME_RATE_KEYS)
                          and not legacy_renderer_sources(settings))
    if not caps and refresh_probe is not None and (
            vsync_is_on(options) or capped_by_launcher):
        try:
            refresh = refresh_probe()
        except Exception:
            refresh = None
        if refresh and 0 < refresh < LOW_REFRESH_HZ:
            how = ("vsync holds it to" if vsync_is_on(options)
                   else "the launcher caps it at")
            return (
                "Minecraft cannot draw more than %.0f frames per second "
                "here: %s the rate of the fastest display, driven at %.0f "
                "Hz. Set the display to 60 Hz or more in the desktop's "
                "display settings; an old HDMI cable or adapter can hold a "
                "4K screen to 30 Hz. %s" % (refresh, how, refresh, _SILENCE))
    if not caps:
        return None
    return ("Minecraft is held at %d FPS or less by %s. Remove that limit if "
            "it was not meant to stay: lowering the graphics settings cannot "
            "raise the frame rate past it. %s"
            % (LOW_FRAME_CAP_FPS, "; ".join(caps), _SILENCE))


def _safely(check, *args, **kwargs):
    """A check's advice, or None when the check itself fails."""
    try:
        return check(*args, **kwargs)
    except Exception:
        return None


def performance_problems(prefix=None, data_dir=None, environ=None,
                         meminfo_path=None, settings=None,
                         refresh_probe=None, sys_root="/sys", gpus=None,
                         logs_dir=None, launching=False):
    """Every frame-rate condition found, worst cost first.

    Returns a list of ready-to-print messages, empty when nothing is wrong or
    nothing could be determined, so a caller can treat any entry as worth
    telling the user about.

    With the launcher's ``settings``, it also names what the launcher sets
    up for the game and can read back without starting it (#493): the
    card the last session drew on, a frame-rate cap of 30 or less, the
    Legacy renderer, a power-saving mode. ``launching`` leaves out what a
    change of Settings since the last session would make stale.
    """
    options = read_game_options(find_options_file(prefix))
    candidates = [low_memory_problem(meminfo_path)]
    if settings is not None:
        from .gpus import last_render_problem
        candidates += [
            _safely(last_render_problem, settings, logs_dir=logs_dir,
                    gpus=gpus, include_choice=not launching),
            _safely(low_frame_cap_problem, options, settings, environ,
                    refresh_probe),
            _safely(legacy_renderer_problem, settings),
            _safely(power_saving_problem, sys_root),
        ]
    candidates += [
        render_distance_problem(options),
        free_disk_problem(data_dir),
        windowed_vsync_problem(options, environ),
        container_locale_problem(environ),
    ]
    return [problem for problem in candidates if problem]


def problems_summary(problems):
    """Doctor's short status word for a list of notices."""
    if not problems:
        return "OK (nothing found)"
    return "%d notice%s" % (len(problems), "" if len(problems) == 1 else "s")


def performance_summary(prefix=None, data_dir=None, environ=None,
                        meminfo_path=None, **checks):
    """One short status word for Doctor's aligned report."""
    return problems_summary(performance_problems(
        prefix, data_dir, environ, meminfo_path, **checks))
