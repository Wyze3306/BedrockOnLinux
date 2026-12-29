"""bol.launch — launching Minecraft through Proton/umu."""
# SPDX-License-Identifier: MIT

import concurrent.futures
import math
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

from . import (
    cachyos,
    container,
    crashdump,
    discord,
    engine_arch,
    fullscreen_fix,
    gameevents,
    instances,
    mangohud,
    mods,
    msal_flights,
    packcache,
    radvguard,
    saves,
    sessionkeeper,
    slr_locales,
    storebroker,
    supervision,
    uwp,
    virtual_desktop,
    vklayers,
    xboxstatus,
    xodus,
)
from . import (
    prefix as prefix_mod,
)
from . import (
    presence as xbl_presence,
)
from .auth import (
    account_epoch_is_current,
    download_account_differs,
    msa_app_id,
    msa_refresh,
    msa_save_for_account_epoch,
    msa_session_snapshot,
    msa_signed_in,
    msa_signed_out_by_update,
    wine_apply_winegdk_prereqs,
    wine_reg_remove_refresh_token,
    wine_reg_set_refresh_token,
    xbl_preauth,
    xbl_preauth_diagnostic,
    xbl_preauth_error_message,
    xbl_sign_in_enabled,
)
from .branding import apply_branding
from .config import CONTENT, DATA, HOME, LOGS, VERSION, WINEGDK_BUILD_REV
from .deps import ensure_login_deps
from .dgc import dgc_warning_message, intel_dgpus_on_legacy_driver
from .fixups import (
    _install_cryptbase_in_prefix,
    bump_stack_reserve,
    hide_signin_button,
)
from .gameinput import builtin_gameinput_override, install_gameinput
from .games import (
    build_version,
    edition_title,
    game_executable,
    is_bedrock,
    is_unreal_game,
    mc_version_str,
    selected_edition,
    unreal_game,
    uses_gameinput,
    uses_xbox_live,
)
from .gamesetup import (
    ENGINE_LINE,
    EXIT_STATUS_LINE,
    GAME_LOG_TAG,
    LICENCE_REFUSED,
    LICENCE_SERVICE_REFUSED,
    LICENCE_UNREACHABLE,
    STORE_SESSION_REFUSED,
    UWP_ENGINE_LINE,
    XBOX_LINE,
    boot_prefix_or_x86,
    diagnose,
    licence_blocked_message,
    no_gpu_for_dxvk,
    store_session_signed_out,
)
from .gpu_safety import (
    acknowledge_gpu_crash_command,
    arm_gpu_launch,
    disarm_gpu_launch,
    in_gamescope_session,
    mark_gpu_wrapper_returned,
    record_gpu_stop_request,
    require_safe_graphics_session,
    retire_idle_current_boot_marker,
)
from .gpus import (
    apply_gpu_choice,
    drop_missing_driver_files,
    dxvk_refusal,
    hybrid_gpu_problem,
    missing_driver_files_problem,
)
from .hidraw import keep_non_controllers_off_hidraw, playstation_pads_through_sdl
from .inject import start_auto_inject
from .leftovers import LeftoverReaper
from .locatepointer import ctrl_key_problem
from .log import BolError, die, fixable, info, ok, warn
from .middlebutton import middle_button_problem
from .ntsync import inproc_sync_problem
from .perfcheck import (
    WINED3D_RENDERERS,
    find_options_file,
    frame_rate_is_unlimited,
    legacy_renderer_sources,
    performance_problems,
    read_game_options,
    vsync_is_on,
)
from .playguard import play_problem
from .prefix import (
    active_prefix,
    boot_failure_message,
    boot_prefix,
    ensure_umu,
    game_frame_limit,
    launch_lock,
    managed_engine,
    patch_options,
    prefix_processes,
    proton_umu_cmd,
    restore_game_frame_limits,
    restore_truncated_game_options,
    seed_default_servers,
    snapshot_game_options,
    wait_for_game,
)
from .profiles import current_profile_info
from .proton import custom_proton, patch_proton, proton_path
from .swapguard import guard_game_command
from .util import (
    LAUNCHER_OWNED_ENV,
    LAUNCHER_OWNED_ENV_ALTERNATIVE,
    _screen_refresh_hz,
    _screen_wh,
    apply_custom_env,
    custom_env_map,
    env_flag,
    launcher_owned_overrides,
    load_settings,
    steam_app_id,
)
from .vkd3d import prepare_universal_vkd3d
from .waylanddrv import engine_wayland_driver_problem
from .wine_registry import reg_delete, reg_sz, update_prefix_registry
from .winegdk import ensure_winegdk, use_engine_on_disk
from .x11 import tag_steam_game_windows

# Completes both "Minecraft starts in …" sentences below. Keep the wording in
# one place: it is the answer to "why can I not play without signing in?".
_OFFLINE_MODE_NOTICE = (
    "offline mode — single-player worlds and LAN play work, while Realms, "
    "servers, the Marketplace, the skin packs the account owns and Xbox "
    "friends stay unavailable until Xbox Live sign-in succeeds."
)
# The same offline mode, chosen in Settings ▸ Accounts with the account kept
# for the download (#531). Minecraft then plays its signed-out profile, which
# has none of the account's worlds: said here, so that is not a surprise.
_XBOX_LIVE_OFF_NOTICE = (
    "Xbox Live sign-in is turned off in Settings ▸ Accounts, so Minecraft "
    "starts signed out: single-player worlds and LAN play work, on the "
    "signed-out profile, while your account's worlds, Realms, servers, the "
    "Marketplace and Xbox friends wait until it is turned back on."
)

# How Minecraft shows a launch whose Xbox Live session was not prepared. Its
# error table (Minecraft.Windows.exe 1.26.65.1) names 0x80004005, E_FAIL,
# "Drowned", and E_FAIL is what the engine's XUserAddAsync answers when the
# launcher gave it no session to sign in with, or when Microsoft refused one
# of the requests the engine made itself (#307, #375). A code the table does
# not list reads "Llama (0x...)". So "Drowned" never says why; the launcher's
# pre-auth knows, and this is how its answer is tied to what the player saw.
GAME_SIGNIN_ERROR = '"Failed to login" with Error Code: Drowned'

XBOX_SIGNIN_FAILED_NOTICE = (
    "Minecraft could not sign in to Xbox Live this time, which it shows as "
    + GAME_SIGNIN_ERROR + ". {detail}"
)

# Appended when that session also opened the signed-out profile: the cause is
# known, so saves.SIGNED_OUT_NOTICE's advice about the game version is not.
XBOX_SIGNIN_WORLDS_KEPT = (
    " Your worlds, settings and servers are still in your account's folder: "
    "the game shows them again as soon as it signs in."
)

_XBOX_SIGNIN_GENERIC = (
    "Check the Microsoft account/network connection and try again."
)

# The window shows each post-game notice under a title; the signed-out one has
# always been "Your worlds are safe", which an Xbox Live refusal is not about.
SIGNED_OUT_NOTICE_TITLE = "Your worlds are safe"
XBOX_SIGNIN_NOTICE_TITLE = "Xbox Live sign-in failed"
GPU_LOSS_NOTICE_TITLE = "The graphics card was lost"
_XBOX_SIGNIN_NOTICE_LEAD = XBOX_SIGNIN_FAILED_NOTICE.split("{", 1)[0]


def session_notice_title(message):
    """The title over a notice _launch_once handed back after the game."""
    if message.startswith(_XBOX_SIGNIN_NOTICE_LEAD):
        return XBOX_SIGNIN_NOTICE_TITLE
    if message.startswith(radvguard.NOTICE_LEAD):
        return GPU_LOSS_NOTICE_TITLE
    # A UWP build that crashed as it started (#441) is no signed-out session.
    if uwp.START_CRASH_MARK in message:
        return uwp.START_CRASH_TITLE
    return SIGNED_OUT_NOTICE_TITLE


class XboxSigninFailure:
    """Why a linked account's Xbox Live session was not prepared.

    Read from the pre-auth's sanitized diagnostic, so nothing in it can be a
    credential: a stage name, an HTTP status, an Xbox error code and the
    advice that goes with them.
    """

    def __init__(self, diagnostic=None, detail=None):
        diagnostic = diagnostic or {}
        self.stage = diagnostic.get("stage")
        self.http_status = diagnostic.get("http_status")
        self.category = diagnostic.get("category")
        self.detail = detail or _XBOX_SIGNIN_GENERIC

    @classmethod
    def current(cls):
        """The failure the last xbl_preauth() recorded."""
        return cls(xbl_preauth_diagnostic(), xbl_preauth_error_message())

    def where(self):
        """`` (stage: sisu-profile, HTTP 401)``, or nothing."""
        facts = []
        if self.stage:
            facts.append(f"stage: {self.stage}")
        if self.http_status:
            facts.append(f"HTTP {self.http_status}")
        return f" ({', '.join(facts)})" if facts else ""

    def notice(self, signed_out=False):
        """What the window says once the game has closed."""
        return (XBOX_SIGNIN_FAILED_NOTICE.format(detail=self.detail)
                + (XBOX_SIGNIN_WORLDS_KEPT if signed_out else ""))

    def worth_a_notice(self, signed_out=False):
        """Whether the player is told after the game, not only in the log.

        Not being able to reach Xbox Live is what playing offline looks like,
        and a dialog after every offline session would say what the player
        already knows -- unless the session also hid their worlds.
        """
        return signed_out or self.category not in ("network", "busy")


def _game_log_preamble(xbox_signin=None, engine=None, legacy=None):
    """The launcher's lines at the top of minecraft.log.

    A player attaches minecraft.log, which holds only the game's own output:
    #375 came with a log that said nothing about the sign-in its screenshot
    was about. These lines say which launcher started the game and what
    became of the Xbox Live session it prepared, so "Drowned" in a report
    comes with its cause. ``legacy`` is why the launcher took the Legacy
    renderer by itself: the log that showed it is the launch before's.
    """
    lines = [f"BedrockOnLinux {VERSION}"]
    if engine:
        lines.append(engine)
    if legacy:
        lines.append(f"Renderer: Legacy, because {legacy}.")
    if xbox_signin:
        lines.append(f"{XBOX_LINE} {xbox_signin}")
    return "".join(f"{GAME_LOG_TAG} {line}\n" for line in lines)


def _record_exit_status(rc, seconds):
    """End minecraft.log with the status the game's session ended on.

    That status is the game's own since start.exe waits for it (#486), and
    it is what tells diagnose() whether an exception line in the log is the
    game's or another Wine process's. A report attaches the log, so it
    carries the status and the session's length with it.
    """
    try:
        with open(LOGS / "minecraft.log", "a") as stream:
            stream.write(f"{GAME_LOG_TAG} {EXIT_STATUS_LINE} {rc}, after "
                         f"{max(0, round(seconds))} s\n")
    except OSError:
        pass


def _prepared_session_line():
    """minecraft.log's Xbox Live line for a session the launcher prepared.

    The game plays as the Xbox Live account and takes its licence from the
    download's. A player who linked the account that owns Minecraft for the
    download alone played as the other one, without its Realms or friends,
    and nothing in the log said the two differed (#463).
    """
    line = "session prepared for the linked Microsoft account."
    if download_account_differs():
        line += (" The game's licence comes from another Microsoft account, "
                 "linked for the download only.")
    return line


def _engine_line(eng):
    """The preamble's line naming the engine a GDK build runs on, or None.

    A player who switches engines after a launch that failed reports from
    the one that worked: the line tells the two game logs apart (#447).
    """
    if eng is None or not getattr(eng, "build_rev", ""):
        return None
    if getattr(eng, "community", False):
        how = ", a community build chosen in Settings"
    elif getattr(eng, "reviewed", True):
        how = ""
    else:
        how = ", chosen in Settings"
    return f"{ENGINE_LINE} {eng.build_rev}{how}"


def _community_engine_in_use():
    """Whether this launch runs on GDK-Proton-CachyOS (bol.cachyos)."""
    eng = managed_engine(proton_path())
    return bool(getattr(eng, "community", False))


def _open_game_log():
    """minecraft.log for this launch, the last launch's kept beside it.

    Each launch used to start the file again, so the log of a launch that
    failed was gone by the time a player reported from the next one, often
    on another engine or build (#447). It is minecraft.log.prev now, which
    a report can attach.
    """
    log = LOGS / "minecraft.log"
    try:
        if log.is_file():
            os.replace(log, LOGS / "minecraft.log.prev")
    except OSError:
        pass
    # crash.txt describes the session minecraft.log is the log of.
    crashdump.rotate(LOGS)
    return open(log, "w")


# Minecraft Education's sign-in is the game's own (#351): a Microsoft 365
# school or work account, in a window the game opens, never the Xbox Live
# account the launcher links.
EDUCATION_SIGNIN_NOTICE = (
    "Minecraft Education signs in with your school or work account in a "
    "window of its own once it starts; the Xbox account linked here is not "
    "used for it."
)

# Asks Minecraft to open Bedrock Editor instead of the game (#286): the
# protocol activation a Windows shortcut to "minecraft:?Editor=true" makes,
# handed to the executable as its argument.
EDITOR_URI = "minecraft://creator/?Editor=true"

_SONY_STEAM_INPUT_HIDRAW_IDS = ",".join((
    "0x054C/0x05C4",  # DualShock 4
    "0x054C/0x09CC",  # DualShock 4 v2
    "0x054C/0x0BA0",  # DualShock 4 wireless adapter
    "0x054C/0x0CE6",  # DualSense
    "0x054C/0x0DF2",  # DualSense Edge
))


def _prepare_graphics_engine():
    """Activate the universal DGC pair without opening Vulkan in the launcher."""
    if custom_proton():
        return None
    engine = proton_path()
    # The engine the prefix is wired to, x86-64 or ARM64EC: each has its own
    # revision and its own vkd3d slots (bol.engine_arch).
    eng = managed_engine(engine)
    if eng is not None and eng.community:
        # Its own vkd3d-proton and DXVK, which its proton script installs:
        # it has neither this project's vkd3d slots nor a manifest of them.
        parts = ", ".join(f"{name} {version}" for name, version
                          in sorted(cachyos.components(engine).items()))
        info(f"Graphics command path: {cachyos.NAME}'s own"
             + (f" ({parts})." if parts else "."))
        return None
    try:
        if eng is not None and eng.arch == engine_arch.ARM64EC:
            variant, changed = prepare_universal_vkd3d(
                engine, eng.build_rev, arch=eng.manifest_arch)
        elif eng is not None and not eng.reviewed:
            # A revision chosen in Settings: its own manifest, not the pins
            # of this launcher's revision (bol.engine_arch).
            variant, changed = prepare_universal_vkd3d(
                engine, eng.build_rev, enforce_pins=False, reviewed=False)
        else:
            variant, changed = prepare_universal_vkd3d(
                engine, WINEGDK_BUILD_REV)
    except BolError as exc:
        die(str(exc))
    info(f"Graphics command path: {variant}"
         + (" (activated)." if changed else " (already active)."))
    return variant


def _vkd3d_config_options(env):
    """The vkd3d options currently declared, in their declared order."""
    return [item.strip() for item in
            env.get("VKD3D_CONFIG", "").replace(";", ",").split(",")
            if item.strip()]


def _require_vkd3d_config(env, option):
    """Add one vkd3d option without discarding user-provided options."""
    options = _vkd3d_config_options(env)
    if option not in options:
        options.append(option)
    env["VKD3D_CONFIG"] = ",".join(options)


def _forbid_vkd3d_config(env, option):
    """Drop one vkd3d option without discarding user-provided options."""
    options = [item for item in _vkd3d_config_options(env) if item != option]
    if options:
        env["VKD3D_CONFIG"] = ",".join(options)
    else:
        env.pop("VKD3D_CONFIG", None)


def _configure_ray_tracing(env, settings):
    """Hand DXR to Minecraft, or hide it, per the Settings switch.

    vkd3d-proton reports the ray tracing tier by itself once the driver
    exposes the Vulkan ray tracing extensions, so "on" is not something to
    declare: it is making sure nothing declares the opposite, an inherited
    ``VKD3D_CONFIG=nodxr`` in particular. Only "off" needs a positive
    statement, which is why the vkd3d option exists in that direction alone.

    Turning it off hides Minecraft's *Ray Traced* graphics mode. It leaves
    *Vibrant Visuals* alone: that pipeline is deferred rendering, not ray
    tracing, and runs on GPUs that have no DXR at all.
    """
    if settings.get("ray_tracing", True):
        _forbid_vkd3d_config(env, "nodxr")
        return
    _require_vkd3d_config(env, "nodxr")
    info("Ray tracing is off in Settings — Minecraft's Ray Traced graphics "
         "mode stays unavailable this launch.")


# Renderer setting values that hand Direct3D to WineD3D.
_WINED3D_RENDERERS = WINED3D_RENDERERS


def _renders_through_wined3d(settings, env=None):
    """Whether this launch hands Direct3D, D3D12 included, to WineD3D.

    Proton then leaves vkd3d-proton out of the prefix altogether. The
    custom-environment field has the last word over the Renderer setting, as
    it does at launch, and is read the way Proton reads it: any value but
    empty or "0" turns it on. An inherited variable does not count, since
    _configure_runtime_compat drops it; what that function put in ``env``,
    the launch's environment, does: it is where a launch on Automatic is
    moved to Legacy on its own (_automatic_legacy). The pre-launch notice
    reads the same answer from the settings
    (bol.perfcheck.legacy_renderer_sources).
    """
    if legacy_renderer_sources(settings):
        return True
    custom = custom_env_map((settings or {}).get("custom_env") or "")
    if "PROTON_USE_WINED3D" in custom:
        # Its "0" has the last word, over the launch's own choice too.
        return False
    return env is not None and env.get("PROTON_USE_WINED3D") == "1"


def _automatic_legacy(settings, refusal=None):
    """Why this launch takes the Legacy renderer unasked, or None.

    Only with the Renderer setting on Automatic and no PROTON_USE_WINED3D in
    the custom-environment field, which stays the way to insist on either
    renderer, and only where the default renderer cannot start: its DXVK can
    use none of the cards the game sees, and Minecraft would close before
    drawing anything (bol.gpus.dxvk_refusal, #444 #449 #462). ``refusal`` is
    that check, for tests.
    """
    settings = settings or {}
    if "PROTON_USE_WINED3D" in custom_env_map(settings.get("custom_env")
                                              or ""):
        return None
    if str(settings.get("renderer", "auto")).strip().lower() not in ("",
                                                                     "auto"):
        return None
    try:
        return (refusal or dxvk_refusal)(settings)
    except Exception:
        # Reading sysfs or the Mesa version is never a reason not to start.
        return None


class NoGpuForDxvk(BolError):
    """DXVK had no GPU to give the game, which closed before drawing
    anything (#526). Its text says why, as the clause of a sentence.

    ``rc`` is what the launch returns if the game does not start again, and
    ``kills`` is bol.prefix's count of KILLs when that launch began.
    """

    def __init__(self, reason, rc=None, kills=0):
        super().__init__(reason)
        self.rc = rc
        self.kills = kills

    def overtaken(self):
        """Whether the game was stopped since, by KILL or by the system."""
        return (prefix_mod.kill_requests != self.kills
                or supervision.stop_requested_for() is not None)


# What a launch returns when its processes were stopped, whoever did it,
# rather than when the game ended by itself: SIGTERM or SIGKILL, as Popen, a
# shell and umu-run (-15 through a byte) report them.
_STOPPED_STATUSES = frozenset((-15, -9, 143, 137, 241, 247))


def _dxvk_had_no_gpu(settings, env, rc):
    """Why the launch that just ended needs the Legacy renderer, or None.

    _automatic_legacy decides before the game starts, from the cards and
    drivers it knows DXVK refuses. This reads what it cannot foresee, in the
    logs of the launch: a driver the Steam Linux Runtime left out because a
    system update took a library away from it (#526), or any other reason
    DXVK ended up without a GPU.
    """
    if rc in _STOPPED_STATUSES or _renders_through_wined3d(settings, env):
        return None
    text = []
    for name in ("minecraft.log", "proton.log"):
        try:
            with (LOGS / name).open(encoding="utf-8",
                                    errors="replace") as stream:
                # DXVK starts in the first seconds of a launch.
                text.append(stream.read(1 << 22))
        except OSError:
            continue
    reason = no_gpu_for_dxvk("\n".join(text))
    # The Renderer setting and the custom environment keep the last word.
    return reason and _automatic_legacy(settings, lambda _settings: reason)


def _warn_injection_on_wined3d(settings, env=None):
    """Say once per launch that injected clients draw nothing on WineD3D.

    Flarial and the clients like it draw their menu and HUD by hooking the
    game's Direct3D 12 swap chain. The Legacy compatibility renderer runs the
    game on Direct3D 11 through WineD3D, so they inject and load, and nothing
    of theirs appears (#291).
    """
    settings = settings or {}
    if not settings.get("injector_auto_enable", False):
        return False
    if not _renders_through_wined3d(settings, env):
        return False
    # Name what turned Legacy on. With only PROTON_USE_WINED3D in the
    # custom-environment field there is no Legacy in Settings to turn off,
    # and "turn Legacy off" sent the player looking for one (#465).
    from_custom = "PROTON_USE_WINED3D" in custom_env_map(
        settings.get("custom_env") or "")
    from_setting = (str(settings.get("renderer", "auto")).strip().lower()
                    in _WINED3D_RENDERERS)
    if from_custom and not from_setting:
        remedy = ("PROTON_USE_WINED3D in the custom environment (Settings ▸ "
                  "Advanced) is what turns Legacy on here, not the Renderer "
                  "setting: remove it if this GPU has Vulkan 1.3.")
    elif not from_custom and not from_setting:
        # Moved there by the launcher, which said why at the start.
        remedy = ("The launcher chose Legacy itself, because DXVK has no "
                  "graphics card it can use.")
    elif from_custom:
        remedy = ("Turn Legacy off in Settings and remove PROTON_USE_WINED3D "
                  "from the custom environment (Settings ▸ Advanced) if this "
                  "GPU has Vulkan 1.3.")
    else:
        remedy = "Turn Legacy off in Settings if this GPU has Vulkan 1.3."
    warn("Automatic DLL injection is on with the Legacy compatibility "
         "renderer. Clients such as Flarial draw their menu and HUD through "
         "Direct3D 12, which Legacy does not use, so they load without "
         "showing anything. " + remedy)
    return True


def _requested_frame_rate(environ=None):
    """What ``BOL_FRAME_RATE`` asks for: a rate, 0 for uncapped, or None.

    None means "not set", which leaves the automatic behaviour below in
    charge. Anything unparsable is treated the same way rather than failing a
    launch over a typo in an environment variable.
    """
    raw = str((os.environ if environ is None else environ)
              .get("BOL_FRAME_RATE", "")).strip().lower()
    if not raw:
        return None
    if raw in ("0", "off", "no", "false", "none", "unlimited"):
        return 0.0
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if math.isinf(value) and value > 0:
        # "inf" reads as a number to Python and means no cap.
        return 0.0
    if not math.isfinite(value):
        warn("BOL_FRAME_RATE=%s is not a number of frames per second — "
             "ignored." % raw)
        return None
    return value if value > 0 else 0.0


def _vsync_holds_limit(limit, options, refresh_probe=None):
    """The refresh rate that already holds Minecraft to ``limit``, or None.

    With vsync on, the game presents no faster than the display refreshes, so
    a limit at or above the fastest display's refresh rate is one vsync keeps
    by itself. Half a frame per second of slack lets 60 stand for a display
    driven at 59.94 or 60.05 Hz. A display that cannot be measured answers
    None, and the launcher then holds the limit itself as before.
    """
    if not vsync_is_on(options):
        return None
    probe = _screen_refresh_hz if refresh_probe is None else refresh_probe
    try:
        refresh = probe()
    except Exception:
        return None
    if not refresh or refresh <= 0 or refresh > limit + 0.5:
        return None
    return refresh


# How far under the display's refresh rate the launcher paces a game that
# vsync would otherwise pace (see _configure_frame_rate_limit). The cap has to
# stay under the rate the display really runs at, and the one RandR reports
# can be a little off: 59.95 Hz for gamescope's 60.00 Hz output, 60 for a
# 59.94 Hz panel. Each refresh the game misses shows its last frame twice:
# once every 8 s at 60 Hz, every 3.5 s at 144 Hz.
_PACE_UNDER_REFRESH = 0.002


def _rate_under_refresh(refresh):
    """The frame rate, to the hundredth, that keeps just under ``refresh``."""
    # Rounded to a millionth first: 75 * 0.998 * 100 is 7484.999... in
    # binary floating point, and 74.85 is the rate meant.
    return math.floor(round(refresh * (1.0 - _PACE_UNDER_REFRESH) * 100.0, 6)
                      ) / 100.0


# What a game with no limit of its own is held to, at the least (#150).
_UNLIMITED_FPS = 240


def _rate_of_unlimited(refresh):
    """The first whole multiple of the display's rate from _UNLIMITED_FPS up.

    A multiple, so that every refresh shows a frame of about the same age.
    """
    refresh = math.ceil(refresh)
    return refresh * max(1, math.ceil(_UNLIMITED_FPS / refresh))


def _configure_frame_rate_limit(env, settings=None, prefix=None, environ=None,
                                refresh_probe=None, xwayland=False,
                                winewayland=False):
    """Pace Minecraft's frames with a limiter that sleeps instead of spinning.

    Minecraft's own *Max Framerate* waits for each frame's deadline by polling
    for window messages, and under Wine every empty poll is a sched_yield
    between two getrusage calls. The main thread — the one that builds every
    frame in Bedrock — then sits at a full core doing nothing, most of it in
    the kernel: 99% of a core in the menu (#173), and 99% again in a loaded
    world at 60 FPS with vsync on, about 70 points of it kernel time, since
    with the cap below the display's refresh rate the present call never has
    to wait. It only spins while it is what holds the game back: with vsync
    holding the game below that limit, the main thread stays near 20%. So
    when the player has set a limit, the launcher paces the game just under
    it with vkd3d-proton's limiter, which sleeps until the deadline instead:
    each frame then takes a little longer than the game's own limiter asks,
    so that limiter should find its deadline already passed. That follows
    from the two deadlines; the main thread's CPU at this pace was not
    measured in game yet. The setting itself is left as the player chose it, and the
    game's menu shows it. Up to 3.0.0 the launcher switched it off in
    options.txt for each session instead and put it back afterwards; the
    menu then read Unlimited, and a player who chose Unlimited there could
    never keep it, since that choice looked like the launcher's own write
    and the old value came back after the game (#202).

    That limiter is not free either: it ends every wait spinning, a
    twentieth of a core at 60 FPS since engine native23, a fifth before
    (#202). When vsync holds the game clearly below the player's limit,
    that limit never binds, and no limiter is added.

    Not under Xwayland, though: on a Wayland desktop, or in gamescope. There
    the swap chain's present-wait completes as soon as Xwayland passes the
    frame on, not when it is shown, so neither the game's own frame latency
    of one (it calls SetMaximumFrameLatency(1)) nor vkd3d-proton's latency
    frames can see the frames queued behind it. With vsync alone each frame
    reached the screen about four refreshes after the game presented it:
    139 ms from a mouse movement to the moved picture at 60 Hz, measured in
    gamescope against its composited output (#202). Paced just under the
    refresh rate the queue stays empty, and the same movement shows in 75 ms,
    still 74 ms a minute and a half later. So under Xwayland, with vsync on
    and no limit of the player's below the refresh rate, the launcher holds
    the game at the display's rate less _PACE_UNDER_REFRESH, and pays the
    limiter's spin for it (also under the player's own limit when that is
    the display's rate); the *Limit frame rate to the display* switch in
    Settings turns that off. On a plain X11 server, where that queue was not
    measured, vsync keeps the game alone as before (docs/INPUT-LATENCY.md).

    Through winewayland the present-wait means *shown*, and that brings the
    opposite trouble (#494). vkd3d-proton waits on it under FIFO only, and
    with the game's frame latency of one each frame then starts once the one
    before is on screen; a frame that takes longer than a refresh misses
    the next one and is shown at the one after, so a game that cannot hold
    the display's rate falls to half of it: 30 FPS at 60 Hz for frames of
    18 ms, measured on the GPU and on the CPU alike. Mailbox never tears on
    a Wayland desktop either, and vkd3d-proton paces it by the GPU's
    progress instead, so under winewayland, with vsync on, the launcher
    presents in mailbox and paces the game just under the display's rate
    (or under the player's own limit, when that is lower). Mesa's Vulkan
    drivers complete a present-wait on the same presentation feedback, so
    this is not NVIDIA's alone. The *Limit frame rate to the display*
    switch turns that off too, and a VKD3D_SWAPCHAIN_PRESENT_MODE set by
    hand is left alone.

    With no limit at all — vsync off and *Max Framerate* on Unlimited —
    nothing paces the render loop, and the main menu, the cheapest frame in
    the game, then runs into four figures of FPS and takes most of the GPU to
    display a still image (#150). That case is capped, though not at the
    display's rate as it was up to 3.0.4: who picks those two settings wants
    the mouse to show at once, and Minecraft's input goes through a pipeline
    counted in frames, so at 60 FPS that cap cost what they had asked for,
    113 ms from the mouse to the screen against 42 with no cap (docs/
    INPUT-LATENCY.md). The cap is a multiple of the refresh rate of the
    fastest display attached, 240 FPS or more (_rate_of_unlimited): most of
    the way to no cap, and an eighth of the frames of that menu. The *Limit
    frame rate to the display* switch in Settings turns it off; it is on by
    default, because the uncapped menu is a bug report and not a preference.

    ``BOL_FRAME_RATE`` outranks both, since it is the only one that can name
    a rate: 0 never caps and leaves the game to pace itself, a number always
    caps at it, whatever the switch says. The player's own Max Framerate
    still applies when it is lower, paced just under as above. Callers pass
    ``environ`` with the Advanced custom-environment field overlaid, since
    that field is where it is documented and it is applied too late in the
    launch to be visible here. A ``VKD3D_FRAME_RATE`` set by hand, in either
    place, is an answer already and is left alone.

    That cap and BOL_FRAME_RATE are whole frames per second, rounded up.
    That is not cosmetic: Proton turns VKD3D_FRAME_RATE into DXVK's
    dxgi.maxFrameRate, which takes whole numbers only and reads one carrying
    a decimal point as no limit at all, so a 143.85 Hz display counts as 144
    — and rounding up rather than down is what keeps the cap from landing
    just under a multiple of what the display is driving. The paces under the
    refresh rate and under the player's own limit have to land just under
    them, so they keep their decimals, and _deliver_frame_rate_limit hands
    them to vkd3d-proton by another way.

    None of this applies to the Legacy compatibility renderer: Proton leaves
    vkd3d-proton out of the prefix for it, so nothing would read the limit
    (#314). The game paces itself there, as it always did.
    """
    source = os.environ if environ is None else environ
    requested = _requested_frame_rate(source)
    if requested == 0.0:
        return None
    if _renders_through_wined3d(settings, env):
        if requested:
            warn("BOL_FRAME_RATE has no effect with the Legacy "
                 "compatibility renderer, which runs without vkd3d-proton. "
                 "Set Max Framerate in Minecraft's video settings instead.")
        return None
    if (env.get("VKD3D_FRAME_RATE", "").strip()
            or str(source.get("VKD3D_FRAME_RATE", "")).strip()):
        # An inherited limit is already an explicit answer to this question.
        return None

    options_path = find_options_file(prefix)
    own = game_frame_limit(options_path)
    if requested is not None:
        limit = math.ceil(requested)
        if not own or own > limit:
            info("BOL_FRAME_RATE limits Minecraft to %d FPS." % limit)
            env["VKD3D_FRAME_RATE"] = str(limit)
            return limit
        info("BOL_FRAME_RATE asks for %d FPS, but Minecraft's own Max "
             "Framerate of %d FPS is lower and still applies." % (limit, own))
        return _pace_under_own_limit(env, own)

    options = read_game_options(options_path)
    switch = (settings or {}).get("limit_frame_rate", True)
    if winewayland and switch and vsync_is_on(options):
        rate = _mailbox_under_refresh(env, source, own, refresh_probe)
        if rate:
            return rate
    pace = xwayland and switch
    if own:
        refresh = _vsync_holds_limit(own, options, refresh_probe)
        if refresh and pace:
            return _pace_under_refresh(env, min(refresh, own), own)
        if refresh and refresh < _rate_under_refresh(own):
            info("Minecraft's Max Framerate is %d FPS and vsync holds it to "
                 "this display's %.2f Hz, below that, so the game's own "
                 "limiter never has to wait." % (own, refresh))
            return None
        return _pace_under_own_limit(env, own)

    if pace and vsync_is_on(options):
        probe = _screen_refresh_hz if refresh_probe is None else refresh_probe
        try:
            refresh = probe()
        except Exception:
            refresh = None
        # Vsync still paces the game when the display cannot be measured.
        if not refresh or refresh <= 0:
            return None
        return _pace_under_refresh(env, refresh)
    if not (settings or {}).get("limit_frame_rate", True):
        return None
    if not frame_rate_is_unlimited(options):
        return None
    probe = _screen_refresh_hz if refresh_probe is None else refresh_probe
    try:
        refresh = probe()
    except Exception:
        # A display that cannot be measured must cost the cap, never the
        # launch.
        refresh = None
    if not refresh or refresh <= 0:
        # Without a refresh rate there is no defensible number to pick, and
        # inventing one would cap a display we never measured.
        warn("Minecraft has vsync off and Max Framerate on Unlimited, so "
             "nothing limits how fast it draws — the main menu alone can "
             "take most of the GPU. The launcher could not read any "
             "display's refresh rate to cap it; set Max Framerate in Video "
             "settings, or BOL_FRAME_RATE=<fps>.")
        return None
    limit = _rate_of_unlimited(refresh)
    info("Nothing in Minecraft's settings limits the frame rate (vsync off, "
         "Max Framerate on Unlimited), so the launcher caps it at %d FPS on "
         "this display's %.2f Hz: enough to show the mouse sooner than at "
         "the display's own rate, while the menu alone would otherwise take "
         "most of the GPU. Turn off 'Limit frame rate to the display' in "
         "Settings ▸ Advanced to render uncapped." % (limit, refresh))
    env["VKD3D_FRAME_RATE"] = str(limit)
    return limit


def _draws_through_xwayland(backend, wayland_display, own_gamescope,
                            environ=None):
    """Whether the game's X11 window reaches the screen through Xwayland.

    It does as an X11 client of a Wayland desktop, of the gamescope the
    launcher starts, or of the gamescope session it runs in, such as Steam's
    Game Mode, which gives X11 clients no WAYLAND_DISPLAY. winewayland draws
    to the compositor directly.
    """
    if backend == "wayland":
        return False
    return bool(wayland_display) or bool(own_gamescope) or \
        in_gamescope_session(os.environ if environ is None else environ)


def _game_window_note(backend, wayland_display, x_display, own_gamescope,
                      environ=None):
    """The launch log's answer to "which window did the game draw in".

    The launcher's own Wayland switch reads like the game's, and a report
    of a slow game "in wayland mode" was one through XWayland after all
    (#494). So the log names the game's window on every launch where it
    could have been either.
    """
    if backend == "wayland" and wayland_display:
        if not x_display:
            return ("Game window: Wayland, through winewayland "
                    "(experimental). This session has no X display for "
                    "XWayland.")
        return ("Game window: Wayland, through winewayland (experimental). "
                "XWayland is the default in Settings ▸ Advanced ▸ Game "
                "window.")
    if own_gamescope or in_gamescope_session(
            os.environ if environ is None else environ):
        return "Game window: X11, in gamescope."
    if wayland_display and x_display:
        return ("Game window: XWayland, on this Wayland desktop. Settings ▸ "
                "Advanced ▸ Game window can draw it through Wayland instead "
                "(experimental).")
    return None


def _pace_under_refresh(env, refresh, own=None):
    """Pace a vsync'd game just under ``refresh`` (see the caller)."""
    rate = _rate_under_refresh(refresh)
    aside = ""
    if own:
        aside = (" That is also just under its own Max Framerate of %d FPS, "
                 "which stays as you chose it." % own)
    info("Vsync holds Minecraft to this display's %.2f Hz, but under "
         "Xwayland each frame then waits several refreshes before it is "
         "shown. The launcher paces the game at %.2f FPS instead, just under "
         "the display, so each frame is shown at the next refresh: about "
         "60 ms less between moving the mouse and seeing it at 60 Hz.%s Turn "
         "off 'Limit frame rate to the display' in Settings ▸ Advanced to "
         "leave it to vsync." % (refresh, rate, aside))
    env["VKD3D_FRAME_RATE"] = "%.2f" % rate
    return rate


def _mailbox_under_refresh(env, environ, own=None, refresh_probe=None):
    """Under winewayland, trade vsync's FIFO for paced mailbox (see the
    caller). Returns the pace, or None to leave vsync as it is."""
    if (str(env.get("VKD3D_SWAPCHAIN_PRESENT_MODE", "")).strip()
            or str(environ.get("VKD3D_SWAPCHAIN_PRESENT_MODE", "")).strip()):
        return None
    probe = _screen_refresh_hz if refresh_probe is None else refresh_probe
    try:
        refresh = probe()
    except Exception:
        refresh = None
    # Mailbox needs the pace: without a display rate to pace at, FIFO stays.
    if not refresh or refresh <= 0:
        return None
    target = min(refresh, own) if own else refresh
    rate = _rate_under_refresh(target)
    aside = ""
    if own and own < refresh:
        aside = (" Your own Max Framerate of %d FPS is lower, so the game is "
                 "paced just under it." % own)
    info("Vsync on, through winewayland: a frame that takes longer than a "
         "refresh of this %.2f Hz display would be shown a refresh late and "
         "hold the next one back, halving the frame rate. The launcher "
         "presents in mailbox instead, which does not tear either, at "
         "%.2f FPS.%s Turn off 'Limit frame rate to the display' in "
         "Settings ▸ Advanced to leave it to vsync." % (refresh, rate, aside))
    env["VKD3D_SWAPCHAIN_PRESENT_MODE"] = "MAILBOX"
    env["VKD3D_FRAME_RATE"] = "%.2f" % rate
    return rate


def _pace_under_own_limit(env, own):
    """Pace the game just under its own Max Framerate (see the caller)."""
    rate = _rate_under_refresh(own)
    info("Minecraft's Max Framerate is %d FPS. The game waits for each frame "
         "by polling for window messages, which under Wine holds a whole CPU "
         "core, so the launcher paces it at %.2f FPS, just under, with a "
         "limiter that sleeps instead. The setting stays as you chose it."
         % (own, rate))
    env["VKD3D_FRAME_RATE"] = "%.2f" % rate
    return rate


def _let_late_frames_overlap(env, settings=None, environ=None,
                             refresh_probe=None):
    """Tell vkd3d-proton the rate this display wants frames at (#494).

    Minecraft waits for each frame to leave the GPU before it starts the next
    one (it asks DXGI for a frame latency of one). That shows the mouse
    soonest while a frame fits in a refresh, but on a GPU that cannot keep up
    the processor and the GPU then take turns, and the frame rate falls well
    below what either can do. Told this rate, the engine's vkd3d-proton lets
    the game start one frame early while its frames take longer than that,
    and takes it back once they fit.

    The rate is the display's, or the pace the launcher or the player set
    when that is lower. An engine without that change ignores the variable,
    and one set by hand is left alone. Returns the rate, or None.
    """
    source = os.environ if environ is None else environ
    name = "VKD3D_SWAPCHAIN_ADAPTIVE_LATENCY_RATE"
    if (name in env or str(source.get(name, "")).strip()
            or _renders_through_wined3d(settings, env)):
        return None
    rates = []
    probe = _screen_refresh_hz if refresh_probe is None else refresh_probe
    try:
        rates.append(float(probe() or 0))
    except Exception:
        # A display that cannot be measured leaves the pace, if there is one.
        pass
    try:
        rates.append(float(env.get("VKD3D_FRAME_RATE")
                           or source.get("VKD3D_FRAME_RATE") or 0))
    except ValueError:
        pass
    rates = [rate for rate in rates if math.isfinite(rate) and rate > 0]
    if not rates:
        return None
    env[name] = "%.2f" % min(rates)
    return min(rates)


def _deliver_frame_rate_limit(env, prefix=None):
    """Hand vkd3d-proton a frame-rate limit with decimals intact.

    Proton takes VKD3D_FRAME_RATE out of the environment it starts Wine with
    and passes it on as DXVK's dxgi.maxFrameRate, a whole number, so a value
    such as 59.88 becomes no limit at all. Wine also adds the prefix's
    HKCU\\Environment to the environment of the processes it starts, which
    Proton never sees; vkd3d-proton reads its VKD3D_FRAME_RATE there with
    decimals, and that value outranks the one DXGI passes it.

    So a VKD3D_FRAME_RATE that is not a whole number moves out of ``env``
    into the prefix, whoever set it. Every other launch removes the value,
    so a pace chosen for one session never outlives it into the next. The
    prefix must be stopped. Returns the rate written, or None.
    """
    rate = str(env.get("VKD3D_FRAME_RATE", "")).strip()
    exact = bool(rate) and not rate.isdigit()
    change = (reg_sz("Environment", "VKD3D_FRAME_RATE", rate) if exact
              else reg_delete("Environment", "VKD3D_FRAME_RATE"))
    try:
        update_prefix_registry(
            active_prefix() if prefix is None else prefix, user=[change])
    except Exception as exc:
        if not exact:
            return None
        # Through Proton it would mean no limit at all; vsync still paces.
        env.pop("VKD3D_FRAME_RATE", None)
        warn("The frame-rate limit of %s FPS could not be written into the "
             "Wine prefix (%s), so this session runs without it."
             % (rate, type(exc).__name__))
        return None
    if not exact:
        return None
    env.pop("VKD3D_FRAME_RATE", None)
    return rate


def _keep_game_out_of_swap(cmd, env):
    """Start the game in a scope the kernel may not swap (see bol.swapguard).

    A desktop short of memory otherwise pages the game out first — it is
    what was touched least recently — and every page then comes back through
    a major fault on the thread that needs it, mid-frame.
    """
    guarded, applied = guard_game_command(cmd, env)
    if applied:
        info("Minecraft's memory stays in RAM for this session: when memory "
             "runs short the kernel swaps other programs, not the game "
             "(BOL_ALLOW_GAME_SWAP=1 turns this off).")
    return guarded


def _steam_input_available(environ=None):
    """Whether Steam drives the controllers of this launch.

    Steam names the controllers it has taken over in
    ``SDL_GAMECONTROLLER_IGNORE_DEVICES``, so that programs keep its virtual
    pad alone (#288), and points ``SteamVirtualGamepadInfo`` at its virtual
    pads. Either one is enough: ``PROTON_PREFER_SDL``, which the caller sets
    otherwise, turns on the engine's ``sdlinput`` compatibility setting, and
    that deletes the ignore list. The game then reads the physical controller
    beside Steam's pad, without anything Steam Input remaps (#389).
    """
    source = os.environ if environ is None else environ
    # Steam app IDs do not prove that Steam Input is enabled for the shortcut.
    for name in ("SteamVirtualGamepadInfo_Proton",
                 "SteamVirtualGamepadInfo",
                 "SDL_GAMECONTROLLER_IGNORE_DEVICES"):
        if str(source.get(name, "")).strip():
            return True
    return False


def _is_steam_deck(environ=None, product_name_path=None):
    """Detect Steam Deck without running a graphics or hardware probe."""
    source = os.environ if environ is None else environ
    if str(source.get("SteamDeck", "")).strip() == "1":
        return True
    product = (Path(product_name_path) if product_name_path is not None
               else Path("/sys/devices/virtual/dmi/id/product_name"))
    try:
        return product.read_text(errors="ignore").strip().lower() in {
            "jupiter", "galileo",
        }
    except OSError:
        return False


# Long enough for a cold Steam Deck to reach the menu, short enough that a
# launch which never opens a window still reports why before the player quits.
_STEAM_WINDOW_TAG_DEADLINE = 180.0


def _steam_game_window_tagger(env, exe, environ=None, single_window=None,
                              deadline=_STEAM_WINDOW_TAG_DEADLINE,
                              clock=time.time, tag=None):
    """A callable that gives Minecraft's window this session's Steam identity.

    Steam Game Mode presents whichever window gamescope can attribute to the
    application Steam launched, and gamescope attributes a window either from
    its ``STEAM_GAME`` property or by walking the owning process up to Steam's
    reaper. Out of the Flatpak neither route reaches Minecraft: the game is
    started through the Flatpak portal, so its process tree no longer leads
    back to that reaper, and this engine is built from Wine rather than
    Proton's fork, which is what sets ``STEAM_GAME``. The window is mapped and
    rendering while gamescope considers only Steam focusable, and that reaches
    the player as a game that is audible but never appears (#199).

    Returns None when there is nothing to do, and otherwise a callable that
    makes one attempt per call and reports True once there is no point in
    calling it again. It keeps watching after the first success, because Wine
    builds a new X window whenever the game changes what kind of window it
    wants, and a replacement starts out with no identity of its own again.
    """
    app_id = steam_app_id(environ)
    display = str(env.get("DISPLAY") or "").strip()
    if not app_id or not display or env.get("PROTON_ENABLE_WAYLAND") == "1":
        return None
    if single_window is None:
        single_window = single_window_session()
    if not single_window:
        return None
    # Wine names a window's class after the executable it runs, lowercased.
    wm_class = Path(exe).name.lower()
    stamp = tag_steam_game_windows if tag is None else tag
    started = clock()
    tagged = set()
    reported = set()

    def attempt():
        try:
            fresh = stamp(app_id, wm_class, display=display, skip=tagged)
        except Exception as error:
            warn("Could not give the game window this session's Steam "
                 "application ID (%s). If Minecraft stays invisible in Game "
                 "Mode, this is why." % type(error).__name__)
            return True
        if fresh:
            tagged.update(fresh)
            if "tagged" not in reported:
                reported.add("tagged")
                info("Minecraft's window now carries Steam application ID %s, "
                     "so Game Mode can bring it to the front." % app_id)
        elif (not tagged and "missing" not in reported
                and clock() - started >= deadline):
            reported.add("missing")
            warn("No Minecraft window appeared on this session's display, so "
                 "none could be given Steam application ID %s. In Game Mode "
                 "the game keeps running without ever being shown." % app_id)
        return False

    return attempt


def _desktop_identity_tagger(env, exe, edition_entry=None, *, stamp=None):
    """Give the game's X11 window the edition's Dock icon and app identity.

    Wine creates a normal (non-virtual-desktop) game window with
    ``WM_CLASS = (<exe>, <exe>)`` and no ``_GTK_APPLICATION_ID``, so GNOME
    Shell shows a generic gear icon labeled ``minecraft.windows.exe``.
    Returns None when there is no X11 display (or under native Wayland), and
    otherwise a callable polled alongside ``proc.wait`` so replacement windows
    created on fullscreen switches are stamped too.
    """
    display = str(env.get("DISPLAY") or "").strip()
    if not display or env.get("PROTON_ENABLE_WAYLAND") == "1":
        return None
    wm_class = Path(exe).name.lower()
    if not wm_class:
        return None
    title = virtual_desktop._edition_title(edition_entry)
    icon = virtual_desktop._edition_icon(edition_entry)
    app_id = virtual_desktop._ensure_desktop_entry(edition_entry, title, icon)
    apply_identity = (virtual_desktop.x11.set_window_identity
                      if stamp is None else stamp)
    tagged = set()

    def attempt():
        try:
            fresh = apply_identity(
                wm_class, app_id=app_id, icon=icon, display=display,
                skip=tagged)
        except Exception:
            return True
        if fresh:
            tagged.update(fresh)
        return False

    return attempt


def _warn_custom_env_overrides(custom_env):
    """Name the launcher settings the Advanced field is overriding.

    That field is applied last and keeps the final word by design, so this
    never blocks or rewrites it. It only makes the override visible: an
    unsupported value there crashes the game at every launch with nothing
    pointing at the field, and the reporter of issue #134 wiped their whole
    installation three times before connecting the two.
    """
    for key in launcher_owned_overrides(custom_env):
        alternative = LAUNCHER_OWNED_ENV_ALTERNATIVE.get(key)
        warn("Custom environment variable %s overrides what Settings "
             "configures%s. If the game crashes or misbehaves, clear it from "
             "the Advanced custom-environment field before reinstalling "
             "anything."
             % (key,
                "; the supported control is " + alternative
                if alternative else ""))


def _warn_if_dgc_unavailable(environ=None):
    """Pre-launch heads-up for Intel dGPUs that cannot expose DGC under i915.

    GPU-free (sysfs only), and managed-engine only: a custom Proton may not
    use the DGC-only vkd3d this advisory is about. Advisory, not a block;
    BOL_SKIP_DGC_CHECK=1 silences it.
    """
    source = os.environ if environ is None else environ
    if custom_proton() or source.get("BOL_SKIP_DGC_CHECK") == "1":
        return
    cards = intel_dgpus_on_legacy_driver()
    if cards:
        warn(dgc_warning_message(cards))


def _warn_if_inproc_sync_unavailable(settings, environ=None):
    """Pre-launch heads-up when Wine has no fast synchronization path.

    Upstream Wine 11 dropped esync/fsync. Without the kernel ntsync backend,
    or the engine's fsync fallback (patch 0014) where the kernel has
    futex_waitv, every Win32 wait is a wineserver round-trip and Minecraft's
    worker threads end up serialised behind it — the "the game runs on one
    thread" performance reports. File/stat inspection and an empty
    futex_waitv call only, no Wine process and no ioctl. Advisory, not a
    block; BOL_SKIP_NTSYNC_CHECK=1 silences it.

    PROTON_NO_NTSYNC and PROTON_NO_FSYNC are read from the Advanced
    custom-environment field rather than the host environment: an inherited
    copy is dropped as a launcher-owned variable, so only the field can
    actually disable a fast path.
    """
    source = os.environ if environ is None else environ
    if source.get("BOL_SKIP_NTSYNC_CHECK") == "1":
        return
    problem = inproc_sync_problem(
        proton_path(),
        environ=custom_env_map(settings.get("custom_env") or ""))
    if problem:
        warn(problem)


def _warn_if_performance_degraded(environ=None, settings=None):
    """Pre-launch heads-up for the ordinary causes of "the game lags".

    Exhausted memory, a full data directory, windowed vsync on a compositing
    desktop and an extreme render distance all cost frame rate without
    leaving anything in a Wine or vkd3d log, so they get reported as engine
    or GPU faults. With the settings, so do the slower card in the last
    session, a cap of 30 FPS or less, the Legacy renderer and a power-saving
    mode (#493). Naming them here costs a few /proc and /sys reads, one
    statvfs, the head of the last launch log and a parse of Minecraft's own
    options.txt — no Wine process, no GPU. Advisory, not a block;
    BOL_SKIP_PERF_CHECK=1 silences it.
    """
    source = os.environ if environ is None else environ
    if source.get("BOL_SKIP_PERF_CHECK") == "1":
        return
    for problem in performance_problems(
            active_prefix(), DATA, environ=source, settings=settings,
            refresh_probe=_screen_refresh_hz, launching=True):
        warn(problem)


def _warn_if_ctrl_key_taken(environ=None, engine=None):
    """Pre-launch heads-up when the desktop keeps a Ctrl key from the game.

    Cinnamon and GNOME on X11 can take Left Ctrl to show where the pointer
    is. The game then never sees it pressed, so Ctrl+C, Ctrl+V and Ctrl+A do
    nothing in its text fields while Right Ctrl works, and nothing in a log
    says why (#504). Silent when ``engine`` hands the key on. Two gsettings
    reads, on those desktops only. Advisory, not a block;
    BOL_SKIP_CTRL_CHECK=1 silences it.
    """
    source = os.environ if environ is None else environ
    if source.get("BOL_SKIP_CTRL_CHECK") == "1":
        return
    problem = ctrl_key_problem(source, engine=engine)
    if problem:
        warn(problem)


def _warn_if_middle_button_held_back(environ=None):
    """Pre-launch heads-up when KDE keeps middle clicks from the game.

    Plasma can use the middle button to scroll. A click then arrives with its
    press and its release at once, and Minecraft, which looks at the buttons
    once a frame, never sees it pressed (#497). Two files are read, on Plasma
    Wayland only. Advisory, not a block; BOL_SKIP_MIDDLE_BUTTON_CHECK=1
    silences it.
    """
    source = os.environ if environ is None else environ
    if source.get("BOL_SKIP_MIDDLE_BUTTON_CHECK") == "1":
        return
    problem = middle_button_problem(source)
    if problem:
        warn(problem)


def _resolve_input_backend(backend, host_wayland, engine_root,
                           x_display=True):
    """The graphics backend to really launch with.

    ``BOL_INPUT=wayland`` asks Wine for a native Wayland window. An engine
    whose winewayland cannot load fails its PROCESS_ATTACH and opens no window
    at all, which reaches the user as "the game does not start" and reads like
    a display or GPU fault (issue #180). The driver is opt-in and XWayland is
    the supported path anyway, so name the real cause and take XWayland rather
    than starting a launch that cannot succeed. A missing WAYLAND_DISPLAY is
    left to the caller, which reports it where it configures the X11 session.

    Without an X display there is no XWayland to take: Wine's X11 driver does
    not load and its next one, winewayland, draws the game whatever was asked
    (#592). Such a launch is a Wayland one, so it is set up as one: Proton's
    Wayland variables, winewayland's frame pace, and what the log says.
    """
    if not host_wayland or (backend != "wayland" and x_display):
        return backend
    problem = engine_wayland_driver_problem(engine_root)
    if not problem:
        return "wayland"
    warn(problem + (" Using X11/XWayland for this launch." if x_display
                    else ""))
    return "x11"


# One line per Vulkan device the game creates, naming its graphics card:
# "which card did it really use" (#333) is answered from the log, by
# bol.gpus.rendered_on. An engine without the channel ignores it.
_RENDERED_ON_CHANNEL = "+vkdevice"
# The one line Wine writes when a process ends on an exception nothing
# handled: above all a fast-fail (__fastfail, how MSVC's abort(), terminate()
# and stack-cookie checks end a program), which reaches no debugger and
# otherwise ends the game without a word in any log (#486). Errors of
# exception dispatch only: a game that runs prints none.
_UNHANDLED_EXCEPTION_CHANNEL = "err+seh"
# The loader's errors: a DLL it could not find, and the executable it then
# gave up on (status c0000135, before any window). Without them a game whose
# folder lacks one of its own DLLs closes without a word in minecraft.log
# (#524). A launch that goes well prints two of them, for ADVAPI32's
# forwards to cryptbase.SystemFunction001 and 002, and nothing once the
# game runs.
_LOADER_ERROR_CHANNEL = "err+module"
# The Gaming Runtime classes the engine does not have, one line for each: a
# title that quits over a refused one says nothing else (#541), and no report
# showed it until diagnostics were on. Three messages use this channel, and a
# class is named once.
_GAMING_RUNTIME_CHANNEL = "err+xgameruntime"


def _configure_runtime_compat(env, settings, backend, host_wayland,
                              diagnostics=False, host_env=None,
                              steam_deck=None, automatic_legacy=None):
    """Apply launcher-owned Proton compatibility defaults.

    Explicit values from the Advanced custom-environment field are applied
    later and therefore remain the final authority. ``automatic_legacy`` is
    _automatic_legacy's answer for this launch: a reason to take the Legacy
    renderer on Automatic.
    """
    source = os.environ if host_env is None else host_env
    # Drop inherited compatibility flags; Advanced custom values are applied
    # last and remain the supported override.
    for name in LAUNCHER_OWNED_ENV:
        env.pop(name, None)

    if backend == "x11":
        # Keep the stable X11/Xwayland path independent of global Wine settings.
        env["PROTON_ENABLE_WAYLAND"] = "0"
        if host_wayland:
            # Avoid stale Xwayland frames after hiding and restoring the window.
            env["WINE_DISABLE_VULKAN_OPWR"] = "1"

    # GDK-Proton disables Steam Input under Wine-Wayland; HID filtering there
    # would leave no usable controller. Both variables are read by Proton's
    # own wine, so they only reach a custom engine: the managed engine's
    # winebus takes the registry option bol.hidraw writes instead (#57).
    if backend != "wayland" and _steam_input_available(source):
        # Hide only Sony raw interfaces when Steam supplies its virtual pad.
        env["PROTON_DISABLE_HIDRAW"] = _SONY_STEAM_INPUT_HIDRAW_IDS
    else:
        # SDL exposes Sony devices as gamepads when Steam Input is unavailable.
        env["PROTON_PREFER_SDL"] = "1"

    on_deck = _is_steam_deck(source) if steam_deck is None else steam_deck
    if on_deck:
        # Prevent Wine's decorated frame around fullscreen on Steam Deck.
        env["PROTON_NO_WM_DECORATION"] = "1"

    renderer = str(settings.get("renderer", "auto")).strip().lower()
    if renderer in _WINED3D_RENDERERS:
        # Fallback for GPUs below modern DXVK's Vulkan requirement.
        env["PROTON_USE_WINED3D"] = "1"
    elif automatic_legacy:
        env["PROTON_USE_WINED3D"] = "1"
        warn(f"Minecraft starts on the Legacy compatibility renderer: "
             f"{automatic_legacy}. On the default renderer it would close "
             "at start. To try the default renderer anyway, put "
             "PROTON_USE_WINED3D=0 in Settings ▸ Advanced ▸ Custom "
             "environment variables.")

    if diagnostics:
        env["PROTON_LOG"] = "1"
        env["PROTON_LOG_DIR"] = str(LOGS)
        # These hot polling channels can starve the game with synchronous trace
        # output; keep their warnings and errors without enabling trace.
        env["WINEDEBUG"] = (
            "+gdkc,trace-gdkc,+xgameruntime,"
            "trace-xgameruntime,fixme-all," + _RENDERED_ON_CHANNEL
        )
    else:
        # Avoid Proton's heavyweight debug log during normal play.
        env["WINEDEBUG"] = ",".join((
            "-all", _UNHANDLED_EXCEPTION_CHANNEL, _LOADER_ERROR_CHANNEL,
            _RENDERED_ON_CHANNEL))

    # vkd3d-proton is silent by default, so "the game does not detect my ray
    # tracing hardware" (#153) arrives with no way to tell whether the game
    # was ever offered DXR, at which tier, and which ExecuteIndirect path it
    # got. Its info level answers all three in about two dozen lines at device
    # creation and logs nothing per frame, so ask for it on every launch --
    # this is the graphics equivalent of what the launcher already reads back
    # for synchronisation and the Wayland driver. `bol.raytracing` parses it.
    env["VKD3D_DEBUG"] = "info"
    # DXVK, whose dxgi.dll the game goes through, is as silent. When it can
    # use no Vulkan device, its reasons ("Skipping: Device does not support
    # 256 of push data") and its "Failed to initialize DXVK." are the only
    # account of a game that closed at start, before any window (#444). Its
    # info level gives them with each device's name and driver version, a
    # few dozen lines when a device is created and nothing per frame. Under
    # Wine it writes to the game's own output, never to a file of its own.
    env["DXVK_LOG_LEVEL"] = "info"


def _configure_gpu(env, settings, environ=None):
    """Put the game on the graphics card chosen in Settings (#275).

    With no choice, a laptop about to start the game on its integrated GPU
    beside a discrete one is told where the choice is: nothing else would
    tell the player why the game runs at a fraction of what the machine can
    do. That only happens on the Legacy renderer: the default D3D12 path
    already takes the discrete card (bol.gpus). ``environ`` carries the
    custom-environment field, whose variables are an answer already.
    """
    try:
        gpu = apply_gpu_choice(env, settings)
    except Exception as exc:
        warn(f"Could not apply the graphics card chosen in Settings ({exc}); "
             "Minecraft starts on the system's default one.")
        return None
    if gpu is not None:
        info(f"Minecraft renders on the {gpu.name} "
             "(Settings ▸ Advanced ▸ Graphics card).")
        return gpu
    try:
        advice = hybrid_gpu_problem(
            settings, environ,
            renderer="wined3d" if _renders_through_wined3d(settings, env)
            else "d3d12")
    except Exception:
        advice = None
    if advice:
        warn(advice)
    return None


def _configure_radv_guard(env, environ=None):
    """RADV's full synchronisation, after a session it lost the GPU in.

    Only once a session has lost it, and only on the Mesa version it was
    lost on (bol.radvguard, #464, #484). ``environ`` carries the
    custom-environment field, where its switch is. True when it is on.
    """
    from .report import mesa_version
    try:
        on, message = radvguard.configure(
            env, DATA / radvguard.STATE_NAME, environ=environ,
            mesa=mesa_version)
    except Exception as exc:
        warn("Could not read the record of the last GPU loss "
             f"({type(exc).__name__}); Minecraft starts without RADV's "
             "full synchronisation.")
        return False
    if message:
        (warn if on else info)(message)
    return on


def _remember_gpu_loss(guarded):
    """The notice for a GPU this session's RADV lost, or None.

    Read once the game has closed, from both logs of the session: RADV
    writes to the game's stderr, and Wine's lines naming the device go to
    Proton's log when that is on.
    """
    from .report import mesa_version
    try:
        return radvguard.after_session(
            (LOGS / "minecraft.log", LOGS / "proton.log"),
            DATA / radvguard.STATE_NAME, guarded, mesa=mesa_version)
    except Exception as exc:
        warn("Could not check the game's logs for a lost GPU "
             f"({type(exc).__name__}).")
        return None


def _drop_missing_driver_files(env):
    """Leave out Vulkan driver files the game could not load (#333)."""
    try:
        dropped = drop_missing_driver_files(env)
    except Exception:
        return
    if dropped:
        from .xdg_migration import is_flatpak
        warn(missing_driver_files_problem(dropped, flatpak=is_flatpak()))


# Where a session without XDG_DATA_DIRS looks (XDG Base Directory).
_SYSTEM_DATA_DIRS = ("/usr/local/share", "/usr/share")


def _keep_system_data_dirs(env):
    """Let the game find the Vulkan drivers a wrapper's XDG_DATA_DIRS hides.

    A package may start this launcher through a wrapper that puts its own
    share directories in XDG_DATA_DIRS. Where the variable was unset, that
    also takes away the directories an unset one stands for: Guix's wrapper
    for GTK programs did it inside a container whose drivers are listed in
    /usr/share/vulkan/icd.d, the Steam Linux Runtime then found no driver at
    all, and Minecraft stopped in DXVK's first call (#249). They go last, so
    whatever the session prefers still comes first.
    """
    current = [d for d in (env.get("XDG_DATA_DIRS") or "").split(":") if d]
    if not current:
        return
    listed = {d.rstrip("/") for d in current}
    missing = [d for d in _SYSTEM_DATA_DIRS
               if d not in listed and os.path.isdir(d)]
    if missing:
        env["XDG_DATA_DIRS"] = ":".join(current + missing)


def _configure_graphics_cache(env, managed_engine, community=False):
    """Keep managed-engine shader caches across Minecraft version changes.

    vkd3d-proton empties a cache another build of it wrote, so the community
    engine has one of its own: trying it costs the other one nothing.
    """
    if not managed_engine:
        return
    cache = DATA / "graphics-cache"
    if community:
        cache = cache / engine_arch.COMMUNITY
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    env["VKD3D_SHADER_CACHE_PATH"] = str(cache)
    env["DXVK_SHADER_CACHE_PATH"] = str(cache)


def _collect_xcurl_log(game_dir):
    """Move the session's XCurl request log to where the other logs are.

    With Advanced diagnostics on, the XCurl shim writes one line per HTTP
    request the game makes -- curl's result, the HTTP status, the URL, and
    the bodies of the social and Realms answers -- into xcurl.log beside the
    DLL, in the game's folder: where nobody looks for a log, and where it
    grows by every session. It is what tells an online feature that fails
    with "check your internet connection" apart from one the service
    refused (the Realms Hub's screenshot upload, #163; greyed-out Realms,
    #313). Each session's now lands in the logs folder instead.
    """
    source = Path(game_dir) / "xcurl.log"
    try:
        if source.is_file():
            source.replace(LOGS / "xcurl.log")
    except OSError as exc:
        warn(f"Could not move the XCurl request log ({exc}).")


def _clear_previous_proton_logs():
    """Keep post-mortem diagnosis scoped to the launch about to start."""
    for path in (LOGS / "proton.log", *LOGS.glob("steam-*.log")):
        path.unlink(missing_ok=True)


def _collect_crash_record(session_started):
    """crash.txt from the dump a crash of this session wrote, if any.

    Never fails the teardown: a crash record is a report's help, and the
    session has ended either way.
    """
    try:
        crashdump.collect(active_prefix(), LOGS, since=session_started)
    except Exception as exc:
        warn("Minecraft's crash dump could not be read "
             f"({type(exc).__name__}).")


def _record_stop_request(token):
    """Note in the GPU marker that the system asked the launcher to stop.

    Should the game outlive the stop grace, or the shutdown end the
    launcher before its teardown, the marker stays: this is what tells the
    next boot that a shutdown ended the session, not a freeze, so PLAY
    clears it by itself (gpu_safety.settle_previous_boot_markers).
    """
    if not token:
        return
    try:
        record_gpu_stop_request(token)
    except Exception as marker_error:
        warn("Recording the stop request in the GPU safety marker failed "
             "(%s)." % type(marker_error).__name__)


def _prefix_stably_idle_after_wrapper(timeout=10.0, interval=0.1,
                                      confirmations=3, prefix=None):
    """Confirm UMU did not detach a live Wine child when its wrapper returned."""

    prefix = prefix or active_prefix()
    deadline = time.monotonic() + max(0.0, timeout)
    empty_scans = 0
    while True:
        try:
            live = prefix_processes(prefix)
        except Exception:
            return False
        if live:
            empty_scans = 0
        else:
            empty_scans += 1
            if empty_scans >= max(1, confirmations):
                return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(max(0.0, interval), remaining))


def _prepare_launch_engine(engine_in_use=False):
    """Make the selected engine safe before any Wine process is executed.

    ``engine_in_use``: another profile's game is running on it right now.
    That engine is prepared, or the game would not be up, and rewriting it
    under a running game is the one thing that must not happen: it is used
    as it is. The check that this profile's own prefix is idle stays.
    """
    running = prefix_processes(active_prefix())
    if running:
        die("The BedrockOnLinux Wine prefix is already active "
            f"({len(running)} process(es)). Close Minecraft or use the "
            "explicit 'Force stop Minecraft' action before launching again.")
    if engine_in_use:
        info("Another profile is playing: the engine it runs on is used as "
             "it is.")
        return None
    managed_engine = not custom_proton()
    if managed_engine:
        ensure_winegdk()
    else:
        patch_proton(proton_path(), strict=False)
    return _prepare_graphics_engine()


def _start_msa_refresh(tok, client_id=None):
    """Begin trading ``tok`` for a fresh token; a future, or None."""
    if not tok:
        return None
    pool = concurrent.futures.ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="msa-refresh")
    try:
        if client_id:
            return pool.submit(msa_refresh, tok, client_id=client_id)
        return pool.submit(msa_refresh, tok)
    finally:
        pool.shutdown(wait=False)


def _refresh_failure_line(exc):
    """What made the token refresh fail, for minecraft.log (#516).

    The refresh's exception reached only the launcher's console, and the
    game log a player attaches said "Xbox Live could not be reached" for an
    xodus-cli error as for a dead network. That log is posted publicly, so
    the text goes through the problem report's own scrubber first.
    """
    from . import scrub  # noqa: PLC0415

    said = " ".join(str(exc).split())
    text = f"{type(exc).__name__}: {said}" if said else type(exc).__name__
    return scrub.scrub(text)[:240]


def _finish_msa_refresh(refresh, tok, account_epoch):
    """(fresh, token to use, refresh_unreachable, failure) once ``refresh``
    is done; ``failure`` says what the refresh raised, if it did."""
    if refresh is None:
        return None, tok, False, None
    fresh = None
    # A transport failure here is the offline case, not a rejected account.
    refresh_unreachable = False
    failure = None
    try:
        fresh = refresh.result()
    except Exception as e:
        refresh_unreachable = True
        failure = _refresh_failure_line(e)
        warn(f"Token refresh skipped ({e}) — using cached token.")
    if fresh:
        saved = {"refresh_token": fresh["refresh_token"],
                 "obtained": int(time.time())}
        if fresh.get("device_rps"):
            saved["device_rps"] = fresh["device_rps"]
        if not msa_save_for_account_epoch(saved, account_epoch):
            die("The Microsoft account changed during launch; no stale "
                "token was stored. Click PLAY again after signing in.")
        tok = fresh["refresh_token"]
    return fresh, tok, refresh_unreachable, failure


def _selected_game(settings):
    """(edition entry, game folder, executable path) for the selected build.

    The entry is None for a Bedrock build outside the managed folder; the
    executable is None when nothing that would start is there.
    """
    gd = settings.get("game_dir")
    edition = selected_edition(settings)
    exe = game_executable(gd, edition) if gd else None
    if exe is not None and not exe.is_file():
        exe = None
    return edition, gd, exe


def _prepare_bedrock_session(settings):
    """Minecraft's own files, put right before it starts; its saves edition.

    Every step here reads or writes something of Bedrock's -- options.txt,
    the worlds, the server list, the resource pack cache -- so none of it
    runs for another title.
    """
    # Repair a settings file a previous crash cut off before the game reads
    # it, put back a Max Framerate an earlier version of the launcher set
    # aside, then keep a copy of what the game is about to start rewriting
    # (#175). Safe to declare idle: _prepare_launch_engine()
    # refused to get this far with a live prefix and the game has not been
    # started yet, so nothing that writes options.txt can be running,
    # whatever wineboot left behind.
    restore_truncated_game_options(prefix_idle=True)
    # Before anything the game reads is changed for this session: Preview
    # gets a copy of the stable game's data if it has none of its own, and a
    # build other than the last one to open this data gets a backup of it
    # first. A launch never fails over a backup; it says so instead.
    try:
        edition, _version = saves.before_launch(settings)
    except Exception as exc:
        edition = None
        warn(f"Your worlds and settings could not be backed up before this "
             f"launch ({type(exc).__name__}: {exc}).")
    # Server resource packs left behind by newer versions of themselves: the
    # prefix's Temp is never cleaned under Wine. The game is not running yet.
    try:
        removed, freed = packcache.prune(active_prefix())
        if removed:
            info(f"Removed {removed} outdated server resource pack "
                 f"version{'s' if removed != 1 else ''} "
                 f"({freed / 2 ** 20:.0f} MB) from the game's cache.")
    except Exception as exc:
        warn(f"The game's resource pack cache could not be tidied "
             f"({type(exc).__name__}: {exc}).")
    # Up to 3.0.0 the launcher switched the game's own Max Framerate off for
    # each session and put it back afterwards. One that never came back --
    # the launcher was killed, the machine went down -- goes back now, so
    # the game starts with the player's limit and shows it (#314, #202).
    restore_game_frame_limits(prefix_idle=True)
    snapshot_game_options()
    # The Servers tab is read from disk at startup, so the servers this
    # launcher ships with have to be in the list before the game opens it.
    seed_default_servers(prefix_idle=True)
    # The account travelled into the prefix before this was called, so the
    # game signs itself in; the in-game button reaches a sign-in the
    # engine does not implement and only ever fails (#227/#228).
    info("Starting Minecraft … your account is already linked; "
         "join your server from the Servers tab."
         if msa_signed_in() and xbl_sign_in_enabled(settings) else
         "Starting Minecraft …")
    return edition


def _session_backend(env, use_gamescope):
    """How this session's game reaches the screen (bol.instances)."""
    if use_gamescope:
        return instances.BACKEND_GAMESCOPE
    if env.get("PROTON_ENABLE_WAYLAND") == "1":
        return instances.BACKEND_WAYLAND
    return instances.BACKEND_X11


class _InstanceSession:
    """This session's entry in the list of running games, while it lasts."""

    def __init__(self, record=None, keeper=None):
        self.record = record
        self.keeper = keeper

    def close(self):
        if self.keeper is not None:
            self.keeper.stop()
        if self.record is not None:
            instances.unregister(self.record.id)


def _open_instance(proc, env, exe, game_dir, edition_entry, title, hidden,
                   use_gamescope, prefix=None, version=None):
    """Record the game that has just started, and keep it hidden if asked.

    Never fails a launch: the list is for the launcher's windows and the
    command line, and the game runs without it.
    """
    try:
        profile = current_profile_info()
        backend = _session_backend(env, use_gamescope)
        record = instances.register(
            profile=profile.get("name") or "Default",
            slug=profile.get("slug") or "default",
            home=DATA, prefix=prefix or active_prefix(), game_pid=proc.pid,
            title=title, edition=(edition_entry or {}).get("id") or "",
            version=version or build_version(game_dir) or "",
            game_dir=game_dir,
            hidden=hidden, backend=backend,
            display=env.get("DISPLAY") or "",
            wm_class=Path(exe).name.lower())
    except Exception as error:
        warn("This session could not be added to the list of running "
             "instances (%s); the game itself is not affected."
             % type(error).__name__)
        return _InstanceSession()
    if hidden and not record.can_hide:
        warn("This instance was asked to start hidden, but its window cannot "
             "be hidden: " + (
                 "it runs inside its own gamescope."
                 if backend == instances.BACKEND_GAMESCOPE else
                 "it draws through Wine's Wayland driver. Use the X11 input "
                 "backend (the default) for hidden instances."
                 if backend == instances.BACKEND_WAYLAND else
                 "there is no X display."))
    elif hidden:
        info("This instance runs hidden: its window stays off the screen "
             f"until it is shown from the Profiles page or with "
             f"'instances show {record.id}'.")
    keeper = instances.WindowKeeper(record.id)
    keeper.start()
    return _InstanceSession(record, keeper)


# How long after its start a UWP build's crash counts as one at start.
_UWP_START_CRASH_S = 60


def _launch_uwp(lock_fds, edition_entry, gd, exe, on_started=None,
                hidden=False, editor=False, notices=None):
    """A UWP build (#387): wine-uwp's own launcher, in the profile's
    wine-uwp prefix.

    Nothing of the GDK session applies -- its engine and prefix, the Xbox
    pre-auth, the patches to the game's files. What does is kept: the Store's
    word on the copy, the GPU safety record, the handling of a stop request,
    the list of running instances.
    """
    title = edition_entry["name"]
    if editor:
        die("Bedrock Editor is part of the GDK builds of Minecraft for "
            "Windows, not of the UWP ones.")
    # wine-uwp grants every app a full licence: this is the one check that
    # the copy is the player's own, and it is asked at every start. What the
    # Store answers is a licence that lapses within the minute it is given
    # (#308), so there is nothing to keep from one start to the next; it is
    # asked while the prefix is readied, and the game starts only on a yes.
    pool = concurrent.futures.ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="uwp-licence")
    try:
        owned = pool.submit(uwp.require_ownership, edition_entry)
    finally:
        pool.shutdown(wait=False)
    if uwp.check_ready():
        # Nothing is downloaded for a copy the account does not own.
        owned.result()
        uwp.prepare()
    retire_idle_current_boot_marker()
    require_safe_graphics_session()
    s = load_settings()
    diag = (s.get("diagnostics", False) or os.environ.get("BOL_DIAG") == "1")
    argv, env, cwd = uwp.launch_command(
        gd, debug="err+all,fixme+all,+storecontext,+loaddll" if diag else None)
    apply_custom_env(env, s.get("custom_env") or "")
    _warn_custom_env_overrides(s.get("custom_env") or "")
    mangohud.hide_unreadable_power(env, s)
    _keep_system_data_dirs(env)
    # After the custom environment, where the player can keep such a layer.
    vklayers.quiet_broken_layers(env, s.get("custom_env") or "")
    # After the custom environment, where a driver list is usually typed: one
    # naming files that are not here gives the game no Vulkan driver (#333).
    _drop_missing_driver_files(env)
    info(f"Starting {title} {mc_version_str(Path(gd)) or ''} on wine-uwp …"
         .replace("  ", " "))
    uwp.link_d3d_runtime(gd)
    uwp.before_launch(env)
    owned.result()
    if hasattr(lock_fds, "share"):
        lock_fds.share()
    prefix = uwp.prefix_dir()
    glog = _open_game_log()
    # Which launcher and which Wine, before the game's own output: what a
    # report reads to leave proton.log, another launch's, aside (#423).
    glog.write(_game_log_preamble(
        engine=f"{UWP_ENGINE_LINE} {uwp.WINE_UWP_TAG}, {title} "
               f"{mc_version_str(Path(gd)) or ''}".rstrip()))
    glog.flush()
    rc = None
    started = None
    gpu_marker_token = None
    game_returned = False
    instance = _InstanceSession()
    presence = discord.Session()
    try:
        supervision.begin_session()
        gpu_marker_token = arm_gpu_launch()
        try:
            if supervision.stop_requested_for() is not None:
                raise BolError("The launcher was asked to stop before "
                               "Minecraft started.")
            popen_options = {"env": env, "cwd": cwd, "stdout": glog,
                             "stderr": subprocess.STDOUT}
            if lock_fds:
                popen_options["pass_fds"] = tuple(lock_fds)
            proc = subprocess.Popen(argv, **popen_options)
        except Exception:
            try:
                if not disarm_gpu_launch(gpu_marker_token):
                    warn("The game process could not be started and its GPU "
                         "safety marker could not be cleared. Close the "
                         "launcher, then inspect the marker with Doctor.")
            except Exception as marker_error:
                warn("The game process could not be started and clearing its "
                     "GPU safety marker failed (%s)." %
                     type(marker_error).__name__)
            raise
        instance = _open_instance(proc, env, exe, gd, edition_entry, title,
                                  hidden, False, prefix=prefix,
                                  version=mc_version_str(Path(gd)))
        sessionkeeper.start(proc, prefix)
        if on_started is not None:
            try:
                on_started()
            except Exception as hook_error:
                warn("The launcher could not step aside for the game window "
                     "(%s)." % type(hook_error).__name__)
        started = time.time()
        presence = discord.start_session(
            s, started_at=started, edition=edition_entry,
            version=mc_version_str(Path(gd)), exe_name=Path(exe).name,
            game_proc=proc)
        announced = stop_announced = False
        tag_desktop_identity = _desktop_identity_tagger(
            env, exe, edition_entry)
        while True:
            try:
                rc = proc.wait(timeout=1)
                game_returned = True
                break
            except subprocess.TimeoutExpired:
                if tag_desktop_identity is not None and tag_desktop_identity():
                    tag_desktop_identity = None
                waited = supervision.stop_requested_for()
                if waited is not None:
                    if not stop_announced:
                        stop_announced = True
                        _record_stop_request(gpu_marker_token)
                        warn("The launcher was asked to stop while Minecraft "
                             "runs. Waiting up to "
                             f"{supervision.STOP_GRACE_S} s for the game to "
                             "close, so its GPU safety record can be "
                             "cleared.")
                    if waited >= supervision.STOP_GRACE_S:
                        warn("Minecraft did not close within "
                             f"{supervision.STOP_GRACE_S} s of the stop "
                             "request. Its GPU safety record stays, noted "
                             "as ended by that request, so the next PLAY "
                             "clears it once no graphics-driver fault "
                             "shows.")
                        break
                    continue
                if not announced and time.time() - started > 8:
                    announced = True
                    ok(f"{title} is running — close the game window to come "
                       "back here.")
    finally:
        instance.close()
        presence.stop(timeout=0 if supervision.stop_requested_for()
                      is not None else 3.0)
        if game_returned and gpu_marker_token:
            try:
                mark_gpu_wrapper_returned(gpu_marker_token)
            except Exception as marker_error:
                warn("Minecraft returned, but recording its GPU-marker phase "
                     "failed (%s)." % type(marker_error).__name__)
            # The prefix is this game's alone: what is left in it once the
            # game has gone (explorer, the CoreMessaging service) would only
            # trip the next start, as wine-uwp's run.sh notes.
            idle = _prefix_stably_idle_after_wrapper(prefix=prefix)
            if not idle:
                uwp.stop_prefix(prefix)
                idle = _prefix_stably_idle_after_wrapper(prefix=prefix)
            if not idle:
                warn("Minecraft returned while Wine processes still use its "
                     "prefix. The GPU safety marker was kept; force-stop "
                     "them and check the driver before acknowledging it.")
            elif not disarm_gpu_launch(gpu_marker_token):
                warn("Minecraft returned, but its GPU safety marker could not "
                     f"be cleared. Run '{acknowledge_gpu_crash_command()}' "
                     "after checking the driver.")
        glog.close()
    ok(f"Game closed (exit {rc}).")
    # Gone within its first minute on a fault of its own (#441): nothing else
    # tells the player why the window never showed.
    if (game_returned and rc and started is not None
            and time.time() - started < _UWP_START_CRASH_S
            and uwp.game_faulted(LOGS / "minecraft.log")):
        notice = uwp.start_crash_notice(mc_version_str(Path(gd)))
        warn(notice)
        if notices is not None:
            notices.append(notice)
    return rc


def _gamescope_source(settings):
    """Where gamescope's options came from, named as the player gave them,
    and how to take them back: the field in Settings goes before
    BOL_GAMESCOPE, so a warning about one named the other."""
    if (settings or {}).get("gamescope"):
        field = "the Gamescope arguments field in Settings ▸ Advanced"
        return field, "empty " + field
    return "BOL_GAMESCOPE", "turn off BOL_GAMESCOPE"


def _launch_once(lock_fds=(), on_started=None, notices=None, editor=False,
                 hidden=False, legacy=None):
    """One launch of the game, from its preparation to its end.

    ``legacy`` is the NoGpuForDxvk the launch before this one ended on: the
    game starts on the Legacy renderer, where the player left the choice to
    the launcher. It is raised again if the game was stopped in between.
    """
    kills = prefix_mod.kill_requests
    s = load_settings()
    edition_entry, gd, game_exe = _selected_game(s)
    if not gd or game_exe is None:
        die("No game — choose a Minecraft version first.")
    if uwp.is_uwp(edition_entry):
        return _launch_uwp(lock_fds, edition_entry, gd, game_exe,
                           on_started=on_started, hidden=hidden,
                           editor=editor, notices=notices)
    # Everything the launcher does to Minecraft itself -- its options.txt,
    # its HBUI, LeviLamina, the Editor, the server list, world backups, the
    # PlayFab pre-auth, Xbox presence under Minecraft's title -- is Bedrock's.
    # Another title of the family gets the engine, the prefix, the GPU and
    # input setup, and nothing else.
    bedrock = is_bedrock(edition_entry)
    title = "Minecraft" if bedrock else edition_entry["name"]
    if editor and not bedrock:
        die(f"Bedrock Editor is part of Minecraft for Windows, not of "
            f"{title}.")
    # Minecraft Dungeons II's package names Unreal's bootstrap, which cannot
    # start a game the Store keeps encrypted (#501): the game is started the
    # way the bootstrap would have started it.
    boot_args = []
    unreal = unreal_game(gd, game_exe)
    if unreal:
        bootstrap = game_exe.name
        game_exe, boot_args = unreal
        info(f"Starting {game_exe.name} itself: Unreal's {bootstrap} cannot "
             "start it while the Microsoft Store keeps it encrypted.")
    # Other profiles may be playing (bol.prefix.SessionLocks). The engine
    # they run on, and the build's own files when one of them runs this very
    # build, are then used as they are instead of being written to.
    joined = not getattr(lock_fds, "sole", True)
    engine_in_use = joined
    if not proton_path():
        # This profile was never set up: it was made, or its settings were
        # lost, since the last setup, and a launch beside other games, from a
        # shortcut or from a terminal goes through none (#551).
        if custom_proton():
            die("The game engine folder chosen for this launcher is not set "
                "up. Run 'bedrock-on-linux setup' once.")
        if joined:
            engine_in_use = use_engine_on_disk() is not None
        ensure_umu()
    build_in_use = joined and instances.game_dir_in_use(gd, exclude_home=DATA)
    if build_in_use:
        info("Another profile is running this build: its game files are "
             "used as that session prepared them (mods, title screen).")
    # Engine preparation is GPU-free and may repair state from an older build.
    if engine_in_use:
        _prepare_launch_engine(engine_in_use=True)
    else:
        # With none installed, no game runs on it: it is installed now.
        _prepare_launch_engine()
    # GPU-free advisory: an Intel dGPU on i915 cannot expose the DGC the
    # menu needs; warn before the cryptic page fault instead of after it.
    _warn_if_dgc_unavailable()
    # Same idea for the synchronization fast path: name the cause of the
    # "runs on one thread" stutter before the game starts, not after.
    _warn_if_inproc_sync_unavailable(s)
    # And for the causes that are not the engine at all: no memory left, no
    # disk left, windowed vsync, a render distance past the main thread.
    _warn_if_performance_degraded(settings=s)
    # And for the desktop options that keep Left Ctrl or the middle mouse
    # button from the game.
    _warn_if_ctrl_key_taken(engine=proton_path())
    _warn_if_middle_button_held_back()
    # Only completed, idle wrappers can retire a current-boot marker.
    retire_idle_current_boot_marker()
    require_safe_graphics_session()

    xbox_live = uses_xbox_live(gd)
    # Turned off in Settings ▸ Accounts (#531): Minecraft starts signed out,
    # exactly as with no account linked, while that account still downloads
    # and licenses it.
    xbox_live_off = bool(xbox_live and bedrock and not xbl_sign_in_enabled(s))
    app_id = msa_app_id(gd) if xbox_live else None
    account, account_epoch = msa_session_snapshot()
    # Nothing of the Xbox account goes near a game that does not use it: no
    # token in its prefix, no Xbox pre-auth, no presence (#351).
    tok = (account.get("refresh_token")
           if xbox_live and not xbox_live_off else None)
    # The token refresh is a round trip to Microsoft that nothing below needs
    # until the Xbox pre-auth: it runs while the prefix is prepared.
    refresh = _start_msa_refresh(tok, client_id=app_id)
    try:
        # The ARM engine that cannot create the prefix gives way to the
        # x86-64 one (#455), prepared as the first one was.
        if not boot_prefix_or_x86(
                lambda: _prepare_launch_engine(engine_in_use=engine_in_use),
                boot=boot_prefix,
                engine=lambda: managed_engine(proton_path())):
            die(boot_failure_message("Minecraft was not started"),
                fixable=prefix_mod.LAST_BOOT_FIXABLE)
        wine_apply_winegdk_prereqs()
        crashdump.prepare(active_prefix())
        _install_cryptbase_in_prefix()
        try:
            if uses_gameinput(gd):
                install_gameinput(active_prefix(), Path(gd))
        except Exception as e:
            warn(f"GameInput check failed ({e}) — continuing.")
        try:
            keep_non_controllers_off_hidraw(active_prefix())
            playstation_pads_through_sdl(active_prefix())
        except Exception as e:
            warn(f"HID device check failed ({e}); continuing.")
    finally:
        # Collected even when a step above failed: Microsoft may already have
        # handed out a new refresh token, and it must not be dropped.
        fresh, tok, refresh_unreachable, refresh_failure = \
            _finish_msa_refresh(refresh, tok, account_epoch)
    # Xbox Live is required for Realms, servers, the Marketplace and Friends —
    # never for the game itself. Neither a missing account nor an unreachable
    # Xbox Live may keep single-player and LAN worlds from starting (#160).
    online = False
    # What minecraft.log says about it, and why a linked account went without.
    xbox_signin = None
    xbox_failure = None
    if not xbox_live:
        info(EDUCATION_SIGNIN_NOTICE)
    elif not tok:
        # ASCII: minecraft.log is written in the locale's encoding.
        xbox_signin = ("turned off in Settings > Accounts, so the game "
                       "starts signed out." if xbox_live_off else
                       "no Microsoft account is linked for online play, so "
                       "the game starts signed out.")
        # A token from before #386 can still sit in the prefix, and without a
        # pre-auth the engine's XUser would refresh it on its own: "no
        # account" has to mean offline mode, so it goes. So does the linked
        # account's own, when Xbox Live is turned off: the next launch with
        # it on writes it back.
        try:
            wine_reg_remove_refresh_token()
        except Exception as e:
            warn(f"Could not clear an old Microsoft token from the Wine "
                 f"prefix ({e}); continuing.")
        if xbox_live_off:
            # A choice, not a fault: told, never warned about.
            info(_XBOX_LIVE_OFF_NOTICE)
        elif msa_signed_out_by_update():
            # Signed in yesterday: "no account is linked" would read as the
            # launcher having lost it (#396).
            warn("The Microsoft account an earlier version of the launcher "
                 "linked has to sign in again, because Xbox Live now signs "
                 "in another way, so Minecraft starts in "
                 + _OFFLINE_MODE_NOTICE + " Use 'Sign in' to link it again."
                 if bedrock else
                 "The Microsoft account an earlier version of the launcher "
                 f"linked has to sign in again, so {title} cannot sign in to "
                 "Xbox Live. Use 'Sign in' to link it again.")
        else:
            warn("No Microsoft account is linked, so Minecraft starts in "
                 + _OFFLINE_MODE_NOTICE + " Use 'Sign in' to add one."
                 if bedrock else
                 f"No Microsoft account is linked, so {title} cannot sign in "
                 "to Xbox Live. Use 'Sign in' to add one.")
    elif not bedrock:
        if not wine_reg_set_refresh_token(tok):
            die("Could not write the Microsoft login token into the Wine "
                "prefix. The offline registry was left unchanged; use Repair "
                "and try again.")
        ensure_login_deps()
        online = xbl_preauth((fresh or {}).get("access_token") or "",
                             account_epoch,
                             refresh_unreachable=refresh_unreachable,
                             device_rps=(fresh or {}).get("device_rps"),
                             client_id=app_id,
                             require_bedrock_audiences=False)
    else:
        if not wine_reg_set_refresh_token(tok):
            die("Could not write the Microsoft login token into the Wine "
                "prefix. The offline registry was left unchanged; use Repair "
                "and try again.")
        ensure_login_deps()
        online = xbl_preauth((fresh or {}).get("access_token") or "",
                             account_epoch,
                             refresh_unreachable=refresh_unreachable,
                             device_rps=(fresh or {}).get("device_rps"),
                             client_id=app_id)
        if online:
            xbox_signin = _prepared_session_line()
        else:
            xbox_failure = XboxSigninFailure.current()
            xbox_signin = (
                "session NOT prepared" + xbox_failure.where() + ". "
                + xbox_failure.detail
                + (f" The token refresh failed: {refresh_failure}."
                   if refresh_failure else "")
                + " The game shows this as " + GAME_SIGNIN_ERROR + ".")
            warn(
                "Could not prepare a complete Xbox Live multiplayer session"
                + xbox_failure.where() + ". "
                + xbox_failure.detail
                + " Minecraft starts in " + _OFFLINE_MODE_NOTICE
                + " In the game this shows as " + GAME_SIGNIN_ERROR + "."
            )
    exe = str(CONTENT / game_exe.relative_to(gd))
    # A Microsoft Store package keeps the executable encrypted at rest, so
    # there is no PE header on disk to edit and no image for Wine to open. Both
    # are handled after Xodus decrypts it into anonymous memory, below.
    encrypted_exe = xodus.exe_is_encrypted(Path(exe))
    # The 16 MB stack reserve (#27) is for Minecraft's own executable, which
    # Education's plaintext one is too; another title keeps its own, and one
    # that checks itself refuses to start with an edited header (#383).
    minecraft_exe = bedrock or edition_title(edition_entry) == "education"
    if not build_in_use and not encrypted_exe and minecraft_exe:
        bump_stack_reserve(Path(exe))
    if bedrock and not build_in_use:
        # Bedrock's own title screen; Education's sign-in button is the only
        # way into that game, and its menus are not Bedrock's.
        hide_signin_button(Path(gd))
        # Linux splashes on the title screen, partner servers under Featured
        # Servers: re-applied each launch, since a game update brings the
        # vanilla files back.
        apply_branding(Path(gd), s)
    cmd, env = proton_umu_cmd(exe)
    # Required by the menu's indirect root-CBV updates (#27/#29/#30).
    _require_vkd3d_config(env, "force_raw_va_cbv")
    _configure_ray_tracing(env, s)
    diag = s.get("diagnostics", False) or os.environ.get("BOL_DIAG") == "1"
    xlog = os.environ.get("BOL_XCURL_LOG")
    if xlog == "1" or (xlog is None and diag):
        env["XCURL_LOG"] = "1"
    # Achievements are graded by Xbox Live from the events the game writes;
    # the engine records them and the session forwards them (#152).
    event_title = gameevents.prepare(env, s, gd, online)
    # Dungeons and Dungeons II have Microsoft confirm to their own services
    # that the account owns them; the engine leaves that question to the
    # launcher.
    store = storebroker.prepare(env, edition_entry, online)
    if is_unreal_game(gd, game_exe):
        # The runtime otherwise takes the game's main thread into COM's
        # multithreaded apartment before Unreal makes it single-threaded,
        # and Unreal's text input then has no Text Services: #541's log has
        # that for Minecraft Dungeons, and Dungeons II quits over it. Read by
        # engines built with xgameruntime patch 0033; the others ignore it.
        env["WINEGDK_TITLE_APARTMENT"] = "keep"
    if edition_title(edition_entry) == "dungeons2":
        # It makes some of its Windows system calls without ntdll.dll, and
        # Linux took them for its own: every start ended on a page the game
        # had not been given (#537, #555). Read by engines built with ntdll
        # patch 0036; the others ignore it.
        env["WINEGDK_DIRECT_SYSCALLS"] = "1"
        # What it needs of the runtime to go online, which Bedrock has always
        # done without and is not to notice: its saves, the event that tells
        # who is signed in, the multiplayer port, a token that names the
        # device. It signs in to PlayFab and Minecraft's services with tokens
        # for their public audiences, not Bedrock's own. Read by engines built
        # with xgameruntime patches 0044 to 0049; the others ignore it.
        env["WINEGDK_TITLE_SERVICES"] = "1"
        env["WINEGDK_PLAYFAB_RP"] = "http://playfab.xboxlive.com/"
        env["WINEGDK_MINECRAFT_SERVICES_RP"] = \
            "rp://api.minecraftservices.com/"
    # Disable incompatible VR/AGS paths; retain native cryptbase with fallback.
    overrides = ["cryptbase=n,b", "vrclient=", "vrclient_x64=", "openvr_api=",
                 "wineopenxr=", "amd_ags_x64="]
    # Wine's builtin GameInput steals the game's mouse from a client that
    # loads it (#281, #359); the native redist does the game's input.
    gameinput_override = builtin_gameinput_override(active_prefix())
    if gameinput_override:
        overrides.append(gameinput_override)
    if not custom_proton() and not _community_engine_in_use():
        # The managed engine ships no Wine Mono (native24): nothing it runs
        # is .NET, and a stray load of the CLR would otherwise open Wine's
        # "install Mono" dialog in front of the game instead of failing.
        # GDK-Proton-CachyOS ships it.
        overrides.append("mscoree=")
    cur = os.environ.get("WINEDLLOVERRIDES", "")
    if cur:
        overrides.append(cur)
    env["WINEDLLOVERRIDES"] = ";".join(overrides)
    # LeviLamina, when this build has it and mods are on: its loader goes in
    # front of the game, or comes out when they are off (bol.mods).
    if bedrock and build_in_use:
        mods.join_launch(Path(gd), env)
    elif bedrock:
        mods.prepare_launch(Path(gd), env)
    # WindowsAppRuntime framework MSIX cannot install under Wine.
    env["MICROSOFT_WINDOWSAPPRUNTIME_BOOTSTRAP_INITIALIZE_SHOWUI"] = "0"
    env["MICROSOFT_WINDOWSAPPRUNTIME_BOOTSTRAP_INITIALIZE_FAILFAST"] = "0"
    env["MICROSOFT_WINDOWSAPPRUNTIME_DEPLOYMENT_INITIALIZE_ONERRORSHOWUI"] = "0"
    # Do NOT set GNUTLS_SYSTEM_PRIORITY_FILE. A previous workaround pointed it
    # at a "[priorities]\nSYSTEM = NORMAL:-VERS-TLS1.3:%COMPAT" file to force
    # TLS 1.2, but inside the Flatpak it does the opposite: the runtime's
    # GnuTLS default priority is not "@SYSTEM", so the file's SYSTEM override
    # never applies, while the mere presence of the variable makes Wine's
    # secur32 (set_priority in schannel_gnutls.c) skip its own version-capped
    # priority string and use raw GnuTLS defaults — negotiating TLS 1.3, which
    # this Wine's schannel does not support. Result: every in-game WinHTTP TLS
    # connection to Xbox/Azure edges died post-handshake (0x2746 resets /
    # 0x80090304 fatal alerts), the XSAPI RTA WebSocket could never connect,
    # MPSD session writes lacked the required "connection" member, and Friends
    # worlds failed with the misleading "world is full" error (issue #48).
    # Wine's own schannel priority already caps at TLS 1.2, achieving what the
    # workaround intended. Verified with tools/winhttp-rta-probe.c: with the
    # variable set, 58/66 probes fail (rta.xboxlive.com 100%); without it,
    # 66/66 succeed.
    env.pop("GNUTLS_SYSTEM_PRIORITY_FILE", None)
    env.pop("GNUTLS_SYSTEM_PRIORITY_FAIL_ON_INVALID", None)
    preauth = DATA / "winegdk-preauth" / "device.json"
    # Only a payload pre-auth just vouched for is handed to the engine: an
    # expired or account-mismatched one would send it chasing a sign-in that
    # cannot complete instead of settling into offline mode.
    if online and preauth.exists():
        env["WINEGDK_PREAUTH_DEVICE"] = "Z:" + str(preauth).replace("/", "\\")
    rp = s.get("xsts_rp") if bedrock else None
    if rp:
        host = s.get("xsts_rp_host") or "b980a380.minecraft.playfabapi.com"
        san = "".join(c.upper() if c.isalnum() else "_" for c in host)
        env["WINEGDK_XSTS_RP_" + san] = rp
        info(f"XSTS relying party override [{host}] = {rp}")
    if not account_epoch_is_current(account_epoch):
        die("The Microsoft account changed during launch. Minecraft was not "
            "started; click PLAY again with the current account.")
    wl = os.environ.get("WAYLAND_DISPLAY")
    disp = {**os.environ,
            **custom_env_map(s.get("custom_env") or "")}.get("DISPLAY")
    backend = (os.environ.get("BOL_INPUT")
               or s.get("input_backend") or "auto").lower()
    if backend == "auto":
        backend = "x11"
    gs_opt = s.get("gamescope") or os.environ.get("BOL_GAMESCOPE")
    gs_source, gs_undo = _gamescope_source(s)
    want_gamescope = bool(gs_opt) and \
        gs_opt.lower() not in ("0", "no", "off", "false")
    use_gamescope = want_gamescope and bool(shutil.which("gamescope"))
    if use_gamescope:
        backend = "x11"
    elif want_gamescope and not shutil.which("gamescope"):
        warn(f"{gs_source[:1].upper()}{gs_source[1:]} asks for gamescope, "
             "which isn't installed — ignored.")
    # The gamescope the launcher starts is an X display of its own.
    backend = _resolve_input_backend(backend, bool(wl), proton_path(),
                                     x_display=bool(disp) or use_gamescope)
    automatic_legacy = _automatic_legacy(
        s, None if legacy is None else lambda _settings: str(legacy))
    _configure_runtime_compat(
        env, s, backend, bool(wl), diagnostics=diag,
        automatic_legacy=automatic_legacy,
    )
    if not bedrock and not diag and not custom_proton():
        env["WINEDEBUG"] += "," + _GAMING_RUNTIME_CHANNEL
    # The Advanced custom-environment field is applied at the end of this
    # function, far too late to be read here, so overlay it explicitly: it is
    # where BOL_FRAME_RATE is documented, and the supported way to set it.
    # The limiter takes over Minecraft's own Max Framerate, read from its
    # options.txt; another title has no such file, and its own setting.
    if bedrock:
        _configure_frame_rate_limit(
            env, s, active_prefix(),
            environ={**os.environ,
                     **custom_env_map(s.get("custom_env") or "")},
            xwayland=_draws_through_xwayland(backend, wl, use_gamescope),
            winewayland=backend == "wayland" and bool(wl))
        _let_late_frames_overlap(
            env, s, environ={**os.environ,
                             **custom_env_map(s.get("custom_env") or "")})
    _configure_graphics_cache(env, managed_engine=not custom_proton(),
                              community=_community_engine_in_use())
    _configure_gpu(env, s, environ={**os.environ,
                                    **custom_env_map(s.get("custom_env") or "")})
    # Before the custom environment, which keeps the last word on RADV_DEBUG.
    _configure_radv_guard(env, environ={
        **os.environ, **custom_env_map(s.get("custom_env") or "")})
    window_note = _game_window_note(backend, wl, disp, use_gamescope)
    if window_note:
        info(window_note)
    if backend == "wayland" and wl:
        env["PROTON_ENABLE_WAYLAND"] = "1"
        env["WAYLAND_DISPLAY"] = wl
        xrd = os.environ.get("XDG_RUNTIME_DIR")
        if xrd:
            env["XDG_RUNTIME_DIR"] = xrd
        env.pop("DISPLAY", None)
        mon = (os.environ.get("BOL_WAYLAND_MONITOR")
               or os.environ.get("WAYLANDDRV_PRIMARY_MONITOR"))
        if mon:
            env["WAYLANDDRV_PRIMARY_MONITOR"] = mon
        # Not where Wayland is all there is: nobody chose it there.
        if disp:
            warn("winewayland is experimental. If it can't open a window no "
                 "automatic GPU relaunch is attempted; to help winewayland "
                 "connect first try BOL_WAYLAND_MONITOR=<output> (e.g. "
                 "eDP-1).")
    else:
        if backend == "wayland":
            warn("The game window was set to Wayland, but no WAYLAND_DISPLAY "
                 "was found — using X11.")
        if disp:
            env["DISPLAY"] = disp
            for cand in (os.environ.get("XAUTHORITY"), str(HOME / ".Xauthority"),
                         f"/run/user/{os.getuid()}/.mutter-Xwaylandauth.0"):
                if cand and Path(cand).exists():
                    env["XAUTHORITY"] = cand
                    break
        elif wl and not use_gamescope:
            # Only an engine without a usable Wayland driver gets here.
            warn("Wayland session without X DISPLAY — install XWayland.")
    game_args = boot_args + ([EDITOR_URI] if editor else [])
    if editor:
        info("Opening Bedrock Editor instead of the game.")
    if encrypted_exe:
        # Must wrap before gamescope: gamescope has to stay outermost so it
        # owns the compositor the game renders into.
        cmd = xodus.wrap_encrypted_launch(cmd, Path(gd), DATA / "run", env=env,
                                          game_args=game_args,
                                          raise_stack_reserve=minecraft_exe)
    else:
        # The session ends on the game's own exit status, not start.exe's
        # (#486).
        cmd = wait_for_game(cmd, exe, env) + game_args
    gs_argv = []
    if use_gamescope:
        if gs_opt and not env_flag(gs_opt):
            gs_argv = ["gamescope"] + shlex.split(gs_opt)
        else:
            gs_argv = ["gamescope", "-f"]
            wh = _screen_wh()
            if wh:
                gs_argv += ["-W", wh[0], "-H", wh[1], "-w", wh[0], "-h", wh[1]]
        cmd = gs_argv + ["--"] + cmd
        info(f"Using gamescope, as {gs_source} asks.")
    if not account_epoch_is_current(account_epoch):
        die("The Microsoft account changed before the game process started. "
            "Minecraft was not started; click PLAY again.")
    apply_custom_env(env, s.get("custom_env") or "")
    _warn_custom_env_overrides(s.get("custom_env") or "")
    # After the custom environment, where MANGOHUD=1 is usually set (#395).
    mangohud.hide_unreadable_power(env, s, gamescope=gs_argv)
    _keep_system_data_dirs(env)
    # After the custom environment, where the player can keep such a layer:
    # a broken implicit Vulkan layer kills the game at start (#461).
    vklayers.quiet_broken_layers(env, s.get("custom_env") or "")
    # After the custom environment, where a driver list is usually typed: one
    # naming files that are not here gives the game no Vulkan driver (#333).
    _drop_missing_driver_files(env)
    # After the custom environment, which can change LANG or keep
    # pressure-vessel's own locale generation: a host without en_US.UTF-8 or
    # without the player's locale gets the copy built at the first launch,
    # instead of 3 to 6 seconds of locale generation at every one.
    # The kept copy is built in Steam Linux Runtime 3, which the ARM64EC
    # engine does not run in: started directly it has no pressure-vessel,
    # and through umu its runtime is SLR 4 arm64, whose glibc differs. The
    # same goes for GDK-Proton-CachyOS, which runs in SLR 4.
    launch_engine = managed_engine(proton_path())
    if launch_engine is None or not (launch_engine.arch == engine_arch.ARM64EC
                                     or launch_engine.community):
        slr_locales.configure(env)
    # Outermost of all, so the scope holds everything above it, gamescope
    # included; and after the custom environment, where its opt-out lives.
    if joined:
        # The guard only makes sense where the game fits in RAM beside the
        # desktop (#314), and that was measured for one game, not several.
        info("Another instance is running: this one is left free to swap.")
    else:
        cmd = _keep_game_out_of_swap(cmd, env)
    # Prevent diagnosis from attributing stale Proton logs to this launch.
    _clear_previous_proton_logs()
    # After the custom environment, so a limit with decimals set there gets
    # through Proton as well; for every title, so a pace a Bedrock session
    # left in the prefix never reaches another one.
    _deliver_frame_rate_limit(env)
    edition = None
    if bedrock:
        edition = _prepare_bedrock_session(s)
    else:
        info(f"Starting {title} …")
    # Everything this session writes to the shared game and engine files is
    # written: other profiles may start beside it from here on.
    if hasattr(lock_fds, "share"):
        lock_fds.share()
    glog = _open_game_log()
    # Flushed now: the game writes to the same file through its own
    # descriptor, and a buffered preamble would land after its output.
    glog.write(_game_log_preamble(xbox_signin,
                                  engine=_engine_line(launch_engine),
                                  legacy=automatic_legacy))
    glog.flush()
    # Everything above that writes a settings file has written it by now, so
    # what is written after this is the game's.
    session_started = time.time()
    signed_out = False
    rc = None
    hits = []
    gpu_marker_token = None
    game_returned = False
    presence = discord.Session()
    xbl = xbl_presence.Session()
    game_events = gameevents.Forwarder()
    instance = _InstanceSession()
    try:
        # From here until the teardown below has dealt with the marker, a
        # SIGTERM or SIGHUP waits for the game instead of killing the
        # launcher on the spot. Powering off with Minecraft open did that:
        # the game closed two seconds later, but nothing was left to clear
        # its marker, and the next boot refused PLAY (bol/supervision.py).
        supervision.begin_session()
        # A hard reboot leaves this marker so the next launch fails closed.
        gpu_marker_token = arm_gpu_launch()
        try:
            if legacy is not None and legacy.overtaken():
                raise legacy
            if supervision.stop_requested_for() is not None:
                raise BolError("The launcher was asked to stop before "
                               "Minecraft started.")
            popen_options = {
                "env": env,
                "cwd": str(CONTENT),
                "stdout": glog,
                "stderr": subprocess.STDOUT,
            }
            if lock_fds:
                # Keep both launch locks alive in UMU if the Python launcher
                # is killed. UMU remains the game wrapper for the session.
                popen_options["pass_fds"] = tuple(lock_fds)
            proc = subprocess.Popen(cmd, **popen_options)
        except Exception:
            try:
                if not disarm_gpu_launch(gpu_marker_token):
                    warn("The game process could not be started and its GPU "
                         "safety marker could not be cleared. Close the "
                         "launcher, then inspect the marker with Doctor.")
            except Exception as marker_error:
                warn("The game process could not be started and clearing its "
                     "GPU safety marker failed (%s)." %
                     type(marker_error).__name__)
            raise
        # Before the hook below: a window that steps aside for the game may
        # look the session up straight away.
        instance = _open_instance(proc, env, exe, gd, edition_entry, title,
                                  hidden, use_gamescope)
        # In a Flatpak, for the launcher opened after this one has gone.
        sessionkeeper.start(proc, active_prefix())
        if on_started is not None:
            # The caller owns a window that may have to step aside for the
            # game's own; never let that bookkeeping abort a running launch.
            try:
                on_started()
            except Exception as hook_error:
                warn("The launcher could not step aside for the game window "
                     "(%s)." % type(hook_error).__name__)
        # Auto-injection belongs to the launch and not to whoever asked for
        # it: a direct-launch shortcut and Game Mode both come through
        # `bol play`, which has no GUI worker to hang the watcher off.
        try:
            if bedrock:
                _warn_injection_on_wined3d(s, env)
                start_auto_inject(s, lambda: proc.poll() is None)
        except Exception as inject_error:
            warn("Automatic DLL injection could not be started (%s)."
                 % type(inject_error).__name__)
        # Education's sign-in goes to Windows' account broker, which Wine
        # lacks, unless MSAL's flight for it is turned off in the game (#351).
        if edition_title(edition_entry) == "education":
            try:
                prefix = active_prefix()
                msal_flights.start(
                    exe, lambda: prefix_processes(prefix),
                    lambda: proc.poll() is None)
            except Exception as flight_error:
                warn("The Minecraft Education sign-in watcher could not be "
                     "started (%s)." % type(flight_error).__name__)
        # Started in fullscreen, the game keeps a frame the size of its
        # maximized window until it is resized once its menu is up (#283).
        try:
            if bedrock:
                fullscreen_fix.start(environ={
                    **os.environ,
                    **custom_env_map(s.get("custom_env") or "")})
        except Exception as nudge_error:
            warn("The fullscreen resize watcher could not be started (%s)."
                 % type(nudge_error).__name__)
        # In Wine's virtual desktop, minimizing the game leaves the desktop
        # on screen unless the launcher minimizes it too (#189). Gamescope
        # runs the game on an X server of its own, out of this one's reach.
        try:
            virtual_desktop.start(
                s, display=None if use_gamescope else env.get("DISPLAY"),
                edition=edition_entry)
        except Exception as bridge_error:
            warn("The virtual desktop bridge could not be started (%s)."
                 % type(bridge_error).__name__)
        started = time.time()
        # Say on Discord what is being played, for as long as it is played:
        # the launcher is found by word of mouth, and this is it saying its
        # own name. Settings turns it off, and it never affects the game.
        # Every title of the family gets it: Discord would otherwise print
        # its own "Playing Minecraft Dungeons" without the launcher's name.
        presence = discord.start_session(
            s, started_at=started, edition=edition_entry,
            version=(mc_version_str(Path(gd)) if bedrock else None)
            or build_version(gd),
            exe_name=Path(game_exe).name, game_proc=proc)
        # Tell Xbox Live the session is active and keep heartbeating it while
        # the game runs (#238, #243). Even with a title token (#386), GDK
        # XSAPI only posts Rich Presence on screen/world transitions and has
        # no heartbeat timer of its own (Windows' Game Bar PresenceWriter
        # heartbeats out of process); without this, Xbox Live decays the
        # account to Offline after ~6-7 minutes in one world. A bare
        # {"state": "active"} heartbeat preserves the game's Rich Presence
        # while resetting the service's timer.
        if online and bedrock:
            xbl = xbl_presence.start_session(s)
            xbl_presence.warn_if_unavailable(xbl, s)
        game_events = gameevents.start_session(event_title)
        store.start()
        announced = False
        # There is no window yet to give Steam's identity to, so this watches
        # for one on the same tick that waits on the game process rather than
        # adding a thread of its own.
        tag_game_window = None if use_gamescope else \
            _steam_game_window_tagger(env, exe)
        tag_desktop_identity = (
            None if use_gamescope or virtual_desktop.requested(s)
            else _desktop_identity_tagger(env, exe, edition_entry)
        )
        stop_announced = False
        # The game's WebView2 leaves an updater running that never exits
        # under Wine, and the wrapper waits for it: without this, closing
        # Minecraft does not end the session.
        reaper = LeftoverReaper(active_prefix())
        while True:
            try:
                rc = proc.wait(timeout=1)
                game_returned = True
                break
            except subprocess.TimeoutExpired:
                try:
                    reaper.tick()
                except Exception:
                    pass
                waited = supervision.stop_requested_for()
                if waited is not None:
                    # Asked to stop. Whatever asked usually stopped the game
                    # too, so it is about to return; see it do so, so its
                    # marker can be cleared below.
                    if not stop_announced:
                        stop_announced = True
                        _record_stop_request(gpu_marker_token)
                        warn("The launcher was asked to stop while Minecraft "
                             "runs. Waiting up to "
                             f"{supervision.STOP_GRACE_S} s for the game to "
                             "close, so its GPU safety record can be "
                             "cleared.")
                    if waited >= supervision.STOP_GRACE_S:
                        warn("Minecraft did not close within "
                             f"{supervision.STOP_GRACE_S} s of the stop "
                             "request. Its GPU safety record stays, noted "
                             "as ended by that request, so the next PLAY "
                             "clears it once no graphics-driver fault "
                             "shows.")
                        break
                    continue
                if tag_game_window is not None and tag_game_window():
                    tag_game_window = None
                if tag_desktop_identity is not None and tag_desktop_identity():
                    tag_desktop_identity = None
                if not announced and time.time() - started > 8:
                    announced = True
                    ok(f"{title} is running — close the game window to come "
                       "back here.")
    finally:
        instance.close()
        stopping = supervision.stop_requested_for() is not None
        # First: the teardown below can take a while, and nobody should be
        # left showing as in-game through it. When the launcher was asked to
        # stop, it has a shutdown's time budget and the network may already
        # be down: nothing waits here, and the record that matters is the
        # GPU marker below. All of them are daemon threads.
        if stopping:
            presence.stop(timeout=0)
        else:
            presence.stop()
        # "inactive" and the last game events go out while the rest tears
        # down: a slow Xbox Live held the launcher's window back for 5 s
        # each. A launcher that leaves first waits for them, each until its
        # own deadline: at its exit, or once a stop signal it held is
        # delivered (bol.supervision). Stopped with timeout=0, they were
        # cut off with the process at a shutdown.
        xbl.stop(background=True)
        gameevents.stop_session(game_events, background=True)
        store.stop()
        prefix_idle = None
        if game_returned and gpu_marker_token:
            try:
                wrapper_returned_recorded = mark_gpu_wrapper_returned(
                    gpu_marker_token)
            except Exception as marker_error:
                wrapper_returned_recorded = False
                warn("Minecraft returned, but recording its GPU-marker phase "
                     "failed (%s)." % type(marker_error).__name__)
            if not wrapper_returned_recorded:
                warn("Minecraft returned, but its GPU marker could not record "
                     "the completed wrapper phase. A failed teardown will "
                     "require explicit Doctor acknowledgement.")
            prefix_idle = _prefix_stably_idle_after_wrapper()
            if not prefix_idle:
                warn("The UMU wrapper returned while Wine/Minecraft processes "
                     "still appear live. The GPU safety marker was retained; "
                     "force-stop the remaining processes and inspect the "
                     "driver before acknowledging the incident.")
            elif not disarm_gpu_launch(gpu_marker_token):
                warn("Minecraft returned, but its GPU safety marker could not "
                     f"be cleared. Run '{acknowledge_gpu_crash_command()}' "
                     "after checking the driver.")
        glog.close()
        if game_returned:
            _record_exit_status(rc, time.time() - session_started)
        # All three rewrite the file Minecraft keeps its settings in, so none
        # may run while the game could still be saving to it (#175).
        if prefix_idle is None and stopping and not game_returned:
            # The game outlived the stop grace: it is still running, and
            # ten more seconds of scanning would only say so.
            prefix_idle = False
        if prefix_idle is None:
            prefix_idle = _prefix_stably_idle_after_wrapper()
        # Read before the lines below rewrite a settings file themselves.
        signed_out = bool(bedrock and tok and game_returned
                          and saves.ran_signed_out(edition, session_started))
        if bedrock:
            restore_truncated_game_options(prefix_idle=prefix_idle)
            patch_options(prefix_idle=prefix_idle)
            restore_game_frame_limits(prefix_idle=prefix_idle)
        logs = sorted(LOGS.glob("steam-*.log"),
                      key=lambda p: p.stat().st_mtime if p.exists() else 0)
        if logs:
            logs[-1].replace(LOGS / "proton.log")
            for old in logs[:-1]:
                old.unlink(missing_ok=True)
        if env.get("XCURL_LOG") == "1":
            _collect_xcurl_log(Path(gd))
        gpu_notice = None
        if game_returned:
            _collect_crash_record(session_started)
            # What the game really ran with: the custom environment may
            # have taken the guard's RADV_DEBUG away, or set its own.
            gpu_notice = _remember_gpu_loss(radvguard.guarded(env))
        ok(f"Game closed (exit {rc}).")
        session_notice = None
        if (xbox_failure is not None and game_returned
                and xbox_failure.worth_a_notice(signed_out)):
            # The game said only "Drowned"; the launcher knows why (#375).
            session_notice = xbox_failure.notice(signed_out)
        elif signed_out:
            # "My worlds stayed on the old version": a build that did not
            # sign in shows the signed-out profile, and nothing else says
            # where everything went.
            session_notice = saves.SIGNED_OUT_NOTICE
        if session_notice:
            warn(session_notice)
            if notices is not None:
                notices.append(session_notice)
        if gpu_notice:
            warn(gpu_notice)
            if notices is not None:
                notices.append(gpu_notice)
        # The build that ran: a log of its own that shows it without DLLs
        # of the game's own gets it downloaded again at the next PLAY
        # (#524), not only explained.
        hits = diagnose(launched=gd if game_returned else None)
    # Diagnose only; never reset or relaunch a GPU process automatically.
    # NoGpuForDxvk, below, is about a game that never had a GPU.
    broken = any("prefix broken" in h.lower() for h in hits)
    no_display = any("display unavailable" in h.lower() for h in hits)
    rng_abort = any("rng unresolved" in h.lower() for h in hits)
    wayland_attempt = env.get("PROTON_ENABLE_WAYLAND") == "1"
    if use_gamescope:
        try:
            with (LOGS / "minecraft.log").open(errors="ignore") as stream:
                head = stream.read(8000)
        except OSError:
            head = ""
        # umu's banner, or the proton script's own lines when the ARM64EC
        # engine ran it directly (bol.prefix._proton_direct_cmd).
        ran = "umu-launcher" in head or "Proton: " in head
        if broken or not ran:
            warn("gamescope could not present the game. Automatic relaunch is "
                 f"disabled for GPU safety; {gs_undo} and click PLAY once "
                 "after checking the logs.")
    if rng_abort:
        warn("The window failure came from the cryptbase RNG abort, not a broken "
             "prefix or GPU — relaunch (builtin cryptbase now provides "
             "RtlGenRandom).")
    elif wayland_attempt and broken and not disp:
        warn("winewayland could not open a window, and this session has no X "
             "display for XWayland. Try BOL_WAYLAND_MONITOR=<output> (e.g. "
             "eDP-1) or install XWayland, then click PLAY once.")
    elif wayland_attempt and broken:
        warn("winewayland could not open a window. Automatic XWayland relaunch "
             "is disabled for GPU safety; set BOL_INPUT=x11, then click PLAY "
             "once after checking the display.")
    elif broken and not no_display:
        warn("The Wine prefix may be broken. Automatic reset/relaunch is "
             "disabled for GPU safety; use the explicit Repair action, then "
             "click PLAY once.")
    # Microsoft refused the licence, so the game never started. As one line
    # among the diagnosis in a log the player does not have open, that left
    # the launcher looking as if PLAY had done nothing at all (#280): end the
    # launch as the failure it is, which the window shows in a dialog and a
    # launcher-free shortcut as a desktop notification.
    if LICENCE_REFUSED in hits:
        raise BolError(LICENCE_REFUSED)
    # Nor did it when its container could not be made (#567): PLAY had done
    # nothing at all, and only the log said why.
    stopped = container.launch_problem(LOGS / "minecraft.log")
    if stopped and stopped in hits:
        raise fixable(BolError(stopped))
    if LICENCE_UNREACHABLE in hits:
        raise BolError(LICENCE_UNREACHABLE)
    if STORE_SESSION_REFUSED in hits:
        # Microsoft failing reads like Microsoft refusing: an outage it
        # reports must not cost the player the sign-in (#543).
        outage = xboxstatus.outage_message()
        if outage:
            raise BolError(outage)
        # Signed out here, as the download does (xodus._raise_unretryable):
        # the player was told to sign out from an account menu that has no
        # such button for this account (#512). The sign-in PLAY offers for
        # a SessionRefused makes a new session, and PLAY then carries on.
        xodus._drop_refused_session()
        raise xodus.SessionRefused(store_session_signed_out())
    refused = next((h for h in hits
                    if h.startswith(LICENCE_SERVICE_REFUSED)), None)
    if refused:
        raise BolError(refused)
    # A prefix still busy keeps its GPU marker, and nothing starts over it.
    no_gpu = (_dxvk_had_no_gpu(s, env, rc)
              if game_returned and prefix_idle else None)
    if no_gpu:
        raise NoGpuForDxvk(no_gpu, rc, kills)
    return rc


def launch(on_started=None, notices=None, editor=False, hidden=False):
    """Run one guarded launch for each user action.

    A launch that ended before it had a game to show is made once more in
    two cases only: its licence request lost the network, or the default
    renderer had no graphics card (_retry_licence_once, _retry_on_legacy).

    ``on_started`` is called once the game process exists, before the wait on
    it. A launcher window uses it to get out of the game's way in a session
    that shows one window at a time. ``notices``, when given, is a list that
    collects what the session left the player to know, for a window to show
    rather than leave in the log. ``editor`` opens Bedrock Editor instead of
    the game. ``hidden`` keeps the game's window off the screen until it is
    shown (bol.instances).

    Other profiles may be playing at the same time: each has its own prefix
    and its own lock, and the shared game files are held together.
    """
    try:
        # This profile's game, already running, is brought forward or ended
        # here rather than refused below with a launcher's PID (#453).
        problem = play_problem()
        if problem:
            raise BolError(problem)

        def attempt(**retry):
            # A hold of its own each time: another profile may have started
            # beside the first, and this one then has to join it.
            with launch_lock(join=True) as lock_fds:
                return _retry_licence_once(lambda: _launch_once(
                    lock_fds, on_started=on_started, notices=notices,
                    editor=editor, hidden=hidden, **retry))

        return _retry_on_legacy(attempt, notices)
    finally:
        # The session's teardown is over and its locks are released: a stop
        # signal it held for the game ends the process now.
        supervision.end_session()


# The first host xodus-cli's licence request goes to, at every start.
_LICENCE_HOST = "login.live.com"


def _reaches_microsoft():
    """Whether this computer reaches the licence's first host right now."""
    from .network import reaches  # noqa: PLC0415 - asked only after a failure
    return reaches(_LICENCE_HOST)


def _retry_licence_once(attempt, reaches_microsoft=None):
    """Run ``attempt``, and once more if its licence request lost the network.

    xodus-cli fetches the licence at every start and gives up on the first
    request that gets no answer. One DNS lookup that failed at the wrong
    moment, minutes after the same account had downloaded the game, ended
    the launch on "no connection to Microsoft" (#491). When the launcher
    reaches Microsoft right after, the connection is back, and starting
    again is what the player would have done next. When the second request
    fails too while the launcher still gets through, the connection is not
    what is missing, and the message says what stops that one program.
    Whoever stopped the game did not ask for it to start again.
    """
    reaches_microsoft = reaches_microsoft or _reaches_microsoft
    kills = prefix_mod.kill_requests

    def stopped():
        return (prefix_mod.kill_requests != kills
                or supervision.stop_requested_for() is not None)

    try:
        return attempt()
    except BolError as exc:
        # Asked again after the look at the connection, which takes seconds.
        if (str(exc) != LICENCE_UNREACHABLE or stopped()
                or not reaches_microsoft() or stopped()):
            raise
    info("Minecraft's licence request did not reach Microsoft, but this "
         "computer reaches it now, so the connection dropped for a moment. "
         "Starting the game once more …")
    try:
        return attempt()
    except BolError as exc:
        if str(exc) != LICENCE_UNREACHABLE or not reaches_microsoft():
            raise
        raise BolError(licence_blocked_message(xodus.XODUS_BIN)) from exc


def _retry_on_legacy(attempt, notices=None):
    """Run ``attempt``, and once more on Legacy if DXVK had no GPU (#526).

    The game crashes in DXVK's dxgi.dll then, at every PLAY, although OpenGL
    may be fine: #526's update had broken RADV alone. The Legacy renderer
    can draw through OpenGL, so the launcher does what it used to tell the
    player to do. Nothing is remembered: the next PLAY tries the default
    renderer first, and stays on it once the driver loads again. Whoever
    stopped the game did not ask for it to start again.
    """
    told = len(notices) if notices is not None else 0
    try:
        return attempt()
    except NoGpuForDxvk as exc:
        first = exc
    if first.overtaken():
        return first.rc
    shown = []
    if notices is not None:
        # What that first start left to say is not about the game played.
        shown, notices[told:] = notices[told:], []
    info("Nothing was drawn: the default renderer found no graphics card it "
         "can use. Starting Minecraft once more, on the Legacy compatibility "
         "renderer …")
    try:
        return attempt(legacy=first)
    except NoGpuForDxvk:
        # Stopped while it was being prepared: the first start was the one.
        if notices is not None:
            notices[told:] = shown
        return first.rc


def direct_launch_readiness():
    """First-run steps a launcher-free shortcut cannot perform on its own.

    A shortcut that skips the window has nowhere to show a device code or a
    version picker, so name what is still missing when one is created rather
    than letting the first click fail silently. Cheap and offline: settings
    and token files only, no network and no Wine process.
    """
    pending = []
    _edition, game_dir, game_exe = _selected_game(load_settings())
    if not game_dir or game_exe is None:
        pending.append(
            "No Minecraft version is installed yet. Open the launcher once "
            "and install one; the shortcut only starts a prepared "
            "installation.")
    if not msa_signed_in():
        pending.append(
            "No Microsoft account is linked yet. Sign in from the launcher "
            "once; a shortcut has nowhere to display the Microsoft device "
            "code.")
    return pending


def single_window_session(environ=None):
    """Whether the session shows one application window at a time.

    Steam Game Mode is that session: Gamescope presents a single window, so
    the launcher's own stands between Steam and the game — the game stays
    audible but never appears (#130). The answer is for the launcher to step
    aside while the game runs, not for it to be skipped: starting the
    launcher must open the launcher, in Game Mode as everywhere else.
    """
    return in_gamescope_session(os.environ if environ is None else environ)
