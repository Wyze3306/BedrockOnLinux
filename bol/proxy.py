"""bol.proxy — Active local network proxy detection and environment wiring.

Desktop launchers on Linux do not inherit terminal shell exports such as
``http_proxy`` / ``https_proxy``, and neither Python's ``urllib`` nor
``xodus-cli`` (Rust ``reqwest``) reads desktop proxy settings from GNOME
GSettings or KDE ``kioslaverc``. In network-restricted regions this leaves
game downloads and Microsoft sign-in bypassing a running local proxy client
(Clash/Mihomo, v2rayN, NekoRay, sing-box, Privoxy, etc.).

When enabled (the default, ``auto_detect_proxy`` in settings), this module:

1. Preserves any proxy environment variables already inherited from the shell.
2. Reads desktop system proxy settings (GNOME ``org.gnome.system.proxy`` or
   KDE ``kioslaverc``) and verifies that the configured port is reachable.
3. Falls back to probing well-known local HTTP/mixed proxy ports on
   ``127.0.0.1`` and verifying an HTTP proxy handshake so non-proxy services
   are never mistaken for a proxy.

What the last step finds is a guess, so a Microsoft sign-in only gets it once
it was seen to reach Microsoft (leave_dead_guess).
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import ast
import configparser
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, MutableMapping, Optional

from .log import info

SETTING = "auto_detect_proxy"
ENV = "BOL_AUTO_DETECT_PROXY"
DEFAULT_ENABLED = True

DEFAULT_NO_PROXY = "localhost,127.0.0.1,::1"

PROXY_ENV_KEYS = (
    "http_proxy",
    "HTTP_PROXY",
    "https_proxy",
    "HTTPS_PROXY",
    "all_proxy",
    "ALL_PROXY",
    "no_proxy",
    "NO_PROXY",
)
_ACTIVE_PROXY_KEYS = (
    "http_proxy",
    "HTTP_PROXY",
    "https_proxy",
    "HTTPS_PROXY",
    "all_proxy",
    "ALL_PROXY",
)

# Common local HTTP / mixed proxy ports used by Linux proxy clients:
# Clash Verge / Mihomo Party / FlClash (7897), Clash / Mihomo (7890, 17890),
# v2rayN / sing-box (10809, 10808), NekoRay / NekoBox (2081, 2080),
# v2rayA (20171, 20172), Shadowsocks / V2Ray (1081, 1087). Privoxy's 8118 is
# left out on purpose: it is usually the front of Tor, and a Microsoft sign-in
# from a Tor exit is challenged or refused.
PROBE_PORTS: tuple[int, ...] = (
    7897,
    7890,
    10809,
    10808,
    2081,
    2080,
    20171,
    20172,
    1081,
    1087,
    17890,
)

# HTTP status codes that confirm a server understood CONNECT as an HTTP proxy
# (even when it refuses or fails to reach the closed loopback target port 1).
# Plain web servers answer 400, 404, 405 or 501; SOCKS-only ports send binary.
_HTTP_PROXY_CONNECT_STATUSES = frozenset({200, 403, 502, 503})
_HTTP_STATUS_RE = re.compile(rb"^HTTP/1\.[01]\s+(\d{3})\b")
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")

_LOCK = threading.Lock()
_INHERITED_ENV: Optional[dict[str, Optional[str]]] = None
_INJECTED_KEYS: set[str] = set()
_LAST_RESULT: Optional["DetectedProxy"] = None
# Ports of guessed proxies that turned out not to reach Microsoft, left out
# until the launcher is started again or the setting turned off.
_DEAD_PORTS: set[int] = set()
# {variable: [the value this module gave it, the one it had]} as JSON, for a
# restart in place (an update, a language, a profile): the same environment
# goes to the launcher that follows, which took a proxy guessed here for one
# the player had set, and kept it whether it worked or not.
_INJECTED_ENV = "BOL_DETECTED_PROXY"
# The proxies urllib.request.urlopen() was last given by _follow_locked().
_FOLLOWED: Optional[dict[str, str]] = None


@dataclass(frozen=True)
class DetectedProxy:
    """Resolved proxy endpoints and where they came from."""

    http: Optional[str] = None
    https: Optional[str] = None
    all: Optional[str] = None
    no_proxy: Optional[str] = None
    source: str = "none"

    @property
    def active(self) -> bool:
        return bool(self.http or self.https or self.all)

    @property
    def address(self) -> Optional[str]:
        return self.https or self.http or self.all


def _parse_bool_flag(value) -> Optional[bool]:
    text = str(value or "").strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return None


def enabled(settings=None, environ=None) -> bool:
    """Whether automatic local proxy detection is enabled (default True)."""
    env = os.environ if environ is None else environ
    forced = _parse_bool_flag(env.get(ENV))
    if forced is not None:
        return forced
    if settings is None:
        from .util import load_settings
        settings = load_settings()
    value = settings.get(SETTING, DEFAULT_ENABLED)
    if value is None:
        return DEFAULT_ENABLED
    return bool(value)


def _format_host(host: str) -> str:
    host = host.strip().strip("[]")
    if ":" in host:
        return f"[{host}]"
    return host


def _build_proxy_url(scheme: str, host: str, port: int,
                     user: str = "", password: str = "") -> Optional[str]:
    host = (host or "").strip().strip("[]")
    if not host or not (1 <= int(port) <= 65535):
        return None
    auth = ""
    if user:
        quoted_user = urllib.parse.quote(user, safe="")
        if password:
            quoted_pass = urllib.parse.quote(password, safe="")
            auth = f"{quoted_user}:{quoted_pass}@"
        else:
            auth = f"{quoted_user}@"
    return f"{scheme}://{auth}{_format_host(host)}:{int(port)}"


def _split_host_port(url: str) -> Optional[tuple[str, int]]:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = parsed.hostname
    port = parsed.port
    if not host or not port:
        return None
    return host, port


def _merge_no_proxy(items) -> str:
    merged: list[str] = []
    seen: set[str] = set()
    for raw in list(DEFAULT_NO_PROXY.split(",")) + list(items or ()):
        entry = str(raw or "").strip()
        if entry and entry not in seen:
            seen.add(entry)
            merged.append(entry)
    return ",".join(merged)


def _tcp_reachable(host: str, port: int, timeout: float = 0.2) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _is_http_proxy(host: str, port: int, timeout: float = 0.25) -> bool:
    """Verify ``host:port`` speaks HTTP CONNECT without reaching the internet."""
    try:
        with socket.create_connection((host, int(port)), timeout=min(0.08, timeout)) as sock:
            sock.settimeout(timeout)
            sock.sendall(
                b"CONNECT 127.0.0.1:1 HTTP/1.1\r\n"
                b"Host: 127.0.0.1:1\r\n"
                b"Proxy-Connection: close\r\n\r\n"
            )
            data = sock.recv(128)
    except OSError:
        return False
    match = _HTTP_STATUS_RE.match(data)
    if not match:
        return False
    try:
        status = int(match.group(1))
    except ValueError:
        return False
    return status in _HTTP_PROXY_CONNECT_STATUSES


def _from_environment(environ: Mapping[str, str]) -> Optional[DetectedProxy]:
    http_val = (environ.get("http_proxy") or environ.get("HTTP_PROXY") or "").strip()
    https_val = (environ.get("https_proxy") or environ.get("HTTPS_PROXY") or "").strip()
    all_val = (environ.get("all_proxy") or environ.get("ALL_PROXY") or "").strip()
    no_val = (environ.get("no_proxy") or environ.get("NO_PROXY") or "").strip()
    if not (http_val or https_val or all_val):
        return None
    return DetectedProxy(
        http=http_val or None,
        https=https_val or None,
        all=all_val or None,
        no_proxy=no_val or None,
        source="environment",
    )


def _unquote_gsettings(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        try:
            parsed = ast.literal_eval(value)
            if isinstance(parsed, str):
                return parsed
        except (SyntaxError, ValueError):
            return value[1:-1]
    return value


def _parse_gsettings_list(value: str) -> list[str]:
    text = value.strip()
    if text.startswith("@as "):
        text = text[4:].strip()
    try:
        parsed = ast.literal_eval(text)
        if isinstance(parsed, (list, tuple)):
            return [str(x).strip() for x in parsed if str(x).strip()]
    except (SyntaxError, ValueError):
        pass
    return []


def _parse_gsettings_int(value: str) -> int:
    try:
        return int(value.strip())
    except (TypeError, ValueError):
        return 0


def _detect_gnome(runner=None, reachable=None) -> Optional[DetectedProxy]:
    """Read GNOME ``org.gnome.system.proxy`` when mode is manual and reachable."""
    if runner is None and not shutil.which("gsettings"):
        return None
    run_cmd = runner or subprocess.run
    try:
        proc = run_cmd(
            ["gsettings", "list-recursively", "org.gnome.system.proxy"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=1.5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None

    values: dict[tuple[str, str], str] = {}
    for line in proc.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            values[(parts[0].strip(), parts[1].strip())] = parts[2].strip()

    mode = _unquote_gsettings(values.get(("org.gnome.system.proxy", "mode"), ""))
    if mode != "manual":
        return None

    use_same = values.get(("org.gnome.system.proxy", "use-same-proxy"), "").lower() == "true"
    ignore = _parse_gsettings_list(
        values.get(("org.gnome.system.proxy", "ignore-hosts"), "[]"))
    no_proxy = _merge_no_proxy(ignore)

    http_host = _unquote_gsettings(values.get(("org.gnome.system.proxy.http", "host"), ""))
    http_port = _parse_gsettings_int(values.get(("org.gnome.system.proxy.http", "port"), "0"))
    use_auth = values.get(
        ("org.gnome.system.proxy.http", "use-authentication"), "").lower() == "true"
    auth_user = _unquote_gsettings(
        values.get(("org.gnome.system.proxy.http", "authentication-user"), "")) if use_auth else ""
    auth_pass = _unquote_gsettings(
        values.get(("org.gnome.system.proxy.http", "authentication-password"), "")) if use_auth else ""

    https_host = _unquote_gsettings(values.get(("org.gnome.system.proxy.https", "host"), ""))
    https_port = _parse_gsettings_int(values.get(("org.gnome.system.proxy.https", "port"), "0"))

    socks_host = _unquote_gsettings(values.get(("org.gnome.system.proxy.socks", "host"), ""))
    socks_port = _parse_gsettings_int(values.get(("org.gnome.system.proxy.socks", "port"), "0"))

    check = reachable or _tcp_reachable
    http_url = _build_proxy_url("http", http_host, http_port, auth_user, auth_pass)
    if http_url and not check(http_host, http_port):
        http_url = None

    https_url = _build_proxy_url("http", https_host, https_port)
    if https_url and not check(https_host, https_port):
        https_url = None
    if use_same and http_url and not https_url:
        https_url = http_url
    elif http_url and not https_url:
        https_url = http_url
    elif https_url and not http_url:
        http_url = https_url

    if http_url or https_url:
        return DetectedProxy(
            http=http_url,
            https=https_url,
            no_proxy=no_proxy,
            source="gnome",
        )

    socks_url = _build_proxy_url("socks5h", socks_host, socks_port)
    if socks_url and check(socks_host, socks_port):
        return DetectedProxy(
            all=socks_url,
            no_proxy=no_proxy,
            source="gnome",
        )
    return None


def _normalize_kde_proxy(raw: str, default_scheme: str = "http") -> Optional[str]:
    text = (raw or "").strip()
    if not text:
        return None
    if not _SCHEME_RE.match(text):
        # Older KDE configs store "127.0.0.1 7897" separated by whitespace.
        parts = text.split()
        if len(parts) == 2 and parts[1].isdigit():
            return _build_proxy_url(default_scheme, parts[0], int(parts[1]))
        text = f"{default_scheme}://{text}"
    parsed = _split_host_port(text)
    if not parsed:
        return None
    return text


def _detect_kde(config_home=None, reachable=None) -> Optional[DetectedProxy]:
    """Read KDE ``kioslaverc`` manual proxy settings when reachable."""
    base = (Path(config_home) if config_home is not None
            else Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")))
    path = base / "kioslaverc"
    if not path.is_file():
        return None
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8")
    except (OSError, configparser.Error):
        return None
    if not parser.has_section("Proxy Settings"):
        return None
    section = parser["Proxy Settings"]
    if str(section.get("ProxyType", "")).strip() != "1":
        return None

    raw_no_proxy = section.get("NoProxyFor", "")
    ignore = [item for item in re.split(r"[,;\s]+", raw_no_proxy) if item]
    no_proxy = _merge_no_proxy(ignore)

    check = reachable or _tcp_reachable

    def _valid(url: Optional[str]) -> Optional[str]:
        if not url:
            return None
        hp = _split_host_port(url)
        if not hp or not check(hp[0], hp[1]):
            return None
        return url

    http_url = _valid(_normalize_kde_proxy(section.get("httpProxy", ""), "http"))
    https_url = _valid(_normalize_kde_proxy(section.get("httpsProxy", ""), "http"))
    if http_url and not https_url:
        https_url = http_url
    elif https_url and not http_url:
        http_url = https_url

    if http_url or https_url:
        return DetectedProxy(
            http=http_url,
            https=https_url,
            no_proxy=no_proxy,
            source="kde",
        )

    socks_url = _valid(_normalize_kde_proxy(section.get("socksProxy", ""), "socks5h"))
    if socks_url:
        return DetectedProxy(
            all=socks_url,
            no_proxy=no_proxy,
            source="kde",
        )
    return None


def _detect_local_ports(ports=PROBE_PORTS, prober=None) -> Optional[DetectedProxy]:
    """Probe well-known local proxy ports on 127.0.0.1 for an HTTP proxy."""
    check = prober or _is_http_proxy
    for port in ports:
        if port not in _DEAD_PORTS and check("127.0.0.1", port):
            url = _build_proxy_url("http", "127.0.0.1", port)
            return DetectedProxy(
                http=url,
                https=url,
                no_proxy=DEFAULT_NO_PROXY,
                source="probe",
            )
    return None


def detect(environ=None, *, probe_ports: bool = True, runner=None,
           config_home=None, reachable=None, prober=None) -> DetectedProxy:
    """Detect the active local network proxy without mutating the environment."""
    env = os.environ if environ is None else environ
    inherited = _from_environment(env)
    if inherited is not None:
        return inherited
    gnome = _detect_gnome(runner=runner, reachable=reachable)
    if gnome is not None:
        return gnome
    kde = _detect_kde(config_home=config_home, reachable=reachable)
    if kde is not None:
        return kde
    if probe_ports:
        probed = _detect_local_ports(prober=prober)
        if probed is not None:
            return probed
    return DetectedProxy(source="none")


def _take_back_injected():
    """Undo what the launcher this one replaced had put in the environment."""
    try:
        injected = json.loads(os.environ.pop(_INJECTED_ENV, None) or "{}")
        for key, (ours, before) in injected.items():
            if key not in PROXY_ENV_KEYS or os.environ.get(key) != ours:
                continue
            if before is None:
                del os.environ[key]
            else:
                os.environ[key] = before
    except (AttributeError, TypeError, ValueError):
        pass


def _snapshot_inherited_locked() -> dict[str, Optional[str]]:
    global _INHERITED_ENV
    if _INHERITED_ENV is None:
        _take_back_injected()
        _INHERITED_ENV = {key: os.environ.get(key) for key in PROXY_ENV_KEYS}
    return _INHERITED_ENV


def _restore_process_env_locked():
    inherited = _snapshot_inherited_locked()
    for key in list(_INJECTED_KEYS):
        original = inherited.get(key)
        if original is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = original
    _INJECTED_KEYS.clear()
    os.environ.pop(_INJECTED_ENV, None)


def _write_proxy_to_mapping(target: MutableMapping[str, str],
                            detected: DetectedProxy,
                            track: Optional[set[str]] = None):
    pairs: dict[str, str] = {}
    if detected.http:
        pairs["http_proxy"] = detected.http
        pairs["HTTP_PROXY"] = detected.http
    if detected.https:
        pairs["https_proxy"] = detected.https
        pairs["HTTPS_PROXY"] = detected.https
    if detected.all and not (detected.http or detected.https):
        pairs["all_proxy"] = detected.all
        pairs["ALL_PROXY"] = detected.all
    if pairs and detected.no_proxy:
        pairs["no_proxy"] = detected.no_proxy
        pairs["NO_PROXY"] = detected.no_proxy
    for key, value in pairs.items():
        target[key] = value
        if track is not None:
            track.add(key)


def _follow_locked():
    """Send what urlopen() asks for the way the environment now says.

    urllib.request.urlopen() reads the proxies at the first request of the
    process and keeps them. When that request came before a proxy was looked
    for, xodus-cli went through the proxy and the Xbox Live requests that
    follow its answer did not; when it came after, a proxy left out or turned
    off since was still used.
    """
    global _FOLLOWED
    proxies = urllib.request.getproxies_environment()
    if proxies != _FOLLOWED:
        # A new opener rather than None, which urlopen() in another thread
        # could read between its check and its use.
        urllib.request.install_opener(urllib.request.build_opener())
        _FOLLOWED = proxies


def _still_reachable(detected: DetectedProxy, reachable=None) -> bool:
    if not detected.active:
        return False
    check = reachable or _tcp_reachable
    for candidate in (detected.https, detected.http, detected.all):
        if not candidate:
            continue
        hp = _split_host_port(candidate)
        if hp and check(hp[0], hp[1]):
            return True
    return False


def apply(settings=None, environ: Optional[MutableMapping[str, str]] = None,
          *, probe_ports: bool = True, runner=None, config_home=None,
          reachable=None, prober=None) -> DetectedProxy:
    """Apply (or clear) auto-detected local proxy settings in ``environ``.

    When ``environ`` is omitted, updates ``os.environ`` while remembering the
    process's originally inherited proxy variables so toggling the setting off
    cleanly removes only what this module injected.
    """
    global _LAST_RESULT

    if environ is not None:
        inherited = _from_environment(environ)
        if inherited is not None:
            return inherited
        if not enabled(settings, environ):
            return DetectedProxy(source="none")
        detected = detect(
            environ, probe_ports=probe_ports, runner=runner,
            config_home=config_home, reachable=reachable, prober=prober,
        )
        if detected.active:
            _write_proxy_to_mapping(environ, detected)
        return detected

    with _LOCK:
        base = {k: v for k, v in _snapshot_inherited_locked().items() if v is not None}
        inherited = _from_environment(base)
        if inherited is not None:
            _restore_process_env_locked()
            _LAST_RESULT = inherited
            return inherited
        if not enabled(settings, os.environ):
            _DEAD_PORTS.clear()
            _restore_process_env_locked()
            _follow_locked()
            _LAST_RESULT = DetectedProxy(source="none")
            return _LAST_RESULT

    detected = detect(
        base, probe_ports=probe_ports, runner=runner,
        config_home=config_home, reachable=reachable, prober=prober,
    )
    with _LOCK:
        _restore_process_env_locked()
        if enabled(settings, os.environ) and detected.active:
            _write_proxy_to_mapping(os.environ, detected, track=_INJECTED_KEYS)
            before = _snapshot_inherited_locked()
            os.environ[_INJECTED_ENV] = json.dumps(
                {key: [os.environ[key], before.get(key)]
                 for key in sorted(_INJECTED_KEYS)})
            _LAST_RESULT = detected
        else:
            _LAST_RESULT = DetectedProxy(source="none")
        # A guess waits until leave_dead_guess() has tried it.
        if _LAST_RESULT.source != "probe" or _FOLLOWED:
            _follow_locked()
        return _LAST_RESULT


def apply_to_env(env: MutableMapping[str, str], settings=None,
                 *, reachable=None) -> DetectedProxy:
    """Ensure a child process ``env`` reflects the current proxy policy.

    Reuses an already-active detected proxy when its port is still listening;
    re-detects if a local proxy was started or stopped after launcher startup.
    """
    with _LOCK:
        inherited = _snapshot_inherited_locked()
        last = _LAST_RESULT
        injected = set(_INJECTED_KEYS)

    # Respect explicit caller/shell proxy vars that did not come from us.
    caller_proxy = any(
        (env.get(k) or "").strip() and k not in injected
        for k in _ACTIVE_PROXY_KEYS
    )
    if caller_proxy:
        return _from_environment(env) or DetectedProxy(source="none")

    if not enabled(settings, env):
        for key in injected:
            original = inherited.get(key)
            if original is None:
                env.pop(key, None)
            else:
                env[key] = original
        return DetectedProxy(source="none")

    if last is not None and last.source != "environment" and _still_reachable(last, reachable=reachable):
        _write_proxy_to_mapping(env, last)
        return last

    detected = apply(settings=settings, reachable=reachable)
    if detected.active:
        _write_proxy_to_mapping(env, detected)
    else:
        for key in injected:
            if inherited.get(key) is None:
                env.pop(key, None)
    return detected


def current_status() -> Optional[DetectedProxy]:
    """The most recent proxy detection result, if any."""
    with _LOCK:
        return _LAST_RESULT


def guessed() -> bool:
    """Whether the proxy in force is one the launcher found listening on this
    computer (the port probe) rather than one the player set anywhere.

    Only such a one may be left out when it does not get a download through:
    a proxy from the shell or the desktop's settings is there because someone
    wants the connections to go through it."""
    state = current_status()
    return state is not None and state.active and state.source == "probe"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _answers(url: str, through: Optional[str], timeout: float) -> bool:
    """Whether ``url`` answers anything at all, through the proxy given or,
    with None, without one."""
    way = {"http": through, "https": through} if through else {}
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler(way), _NoRedirect)
    try:
        opener.open(url, timeout=timeout).close()
    except urllib.error.HTTPError:
        return True
    except (OSError, http.client.HTTPException, ValueError):
        return False
    return True


def leave_dead_guess(url: str = "https://login.live.com/",
                     timeout: float = 10, answers=None) -> bool:
    """Drop a guessed proxy that does not reach ``url`` when the connection
    without it does. True when one was dropped.

    A proxy client that runs without a working server behind it still accepts
    every connection, and several answer "200" before they have reached
    anything, so the port probe takes it for a proxy. Downloads go around one
    like that on their own. The sign-in window cannot: it gets its proxy
    once, and stays white while the page never comes (#584). One the player
    set in the shell or the desktop is never touched. One that fails at once
    is asked a second time: a client whose server cut one connection, or that
    is still connecting, would be left out for as long as the launcher runs.
    """
    global _LAST_RESULT
    ask = answers or _answers
    dropped = False
    # Clients listen on two ports at times (10808 and 10809 for v2rayN).
    for _ in range(3):
        apply_to_env(os.environ.copy())
        state = current_status()
        began = time.monotonic()
        if not guessed() or ask(url, state.address, timeout):
            break
        at_once = time.monotonic() - began < timeout / 2
        if not dropped and not ask(url, None, timeout):
            break
        if at_once:
            time.sleep(2)
            if ask(url, state.address, timeout):
                break
        port = _split_host_port(state.address)[1]
        with _LOCK:
            _DEAD_PORTS.add(port)
            _restore_process_env_locked()
            _LAST_RESULT = DetectedProxy(source="none")
        dropped = True
        info(f"The proxy found on this computer (port {port}) does not reach "
             f"{urllib.parse.urlsplit(url).hostname}, and the connection "
             "without it does: leaving it out.")
    if dropped or guessed():
        with _LOCK:
            _follow_locked()
    return dropped


def _reset_for_tests():
    """Reset module-level snapshot state (for isolated unit tests)."""
    global _INHERITED_ENV, _LAST_RESULT, _FOLLOWED
    _DEAD_PORTS.clear()
    _FOLLOWED = None
    with _LOCK:
        _restore_process_env_locked()
        _INHERITED_ENV = None
        _LAST_RESULT = None
