"""bol.auth — Microsoft / Xbox Live native login (MSA + pre-auth chain)."""
# SPDX-License-Identifier: MIT

import base64
import calendar
import concurrent.futures
import fcntl
import http.client
import inspect
import json
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from . import crashdump, filelock, proxy, xboxstatus
from .config import (
    DATA,
    LOGS,
    MSA_CLIENT_ID,
    MSA_DIR,
    MSA_SCOPE,
    MSA_TOKEN,
    WINEGDK_REG,
    XBL_XODUS_HOME,
    XODUS_BIN,
    XODUS_HOME,
)
from .log import BolError, Cancelled, die, err, info, ok, warn
from .neterrors import BUSY_STATUSES
from .prefix import active_prefix, prefix_operation_lock
from .util import (
    download_failure_reason,
    download_hooks,
    http_post_form,
    load_settings,
    run_until_cancelled,
    save_settings,
    stop_if_cancelled,
)
from .wine_registry import (
    read_user_string,
    reg_delete,
    reg_dword,
    reg_sz,
    update_prefix_registry,
)

# "Keep the mouse inside the window" runs the game in Wine's virtual desktop,
# set in the prefix's user hive. The mark next to it says the launcher set
# that desktop, so the launcher takes it away again when the setting is
# turned off. A desktop set up by hand (winecfg) has no mark and is left
# alone. The mark used to be "_confine_applied" in settings.json, far from
# the values it stood for: any stale write of the settings put it back to
# False, and the desktop then stayed for good (#324: a 1600x900 desktop
# left in a prefix from 2026-11-12 to 2026-11-28).
_EXPLORER_KEY = r"Software\Wine\Explorer"
_DESKTOPS_KEY = r"Software\Wine\Explorer\Desktops"
_DESKTOP_MARK = "BedrockOnLinux"
_DESKTOP_MARK_VALUE = "confine_cursor"

_MSA_APP_ID = re.compile(r"<MSAAppId>\s*([0-9A-Fa-f]{16})\s*</MSAAppId>")


def msa_app_id(game_dir):
    """The MSA application ID ``MicrosoftGame.Config`` declares, or ``MSA_CLIENT_ID``."""
    if game_dir:
        for name in ("MicrosoftGame.Config", "MicrosoftGame.config"):
            try:
                raw = (Path(game_dir) / name).read_bytes()
            except OSError:
                continue
            text = (raw.decode("utf-16", "replace")
                    if raw[:2] in (b"\xff\xfe", b"\xfe\xff")
                    else raw.decode("utf-8", "replace"))
            match = _MSA_APP_ID.search(text)
            if match:
                return match.group(1).lower()
    return MSA_CLIENT_ID


def msa_load():
    f = MSA_DIR / "token.json"
    if f.is_file():
        try:
            return json.loads(f.read_text())
        except Exception:
            pass
    return {}


def msa_save(tok):
    MSA_DIR.mkdir(parents=True, exist_ok=True)
    p = MSA_DIR / "token.json"
    fd, tmp = tempfile.mkstemp(prefix=".token-", suffix=".tmp", dir=MSA_DIR)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(tok, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
        os.chmod(MSA_DIR, 0o700)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def msa_signed_in():
    return msa_load().get("refresh_token") == XODUS_XBL_TOKEN


def msa_signed_out_by_update():
    """Whether the account on file is one an earlier version linked.

    Its token predates #386 and is no account to this version, so the update
    signs the player out once. Nothing looks wrong until the game runs
    without Xbox Live, and then what the account owns is missing from it: the
    skin packs in the Dressing Room, free ones included (#396).
    """
    token = msa_load().get("refresh_token")
    return bool(token) and token != XODUS_XBL_TOKEN


# Settings ▸ Accounts, "Sign in to Xbox Live in Minecraft" (#531).
XBL_SIGN_IN_SETTING = "xbl_sign_in"


def xbl_sign_in_enabled(settings):
    """Whether Minecraft signs in to Xbox Live with the linked account.

    Off, PLAY starts Minecraft signed out, as when no account is linked,
    while that account still downloads, updates and licenses the game.
    Nothing else gave that choice once an account was linked: signing out
    unlinks the download as well, and linking the download links Xbox Live
    again (#386, #531).
    """
    return bool((settings or {}).get(XBL_SIGN_IN_SETTING, True))


def shown_gamertag(device):
    """The gamertag to show for a pre-auth cache: the one Minecraft and
    the Xbox app show.

    That is the modern gamertag ("Name#1234", or "Name" when it has no
    suffix). The classic one (the ``gtg`` claim) is the 15-character form
    kept for old titles; for an account that picked a modern gamertag it is
    one Xbox generated, so showing it made the launcher look signed in to
    someone else's account (#463). The classic one stays the fallback for a
    cache written before the modern claims were kept, or an account
    without them.
    """
    if not isinstance(device, dict):
        return None
    unique = device.get("xbl_unique_modern_gamertag")
    if isinstance(unique, str) and unique.strip():
        return unique.strip()
    modern = device.get("xbl_modern_gamertag")
    if isinstance(modern, str) and modern.strip():
        suffix = device.get("xbl_modern_gamertag_suffix")
        suffix = suffix.strip() if isinstance(suffix, str) else ""
        return f"{modern.strip()}#{suffix}" if suffix else modern.strip()
    classic = device.get("xbl_gamertag")
    return str(classic) if classic else None


def msa_gamertag():
    if not msa_signed_in():
        return None
    try:
        j = json.loads((DATA / "winegdk-preauth" / "device.json").read_text())
        return shown_gamertag(j)
    except Exception:
        return None


def msa_xuid(home=None):
    """Cached Xbox Live XUID for the signed-in account, or None."""
    base = Path(home) if home is not None else DATA
    if home is None and not msa_signed_in():
        return None
    try:
        j = json.loads((base / "winegdk-preauth" / "device.json").read_text())
        xuid = j.get("xbl_xuid")
        if xuid is not None and re.fullmatch(r"\d{1,32}", str(xuid)):
            return str(xuid)
    except Exception:
        pass
    return None


#: How long a cached Xbox Gamerpic is reused before refreshing in background.
_XBL_AVATAR_TTL_S = 7 * 86_400
#: Upper bound on downloaded Gamerpic payload (2 MiB).
_XBL_AVATAR_MAX_BYTES = 2 * 1024 * 1024


def cached_xbl_avatar(home=None):
    """Path to the locally cached Xbox Live Gamerpic for the signed-in
    account, or None when signed out or not yet cached."""
    base = Path(home) if home is not None else DATA
    xuid = msa_xuid(home=home)
    if not xuid:
        return None
    path = base / "msa" / f"avatar-{xuid}.img"
    try:
        if path.is_file() and path.stat().st_size > 0:
            return path
    except OSError:
        pass
    return None


def _clear_xbl_avatars():
    """Remove cached Gamerpic files from MSA_DIR on sign-out."""
    if not MSA_DIR.is_dir():
        return
    for entry in MSA_DIR.glob("avatar-*.img"):
        try:
            entry.unlink(missing_ok=True)
        except OSError:
            pass


def fetch_xbl_avatar(force=False, timeout=10):
    """Fetch and cache the signed-in account's Xbox Live Gamerpic.

    Uses the XSTS token already cached by ``xbl_preauth`` (falling back to
    ``mint_xsts_from_preauth("http://xboxlive.com")`` when needed). Never
    raises; returns the local cache Path on success or None on failure.
    """

    if not msa_signed_in():
        return None
    try:
        payload = json.loads(
            (DATA / "winegdk-preauth" / "device.json").read_text())
    except Exception:
        return None

    xuid = payload.get("xbl_xuid")
    if xuid is None or not re.fullmatch(r"\d{1,32}", str(xuid)):
        return None
    xuid = str(xuid)

    cache_path = MSA_DIR / f"avatar-{xuid}.img"
    if not force:
        try:
            st = cache_path.stat()
            if st.st_size > 0 and (time.time() - st.st_mtime) < _XBL_AVATAR_TTL_S:
                return cache_path
        except OSError:
            pass

    token = payload.get("xbl_token")
    uhs = payload.get("xbl_uhs")
    if not (isinstance(token, str) and token and isinstance(uhs, str) and uhs):
        minted = mint_xsts_from_preauth("http://xboxlive.com", timeout=timeout)
        if not minted:
            return cached_xbl_avatar()
        token = minted["token"]
        uhs = minted["uhs"]

    def _query_profile(x_uhs, x_token):
        url = (f"https://profile.xboxlive.com/users/xuid({xuid})"
               "/profile/settings?settings=GameDisplayPicRaw")
        req = urllib.request.Request(
            url, method="GET", headers={
                "Authorization": f"XBL3.0 x={x_uhs};{x_token}",
                "x-xbl-contract-version": "2",
                "Accept": "application/json",
                "User-Agent": "XAL Xbox Live Game (Windows; SDK; 1.0.0.0)",
            })
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    data = None
    try:
        data = _query_profile(uhs, token)
    except Exception:
        # Cached xbl_token may have expired; mint a fresh one once.
        minted = mint_xsts_from_preauth("http://xboxlive.com", timeout=timeout)
        if minted:
            try:
                data = _query_profile(minted["uhs"], minted["token"])
            except Exception:
                data = None
    if not isinstance(data, dict):
        return cached_xbl_avatar()

    pic_url = None
    for user in data.get("profileUsers") or ():
        for setting in user.get("settings") or ():
            if setting.get("id") == "GameDisplayPicRaw":
                val = (setting.get("value") or "").strip()
                if val.startswith("https://"):
                    pic_url = val
                    break
        if pic_url:
            break
    if not pic_url:
        return cached_xbl_avatar()

    try:
        img_req = urllib.request.Request(
            pic_url, method="GET", headers={
                "User-Agent": "XAL Xbox Live Game (Windows; SDK; 1.0.0.0)",
            })
        with urllib.request.urlopen(img_req, timeout=timeout) as resp:
            raw = resp.read(_XBL_AVATAR_MAX_BYTES + 1)
        if not raw or len(raw) > _XBL_AVATAR_MAX_BYTES:
            return cached_xbl_avatar()
        # Re-check sign-in right before persisting so a concurrent logout
        # never leaves an orphan avatar behind.
        if not msa_signed_in() or msa_xuid() != xuid:
            return None
        MSA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".avatar-", dir=MSA_DIR)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(raw)
                out.flush()
            os.chmod(tmp, 0o600)
            os.replace(tmp, cache_path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return cache_path
    except Exception:
        return cached_xbl_avatar()


def msa_logout():
    """Forget account credentials without retaining reusable Xbox tokens."""
    with prefix_operation_lock("sign out of Microsoft"):
        try:
            # Clear the durable Wine copy first. If this fails, leave the
            # canonical MSA token and account generation intact so the UI keeps
            # showing the real state and the user can safely retry.
            wine_reg_remove_refresh_token()
        except Exception as exc:
            raise BolError(
                "Could not remove the Microsoft login token from the Wine "
                "prefix; sign-out was cancelled."
            ) from exc

        try:
            # Rotate the account generation, purge Xbox tokens and remove the
            # canonical MSA refresh token under one lock. An in-flight login
            # either wins before this block (and is then deleted) or observes
            # the new epoch and is refused; it cannot resurrect the old account.
            _purge_account_preauth(MSA_DIR / "token.json")
            if MSA_DIR.is_dir():
                try:
                    fd = os.open(MSA_DIR, os.O_RDONLY
                                 | getattr(os, "O_DIRECTORY", 0))
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                except OSError:
                    pass
        except Exception as exc:
            # The registry token is already gone, but never claim success while
            # another reusable account cache may remain.
            raise BolError("Could not safely clear the Microsoft/Xbox account "
                           "cache; sign-out was cancelled.") from exc
    _clear_xbl_avatars()
    _xodus_xbl_logout()
    ok("Microsoft account signed out from this installation")
    return True


# What token.json holds in place of a refresh token once the Xbox Live
# session is Xodus's: the tokens themselves live in its own keyring, and the
# engine's XUser reads this value to take the launcher's pre-auth instead of
# refreshing an OAuth token of its own (winegdk-native5 0021).
XODUS_XBL_TOKEN = "xodus-xbl"


def _xbl_keyring():
    """The Xbox Live session's keyring (read at call time, for the tests)."""
    return XBL_XODUS_HOME / ".xodus-keyring.ron"


def download_account_differs():
    """Whether the download is linked to another account than Xbox Live.

    True when the download's sign-in holds another Microsoft account than
    the Xbox Live one, False when both hold the same, None when either is
    signed out or cannot be read. The game always plays as the Xbox Live
    account; the download's only fetches the game and its licence. A player
    who linked the account that owns Minecraft for the download alone went
    on playing as the other one, without its Realms or friends (#463).
    """
    if not msa_signed_in():
        return None
    from . import xodus
    play = xodus.keyring_account(_xbl_keyring())
    download = xodus.keyring_account()
    if not play or not download:
        return None
    for key in ("puid", "username"):
        mine = play.get(key, "").strip().casefold()
        other = download.get(key, "").strip().casefold()
        if mine and other:
            return mine != other
    return None


# What the Xbox Live sign-in printed last, for a bug report.
XBL_LOGIN_LOG_NAME = "xbox-login.log"


def _record_xbl_login(tail, outcome):
    """Keep what the last Xbox Live sign-in printed, for a bug report."""
    if outcome == "linked":
        from .xodus import finished_sign_in_lines
        tail = finished_sign_in_lines(tail)
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        with open(LOGS / XBL_LOGIN_LOG_NAME, "w", encoding="utf-8") as log:
            log.write(f"{time.strftime('%F %T')} xbox sign-in: {outcome}\n")
            for line in tail:
                log.write(line + "\n")
    except OSError:
        pass


def _xodus_xbl_home():
    """The Xodus home the Xbox Live session lives in, created 0700."""
    XBL_XODUS_HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(XBL_XODUS_HOME, 0o700)
    except OSError:
        pass
    return XBL_XODUS_HOME


def _xodus_xbl_env():
    """The environment for xodus-cli in the Xbox Live session's own home.

    Everything bol.xodus prepares for the Store sign-in applies here too:
    the bundled WebKitGTK where the host has none (every subcommand links
    the webview), the renderer and accessibility workarounds of #186 and
    #236, the XDG directories pinned inside the home and no inherited
    XODUS_LOG (#379). Only the home differs, so the two accounts can be
    switched independently.
    """
    from . import xodus
    return xodus._env(XODUS_BIN, base=_xodus_xbl_home())


def _copy_xodus_keyring(src_home, dst_home):
    """Copy ``.xodus-keyring.ron`` between isolated Xodus homes with 0600 mode.

    The device credentials come along, so the copy is the same Store device
    rather than one more of the ten an account may hold (#198).
    """
    src = Path(src_home) / ".xodus-keyring.ron"
    if not src.is_file():
        return False
    dst_home = Path(dst_home)
    dst_home.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(dst_home, 0o700)
    except OSError:
        pass
    dst = dst_home / ".xodus-keyring.ron"
    fd, tmp = tempfile.mkstemp(prefix=".keyring-", dir=dst_home)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(src.read_bytes())
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, dst)
        return True
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _xodus_xbl_logout():
    """End the Xbox Live session's Xodus sign-in, keeping its device.

    ``xodus-cli logout`` drops the account's tokens and keeps the device
    credentials, as bol.xodus.logout() does for the Store: deleting the
    keyring would make the next sign-in register one more Store device on
    the account, and it may hold ten (#198). Only when xodus-cli cannot run
    is the file removed, since leaving live tokens behind is worse.
    """
    logged_out = False
    if XODUS_BIN.is_file() and _xbl_keyring().exists():
        try:
            proc = subprocess.run(
                [str(XODUS_BIN), "logout"],
                env=_xodus_xbl_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
            )
            logged_out = proc.returncode == 0
        except Exception:
            logged_out = False
    if not logged_out:
        try:
            _xbl_keyring().unlink(missing_ok=True)
        except OSError:
            pass
    try:
        from . import xodus
        xodus.reset_webview_state(XBL_XODUS_HOME)
    except Exception:
        pass


# What ``xodus-cli xbl-ticket`` prints when login.live.com answered the token
# exchange with a SOAP fault (patch 0015): Microsoft was reached, and refused
# the account session saved on this computer -- one an earlier sign-in made
# and that expired or was revoked since. That is no network trouble, yet it
# reached the player as "Cannot reach Xbox Live", with a Retry that can only
# fail again and advice to check a connection that works: one way a sign-in
# an older version made stops working with no word of why (#506). A new
# sign-in is what mends it.
_XBL_TICKET_REFUSED = re.compile(r"login\.live\.com returned fault", re.I)
# The wait before the tickets are asked for a second time, when the first
# request never reached Microsoft: the game started offline over a name that
# did not resolve for a second.
_XBL_TICKET_PAUSE = 2


def _xodus_xbl_tickets(client_id=MSA_CLIENT_ID):
    """Fetch Windows Xbox Live RPS tickets via ``xodus-cli xbl-ticket``.

    Returns ``(tickets, None)``, or ``(None, "invalid_grant")`` when there is
    no session or Microsoft refused it. Raises when Microsoft was not reached.
    """
    if not XODUS_BIN.is_file():
        return None, "missing_xodus_cli"
    from . import xodus
    # Not only before a sign-in window (#584): what is left out is forgotten
    # when the launcher closes, and the next one, with the account linked
    # already, opens no window.
    proxy.leave_dead_guess()
    env = _xodus_xbl_env()

    def ask():
        return subprocess.run(
            [str(XODUS_BIN), "xbl-ticket", "--client-id", client_id],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=30,
            check=False,
        )

    started = time.monotonic()
    proc = ask()
    if (proc.returncode != 0
            and xodus._NO_NETWORK.search(proc.stderr or proc.stdout or "")
            and time.monotonic() - started <= _XBL_RETRY_WINDOW):
        info("Microsoft could not be reached for the Xbox Live tickets; "
             "asking once more.")
        time.sleep(_XBL_TICKET_PAUSE)
        proc = ask()
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        cause = xodus._failure_line(detail.splitlines()) if detail else ""
        if "not logged in" in detail.lower():
            # Which entry the keyring lacks. Straight after a sign-in, it is
            # all there is to tell why it did not count as one (#554).
            info(f"No Xbox Live session on this computer: {cause[:240]}")
            return None, "invalid_grant"
        if _XBL_TICKET_REFUSED.search(detail):
            # The fault says no more than that, so Microsoft failing reads
            # like Microsoft refusing, and a refused sign-in is one the
            # player is asked to replace: the saved account would go for an
            # outage that ends by itself.
            incident = xboxstatus.sign_in_incident()
            if incident is not None:
                raise RuntimeError("login.live.com returned a fault while "
                                   + xboxstatus.describe(incident))
            warn("Microsoft refused the Xbox Live session saved on this "
                 f"computer: {cause[:240]}")
            return None, "invalid_grant"
        raise RuntimeError(cause or f"xodus-cli xbl-ticket exited {proc.returncode}")
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise RuntimeError("xodus-cli xbl-ticket did not answer JSON") from exc
    if not isinstance(data, dict) or not data.get("user_token") or not data.get("device_rps"):
        raise RuntimeError("xodus-cli xbl-ticket returned incomplete JSON")
    return data, None


def msa_refresh_result(refresh_token, client_id=MSA_CLIENT_ID):
    """Return ``(fresh_token, error)`` for an MSA refresh response.

    Transport failures still raise, which lets callers distinguish an offline
    machine from Microsoft's explicit ``invalid_grant`` response.  Keep this
    detail here rather than making every caller repeat the token endpoint.
    """
    if refresh_token == XODUS_XBL_TOKEN:
        tickets, error = _xodus_xbl_tickets(client_id=client_id)
        if error:
            return None, error
        return ({
            "access_token": tickets["user_token"],
            "device_rps": tickets["device_rps"],
            "refresh_token": XODUS_XBL_TOKEN,
        }, None)
    t = http_post_form(MSA_TOKEN, {
        "client_id": client_id, "scope": MSA_SCOPE,
        "grant_type": "refresh_token", "refresh_token": refresh_token})
    return (t if t.get("refresh_token") else None, t.get("error"))


def msa_refresh(refresh_token, client_id=MSA_CLIENT_ID):
    """Trade a refresh token for a fresh one (same shape WineGDK's XUser uses
    internally). Returns the token dict, or None if it was rejected."""
    fresh, _error = msa_refresh_result(refresh_token, client_id=client_id)
    return fresh


def _prepare_xbl_window():
    """xodus-cli, and the environment its Xbox Live sign-in runs in."""
    from . import xodus
    binary = xodus.ensure_cli()
    xodus.share_device(XBL_XODUS_HOME)
    proxy.leave_dead_guess()
    env = _xodus_xbl_env()
    # A sign-in stopped by now must not wipe the state of the next one.
    stop_if_cancelled()
    # A sign-in abandoned half-way is resumed into by the next one and loads
    # for ever (#214): start each from nothing.
    xodus.reset_webview_state(XBL_XODUS_HOME)
    return binary, env


class NativeAuth:
    """Windows Xbox Live login via xodus-cli (InlineLogin/RST2)."""

    def __init__(self):
        self._stop = False
        self._stop_event = None
        self._proc = None

    def signed_in(self):
        return msa_signed_in()

    def start(self, on_auth=None, on_online=None, on_window=None,
              on_failed=None, on_page=None, on_progress=None):
        """Sign in on a worker thread.

        ``on_window`` is called once the sign-in window is up, so a caller
        can offer to cancel it; ``on_page`` once its first page has loaded,
        so the window is really there; ``on_failed`` once a sign-in that was not
        stopped ends without an account; ``on_progress`` with the line to
        show while the downloads ahead of the window run
        (xodus.SignInDownloadStatus). ``on_auth`` belonged to the device
        code this replaced and is never called.
        """
        if msa_signed_in():
            if on_online:
                on_online()
            ok("Microsoft account already linked (in-game login)")
            return
        self._stop = False
        # Each sign-in has its own stop: one stopped before its window may
        # still be on its way out of a download when the next one starts,
        # and resetting a shared flag would let it open its window (#481).
        stop_event = self._stop_event = threading.Event()
        # Capture the account generation synchronously before the worker can
        # race a Sign-out. A token response from this flow may only be stored
        # while this exact generation is still current.
        account_epoch = _account_cache_epoch(DATA / "winegdk-preauth")
        threading.Thread(target=self._flow,
                         args=(on_auth, on_online, account_epoch),
                         kwargs={"on_window": on_window,
                                 "on_failed": on_failed,
                                 "on_page": on_page,
                                 "on_progress": on_progress,
                                 "stop_event": stop_event},
                         daemon=True).start()

    def _window(self, binary, env, stopped, on_window, on_page):
        """One sign-in window, from its start to its end: the process, what
        it printed, and what watched it."""
        from . import xodus
        try:
            self._proc = subprocess.Popen(
                [str(binary), "login"], env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, errors="replace",
                # Its own session, so stop() can take the webview's
                # children with it; and a private keyring, which Xodus
                # writes with a plain fs::write (#379).
                start_new_session=True, umask=0o077)
        except OSError as exc:
            failure = BolError(
                f"Could not start the Microsoft sign-in: {exc}")
            xodus.sign_in_never_opened(failure, _record_xbl_login)
            raise failure from exc
        proc = self._proc
        if stopped():
            # Stopped while the window started: close it at once.
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (OSError, ProcessLookupError):
                proc.terminate()
        elif on_window:
            on_window()
        bounce = xodus.SignInBounced()
        watch = xodus.watch_window(proc, env)
        try:
            if on_page:
                out = xodus.read_sign_in(proc, on_page, bounce=bounce,
                                         watch=watch)
            else:
                out, _ = proc.communicate()
                for line in (out or "").splitlines():
                    bounce.feed(line)
        finally:
            watch.stop()
            self._proc = None
        return proc, out, bounce, watch

    def _flow(self, on_auth, on_online, account_epoch=None, on_window=None,
              on_failed=None, on_page=None, on_progress=None,
              stop_event=None):
        def stopped():
            return self._stop or (stop_event is not None
                                  and stop_event.is_set())

        linked = False
        failure_message = ""
        # Set while Microsoft is asked for the account's Xbox Live tickets:
        # the one step here that an Xbox Live outage can fail. What ends the
        # sign-in before it is the window's own doing.
        asking_xbox = False
        try:
            if account_epoch is None:
                account_epoch = _account_cache_epoch(
                    DATA / "winegdk-preauth")
            from . import xodus
            status = (xodus.SignInDownloadStatus(on_progress)
                      if on_progress else None)
            try:
                # The downloads ahead of the window say how far they are,
                # and stop when the sign-in is cancelled (#481).
                with download_hooks(
                        cancelled=stopped,
                        on_progress=status.progress if status else None,
                        on_retry=status.retry if status else None,
                        on_connect=status.connect if status else None):
                    binary, env = run_until_cancelled(_prepare_xbl_window)
            except Exception as exc:
                xodus.sign_in_never_opened(exc, _record_xbl_login)
                raise
            if stopped():
                raise Cancelled("the sign-in was stopped before its window "
                                "opened")
            info("Sign in to your Microsoft account for Xbox Live …")
            while True:
                proc, out, bounce, watch = self._window(
                    binary, env, stopped, on_window, on_page)
                if stopped() or not watch.blank:
                    break
                # It showed nothing of its page, and was closed to be opened
                # again with the other renderer (#585).
                xodus.reset_webview_state(XBL_XODUS_HOME)
            rc = proc.returncode
            tail = [line for line in (out or "").splitlines()
                    if line.strip()][-40:]
            # xodus-cli exits 0 after "Didn't log in" too: a window closed
            # by hand, or a refusal, is no account either (#459).
            no_account = bool(xodus._LOGIN_ABANDONED.search(out or ""))
            _record_xbl_login(
                xodus.sign_in_log(tail, env, watch),
                "cancelled" if stopped() else
                "sent back to the start by account.live.com"
                if bounce.bounced else
                f"not linked (exit {rc})" if rc != 0 or no_account else
                "linked")
            if stopped():
                return
            if bounce.bounced:
                warn("Microsoft's account site sent the sign-in back to its "
                     "first page; closed the window instead of letting it "
                     "loop.")
                die(xodus.ACCOUNT_SITE_MESSAGE, fixable=True)
            refused = xodus.sign_in_ended_without_account(out)
            if refused:
                die(refused, fixable=True)
            if rc != 0 or no_account:
                if no_account:
                    from .i18n import tr
                    die(tr("The Microsoft sign-in window was closed before "
                           "sign-in finished. Click 'Sign in' to try again."))
                die(xodus._format_login_failure(
                    "Microsoft sign-in did not complete",
                    out or "", tail, log_path=LOGS / XBL_LOGIN_LOG_NAME))
            xodus._protect_keyring(_xbl_keyring())
            asking_xbox = True
            tickets, error = _xodus_xbl_tickets()
            if error == "invalid_grant":
                # The sign-in just wrote the account; one more ask is cheaper
                # than sending the player through the window again.
                info("Xbox Live had no tickets for the new sign-in yet; "
                     "asking once more.")
                time.sleep(2)
                tickets, error = _xodus_xbl_tickets()
            if error or not tickets:
                die("Signed in, but Xbox Live did not hand out its tickets "
                    f"({error}). Click 'Sign in' again.")
            asking_xbox = False
            token = {
                "refresh_token": XODUS_XBL_TOKEN,
                "access_token": tickets["user_token"],
                "device_rps": tickets["device_rps"],
                "obtained": int(time.time()),
            }
            if not msa_save_for_account_epoch(token, account_epoch):
                warn("Microsoft sign-in response arrived after the "
                     "account was signed out; discarded it.")
                return
            if stopped() or _account_cache_epoch(
                    DATA / "winegdk-preauth") != account_epoch:
                return
            # The first sign-in links the download too, so a new player
            # signs in once; either account can be switched later.
            try:
                if not xodus.signed_in():
                    _copy_xodus_keyring(XBL_XODUS_HOME, XODUS_HOME)
            except Exception as exc:
                warn(f"Could not link the Minecraft download to this "
                     f"account ({exc}); sign in to it separately.")
            linked = True
            if on_online:
                on_online()
            ok("Microsoft account linked (Xbox Live)")
        except Cancelled as exc:
            if stopped():
                _record_xbl_login([], "cancelled before its window opened")
            else:
                failure_message = str(exc)
        except BolError as exc:
            failure_message = str(exc)
        except Exception as ex:
            failure_message = str(ex)
            if not getattr(ex, "reported", False):
                err(f"Native login error: {ex}")
        finally:
            if asking_xbox and not stopped():
                failure_message = (xboxstatus.outage_message()
                                   or failure_message)
            # A window closed, a refusal or a crash: whoever is showing
            # "Signing in…" has to hear the sign-in is over.
            if not linked and not stopped() and on_failed:
                try:
                    params = inspect.signature(on_failed).parameters
                except (TypeError, ValueError):
                    on_failed(failure_message)
                else:
                    accepts_arg = any(
                        p.kind in (
                            p.POSITIONAL_ONLY,
                            p.POSITIONAL_OR_KEYWORD,
                            p.VAR_POSITIONAL,
                        )
                        for p in params.values()
                    )
                    if accepts_arg:
                        on_failed(failure_message)
                    else:
                        on_failed()

    def stop(self):
        self._stop = True
        if self._stop_event is not None:
            self._stop_event.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            # The webview runs in the sign-in's own session; take it along.
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (OSError, ProcessLookupError):
                try:
                    proc.terminate()
                except OSError:
                    pass


class _HttpResp:
    """Minimal requests-style response built on urllib, so xbl_preauth can drop
    the third-party `requests` dependency — only cryptography remains."""

    def __init__(self, status_code, raw):
        self.status_code = status_code
        self._raw = raw

    def json(self):
        return json.loads(self._raw)


# The waits before a request to Xbox Live is sent a second and a third time:
# after an answer that says it is overloaded or briefly down (BUSY_STATUSES),
# or a connection it cut. Both usually pass within seconds, and a single one
# cost the whole session its Realms, servers and friends. A request that hung
# until its timeout is not sent again: the next one would hang too, and PLAY
# waits for it.
_XBL_RETRY_PAUSES = (1, 3)
# No retry once a request has taken this long, nor when Xbox Live asks for a
# longer wait than PLAY can hold the player for.
_XBL_RETRY_WINDOW = 10
_XBL_RETRY_AFTER_MAX = 5


def _retry_after(headers):
    """The seconds a ``Retry-After`` header asks for; 0 without one."""
    value = str((headers.get("Retry-After") if headers else None) or "")
    return int(value) if re.fullmatch(r"[0-9]{1,6}", value.strip()) else 0


def _xbl_send(build_request, timeout=15):
    """Send ``build_request()`` to Xbox Live: its answer, whatever the HTTP
    status, or the error of a connection that failed.

    The request is built anew for every attempt, since its signature carries
    the time it was made.
    """
    started = time.monotonic()
    pauses = iter(_XBL_RETRY_PAUSES)
    while True:
        answer = failure = None
        wait = 0
        try:
            with urllib.request.urlopen(build_request(),
                                        timeout=timeout) as resp:
                answer = _HttpResp(resp.status, resp.read())
        except urllib.error.HTTPError as exc:
            # The status alone is an answer. A 503 whose error page was cut
            # short raised from this read, and the caller took that for a
            # network that never reached Xbox Live.
            try:
                raw = exc.read()
            except (OSError, http.client.HTTPException):
                raw = b""
            answer = _HttpResp(exc.code, raw)
            wait = _retry_after(exc.headers)
        except OSError as exc:
            cause = getattr(exc, "reason", exc)
            if not (isinstance(cause, ConnectionError)
                    and not isinstance(cause, ConnectionRefusedError)):
                raise
            failure = exc
        if answer is not None and answer.status_code not in BUSY_STATUSES:
            return answer
        pause = next(pauses, None)
        if (pause is None or wait > _XBL_RETRY_AFTER_MAX
                or time.monotonic() - started > _XBL_RETRY_WINDOW):
            if failure is not None:
                raise failure
            return answer
        time.sleep(max(pause, wait))


def _network_error(exc, host):
    """``(network error: ...)`` for a log line: what the connection to
    ``host`` died of, in words of our own.

    The exception's text is never quoted, since a request holds tokens. Only
    "network error" was logged, the same for a dead resolver, a proxy that
    refuses and an Xbox Live that hangs, so no report could tell a player's
    network from Microsoft's (#543, #545).
    """
    reason = download_failure_reason(str(exc), host)
    if reason is None:
        cause = getattr(exc, "reason", None)
        reason = type(cause if isinstance(cause, BaseException)
                      else exc).__name__
    return f"(network error: {reason})"


def _xbox_signature(priv, method, path, body_bytes, now=None):
    """The ``Signature`` header Xbox Live auth endpoints want from a device.

    Wire format: ver(4) + ts(8) + raw ECDSA-P-256 r||s (64), 76 bytes, in
    base64. The bytes signed put 0x00 separators between every field:
      ver(4) || \\0 || ts(8) || \\0 || method || \\0 || path || \\0 || auth || \\0 || body || \\0
    and SHA-256 of that is what gets signed (matches Wine-side
    DeviceAuth_SignRequest in dlls/xgameruntime/.../DeviceAuth.c).
    """

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import (
        decode_dss_signature,
    )
    now_ft = int(((time.time() if now is None else now) + 11644473600) * 1e7)
    ver = (1).to_bytes(4, "big")
    ts = now_ft.to_bytes(8, "big")
    hash_input = (ver + b"\0" + ts + b"\0"
                  + method.encode() + b"\0"
                  + path.encode() + b"\0"
                  + b"" + b"\0"
                  + body_bytes + b"\0")
    r, s = decode_dss_signature(
        priv.sign(hash_input, ec.ECDSA(hashes.SHA256())))
    return base64.b64encode(ver + ts + r.to_bytes(32, "big")
                            + s.to_bytes(32, "big")).decode()


def _mint_failure(exc):
    """Why Xbox Live gave no token, in a few words that hold no secret."""
    if isinstance(exc, urllib.error.HTTPError):
        try:
            xerr = json.loads(exc.read()).get("XErr")
        except (OSError, ValueError, AttributeError):
            xerr = None
        return f"HTTP {exc.code}" + _xerr_suffix(
            xerr if isinstance(xerr, int) else None)
    cause = getattr(exc, "reason", None)
    return type(cause if isinstance(cause, BaseException) else exc).__name__


def mint_xsts_from_preauth(relying_party, path=None, timeout=15,
                           title_bound=True, errors=None):
    """One device-bound user XSTS token for ``relying_party``, or None.

    Built from what ``xbl_preauth`` already cached -- the device key, the
    device token and the user token -- so it needs no Microsoft sign-in and
    no SISU round trip: one request to xsts.auth.xboxlive.com, signed like
    every other one this module makes. It serves audiences only a side
    feature needs (the event tickets of ``bol.gameevents``), which must not
    make the pre-auth chain itself any longer or any more fragile.

    ``title_bound`` adds Minecraft's own title claim when the pre-auth holds
    one. ``errors``, a list, is given the reason when there is no token.

    Returns ``{"token", "uhs", "expiry_epoch"}``, or None when the cache
    cannot serve the request or Xbox Live refused it. Never raises.
    """

    try:
        from cryptography.hazmat.primitives import serialization

        cache = Path(path) if path is not None else DATA / "winegdk-preauth"
        payload = json.loads((cache / "device.json").read_text())
        priv = serialization.load_pem_private_key(
            (cache / "device-key.pem").read_bytes(), password=None)
        device_token = payload.get("device_token")
        user_token = payload.get("user_token")
        title_token = payload.get("title_token")
        if not (isinstance(device_token, str) and device_token
                and isinstance(user_token, str) and user_token):
            return None
        numbers = priv.public_key().public_numbers()
        proof_key = {
            "alg": "ES256", "crv": "P-256", "kty": "EC", "use": "sig",
            "x": base64.b64encode(numbers.x.to_bytes(32, "big")).decode(),
            "y": base64.b64encode(numbers.y.to_bytes(32, "big")).decode(),
        }
        props = {
            "SandboxId": "RETAIL",
            "UserTokens": [user_token],
            "DeviceToken": device_token,
            "ProofKey": proof_key,
        }
        if title_bound and isinstance(title_token, str) and title_token:
            props["TitleToken"] = title_token
        body = json.dumps({
            "RelyingParty": relying_party,
            "TokenType": "JWT",
            "Properties": props,
        }, separators=(",", ":")).encode()
        request = urllib.request.Request(
            "https://xsts.auth.xboxlive.com/xsts/authorize", data=body,
            method="POST", headers={
                "User-Agent": "XAL Xbox Live Game (Windows; SDK; 1.0.0.0)",
                "Content-Type": "application/json",
                "x-xbl-contract-version": "1",
                "Signature": _xbox_signature(priv, "POST", "/xsts/authorize",
                                             body),
            })
        with urllib.request.urlopen(request, timeout=timeout) as response:
            answer = json.loads(response.read())
        token = answer["Token"]
        uhs = answer["DisplayClaims"]["xui"][0]["uhs"]
        if not (isinstance(token, str) and token and uhs):
            return None
        expiry = None
        try:
            expiry = int(calendar.timegm(_parse_xbox_expiry(
                answer.get("NotAfter", "")).utctimetuple()))
        except (TypeError, ValueError):
            pass
        return {"token": token, "uhs": str(uhs), "expiry_epoch": expiry}
    except Exception as exc:  # a side feature: a failure means "no token"
        if errors is not None:
            errors.append(_mint_failure(exc))
        return None


_XBL_PREAUTH_DIAGNOSTIC = None
_XBL_PREAUTH_DIAGNOSTIC_LOCK = threading.Lock()

# What tells that failure in minecraft.log, where the message ends up.
XBOX_OUTAGE_MARK = "Xbox Live is down on Microsoft's side"

_XBL_PREAUTH_MESSAGES = {
    "age": (
        "Xbox Live requires age or family-account verification. Review the "
        "account's birth date, family membership and Xbox privacy settings, "
        "then sign out and sign in again."
    ),
    "account": (
        "Xbox Live rejected this Microsoft account. Sign in on xbox.com, "
        "finish creating or verifying the Xbox profile and accept any "
        "requested terms, then sign out and sign in again."
    ),
    # Microsoft's token endpoint answered, and refused the saved refresh
    # token (invalid_grant): Xbox Live was never asked anything, so its
    # profile advice would send people to fix an account nothing is wrong
    # with.
    "signin": (
        "Microsoft no longer accepts the sign-in saved on this computer, so "
        "Xbox Live could not be asked for a session. Sign out in the "
        "launcher, sign in again, then click PLAY."
    ),
    "network": (
        "Xbox Live could not be reached. Check the Internet connection, DNS, "
        "VPN or proxy and firewall, then try again."
    ),
    # It was reached: it answered 429 or 5xx, every time it was asked. Said
    # as "could not be reached", that sent people to check a DNS, a VPN and a
    # firewall that had just carried Xbox Live's answer.
    "busy": (
        "Xbox Live answered, but could not serve the sign-in right now. Try "
        "again in a few minutes."
    ),
    # Microsoft's own status page reports the outage (bol.xboxstatus).
    "outage": (
        XBOX_OUTAGE_MARK + ": its status page reports an "
        "outage of the sign-in. It is not this computer or its connection, "
        "and the account stays linked. Try again once Microsoft has fixed it."
    ),
    "local": (
        "Xbox Live support is incomplete in this installation. Run Repair, "
        "then try again."
    ),
    # Repair reinstalls the game and the engine, not the launcher's own
    # Python packages: saying "Run Repair" sent people round in a loop.
    "dependency": (
        "Xbox Live needs the Python package cryptography, which this Python "
        "does not have, and the launcher could not download it. Install "
        "python3-cryptography (python-cryptography on Arch) with your "
        "package manager, or use the AppImage or Flatpak, which carry it."
    ),
    "session": (
        "The Microsoft account changed while Xbox Live was being prepared. "
        "Start the game again with the current account."
    ),
    "service": (
        "Xbox Live returned an unexpected response. Try again later; if it "
        "continues, enable diagnostics and include the pre-auth stage."
    ),
    "incomplete": (
        "Xbox Live did not provide every token required for multiplayer. "
        "Verify the Xbox profile and account settings, then try again."
    ),
}

_XBL_PREAUTH_DIAGNOSTIC_PRIORITY = {
    "incomplete": 10,
    "service": 20,
    "network": 30,
    "busy": 30,
    "local": 40,
    "dependency": 40,
    "session": 40,
    "account": 50,
    "signin": 50,
    "age": 60,
    "outage": 70,
}

# The failures an outage at Microsoft looks like from here. An account Xbox
# Live names the problem of (an XErr), a refused sign-in and a missing
# package have a cause of their own, outage or not.
_XBL_OUTAGE_CATEGORIES = frozenset({
    "network", "busy", "service", "incomplete", "account"})

# These Xbox service errors have an explicit age/family-account resolution.
# Keep the whitelist numeric: response bodies and their free-form messages can
# contain credentials and must never be retained in launcher state or logs.
_XBL_AGE_ERROR_CODES = {
    2148916236,  # Adult verification is required.
    2148916237,  # Adult verification is unavailable for this account.
    2148916238,  # Child account must be added to a Microsoft family.
    2148916229,  # Family settings block online play.
}

_XBL_ACCOUNT_ERROR_CODES = {
    2148916227,  # The account is suspended from Xbox Live.
    2148916233,  # The Microsoft account has no Xbox profile.
    2148916234,  # The Xbox terms of use were never accepted.
    2148916235,  # Xbox Live is unavailable for the account/region.
}

# One XErr says exactly what to fix, and every one of them arrives as the same
# bare "HTTP 401" otherwise: the generic account advice cannot tell a missing
# profile from a suspension or a region Xbox Live does not serve.
_XBL_ERROR_CODE_MESSAGES = {
    2148916227: (
        "Xbox Live has suspended this Microsoft account, so it cannot sign "
        "in to any Xbox service. Check the enforcement status on "
        "xbox.com, or play offline."
    ),
    2148916229: (
        "This account's family settings block online play. An adult in the "
        "Microsoft family must allow it in the Xbox privacy and online "
        "safety settings, then sign out and sign in again."
    ),
    2148916233: (
        "This Microsoft account has no Xbox profile yet. Sign in once on "
        "xbox.com or in the Xbox app to create the profile and pick a "
        "gamertag, then sign out and sign in again in the launcher."
    ),
    2148916234: (
        "This Microsoft account has not accepted the Xbox terms of use. Sign "
        "in on xbox.com and accept them, then sign out and sign in again in "
        "the launcher."
    ),
    2148916235: (
        "Xbox Live is not available in this Microsoft account's country or "
        "region. Single-player worlds and LAN play still work."
    ),
}


# What a pre-auth request running beside others would have warned about and
# recorded, held per thread until it can be replayed in order.
_DEFERRED = threading.local()


def _clear_xbl_preauth_diagnostic():
    global _XBL_PREAUTH_DIAGNOSTIC
    with _XBL_PREAUTH_DIAGNOSTIC_LOCK:
        _XBL_PREAUTH_DIAGNOSTIC = None


def _record_xbl_preauth_diagnostic(
        stage, category, http_status=None, error_code=None):
    """Retain only whitelisted, non-secret details about a pre-auth failure."""

    global _XBL_PREAUTH_DIAGNOSTIC
    if (not isinstance(stage, str)
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", stage)):
        stage = "unknown"
    if category not in _XBL_PREAUTH_MESSAGES:
        category = "service"

    diagnostic = {
        "stage": stage,
        "category": category,
        "message": _XBL_PREAUTH_MESSAGES[category],
    }
    if (isinstance(http_status, int) and not isinstance(http_status, bool)
            and 100 <= http_status <= 599):
        diagnostic["http_status"] = http_status
    if (isinstance(error_code, int) and not isinstance(error_code, bool)
            and 0 <= error_code <= 0xffffffff):
        diagnostic["error_code"] = error_code

    with _XBL_PREAUTH_DIAGNOSTIC_LOCK:
        previous = _XBL_PREAUTH_DIAGNOSTIC
        if (previous is None
                or _XBL_PREAUTH_DIAGNOSTIC_PRIORITY[category]
                > _XBL_PREAUTH_DIAGNOSTIC_PRIORITY[
                    previous.get("category", "service")]):
            _XBL_PREAUTH_DIAGNOSTIC = diagnostic


def _put_down_to_outage():
    """Ask Microsoft's status page whether an outage is behind the failure
    just recorded, and record that instead when it is.

    Blocks for the page's short timeout: for the thread that ran the
    pre-auth, which is never the window's.
    """
    diagnostic = xbl_preauth_diagnostic()
    if (diagnostic is None or "error_code" in diagnostic
            or diagnostic["category"] not in _XBL_OUTAGE_CATEGORIES):
        return
    incident = xboxstatus.sign_in_incident()
    if incident is None:
        return
    warn(xboxstatus.describe(incident) + ".")
    _record_xbl_preauth_diagnostic(
        diagnostic["stage"], "outage", diagnostic.get("http_status"))


def xbl_preauth_diagnostic():
    """Return a copy of the last sanitized pre-auth failure, if any."""

    with _XBL_PREAUTH_DIAGNOSTIC_LOCK:
        if _XBL_PREAUTH_DIAGNOSTIC is None:
            return None
        return dict(_XBL_PREAUTH_DIAGNOSTIC)


# A drifted host clock puts the signed XSTS request outside its validity
# window, and Xbox Live answers exactly like a genuinely unusable account. The
# generic advice then sends people to xbox.com to fix a profile that is fine.
_XBL_CLOCK_CATEGORIES = frozenset({"account", "age", "session", "service"})

_XBL_CLOCK_HINT = (
    " The system clock is also not synchronized, which by itself makes Xbox "
    "Live reject the sign-in: correct the host date/time first (for example "
    "`sudo timedatectl set-ntp true`), then try again."
)


def xbl_preauth_error_message():
    """Return an actionable, credential-free message for the last failure."""

    diagnostic = xbl_preauth_diagnostic()
    if diagnostic is None:
        return None
    message = diagnostic["message"]
    error_code = diagnostic.get("error_code")
    if error_code is not None:
        message = _XBL_ERROR_CODE_MESSAGES.get(error_code, message)
        message += " (Xbox error 0x%08X)" % error_code
    if diagnostic.get("category") in _XBL_CLOCK_CATEGORIES:
        try:
            from .network import clock_is_unsynchronized
            if clock_is_unsynchronized():
                message += _XBL_CLOCK_HINT
        except Exception:
            pass
    return message


def _xerr_suffix(error_code):
    """`` (XErr 0x8015DC09)`` for a log line, or nothing without a code.

    The XErr is a numeric, non-secret classifier; without it a support log
    only reads "HTTP 401" and every account problem looks the same.
    """
    if error_code is None:
        return ""
    return " (XErr 0x%08X)" % error_code


def _xbl_response_error(response):
    """Classify an HTTP failure without preserving its response body."""

    status = getattr(response, "status_code", None)
    error_code = None
    try:
        payload = response.json()
    except (TypeError, ValueError, AttributeError):
        payload = None
    if isinstance(payload, dict):
        lowered = {str(key).casefold(): value
                   for key, value in payload.items()}
        value = lowered.get("xerr")
        if value is None:
            value = lowered.get("xerrcode")
        if isinstance(value, int) and not isinstance(value, bool):
            error_code = value
        elif isinstance(value, str) and re.fullmatch(
                r"(?:[0-9]{1,10}|0x[0-9a-fA-F]{1,8})", value):
            error_code = int(value, 16 if value.startswith("0x") else 10)
        if error_code is not None and not 0 <= error_code <= 0xffffffff:
            error_code = None

    if error_code in _XBL_AGE_ERROR_CODES:
        category = "age"
    elif (error_code in _XBL_ACCOUNT_ERROR_CODES
          or status in (400, 401)
          or (status == 403 and error_code is not None)):
        # A real Xbox Live rejection always names an XErr. A bare 403 is an
        # edge or policy refusal instead (#149 got one from every SISU call
        # while XSTS kept issuing tokens for the same account), and sending
        # people to xbox.com to repair a healthy profile only wastes their
        # time.
        category = "account"
    elif status in (408, 425, 429) or (
            isinstance(status, int) and status >= 500):
        category = "busy"
    else:
        category = "service"
    return category, status, error_code


_ONLINE_PREAUTH_REQUIREMENTS = {
    "device_token": "device_token_expiry",
    "user_token": "user_token_expiry",
    "xbl_token": "xbl_token_expiry",
    "sisu_token": "sisu_expiry",
    "sisu_rp": None,
    "sisu_uhs": None,
    "mp_token": "mp_expiry",
    "mp_rp": None,
    "mp_uhs": None,
    "realms_token": "realms_expiry",
    "realms_rp": None,
    "realms_uhs": None,
    "xbl_xuid": None,
}


# How much validity a cached online payload has to have left before a launch
# reuses it instead of re-running the whole device/user/XSTS/SISU chain. Wide
# enough to cover a play session so PLAY doesn't sign off mid-game; far
# short of the hours-long lifetime Xbox actually issues these tokens with.
_PREAUTH_REUSE_MARGIN = 1800


_WINEGDK_EXPIRY_EPOCH_FIELDS = {
    "user_token_expiry": "user_token_expiry_epoch",
    "xbl_token_expiry": "xbl_token_expiry_epoch",
    "achievements_expiry": "achievements_expiry_epoch",
    "sisu_expiry": "sisu_expiry_epoch",
    "mp_expiry": "mp_expiry_epoch",
    "realms_expiry": "realms_expiry_epoch",
    "lic_expiry": "lic_expiry_epoch",
}


_XBOX_SUBMICROSECOND_FRACTION = re.compile(
    r"(\.\d{6})\d+(?=(?:Z|[+-]\d{2}:\d{2})?$)"
)

_ACHIEVEMENTS_FIELDS = (
    "achievements_token",
    "achievements_uhs",
    "achievements_expiry",
)
_ACHIEVEMENTS_CACHE_FIELDS = (
    *_ACHIEVEMENTS_FIELDS,
    "achievements_expiry_epoch",
)


def _normalize_xbox_expiry(raw):
    """Convert Xbox's ISO timestamp to Python 3.9's accepted grammar."""
    normalized = _XBOX_SUBMICROSECOND_FRACTION.sub(r"\1", raw.strip())
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    return normalized


def _parse_xbox_expiry(raw):
    """Parse an Xbox ``NotAfter`` timestamp on every supported Python.

    Xbox currently returns seven fractional-second digits (100 ns precision),
    while :meth:`datetime.datetime.fromisoformat` on Python 3.9 accepts only
    three or six.  Discarding precision below one microsecond is harmless for
    expiry checks and keeps the portable zipapp compatible with Python 3.9.
    """

    return datetime.fromisoformat(_normalize_xbox_expiry(raw))


def _normalize_xbl_privileges(raw):
    """Return an optional, canonical Xbox privilege claim.

    Xbox currently exposes ``DisplayClaims.xui[0].prv`` as a space-separated
    string.  Accept a sequence as well so the launcher remains tolerant of a
    service-side representation change, but only retain unsigned decimal IDs.
    Keeping this as a canonical string makes it straightforward for WineGDK's
    small JSON reader to consume without trusting the original claim shape.
    """
    if isinstance(raw, str):
        values = re.split(r"[\s,]+", raw.strip()) if raw.strip() else []
    elif isinstance(raw, (list, tuple)):
        values = raw
    else:
        return None

    privileges = set()
    for value in values:
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            privilege = value
        elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
            # Xbox privilege values are 32-bit enum IDs.  Bound both the text
            # length and parsed value so a malformed claim cannot grow an
            # arbitrarily large Python integer.
            if len(value) > 10:
                continue
            privilege = int(value, 10)
        else:
            continue
        if 0 <= privilege <= 0xffffffff:
            privileges.add(privilege)
    if not privileges:
        return None
    return " ".join(str(privilege) for privilege in sorted(privileges))


def _xbl_privilege_claim(claims):
    """Return ``(present, canonical_value)`` for an XBL ``prv`` claim.

    Presence is intentionally separate from the value: a legacy cache has no
    privilege information and needs WineGDK's compatibility fallback, whereas
    an explicit empty or malformed service claim means that no privileges were
    granted and must fail closed.
    """
    if not isinstance(claims, dict) or "prv" not in claims:
        return False, None
    return True, _normalize_xbl_privileges(claims.get("prv")) or ""


def _xbl_gamertag_claims(claims):
    """Return optional modern gamertag claims under launcher cache keys."""
    if not isinstance(claims, dict):
        return {}
    result = {}
    for claim, field in (
        ("mgt", "xbl_modern_gamertag"),
        ("mgs", "xbl_modern_gamertag_suffix"),
        ("umg", "xbl_unique_modern_gamertag"),
    ):
        value = claims.get(claim)
        if isinstance(value, str):
            result[field] = value
    return result


def _validated_achievements_fields(payload, now=None, min_ttl=60):
    """Return a complete, canonical optional Achievements credential block."""

    if not isinstance(payload, dict):
        return {}
    token = payload.get("achievements_token")
    uhs = payload.get("achievements_uhs")
    expiry = payload.get("achievements_expiry")
    if not isinstance(token, str) or not token.strip():
        return {}
    if (not isinstance(uhs, str)
            or not re.fullmatch(r"[0-9]+", uhs, re.ASCII)
            or len(uhs) > 20):
        return {}
    uhs_value = int(uhs, 10)
    if not 1 <= uhs_value <= 0xffffffffffffffff:
        return {}
    if not isinstance(expiry, str) or not expiry.strip():
        return {}
    try:
        stamp = _parse_xbox_expiry(expiry)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        current = time.time() if now is None else now
        if stamp.timestamp() <= current + min_ttl:
            return {}
    except (ValueError, OverflowError, OSError):
        return {}
    return {
        "achievements_token": token,
        "achievements_uhs": str(uhs_value),
        "achievements_expiry": expiry,
    }


def _sanitize_optional_achievements(payload, now=None, min_ttl=60):
    """Remove partial or stale Achievements credentials from a payload."""
    if not isinstance(payload, dict):
        return payload
    sanitized = {
        key: value for key, value in payload.items()
        if key not in _ACHIEVEMENTS_CACHE_FIELDS
    }
    sanitized.update(_validated_achievements_fields(
        payload, now=now, min_ttl=min_ttl))
    return sanitized


def _with_winegdk_expiry_epochs(payload):
    """Return a copy with WineGDK's decimal epoch expiry fields.

    The ISO ``NotAfter`` values remain the source of truth for launcher-side
    validation.  WineGDK cannot parse those timestamps directly, so its
    pre-auth loader consumes these derived string fields instead.
    """

    if not isinstance(payload, dict):
        return payload
    enriched = _sanitize_optional_achievements(payload)
    for iso_field, epoch_field in _WINEGDK_EXPIRY_EPOCH_FIELDS.items():
        raw = enriched.get(iso_field)
        try:
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError
            stamp = _parse_xbox_expiry(raw)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            enriched[epoch_field] = str(int(stamp.timestamp()))
        except (ValueError, OverflowError, OSError):
            # Never preserve an epoch that disagrees with a missing or invalid
            # ISO source value. Required ISO fields are still rejected by
            # _online_preauth_problems below.
            enriched.pop(epoch_field, None)
    return enriched


_BEDROCK_ONLY_PREAUTH_FIELDS = frozenset({"sisu_token", "realms_token"})


def _online_preauth_problems(payload, now=None, min_ttl=60,
                             require_bedrock_audiences=True):
    """Describe missing or expired fields in an online pre-auth payload."""

    if not isinstance(payload, dict):
        return ["invalid JSON object"]
    now = time.time() if now is None else now
    problems = []
    for field, expiry_field in _ONLINE_PREAUTH_REQUIREMENTS.items():
        if not require_bedrock_audiences and field in _BEDROCK_ONLY_PREAUTH_FIELDS:
            continue
        if not payload.get(field):
            problems.append(f"missing {field}")
            continue
        if not expiry_field:
            continue
        raw = payload.get(expiry_field)
        if not isinstance(raw, str) or not raw.strip():
            problems.append(f"missing {expiry_field}")
            continue
        try:
            stamp = _parse_xbox_expiry(raw)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            if stamp.timestamp() <= now + min_ttl:
                problems.append(f"expired {field}")
        except (ValueError, OverflowError):
            problems.append(f"invalid {expiry_field}")
    return problems


def _load_online_preauth(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError, TypeError):
        return {}


@contextmanager
def _account_cache_lock(cache):
    """Serialize account-token stores and logout purges."""

    cache.mkdir(parents=True, exist_ok=True)
    lock_path = cache / ".account-cache.lock"
    fd = os.open(filelock.lock_path(lock_path), os.O_CREAT | os.O_RDWR,
                 0o600)
    try:
        os.fchmod(fd, 0o600)
        filelock.flock(fd, fcntl.LOCK_EX, lock_path)
        yield
    finally:
        filelock.flock(fd, fcntl.LOCK_UN, lock_path)
        os.close(fd)


def _account_cache_epoch(cache):
    """Return the logout generation; legacy installs have no marker yet."""
    marker = cache / ".account-epoch"
    try:
        value = marker.read_text().strip()
    except FileNotFoundError:
        return "legacy"
    except OSError:
        return None
    if re.fullmatch(r"[0-9a-f]{32}", value):
        return value
    return None


def _cached_account_matches(payload, epoch):
    if (epoch is None or not isinstance(payload, dict)
            or (epoch != "legacy"
                and not re.fullmatch(r"[0-9a-f]{32}", epoch))):
        return False
    return payload.get("_account_epoch", "legacy") == epoch


def msa_save_for_account_epoch(token, expected_epoch):
    """Store a login response only if no logout rotated its generation.

    The same cache lock serializes this check with ``_purge_account_preauth``.
    If saving wins, the following logout deletes the token; if logout wins,
    the generation mismatch rejects the in-flight response.
    """

    if (expected_epoch != "legacy"
            and (not isinstance(expected_epoch, str)
                 or not re.fullmatch(r"[0-9a-f]{32}", expected_epoch))):
        return False
    cache = DATA / "winegdk-preauth"
    with _account_cache_lock(cache):
        if _account_cache_epoch(cache) != expected_epoch:
            return False
        msa_save(token)
    return True


def msa_session_snapshot():
    """Read the refresh token and account generation atomically.

    A token from before the Xbox Live session moved to Xodus (#386) is no
    account at all, as msa_signed_in() says: it was issued to the Android
    client ID that nothing here speaks to any more, and passing it on would
    turn "no account linked" into a failed Xbox Live sign-in at every PLAY.
    """

    cache = DATA / "winegdk-preauth"
    with _account_cache_lock(cache):
        token = msa_load()
        if token.get("refresh_token") != XODUS_XBL_TOKEN:
            token = {}
        return token, _account_cache_epoch(cache)


def account_epoch_is_current(expected_epoch):
    """Check a launch's account generation under the same logout lock."""

    cache = DATA / "winegdk-preauth"
    with _account_cache_lock(cache):
        return (_account_cache_epoch(cache) == expected_epoch
                and expected_epoch is not None)


def _purge_account_preauth(msa_token_path=None):
    """Invalidate and remove account-bound XSTS data, preserving device keys."""
    cache = DATA / "winegdk-preauth"
    cache.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(cache, 0o700)
    except OSError:
        pass
    with _account_cache_lock(cache):
        # Rotate first. If power is lost before unlink, any old device.json is
        # still rejected on the next run because its generation no longer
        # matches. device-key.pem and device-id.txt deliberately survive.
        fd, tmp = tempfile.mkstemp(prefix=".account-epoch-", suffix=".tmp",
                                   dir=cache)
        staged = tmp
        try:
            with os.fdopen(fd, "w") as stream:
                stream.write(os.urandom(16).hex() + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(staged, 0o600)
            os.replace(staged, cache / ".account-epoch")
            staged = None
        finally:
            if staged is not None:
                try:
                    os.unlink(staged)
                except OSError:
                    pass

        (cache / "device.json").unlink(missing_ok=True)
        # A hard power-off may leave a pre-rename file containing the same
        # account tokens. It is never loaded, but remove it on logout as well.
        for stale in cache.glob(".device-*.tmp"):
            stale.unlink(missing_ok=True)
        if msa_token_path is not None:
            Path(msa_token_path).unlink(missing_ok=True)
        try:
            dir_fd = os.open(cache, os.O_RDONLY
                             | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass


def _store_online_preauth(path, payload, expected_epoch=None):
    """Atomically persist a complete online payload; never store a partial."""
    payload = _with_winegdk_expiry_epochs(payload)
    if _online_preauth_problems(payload):
        return False
    with _account_cache_lock(path.parent):
        current_epoch = _account_cache_epoch(path.parent)
        if current_epoch is None:
            return False
        if (expected_epoch is not None
                and current_epoch != expected_epoch):
            return False
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".device-",
                                   suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps(payload, indent=2))
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    return True


def xbl_preauth(msa_access_token, expected_account_epoch=None,
                refresh_unreachable=False, device_rps=None, client_id=None,
                require_bedrock_audiences=True):
    """Run the whole Xbox Live auth chain (device + user + SISU tokens) from
    the host's OpenSSL stack and persist it as winegdk-preauth/device.json,
    where xgameruntime.dll short-circuits its own HTTP calls.

    Needed because Azure TCP-RSTs every *.auth.xboxlive.com / sisu call made
    through Wine's GnuTLS (fingerprinted as non-Schannel) — the same requests
    from the host succeed. Returns True only when a complete, unexpired online
    payload (including the multiplayer and Realms XSTS tokens) is available.
    A failed refresh never overwrites a previously valid payload with
    device-only data.

    ``refresh_unreachable`` tells the caller's Microsoft token refresh failed
    on transport rather than being rejected, so a missing access token is
    reported as an unreachable service instead of a refused sign-in.
    """
    _clear_xbl_preauth_diagnostic()
    cache = DATA / "winegdk-preauth"
    cache.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(cache, 0o700)
    except OSError:
        pass
    out_path = cache / "device.json"
    current_epoch = _account_cache_epoch(cache)
    account_epoch = (current_epoch if expected_account_epoch is None
                     else expected_account_epoch)
    if account_epoch is None:
        _record_xbl_preauth_diagnostic("account-cache", "account")
        warn("Xbox Live pre-auth: account-cache generation is invalid or "
             "unreadable; refusing cached credentials. Sign out and sign in "
             "again to rebuild it safely.")
        return False
    if current_epoch != account_epoch:
        _record_xbl_preauth_diagnostic("account-cache", "session")
        warn("xbl_preauth: the Microsoft account changed before Xbox "
             "pre-auth started; refusing stale credentials.")
        return False
    app_id = client_id or MSA_CLIENT_ID
    cached = _load_online_preauth(out_path)
    # A comfortable margin, not just the floor that keeps a cache usable at
    # all: a launch that reuses it should not sign off mid-session.
    cached_ready = (_cached_account_matches(cached, account_epoch)
                    and (client_id is None
                         or (cached or {}).get("app_id") == app_id)
                    and not _online_preauth_problems(
                        cached, min_ttl=_PREAUTH_REUSE_MARGIN,
                        require_bedrock_audiences=require_bedrock_audiences))

    def _keep_cache(log=info):
        """Store WineGDK's epoch fields onto ``cached`` if missing, then use it."""
        upgraded = _with_winegdk_expiry_epochs(cached)
        if upgraded != cached:
            if not _store_online_preauth(
                    out_path, upgraded, expected_epoch=account_epoch):
                warn("Xbox Live pre-auth: account changed while upgrading "
                     "the cached WineGDK credentials; refusing the old "
                     "online payload.")
                return False
            cached.clear()
            cached.update(upgraded)
            info("Xbox Live pre-auth: upgraded cached token expirations "
                 "for WineGDK.")
        log("Xbox Live pre-auth: keeping the complete unexpired cached "
            "online tokens.")
        _clear_xbl_preauth_diagnostic()
        return True

    # A fresh cache is worth more than a fresh network round trip: the GUI
    # already warms this chain in the background while the player is still
    # looking at the account row (see _warm_xbox_preauth), so PLAY redoing
    # eight sequential HTTP calls it just finished is pure latency.
    if cached_ready and _keep_cache(log=ok):
        return True

    def _fallback(message, stage=None, category=None, response=None):
        if response is not None:
            category, status, error_code = _xbl_response_error(response)
            _record_xbl_preauth_diagnostic(
                stage or "unknown", category, status, error_code)
        elif category is not None:
            _record_xbl_preauth_diagnostic(
                stage or "unknown", category)
        warn(message)
        current_epoch = _account_cache_epoch(cache)
        current_ready = (
            current_epoch == account_epoch
            and _cached_account_matches(cached, account_epoch)
            and not _online_preauth_problems(cached)
        )
        if current_ready:
            return _keep_cache()
        if cached_ready and current_epoch == account_epoch:
            warn("Xbox Live pre-auth: cached online tokens expired while the "
                 "refresh was in progress; refusing stale credentials.")
        _put_down_to_outage()
        return False

    if not msa_access_token:
        return _fallback("xbl_preauth: no fresh Microsoft access token; cannot "
                         "refresh the Xbox multiplayer chain.",
                         "microsoft-token",
                         "network" if refresh_unreachable else "signin")
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
    except ImportError:
        # Fetched here rather than only before PLAY: the sign-in and the
        # launcher's start check come through here too, and a .pyz whose
        # Python changed under it has none any more (#507).
        from .deps import ensure_login_deps
        if ensure_login_deps():
            return _fallback("xbl_preauth: the Python package cryptography "
                             "is missing and could not be installed; cannot "
                             "refresh online tokens.",
                             "local-dependency", "dependency")
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
    key_path = cache / "device-key.pem"
    # Xbox Live expects a stable device identity across launches.
    if key_path.exists() and (cache / "device-id.txt").exists():
        try:
            with open(key_path, "rb") as f:
                priv = serialization.load_pem_private_key(f.read(), password=None)
            device_id = (cache / "device-id.txt").read_text().strip()
        except Exception:
            priv = None; device_id = None
    else:
        priv = None; device_id = None
    if priv is None:
        priv = ec.generate_private_key(ec.SECP256R1())
        device_id = "{" + str(uuid.uuid4()) + "}"
        with open(key_path, "wb") as f:
            f.write(priv.private_bytes(serialization.Encoding.PEM,
                                       serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
        (cache / "device-id.txt").write_text(device_id)
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    pub_numbers = priv.public_key().public_numbers()
    x_b64 = base64.b64encode(pub_numbers.x.to_bytes(32, "big")).decode()
    y_b64 = base64.b64encode(pub_numbers.y.to_bytes(32, "big")).decode()
    proof_key = {"alg": "ES256", "crv": "P-256", "kty": "EC",
                 "use": "sig", "x": x_b64, "y": y_b64}
    def _sign_header(method, path, body_bytes):
        return _xbox_signature(priv, method, path, body_bytes)
    def _xbl_post(url, body_dict):
        body_bytes = json.dumps(body_dict, separators=(",", ":")).encode()
        path = urlparse(url).path
        return _xbl_send(lambda: urllib.request.Request(
            url, data=body_bytes, method="POST",
            headers={
                "User-Agent": "XAL Xbox Live Game (Windows; SDK; 1.0.0.0)",
                "Content-Type": "application/json",
                "x-xbl-contract-version": "1",
                "Signature": _sign_header("POST", path, body_bytes),
            }))

    if device_rps is None:
        device_rps = msa_load().get("device_rps")
    device_props = (
        {
            "AuthMethod": "RPS",
            "SiteName": "user.auth.xboxlive.com",
            "RpsTicket": "d=" + device_rps,
            "DeviceType": "Win32",
            "Version": "10.0.22631",
            "ProofKey": proof_key,
        }
        if isinstance(device_rps, str) and device_rps
        else {
            "AuthMethod": "ProofOfPossession",
            "Id": device_id,
            "DeviceType": "Win32",
            "Version": "10.0.22631",
            "ProofKey": proof_key,
        }
    )
    try:
        r = _xbl_post("https://device.auth.xboxlive.com/device/authenticate", {
            "RelyingParty": "http://auth.xboxlive.com",
            "TokenType": "JWT",
            "Properties": device_props,
        })
    except Exception as exc:
        return _fallback("xbl_preauth: device.auth POST failed "
                         + _network_error(exc, "device.auth.xboxlive.com")
                         + ".", "device-auth", "network")
    if r.status_code != 200:
        return _fallback(f"xbl_preauth: device.auth HTTP {r.status_code}"
                         + _xerr_suffix(_xbl_response_error(r)[2]),
                         "device-auth", response=r)
    try:
        j = r.json()
        device_token = j["Token"]
        if not isinstance(device_token, str) or not device_token:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return _fallback("xbl_preauth: device.auth returned an invalid "
                         "response.", "device-auth", "service")

    user_token = None
    user_token_expiry = None
    if msa_access_token:
        try:
            ru = _xbl_post("https://user.auth.xboxlive.com/user/authenticate", {
                "RelyingParty": "http://auth.xboxlive.com",
                "TokenType": "JWT",
                "Properties": {
                    "AuthMethod": "RPS",
                    "SiteName": "user.auth.xboxlive.com",
                    "RpsTicket": "t=" + msa_access_token,
                },
            })
        except Exception as exc:
            _record_xbl_preauth_diagnostic("user-auth", "network")
            warn("xbl_preauth: user.auth POST failed "
                 + _network_error(exc, "user.auth.xboxlive.com") + ".")
        else:
            if ru.status_code != 200:
                category, status, error_code = _xbl_response_error(ru)
                _record_xbl_preauth_diagnostic(
                    "user-auth", category, status, error_code)
                warn(f"xbl_preauth: user.auth HTTP {ru.status_code}"
                     + _xerr_suffix(error_code))
            else:
                try:
                    uj = ru.json()
                    user_token = uj["Token"]
                    user_token_expiry = uj.get("NotAfter", "")
                    if not isinstance(user_token, str) or not user_token:
                        raise ValueError
                except (KeyError, TypeError, ValueError):
                    user_token = None
                    user_token_expiry = None
                    _record_xbl_preauth_diagnostic(
                        "user-auth", "service")
                    warn("xbl_preauth: user.auth returned an invalid "
                         "response.")

    def _held():
        return getattr(_DEFERRED, "events", None)

    def _note(*args):
        held = _held()
        if held is None:
            _record_xbl_preauth_diagnostic(*args)
        else:
            held.append(("note", args))

    def _say(*args):
        held = _held()
        if held is None:
            warn(*args)
        else:
            held.append(("warn", args))

    def _xsts_user(rp, stage, device_bound=False, record=True,
                   title_bound=None):
        if not user_token:
            return None
        properties = {"SandboxId": "RETAIL", "UserTokens": [user_token]}
        if device_bound:
            # Bind the token to the same device identity SISU would have used,
            # so the audience sees what a real GDK title presents.
            properties["DeviceToken"] = device_token
            properties["ProofKey"] = proof_key
            if isinstance(title_bound, str) and title_bound:
                properties["TitleToken"] = title_bound
        try:
            r = _xbl_post("https://xsts.auth.xboxlive.com/xsts/authorize", {
                "RelyingParty": rp,
                "TokenType": "JWT",
                "Properties": properties,
            })
        except Exception as exc:
            if record:
                _note(stage, "network")
            _say(f"xbl_preauth: {stage} failed "
                 + _network_error(exc, "xsts.auth.xboxlive.com") + ".")
            return None
        if r.status_code != 200:
            category, status, error_code = _xbl_response_error(r)
            if record:
                _note(
                    stage, category, status, error_code)
            _say(f"xbl_preauth: {stage} HTTP {r.status_code}"
                 + _xerr_suffix(error_code))
            return None
        try:
            payload = r.json()
            if not isinstance(payload, dict):
                raise ValueError
            return payload
        except (TypeError, ValueError):
            if record:
                _note(stage, "service")
            _say(f"xbl_preauth: {stage} returned an invalid response.")
            return None

    def _sisu(rp, stage, record=True):
        if not msa_access_token: return None
        try:
            r = _xbl_post("https://sisu.xboxlive.com/authorize", {
                "AccessToken": "t=" + msa_access_token,
                "AppId": app_id,
                "deviceToken": device_token,
                "Sandbox": "RETAIL",
                "UseModernGamertag": True,
                "SiteName": "user.auth.xboxlive.com",
                "RelyingParty": rp,
                "OfferTermsAcceptance": True,
                "AcceptOffers": True,
                "ProofKey": proof_key,
            })
        except Exception as exc:
            if record:
                _note(stage, "network")
            _say(f"xbl_preauth: {stage} failed "
                 + _network_error(exc, "sisu.xboxlive.com") + ".")
            return None
        if r.status_code != 200:
            category, status, error_code = _xbl_response_error(r)
            if record:
                _note(
                    stage, category, status, error_code)
            _say(f"xbl_preauth: {stage} HTTP {r.status_code}"
                 + _xerr_suffix(error_code))
            return None
        try:
            payload = r.json()
            if not isinstance(payload, dict):
                raise ValueError
            return payload
        except (TypeError, ValueError):
            if record:
                _note(stage, "service")
            _say(f"xbl_preauth: {stage} returned an invalid response.")
            return None

    # device.auth and user.auth are behind us; what is left is six tokens that
    # need nothing from one another, each a round trip to Xbox Live on a
    # connection of its own. One after the other they were most of the wait
    # between PLAY and the game on a launch with no cached chain; together
    # they take as long as the slowest. What each one warns about and records
    # is held back and replayed in the order below, so the log and the
    # diagnostic read exactly as they did when the calls ran in a row.
    # BOL_PREAUTH_SERIAL=1 goes back to one request at a time.
    def _attempt(call, *args, **kwargs):
        _DEFERRED.events = events = []
        try:
            return call(*args, **kwargs), events
        finally:
            _DEFERRED.events = None

    def _replay(events, record=True):
        for kind, args in events:
            if kind == "warn":
                warn(*args)
            elif record:
                _record_xbl_preauth_diagnostic(*args)

    audiences = (
        ("profile", "http://xboxlive.com"),
        ("playfab", "https://b980a380.minecraft.playfabapi.com/"),
        ("multiplayer", "https://multiplayer.minecraft.net/"),
        ("realms", "https://pocket.realms.minecraft.net/"),
        ("licensing", "http://licensing.xboxlive.com"),
    )
    serial = os.environ.get("BOL_PREAUTH_SERIAL", "").strip() == "1"
    pool = concurrent.futures.ThreadPoolExecutor(
        max_workers=1 if serial else len(audiences) + 1,
        thread_name_prefix="xbl-preauth")
    try:
        achievements_call = pool.submit(
            _attempt, _xsts_user, "http://xboxlive.com", "xsts-achievements")
        sisu_calls = {name: pool.submit(_attempt, _sisu, rp, "sisu-" + name)
                      for name, rp in audiences}
        achievements_auth, events = achievements_call.result()
        _replay(events)
        achievements_auth = achievements_auth or {}
        # The achievements call asked XSTS for a token with this user token,
        # so its outcome says whether the fallback below is worth any request
        # at all: offline or a rejected user token means it is not.
        xsts_usable = bool(achievements_auth.get("Token"))
        minted_via = {}
        authorized = {}
        refused = []
        title_token = None
        title_token_expiry = ""
        for name, _rp in audiences:
            # SISU is the path a real GDK title takes and the only one
            # returning the modern-gamertag claims, so it stays first. It can
            # also refuse a request that Xbox Live is otherwise perfectly
            # happy to serve: #149 had every SISU call answered with HTTP 403
            # while XSTS kept issuing tokens for the very same audiences and
            # the very same account. Falling back to XSTS completes the chain
            # instead of failing the whole sign-in.
            sisu, events = sisu_calls[name].result()
            _replay(events, record=not xsts_usable)
            if isinstance(sisu, dict):
                tt = sisu.get("TitleToken")
                if not title_token and isinstance(tt, dict) and tt.get("Token"):
                    title_token = tt.get("Token")
                    title_token_expiry = tt.get("NotAfter", "")
                ut = sisu.get("UserToken")
                if not user_token and isinstance(ut, dict) and ut.get("Token"):
                    user_token = ut.get("Token")
                    user_token_expiry = ut.get("NotAfter", "")
            claims = (sisu or {}).get("AuthorizationToken")
            if isinstance(claims, dict) and claims.get("Token"):
                minted_via[name] = "SISU"
                authorized[name] = claims
            else:
                authorized[name] = {}
                if xsts_usable:
                    refused.append(name)

        def _xsts_fallback(rp, name):
            tried = []
            # If another SISU call returned a TitleToken, include it first so
            # a fallback xbl_token still carries Minecraft's title claim for
            # Rich Presence and joinable multiplayer.
            attempts = []
            if isinstance(title_token, str) and title_token:
                attempts.append((True, title_token))
            attempts.extend(((True, None), (False, None)))
            for idx, (device_bound, bound_title) in enumerate(attempts):
                is_last = idx == len(attempts) - 1
                claims, events = _attempt(
                    _xsts_user, rp, "xsts-" + name,
                    device_bound=device_bound, record=is_last,
                    title_bound=bound_title)
                tried.extend(events)
                if isinstance(claims, dict) and claims.get("Token"):
                    return claims, tried
            return {}, tried

        fallbacks = {name: pool.submit(_xsts_fallback, dict(audiences)[name],
                                       name)
                     for name in refused}
        for name in refused:
            claims, events = fallbacks[name].result()
            _replay(events)
            if claims:
                minted_via[name] = "XSTS"
                authorized[name] = claims
    finally:
        pool.shutdown(wait=True)

    achievements_uhs = None
    try:
        achievements_uhs = (
            achievements_auth["DisplayClaims"]["xui"][0].get("uhs"))
    except (KeyError, IndexError, TypeError):
        pass
    achievements_fields = _validated_achievements_fields({
        "achievements_token": achievements_auth.get("Token"),
        "achievements_uhs": achievements_uhs,
        "achievements_expiry": achievements_auth.get("NotAfter", ""),
    })

    def _authorize(_rp, name):
        return authorized[name]

    xbl_auth = _authorize("http://xboxlive.com", "profile")
    xbl_token = xbl_auth.get("Token")
    xbl_expiry = xbl_auth.get("NotAfter", "") if xbl_auth else ""
    xbl_claims = {}
    try:
        xbl_claims = xbl_auth["DisplayClaims"]["xui"][0]
    except (KeyError, IndexError, TypeError):
        pass
    xbl_privileges_present, xbl_privileges = _xbl_privilege_claim(xbl_claims)

    pf_auth = _authorize(
        "https://b980a380.minecraft.playfabapi.com/", "playfab")
    sisu_rp = "https://b980a380.minecraft.playfabapi.com/" if pf_auth.get("Token") else None
    sisu_token = pf_auth.get("Token")
    sisu_expiry = pf_auth.get("NotAfter", "")
    sisu_uhs = None
    try:
        sisu_uhs = pf_auth["DisplayClaims"]["xui"][0].get("uhs")
    except (KeyError, IndexError, TypeError):
        pass

    # Joining requires this audience even when server pings already work.
    mp_auth = _authorize(
        "https://multiplayer.minecraft.net/", "multiplayer")
    mp_rp = "https://multiplayer.minecraft.net/" if mp_auth.get("Token") else None
    mp_token = mp_auth.get("Token")
    mp_expiry = mp_auth.get("NotAfter", "")
    mp_uhs = None
    try:
        mp_uhs = mp_auth["DisplayClaims"]["xui"][0].get("uhs")
    except (KeyError, IndexError, TypeError):
        pass

    # Realms still validates the canonical legacy Bedrock audience.
    realms_relying_party = "https://pocket.realms.minecraft.net/"
    realms_auth = _authorize(realms_relying_party, "realms")
    realms_rp = realms_relying_party if realms_auth.get("Token") else None
    realms_token = realms_auth.get("Token")
    realms_expiry = realms_auth.get("NotAfter", "")
    realms_uhs = None
    try:
        realms_uhs = realms_auth["DisplayClaims"]["xui"][0].get("uhs")
    except (KeyError, IndexError, TypeError):
        pass

    # Marketplace catalog and entitlement endpoints require this audience.
    lic_auth = _authorize("http://licensing.xboxlive.com", "licensing")
    lic_rp = "http://licensing.xboxlive.com" if lic_auth.get("Token") else None
    lic_token = lic_auth.get("Token")
    lic_expiry = lic_auth.get("NotAfter", "")
    lic_uhs = None
    try:
        lic_uhs = lic_auth["DisplayClaims"]["xui"][0].get("uhs")
    except (KeyError, IndexError, TypeError):
        pass

    # Export the EC P-256 key as BCRYPT_ECCPRIVATE_BLOB so xgameruntime.dll
    # can BCryptImportKeyPair() it byte-for-byte. Layout (104 bytes):
    #   dwMagic (LE u32 = BCRYPT_ECDSA_PRIVATE_P256_MAGIC 0x32534345)
    #   cbKey   (LE u32 = 32)
    #   X       (32 big-endian)
    #   Y       (32 big-endian)
    #   d       (32 big-endian, the private scalar)
    priv_d = priv.private_numbers().private_value
    ecc_blob = (
        (0x32534345).to_bytes(4, "little") + (32).to_bytes(4, "little")
        + pub_numbers.x.to_bytes(32, "big")
        + pub_numbers.y.to_bytes(32, "big")
        + priv_d.to_bytes(32, "big")
    )
    out = {
        # Logout rotates this non-secret generation before deleting the file.
        # It prevents an in-flight request or a crash-left cache from crossing
        # into the next Microsoft account.
        "_account_epoch": account_epoch,
        "app_id": app_id,
        "device_id": device_id,
        "ecc_private_blob_b64": base64.b64encode(ecc_blob).decode(),
        "device_token": device_token,
        "device_token_expiry": j.get("NotAfter", ""),
        "title_token": title_token,
        "title_token_expiry": title_token_expiry,
        "user_token": user_token,
        "user_token_expiry": user_token_expiry,
        "xbl_token": xbl_token,
        "xbl_token_expiry": xbl_expiry,
        "xbl_xuid": xbl_claims.get("xid"),
        "xbl_gamertag": xbl_claims.get("gtg"),
        "xbl_age_group": xbl_claims.get("agg"),
        "xbl_uhs": xbl_claims.get("uhs"),
        "sisu_rp": sisu_rp,
        "sisu_token": sisu_token,
        "sisu_uhs": sisu_uhs,
        "sisu_expiry": sisu_expiry,
        "mp_rp": mp_rp,
        "mp_token": mp_token,
        "mp_uhs": mp_uhs,
        "mp_expiry": mp_expiry,
        "realms_rp": realms_rp,
        "realms_token": realms_token,
        "realms_uhs": realms_uhs,
        "realms_expiry": realms_expiry,
        "lic_rp": lic_rp,
        "lic_token": lic_token,
        "lic_uhs": lic_uhs,
        "lic_expiry": lic_expiry,
        "obtained": int(time.time()),
    }
    out.update(achievements_fields)
    # Modern gamertag components are optional SISU claims.  Keep them
    # separate because GDK callers provide component-specific buffer sizes;
    # returning the classic tag for ModernSuffix can fail XblContext setup.
    out.update(_xbl_gamertag_claims(xbl_claims))
    # Optional for backwards compatibility: old, otherwise complete caches do
    # not carry this claim and remain valid.  New caches expose it to WineGDK
    # without storing or logging the full DisplayClaims object.
    if xbl_privileges_present:
        out["xbl_privileges"] = xbl_privileges
    problems = _online_preauth_problems(
        out, require_bedrock_audiences=require_bedrock_audiences)
    if problems:
        return _fallback("xbl_preauth: incomplete online chain ("
                         + ", ".join(problems) + "); refusing to replace "
                         "device.json with a partial payload.",
                         "online-chain", "incomplete")
    if not _store_online_preauth(out_path, out,
                                 expected_epoch=account_epoch):
        return _fallback("xbl_preauth: account changed while refreshing; "
                         "refusing to store or reuse the old online payload.",
                         "account-cache", "session")
    recovered = sorted(name for name, path in minted_via.items()
                       if path == "XSTS")
    if recovered:
        # Otherwise the log reads as five failures followed by a success.
        info("Xbox Live pre-auth: SISU refused " + ", ".join(recovered)
             + "; minted the same audiences through XSTS instead.")
    bits = ["device"]
    if user_token: bits.append("user")
    if xbl_token: bits.append("XBL")
    if achievements_fields: bits.append("XSTS-achievements")
    if sisu_token: bits.append(minted_via.get("playfab", "SISU") + "-pf")
    if mp_token: bits.append(minted_via.get("multiplayer", "SISU") + "-mp")
    if realms_token: bits.append(minted_via.get("realms", "SISU") + "-realms")
    if lic_token: bits.append(minted_via.get("licensing", "SISU") + "-lic")
    ok(f"Xbox Live pre-auth: {', '.join(bits)}")
    _clear_xbl_preauth_diagnostic()
    return True


def wine_reg_set_refresh_token(token):
    """Seed the MSA refresh token where WineGDK's XUser reads it
    (HKLM\\Software\\Wine\\WineGDK 'RefreshToken').  The prefix is offline at
    this point, so write ``system.reg`` atomically instead of starting a whole
    UMU/Wine/Explorer session merely to run ``reg.exe``.  Apart from being much
    faster, this avoids a second graphics-driver initialisation before the
    actual game."""
    if not isinstance(token, str) or not token or "\x00" in token:
        warn("Could not write WineGDK RefreshToken: invalid token value.")
        return False
    try:
        update_prefix_registry(
            active_prefix(),
            machine=[reg_sz(WINEGDK_REG, "RefreshToken", token)],
        )
    except Exception as e:
        # Never include the token in an exception/log message.
        warn(f"Could not write WineGDK RefreshToken offline: {type(e).__name__}")
        return False
    ok("In-game login token written to the offline Wine prefix")
    return True


def wine_reg_remove_refresh_token():
    """Remove WineGDK's durable MSA refresh token from an offline prefix.

    A prefix that has never been booted cannot contain the registry copy and is
    therefore already clean. Other failures propagate so ``msa_logout`` can
    fail closed before deleting the canonical account cache.
    """
    prefix = active_prefix()
    system_reg = prefix / "system.reg"
    try:
        system_reg.lstat()
    except FileNotFoundError:
        return True
    update_prefix_registry(
        prefix,
        machine=[reg_delete(WINEGDK_REG, "RefreshToken")],
    )
    return True


# Unreal Engine games read the Visual C++ 2015-2022 runtime's registration
# before they start and, when it is older than the one they were built
# with, offer to run their own redist installer instead, which fails under
# Wine with "Invalid handle": Minecraft Dungeons II never got past it
# (#454). The engine's wine.inf registers 14.42.34433 by itself. Its
# msvcp140, msvcp140_2 and vcruntime140_1 are Wine's builtins, not
# Microsoft's, and their version resources say 14.50.35719, so that is the
# version written here, in both registry views, as the redist's installer
# would write it.
_VC_RUNTIME = (14, 50, 35719, 0)


def _vc_runtime_registration():
    major, minor, build, rbuild = _VC_RUNTIME
    version = f"v{major}.{minor}.{build}.{rbuild:02d}"
    changes = []
    for key in (r"Software\Microsoft\VisualStudio\14.0\VC\Runtimes\x64",
                r"Software\Wow6432Node\Microsoft\VisualStudio\14.0\VC"
                r"\Runtimes\x64",
                r"Software\Wow6432Node\Microsoft\VisualStudio\14.0\VC"
                r"\Runtimes\x86"):
        changes += [
            reg_dword(key, "Installed", 1),
            reg_dword(key, "Major", major),
            reg_dword(key, "Minor", minor),
            reg_dword(key, "Bld", build),
            reg_dword(key, "Rbld", rbuild),
            reg_sz(key, "Version", version),
        ]
    return changes


def wine_apply_winegdk_prereqs():
    """Registry prereqs: ConsoleMode=8 (console enum → the XSAPI code path;
    1 = Win32 PC would block the Servers tab as a 'dev build'), TLS 1.2
    forced, and the WindowsAppRuntime UI-mute env vars in HKCU\\Environment
    (pressure-vessel filters MICROSOFT_* out of the host env)."""
    machine = [
        reg_dword(r"Software\Microsoft\Windows NT\CurrentVersion\OEM",
                  "ConsoleMode", 8),
        # Upgraded prefixes may retain Wine's empty WinRT registration.
        reg_sz(
            r"Software\Microsoft\WindowsRuntime\ActivatableClassId"
            r"\Microsoft.Windows.Storage.Pickers.FileOpenPicker",
            "DllPath", r"C:\windows\system32\windows.storage.dll"),
        # Minecraft's first GDK builds, 1.21.120 among them, import a skin or
        # a world through the UWP picker, and closed without it (#556).
        # Engines built without windows.storage patch 0037 refuse the class
        # as if it were not registered.
        reg_sz(
            r"Software\Microsoft\WindowsRuntime\ActivatableClassId"
            r"\Windows.Storage.Pickers.FileOpenPicker",
            "DllPath", r"C:\windows\system32\windows.storage.dll"),
        # Every export -- a structure, a world, the album -- asks for this
        # one (#167). Wine registers a class only when its prefix is
        # updated, and the engine's reproducible wine.inf never looks newer,
        # so an existing prefix would not learn about it otherwise.
        reg_sz(
            r"Software\Microsoft\WindowsRuntime\ActivatableClassId"
            r"\Windows.Storage.Pickers.FileSavePicker",
            "DllPath", r"C:\windows\system32\windows.storage.dll"),
        # Minecraft 1.26.65 moved its exports to the Windows App SDK save
        # picker (#410); the UWP one above stays for older builds.
        reg_sz(
            r"Software\Microsoft\WindowsRuntime\ActivatableClassId"
            r"\Microsoft.Windows.Storage.Pickers.FileSavePicker",
            "DllPath", r"C:\windows\system32\windows.storage.dll"),
        # A build that asks for a newer Gaming Services than the engine's
        # 6247 is refused at GDKC_InitAPI, and the game quits with exit 0
        # before its window opens: Preview 1.26.70 asks for 7849 (#274).
        # Without this value the engine's check reads an uninitialised
        # variable, so the same build started or not from one launch to the
        # next, and always started with Wine tracing on.
        reg_dword(r"Software\Microsoft\GamingServices",
                  "IgnoreVersionMismatch", 1),
    ]
    machine.extend(_vc_runtime_registration())
    # A crash writes a minidump the launcher reads once the game has
    # closed (bol.crashdump): Wine's default debugger prints where it
    # stopped into a console no log keeps (#444, #449, #462).
    machine.extend(crashdump.debugger_registry())
    # Azure rejects Wine GnuTLS' TLS 1.3 handshake (7-byte fatal Alert →
    # 0x80090304); forcing TLS 1.2 via DefaultSecureProtocols lets the
    # SISU/XSTS and PlayFab POSTs through.
    machine.extend([
        reg_dword(
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings\WinHttp",
            "DefaultSecureProtocols", 2560),
        reg_dword(
            r"Software\Microsoft\SchannelTLS\Protocols\TLS 1.3\Client",
            "DisabledByDefault", 1),
    ])
    user = []
    for name, val in (
        ("MICROSOFT_WINDOWSAPPRUNTIME_BOOTSTRAP_INITIALIZE_SHOWUI", "0"),
        ("MICROSOFT_WINDOWSAPPRUNTIME_BOOTSTRAP_INITIALIZE_FAILFAST", "0"),
        ("MICROSOFT_WINDOWSAPPRUNTIME_DEPLOYMENT_INITIALIZE_ONERRORSHOWUI",
         "0"),
    ):
        user.append(reg_sz("Environment", name, val))
    # Wine's virtual desktop makes ClipCursor reliable in windowed mode.
    # This remains opt-in because it changes windowing for the whole prefix.
    from . import virtual_desktop
    from .util import _screen_wh
    prefix = active_prefix()
    confine = virtual_desktop.requested()
    ours = read_user_string(prefix, _EXPLORER_KEY, _DESKTOP_MARK) is not None
    hand_set = (not ours and read_user_string(
        prefix, _EXPLORER_KEY, "Desktop") is not None)
    # Launchers before 3.0.0 kept their mark in settings.json only; it moves
    # to the registry once this launch has written the registry.
    settings = load_settings()
    legacy = "_confine_applied" in settings
    if settings.get("_confine_applied"):
        ours, hand_set = True, False
    wh = None
    if confine and not hand_set:
        # Re-ensure every launch (not just on the enable edge) so the keys
        # survive a prefix reset, which recreates the prefix and would wipe
        # them.
        wh = _screen_wh() or ("1920", "1080")
        user.extend([
            reg_sz(_EXPLORER_KEY, "Desktop", "Default"),
            reg_sz(_DESKTOPS_KEY, "Default", f"{wh[0]}x{wh[1]}"),
            reg_sz(_EXPLORER_KEY, _DESKTOP_MARK, _DESKTOP_MARK_VALUE),
        ])
    elif not confine and ours:
        user.extend([
            reg_delete(_EXPLORER_KEY, "Desktop"),
            reg_delete(_DESKTOPS_KEY, "Default"),
            reg_delete(_EXPLORER_KEY, _DESKTOP_MARK),
        ])

    try:
        update_prefix_registry(prefix, machine=machine, user=user)
    except Exception as e:
        die("Could not configure the offline WineGDK registry safely "
            f"({type(e).__name__}). Repair the managed Wine prefix and try "
            "again.")

    if legacy:
        s2 = load_settings()
        s2.pop("_confine_applied", None)
        save_settings(s2)
    if wh is not None:
        ok(f"Cursor confinement ON (virtual desktop {wh[0]}x{wh[1]}).")
    elif confine:
        ok("Cursor confinement ON (the Wine virtual desktop already set up "
           "in the prefix).")
    elif ours:
        ok("Cursor confinement OFF (virtual desktop removed).")
    ok("WineGDK prereqs applied offline (ConsoleMode=8, TLS 1.2 forced, "
       "UI muted)")
