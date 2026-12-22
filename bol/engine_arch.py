"""bol.engine_arch — which game engine this computer runs (#250).

There are two managed engines. The x86-64 one is what every computer has
always run: on an ARM computer it runs whole through an x86-64 emulator
registered with the kernel (bol.hostarch), Wine, vkd3d-proton and the
graphics driver included. The experimental ARM64EC one is an aarch64 build
of the same engine, made the way Valve's Proton ARM64 is: Wine, vkd3d-proton,
DXVK and the GPU driver are native code, and FEX-Emu, loaded into the Wine
process as ``libarm64ecfex.dll``, translates only the x86-64 game and the
x86-64 DLLs it loads (docs/ARM64EC.md).

The ARM64EC engine is only offered where it can run: an aarch64 kernel with
4 KiB memory pages -- Wine's ARM64 support needs them, so on Apple silicon it
is offered inside muvm, where the launcher already starts itself again
(bol.hostarch) -- and a launcher that pins a published build of it. An empty
``WINEGDK_ARM64_BUILD_REV`` means there is none yet: the choice is hidden,
and nothing reports the absence. Whenever the choice cannot be honoured the
x86-64 engine runs, so a player is never left without one.

The setting is ``engine_arch``: none (or "auto") for Automatic, "arm64ec" or
"x86_64"; ``BOL_ENGINE_ARCH`` overrides it for one run, any of the three.
Automatic runs the ARM engine for a new setup, where it is offered and
nothing is known to keep it from running (#455): there the x86-64 engine
runs all of Wine through an x86-64 emulator, which is slower, and box64
cannot run its wineserver at all on a Raspberry Pi's Debian 13. A Wine
prefix the x86-64 engine made keeps the x86-64 engine (#442,
bol.prefix.prefix_made_by): a setup that works is not moved onto an engine
few ARM computers have run, which a prefix that boots does not prove right.
One that never came up is no such setup. When the ARM engine cannot create
the Wine prefix, the launch goes on with the x86-64 engine
(bol.gamesetup.boot_prefix_or_x86), which has then made it; the failure is
recorded for that ARM build, so that the ARM engine chosen in Settings is
not tried at every launch either, until a new build or until the player
tries it again.

Which revision of the x86-64 engine runs is the launcher's own pin unless
the player chose another one in Settings ▸ Advanced ▸ Game engine: the
``engine_rev`` setting, or ``BOL_ENGINE_REV`` for one run. Empty is
"Automatic", the pin, which moves with each launcher update. A chosen
revision is any engine this repository published, newer or older: it is
downloaded beside its published SHA-256 and checked against its own
manifest, but not against the reviewed hashes this launcher pins, which
belong to one revision only (``Engine.reviewed``).

The same setting can name an engine that is not this project's:
``cachyos`` is GDK-Proton-CachyOS, a community build with releases, a folder
and a runtime of its own (``Engine.community``, bol.cachyos, #532).
"""
# SPDX-License-Identifier: MIT

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from . import config, hostarch

X86_64 = "x86_64"
ARM64EC = "arm64ec"
CHOICES = (X86_64, ARM64EC)
# The setting's absence says it too.
AUTO = "auto"
SETTING = "engine_arch"
ENV = "BOL_ENGINE_ARCH"
# The x86-64 engine revision the player chose instead of the launcher's pin.
REV_SETTING = "engine_rev"
REV_ENV = "BOL_ENGINE_REV"
# What that setting holds for GDK-Proton-CachyOS (bol.cachyos). A launcher
# from before it takes the name for a revision nobody published, says so and
# plays with its own engine.
COMMUNITY = "cachyos"
# A revision names a release tag (engine-<rev>) and a file
# (GDK-Proton-xuser-<rev>.tar.gz): nothing that could leave either.
_REV_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")

# How the ARM64EC engine is started (bol.prefix.proton_umu_cmd): "direct"
# runs its proton script on this system, "umu" through umu-launcher and the
# Steam Linux Runtime 4 arm64 container its toolmanifest asks for.
RUNNER_ENV = "BOL_ARM64_RUNNER"
DIRECT = "direct"
UMU = "umu"
# Steam Linux Runtime 4 (arm64), the runtime GE-Proton11-aarch64's
# toolmanifest.vdf names.
SLR4_ARM64_APPID = "4185400"
# The Steam Linux Runtimes umu-launcher sets up, by the appid an engine's
# toolmanifest.vdf asks for: the folder umu keeps each in, and what is in it
# once it is unpacked. Runtime 3 is this project's x86-64 engine's, runtime 4
# GDK-Proton-CachyOS's.
SLR3_APPID = "1628350"
SLR4_APPID = "4183110"
STEAM_RUNTIMES = {
    SLR3_APPID: ("steamrt3", "sniper_platform_*"),
    SLR4_APPID: ("steamrt4", "steamrt4_platform_*"),
    SLR4_ARM64_APPID: ("steamrt4-arm64", "steamrt4_platform_*"),
}
X86_RUNTIMES = (SLR3_APPID, SLR4_APPID)
_TOOL_APPID_RE = re.compile(r'"require_tool_appid"\s+"(\d{1,12})"')
# The ARM64EC engine's Unix side is built in Steam Linux Runtime 4 (Debian 13),
# so outside that container it needs this system's C library to be at least
# as new: Debian 13, Ubuntu 25.04, Fedora 42 (and its Asahi Remix) have it.
GLIBC_MIN = (2, 41)

_ALIASES = {
    "x86_64": X86_64, "x86-64": X86_64, "amd64": X86_64, "x64": X86_64,
    "arm64ec": ARM64EC, "arm64": ARM64EC, "aarch64": ARM64EC,
    "auto": AUTO, "automatic": AUTO,
}
# The ARM build that could not create the Wine prefix, in DATA.
FAILURE_NAME = "arm-engine-failed.json"
_ARM_MACHINES = {"aarch64", "arm64"}


def normalise(value):
    """A choice from a setting or the environment, or None."""
    if not isinstance(value, str):
        return None
    return _ALIASES.get(value.strip().lower())


def chosen(settings=None, environ=None):
    """The choice as made: ``X86_64``, ``ARM64EC`` or ``AUTO``."""
    environ = os.environ if environ is None else environ
    override = normalise(environ.get(ENV, ""))
    if override:
        return override
    if settings is None:
        from .util import load_settings
        settings = load_settings()
    return normalise(settings.get(SETTING)) or AUTO


def requested(settings=None, environ=None):
    """The engine the player asked for, whether or not it can run here:
    Automatic's answer when they left it to the launcher."""
    choice = chosen(settings, environ)
    return automatic(environ) if choice == AUTO else choice


def automatic(environ=None):
    """Automatic's engine: the ARM one wherever it is offered and nothing,
    a failure of its own included, is known to keep it from running --
    unless the x86-64 engine already made this profile's Wine prefix."""
    if not offered() or problem(environ) is not None:
        return X86_64
    return X86_64 if prefix_maker() == X86_64 else ARM64EC


def prefix_maker():
    """Which kind of engine made the Wine prefix this profile plays in
    (bol.prefix.prefix_made_by): X86_64, ARM64EC, or None for none yet.
    X86_64 when it cannot be looked at: what runs is not moved."""
    try:
        from .prefix import active_prefix, prefix_made_by
        return prefix_made_by(active_prefix())
    except Exception:  # noqa: BLE001 - keep the engine that runs
        return X86_64


def arch_of_rev(rev):
    """The kind of engine a revision names: the ARM builds are arm64ec-*."""
    return ARM64EC if str(rev or "").startswith("arm64ec") else X86_64


def host_supports_arm64ec():
    """An aarch64 kernel with the 4 KiB pages Wine's ARM64 support needs.

    Inside muvm the launcher sees the microVM's kernel, whose pages are
    4 KiB, so Apple silicon counts there and only there.
    """
    return (hostarch.machine() in _ARM_MACHINES
            and hostarch.page_size() == 4096)


def build_available():
    """Whether this launcher pins a published ARM64EC engine."""
    return bool((config.WINEGDK_ARM64_BUILD_REV or "").strip())


def offered():
    """Whether the ARM64EC choice is shown at all."""
    return host_supports_arm64ec() and build_available()


def host_glibc():
    """This system's glibc version as a tuple, or None when it has none
    (musl) or does not say."""
    try:
        text = os.confstr("CS_GNU_LIBC_VERSION") or ""
    except (AttributeError, OSError, ValueError):
        return None
    name, _, version = text.partition(" ")
    if name != "glibc":
        return None
    parts = []
    for piece in version.split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) or None


def runner(environ=None):
    """How the ARM64EC engine starts: ``DIRECT`` unless asked for ``UMU``.

    umu-launcher's Steam Linux Runtime 4 arm64 container is not dependable
    yet: on aarch64 its pressure-vessel exits with status 1 before Proton
    starts, and a second run stops on KeyError 'steamrt4-arm64' while
    updating it (umu#716, reported against 1.4.4; the 1.4.3 we pin has the
    same code). The same GE-Proton aarch64 build that fails there runs when
    its proton script is started directly, so that is the default, and
    ``BOL_ARM64_RUNNER=umu`` keeps the container one switch away for when
    umu can do it.
    """
    environ = os.environ if environ is None else environ
    value = (environ.get(RUNNER_ENV) or "").strip().lower()
    return UMU if value == UMU else DIRECT


def steam_runtime(root):
    """The appid of the Steam Linux Runtime the engine at ``root`` runs in,
    as its toolmanifest.vdf says; None when it does not."""
    try:
        text = (Path(root) / "toolmanifest.vdf").read_text(
            encoding="utf-8", errors="replace")
    except (OSError, TypeError):
        return None
    match = _TOOL_APPID_RE.search(text)
    return match.group(1) if match else None


def _glibc_text(version):
    return ".".join(str(part) for part in version)


def _failure_path():
    return Path(config.DATA) / FAILURE_NAME


def arm_failure():
    """The record of this launcher's ARM build failing to create the Wine
    prefix, or None. A record about another build does not count: a new
    ARM engine is tried again."""
    try:
        data = json.loads(_failure_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (not isinstance(data, dict) or not data.get("rev")
            or data["rev"] != (config.WINEGDK_ARM64_BUILD_REV or "").strip()):
        return None
    return data


def remember_arm_failure(rev, reason):
    """Record that the ARM build ``rev`` could not create the Wine prefix."""
    path = _failure_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps({
        "rev": rev, "reason": str(reason or "").strip(),
        "date": time.strftime("%Y-%m-%d")}), encoding="utf-8")
    os.replace(temporary, path)


def forget_arm_failure():
    """Try the ARM engine again at the next PLAY."""
    try:
        _failure_path().unlink()
    except OSError:
        pass


def failure_problem():
    """The recorded failure of this ARM build, in a sentence, or None."""
    failed = arm_failure()
    if not failed:
        return None
    reason = failed.get("reason") or "wineboot failed."
    return (f"The ARM engine ({failed['rev']}) could not create the Wine "
            f"prefix on {failed.get('date') or 'an earlier launch'}: "
            f"{reason} The x86-64 engine runs instead; Settings ▸ "
            "Advanced ▸ ARM engine can try the ARM engine again.")


def problem(environ=None, failures=True):
    """Why the ARM64EC engine cannot run here, in a sentence, or None.

    ``failures``: a failure of this ARM build recorded on this computer
    counts too (arm_failure).
    """
    if hostarch.machine() not in _ARM_MACHINES:
        return ("The ARM engine is for ARM computers; this one is "
                f"{hostarch.machine() or 'not ARM'}.")
    if hostarch.page_size() != 4096:
        return (f"This kernel uses {hostarch.page_size() // 1024} KiB memory "
                "pages, and the ARM engine needs 4 KiB ones: install muvm, "
                "which BedrockOnLinux starts itself in by itself.")
    if not build_available():
        return "This version of BedrockOnLinux has no ARM engine yet."
    if runner(environ) == DIRECT:
        have = host_glibc()
        if have is None or have < GLIBC_MIN:
            found = f"glibc {_glibc_text(have)}" if have else "no glibc"
            return (f"The ARM engine needs glibc {_glibc_text(GLIBC_MIN)} or "
                    f"newer, and this system has {found}. It runs on Debian "
                    "13, Ubuntu 25.04, Fedora 42 or newer.")
    if failures:
        return failure_problem()
    return None


def active(settings=None, environ=None):
    """The engine that really runs: ARM64EC only when asked for and able."""
    if requested(settings, environ) != ARM64EC:
        return X86_64
    return X86_64 if problem(environ) else ARM64EC


def fallback_notice(settings=None, environ=None):
    """What to tell a player who asked for the ARM engine and gets the
    x86-64 one, or None. Silent on x86-64 computers unless it was asked for
    there explicitly, and silent while no ARM engine is published."""
    if requested(settings, environ) != ARM64EC:
        return None
    if not build_available() and hostarch.machine() in _ARM_MACHINES:
        return None
    reason = problem(environ)
    if not reason:
        return None
    return reason + " Using the x86-64 engine instead."


@dataclass(frozen=True)
class Engine:
    """One managed engine: what it is called, its pin and where it lives."""

    arch: str
    build_rev: str
    archive_sha256: str
    out: Path
    # False for a revision the player chose (chosen_rev): its archive is
    # checked against the SHA-256 published beside it, its tree against its
    # own manifest, and the pins this launcher carries for its own revision
    # do not apply to it.
    reviewed: bool = True
    # True for GDK-Proton-CachyOS (bol.cachyos): another project's Proton,
    # with none of this one's Wine patches, manifest or vkd3d payloads.
    community: bool = False

    @property
    def manifest_arch(self):
        """The ``arch`` its engine-manifest.json declares."""
        return "aarch64" if self.arch == ARM64EC else "x86_64"

    @property
    def asset(self):
        return f"GDK-Proton-xuser-{self.build_rev}.tar.gz"

    @property
    def host_pe_dir(self):
        """The engine directory whose DLLs fill the prefix's system32."""
        return ("files/lib/wine/aarch64-windows" if self.arch == ARM64EC
                else "files/lib/wine/x86_64-windows")

    @property
    def label(self):
        return "ARM64EC" if self.arch == ARM64EC else "x86-64"


def valid_rev(value):
    """``value`` as an engine revision, or None when it cannot be one."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.lower() == COMMUNITY:
        return COMMUNITY
    return value if _REV_RE.fullmatch(value) else None


def chosen_rev(settings=None, environ=None, pinned=None):
    """The x86-64 engine revision the player chose instead of the pinned
    one, COMMUNITY for GDK-Proton-CachyOS, or None for Automatic. Choosing
    the pinned revision is Automatic."""
    environ = os.environ if environ is None else environ
    value = valid_rev(environ.get(REV_ENV, ""))
    if value is None:
        if settings is None:
            from .util import load_settings
            settings = load_settings()
        value = valid_rev(settings.get(REV_SETTING))
    pinned = config.WINEGDK_BUILD_REV if pinned is None else pinned
    return value if value and value != pinned else None


# The first x86-64 engine whose XUser signs Minecraft in with the Xbox Live
# session the launcher prepares through Xodus (patch 0021, #386). Since 3.0.0
# there is no OAuth refresh token for an older engine to trade, so on one the
# game starts but stays signed out (#447).
XBOX_SIGNIN_REV = "wow64-archs-native28"
_NATIVE_REV_RE = re.compile(r"wow64-archs-native(\d+)")


def predates_xbox_signin(rev):
    """Whether ``rev`` is an x86-64 engine older than XBOX_SIGNIN_REV."""
    match = _NATIVE_REV_RE.fullmatch(rev or "")
    first = _NATIVE_REV_RE.fullmatch(XBOX_SIGNIN_REV)
    return bool(match) and int(match.group(1)) < int(first.group(1))


def x86_engine(pinned_rev, archive_sha256, out, settings=None, environ=None):
    """This project's x86-64 engine at ``out``: the pinned revision, or the
    one the player chose instead (chosen_rev). With the community engine
    chosen it is the pinned one, which plays when that one cannot be had."""
    chosen = chosen_rev(settings, environ, pinned=pinned_rev)
    if chosen and chosen != COMMUNITY:
        return Engine(X86_64, chosen, "", out, reviewed=False)
    return Engine(X86_64, pinned_rev, archive_sha256, out)


def installed_rev(root):
    """The revision the engine tree at ``root`` says it is, or None."""
    try:
        payload = json.loads((Path(root) / "engine-manifest.json")
                             .read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    return valid_rev(payload.get("build_rev")) if isinstance(payload, dict) \
        else None


def x86_engine_at(out, pinned_rev, archive_sha256=""):
    """The x86-64 engine installed at ``out``: the revision its manifest
    names, which is what will run, whatever the setting says now; the one
    the setting asks for while there is no readable tree."""
    rev = installed_rev(out)
    if rev is None:
        return x86_engine(pinned_rev, archive_sha256, out)
    if rev == pinned_rev:
        return Engine(X86_64, rev, archive_sha256, out)
    return Engine(X86_64, rev, "", out, reviewed=False)


def engine(arch=X86_64):
    """The managed engine of ``arch``, from the pins this launcher carries
    and the x86-64 revision the player may have chosen."""
    if arch == ARM64EC:
        return Engine(ARM64EC, config.WINEGDK_ARM64_BUILD_REV,
                      config.WINEGDK_ARM64_ARCHIVE_SHA256,
                      config.WINEGDK_ARM64_OUT)
    return x86_engine(config.WINEGDK_BUILD_REV, config.WINEGDK_ARCHIVE_SHA256,
                      config.WINEGDK_OUT)


def _same_path(a, b):
    try:
        return Path(a).expanduser().resolve(strict=False) == \
            Path(b).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, TypeError, ValueError):
        return False


def engine_for_path(path, x86_out=None, arm_out=None):
    """The managed engine installed at ``path``, or None for any other.

    Which engine a tree is follows from where it is, not from the setting:
    a profile already playing keeps the engine it started on.
    """
    if not path:
        return None
    if _same_path(path, x86_out or config.WINEGDK_OUT):
        return x86_engine_at(x86_out or config.WINEGDK_OUT,
                             config.WINEGDK_BUILD_REV,
                             config.WINEGDK_ARCHIVE_SHA256)
    if build_available() and _same_path(path, arm_out or config.WINEGDK_ARM64_OUT):
        return engine(ARM64EC)
    from . import cachyos
    return cachyos.engine_at(path)


def summary(settings=None, environ=None):
    """For `doctor`: which engine runs, and how the game is translated."""
    arch = active(settings, environ)
    if arch == ARM64EC:
        how = ("its proton script on this system" if runner(environ) == DIRECT
               else "umu and Steam Linux Runtime 4 (arm64)")
        return (f"ARM64EC {config.WINEGDK_ARM64_BUILD_REV} (experimental): "
                f"native Wine, FEX-Emu inside the prefix; started through {how}")
    rev = chosen_rev(settings, environ)
    if rev == COMMUNITY:
        from . import cachyos
        if cachyos.problem() is None:
            return cachyos.summary(settings)
        text = (f"x86-64 {config.WINEGDK_BUILD_REV} ({cachyos.NAME}, chosen "
                "in Settings, is for x86-64 computers)")
    else:
        text = (f"x86-64 {rev}, chosen in Settings instead of "
                f"{config.WINEGDK_BUILD_REV}" if rev
                else f"x86-64 {config.WINEGDK_BUILD_REV}")
    if hostarch.machine() in _ARM_MACHINES:
        text += ", all of it through the x86-64 emulator"
        if offered():
            reason = problem(environ)
            if reason:
                text += f" (ARM engine unavailable: {reason})"
            elif chosen(settings, environ) == X86_64:
                text += " (x86-64 chosen; the ARM engine can run here)"
            else:
                text += (" (Automatic keeps the x86-64 engine that made this "
                         "Wine prefix; the ARM engine can run here and be "
                         "chosen in Settings)")
    return text


def arm_engine_hint(settings=None, environ=None):
    """For a Wine prefix the x86-64 engine could not create on an ARM
    computer where the ARM engine can run: the way out. The x86-64 engine
    was chosen, or Automatic kept the one that made the prefix. None
    anywhere else."""
    if (hostarch.machine() not in _ARM_MACHINES or not offered()
            or problem(environ) or requested(settings, environ) != X86_64):
        return None
    return ("This computer can run the ARM engine, whose Wine runs natively "
            "instead of through the x86-64 emulator: choose it in Settings "
            "▸ Advanced ▸ ARM engine.")
