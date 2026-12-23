"""bol.report — "Report a problem": what is collected, and how it leaves.

A bug report that says "it lags" cannot be answered. This gathers what the
answer needs -- the launcher and how it was installed, the pinned and the
installed components, the Minecraft build, the distribution, the session,
the graphics card and its driver, the settings that change behaviour and the
tail of the logs -- so one click sends all of it with the player's own words.

Three rules hold the design together:

* Nothing is personal. Every piece is passed through bol.scrub as it is
  collected, so what the preview shows is what is sent, and the finished text
  goes through it once more on the way out (Report._out). There is no other
  way out of this module.

* Nothing leaves without a click. collect() only reads this machine. send()
  and open_in_browser() are the two ways out, and both are called from a
  button or a confirmed command, never from a timer.

* The player sees where it goes. destination() names the host, and the
  window and the command print it before anything is sent.

How it leaves: the launcher cannot hold a GitHub credential, so either a
small relay files the issue on its behalf (relay/, RELAY_URL below), or --
always available, and the only way until a relay is deployed -- the browser
opens GitHub's own new-issue form with the summary filled in and the full
report saved to a file to attach.
"""
# SPDX-License-Identifier: MIT

import json
import os
import platform
import re
import shutil
import ssl
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlsplit

from . import neterrors, reportsig, scrub
from .config import (
    APP,
    CACHE,
    DATA,
    LOGS,
    OPENSSL_XCURL_REV,
    PRETTY,
    SELF_REPO,
    UMU_VERSION,
    VERSION,
    WINE_UWP_PREFIX,
    WINEGDK_BUILD_REV,
    XODUS_DIR,
    XODUS_REV,
    XODUS_WEBVIEW_REV,
)
from .i18n import tr

# The relay that files reports as issues (docs/report-relay.md). Empty: the
# browser is the only way out. A host named here is listed by bol.netpolicy
# with every other host the launcher contacts, and tests/test_netpolicy.py
# then requires the README to name it too.
RELAY_URL = "https://reports.linesia.net/v1/report"
# One run's override, for a packager's own relay or a test: a URL, or "off".
RELAY_ENV = "BOL_REPORT_RELAY"

ISSUE_REPO = SELF_REPO
ISSUES_URL = f"https://github.com/{ISSUE_REPO}/issues"
PROTOCOL = 1

MAX_TITLE = 120
MAX_COMMENT = 4000
# What a relay accepts in one request, and what the launcher never exceeds.
MAX_PAYLOAD = 400_000
# GitHub answers 414 a little past 8 kB of URL; stay well under.
MAX_URL = 6000

# The logs a report may carry, and how much of each: (name, title, bytes,
# included unless unticked). Anything else in the logs folder stays there --
# notably xcurl.log, which records the bodies of Xbox Live answers.
LOG_FILES = (
    ("minecraft.log", "Game log (minecraft.log)", 96_000, True),
    ("proton.log", "Engine log (proton.log)", 96_000, True),
    # Where the game stopped, from the dump its crash wrote (bol.crashdump):
    # the module the faulting address is in, which no log names.
    ("crash.txt", "Where Minecraft crashed (crash.txt)", 24_000, True),
    ("minecraft.log.prev", "Previous game log", 32_000, False),
    ("crash.txt.prev", "Where the previous launch crashed", 24_000, False),
    ("store-download.log", "Minecraft download log", 24_000, True),
    ("store-login.log", "Store sign-in log", 16_000, True),
    ("xbox-login.log", "Xbox Live sign-in log", 16_000, True),
    ("native-login.log", "Online sign-in log", 16_000, True),
    ("injector.log", "DLL injector log", 16_000, True),
    ("slr-locales.log", "Container locales log", 8_000, True),
    ("virtual-desktop.log", "Virtual desktop log", 8_000, True),
    ("fullscreen-nudge.log", "Fullscreen helper log", 8_000, True),
    # The UWP builds' (#387): what wine-uwp's own steps printed. A failed
    # prefix or install said only its last lines in the error (#419, #422).
    ("wine-uwp-prefix.log", "UWP prefix log", 16_000, True),
    ("wine-uwp-install.log", "UWP install log", 16_000, True),
)
# The game's own content log (#476): what Minecraft made of the packs a world
# or a server sent -- a texture it could not find, a file it could not read.
# The game writes one a session, and only while "Enable Content Log File" is on
# in its Creator settings, into the logs folder beside its data: Roaming for
# the GDK builds, the package's LocalState for the UWP ones (wine-uwp).
_CONTENT_LOG_FOLDERS = (
    "drive_c/users/*/AppData/Roaming/Minecraft Bedrock/logs",
    "drive_c/users/*/AppData/Roaming/Minecraft Bedrock Preview/logs",
    "drive_c/users/*/AppData/Local/Packages/"
    "Microsoft.MinecraftUWP_8wekyb3d8bbwe/LocalState/logs",
)
CONTENT_LOG_LIMIT = 32_000
# wineuwp-install's progress, a line per block written: thousands of lines
# that would push what it said out of the part of its log a report keeps.
_PROGRESS_LINE = re.compile(r"^PROGRESS \d+ \d+$")
_HEAD_LINES = 40

# Launcher settings worth a line in a report. Anything not named here is not
# reported: a path, a URL or a name could be in it.
SETTINGS_REPORTED = (
    "proton_source", "renderer", "limit_frame_rate", "ray_tracing",
    "input_backend", "confine_cursor", "diagnostics", "close_on_launch",
    "auto_update_game", "xbl_presence", "injector_auto_enable",
    "injector_dll_type", "injector_delay", "injector_early", "controller_nav",
    "mc_edition", "mc_version", "network_updates", "update_channel",
    "warn_offline_play", "server_browser", "xbl_sign_in",
)
_SCALAR = (str, int, float, bool)


class ReportError(Exception):
    """The report could not be sent; the message is for the player."""


class Filed(str):
    """What send() returns: the issue's URL, and whether the relay filed it
    (duplicate False) or found the same problem already open and filed
    nothing (duplicate True; the URL is that issue's). A str, so a caller
    that only wants the link still gets one."""
    duplicate = False
    number = None


@dataclass
class Piece:
    """One part of a report, already scrubbed. `included` is the checkbox."""
    key: str
    title: str
    text: str
    kind: str = "info"            # "info": in the summary; "log": attached
    included: bool = True
    note: str = ""


@dataclass
class Report:
    scrubber: scrub.Scrubber
    pieces: list = field(default_factory=list)
    title: str = ""
    comment: str = ""
    # True while the title and the comment are still exactly what the
    # launcher wrote itself (an error it offered to report): only such a
    # report may be found to be one already filed (bol/reportsig.py).
    automatic: bool = False

    # ------------------------------------------------------- the only exit
    def _out(self, text, prose=False):
        """Everything that leaves goes through here, whatever built it."""
        return self.scrubber.text(text, prose=prose)

    def add(self, key, title, raw, kind="info", included=True, note=""):
        text = self._out(raw).strip()
        if text:
            self.pieces.append(Piece(key, title, text, kind, included, note))

    def set_message(self, title, comment):
        """The player's own words, cleaned like the rest."""
        title = " ".join(str(title or "").split())
        self.title = self._out(title, prose=True)[:MAX_TITLE].strip()
        self.comment = self._out(str(comment or "").strip(),
                                 prose=True)[:MAX_COMMENT].strip()

    def included(self, kind=None):
        return [piece for piece in self.pieces if piece.included
                and (kind is None or piece.kind == kind)]

    def piece(self, key):
        return next((p for p in self.pieces if p.key == key), None)

    # ------------------------------------------------------------ renders
    def summary(self):
        """The system information, as one block of plain text."""
        blocks = [f"== {piece.title} ==\n{piece.text}"
                  for piece in self.included("info")]
        return self._out("\n\n".join(blocks))

    def attachments(self):
        """[(name, text)] for the logs, trimmed to what one request holds."""
        budget = MAX_PAYLOAD - len(self.summary()) - len(self.comment) - 2000
        out = []
        for piece in self.included("log"):
            text = self._out(piece.text)
            if len(text) > budget:
                text = _tail(text, max(budget, 0))
            if not text:
                continue
            budget -= len(text)
            out.append((piece.title, text))
        return out

    def full_text(self):
        """The whole report as one text file, for the browser route."""
        parts = [f"{PRETTY} problem report", "",
                 "Title: " + (self.title or "(none)"), "",
                 "What happened:", self.comment or "(no comment)", "",
                 self.summary()]
        for name, text in self.attachments():
            parts += ["", "=" * 72, name, "=" * 72, text]
        return self._out("\n".join(parts), prose=True) + "\n"

    def payload(self):
        """What the relay receives."""
        return {
            "v": PROTOCOL,
            "launcher": VERSION,
            "auto": bool(self.automatic),
            "title": self._out(self.title, prose=True),
            "comment": self._out(self.comment, prose=True),
            "summary": self.summary(),
            "attachments": [{"name": name, "text": text}
                            for name, text in self.attachments()],
        }

    def removed(self):
        """'12 names, 3 tokens, 5 lines removed' -- what the pass took out."""
        stats = self.scrubber.stats
        return ", ".join(f"{count} {kind}" for kind, count
                         in sorted(stats.items()) if count)


# ====================================================================
# Who this machine belongs to: what the scrubber is told to look for
# ====================================================================

def _read(path, limit=200_000):
    try:
        with open(path, "rb") as handle:
            return handle.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""


def local_identity(data=None, prefix=None, environ=None):
    """[(value, placeholder)] of everything personal this machine can name.

    Reads names only -- never to report them, only to remove them.
    """
    environ = os.environ if environ is None else environ
    data = Path(DATA if data is None else data)
    known = []

    def add(value, placeholder):
        value = str(value or "").strip()
        if value:
            known.append((value, placeholder))

    home = Path.home()
    add(home, "~")
    try:
        add(home.resolve(), "~")
    except OSError:
        pass
    # The launcher's own folder, wherever it was moved to: a relocated one
    # is named after a disk or a folder of the player's.
    add(data, "<data>")
    try:
        add(data.resolve(), "<data>")
    except OSError:
        pass

    for name in ("USER", "LOGNAME", "SUDO_USER"):
        add(environ.get(name), "<user>")
    try:
        import pwd
        entry = pwd.getpwuid(os.getuid())
        add(entry.pw_name, "<user>")
        full_name = entry.pw_gecos.split(",")[0].strip()
        add(full_name, "<user>")
        for word in full_name.split():
            if len(word) >= 4:
                add(word, "<user>")
    except (ImportError, KeyError, OSError):
        pass

    hosts = {platform.node(), environ.get("HOSTNAME", ""),
             _read("/etc/hostname").strip()}
    for host in hosts:
        add(host, "<host>")
        add(host.split(".")[0], "<host>")
    add(_read("/etc/machine-id").strip(), "<machine-id>")

    # The Xbox account: the gamertag and the XUID by name, and every other
    # string of the token cache as something to redact wherever it shows up.
    try:
        account = json.loads(_read(data / "winegdk-preauth" / "device.json",
                                   2_000_000))
    except ValueError:
        account = {}
    if isinstance(account, dict):
        for key, value in account.items():
            if not isinstance(value, str):
                continue
            if "gamertag" in key:
                # However short: a modern gamertag may have three letters,
                # and it is the name the report must never print. Its
                # suffix alone ("1234") names no one.
                if not key.endswith("_suffix"):
                    add(value, "<gamertag>")
            elif len(value) < 6:
                continue
            elif "xuid" in key:
                add(value, "<xuid>")
            elif not key.endswith(("_expiry", "_rp", "obtained", "age_group")):
                add(value, "<redacted>")
    add(_read(data / "winegdk-preauth" / "device-id.txt").strip(), "<device>")

    try:
        from .profiles import current_profile_info, list_profiles
        profiles = list_profiles() + [current_profile_info()]
    except Exception:  # noqa: BLE001 - a broken profile must not stop a report
        profiles = []
    for profile in profiles:
        if profile.get("slug") == "default":
            continue
        add(profile.get("name"), "<profile>")
        add(profile.get("slug"), "<profile>")

    for name in _world_names(prefix):
        add(name, "<world>")
    for name in _server_names(prefix):
        add(name, "<server>")
    return known


def _game_folders(prefix):
    if prefix is None:
        try:
            from .prefix import active_prefix
            prefix = active_prefix()
        except Exception:  # noqa: BLE001
            return []
    try:
        from .perfcheck import find_game_data_dirs
        return [Path(folder).parent for folder in find_game_data_dirs(prefix)]
    except Exception:  # noqa: BLE001
        return []


def _world_names(prefix=None):
    names = set()
    for folder in _game_folders(prefix):
        for kind in ("minecraftWorlds", "world_templates"):
            try:
                worlds = list((folder / kind).iterdir())[:500]
            except OSError:
                continue
            for world in worlds:
                name = _read(world / "levelname.txt", 400).strip()
                if name:
                    names.add(name)
    return names


def _server_names(prefix=None):
    """Names and addresses of the servers the player added in the game."""
    names = set()
    for folder in _game_folders(prefix):
        text = _read(folder / "minecraftpe" / "external_servers.txt")
        for line in text.splitlines():
            # "<id>:<name>:<address>:<port>:<timestamp>"
            parts = line.split(":")
            if len(parts) >= 4:
                names.update(part.strip() for part in parts[1:-2])
    return names


# ====================================================================
# What is collected
# ====================================================================

INSTALL_KINDS = {
    "appimage": "AppImage", "file": "portable .pyz", "deb": ".deb package",
    "rpm": ".rpm package", "flatpak": "Flatpak", "nix": "Nix",
    "git": "git checkout", "system": "distribution package or pip",
}


def _lines(pairs):
    width = max((len(label) for label, _ in pairs), default=0)
    return "\n".join(f"{label:<{width}} : {value}" for label, value in pairs
                     if value not in (None, ""))


def _safely(function, *args, **kwargs):
    """A collector's answer, or why it had none. Never raises: one broken
    probe must not cost the report the others."""
    try:
        return function(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - reported in place of the value
        return f"(unavailable: {type(exc).__name__}: {exc})"


def _os_release(environ=None):
    """The distribution's name. Inside Flatpak /etc/os-release describes the
    runtime; the host's is mounted at /run/host."""
    for path in ("/run/host/os-release", "/run/host/etc/os-release",
                 "/etc/os-release", "/usr/lib/os-release"):
        fields = dict(re.findall(r'^([A-Z_]+)="?([^"\n]*)"?$', _read(path),
                                 re.M))
        if fields:
            name = fields.get("PRETTY_NAME") or fields.get("NAME") or "?"
            extra = [fields[k] for k in ("VARIANT_ID", "BUILD_ID")
                     if fields.get(k)]
            return name + (f" ({', '.join(extra)})" if extra else "")
    return "unknown"


def session_summary(environ=None):
    environ = os.environ if environ is None else environ
    desktop = (environ.get("XDG_CURRENT_DESKTOP")
               or environ.get("DESKTOP_SESSION") or "unknown")
    kind = environ.get("XDG_SESSION_TYPE") or (
        "wayland" if environ.get("WAYLAND_DISPLAY") else
        "x11" if environ.get("DISPLAY") else "none")
    extras = []
    if environ.get("GAMESCOPE_WAYLAND_DISPLAY") or "gamescope" in desktop.lower():
        extras.append("inside Gamescope")
    if environ.get("SteamDeck") == "1" or environ.get("SteamOS") == "1":
        extras.append("SteamOS")
    if environ.get("WAYLAND_DISPLAY") and environ.get("DISPLAY"):
        extras.append("XWayland available")
    if environ.get("SSH_CONNECTION"):
        extras.append("over SSH")
    return desktop, kind + (" (" + ", ".join(extras) + ")" if extras else "")


def _cpu():
    info = _read("/proc/cpuinfo")
    model = re.search(r"^(?:model name|Model|cpu model)\s*:\s*(.+)$", info, re.M)
    return (f"{model.group(1).strip() if model else platform.machine()}"
            f", {os.cpu_count() or '?'} threads")


def _memory():
    from . import perfcheck
    total = perfcheck.total_memory_mib()
    available = perfcheck.available_memory_mib()
    swap = perfcheck.swap_used_mib()
    return (f"{total} MiB total, {available} MiB available, "
            f"{swap} MiB of swap in use")


def _collect_launcher():
    from . import netpolicy, update
    return _lines([
        ("launcher", f"{PRETTY} version {VERSION}"),
        ("install", _safely(lambda: INSTALL_KINDS.get(
            update.update_kind(), update.update_kind()))),
        ("python", platform.python_version()),
        ("updates", f"{netpolicy.mode() or 'not chosen'}, "
                    f"{netpolicy.channel()} channel"),
    ])


def _collect_system(environ=None):
    from . import hostarch
    desktop, session = session_summary(environ)
    return _lines([
        ("distribution", _os_release()),
        ("kernel", f"Linux {platform.release()}"),
        ("cpu", _safely(_cpu)),
        ("architecture", _safely(hostarch.summary)),
        ("memory", _safely(_memory)),
        ("desktop", desktop),
        ("session", session),
        ("locale", (os.environ.get("LC_ALL") or os.environ.get("LANG")
                    or "unset")),
    ])


def nvidia_driver_version(proc="/proc/driver/nvidia/version",
                          sysfs="/sys/module/nvidia/version"):
    version = _read(sysfs).strip()
    if version:
        return version
    match = re.search(r"Kernel Module(?: for \S+)?\s+(\d+(?:\.\d+)+)",
                      _read(proc))
    return match.group(1) if match else None


def mesa_version(lib_dirs=None, runner=None):
    """Mesa's version without loading it: asking Vulkan or OpenGL is exactly
    what a report about a broken driver cannot afford (see bol.gpus).

    Mesa 24.2 and later name the version in a library file; older ones are
    asked of the package manager.
    """
    lib_dirs = lib_dirs if lib_dirs is not None else (
        "/usr/lib/x86_64-linux-gnu", "/usr/lib64", "/usr/lib",
        "/usr/lib/aarch64-linux-gnu", "/run/host/usr/lib/x86_64-linux-gnu",
        "/run/host/usr/lib64", "/run/host/usr/lib",
        "/usr/lib/x86_64-linux-gnu/GL/default/lib", "/run/opengl-driver/lib")
    for folder in lib_dirs:
        try:
            names = sorted(Path(folder).glob("libgallium-*.so"))
        except OSError:
            continue
        for name in names:
            match = re.match(r"libgallium-(\d[\w.~+-]*)\.so$", name.name)
            if match:
                return match.group(1)
    runner = runner or (lambda argv: subprocess.run(
        argv, capture_output=True, text=True, timeout=5).stdout)
    for argv, pattern in (
            (["dpkg-query", "-W", "-f=${Version}", "libgl1-mesa-dri"],
             r"(\d+\.\d+[\w.~+-]*)"),
            (["rpm", "-q", "--qf", "%{VERSION}", "mesa-dri-drivers"],
             r"^(\d+\.\d+[\w.]*)$"),
            (["pacman", "-Q", "mesa"], r"mesa \d*:?(\d+\.\d+[\w.]*)")):
        if not shutil.which(argv[0]):
            continue
        try:
            match = re.search(pattern, runner(argv) or "")
        except (OSError, subprocess.SubprocessError):
            continue
        if match:
            return match.group(1)
    return None


_GRAPHICS_LOG_LINES = re.compile(
    r"vkd3d-proton - (?:applicationVersion|build)|Found device|"
    r"Device supports|DXR|Vulkan 1\.\d|driver version|Driver:|llvmpipe|"
    r"VKD3D_CONFIG|feature level|DXVK: v|Presenter|vk_khr|Skipping:", re.I)


def _collect_graphics(settings, logs_dir=None):
    from . import gpus, raytracing
    from .util import custom_env_map
    cards = gpus.list_gpus()
    chosen = gpus.chosen_gpu(settings, cards)
    rows = []
    for card in cards:
        marks = [mark for mark, on in (
            ("boot display", card.boot_vga), ("integrated", card.integrated),
            ("chosen in Settings", chosen is not None and card == chosen))
            if on]
        rows.append(("gpu", f"{card.name} [{card.vendor}:{card.device}], "
                            f"kernel driver {card.driver or 'none'}"
                            + (f" ({', '.join(marks)})" if marks else "")))
    if not rows:
        rows.extend(("gpu", f"{entry}, not on PCI")
                    for entry in gpus.platform_gpus())
    if not rows:
        rows.append(("gpu", "none found in sysfs"))
    if chosen is None:
        rows.append(("gpu choice", "left to the system"))
    rendered = _safely(gpus.rendered_on, logs_dir)
    if isinstance(rendered, list):
        rows.append(("rendered on", "; ".join(
            f"{name} [{ids}]" for name, ids in rendered)
            or "not in the last launch log"))
    rows.append(("nvidia driver", _safely(nvidia_driver_version)))
    rows.append(("mesa version", _safely(mesa_version)))
    # Where a launch on Automatic takes Legacy by itself (#444).
    try:
        refusal = gpus.dxvk_refusal(settings)
    except Exception:
        refusal = None
    if refusal:
        rows.append(("default renderer", f"DXVK cannot use the GPU: "
                                         f"{refusal}; Automatic starts "
                                         "Legacy"))
    # Where the game leaves Direct3D 12 for 11, as on Windows (#482, #548).
    # A player who sets the driver's own fake_sparse keeps it on 12.
    try:
        custom = custom_env_map(settings.get("custom_env") or "")
        no_sparse = (custom.get("fake_sparse") != "true"
                     and gpus.intel_without_sparse(settings))
    except Exception:
        no_sparse = None
    if no_sparse:
        rows.append(("sparse resources", f"none on the {no_sparse} before "
                                         "Gen12; Minecraft draws with "
                                         "Direct3D 11, as on Windows"))
    caps = _safely(raytracing.graphics_capabilities, logs_dir)
    if isinstance(caps, dict) and caps.get("observed"):
        rows.append(("last launch", f"DXR tier {caps.get('tier') or 'none'}, "
                                    f"VKD3D_CONFIG {caps.get('config') or 'unset'}"))
    else:
        rows.append(("last launch", "no graphics log yet"))
    head = (raytracing._graphics_log_head(logs_dir) or b"").decode(
        "utf-8", "replace")
    seen, facts = set(), []
    for line in head.splitlines():
        if _GRAPHICS_LOG_LINES.search(line):
            # "814.9:0118:011c:info:vkd3d-proton:function: the message"
            parts = line.split(":", 6)
            fact = (parts[-1] if len(parts) == 7 and line[:1].isdigit()
                    else line).strip()
            if fact and fact not in seen and len(facts) < 30:
                seen.add(fact)
                facts.append("    " + fact[:240])
    text = _lines(rows)
    if facts:
        text += "\nfrom the last launch log:\n" + "\n".join(facts)
    return text


def installed_engine(engine=None):
    """(revision, components) the installed engine's manifest declares;
    GDK-Proton-CachyOS's release and what its own files say (bol.cachyos)."""
    from . import cachyos
    if engine is None:
        from .proton import proton_path
        engine = proton_path()
    if not engine:
        return None, {}
    if cachyos.engine_at(engine):
        have = cachyos.installed(engine)
        return (have.rev if have else None), cachyos.components(engine)
    try:
        manifest = json.loads(_read(Path(engine) / "engine-manifest.json"))
    except ValueError:
        return None, {}
    if not isinstance(manifest, dict):
        return None, {}
    components = manifest.get("components")
    return manifest.get("build_rev"), (
        components if isinstance(components, dict) else {})


def _not_installed(*patterns):
    """"not installed", and how much a download stopped part-way left.

    A first sign-in closed while it downloaded xodus-cli left nothing in a
    report but "not installed": whether the download never started or ran
    out of network half-way was not to be told apart (#481).
    """
    parts = []
    for pattern in patterns:
        try:
            parts.extend(path.stat().st_size
                         for path in CACHE.glob(pattern) if path.is_file())
        except OSError:
            continue
    if not parts:
        return "not installed"
    return (f"not installed (a download stopped part-way: "
            f"{sum(parts) / 1e6:.1f} MB in the cache)")


def _collect_components(settings):
    from . import cachyos, vkd3d, xodus
    rev, components = installed_engine()
    source = settings.get("proton_source") or "?"
    if cachyos.in_use(settings):
        source = f"{cachyos.REPO}, a community build"
    engine_name = "none installed"
    if settings.get("proton"):
        engine_name = Path(settings["proton"]).name
    xodus_installed = (_read(XODUS_DIR / ".rev").strip()
                       or _not_installed("xodus-cli-*.tar.gz.part"))
    from . import engine_arch
    rows = [
        ("engine pinned", WINEGDK_BUILD_REV),
        ("engine chosen", _safely(
            lambda: engine_arch.chosen_rev(settings) or "automatic")),
        ("engine arch", _safely(lambda: engine_arch.summary(settings))),
        ("engine installed", f"{rev or 'no manifest'} ({engine_name}, "
                             f"source {source})"),
        ("graphics payload", ", ".join(
            f"{name} {version}" for name, version in sorted(components.items())
            if isinstance(version, _SCALAR)) or "unknown"),
        ("vkd3d pinned for", vkd3d.REQUIRED_VARIANT_HASHES_BUILD_REV),
        ("xodus pinned", XODUS_REV),
        ("xodus in force", _safely(xodus.effective_rev)),
        ("xodus installed", xodus_installed),
        ("webview runtime", XODUS_WEBVIEW_REV),
        ("openssl xcurl", OPENSSL_XCURL_REV),
        ("umu-launcher", UMU_VERSION),
    ]
    return _lines(rows)


def _collect_game(settings):
    from . import games
    edition = games.selected_edition(settings)
    game_dir = (settings.get("game_dir") or "").strip()
    version = None
    if game_dir:
        folder = Path(game_dir)
        version = (games.mc_version_str(folder)
                   if games.bedrock_numbering(edition)
                   else games.build_version(folder))
    # No edition is what a fresh install reports (nothing selected yet) and
    # what a build copied in by hand reports; the section still has to say
    # what is on disk rather than give up on the first row.
    rows = [
        ("edition", f"{edition.get('name', '?')} ({edition.get('id', '?')})"
         if edition else "none selected" if not game_dir
         else "unknown (a build the launcher did not install)"),
        ("installed build", f"Minecraft version {version}" if version
         else "none selected" if not game_dir else "version unreadable"),
        ("chosen version", settings.get("mc_version") or "newest"),
    ]
    builds = _safely(games.installed_builds, with_size=False)
    if isinstance(builds, list):
        rows.append(("builds on disk", "; ".join(
            f"{build['edition'] or 'legacy'} version {build['version']}"
            + ("" if build["playable"] else " (not playable)")
            + (" (in use)" if build["in_use"] else "")
            for build in builds[:12]) or "none"))
    else:
        rows.append(("builds on disk", builds))
    return _lines(rows)


def _collect_game_options():
    """The few in-game settings a report turns on: the video ones a
    performance problem needs, and whether the game keeps a content log."""
    from . import perfcheck
    from .prefix import active_prefix
    path = perfcheck.find_options_file(active_prefix())
    if not path:
        return ""
    options = perfcheck.read_game_options(path)
    limit = perfcheck._option_int(options, "gfx_max_framerate")
    return _lines([
        ("render distance", f"{perfcheck.render_distance_chunks(options)} chunks"),
        ("vsync", "on" if perfcheck.vsync_is_on(options) else "off"),
        ("max framerate", {None: "not set", 0: "unlimited"}.get(
            limit, f"{limit} FPS")),
        ("content log file", {
            "1": "on",
            "0": "off (Creator settings: Enable Content Log File)",
        }.get(str(options.get("content_log_file", "")).strip(), "")),
    ])


def _collect_settings(settings):
    from .util import _custom_env_pairs
    rows = []
    for key in SETTINGS_REPORTED:
        value = settings.get(key)
        if isinstance(value, _SCALAR) and value != "":
            rows.append((key, value))
    rows.append(("gpu", "a specific card" if settings.get("gpu")
                 not in (None, "", "auto") else "auto"))
    rows.append(("gamescope", "on" if settings.get("gamescope") else "off"))
    if settings.get("gamescope"):
        rows.append(("gamescope options", settings.get("gamescope")))
    rows.append(("custom engine", "yes" if settings.get("proton_dir")
                 or settings.get("proton_url") else "no"))
    rows.append(("network proxy", _safely(_proxy_line, settings)))
    text = _lines(rows)
    kept, hidden = scrub.filter_env(
        _custom_env_pairs(settings.get("custom_env") or "", quiet=True))
    env = [f"    {name}={value}" for name, value in kept]
    if hidden:
        env.append(f"    ({hidden} other variable(s) not reported: not on "
                   "the list of known tuning variables)")
    return text + "\ncustom environment:\n" + (
        "\n".join(env) if env else "    (none)")


_PROXY_FOUND = {
    "environment": "from the environment",
    "gnome": "found in GNOME's proxy settings",
    "kde": "found in KDE's proxy settings",
    "probe": "found answering on this computer",
}


def _proxy_line(settings, state=None):
    """The network proxy the launcher sends its connections through.

    Since 3.0.2 it finds one on its own -- in GNOME's or KDE's settings, or
    answering on a well-known local port -- and the sign-in, the downloads
    and the game's own environment use it; nothing in a report said so, and
    a sign-in or a Realm that failed through it read as a dead server (#506,
    #498). A user name or password in the proxy's address is never said.
    """
    from . import proxy
    if state is None:
        state = proxy.current_status()
    if state is None:
        # A report written by a process that never looked (the CLI). A
        # proxy the shell exports is used whether finding one is on or not.
        state = (proxy.detect() if proxy.enabled(settings)
                 else proxy._from_environment(os.environ))
    if state is None or not state.active:
        return ("none" if proxy.enabled(settings)
                else "none (finding one is turned off)")
    try:
        parts = urlsplit(state.address or "")
        host, port, scheme = parts.hostname, parts.port, parts.scheme
    except ValueError:
        host = port = scheme = None
    if host in ("127.0.0.1", "localhost", "::1"):
        where = f"this computer, port {port}"
    elif host:
        where = f"{host}:{port}" if port else host
    else:
        where = "an address that does not parse"
    kind = f"{scheme} " if host and scheme else ""
    return (f"{kind}proxy on {where} "
            f"({_PROXY_FOUND.get(state.source, state.source)})")


def _graphics_safety_line():
    """The graphics-safety row: a session of this launcher that is being
    played is not a problem, though its marker says "running" (#418)."""
    from .gpu_safety import graphics_safety_problem, session_running_here
    if session_running_here():
        problem = graphics_safety_problem(include_interrupted=False)
        return problem or ("OK (Minecraft is running from this launcher "
                           "now)")
    return graphics_safety_problem() or "OK (no unsafe state found)"


def _accounts_line():
    """The Microsoft accounts signed in, and whether the game plays as the
    one that downloads it: a player linked the account that owns Minecraft
    for the download alone and played as the other one (#463)."""
    from . import xodus
    from .auth import download_account_differs, msa_signed_in
    xbox, download = msa_signed_in(), xodus.signed_in()
    if not xbox and not download:
        return "signed out"
    if not xbox:
        return "download only (Xbox Live signed out)"
    if not download:
        return "Xbox Live only (download signed out)"
    differs = download_account_differs()
    if differs is None:
        return "Xbox Live and download (accounts not comparable)"
    return ("Xbox Live and download on different Microsoft accounts"
            if differs else
            "Xbox Live and download on the same Microsoft account")


def _collect_checks(settings):
    """What `doctor` prints, as a report reads it: the summaries only."""
    from . import (
        discord,
        gamepad,
        hidraw,
        locatepointer,
        middlebutton,
        perfcheck,
        presence,
        raytracing,
        webview,
    )
    from .gamesetup import last_xbox_signin
    from .ntsync import inproc_sync_problem, inproc_sync_summary
    from .prefix import active_prefix
    from .proton import proton_path
    from .util import _screen_refresh_hz, custom_env_map
    from .waylanddrv import wayland_driver_summary

    engine = proton_path()
    custom = custom_env_map(settings.get("custom_env") or "")
    prefix = active_prefix()
    # Settings add the card the last session drew on, a cap of 30 FPS or
    # less, the Legacy renderer and a power-saving mode (#493).
    problems = _safely(perfcheck.performance_problems, prefix, DATA,
                       settings=settings, refresh_probe=_screen_refresh_hz)
    rows = [
        ("fast sync (ntsync/fsync)",
         _safely(inproc_sync_summary, engine, environ=custom)),
        ("fast sync problem",
         _safely(inproc_sync_problem, engine, environ=custom)),
        ("graphics safety", _safely(_graphics_safety_line)),
        ("wayland driver", _safely(wayland_driver_summary, engine)),
        ("controllers", _safely(gamepad.summary)),
        ("hidraw", _safely(hidraw.summary)),
        ("left ctrl", _safely(locatepointer.summary)),
        ("middle click", _safely(middlebutton.summary)),
        ("ray tracing", _safely(raytracing.ray_tracing_summary)),
        ("ray tracing problem", _safely(raytracing.ray_tracing_problem)),
        ("performance", perfcheck.problems_summary(problems)
         if isinstance(problems, list) else problems),
        ("sign-in webview", _safely(lambda: webview.status()[0])),
        ("accounts", _safely(_accounts_line)),
        ("xbox sign-in", _safely(last_xbox_signin)),
        ("discord", _safely(discord.presence_summary, settings)),
        ("xbox presence", _safely(presence.presence_summary, settings)),
    ]
    text = _lines(rows)
    if isinstance(problems, list) and problems:
        text += "\n" + "\n".join("performance: " + p for p in problems)
    return text


_LOG_LAUNCHER = re.compile(r"^\[BedrockOnLinux\] BedrockOnLinux (\S+)", re.M)


def _game_log_launcher(path=None):
    """Which launcher wrote minecraft.log: its version, "" for one older than
    the line that names it, None when there is no log."""
    path = Path(LOGS / "minecraft.log" if path is None else path)
    try:
        with path.open("rb") as stream:
            head = stream.read(4096).decode("utf-8", "ignore")
    except OSError:
        return None
    found = _LOG_LAUNCHER.search(head)
    return found.group(1) if found else ""


def _collect_diagnosis(log_path=None):
    """The launcher's own reading of the last launch's logs."""
    from .gamesetup import diagnose
    hits = list(dict.fromkeys(diagnose(quiet=True) or []))
    reading = "\n".join("- " + str(hit) for hit in hits) or "no known cause"
    # A setup that fails never gets as far as the game, so minecraft.log
    # stays the one an older launcher wrote, and its reading was taken for
    # today's: #412 was told to sign in to the Store again over a panic
    # that xodus-cli had stopped making two releases earlier.
    wrote = _game_log_launcher(log_path)
    if hits and wrote is not None and wrote != VERSION:
        reading = (f"(minecraft.log was written by "
                   f"{'BedrockOnLinux ' + wrote if wrote else 'a launcher older than 3.0.0'}"
                   f", not this {VERSION}: the game has not started since,"
                   " so this may be out of date)\n" + reading)
    return reading


# ------------------------------------------------------------------ logs
_TIMESTAMP = re.compile(r"^[\d.:\- T]+|\b[0-9a-f]{4}:")


def _collapse_repeats(lines):
    """Fold runs of the same message -- Wine prints a fixme a thousand times
    -- into one line and a count, comparing without clocks and thread IDs."""
    out, previous, count = [], None, 0

    def flush():
        if count > 1:
            out.append(f"    [repeated {count - 1} more time(s)]")

    for line in lines:
        key = _TIMESTAMP.sub("", line)
        if key == previous and key.strip():
            count += 1
            continue
        flush()
        out.append(line)
        previous, count = key, 1
    flush()
    return out


def _tail(text, limit):
    """The end of `text` within `limit` characters, cut at a line."""
    if len(text) <= limit:
        return text
    if limit <= 0:
        return ""
    cut = text[-limit:]
    return "[earlier part cut to fit]\n" + cut.split("\n", 1)[-1]


def read_log(path, limit):
    """The useful part of a log: its head, where the versions and the device
    are named, and its tail, where it went wrong, within `limit` characters.

    Reads at most a few megabytes from each end, so a diagnostics launch
    that wrote hundreds of them costs nothing more.
    """
    edge = 2_000_000
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            if size <= edge * 2:
                raw, skipped = handle.read(), False
            else:
                head = handle.read(64_000)
                handle.seek(-edge, os.SEEK_END)
                raw, skipped = head + b"\n" + handle.read(), True
    except OSError:
        return ""
    lines = _collapse_repeats(
        [line for line in raw.decode("utf-8", "replace").splitlines()
         if not _PROGRESS_LINE.match(line)])
    text = "\n".join(lines)
    if len(text) <= limit and not skipped:
        return text
    head = "\n".join(lines[:_HEAD_LINES])
    if len(head) > limit // 3:
        head = head[:limit // 3]
        head = head.rsplit("\n", 1)[0] if "\n" in head else head
    kept = _tail(text[len(head):], limit - len(head) - 80).removeprefix(
        "[earlier part cut to fit]\n").lstrip("\n")
    omitted = text.count("\n") - head.count("\n") - kept.count("\n") - 1
    return (head + f"\n[... {max(omitted, 0)} line(s) omitted, the file is "
            f"{size} bytes ...]\n" + kept)


def content_logs(prefixes=None):
    """The game's content log files, newest first: the GDK builds' in the
    launcher's prefix and the UWP builds' in wine-uwp's."""
    if prefixes is None:
        prefixes = [WINE_UWP_PREFIX]
        try:
            from .prefix import active_prefix
            prefixes.insert(0, active_prefix())
        except Exception:  # noqa: BLE001
            pass
    found = []
    for prefix in prefixes:
        for pattern in _CONTENT_LOG_FOLDERS:
            try:
                folders = list(Path(prefix).glob(pattern))
            except OSError:
                continue
            for folder in folders:
                try:
                    entries = list(folder.iterdir())
                except OSError:
                    continue
                found.extend(
                    entry for entry in entries
                    if entry.name.lower().startswith("contentlog")
                    and entry.suffix.lower() == ".txt" and entry.is_file())

    def written(path):
        try:
            return path.stat().st_mtime
        except OSError:
            return 0

    return sorted(found, key=written, reverse=True)


def _attach_content_log(report):
    """The newest content log, dated: one from an older session, when the
    setting has since been turned off, must not pass for this one's."""
    for path in content_logs():
        text = read_log(path, CONTENT_LOG_LIMIT)
        if not text.strip():
            continue
        try:
            when = time.strftime("%Y-%m-%d %H:%M",
                                 time.localtime(path.stat().st_mtime))
        except OSError:
            when = "date unknown"
        report.add("log:content-log", f"Minecraft content log ({when})",
                   text, kind="log")
        return


def collect(activity_log=None, settings=None, logs_dir=None, identity=None,
            environ=None):
    """Read this machine and return a Report, every piece already scrubbed.

    Reads only. Starts nothing that touches the graphics driver, opens no
    connection, and writes nothing.
    """
    if settings is None:
        from .util import load_settings
        settings = load_settings()
    if identity is None:
        identity = _safely(local_identity, environ=environ)
        if not isinstance(identity, list):
            identity = [(str(Path.home()), "~")]
    report = Report(scrub.Scrubber(identity))
    logs_dir = Path(LOGS if logs_dir is None else logs_dir)

    for key, title, collector, args in (
            ("launcher", "Launcher", _collect_launcher, ()),
            ("system", "System", _collect_system, (environ,)),
            ("graphics", "Graphics", _collect_graphics, (settings, logs_dir)),
            ("components", "Components", _collect_components, (settings,)),
            ("game", "Minecraft", _collect_game, (settings,)),
            ("options", "In-game settings", _collect_game_options, ()),
            ("settings", "Launcher settings", _collect_settings, (settings,)),
            ("checks", "System check", _collect_checks, (settings,)),
            ("diagnosis", "Launcher's reading of the last launch",
             _collect_diagnosis, ())):
        report.add(key, title, _safely(collector, *args))

    if activity_log and str(activity_log).strip():
        report.add("activity", "Launcher activity (this session)",
                   _tail(str(activity_log), 48_000), kind="log")
    from .gamesetup import game_log_engine, last_launch_on_wine_uwp
    from .raytracing import engine_log
    on_wine_uwp = last_launch_on_wine_uwp(logs_dir / "minecraft.log")
    for name, title, limit, included in LOG_FILES:
        path = logs_dir / name
        if name == "minecraft.log.prev":
            previous = game_log_engine(path)
            if previous and previous != game_log_engine(
                    logs_dir / "minecraft.log"):
                # The launch before ran on another engine: a player who
                # switched engines after a failed launch reports from the
                # one that worked, and the failure is in this log (#447).
                title = f"Previous game log (engine {previous})"
                included = True
        if name == "proton.log":
            if on_wine_uwp:
                # The last launch was a UWP build's, on wine-uwp, which writes
                # no proton.log: this one is an earlier launch's (#423, #424).
                title = "Engine log (proton.log, from an earlier launch)"
                included = False
            else:
                # With the game still open, Proton's log has not been renamed
                # yet, and it is the one that says what the GPU did (#418).
                path = engine_log(logs_dir) or path
                if path.name != name:
                    title = "Engine log (game still running)"
        text = read_log(path, limit)
        if text.strip():
            report.add("log:" + name, title, text, kind="log",
                       included=included)
    _safely(_attach_content_log, report)
    return report


# ====================================================================
# The ways out
# ====================================================================

def is_automatic_comment(comment):
    """Whether `comment` is the one the launcher writes when it offers to
    report an error it showed (bol.gui MainWindow.error_box)."""
    return reportsig.automatic_error(comment) is not None


def relay_url(environ=None):
    """The relay to send to, or None when the browser is the only way."""
    environ = os.environ if environ is None else environ
    url = environ.get(RELAY_ENV, "").strip()
    if url.lower() == "off":
        return None
    url = url or RELAY_URL
    if not url:
        return None
    parts = urlsplit(url)
    local = parts.hostname in ("127.0.0.1", "localhost", "::1")
    # Never in clear over a network, whoever configured it.
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        return None
    return url


def relay_host(environ=None):
    url = relay_url(environ)
    return urlsplit(url).hostname if url else None


def destination(environ=None):
    """One sentence for the window and the command: where a report goes."""
    host = relay_host(environ)
    if host:
        return (f"Sent to {host}, the {PRETTY} report relay, which files it "
                f"as a public issue on github.com/{ISSUE_REPO}. Your IP "
                "address reaches the relay like any web request and is not "
                "kept.")
    return (f"Nothing is sent by the launcher: your browser opens "
            f"github.com/{ISSUE_REPO} with the report filled in, and you "
            "submit it there with your GitHub account. The issue is public.")


def send(report, url=None, timeout=30, opener=None):
    """POST the report to the relay; the URL of the issue it filed, or of
    the open one that already reports the same problem (a Filed).

    Raises ReportError with a sentence for the player. Called from a click.
    """
    url = url or relay_url()
    if not url:
        raise ReportError("No report relay is configured.")
    if not report.title:
        raise ReportError("Give the report a title first.")
    body = json.dumps(report.payload()).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "User-Agent": f"{PRETTY}/{VERSION}",
    })
    try:
        with (opener or urllib.request.urlopen)(request, timeout=timeout) as r:
            raw = r.read(100_000)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = str(json.loads(exc.read(10_000).decode("utf-8"))
                         .get("error") or "")
        except Exception:  # noqa: BLE001 - any answer that is not ours
            pass
        if exc.code == 429:
            raise ReportError(detail or "Too many reports were sent from "
                              "this connection. Try again later, or use the "
                              "browser instead.") from exc
        raise ReportError(detail or f"The report relay answered {exc.code}."
                          ) from exc
    except (OSError, ValueError) as exc:
        said = _not_the_relay(exc)
        if said:
            raise ReportError(said) from exc
        # Why, as a sentence of its own: offline, refused, too slow. The
        # player was shown "(<urlopen error [Errno -3] Temporary failure in
        # name resolution>)".
        said = neterrors.unreachable(exc, urlsplit(url).hostname)
        if said:
            raise ReportError(f"The report relay could not be reached. "
                              f"{said}") from exc
        raise ReportError(f"The report relay could not be reached ({exc}).") \
            from exc
    try:
        answer = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        # A page that is not the relay's, a Wi-Fi sign-in page say: this
        # said "The report relay could not be reached (Expecting value:
        # line 1 column 1 (char 0))".
        raise ReportError(_another_answered()) from exc
    issue = str(answer.get("url") or "") if isinstance(answer, dict) else ""
    # The link is shown and opened: only ever one into the project's issues.
    if not re.fullmatch(re.escape(ISSUES_URL) + r"/\d+", issue):
        raise ReportError("The report relay gave an unexpected answer.")
    filed = Filed(issue)
    # A relay older than duplicates never says so: everything it answers
    # was filed.
    filed.duplicate = answer.get("duplicate") is True
    filed.number = int(issue.rsplit("/", 1)[1])
    return filed


def _not_the_relay(exc):
    """Why the relay's address answered as the relay never does, as a
    sentence for the player; or None. A Wi-Fi network that wants its sign-in
    page seen first answers there without TLS, or with a certificate of its
    own: the window showed "[SSL: CERTIFICATE_VERIFY_FAILED] …"."""
    for error in (exc, getattr(exc, "reason", None)):
        if isinstance(error, ssl.SSLCertVerificationError):
            return tr("The report relay could not prove who it is: this "
                      "network may ask you to sign in first, as hotel and "
                      "school Wi-Fi do, a proxy may be in the way, or this "
                      "computer's date or certificates may be wrong.")
        if (isinstance(error, ssl.SSLError)
                and getattr(error, "reason", None) == "WRONG_VERSION_NUMBER"):
            return _another_answered()
    return None


def _another_answered():
    return tr("The answer did not come from the report relay: this network "
              "may ask you to sign in first, as hotel and school Wi-Fi do, "
              "or a proxy is in the way.")


def reports_dir():
    return DATA / "reports"


def save(report, directory=None, now=None):
    """Write the full report to a file the player can attach; its path."""
    directory = Path(directory) if directory else reports_dir()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    path = directory / f"{APP}-report-{stamp}.txt"
    path.write_text(report.full_text(), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


def issue_url(report, attached=None):
    """GitHub's new-issue form, filled in with as much as a URL holds.

    A URL cannot carry the logs, so the body says which file to attach and
    the summary is cut to what fits.
    """
    title = report.title or "Problem report"
    intro = [report.comment or "(describe the problem here)", ""]
    if attached:
        # Room to drop it in, closed by a rule: with the summary right below,
        # files went into its code block, where GitHub does not keep them
        # (#554 lost its logs that way).
        intro += [f"**Full report:** drag `{Path(attached).name}` onto the "
                  "empty line below to attach it (it is in the folder the "
                  "launcher opened).", "", "", "", "---", "", ""]
    intro = "\n".join(intro)
    summary = report.summary()
    base = f"{ISSUES_URL}/new?title={quote(title)}&body="
    while True:
        body = f"{intro}```text\n{summary}\n```\n"
        url = base + quote(report._out(body, prose=True))
        if len(url) <= MAX_URL or not summary:
            return url
        # Cut whole lines off the end until it fits.
        summary = summary[:max(len(summary) - (len(url) - MAX_URL) // 2 - 80,
                               0)].rsplit("\n", 1)[0]
        if summary:
            summary += "\n[cut: see the attached report]"


def open_url(url, runner=None):
    """Open `url` in the player's browser; whether something took it."""
    if runner is not None:
        return bool(runner(url))
    opener = shutil.which("xdg-open")
    try:
        if opener:
            subprocess.Popen([opener, url], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return True
        import webbrowser
        return bool(webbrowser.open(url))
    except OSError:
        return False


def open_in_browser(report, directory=None, runner=None):
    """The serverless way: save the full report, open the filled-in form.

    Returns (path, url, opened). Nothing is sent from here -- the player
    submits the form in their browser, under their own GitHub account.
    """
    path = save(report, directory)
    url = issue_url(report, attached=path)
    return path, url, open_url(url, runner)
