"""bol.gamesetup — the do_setup() orchestration and post-mortem diagnose()."""
# SPDX-License-Identifier: MIT

import os
import re
from pathlib import Path

from . import (
    cachyos,
    container,
    crashdump,
    engine_arch,
    hostarch,
    instances,
    radvguard,
    selinux,
    uwp,
)
from . import prefix as prefix_mod
from .auth import (
    XBOX_OUTAGE_MARK,
    msa_signed_in,
    xbl_preauth_diagnostic,
    xbl_preauth_error_message,
)
from .config import DATA, GAMES, LOGS
from .deps import ensure_login_deps
from .fixups import (
    fix_curl_ssl,
    hide_signin_button,
    install_ca_bundle,
    install_gdk_xbox_dlls,
)
from .gameinput import install_gameinput
from .games import (
    REPAIR_PENDING,
    REPAIR_REPEATED,
    UNFINISHED_DOWNLOAD_AGE,
    _auto_selection,
    _game_root,
    edition_exe,
    edition_for_dir,
    import_uwp_build,
    install_game,
    is_bedrock,
    list_versions,
    prune_legacy_game_archives,
    prune_unfinished_downloads,
    remove_replaced_builds,
    repair_missing_files,
    selected_edition,
    use_game_dir,
    uses_gameinput,
    uses_xbox_live,
    version_dir,
)
from .i18n import tr
from .log import BolError, desktop_notify, doing, info, ok, warn
from .prefix import (
    active_prefix,
    boot_failure_message,
    boot_prefix,
    build_install_lock,
    ensure_umu,
    managed_engine,
    prefix_operation_lock,
    shared_assets_lock,
)
from .proton import ensure_proton, proton_path
from .util import launcher_owned_overrides, load_settings, mkdirs
from .winegdk import ensure_winegdk


def boot_prefix_or_x86(prepare_engine, boot=None, engine=None):
    """boot_prefix(), then once more on the x86-64 engine when the ARM one
    could not create the Wine prefix (#455), or on this launcher's own when
    GDK-Proton-CachyOS could not (#532).

    The ARM64EC engine has been tried on few ARM computers: on a Raspberry
    Pi's Debian 13, arm64ec-native1 stopped in wineboot on a function its
    Wine did not have (RtlWow64SuspendThread, #455). A player is not left
    with nothing when that happens: the failure is recorded for that ARM
    build, which bol.engine_arch then stops choosing until a new one or
    until the player tries it again, ``prepare_engine`` installs and wires
    the x86-64 engine in its place, and the prefix is made with that --
    which Automatic then keeps (bol.prefix.prefix_made_by).

    The x86-64 engine failing where the ARM one could run instead -- box64
    could not run its wineserver in #455 -- says so with the error.

    GDK-Proton-CachyOS is not recorded as failing: what stops it may be the
    network, which its container is downloaded over, so the next launch
    tries it again.

    ``boot`` and ``engine`` are the caller's boot_prefix and a function
    naming the managed engine in use, for its tests.
    """
    boot = boot or boot_prefix
    engine = engine or (lambda: managed_engine(proton_path()))
    eng = engine()
    if boot():
        return True
    if eng is not None and eng.community:
        reason = prefix_mod.LAST_BOOT_PROBLEM or "wineboot failed."
        cachyos.pass_over(f"Wine could not be prepared with it. {reason}")
        try:
            prepare_engine()
        finally:
            # Nothing took it: the engine another profile's game runs on is
            # not prepared again.
            cachyos.pass_over(None)
        again = engine()
        if again is None or again.community:
            return False
        return boot()
    if eng is None or eng.arch != engine_arch.ARM64EC:
        hint = engine_arch.arm_engine_hint()
        if eng is not None and hint:
            prefix_mod.LAST_BOOT_PROBLEM = " ".join(
                part for part in (prefix_mod.LAST_BOOT_PROBLEM, hint) if part)
        return False
    if prefix_mod.LAST_BOOT_ACTION:
        # A full drive, or no network for the container: not the engine's
        # doing, and the other one would only need more of both.
        return False
    reason = prefix_mod.LAST_BOOT_PROBLEM or "wineboot failed."
    engine_arch.remember_arm_failure(eng.build_rev, reason)
    warn(f"The ARM engine ({eng.build_rev}) could not create the Wine "
         f"prefix: {reason} Going on with the x86-64 engine, which runs "
         "through the x86-64 emulator; Settings ▸ Advanced ▸ ARM engine can "
         "try the ARM engine again.")
    prepare_engine()
    again = engine()
    if again is None or again.arch == engine_arch.ARM64EC:
        return False
    return boot()


def do_setup(game_dir=None, mc_edition=None, mc_version=None, proton_tag=None,
             force=False, progress=None):
    """Install/update shared game, engine and prefix state exclusively."""
    with shared_assets_lock(
            "install or update BedrockOnLinux", exclusive=True), \
            prefix_operation_lock("install or update BedrockOnLinux"):
        return _do_setup(game_dir, mc_edition, mc_version, proton_tag,
                         force, progress)


def _prepare_build_files(gd: Path):
    """Apply per-build file fixups inside ``gd`` without mutating the shared
    Wine engine, active prefix, ``DATA/content`` symlink, or settings."""
    gd = Path(gd)
    if uwp.is_uwp(edition_for_dir(gd)):
        return
    bedrock = is_bedrock(edition_for_dir(gd))
    xbox_live = uses_xbox_live(gd)
    if bedrock and load_settings().get("proton_source") == "winegdk":
        install_gdk_xbox_dlls(gd)
    if bedrock:
        fix_curl_ssl(gd)
        hide_signin_button(gd)
    elif xbox_live:
        install_ca_bundle(gd)


def install_build_only(edition, version, progress=None):
    """Download and prepare one build into its own version folder without
    touching the active ``DATA/content`` symlink, Wine engine, or prefix.

    Decoupled from :func:`do_setup` so a player can download another version
    from the Installations page while a game is running. Engine/prefix/symlink
    setup runs when that build is actually launched via PLAY.
    """
    arch_problem = hostarch.problem()
    if arch_problem:
        raise BolError(arch_problem)
    name = (edition or {}).get("name") or "Minecraft"
    edition_id = (edition or {}).get("id")
    wanted = str(version or "").strip()
    dest = version_dir(edition_id, wanted) if edition_id and wanted else None
    if dest is not None and instances.game_dir_in_use(dest):
        raise BolError(tr(
            "{name} {version} is currently running. Close it before "
            "reinstalling.",
            name=name, version=wanted))
    if uwp.is_uwp(edition) and prefix_mod.prefix_processes(uwp.prefix_dir()):
        raise BolError(tr(
            "Close the running UWP Minecraft build before installing "
            "another UWP build."))
    op = f"install {name} {wanted}".strip()
    with shared_assets_lock(op, exclusive=False), build_install_lock(op):
        mkdirs()
        prune_legacy_game_archives()
        with doing(f"installing {name}"):
            root = Path(install_game(edition, wanted or None, progress))
        _prepare_build_files(root)
        return root


def import_uwp_package(path, progress=None, replace=False):
    """Install a UWP package file the player has (#387), with the shared
    files held as setup holds them. The selected build is left as it is."""
    arch_problem = hostarch.problem()
    if arch_problem:
        raise BolError(arch_problem)
    with shared_assets_lock(
            "import a Minecraft package", exclusive=True), \
            prefix_operation_lock("import a Minecraft package"):
        mkdirs()
        return import_uwp_build(path, progress, replace=replace)


def setup_or_join(edition, version, progress=None, busy=None,
                  profile_problem=None, play=False):
    """Prepare the build PLAY asked for, with other games possibly running.

    With no other game, this is :func:`do_setup`. While other profiles play,
    the shared game and engine files cannot be written, and do not need to
    be when the build asked for is already complete on disk: it is selected
    for this profile and the launch joins the running games, as a profile
    started from the Profiles page or a shortcut does. A build that still
    has to be downloaded waits until the other games are closed, and says
    so.

    ``busy`` answers who holds the shared files (see
    :func:`bol.prefix.shared_assets_holder`; True counts as "games").
    ``profile_problem`` says why this profile's own lock cannot be had (see
    :func:`bol.prefix.profile_session_problem`), None when it can.
    ``play`` is PLAY asking: this profile's own game, when it is already
    running, is brought forward or ended first (:mod:`bol.playguard`).
    """
    from .prefix import (
        end_orphaned_sessions,
        profile_session_problem,
        shared_assets_holder,
        shared_holder_message,
        shared_lock_path,
    )
    name = (edition or {}).get("name") or "Minecraft"
    # This profile's own installation, update or game comes first: joining
    # it is impossible (the profile lock is its alone), and calling it
    # "other games" sent the player looking for a game that was not there
    # (#412, #421, #428). A session that ended but is still held by what the
    # game left in Wine is ended there, before the shared files are asked
    # about: the same wrapper holds those too.
    if profile_problem is None and play:
        from .playguard import play_problem
        profile_problem = play_problem
    # The first file this touches is the profile's lock (#502): what it
    # was for is said with any system error it ends on.
    with doing("checking whether this profile's game is already running"):
        problem = (profile_problem or profile_session_problem)(
            f"start {name} {version or ''}".replace("  ", " ").strip())
    if problem:
        raise BolError(problem)
    if busy is None:
        # Another profile's session that only its game's leftovers still
        # hold read as games running, and an installation was refused for
        # them (#430). Ended here, as this profile's own is above.
        try:
            end_orphaned_sessions(shared_lock_path())
        except Exception:  # noqa: BLE001 - the probe below still answers
            pass
    holder = (busy or shared_assets_holder)()
    if holder is True:
        holder = "games"
    if not holder:
        return do_setup(mc_edition=edition, mc_version=version,
                        progress=progress)
    edition_id = (edition or {}).get("id")
    folder = version_dir(edition_id, version) if edition_id and version \
        else None
    if folder is not None and _game_root(
            folder, edition_exe(edition)) is not None:
        if holder == "games":
            info("Other games are running: starting the installed "
                 f"{version} beside them.")
        else:
            info("Another profile is installing or preparing the shared "
                 f"game files: starting the installed {version} once it "
                 "lets them go.")
        return use_game_dir(folder)
    if holder == "update":
        if busy is None:
            raise BolError(shared_holder_message(
                f"install {name} {version or ''}".replace("  ", " ")
                .strip()))
        raise BolError(
            f"{name} {version or ''} is not installed yet, and another "
            "profile is installing or updating the shared game files right "
            "now. Wait for it to finish, then try again.".replace("  ", " "))
    raise BolError(
        f"{name} {version or ''} is not installed yet, and installing it "
        "needs the shared game files that the games already running are "
        "using. Pick a version that is already installed to play it beside "
        "them, or close the other games first.".replace("  ", " "))


# Off unless asked for: a server that has not updated yet refuses a newer
# client, so moving to a new build stays the player's decision by default.
# On, it is the official launcher's behaviour: the launcher picks the newest
# build, PLAY downloads it, and the build it replaced is deleted once the new
# one is set up (remove_replaced_builds). Worlds and settings are not in a
# build, so they are kept.
AUTO_UPDATE_SETTING = "auto_update_game"


def update_game_before_play(always=False, setup=None, versions=None):
    """Move to the newest build of the edition being played (#328).

    For a start with no launcher window -- a desktop or Steam shortcut --
    where nobody is shown that a new build is out. Does nothing unless the
    setting is on or ``always`` is. Returns the build switched to, or None
    when the installed one is kept: it is already the newest, it is a copy
    from outside the managed folder, or the update could not be made. Never
    raises: whatever stops the update, the build already installed still
    starts.
    """
    settings = load_settings()
    if not (always or settings.get(AUTO_UPDATE_SETTING, False)):
        return None
    game_dir = settings.get("game_dir")
    try:
        managed = bool(game_dir) and Path(game_dir).resolve().is_relative_to(
            GAMES.resolve())
    except OSError:
        managed = False
    if not managed:
        return None
    try:
        edition, current = _auto_selection(settings)
        listed = (versions or list_versions)(edition["id"], offline_ok=False)
        newest = listed[0]["version"] if listed else None
        if not newest or newest == current:
            return None
        message = (f"Updating {edition['name']} from {current or '?'} to "
                   f"{newest} before it starts …")
        info(message)
        desktop_notify(message)
        (setup or do_setup)(mc_edition=edition, mc_version=newest)
    except Exception as exc:
        warn(f"Could not update Minecraft ({exc}); starting the build "
             "already installed.")
        return None
    return newest


def _build_root(folder):
    """The complete build in ``folder``, for whichever title it holds."""
    folder = Path(folder).expanduser()
    return _game_root(folder, edition_exe(edition_for_dir(folder)))


def _do_setup(game_dir=None, mc_edition=None, mc_version=None, proton_tag=None,
              force=False, progress=None):
    # Everything setup downloads is x86-64; say so before the first of them
    # fails to start with "Exec format error" (#250).
    arch_problem = hostarch.problem()
    if arch_problem:
        raise BolError(arch_problem)
    mkdirs()
    prune_legacy_game_archives()
    prune_unfinished_downloads(max_age=UNFINISHED_DOWNLOAD_AGE)
    s = load_settings()
    ensure_login_deps()
    if mc_edition:
        with doing(f"installing {mc_edition.get('name') or 'Minecraft'}"):
            use_game_dir(install_game(mc_edition, mc_version, progress,
                                      force=force))
    elif game_dir and _build_root(game_dir):
        use_game_dir(game_dir)
    cur = load_settings().get("game_dir")
    if not cur or not _build_root(cur):
        edition, version = _auto_selection(s)
        with doing(f"installing {(edition or {}).get('name') or 'Minecraft'}"):
            use_game_dir(install_game(edition, version, progress,
                                      force=force))
    gd = Path(load_settings()["game_dir"])
    if uwp.is_uwp(edition_for_dir(gd)):
        # A UWP build runs on wine-uwp, in a prefix of its own: the GDK
        # engine, its prefix and every fixup below are another game's (#387).
        uwp.prepare(progress)
        ok("Setup complete — click PLAY. Minecraft signs in to Xbox Live "
           "itself: its Sign In button opens Microsoft's sign-in in your "
           "browser.")
        return
    # The DLLs the game folder gets are Bedrock's own fixes -- its XCurl and
    # libHttpClient, its sign-in button. Another title keeps what it shipped
    # with: those replacements were never tried on it, and Minecraft
    # Education has neither XCurl nor Xbox Live to fix (#351).
    bedrock = is_bedrock(edition_for_dir(gd))
    xbox_live = uses_xbox_live(gd)
    # ``progress`` is the game's, which PLAY's bar reads as "Downloading
    # Minecraft…". The engine is downloaded without it and reports on
    # download_hooks() under its own name: handed it, the engine's archive
    # read as Minecraft too, as if the game's download started over (#481).
    with doing("preparing the Wine engine"):
        if load_settings().get("proton_source") == "winegdk":
            ensure_winegdk(force)
            if bedrock:
                install_gdk_xbox_dlls(gd)
        else:
            ensure_proton(proton_tag, force)
        ensure_umu(force)
    if bedrock:
        fix_curl_ssl(gd)
    elif xbox_live:
        install_ca_bundle(gd)
    if not boot_prefix_or_x86(lambda: ensure_winegdk(force)):
        exc = BolError(boot_failure_message(
            "setup stopped before installing GameInput"))
        exc.player_fixable = prefix_mod.LAST_BOOT_FIXABLE
        raise exc
    if uses_gameinput(gd):
        install_gameinput(active_prefix(), gd)
    if not xbox_live:
        ok("Setup complete — click PLAY, then sign in to Minecraft Education "
           "with your school or work account.")
        return
    if bedrock:
        hide_signin_button(gd)
        # Last, so a setup that failed anywhere above leaves the build that
        # was working where it was.
        if load_settings().get(AUTO_UPDATE_SETTING, False):
            remove_replaced_builds(gd)
    # Not "sign in in-game": that button reaches a sign-in the engine does
    # not implement, and telling people to use it is how #227/#228 were
    # filed. The account is linked here, and PLAY carries it into the
    # prefix for the game to pick up.
    ok("Setup complete — sign in from the launcher, then click PLAY.")


# Unlike every other cause below, this one means the game never started, so
# the launch reports it as its failure rather than only listing it (#280).
LICENCE_REFUSED = (
    "Microsoft refused the game licence: this account has reached its limit "
    "of ten Microsoft Store download devices. They have a list of their own, "
    "apart from the devices your account shows first: remove the ones you no "
    "longer use at https://account.microsoft.com/devices/content, then click "
    "PLAY again.")


# The same kind of failure, reached without a network. A Store build stays
# encrypted on disk and xodus-cli fetches the key that decrypts it from
# Microsoft at every launch, so with no connection the game never starts --
# and all xodus-cli says is a Rust panic on login.live.com (#308):
#   thread 'main' panicked at crates/xodus-cli/src/license.rs:51:6:
#   called `Result::unwrap()` on an `Err` value: Request(reqwest::Error {
#   kind: Request, url: "https://login.live.com/RST2.srf", source: … dns error
LICENCE_UNREACHABLE = (
    "Minecraft could not start because its licence could not be fetched: no "
    "connection to Microsoft. A game downloaded from the Microsoft Store "
    "stays encrypted on disk, and Microsoft hands out the key that decrypts "
    "it each time it starts, so it needs an internet connection to start, "
    "single-player included. Connect to the internet and click PLAY again.")


def licence_blocked_message(program):
    """The licence request found no network twice while the launcher did.

    The launcher starts the game once more when its licence request got no
    answer but Microsoft answers the launcher right after (#491). When the
    second request fails as well, the connection is not what is missing:
    something on this computer stops the one program that fetches the
    licence, and "connect to the internet" sends the player the wrong way.
    """
    return (
        "Minecraft could not start because its licence could not be "
        f"fetched: {program}, the program that fetches it, could not reach "
        "Microsoft twice in a row, though the launcher reaches it. Something "
        "on this computer stops that program alone: a firewall that allows "
        "programs one by one (OpenSnitch, Portmaster), a VPN or proxy only "
        "some programs go through, or a DNS filter. Allow it to reach "
        "login.live.com and licensing.mp.microsoft.com, then click PLAY "
        "again.")
# From 64d39eb87a56-p9 on, the exchange that needs the network first reports
# it instead of panicking:
#   could not exchange this device's Microsoft session: Error making a request
#   reqwest::Error { kind: Request, url: "https://login.live.com/RST2.srf",
#   source: … ConnectError("dns error", …
_LICENCE_UNREACHABLE = (
    r"(?:panicked at [^\n]*license\.rs[^\n]*\n|"
    r"could not exchange this device's Microsoft session: |"
    r"Microsoft session was refused again after signing it in afresh: )"
    r"[^\n]*"
    r"(?:dns error|failed to lookup address|ConnectError|Connect,|"
    r"timed out|Connection refused|Connection reset|Network is unreachable|"
    r"tls handshake|UnexpectedEof|error sending request)")


# The licence request is signed with two Microsoft sessions the Store sign-in
# left in xodus-cli's keyring: this computer's, which Microsoft issues for 60
# days, and the account's, for 90. xodus-cli up to 64d39eb87a56-p8 renewed
# neither, and a refused device session ended in a panic before the game
# started (#367), which read "No known cause":
#   thread 'main' panicked at crates/xodus/src/api/live/mod.rs:79:14:
#   not implemented: Exchange token supports only singular token right now
#   Fault(Fault)
# Patches 0009 and 0010 renew both. What is left is a device session Microsoft
# refuses even freshly signed in, or an account session that ran out before
# the game was played in its last week, and the Store sign-in replaces both.
# Signing out keeps the device, so it does not cost one of the account's ten.
# The launcher signs it out itself (bol.launch): the account menu has no
# Sign out for this account, which is where this used to send players (#512).
STORE_SESSION_REFUSED = (
    "Minecraft could not start because Microsoft no longer accepts the "
    "Microsoft Store sign-in the game's licence is fetched with at every "
    "start, so the launcher signs it out. Sign in to Download Minecraft "
    "again, then click PLAY.")
_STORE_SESSION_REFUSED = (
    r"Exchange token supports only singular token[^\n]*Fault|"
    r"Microsoft session was refused again after signing it in afresh|"
    r"not logged in: [^\n]*(?:in the keyring has expired|"
    r"is missing from the keyring)")


XBOX_OUTAGE = (
    "Xbox Live was down on Microsoft's side, so the game could not sign in. "
    "Nothing has to be changed or signed in again: play again once Microsoft "
    "has fixed it.")


def store_session_signed_out():
    """What PLAY says once the launcher has signed out the Store session
    Microsoft refused at the start (bol.launch, #512)."""
    return tr(
        "Minecraft could not start because Microsoft no longer accepts the "
        "Microsoft Store sign-in the game's licence is fetched with at every "
        "start, so the launcher signed it out. Sign in to Download Minecraft "
        "again, then click PLAY.")


# The licensing service answered, and the answer was not a licence (#345).
# xodus-cli up to -p5 printed only that it could not decode the body; -p7
# names the HTTP status and Microsoft's reason. Either way the game never
# started, and the launcher came back as if PLAY had done nothing.
LICENCE_SERVICE_REFUSED = (
    "Microsoft's licensing service refused the licence Minecraft needs to "
    "start, so the game never opened")
_LICENCE_SERVICE_REFUSAL = re.compile(
    r"the licensing service refused the request \(([^)\n]{1,40})\):?[ \t]*"
    r"([^\n]{0,160})|"
    r"error decoding response body for url \(https://licensing\.mp\."
    r"microsoft\.com", re.I)


def _licence_service_refusal(text):
    """The hit for a licence the service refused, or None."""
    match = _LICENCE_SERVICE_REFUSAL.search(text)
    if not match:
        return None
    from .xodus import _licence_refusal  # noqa: PLC0415
    read = _licence_refusal(text)
    if read is not None:
        # An error page is named by its title: its first line made this
        # "(HTTP 502: <html>)" (#514).
        detail = f" ({read[1]})"
    else:
        status, reason = match.group(1), (match.group(2) or "").strip()
        detail = (f" ({status}{': ' + reason if reason else ''})"
                  if status else "")
    return (f"{LICENCE_SERVICE_REFUSED}{detail}. In Settings ▸ Accounts, "
            "unlink the Store account and link it again with the account "
            "that owns Minecraft, then click PLAY. If the licence is refused "
            "again, update the launcher and attach minecraft.log to a bug "
            "report.")


# DRM devices, for telling a virtual GPU from a real one (#302).
DRM_SYSFS = Path("/sys/class/drm")


def _virtio_gpu(text=""):
    """Whether the game drew through a virtio-gpu device.

    That is what ChromeOS's Linux container and most virtual machines hand
    a guest: Mesa's Venus driver forwards Vulkan to the host through it.
    The log names it when vkd3d-proton or Mesa did; sysfs says so for every
    virtio-gpu device (PCI vendor 0x1af4) either way.
    """
    if re.search(r"\bVenus\b|virtio[-_ ]?gpu|\b1af4:10[0-9a-f]{2}\b",
                 text, re.I):
        return True
    for vendor in DRM_SYSFS.glob("card*/device/vendor"):
        try:
            if vendor.read_text().strip().lower() == "0x1af4":
                return True
        except OSError:
            continue
    return False


# The engine read the game's MicrosoftGame.config and refused it, so
# XGameRuntimeInitialize failed and the game quit at once. Every Gaming
# Runtime call after that fails too, among them a QueryApiImpl that answers
# E_NOTIMPL -- which the "no WineGDK XUser" rule below took for an engine
# without XUser and sent the player to reinstall the one they had (#420).
# Engines up to native30 refused a config without an MSAAppId, Minecraft
# Dungeons' (#420, #425); 0x8924010b is E_GAMERUNTIME_GAMECONFIG_BAD_FORMAT.
GAME_CONFIG_REFUSED = (
    "The engine refused this game's MicrosoftGame.config, so the Gaming "
    "Runtime did not start and the game quit at once. It is the engine "
    "that has to change, not the install: reinstalling the engine or the "
    "game does not help. Minecraft Dungeons hits this with engines up to "
    "wow64-archs-native30, which refuse a config without an MSAAppId.")
_GAME_CONFIG_REFUSED = (
    r"could not load MicrosoftGame\.Config, hr 0x|"
    r"MicrosoftGame\.Config initialization failed")

GPU_CRASH = "GPU/Vulkan crash — update the driver or lower graphics."

# A crash the launcher has no record of (bol.crashdump): Wine names the
# address, never the module it is in, and the module is what says whose code
# failed. It used to say "Minecraft itself crashed ... the GPU driver is not
# the failing component", which no log shows: in #444, #449 and #462 the
# address was outside Minecraft.Windows.exe, at the same offset under three
# Minecraft versions.
UNLOCATED_CRASH = (
    "Minecraft crashed with a memory access violation (unhandled page "
    "fault), and no crash record says in which module. Report it with "
    "'Report a problem', which attaches the game log.")

# DXVK can use none of the computer's Vulkan devices. It says why at info
# level, which every launch asks for: Vulkan 1.3 missing, or less push data
# than DXVK 3.0's 256 bytes, Intel's driver before Mesa 25.0 (#444, #449,
# #462), NVIDIA's before 510.47.03, the 470 series of Kepler cards (#496).
# The game then closes before drawing anything.
DXVK_NO_ADAPTER = (
    "DXVK found no Vulkan GPU it can use, so Minecraft closed at start: it "
    "needs Vulkan 1.3 and 256 bytes of push data, which Intel's Vulkan "
    "driver has from Mesa 25.0 on (and never for Intel's Gen7 and Gen8 "
    "graphics), and NVIDIA's from driver 510.47.03 on (and never for Kepler "
    "cards such as the GeForce GTX 600 and 700, whose last driver is the 470 "
    "series). Update the GPU's Vulkan driver, or choose the Legacy "
    "compatibility renderer (renderer=opengl) in Settings. It is a last "
    "resort: it swaps the whole Direct3D stack, D3D12 included, to WineD3D, "
    "so both DXVK and vkd3d-proton are dropped: expect visual artifacts and "
    "no ray tracing.")
_DXVK_REFUSED = (r"Skipping:\s*Device does not support (?:Vulkan 1\.3|"
                 r"\d+ of push data)|A Vulkan 1\.3 capable setup is required")
# What that leaves behind in DXVK 3.0.1, the engine's from native31 on, when
# its log is not there: the game's second CreateDXGIFactory reads DXVK's
# options through the null instance the first one left (bol.gpus).
_DXVK_NO_ADAPTER_CRASH = re.compile(
    r"\bin dxgi\.dll at \+0x1584c2\b.*\breading address 0x20\b", re.I)

# Before any device: DXVK could not create a Vulkan instance, which is what
# the Vulkan loader answers when it was given no driver it could load. The
# game then crashes in dxgi.dll exactly as on a GPU DXVK turned down (#444),
# but no GPU was turned down: none was there to look at (#526).
VULKAN_UNAVAILABLE = (
    "DXVK could not start Vulkan at all (\"Failed to create Vulkan "
    "instance\"), so Minecraft saw no GPU and closed at start: the game was "
    "given no Vulkan driver it could load. Install your GPU's Vulkan driver "
    "(Mesa's for AMD and Intel graphics, NVIDIA's own for a GeForce), then "
    "check that 'vulkaninfo --summary' lists the GPU.")
_VULKAN_INSTANCE_FAILED = re.compile(
    r"DxvkInstance::createInstance: Failed to create Vulkan instance")
# The Steam Linux Runtime the game runs in brings the host's Vulkan drivers
# in with capsule-capture-libs, which leaves out one that needs a library
# the host does not have, and says so on the game's output. #526's RADV
# (Mesa 26.3.1) needed libdisplay-info.so.3 the day Arch replaced that
# library with libdisplay-info.so.4.
_DRIVER_LEFT_OUT = re.compile(
    r"capsule-capture-libs: warning: Dependencies of "
    r"(libvulkan_[\w.+-]+?\.so[\d.]*) not found, ignoring: "
    r"Missing dependencies:([^\n]*)")
_MISSING_LIBRARY = re.compile(r"Could not find \"([^\"\n]+)\"")


def _drivers_left_out(text):
    """{driver: [libraries it lacks]} for the Vulkan drivers the runtime left
    out, in the order the log names them."""
    found = {}
    for driver, detail in _DRIVER_LEFT_OUT.findall(text):
        missing = found.setdefault(driver, [])
        for library in _MISSING_LIBRARY.findall(detail):
            if library not in missing:
                missing.append(library)
    return {driver: missing for driver, missing in found.items() if missing}


def _and(names):
    names = list(names)
    return (names[0] if len(names) == 1
            else ", ".join(names[:-1]) + " and " + names[-1])


# DXVK's last word once it has no GPU to give the game: it could not start
# Vulkan, it could not list the GPUs, or it can use none of them.
_DXVK_FAILED = re.compile(
    r"Failed to initialize DXVK\.|enumAdapters: Failed to enumerate adapters")
# winevulkan's line for each device the game creates (bol.gpus).
_VULKAN_DEVICE = re.compile(r"trace:vkdevice:\S+ \"")
# DXVK names every GPU it looks at, then says why it skips it, once each
# (dxvk_device_filter.cpp).
_DXVK_LOOKED = re.compile(r"\bFound device:")
_DXVK_SKIPPED = re.compile(r"\bSkipping: ")


def no_gpu_for_dxvk(text):
    """Why DXVK had no GPU at all to give the game, as the clause of a
    sentence, or None.

    ``text`` is the log of one launch. Only the proof counts: DXVK gave up,
    and nothing in that launch kept a GPU, which another program of the
    session's could have.
    """
    if (not _DXVK_FAILED.search(text) or _VULKAN_DEVICE.search(text)
            or len(_DXVK_LOOKED.findall(text))
            > len(_DXVK_SKIPPED.findall(text))):
        return None
    if not _VULKAN_INSTANCE_FAILED.search(text):
        return "DXVK found no graphics card it can use"
    drivers = _drivers_left_out(text)
    if not drivers:
        return "the game was given no Vulkan driver it could load"
    libraries = dict.fromkeys(
        library for missing in drivers.values() for library in missing)
    verb = "needs" if len(drivers) == 1 else "need"
    return (f"the game has no Vulkan driver it can load, because "
            f"{_and(drivers)} {verb} {_and(libraries)}, which this system "
            "does not have")


def vulkan_unavailable(text):
    """The cause to name when DXVK found no Vulkan at all, or None."""
    if not _VULKAN_INSTANCE_FAILED.search(text):
        return None
    drivers = _drivers_left_out(text)
    if not drivers:
        return VULKAN_UNAVAILABLE
    libraries = list(dict.fromkeys(
        library for missing in drivers.values() for library in missing))
    verb = "needs" if len(drivers) == 1 else "need"
    pronoun = "it" if len(libraries) == 1 else "them"
    return (f"Your system's Vulkan driver could not be loaded for the game: "
            f"{_and(drivers)} {verb} {_and(libraries)}, which this system "
            f"does not have. Steam's runtime, which Minecraft runs in, "
            f"looked for {pronoun} and left the driver out, so the game saw "
            "no GPU and closed at start. A system update that replaced a "
            "library with a newer version before the driver was rebuilt for "
            "it does this: update the system again, and if the driver still "
            "asks for the old library, reinstall the package your "
            "distribution ships the driver in, or report it there. "
            "'vulkaninfo --summary' lists the GPU once the driver loads.")


# Wine's loader could not find DLLs the game loads at start, and gave up on
# its executable with STATUS_DLL_NOT_FOUND before any window. It names each
# library it looked for and the module that needed it, and does it again for
# every module whose own import failed because of one: in #524, a 1.26.71.1
# without v8_libbase.dll and Microsoft.Xbox.Services.C.Thunks.dll, so
# v8.dll, v8_libplatform.dll and cohtml.WindowsDesktop.dll were "not found"
# too. Those two come with the game, and Wine has none of its own: the build
# was missing files.
_GAME_IMPORTS_FAILED = re.compile(
    r"err:module:loader_init Importing dlls for L\"([^\"\n]+)\" failed, "
    r"status c0000135", re.I)
_IMPORT_NOT_FOUND = re.compile(
    r"err:module:import_dll Library ([^\s(]+) \(which is needed by "
    r"L\"([^\"\n]+)\"\) not found", re.I)
# A DLL the custom environment turned off is "not found" too, and a
# reinstalled game does not bring it back.
_DISABLED_DLLS = re.compile(r"Effective WINEDLLOVERRIDES: *([^\n]*)")
# What the engine and Proton give the game, never its own folder: one of
# them missing is the engine's to repair, so nothing is said about the build.
# So is an API set, a name Windows itself answers for.
_ENGINE_DLLS = frozenset((
    "xgameruntime.dll", "gameinput.dll", "d3d12.dll", "d3d12core.dll",
    "dxgi.dll", "d3d11.dll", "dxcore.dll", "winevulkan.dll"))
_API_SET = re.compile(r"(?:api|ext)-ms-", re.I)


def _windows_path(path):
    """A path as Wine's L"" strings print it, with single separators."""
    return path.replace("\\\\", "\\")


def _windows_name(path):
    return re.split(r"[\\/]", _windows_path(path))[-1]


def _windows_folder(path):
    return _windows_path(path).rsplit("\\", 1)[0].lower()


def _in_folder(path, folder):
    inside = _windows_folder(path)
    return inside == folder or inside.startswith(folder + "\\")


def _dll_stem(name):
    name = name.strip().lower()
    return name[:-4] if name.endswith(".dll") else name


def missing_game_dlls(text):
    """The DLLs of the game's own its log shows missing, in the order Wine
    looked for them, or None.

    Only for an executable outside the prefix's drive C: the game, which the
    launcher starts from its own folder, and never one of Wine's programs or
    of what is installed in the prefix. Only the libraries Wine looked for
    from that folder and never found: one that appears as a module needing
    something is there, and failed for what it needs.
    """
    games = [path for path in _GAME_IMPORTS_FAILED.findall(text)
             if not _windows_path(path).lower().startswith("c:\\")]
    if not games:
        return None
    folder = _windows_folder(games[-1])
    lookups = _IMPORT_NOT_FOUND.findall(text)
    present = {_windows_name(needer).lower() for _library, needer in lookups}
    disabled = set()
    for overrides in _DISABLED_DLLS.findall(text):
        for entry in overrides.split(";"):
            names, sep, mode = entry.partition("=")
            if sep and mode.strip().lower() in ("", "d"):
                disabled.update(_dll_stem(name) for name in names.split(","))
    missing = []
    for library, needer in lookups:
        if (library.lower() in present or _dll_stem(library) in disabled
                or not _in_folder(needer, folder)):
            continue
        if library not in missing:
            missing.append(library)
    if not missing or any(name.lower() in _ENGINE_DLLS or _API_SET.match(name)
                          for name in missing):
        return None
    return missing


def missing_game_files(text, repair=None):
    """The cause to name when DLLs of the game's own were missing, or None.

    ``repair`` says what is done about it (bol.games.repair_missing_files,
    #524): REPAIR_PENDING when the next PLAY downloads the build again by
    itself, REPAIR_REPEATED when the launcher already did that for these
    very files and they were still missing after, None when the launcher
    does not download this build again by itself (a folder of the player's
    own, a build from Windows Update).
    """
    missing = missing_game_dlls(text)
    return _missing_files_message(missing, repair) if missing else None


def _missing_files_message(missing, repair):
    one = len(missing) == 1
    it, was = ("it", "was") if one else ("them", "were")
    cause = (f"Minecraft could not start: Wine could not find "
             f"{_and(missing)}, which the game loads at start (Windows "
             "status c0000135, a DLL not found), so it closed before opening "
             f"a window. {'It comes' if one else 'They come'} with the game, "
             f"and {'it' if one else 'they'} {was} not in its folder: this "
             "build is missing files, which is what a download stopped "
             "before it finished leaves behind.")
    if repair == REPAIR_PENDING:
        return (cause + " The next PLAY downloads this build again, into its "
                "own folder: what was added to it, mods included, is kept.")
    if repair == REPAIR_REPEATED:
        return (cause + f" The launcher already downloaded this build again "
                f"for {it}, and {'it' if one else 'they'} {was} still "
                "missing after that, so another download would not bring "
                f"{it} back. Report it with 'Report a problem', which "
                "attaches the game log.")
    return (cause + " Remove this version in Settings ▸ Versions, then press "
            "PLAY to download it again.")


def _missing_files_repair(missing, launched):
    """What is done about the build a log shows ``missing`` files of (see
    missing_game_files): ``launched`` is the build the launch that wrote the
    log started, and is marked for the next PLAY to download it again; with
    none, the selected build is only looked at."""
    folder = launched
    if folder is None:
        folder = (load_settings().get("game_dir") or "").strip() or None
    if not folder:
        return None
    try:
        return repair_missing_files(Path(folder).expanduser(), missing,
                                    mark=launched is not None)
    except OSError as exc:
        warn(f"The build could not be marked to be downloaded again: {exc}")
        return None


# A race in the engine's ntdll, Wine 11.1's wait-on-address code:
# RtlWakeAddressSingle marks a waiter's queue entry removed before it
# unlinks it, so a waiter whose wait times out in between returns, reuses
# the stack the entry was on, and leaves the queue a stale pointer that the
# next wake in that bucket reads through. In native32 that read is
# ntdll.dll+0x3a2d5, and with the stack holding STATUS_TIMEOUT it reads
# 0x112 (#483). Upstream Wine fixed it in 81e52628 (October 2026). ntdll
# is the first DLL Wine places, so the Proton log's address is the same on
# every computer.
WAKE_ADDRESS_RACE = (
    "Minecraft crashed inside the game engine, in Wine's wait-on-address "
    "code (ntdll's RtlWakeAddressSingle): two of the game's threads met in "
    "a race that takes hours of play to hit. Upstream Wine has fixed it "
    "since this engine was built. Nothing on this computer causes it: start "
    "the game again.")
_WAKE_ADDRESS_RACE_CRASH = re.compile(r"\bin ntdll\.dll at \+0x3a2d5\b", re.I)
_WAKE_ADDRESS_RACE_LOG = (r"wine: Unhandled page fault on \w+ access to "
                          r"[0-9A-Fa-f]+ at address 00006FFFFFF6A2D5\b")

_DIAG_RULES = [
    (r"d3d12_command_signature_init_state_template_dgc_(?:ext|nv):.*"
     r"Cannot implement command signature|"
     r"d3d12_command_signature_create: Device generated commands is not "
     r"supported by implementation",
     "Minecraft's menu needs Vulkan Device Generated Commands (DGC), which "
     "this GPU/driver did not provide. Reinstall the engine first — it is "
     "the common cause and the safe fix ('bedrock-on-linux setup --force'). "
     "If that changes nothing, the GPU/driver itself cannot provide DGC: on "
     "an Intel discrete GPU it is exposed only under the 'xe' kernel driver, "
     "not 'i915'; otherwise update your Vulkan driver or use a DGC-capable "
     "GPU."),
    (r"Unimplemented function\s+combase\.dll\.RoOriginateErrorW?\b",
     "combase patch missing — re-run 'Install / Update'."),
    (r"Unimplemented function\s+ntdll\.dll\.NtQueryWnfStateData\b",
     "ntdll patch missing — re-run 'Install / Update'."),
    (r"Loading library user32\.dll[^\r\n]*failed \(error c0000020\)",
     "Wine user32.dll in the prefix could not be loaded (invalid image, "
     "status c0000020) — Install / Update repairs managed engine and prefix "
     "files automatically; custom prefixes need a matching Wine runtime."),
    (r"vkGetPhysicalDeviceSurfaceFormatsKHR|Can't open display|x11drv: Can't",
     "Display unavailable (no X/Wayland server)."),
    # Before the generic rule below, which diagnose() then leaves out: RADV
    # said which GPU loss it was, and the launcher acts on it (#464, #484).
    (radvguard.LOSS_PATTERN, radvguard.LOSS_CAUSE),
    (r"VK_ERROR_DEVICE_LOST|device removed|DXGI_ERROR|vkd3d.*fatal|"
     r"VK_ERROR_OUT_OF_DEVICE_MEMORY",
     GPU_CRASH),
    (r"Cannot allocate memory|OutOfMemory|std::bad_alloc",
     "Out of memory (RAM/VRAM)."),
    (r"wineserver.*version mismatch|wineserver binary was not upgraded",
     "Broken WineGDK packaging (wine vs wineserver mismatch) — rebuild the "
     "engine: 'bedrock-on-linux setup --force'."),
    # Wine only prints these when it is about to hand the process to the crash
    # debugger, so they are the game's own fatal fault rather than a first-
    # chance exception. Without this rule the launcher reported "No known
    # cause" for a reproducible crash (issues #115, #116, #129, #132).
    (_WAKE_ADDRESS_RACE_LOG, WAKE_ADDRESS_RACE),
    (r"wine: Unhandled page fault on \w+ access to [0-9A-Fa-f]+ at address|"
     r"wine: Unhandled exception 0xc0000005",
     UNLOCATED_CRASH),
    (r"Authentication failed|invalid_grant|login.*failed",
     "Microsoft sign-in failed in-game — sign in again "
     "(open the link, enter the code)."),
    # An encrypted build is licensed to a device at every launch, so this is
    # a launch failure and not only a download one. The account is out of
    # Store devices, and where they are given back is not in the message.
    (r"Device group is full", LICENCE_REFUSED),
    (_LICENCE_UNREACHABLE, LICENCE_UNREACHABLE),
    (_STORE_SESSION_REFUSED, STORE_SESSION_REFUSED),
    (r"\bInitialConnection[-_: ]*13(?!\d)",
     "LAN InitialConnection-13 — check that the host firewall allows "
     "Minecraft's inbound RakNet UDP 19132 and, on Windows, that the host "
     "network profile is Private."),
    (r"\bInitialConnection[-_: ]*25(?!\d)",
     "LAN InitialConnection-25 ('world full') — the host may have a stale "
     "NetherNet/RakNet session rather than a real capacity limit. On a "
     "Windows host, change its network profile from Public to Private, then "
     "toggle Multiplayer Game off/on and fully restart both games. This "
     "requires the host owner; otherwise use a correctly configured Bedrock "
     "Dedicated Server."),
    (r"\b(?:IncompatibleVersion|VersionMismatch|ProtocolVersionMismatch)\b|"
     r"\b(?:outdated client|outdated server)\b|"
     r"\bversion\s+mismatch\b|"
     r"\b(?:client|server|host)\s+(?:build|version)\b[^\r\n]{0,100}"
     r"\b(?:does not match|mismatch|incompatible)\b",
     "Minecraft client/host version mismatch — select exactly the host's "
     "Bedrock version/build before joining."),
    # Must come BEFORE the nodrv_CreateWindow rule: when SystemFunction036 is
    # unresolved, every Wine service and explorer.exe abort on RtlGenRandom, and
    # the *symptom* is a nodrv_CreateWindow / "explorer failed to start". That is
    # NOT a broken prefix or a GPU fault, so resetting the prefix can't fix it.
    (r"unimplemented function advapi32\.dll\.SystemFunction036|"
     r"forward 'cryptbase\.SystemFunction036'|"
     r"module not found for forward 'cryptbase",
     "Wine RNG unresolved (cryptbase.SystemFunction036) — re-run "
     "'Install / Update'; setup seeds the verified native RNG before wineboot "
     "and reinstalls it once if the prefix still aborts. Connect to the "
     "network for that download if the message persists."),
    (r"nodrv_CreateWindow|no driver could be loaded|"
     r"explorer process failed to start",
     "Wine prefix broken (Wine couldn't open a window)."),
    # Old GDK-Proton without the WineGDK XUser fork → xgameruntime stubs the
    # XUser calls. Require the xgameruntime/XUser context: a bare 0x80004001 /
    # E_NOTIMPL also appears in benign WindowsAppRuntime bootstrapper messages
    # ("Bootstrapper initialization failed looking for version 1.8"), and the
    # diagnose() guard below also drops this hit when the engine's own XUser
    # patches are in the log, or when the launch ran on the launcher's own
    # engine, which always has XUser (#528).
    (r"(?:XUserAddAsync|xgameruntime:.*XUser\w*).*"
     r"(?:unimpl|stub|not implemented|E_NOTIMPL|0x80004001)|"
     r"QueryApiImpl.*(?:unimpl|stub|not implemented|E_NOTIMPL|0x80004001)",
     "The GDK-Proton in use has no WineGDK XUser — reinstall the engine: "
     "'bedrock-on-linux setup --force'."),
    (_GAME_CONFIG_REFUSED, GAME_CONFIG_REFUSED),
]


# The launcher's own lines at the top of minecraft.log (bol.launch): what it
# knew before the game started, for whoever reads a log a player attached.
# They are not the game's output, so diagnose() does not read them: a
# sentence explaining a refused sign-in must not come back as a cause of its
# own.
GAME_LOG_TAG = "[BedrockOnLinux]"
_GAME_LOG_TAG_LINES = re.compile(r"(?m)^" + re.escape(GAME_LOG_TAG) + r" .*$")
# The launcher's line for a build it started on wine-uwp (a UWP build, #387).
# proton.log is then another launch's, an earlier one through GDK-Proton:
# #423 and #424 came with one, and it was read as the UWP build's.
# The launcher's line naming the engine of any launch: "Engine: <revision>",
# with ", chosen in Settings" for one the player chose over the pin.
ENGINE_LINE = "Engine:"
UWP_ENGINE_LINE = ENGINE_LINE + " wine-uwp"
_UWP_ENGINE = re.compile(r"(?m)^" + re.escape(GAME_LOG_TAG) + " "
                         + re.escape(UWP_ENGINE_LINE) + r"\b")
_ENGINE = re.compile(r"(?m)^" + re.escape(GAME_LOG_TAG) + " "
                     + re.escape(ENGINE_LINE) + r" *([^\r\n]*)$")


def game_log_engine(path):
    """The engine a game log's launch ran on, as its preamble names it.

    None for a log without the line: none written yet, or one from a
    launcher that did not write it.
    """
    try:
        with Path(path).open("rb") as stream:
            head = stream.read(4096).decode("utf-8", "ignore")
    except OSError:
        return None
    match = _ENGINE.search(head)
    return match.group(1).strip() if match else None


# The launcher's line on what became of the Xbox Live session it prepared.
XBOX_LINE = "Xbox Live:"
_XBOX = re.compile(r"(?m)^" + re.escape(GAME_LOG_TAG) + " "
                   + re.escape(XBOX_LINE) + r" *([^\r\n]*)")


def _game_log_xbox_line():
    """What minecraft.log's launch says of its Xbox Live session, or None."""
    try:
        with (LOGS / "minecraft.log").open("rb") as stream:
            head = stream.read(4096).decode("utf-8", "ignore")
    except OSError:
        return None
    match = _XBOX.search(head)
    return match.group(1).strip() if match else None


def last_xbox_signin():
    """How the last Xbox Live sign-in went, for doctor and a report: the
    failure this process last met, else the line the last launch opened its
    log with. None when there is neither.

    The window's own check and a sign-in fail without a game started, so
    without any line in minecraft.log.
    """
    diagnostic = xbl_preauth_diagnostic()
    if diagnostic:
        status = (f", HTTP {diagnostic['http_status']}"
                  if "http_status" in diagnostic else "")
        return (f"failed (stage: {diagnostic['stage']}{status}). "
                + xbl_preauth_error_message())
    line = _game_log_xbox_line()
    return "last launch: " + line if line else None


# The launcher's line at the end of minecraft.log: the status the game's
# session ended on, and how long that session lasted. It has been the game's
# own status since start.exe waits for the game (#486); before, it was
# start.exe's 0 whatever the game did.
EXIT_STATUS_LINE = "Exit status:"
_EXIT_STATUS = re.compile(r"(?m)^" + re.escape(GAME_LOG_TAG) + " "
                          + re.escape(EXIT_STATUS_LINE) + r" *(-?\d+)\b")


def game_log_exit_status(path):
    """The exit status a game log's session ended on, as the launcher wrote
    it at the end; None for a log without the line."""
    try:
        with Path(path).open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - 4096))
            tail = stream.read().decode("utf-8", "ignore")
    except OSError:
        return None
    found = _EXIT_STATUS.findall(tail)
    return int(found[-1]) if found else None


# Wine's line for a process that ends on an exception nothing handled, which
# the launcher asks for in every launch (WINEDEBUG err+seh, bol.launch). A
# fast-fail goes straight there: no debugger, no crash record, and with no
# line either the game just vanished, before its window or after (#486).
_UNHANDLED_EXCEPTION = re.compile(
    r"err:seh:NtRaiseException Unhandled exception code ([0-9a-f]{1,8})\b",
    re.I)
# The statuses of a program that stops itself on the spot: __fastfail's
# STATUS_STACK_BUFFER_OVERRUN, whatever check failed, and
# RaiseFailFastException's STATUS_FAIL_FAST_EXCEPTION.
FAST_FAIL_CODES = (0xC0000409, 0xC0000602)
FAST_FAIL_CRASH = (
    "Minecraft stopped itself with a fast-fail (Windows status 0x{code:08X}): "
    "a check inside the game, or inside a library it loads, failed and ended "
    "the process on the spot, so no crash record was written. Report it "
    "with 'Report a problem', which attaches the game log.")


def _unix_status(code):
    """What Wine's process exits with for a Windows exit ``code``: its low
    byte, or 1 when that byte is 0 and the code is not (ntdll's
    get_unix_exit_code)."""
    return 1 if code and not code & 0xFF else code & 0xFF


def unhandled_exception(text, status):
    """The cause to name when the game ended on an exception nothing
    handled, or None.

    Every Wine process of the session writes to the same log, so the line is
    the game's only when the session ended on the very status that code
    leaves (``status``, from the launcher's line); a log without that line
    proves nothing.
    """
    if status is None:
        return None
    codes = [int(code, 16) for code in _UNHANDLED_EXCEPTION.findall(text)]
    code = next((c for c in reversed(codes) if _unix_status(c) == status),
                None)
    if code is None:
        return None
    if code in FAST_FAIL_CODES:
        return FAST_FAIL_CRASH.format(code=code)
    return ("Minecraft ended on an exception nothing handled (Windows status "
            f"0x{code:08X}), so no crash record was written. Report it with "
            "'Report a problem', which attaches the game log.")


def last_launch_on_wine_uwp(path=None):
    """Whether minecraft.log is that of a build started on wine-uwp."""
    path = Path(LOGS / "minecraft.log" if path is None else path)
    try:
        with path.open("rb") as stream:
            head = stream.read(4096).decode("utf-8", "ignore")
    except OSError:
        return False
    return bool(_UWP_ENGINE.search(head))


def diagnose(quiet=False, launched=None):
    """Scan game logs and surface a likely cause.

    ``quiet`` returns the causes without printing them, for a problem report
    (bol.report) that carries them rather than shows them. ``launched`` is
    the folder of the build the launch that just ended started: one whose
    log shows DLLs of the game's own missing is then marked for the next
    PLAY to download it again (#524). Without it, nothing is marked.
    """
    from .raytracing import engine_log
    blobs = []
    # A UWP build's launch writes minecraft.log alone: the engine logs are an
    # earlier launch's, whose causes are not this one's. Proton's log is still
    # steam-<appid>.log while the game runs (#418).
    logs = ((LOGS / "minecraft.log",) if last_launch_on_wine_uwp() else
            (engine_log(LOGS) or LOGS / "proton.log", LOGS / "minecraft.log",
             LOGS / "winegdk-build.log"))
    for p in logs:
        if p.exists():
            try:
                # Initialisation proof is near the beginning of Proton's log,
                # while a crash is near the end. Diagnostic tracing can make
                # the file hundreds of MiB, so retain both edges without
                # loading the entire file merely to discard its middle.
                edge = 200000
                size = p.stat().st_size
                with p.open("rb") as stream:
                    if size <= edge * 2:
                        raw = stream.read()
                    else:
                        raw = stream.read(edge)
                        stream.seek(-edge, 2)
                        raw += b"\n[... log middle omitted ...]\n"
                        raw += stream.read(edge)
                blobs.append(_GAME_LOG_TAG_LINES.sub(
                    "", raw.decode("utf-8", "ignore")))
            except Exception:
                pass
    text = "\n".join(blobs)
    hits = [msg for pat, msg in _DIAG_RULES if re.search(pat, text, re.I)]
    unhandled = unhandled_exception(
        text, game_log_exit_status(LOGS / "minecraft.log"))
    if unhandled:
        hits.insert(0, unhandled)
    if WAKE_ADDRESS_RACE in hits:
        # Its address alone says which module failed.
        hits = [h for h in hits if h != UNLOCATED_CRASH]
    if radvguard.LOSS_CAUSE in hits:
        hits = [h for h in hits if h != GPU_CRASH]
    # Where the game stopped, read from the dump its crash wrote: what the
    # module was, which no log line says.
    crash = crashdump.reading(LOGS)
    if crash:
        hits = [crash] + [h for h in hits if h != UNLOCATED_CRASH]
        if _DXVK_NO_ADAPTER_CRASH.search(crash):
            hits.insert(1, DXVK_NO_ADAPTER)
        if (_WAKE_ADDRESS_RACE_CRASH.search(crash)
                and WAKE_ADDRESS_RACE not in hits):
            hits.insert(1, WAKE_ADDRESS_RACE)
    # The game never ran: xodus-cli died fetching the licence, and its panic
    # names login.live.com right before "failed to lookup address", which
    # the in-game sign-in rule reads as a failed sign-in (#308).
    if LICENCE_UNREACHABLE in hits or STORE_SESSION_REFUSED in hits:
        hits = [h for h in hits if not h.startswith(
            "Microsoft sign-in failed in-game")]
    # Nor is a new sign-in what an outage at Microsoft needs: during one the
    # game fails the same way, and the launcher's own line says so (#543).
    if XBOX_OUTAGE_MARK in (_game_log_xbox_line() or ""):
        hits = [XBOX_OUTAGE if h.startswith(
            "Microsoft sign-in failed in-game") else h for h in hits]
    # No answer at all is not a refusal: signing in again needs the network
    # that is missing.
    if LICENCE_UNREACHABLE in hits:
        hits = [h for h in hits if h != STORE_SESSION_REFUSED]
    # A full device group is refused through the same service, and that
    # message already says what to do about it.
    refusal = _licence_service_refusal(text)
    if refusal and LICENCE_REFUSED not in hits:
        hits.append(refusal)
    # Positive evidence wins: if the engine logged its XUser patches or a
    # successful pre-auth, WineGDK XUser IS present — drop any "no XUser" hit so
    # a benign HRESULT elsewhere can't tell the user to reinstall a working
    # engine.
    if re.search(r"InitializeApiImplEx2 patched|preauth: loaded user/XSTS", text):
        hits = [h for h in hits if "no WineGDK XUser" not in h]
    # A refused MicrosoftGame.config fails every Gaming Runtime call after
    # it, QueryApiImpl's included: that E_NOTIMPL is the config's doing, and
    # the engine has XUser (#420).
    if GAME_CONFIG_REFUSED in hits:
        hits = [h for h in hits if "no WineGDK XUser" not in h]
    # The rule is for an engine the launcher does not manage. The GDK engines
    # it installs are GDK-Proton-xuser, WineGDK built with its XUser, and
    # wine-uwp runs no Gaming Runtime at all; minecraft.log names the engine
    # a launch ran on when it is one of them, and no other gets that line.
    # Reinstalling one brings the same pinned files back. Minecraft Dungeons
    # on native32, whose config the engine reads since native31, was still
    # told to reinstall the engine it had, and that changed nothing (#528).
    # In #420 the rule had matched the engine's own line about a Gaming
    # Runtime class it does not implement, written by the very function
    # that hands out its XUser.
    if game_log_engine(LOGS / "minecraft.log"):
        hits = [h for h in hits if "no WineGDK XUser" not in h]
    if re.search(r"preauth: loaded user/XSTS", text, re.I) and not re.search(
            r"native XGame identity loaded", text, re.I):
        hits.append("Xbox credentials loaded, but the native XGame identity "
                    "did not initialize. Reinstall/update the managed engine "
                    "and attach the diagnostics log if online tabs stay locked.")
    # Only report software rendering when every enumerated device is llvmpipe.
    devices = re.findall(r"Found device:\s*(.+)", text)
    software_only = bool(
        devices and all("llvmpipe" in device.lower() for device in devices)
    )
    if software_only:
        hits.append("Running on software rendering (llvmpipe) — your GPU's "
                    "Vulkan driver isn't active, so the game runs on the CPU "
                    "(slow, and the Play screen may render black). Reboot, or "
                    "(re)install/enable your GPU's Vulkan drivers.")
    # WineD3D is relevant only when a real adapter was turned down.
    dxvk_refused = re.search(_DXVK_REFUSED, text, re.I)
    no_dxvk_adapter = re.search(
        r"DXVK:\s*No adapters found|Failed to initialize DXVK",
        text,
        re.I,
    )
    # A Chromebook got from "Game closed (exit 84)", the access violation
    # above, to a world by turning the legacy renderer on (#302): Venus
    # forwards Vulkan to the host, and Minecraft's Direct3D 12 path through
    # vkd3d-proton did not survive it.
    crashed = any("memory access violation" in hit for hit in hits)
    if crashed and _virtio_gpu(text):
        hits.append("This system draws through a virtual GPU (virtio-gpu, as "
                    "in ChromeOS's Linux container or a virtual machine), "
                    "which Minecraft's Direct3D 12 renderer can crash on. "
                    "Turn on Settings ▸ Advanced ▸ Legacy compatibility "
                    "renderer: on a Chromebook, that is what got the game "
                    "running. It costs visual quality and ray tracing.")
    if (dxvk_refused and no_dxvk_adapter and not software_only
            and DXVK_NO_ADAPTER not in hits):
        hits.append(DXVK_NO_ADAPTER)
    # No Vulkan at all is no GPU DXVK turned down, and the page fault that
    # follows is DXVK's own, in dxgi.dll (#526).
    no_vulkan = vulkan_unavailable(text)
    if no_vulkan:
        hits = [h for h in hits if h not in (UNLOCATED_CRASH, DXVK_NO_ADAPTER)]
        hits.insert(1 if crash else 0, no_vulkan)
    # The game's executable never ran, so this comes first: nothing else the
    # log holds is the game's doing.
    missing = missing_game_dlls(text)
    if missing:
        hits.insert(0, _missing_files_message(
            missing, _missing_files_repair(missing, launched)))
    # Nor did Wine, when the container it runs in could not be made.
    stopped = container.launch_problem(LOGS / "minecraft.log")
    if stopped:
        hits.insert(0, stopped)
    # Proton's first process dies on SELinux's execmod rule without a line
    # in any log (#380), so this is checked on the system, not the log: always
    # when the boolean is known to be off, and on an openSUSE Flatpak, which
    # cannot read it, when nothing else explains the failure.
    #
    # Once Wine has run, the log can say it outright: Wine relocates a DLL
    # with text relocations in place and then cannot make it executable
    # again ("noexec filesystem?"). That is how GameInput's redistributable
    # failed on a Tumbleweed Flatpak and the game kept asking to install a
    # component it already had (#388).
    refused_exec = re.search(
        r"failed to set \w+ protection on .* section \S+, noexec filesystem",
        text)
    selinux_problem = selinux.problem(failed=bool(refused_exec))
    if selinux_problem and (
            not hits or refused_exec
            or selinux.execmod_state() == selinux.DENIED):
        hits.insert(0, selinux_problem)
    elif refused_exec:
        hits.insert(0, "Wine could not make a Windows library executable "
                       "(\"noexec filesystem?\" in the log): the launcher's "
                       f"data folder ({DATA}) is on a file system mounted "
                       "noexec. Move it to one that allows programs to run, "
                       "with Settings ▸ Advanced ▸ Storage, or remount it without "
                       "noexec.")
    # Check the field itself, not the log: an override that breaks the launch
    # can leave nothing in the log to match on, which is how issue #134 ended
    # in three full reinstalls.
    overrides = launcher_owned_overrides(load_settings().get("custom_env"))
    if overrides:
        said = ("Custom environment variables override launcher settings: "
                "%s. Clear the Advanced custom-environment field and launch "
                "again before reinstalling anything" % ", ".join(overrides))
        if "PROTON_USE_WINED3D" in overrides:
            said += (" — PROTON_USE_WINED3D forces the legacy renderer, which "
                     "Minecraft's menu can crash on. Use the Renderer "
                     "setting instead")
        hits.append(said + ".")
    played = selected_edition(load_settings())
    # Minecraft Education signs in with a school or work account of its own:
    # no Xbox account to miss (#351).
    if not msa_signed_in() and (played or {}).get("xbox_live", True):
        if is_bedrock(played):
            hits.append("No Microsoft account linked — the game runs, but in "
                        "offline mode: single-player worlds and LAN play "
                        "only. Click 'Sign in' before PLAY for Realms, "
                        "servers, the Marketplace and Xbox friends.")
        else:
            hits.append(f"No Microsoft account linked — {played['name']} "
                        "cannot sign in to Xbox Live. Click 'Sign in' "
                        "before PLAY.")
    if quiet:
        return hits
    if hits:
        warn("Likely cause:")
        for h in dict.fromkeys(hits):
            warn("  • " + h)
    else:
        info(f"No known cause. Logs: {LOGS}")
    return hits
