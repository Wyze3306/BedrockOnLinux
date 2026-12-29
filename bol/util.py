"""bol.util — small shared helpers: run, settings, HTTP, downloads, GitHub, screen/proc."""
# SPDX-License-Identifier: MIT

import contextlib
import copy
import errno
import fcntl
import hashlib
import http.client
import json
import math
import os
import re
import shlex
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import filelock, proxy
from .config import (
    APP,
    CACHE,
    DATA,
    FILES_TAG,
    FLATPAK_APP_ID,
    GAMES,
    LOGS,
    PRETTY,
    PROTON_DIR,
    SETTINGS,
    UMU_DIR,
    WINEGDK_PREBUILT_REPO,
)
from .log import IS_TTY, BolError, Cancelled, die, fixable, warn
from .neterrors import note_host

_XDG_MIGRATION_CHECKED = False


def _ensure_xdg_storage():
    """Run the guarded legacy XDG migration before reading user state."""
    global _XDG_MIGRATION_CHECKED
    if _XDG_MIGRATION_CHECKED:
        return
    try:
        from .xdg_migration import migrate_legacy_flatpak_data
        migrate_legacy_flatpak_data()
    except Exception as exc:
        die(
            "Could not migrate the legacy data safely. The original "
            f"files were retained; free disk space/check permissions ({exc})."
        )
    _XDG_MIGRATION_CHECKED = True

def run(cmd, **kw):
    kw.setdefault("check", True)
    return subprocess.run(cmd, **kw)


def mkdirs():
    _ensure_xdg_storage()
    for d in (DATA, PROTON_DIR, UMU_DIR, CACHE, LOGS, GAMES):
        d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(DATA, 0o700)
    except OSError:
        pass


class LoadedSettings(dict):
    """The settings as load_settings read them, remembering what the file
    held at that moment.

    Twenty-odd places save the settings, each by writing back the whole dict
    it loaded. One that kept its copy for a while (the engine check, a
    download, the window) put back every value another writer had changed
    meanwhile, and so did a launch racing another one on the same BOL_HOME.
    save_settings writes back only what changed since this was read.
    """

    def copy(self):
        twin = LoadedSettings(self)
        twin._loaded = getattr(self, "_loaded", None)
        return twin


# What the launcher keeps under each of its settings. A value of another
# kind -- settings.json edited by hand, or by another program -- read as it
# was, kept the window from opening (a number for the accent colour),
# stopped `versions --installed` on a traceback (a list for the game's
# folder) and made PLAY fail (true for Gamescope's options). It is left out
# when the file is read, as if it were not set, so its default applies, and
# the next save writes the file without it.
_SWITCHES = frozenset((
    "auto_detect_proxy", "auto_update_game", "close_on_launch",
    "confine_cursor", "controller_nav", "diagnostics", "discord_presence",
    "home_featured", "injector_auto_enable", "injector_early", "light_theme",
    "limit_frame_rate", "rail_collapsed", "ray_tracing", "server_browser",
    "show_betas", "show_changelog_on_startup", "ui_is_beta",
    "warn_offline_play", "xbl_presence", "xbl_sign_in",
))
_WORDS = frozenset((
    "custom_env", "engine_rev", "game_dir", "gamescope", "gpu",
    "gui_display_backend", "gui_language", "injector_dll",
    "injector_dll_path", "injector_dll_type", "injector_dll_url",
    "input_backend", "mc_edition", "mc_version", "network_updates", "proton",
    "proton_dir", "proton_source", "proton_tag", "proton_url", "renderer",
    "splash_text", "ui_accent", "ui_edition", "update_channel",
))
# The longest the injector waits before it puts the DLL in, in seconds: as
# far as the spin box in Settings goes.
INJECTOR_DELAY_MAX = 60
_SWITCH_WORDS = {"true": True, "yes": True, "on": True, "1": True,
                 "false": False, "no": False, "off": False, "0": False}
_MISREAD_REPORTED = set()
_MISSING = object()


def _setting_as_kept(key, value):
    """``value`` as the launcher keeps it under ``key``, or ``_MISSING``.

    A switch written as 1 or "off" still says what was meant; anything else
    of the wrong kind is dropped."""
    if key in _SWITCHES:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str) and value.strip().lower() in _SWITCH_WORDS:
            return _SWITCH_WORDS[value.strip().lower()]
        return _MISSING
    if key == "splash_text" and isinstance(value, bool):
        # An on/off switch in the nightly builds of 2026-12-24.
        return "linux" if value else "none"
    if key in _WORDS:
        return value if isinstance(value, str) else _MISSING
    if key == "injector_delay":
        # Seconds, within what the spin box in Settings shows: a number of
        # years there overflowed the box and the page never opened, and an
        # hour showed as a minute there while the launch waited the hour.
        # An int is never NaN, and one too big for a float made isnan()
        # raise, the file unreadable: as far as the box goes, as any other.
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or (isinstance(value, float) and math.isnan(value)):
            return _MISSING
        return min(max(value, 0), INJECTOR_DELAY_MAX)
    if key == "dismissed_notices":
        # Notice ids: the banners look each one up in a set.
        if not isinstance(value, list):
            return _MISSING
        return [notice for notice in value if isinstance(notice, str)]
    if key == "edition_versions":
        return value if isinstance(value, dict) else _MISSING
    return value


def _as_kept(data):
    """The settings with every value of the wrong kind left out."""
    kept = {}
    for key, value in data.items():
        fixed = _setting_as_kept(key, value)
        if fixed is _MISSING:
            # null is "not set" to every reader: dropped without a word.
            if value is not None and key not in _MISREAD_REPORTED:
                _MISREAD_REPORTED.add(key)
                shown = json.dumps(value, ensure_ascii=False)
                if len(shown) > 40:
                    shown = shown[:39] + "…"
                warn(f"Settings: {key} = {shown} in {SETTINGS} is not a value "
                     f"the launcher can use; it is ignored, and the default "
                     f"applies until the setting is changed again.")
            continue
        kept[key] = fixed
    return kept


def _read_settings_file():
    """The settings file's dict: {} when there is none, None when it cannot
    be read as one."""
    if not SETTINGS.exists():
        return {}
    try:
        data = json.loads(SETTINGS.read_text())
    except Exception:
        return None
    return _as_kept(data) if isinstance(data, dict) else None


def load_settings():
    _ensure_xdg_storage()
    s = _read_settings_file() or {}
    loaded = copy.deepcopy(s)
    if not s.get("proton_dir") and not s.get("proton_url"):
        s.setdefault("proton_source", "winegdk")
    s = LoadedSettings(s)
    s._loaded = loaded
    return s


def _changes_onto(current, s, loaded):
    """``current`` plus what ``s`` changed since it read ``loaded``."""
    merged = dict(current)
    for key, value in s.items():
        if key not in loaded or loaded[key] != value:
            merged[key] = value
    for key in loaded:
        if key not in s:
            merged.pop(key, None)
    return merged


def save_settings(s):
    _ensure_xdg_storage()
    DATA.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(DATA, 0o700)
    except OSError:
        pass
    lock_path = DATA / ".settings.lock"
    lock_fd = os.open(filelock.lock_path(lock_path),
                      os.O_CREAT | os.O_RDWR, 0o600)
    staged = None
    try:
        os.fchmod(lock_fd, 0o600)
        filelock.flock(lock_fd, fcntl.LOCK_EX, lock_path)
        payload = s
        loaded = getattr(s, "_loaded", None)
        if loaded is not None:
            current = _read_settings_file()
            # A file that cannot be read is replaced whole, as before.
            if current is not None:
                payload = _changes_onto(current, s, loaded)
        fd, name = tempfile.mkstemp(prefix=".settings-", suffix=".tmp",
                                    dir=DATA)
        staged = Path(name)
        with os.fdopen(fd, "w") as stream:
            json.dump(payload, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(staged, 0o600)
        os.replace(staged, SETTINGS)
        staged = None
        if loaded is not None:
            # The next save of the same dict writes only what changes after
            # this one.
            s._loaded = copy.deepcopy(dict(s))
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
        try:
            filelock.flock(lock_fd, fcntl.LOCK_UN, lock_path)
        finally:
            os.close(lock_fd)


# Compatibility variables the launcher configures itself from Settings. The
# Advanced custom-environment field is applied last and deliberately keeps the
# final word over them, but overriding one silently replaces a supported
# setting: a bad value then crashes the game at every launch with nothing
# naming the cause. Issue #134 shows what that costs — the reporter wiped the
# whole installation three times chasing it.
LAUNCHER_OWNED_ENV = (
    "PROTON_ENABLE_WAYLAND",
    "WINE_DISABLE_VULKAN_OPWR",
    "PROTON_PREFER_SDL",
    "PROTON_DISABLE_HIDRAW",
    "PROTON_NO_STEAMINPUT",
    "PROTON_NO_WM_DECORATION",
    "PROTON_USE_WINED3D",
    "PROTON_LOG",
    "PROTON_LOG_DIR",
    # ntsync is Wine 11's fast synchronization path and fsync (engine patch
    # 0014) the only fallback when the kernel lacks it. A stale global export
    # of either must not silently serialise every Minecraft worker thread
    # behind the wineserver; the Advanced custom-environment field remains
    # the supported way to turn them off.
    "PROTON_NO_NTSYNC",
    "PROTON_NO_FSYNC",
)

# The Settings control which configures a launcher-owned variable properly,
# for the ones a user is likely to reach for by hand.
LAUNCHER_OWNED_ENV_ALTERNATIVE = {
    "PROTON_USE_WINED3D": "the Legacy compatibility renderer in Settings",
    "PROTON_LOG": "Advanced diagnostics in Settings",
    "PROTON_LOG_DIR": "Advanced diagnostics in Settings",
}


def _custom_env_pairs(custom_env, quiet=False):
    """KEY=VALUE pairs declared by a custom-environment string."""
    if not custom_env or not str(custom_env).strip():
        return []
    try:
        tokens = shlex.split(str(custom_env).strip())
    except ValueError as e:
        if not quiet:
            warn(f"Custom environment variables ignored — invalid syntax "
                 f"({e}). Check for a missing closing quote.")
        return []
    pairs = []
    for token in tokens:
        if "=" not in token:
            continue
        key, _, value = token.partition("=")
        key = key.strip()
        if key:
            pairs.append((key, value))
    return pairs


def custom_env_keys(custom_env):
    """Variable names the custom-environment field would set.

    Inspection only — never reports a syntax error, so that reading the field
    to explain a crash cannot double up the warning ``apply_custom_env``
    already emits when it applies the same string.
    """
    return [key for key, _ in _custom_env_pairs(custom_env, quiet=True)]


def custom_env_map(custom_env):
    """The KEY=VALUE pairs the custom-environment field would set.

    Inspection only, like ``custom_env_keys``: never reports a syntax error,
    so reading the field to explain a performance or crash symptom cannot
    double up the warning ``apply_custom_env`` already emits.
    """
    return dict(_custom_env_pairs(custom_env, quiet=True))


def launcher_owned_overrides(custom_env):
    """Launcher-owned variables the custom-environment field overrides."""
    found = []
    for key in custom_env_keys(custom_env):
        if key in LAUNCHER_OWNED_ENV and key not in found:
            found.append(key)
    return found


def apply_custom_env(env, custom_env):
    """Merge KEY=VALUE tokens from a space-separated string into env."""
    for key, value in _custom_env_pairs(custom_env):
        env[key] = value


def steam_app_id(environ=None):
    """The numeric Steam application ID this launch inherited, or None.

    Steam exports one for its own games and one it generates for every
    non-Steam shortcut a user adds, and everything downstream keys off that
    32-bit number: gamescope's focus list, the overlay, the screenshot
    manager. ``SteamGameId`` is deliberately not consulted as a fallback —
    a non-Steam shortcut carries a 64-bit composite there, which is a
    different identifier and would be wrong everywhere the app ID is wanted.
    """
    source = os.environ if environ is None else environ
    value = str(source.get("SteamAppId", "")).strip()
    if not (value.isascii() and value.isdigit()):
        return None
    return value if int(value) else None


def launcher_command(*arguments, environ=None, argv=None,
                     info_path=Path("/.flatpak-info"), which=None):
    """Return a command line the user can actually run for this installation.

    ``bedrock-on-linux`` only exists on PATH for the distribution packages. An
    AppImage, a portable zipapp and the Flatpak all have to be invoked through
    their own entry point, so printing the bare program name told those users
    to run a command their shell cannot find (issue #136).
    """
    source = os.environ if environ is None else environ
    args = " ".join(shlex.quote(str(item)) for item in arguments)

    def command(*parts):
        line = " ".join(parts)
        return f"{line} {args}".rstrip()

    if source.get("FLATPAK_ID") or Path(info_path).is_file():
        app_id = str(source.get("FLATPAK_ID") or "").strip() or FLATPAK_APP_ID
        return command("flatpak", "run", shlex.quote(app_id))

    # AppImage mounts itself at a temporary path; APPIMAGE is the real file.
    appimage = str(source.get("APPIMAGE") or "").strip()
    if appimage:
        candidate = Path(appimage).expanduser()
        if candidate.is_file():
            return command(shlex.quote(str(candidate)))

    installed = (which or shutil.which)(APP)
    if installed:
        return command(APP)

    # Portable zipapps and an uninstalled checkout run from an explicit path.
    entry = ((argv if argv is not None else sys.argv) or [""])[0]
    try:
        launcher = Path(entry).expanduser().resolve()
    except (OSError, RuntimeError):
        return command(APP)
    if entry and launcher.is_file() and launcher.suffix != ".py":
        return command(shlex.quote(str(launcher)))
    return command(APP)


def _pem_file(path):
    try:
        with open(path, "rb") as stream:
            return b"-----BEGIN CERTIFICATE-----" in stream.read(1 << 16)
    except OSError:
        return False


def _pem_dir(path):
    try:
        with os.scandir(path) as entries:
            return any(entry.name.lower().endswith((".pem", ".crt", ".0"))
                       and _pem_file(entry.path) for entry in entries)
    except OSError:
        return False


def use_system_certificates(environ=None):
    """Give OpenSSL the system's CA bundle when its own defaults hold none.

    Python checks every HTTPS request of the launcher against the
    certificates OpenSSL finds by default. A Python built against Guix's or
    Nix's OpenSSL looks in that OpenSSL's own store directory, which is
    empty: those systems export SSL_CERT_FILE / SSL_CERT_DIR instead. A
    session that does not (Guix on another distribution), or whose settings
    name a profile the sandbox cannot see (~/.guix-profile under nonguix's
    sandbox home), failed the very first request with
    CERTIFICATE_VERIFY_FAILED, before any sign-in (#249). Set in the
    environment, the bundle is also what xodus-cli and the game inherit.
    Returns the bundle chosen, or None when nothing had to change.
    """
    environ = os.environ if environ is None else environ
    paths = ssl.get_default_verify_paths()
    cafile = environ.get(paths.openssl_cafile_env) or paths.openssl_cafile
    capath = environ.get(paths.openssl_capath_env) or paths.openssl_capath
    if _pem_file(cafile) or any(_pem_dir(folder) for folder
                                in (capath or "").split(os.pathsep)
                                if folder):
        return None
    from .fixups import _system_ca_bundle
    bundle = _system_ca_bundle()
    if bundle is None:
        return None
    environ[paths.openssl_cafile_env] = str(bundle)
    return bundle


def http_json(url, timeout=10):
    # Never forward ambient credentials to these public endpoints.
    headers = {"User-Agent": APP, "Accept": "application/vnd.github+json"}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except OSError as exc:
        # Where it was going, for the sentence the player reads
        # (bol.neterrors.unreachable).
        note_host(exc, url)
        raise


def http_post_form(url, fields):
    """POST application/x-www-form-urlencoded → parsed JSON. OAuth endpoints
    return their error payload with a 4xx, so decode the body either way."""
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"User-Agent": APP, "Accept": "application/json",
                 "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            raise


# Retry and resume large downloads after transient network failures. A TLS
# connection that drops mid-body raises ssl.SSLError from the read, outside
# urlopen's URLError (#422).
_RETRYABLE = (urllib.error.URLError, TimeoutError, socket.timeout,
              ConnectionError, http.client.IncompleteRead,
              http.client.HTTPException, ssl.SSLError)


DOWNLOAD_CANCELLED_MESSAGE = "The download was stopped."

# What the downloads made on one thread report to, set by download_hooks().
_HOOKS = threading.local()


@contextlib.contextmanager
def download_hooks(*, cancelled=None, on_progress=None, on_retry=None,
                   on_connect=None):
    """What every download made on this thread inside the block reports to.

    The downloads ahead of the Microsoft sign-in window are several calls
    down -- xodus-cli fetched for the sign-in, the WebKitGTK runtime for the
    environment it runs in -- and none had a progress or a stop of its own
    to be handed. So the sign-in showed one unchanging line for as long as
    they took, minutes on a slow or blocked network, and could not be
    stopped (#481). Here, ``cancelled()`` answering True stops the download
    with Cancelled, keeping what it has for the next one to resume;
    ``on_progress(got, total, label)`` hears the bytes of a download that
    has no progress of its own, with download()'s label for it, and
    ``on_retry(host, attempt, attempts)`` each retry. ``on_connect(host)`` hears where a download goes as it starts,
    before its first byte: on a network that answers nothing, the first
    attempt takes a minute to fail, and nothing said what was being waited
    for until then. A block inside another replaces it until it ends.
    """
    saved = getattr(_HOOKS, "current", None)
    _HOOKS.current = (cancelled, on_progress, on_retry, on_connect)
    try:
        yield
    finally:
        _HOOKS.current = saved


def _download_hooks():
    return getattr(_HOOKS, "current", None) or (None, None, None, None)


# Which step of a longer job the progress callbacks called on one thread
# hear, set by progress_step().
_STEP = threading.local()


@contextlib.contextmanager
def progress_step(name):
    """Name the step whose progress the callbacks called inside report.

    One callback is handed down a whole job: preparing a UWP build gives
    PLAY's to the download of wine-uwp, the reading of the Windows files,
    the DirectX runtimes and the building of the prefix, and PLAY's bar read
    every one of them as "Downloading Minecraft…". What shows the progress
    asks progress_step_name(), on the thread the callback is called on;
    None is the job's own work. Also a decorator, for a function that is the
    same step wherever it is called from.
    """
    saved = getattr(_STEP, "name", None)
    _STEP.name = name
    try:
        yield
    finally:
        _STEP.name = saved


def progress_step_name():
    """The step progress_step() named on this thread, or None."""
    return getattr(_STEP, "name", None)


def stop_if_cancelled():
    """Raise Cancelled when this thread's download hooks ask to stop."""
    cancelled = _download_hooks()[0]
    if cancelled is not None and cancelled():
        raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE)


def _pause(seconds):
    """Wait between two attempts, or less when the download is stopped."""
    if _download_hooks()[0] is None:
        time.sleep(seconds)
        return
    for _ in range(max(1, int(seconds / 0.25))):
        stop_if_cancelled()
        time.sleep(0.25)
    stop_if_cancelled()


def run_until_cancelled(fn):
    """Call ``fn()``, but give up on it once this thread's download hooks
    ask to stop.

    A download blocked on a network that answers nothing -- a DNS server or
    a proxy that never replies -- hears a stop only when its connection
    times out, up to a minute later, and a sign-in cancelled before its
    window opened went on starting for that long (#481). ``fn`` runs on a
    thread of its own, under the same hooks, and is left to end by itself:
    its download stops at its next step and keeps what it has.
    """
    hooks = _download_hooks()
    cancelled = hooks[0]
    if cancelled is None:
        return fn()
    outcome = {}

    def run():
        with download_hooks(cancelled=hooks[0], on_progress=hooks[1],
                            on_retry=hooks[2], on_connect=hooks[3]):
            try:
                outcome["value"] = fn()
            except BaseException as exc:  # noqa: BLE001 - handed back
                outcome["error"] = exc

    worker = threading.Thread(target=run, daemon=True,
                              name="bol-before-sign-in")
    worker.start()
    while worker.is_alive():
        worker.join(0.1)
        if worker.is_alive() and cancelled():
            raise Cancelled(DOWNLOAD_CANCELLED_MESSAGE)
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("value")


@contextlib.contextmanager
def install_lock(path):
    """Download and unpack one shared file at a time.

    Held across threads and processes alike: a sign-in and a PLAY that both
    fetched xodus-cli wrote into the same .part file, and PLAY failed on a
    file the other had already renamed (#481). The second one waits here,
    then finds the file installed. A stop asked for through the download
    hooks is heard while waiting; a filesystem without locks is used
    without one.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(filelock.lock_path(path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        while True:
            try:
                filelock.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, path)
                break
            except OSError as exc:
                if exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN):
                    break
            stop_if_cancelled()
            time.sleep(0.2)
        yield
    finally:
        os.close(fd)


def _errnos(*names):
    """A pattern for "[Errno N]" of each errno name this system has.

    The words after the number are the system's, in the language of the
    session: the launcher's window runs in the player's locale, and a
    connection reset was "[Errno 104] Förbindelse borttagen av partnern",
    which no English pattern below read (#525).
    """
    codes = sorted({getattr(errno, name) for name in names
                    if hasattr(errno, name)})
    return "|".join(rf"\[Errno {code}\]" for code in codes) or r"(?!)"


# The getaddrinfo() failures, negative on glibc: elsewhere they are small
# positive numbers that an errno of another meaning shares.
_GAI_ERRNOS = "|".join(
    rf"\[Errno {code}\]" for code in sorted(
        {getattr(socket, name) for name in ("EAI_NONAME", "EAI_AGAIN",
                                            "EAI_NODATA")
         if isinstance(getattr(socket, name, None), int)})
    if code < 0) or r"(?!)"

# Why a connection failed, in plain words, from the error text it ended on
# (bol.prefix reads umu-launcher's log with these too, #492).
NETWORK_FAILURE_REASONS = (
    (re.compile(r"Temporary failure in name resolution|Name or service not "
                r"known|No address associated with hostname|Failed to "
                r"resolve|" + _GAI_ERRNOS),
     "{host} could not be found, so this computer looks offline"),
    (re.compile(r"Network is unreachable|No route to host|"
                + _errnos("ENETUNREACH", "ENETDOWN", "EHOSTUNREACH")),
     "the network is unreachable"),
    (re.compile(r"CERTIFICATE_VERIFY_FAILED|certificate verify failed"),
     "the secure connection to {host} failed its certificate check, so "
     "something on this network intercepts it"),
    # What answered the secure connection does not speak it: a proxy, a
    # captive portal or a filter in the way, not the server (#525).
    (re.compile(r"WRONG_VERSION_NUMBER|wrong version number"),
     "the secure connection to {host} was answered by something else than "
     "{host}, so a proxy, a VPN, a filtering antivirus or router, or a "
     "captive portal on this network is in the way"),
    (re.compile(r"Connection refused|" + _errnos("ECONNREFUSED")),
     "{host} refused the connection"),
    (re.compile(r"[Tt]imed out|[Tt]imeout|" + _errnos("ETIMEDOUT")),
     "the connection to {host} timed out"),
    # IncompleteRead: the connection closed before the end of the file.
    (re.compile(r"Connection reset|Connection broken|Connection aborted|"
                r"RemoteDisconnected|Remote end closed|IncompleteRead|"
                r"UNEXPECTED_EOF_WHILE_READING|EOF occurred in violation|"
                + _errnos("ECONNRESET", "ECONNABORTED")),
     "the connection to {host} was cut"),
)
# What only urllib says of a download: a proxy that refused to open the
# tunnel, and the HTTP status a server answered with.
_DOWNLOAD_FAILURE_REASONS = (
    (re.compile(r"Tunnel connection failed"),
     "the proxy this session uses refused to connect to {host}"),
    # A server that is there and cannot serve for now (#499): first, so
    # that it is what a busy answer is said as.
    (re.compile(r"HTTP Error (429|50[0234])"),
     "{host} is busy right now (HTTP error {code}), so try again later"),
    (re.compile(r"HTTP Error (\d{3})"),
     "{host} answered with HTTP error {code}"),
) + NETWORK_FAILURE_REASONS


def download_failure_reason(text, host):
    """Why a download from ``host`` failed, in plain words, from the error
    ``text`` it ended on; None when it names no cause known here. The last
    cause named is the one that ended it."""
    reason, where = None, -1
    for pattern, said in _DOWNLOAD_FAILURE_REASONS:
        for match in pattern.finditer(text or ""):
            if match.start() > where:
                code = match.group(1) if pattern.groups else ""
                reason, where = said.format(host=host, code=code), \
                    match.start()
    return reason


def https_proxy_in_use():
    """Whether this session sends HTTPS through a proxy (https_proxy)."""
    try:
        return bool(urllib.request.getproxies().get("https"))
    except Exception:  # noqa: BLE001 - only a hint
        return False


class AssetMissing(BolError):
    """The server has no file at this address (HTTP 404)."""


class DownloadNotSaved(BolError, OSError):
    """A download that could not be written where it goes: its drive is
    full, or this account may not write there. Not the network's doing, so
    no caller words it as a connection that failed."""


def _not_saved(exc, label, folder):
    """The DownloadNotSaved for ``exc``, an error writing a download into
    ``folder``, or None when it is not one of those."""
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        said = (f"the drive holding {folder} is full. Free some space, then "
                "try again: the download goes on from where it stopped")
    elif exc.errno == errno.EROFS:
        said = f"{folder} is on a drive that is read-only"
    elif exc.errno in (errno.EACCES, errno.EPERM):
        said = f"this account may not write in {exc.filename or folder}"
    else:
        return None
    return DownloadNotSaved(f"{label} could not be saved: {said}.")


def release_asset_url(tag, asset):
    """Where release `tag` of the launcher's repository serves `asset`."""
    return (f"https://github.com/{WINEGDK_PREBUILT_REPO}/releases/download/"
            f"{tag}/{asset}")


def files_url(asset):
    """Where the launcher's file store (config.FILES_TAG) serves `asset`."""
    return release_asset_url(FILES_TAG, asset)


def download_first(urls, dest, label=None, *, fetch=None, missing_ok=False,
                   **kwargs):
    """Download to `dest` the first of `urls` the server has.

    Only a missing file (HTTP 404) moves on to the next address; any other
    failure is that download's own and is raised as it is. The last address
    fails the way download() does, `missing_ok` included. `fetch` is the
    download function to call: the caller's own `download`, which its tests
    replace.
    """
    fetch = fetch or download
    *firsts, last = urls
    for url in firsts:
        try:
            return fetch(url, dest, label, missing_ok=True, **kwargs)
        except AssetMissing:
            continue
    if missing_ok:
        kwargs["missing_ok"] = True
    return fetch(last, dest, label, **kwargs)


class DownloadFailed(BolError):
    """A download the network did not finish. ``dropped`` is True when the
    connection kept dropping, False when the server refused it; ``answer``
    is what it last said. The message is the one die() gave, which callers
    and the log keep reading."""

    def __init__(self, message, dropped, answer):
        super().__init__(message)
        self.dropped, self.answer = dropped, answer
        self.reported = True
        self.player_fixable = False


@contextlib.contextmanager
def download_said_plainly(what, url):
    """Say in plain words why ``what`` could not be fetched from ``url``.

    A connection that failed while PLAY fetched umu-launcher ended on
    download()'s own message, a ".tar" address and "<urlopen error [Errno -3]
    Temporary failure in name resolution>", with a button to report it: the
    player was offline for half a minute (#549). That text is in the activity
    log by then. A failure with no cause known here is raised as it is, and
    so is a file the server refused, which is worth a report.
    """
    try:
        yield
    except DownloadFailed as exc:
        reason = download_failure_reason(
            exc.answer, urllib.parse.urlsplit(url).hostname or url)
        if not exc.dropped or not reason:
            raise
        proxy = (" This session sends its connections through a proxy "
                 "(https_proxy): check that it is running."
                 if https_proxy_in_use() else "")
        advice = ("" if "HTTP error" in reason else
                  " Check the internet connection, then try again.")
        raise fixable(BolError(f"{what} could not be downloaded: {reason}."
                               f"{proxy}{advice}")) from exc


def _download_failed(message, dropped, answer):
    from .log import err  # noqa: PLC0415 - die()'s own report
    err(message)
    return DownloadFailed(message, dropped, answer)


class EmptyDownload(BolError):
    """A server that answered with an empty file: "200 OK" and
    "Content-Length: 0", or no body at all."""


def _content_range_start(header):
    """Where a "Content-Range: bytes START-END/TOTAL" answer starts, or None
    when it says no such thing."""
    match = re.fullmatch(r"\s*bytes\s+(\d+)-\d+/(?:\d+|\*)\s*", header or "")
    return int(match.group(1)) if match else None


class _MisplacedRange(http.client.HTTPException):
    """A resume answered with bytes from another place in the file."""


def _ask(url, headers, opener=None):
    request = urllib.request.Request(url, headers=headers)
    # Looked up at each call, for the tests that replace it.
    return (opener.open if opener else urllib.request.urlopen)(
        request, timeout=60)


def _past_the_proxy(url):
    """Ask ``url`` without the proxy this session is set to use."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return lambda headers: _ask(url, headers, opener)


_RELEASE_ASSET = re.compile(
    r"https://github\.com/([^/?#]+/[^/?#]+)/releases/download/"
    r"([^/?#]+)/([^/?#]+)")
_GITHUB_API = "https://api.github.com/"


def _through_github_api(repo, tag, asset):
    """Ask GitHub's API for a file of a release. It sends the same file from
    the same storage github.com does, with no connection to github.com."""
    found = []

    def ask(headers):
        if not found:
            try:
                release = http_json(
                    f"{_GITHUB_API}repos/{repo}/releases/tags/{tag}")
                found.extend(
                    entry["url"] for entry in release["assets"]
                    if entry["name"] == urllib.parse.unquote(asset)
                    and entry["url"].startswith(_GITHUB_API))
            except (ValueError, LookupError, TypeError, AttributeError) as e:
                raise http.client.HTTPException(
                    f"api.github.com sent no list of files: {e}") from e
            if not found:
                raise http.client.HTTPException(
                    f"api.github.com lists no {asset}")
        return _ask(found[0], {**headers,
                               "Accept": "application/octet-stream"})
    return ask


def _located(what, host, locate):
    """A way for download()'s ``others``: ``locate()`` gives the address."""
    def ask(headers):
        try:
            url = locate()
        except BolError as exc:
            # One more way that did not get through, not the last word.
            raise http.client.HTTPException(str(exc)) from exc
        return _ask(url, headers)
    return what, host, ask


def _other_ways(url):
    """The other ways to the file at ``url`` when its connections do not get
    through, as (what is tried, its host, how to ask) tuples.

    Something between the player and github.com answered in its place, or cut
    the connection, on a network where Minecraft and the Microsoft sign-in
    went through (#525). What filters by name lets GitHub's API pass, which
    serves the files of a release too. And the proxy in force may be one the
    launcher found on this computer by itself, that no longer leads anywhere:
    that one is left out, never one the player or the system set.
    """
    host = urllib.parse.urlsplit(url).hostname or url
    ways = []
    if proxy.guessed():
        ways.append((f"{host} without the proxy found on this computer",
                     host, _past_the_proxy(url)))
    released = _RELEASE_ASSET.fullmatch(url)
    if released:
        ways.append(("GitHub's other address, api.github.com",
                     "api.github.com", _through_github_api(*released.groups())))
    return ways


def download(url, dest: Path, label=None, progress=None, attempts=5,
             missing_ok=False, refuse_empty=False, others=None):
    """Download `url` to `dest`, resuming and retrying a dropped connection.

    A connection that drops is resumed from the last byte saved, for as
    long as the attempts take the file further than it ever was: only
    `attempts` in a row that bring nothing new end the download. A proxy or
    a network that cuts every connection a few megabytes in still brings
    the whole file, one resume after the other; it ended an engine
    download of 350 MB after five of them, each a few megabytes further
    than the last (#519).

    A connection that does not get through at all is not asked for the same
    way each time: after two in a row, the attempts left take turns with
    _other_ways() to the same file (#525). One that brings bytes is kept.
    `others`, called when one is needed, lists more of them, as (what is
    tried, its host, what gives its address) tuples. With it a server that
    refuses the file does not end the download at once: a signed address
    runs out, and another server of the same files may well serve it (#562).

    With `missing_ok`, a file the server does not have raises AssetMissing,
    quietly, for the caller to try another address (download_first). With
    `refuse_empty`, for a caller with no checksum to hold the file to, an
    empty answer raises EmptyDownload and leaves nothing behind: it was
    saved as the file asked for, a DLL of 0 bytes handed to the game. The
    caller's download_hooks() are heard throughout: a stop before each
    attempt, after each chunk and through the wait between two attempts,
    and where the download goes before its first byte.
    """
    label = label or dest.name
    _cancelled, on_progress, on_retry, on_connect = _download_hooks()
    host = urllib.parse.urlsplit(url).hostname or url
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise _not_saved(e, label, dest.parent) or e from e
    tmp = dest.with_suffix(dest.suffix + ".part")
    last_err = None
    # The furthest the .part file has ever reached, and the attempts in a
    # row that have not taken it further. Bytes on disk, not a 206 answer:
    # a server that answers and closes before the first byte brings
    # nothing, and one that ignores the range and starts over is not
    # further until it passes where the file already was.
    furthest = tmp.stat().st_size if tmp.exists() else 0
    idle = made = 0
    # How to ask for the file: at its own address, first, whose failure is
    # the one reported whatever the other ways answer.
    ways = [(None, host, lambda headers: _ask(url, headers))]
    turn, others_known, turned_away = 0, False, False
    while True:
        made += 1
        stop_if_cancelled()
        if made == 1 and on_connect:
            # Each later attempt is announced by on_retry, or by on_connect
            # again after a connection that took the file further.
            on_connect(host)
        have = tmp.stat().st_size if tmp.exists() else 0
        reached, total = have, 0
        headers = {"User-Agent": APP}
        if have:
            headers["Range"] = f"bytes={have}-"
        failure, blocked, refused = None, False, False
        try:
            with ways[turn][2](headers) as r:
                resuming = have > 0 and getattr(r, "status", 200) == 206
                if have and not resuming:
                    have = 0
                if resuming:
                    cr = r.headers.get("Content-Range", "")
                    start = _content_range_start(cr)
                    if start != have:
                        # Appended where it does not belong, these bytes
                        # would leave the file wrong with the size right.
                        tmp.unlink(missing_ok=True)
                        raise _MisplacedRange(
                            f"asked for bytes from {have}, the answer was "
                            f"{cr or 'a range it did not name'}")
                    total = int(cr.rsplit("/", 1)[-1]) \
                        if cr.rsplit("/", 1)[-1].strip().isdigit() else 0
                else:
                    total = int(r.headers.get("Content-Length", 0))
                got = last = have
                with open(tmp, "ab" if resuming else "wb") as f:
                    while True:
                        chunk = r.read(1 << 16)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        reached = got
                        # Before the progress: a download already stopped
                        # says nothing more to whoever shows it.
                        stop_if_cancelled()
                        if progress and total:
                            progress(got, total)
                        elif on_progress and not progress:
                            on_progress(got, total, label)
                        if IS_TTY and total and got - last > (1 << 21):
                            last = got
                            print(f"\r:: {label}: {got*100//total:3d}% "
                                  f"({got>>20}/{total>>20} MiB)", end="", flush=True)
                if total and got < total:
                    raise http.client.IncompleteRead(b"", total - got)
            if IS_TTY:
                print()
            if refuse_empty and got == 0:
                tmp.unlink(missing_ok=True)
                raise EmptyDownload(f"The server at {host} sent an empty "
                                    f"file for {label}.")
            tmp.replace(dest)
            return dest
        except urllib.error.HTTPError as e:
            failure = e
            if e.code == 416 and tmp.exists():
                tmp.unlink(missing_ok=True)
            elif turn:
                # another way's refusal says nothing of the file
                refused = bool(others) and e.code < 500
            elif e.code == 404 and missing_ok:
                raise AssetMissing(f"Not published: {url}") from e
            elif e.code < 500:
                refused = True
                if not others:
                    raise _download_failed(f"Download failed: {url}\n{e}",
                                           False, str(e))
        except _RETRYABLE as e:
            failure, blocked = e, True
        except OSError as e:
            # Writing it, not fetching it: a full drive or a folder this
            # account may not write in was "[Errno 28] No space left on
            # device", with no word of which drive, or what to do.
            not_saved = _not_saved(e, label, dest.parent)
            if not_saved is None:
                raise
            raise not_saved from e
        stop_if_cancelled()
        if not turn or last_err is None:
            last_err, turned_away = failure, refused
        if reached > furthest:
            # Further than ever: this attempt does not count, and the next
            # one goes on from where it ended after the shortest wait.
            furthest, idle = reached, 0
        else:
            idle += 1
            if idle >= attempts:
                break
            if idle >= min(2, attempts - 1) or refused:
                if (blocked or refused) and not others_known:
                    ways += _other_ways(url)
                    ways += [_located(*way) for way in others()] if others else []
                    others_known = True
                turn = (turn + 1) % len(ways)
        # Waiting does not change a refusal.
        wait = 2 if refused else min(2 ** max(idle, 1), 15)
        if idle:
            tried, asked, _way = ways[turn]
            trying = f"trying {tried}" if tried else "resuming"
            said = "refused" if refused else "connection dropped"
            warn(f"{label}: {said} ({failure}); {trying} in "
                 f"{wait}s [{idle}/{attempts - 1}] …")
            if on_retry:
                on_retry(asked, idle, attempts - 1)
        else:
            size = (f"{reached / (1 << 20):.1f} of "
                    f"{total / (1 << 20):.1f} MiB" if total else
                    f"{reached / (1 << 20):.1f} MiB")
            warn(f"{label}: connection dropped at {size} ({failure}); "
                 f"resuming from there in {wait}s …")
            if on_connect:
                on_connect(ways[turn][1])
        _pause(wait)
    raise _download_failed(
        f"Download failed after {made} attempts: {url}\n{last_err}",
        not turned_away, str(last_err))


def _fetch_with_fallback(cache_file, url, ttl=3600, stale=True):
    """The JSON at ``url``, kept for ``ttl`` seconds. An older copy stands in
    for an answer that does not come, unless ``stale`` is False."""
    cache_path = CACHE / cache_file
    if cache_path.exists():
        try:
            mtime = cache_path.stat().st_mtime
            if time.time() - mtime < ttl:
                with open(cache_path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass

    try:
        data = http_json(url)
        if data:
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                with open(cache_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
            except Exception:
                pass
            return data
    except Exception:
        if stale and cache_path.exists():
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        raise


def gh_latest(repo, stale=True):
    cache_file = f"releases_latest_{repo.replace('/', '_')}.json"
    return _fetch_with_fallback(
        cache_file, f"https://api.github.com/repos/{repo}/releases/latest",
        stale=stale)


def _releases_cache(repo, per_page=100, fetch_all=False):
    """Where gh_releases() keeps its answer."""
    return CACHE / (f"releases_{repo.replace('/', '_')}_"
                    f"{'all' if fetch_all else per_page}.json")


def cached_releases(repo, per_page=100):
    """The releases of ``repo`` gh_releases() saved last, however old they
    are, without asking GitHub; [] when none are saved."""
    try:
        data = json.loads(_releases_cache(repo, per_page)
                          .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def gh_releases(repo, per_page=100, fetch_all=False, ignore_cache=False,
                stale=True):
    cache_path = _releases_cache(repo, per_page, fetch_all)
    
    if cache_path.exists() and not ignore_cache:
        try:
            if time.time() - cache_path.stat().st_mtime < 43200:
                with open(cache_path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass

    try:
        if not fetch_all:
            data = http_json(f"https://api.github.com/repos/{repo}/releases?per_page={per_page}")
        else:
            data = []
            page = 1
            while True:
                chunk = http_json(f"https://api.github.com/repos/{repo}/releases?per_page=100&page={page}")
                if not chunk: break
                data.extend(chunk)
                if len(chunk) < 100: break
                page += 1
                
        if data:
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                with open(cache_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
            except Exception:
                pass
            return data
    except Exception:
        if stale and cache_path.exists():
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        raise
    return []


def mc_releases(fetch_all=True, ignore_cache=False):
    beta = load_settings().get("show_betas", False)
    
    def fetch_section(section):
        cache_file = f"releases_mc_{section}_{'all' if fetch_all else '100'}.json"
        cache_path = CACHE / cache_file
        
        if cache_path.exists() and not ignore_cache:
            try:
                if time.time() - cache_path.stat().st_mtime < 43200:
                    with open(cache_path, "r", encoding="utf-8") as f:
                        return json.load(f)
            except Exception:
                pass
                
        try:
            articles = []
            url = f"https://feedback.minecraft.net/api/v2/help_center/en-us/sections/{section}/articles.json?per_page=100"
            while url:
                data = http_json(url)
                if not data or "articles" not in data:
                    break
                articles.extend(data["articles"])
                if not fetch_all:
                    break
                url = data.get("next_page")
                
            res = {"articles": articles}
            if articles:
                try:
                    cache_path.parent.mkdir(parents=True, exist_ok=True)
                    with open(cache_path, "w", encoding="utf-8") as f:
                        json.dump(res, f, indent=2)
                except Exception:
                    pass
                return res
        except Exception:
            if cache_path.exists():
                try:
                    with open(cache_path, "r", encoding="utf-8") as f:
                        return json.load(f)
                except Exception:
                    pass
            raise
        return {"articles": []}

    def extract_versions(title):
        matches = re.findall(r"(\d+)\.(\d+)(?:\.(\d+))?(?:\.(\d+))?", title)
        res = []
        for m in matches:
            parts = [int(x) if x else 0 for x in m]
            if parts[0] > 10:
                # Article titles often carry a "YYYY.MM.DD"-style release
                # date alongside the real version (e.g. "1.19.0, released
                # 2023.05.01"). Without a ceiling, a 4+ digit year gets
                # misread as an old-style "<major>.<minor>" version and
                # reinterpreted as e.g. (1, 2023, 5, 1) -- which is high
                # enough to pass the "recent version" filter below and lets
                # a stale article slip back into the list. Minecraft's own
                # version components never reach 1000, so anything at or
                # above that is a date, not a version, and is dropped.
                if parts[0] > 999:
                    continue
                parts = [1, parts[0], parts[1], parts[2]]
            res.append(tuple(parts))
        return res

    official = fetch_section("360001186971")["articles"]
    articles = []
    
    for a in official:
        vs = extract_versions(a.get("title", ""))
        if not vs or any(v >= (1, 21, 120, 0) for v in vs):
            articles.append(a)
    
    if beta:
        betas = fetch_section("360001185332")["articles"]
        for a in betas:
            vs = extract_versions(a.get("title", ""))
            if not vs or any(v >= (1, 21, 120, 21) for v in vs):
                articles.append(a)
        
    articles.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return {"articles": articles}


def asset_url(release, predicate):
    for a in release.get("assets", []):
        if predicate(a["name"]):
            return a["browser_download_url"], a["name"], a.get("size", 0)
    return None, None, 0


def format_display_version(text, is_beta=False):
    def repl(m):
        prefix = m.group(1)
        major = int(m.group(2))
        rest = m.group(3)
        if not is_beta:
            parts = rest.split('.')
            if len(parts) == 3:
                rest = '.' + parts[1]
        if major >= 22:
            return str(major) + rest
        return prefix + str(major) + rest
    return re.sub(r"(?<!\d)(v?1\.)(\d+)(\.\d+(?:\.\d+)?)", repl, text)


def _screen_wh(runner=None):
    """Primary screen WxH (for gamescope/Wine desktop sizing), or None. See
    bol.x11.primary_output_size for how the primary monitor is found."""
    from .x11 import primary_output_size
    return primary_output_size(runner)


def _screen_refresh_hz(runner=None):
    """Fastest refresh rate an active output drives, or None. See
    bol.x11.primary_output_refresh_hz for why it is the fastest one."""
    from .x11 import primary_output_refresh_hz
    return primary_output_refresh_hz(runner)


def sha256_file(path):
    """SHA-256 of a file, read in blocks so a multi-gigabyte engine fits."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def path_exists(path):
    """Like exists(), but also true for a dangling symlink."""
    path = Path(path)
    return path.exists() or path.is_symlink()


def remove_path(path):
    """Remove a file, symlink or tree without following a directory symlink."""
    path = Path(path)
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.exists():
            shutil.rmtree(path)
    except FileNotFoundError:
        pass


def open_folders_inside(path):
    """Let rmtree empty every folder of the tree ``path``.

    A folder copied from a read-only one keeps that mode, folders inside it
    included, and rmtree cannot delete what such a folder holds. Folders
    only, inside ``path`` only, and never through a link: a link at ``path``
    is left alone, os.walk does not follow the ones inside, and lstat tells
    a link from a folder, so what a link points to is never changed. rmtree
    then deletes a link, never what it points to.
    """
    def open_folder(folder):
        try:
            mode = os.lstat(folder).st_mode
            if stat.S_ISDIR(mode) and mode & 0o700 != 0o700:
                os.chmod(folder, stat.S_IMODE(mode) | 0o700)
        except OSError:
            pass

    if os.path.islink(path):
        return
    open_folder(path)
    for root, dirs, _files in os.walk(path, followlinks=False):
        for name in dirs:
            open_folder(os.path.join(root, name))


def env_flag(value):
    """Whether an environment or settings string opts in."""
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def sudo_invoker(environ=None, euid=None):
    """The account that started this as root through sudo or doas, or None.

    Root alone is not the question: a container that runs everything as
    root has no one else to be. Elevated from an account, the launcher
    reads root's data instead of that account's -- `sudo ... doctor` found
    no GPU incident to acknowledge because the marker was in the user's
    data, not root's (#299) -- or, where sudo keeps HOME, leaves files only
    root can change in the user's own.
    """
    source = os.environ if environ is None else environ
    if (os.geteuid() if euid is None else euid) != 0:
        return None
    for key in ("SUDO_USER", "DOAS_USER"):
        name = str(source.get(key) or "").strip()
        if name and name != "root":
            return name
    return None


def refuse_sudo(environ=None, euid=None):
    """Stop before anything is read or written as root for someone else."""
    source = os.environ if environ is None else environ
    invoker = sudo_invoker(source, euid)
    if invoker is None or env_flag(source.get("BOL_ALLOW_ROOT")):
        return
    die(f"Run {PRETTY} as {invoker}, without sudo. As root it uses root's "
        "copy of the game, the sign-ins and the safety records instead of "
        "yours, or leaves files only root can change among yours, and it "
        "would start the game as root. Nothing in it needs root: the one "
        "system password prompt, at the first Store sign-in, asks for "
        "itself. BOL_ALLOW_ROOT=1 overrides this.")
