"""bol.gameevents — hand the game's Xbox Live events to Xbox Live (#152).

Minecraft's achievements are event based: the client never unlocks one, it
reports gameplay -- ``BlockBroken``, ``ItemCrafted``, ``AwardAchievement``
-- and Xbox Live grades the achievements from those reports. A GDK title
reports through ``XGameEventWrite``; on Windows, Gaming Services takes the
events from there to the Xbox Live event collector. Under Wine nothing did,
so in years of play nothing ever unlocked.

The engine now records every ``XGameEventWrite`` as one JSON line in the
file named by ``BOL_GAME_EVENT_LOG`` (the WineGDK ``XGameEvent`` patch), and
this module is the other half: it reads that file while the game runs and
uploads each event the way Xbox Live's own SDK does outside Gaming Services
-- the CLL ("Common Logging Library") Common Schema 2.1 stream that XSAPI's
``EventsService`` posts to ``vortex.data.microsoft.com/collect/v1``:

* event name ``Microsoft.XboxLive.T<titleId>.<event>``, instrumentation key
  ``P-XBL-T<titleId>``, part B ``Microsoft.XboxLive.InGame`` with the
  service configuration id, the play session, the user and the title's own
  property bags, untouched;
* the account proven by Xbox Live tickets, never by a password: an
  uploader token in ``X-AuthXToken`` and the player's ticket in
  ``X-Tickets``, referenced from each event, for the audiences Xbox Live's
  public title-endpoint map assigns to the collector
  (``http://vortex.microsoft.com``) and to in-game events
  (``http://events.xboxlive.com``).

Nothing here invents an event: what is uploaded is exactly what the game
wrote, for the account that is playing, which is what the same game does on
Windows. Nothing here may raise into a launch or hold one up either; the
upload runs on a thread of its own.

Events Xbox Live did not take -- no network, no ticket, a launcher killed
with the game -- wait for the next session, as Windows keeps them: a file
beside the engine's says how far it was sent. A session still sending when
the next one starts keeps its file, and the next one writes another.

The collector takes an event without a word on what became of it, so the
account's own list of achievements is read again after a report of one. What
is new in it is told to the player: on Windows the Xbox Game Bar does that,
and here nothing did.
"""
# SPDX-License-Identifier: MIT

import atexit
import calendar
import itertools
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import LOGS
from .i18n import get_language, tr
from .log import desktop_notify, info, ok
from .presence import Credentials, _request, load_credentials, preauth_path

COLLECTOR_URL = "https://vortex.data.microsoft.com/collect/v1"
# Title-endpoint map (title.mgt.xboxlive.com/titles/default/endpoints):
# *.data.microsoft.com -> http://vortex.microsoft.com and
# vortex-events.xboxlive.com -> http://events.xboxlive.com. XSAPI asks for the
# first as the uploader's ticket and the second as the player's.
UPLOADER_RELYING_PARTY = "http://vortex.microsoft.com"
PLAYER_RELYING_PARTY = "http://events.xboxlive.com"
LOG_NAME = "game-events.jsonl"
# What other accounts than the one that plays now have left to send.
OTHERS_NAME = "game-events-others.jsonl"
# Gameplay events come in bursts (a block broken, an item picked up); one
# request every few seconds is what the SDK's own uploader does too.
FLUSH_SECONDS = 5.0
MAX_BATCH = 50
# A session that cannot reach Xbox Live keeps this many events for when it
# can again, then lets the oldest go rather than grow without bound.
MAX_PENDING = 2000
RETRY_SECONDS = 15.0
TIMEOUT_SECONDS = 20
STOP_TIMEOUT_SECONDS = 5.0
# How long an event waits for a session that can send it.
KEEP_SECONDS = 7 * 86400
# Batches Xbox Live may refuse in a row before the rest waits: one event it
# cannot read is found by halving a batch of fifty six times.
MAX_REFUSED = 8
ACHIEVEMENTS_URL = ("https://achievements.xboxlive.com/users/xuid(%s)"
                    "/achievements?titleId=%d&maxItems=1000")
# When to read the achievements again after a report of one: Xbox Live
# graded one a second after its event, others within the minute.
LOOK_AFTER_SECONDS = (5.0, 30.0, 90.0)
LAST_LOOK_SECONDS = 3.0
# A ticket this close to its expiry is renewed before it is used.
TICKET_MARGIN_SECONDS = 300
_EVENT_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*\Z")
_TITLE_ID = re.compile(r"<TitleId>\s*(?:0x)?([0-9A-Fa-f]{1,8})\s*</TitleId>")


def enabled(settings=None, environ=None):
    """Whether this session's events go to Xbox Live.

    On by default -- on Windows every Minecraft session sends them, and they
    are what achievements are made of. ``xbl_game_events`` in the settings
    turns it off for good; BOL_XBL_EVENTS overrides both for one run.
    """
    environ = os.environ if environ is None else environ
    forced = (environ.get("BOL_XBL_EVENTS") or "").strip().lower()
    if forced in {"0", "false", "no", "off"}:
        return False
    if forced in {"1", "true", "yes", "on"}:
        return True
    return bool((settings or {}).get("xbl_game_events", True))


def log_path(number=1):
    """Where the engine writes this session's events; from 2 on, while an
    earlier session is still sending those of the first file."""
    if number == 1:
        return LOGS / LOG_NAME
    return LOGS / ("game-events-%d.jsonl" % number)


def wine_path(path):
    """``path`` as the game sees it: through Wine's Z: drive."""
    return "Z:" + str(Path(path)).replace("/", "\\")


def title_id(game_dir):
    """The title id ``MicrosoftGame.Config`` declares, or None."""
    for name in ("MicrosoftGame.Config", "MicrosoftGame.config"):
        try:
            text = (Path(game_dir) / name).read_bytes()
        except OSError:
            continue
        if text[:2] in (b"\xff\xfe", b"\xfe\xff"):
            text = text.decode("utf-16", "replace")
        else:
            text = text.decode("utf-8", "replace")
        match = _TITLE_ID.search(text)
        if match:
            value = int(match.group(1), 16)
            return value or None
    return None


def _state_path(path):
    """The file that says how far ``path`` was sent, and for whom."""
    return Path(path).with_name(Path(path).name + ".sent")


def _write_private(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.chmod(path, 0o600)


def _store_state(path, title, xuid, sent):
    try:
        state = _state_path(path)
        fresh = state.with_name(state.name + ".tmp")
        _write_private(fresh, json.dumps(
            {"title": title, "xuid": xuid, "sent": sent}).encode())
        os.replace(fresh, state)
    except OSError:
        pass


def _account_xuid():
    credentials = load_credentials()
    return credentials.xuid if credentials else None


def _written_at(record):
    try:
        return calendar.timegm(time.strptime(record["time"][:19],
                                             "%Y-%m-%dT%H:%M:%S"))
    except (KeyError, TypeError, ValueError):
        return 0


def _unsent(path, xuid):
    """The events in ``path`` Xbox Live never took, one a line: those of the
    account that plays now, and those of others.

    A ticket vouches for no one else, so the second wait for their own
    account. A file without its state is from a launcher that kept none, and
    what it holds may have been sent.
    """
    mine, others = [], []
    try:
        state = json.loads(_state_path(path).read_text())
        with open(path, "rb") as handle:
            handle.seek(int(state["sent"]))
            lines = handle.read().split(b"\n")[:-1]
    except (OSError, ValueError, TypeError, KeyError):
        return mine, others
    for line in lines[-MAX_PENDING:]:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        if str(record.get("xuid") or "0") == "0":
            record["xuid"] = state.get("xuid")
        record.setdefault("title", state.get("title"))
        if (not record["xuid"]
                or time.time() - _written_at(record) >= KEEP_SECONDS):
            continue
        kept = mine if record["xuid"] == xuid else others
        kept.append(json.dumps(record).encode() + b"\n")
    return mine, others


def prepare(env, settings, game_dir, online, environ=None):
    """Point the engine at this session's event file, which starts with what
    earlier sessions could not send.

    Returns the title id the session's events will be filed under, or None
    when nothing is to be forwarded (no account, switched off, unknown
    title) -- in which case the engine records nothing either.
    """
    if not online or not enabled(settings, environ):
        return None
    title = title_id(game_dir)
    if title is None:
        return None
    xuid = _account_xuid()
    # The session that just ended may still be sending its last events. Those
    # are its own until it is done, or they would count twice; what it could
    # not send then waits in its file for the session after this one.
    deadline = time.monotonic() + STOP_TIMEOUT_SECONDS
    for last in _LAST:
        last.settled.wait(max(0, deadline - time.monotonic()))
    sending = {last.path for last in _LAST if not last.settled.is_set()}
    path = next(candidate for candidate in map(log_path, itertools.count(1))
                if candidate not in sending)
    waiting = path.with_name(OTHERS_NAME)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        ended = [entry for entry in path.parent.glob("game-events*.jsonl")
                 if entry not in sending]
        mine, others = [], []
        for entry in sorted(ended):
            for kept, found in zip((mine, others), _unsent(entry, xuid)):
                kept.extend(found)
        if others:
            _write_private(waiting, b"".join(others[-MAX_PENDING:]))
            _store_state(waiting, None, None, 0)
        _write_private(path, b"".join(mine))
        _store_state(path, title, xuid, 0)
        for entry in ended:
            if entry != path and not (others and entry == waiting):
                entry.unlink(missing_ok=True)
                _state_path(entry).unlink(missing_ok=True)
    except OSError:
        return None
    _PREPARED[0] = path
    env["BOL_GAME_EVENT_LOG"] = wine_path(path)
    return title


def envelope(record, title, sequence, epoch, ticket_id):
    """The CLL Common Schema 2.1 line for one recorded event, or None.

    ``record`` is one line the engine wrote: time, xuid, scid, session, event
    and the title's two property bags. One kept from an earlier session also
    names the title that wrote it.
    """
    if not isinstance(record, dict):
        return None
    if isinstance(record.get("title"), int):
        title = record["title"]
    name = record.get("event")
    scid = record.get("scid")
    xuid = str(record.get("xuid") or "")
    if not (isinstance(name, str) and _EVENT_NAME.match(name)
            and isinstance(scid, str) and scid and xuid.isdigit()
            and xuid != "0"):
        return None
    dimensions = record.get("dimensions")
    measurements = record.get("measurements")
    base = {
        "name": name,
        "serviceConfigId": scid,
        "playerSessionId": str(record.get("session") or ""),
        "titleId": str(title),
        "userId": xuid,
        "properties": dimensions if isinstance(dimensions, dict) else {},
        "measurements": measurements if isinstance(measurements, dict) else {},
    }
    stamp = record.get("time")
    if not isinstance(stamp, str) or not stamp:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    return {
        "ver": "2.1",
        "name": "Microsoft.XboxLive.T%d.%s" % (title, name),
        "time": stamp,
        "popSample": 100.0,
        "epoch": str(epoch),
        "seqNum": sequence,
        "iKey": "P-XBL-T%d" % title,
        "flags": 257,
        "os": "Windows",
        "osVer": "10.0",
        "ext": {
            "user": {"localId": ""},
            "device": {"localId": "", "deviceClass": "Windows.Desktop"},
            # The CLL extension that carries the ids of the tickets in the
            # request's X-Tickets header which vouch for this event.
            "android": {"ver": "1.0", "libVer": "3.170921.0",
                        "tickets": [ticket_id]},
        },
        "data": {"baseType": "Microsoft.XboxLive.InGame", "baseData": base},
    }


def _post(url, body, headers, timeout=TIMEOUT_SECONDS):
    """POST once; returns (status, text) or (None, reason)."""

    request = urllib.request.Request(url, data=body, headers=headers,
                                     method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        try:
            detail = error.read().decode("utf-8", "replace")
        except Exception:  # the status is what matters
            detail = ""
        return error.code, detail
    except Exception as error:
        return None, type(error).__name__


class NoTicket(Exception):
    """Xbox Live gave no ticket; the text says why."""


def _mint(relying_party):
    """A ticket bound to the player and the device, as the ones achievements
    were seen unlocking with (2026-11-12). Minecraft's title claim, which the
    game's other tokens carry, only if Xbox Live asks for it."""
    from .auth import mint_xsts_from_preauth

    errors = []
    for title_bound in (False, True):
        ticket = mint_xsts_from_preauth(relying_party,
                                        title_bound=title_bound,
                                        errors=errors)
        if ticket:
            return ticket
    raise NoTicket(errors[0] if errors else "no account")


def unlocked_achievements(title):
    """``{id: (name, gamerscore)}`` of what the account has unlocked in
    ``title``, or None when Xbox Live cannot be asked."""
    from .auth import _validated_achievements_fields

    try:
        payload = json.loads(preauth_path().read_text())
        fields = _validated_achievements_fields(payload)
        if not fields:
            return None
        credentials = Credentials(fields["achievements_token"],
                                  fields["achievements_uhs"],
                                  str(payload["xbl_xuid"]))
        spoken = get_language().replace("_", "-")
        for language in dict.fromkeys((
                "en-US" if spoken == "en" else spoken, "en-US")):
            status, text = _request(
                credentials, "GET",
                ACHIEVEMENTS_URL % (credentials.xuid, title), contract="2",
                language=language)
            if status == 200:
                break
        else:
            return None
        found = {}
        for entry in json.loads(text)["achievements"]:
            if entry.get("progressState") != "Achieved":
                continue
            score = next((str(reward.get("value"))
                          for reward in entry.get("rewards") or ()
                          if reward.get("type") == "Gamerscore"), None)
            found[str(entry["id"])] = (str(entry.get("name") or ""), score)
        return found
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def announce(achievements):
    """Tell the player, over the game, what they have just unlocked."""
    lines = [name + (" (%s G)" % score if score else "")
             for name, score in achievements if name]
    for line in lines:
        ok("Achievement unlocked: " + line)
    if lines:
        desktop_notify("\n".join(lines), tr("Achievement unlocked"))


# Sessions sending their last events in the background: (thread, deadline).
# A launcher that exits first gives each what is left of its few seconds, so
# the achievements of a session still reach Xbox Live from the command line,
# where the process ends with the game.
_FINISHING = []
# Reentrant: a stop signal's handler waits for them too (bol.supervision),
# on the main thread, which it may have interrupted holding the lock.
_FINISHING_LOCK = threading.RLock()


def _finish_at_exit(until=None):
    """Wait for each session still finishing until its own deadline, and
    never past ``until`` (a time.monotonic()).

    Each stays listed until its thread is done: a stop signal that
    interrupts this wait waits for what is left of it.
    """
    with _FINISHING_LOCK:
        _FINISHING[:] = [entry for entry in _FINISHING
                         if entry[0].is_alive()]
        finishing = list(_FINISHING)
    for thread, deadline in finishing:
        if until is not None:
            deadline = min(deadline, until)
        left = deadline - time.monotonic()
        if left > 0:
            thread.join(left)


atexit.register(_finish_at_exit)
# The forwarders of this process's sessions, but for those that are done.
_LAST = []
# The file prepare() chose for the session that starts next.
_PREPARED = [None]


class Forwarder:
    """Reads the engine's event file and uploads what it finds.

    Inert unless given a title, so a launch can always ``start()`` and
    ``stop()`` it without asking whether the session has events at all.
    """

    def __init__(self, path=None, title=None, mint=None, post=None,
                 clock=None, xuid=None, unlocked=None, tell=None):
        self.path = Path(path) if path is not None else log_path()
        self.title = title
        self._mint = mint or _mint
        self._post = post or _post
        self._clock = clock or time.time
        # The account that plays, for an event the engine could not name.
        self.xuid = xuid
        self._unlocked = unlocked or (lambda _title: None)
        self._tell = tell or announce
        self._known = None
        # Whether the last look got the list at all.
        self._listed = False
        self._looks = []
        self.new_achievements = 0
        # Why the last upload failed, if it did.
        self.problem = None
        # Set once nothing more goes out.
        self.settled = threading.Event()
        self._stopped = threading.Event()
        self._thread = None
        # What to do once the thread is over, and whether it is: a stop in
        # the background hands the end of the session to the thread.
        self._lock = threading.Lock()
        self._finished = False
        self._then = None
        self._offset = 0
        self._partial = b""
        self._pending = []
        self._tickets = {}
        self._sequence = 0
        self._epoch = random.getrandbits(62)
        self.sent = 0
        self.refused = 0
        self.dropped = 0
        self.awarded = 0

    @property
    def active(self):
        return self.title is not None

    def start(self):
        if not self.active or self._thread is not None:
            return self
        self._thread = threading.Thread(target=self._run,
                                        name="xbl-game-events", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout=STOP_TIMEOUT_SECONDS, background=False,
             then=None):
        """Send what is left, briefly, and let the thread go; then ``then()``.

        ``background`` does not wait at all: the end of a play session must
        not hold the launcher's window back on a slow Xbox Live. The thread
        sends what is left in its own time and calls ``then`` when it is
        done, and a launcher that exits before that waits for it at exit,
        for no longer than ``timeout`` from now.
        """
        thread, self._thread = self._thread, None
        if background and thread is not None:
            with self._lock:
                if not self._finished:
                    self._then, then = then, None
            with _FINISHING_LOCK:
                _FINISHING[:] = [entry for entry in _FINISHING
                                 if entry[0].is_alive()]
                _FINISHING.append((thread, time.monotonic() + timeout))
            self._stopped.set()
        else:
            self._stopped.set()
            if thread is not None:
                self.settled.wait(timeout)
        if then is not None:
            then()

    # -- reading

    def read_new(self):
        """Queue every complete line written since the last call."""
        try:
            with open(self.path, "rb") as handle:
                handle.seek(self._offset)
                chunk = handle.read()
        except OSError:
            return 0
        if not chunk:
            return 0
        end = self._offset - len(self._partial)
        self._offset += len(chunk)
        data = self._partial + chunk
        lines = data.split(b"\n")
        self._partial = lines.pop()
        added = 0
        for line in lines:
            end += len(line) + 1
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                self.dropped += 1
                continue
            self._pending.append((record, end))
            added += 1
        overflow = len(self._pending) - MAX_PENDING
        if overflow > 0:
            del self._pending[:overflow]
            self.dropped += overflow
        return added

    # -- uploading

    def _ticket(self, relying_party):
        cached = self._tickets.get(relying_party)
        now = self._clock()
        if cached and (cached.get("expiry_epoch") is None
                       or cached["expiry_epoch"] - TICKET_MARGIN_SECONDS > now):
            return cached
        try:
            fresh = self._mint(relying_party)
        except NoTicket as error:
            fresh = None
            self.problem = "no Xbox Live ticket: %s" % error
        if fresh:
            self._tickets[relying_party] = fresh
        return fresh

    def _done_with(self, count):
        """Forget the first ``count`` events, here and for later sessions."""
        end = self._pending[count - 1][1]
        del self._pending[:count]
        _store_state(self.path, self.title, self.xuid, end)

    def flush(self):
        """Upload pending events in batches. Returns False to retry later."""
        size, refusals = MAX_BATCH, 0
        while self._pending:
            batch = [record for record, _end in self._pending[:size]]
            uploader = self._ticket(UPLOADER_RELYING_PARTY)
            player = self._ticket(PLAYER_RELYING_PARTY)
            if not uploader or not player:
                self.problem = self.problem or "no Xbox Live ticket"
                return False
            lines, by_xuid, dropped = [], set(), 0
            for record in batch:
                if (self.xuid and isinstance(record, dict)
                        and str(record.get("xuid") or "0") == "0"):
                    record["xuid"] = self.xuid
                xuid = str(record.get("xuid") or "") \
                    if isinstance(record, dict) else ""
                line = envelope(record, self.title, self._sequence + 1,
                                self._epoch, xuid)
                if line is None:
                    dropped += 1
                    continue
                self._sequence += 1
                by_xuid.add(xuid)
                lines.append(json.dumps(line, separators=(",", ":")))
            if not lines:
                self.dropped += dropped
                self._done_with(len(batch))
                continue
            # One player is signed in; a ticket is only valid for its own
            # user, so the events of anyone else are not ours to vouch for.
            tickets = ";".join(
                '"%s"="x:XBL3.0 x=%s;%s"' % (xuid, player["uhs"],
                                              player["token"])
                for xuid in sorted(by_xuid))
            body = ("\n".join(lines) + "\n").encode()
            status, text = self._post(COLLECTOR_URL, body, {
                "Content-Type": "application/x-json-stream; charset=utf-8",
                "Accept": "application/json",
                "X-UploadTime": time.strftime("%Y-%m-%dT%H:%M:%S.000Z",
                                              time.gmtime(self._clock())),
                "X-AuthXToken": "XBL3.0 x=%s;%s" % (uploader["uhs"],
                                                    uploader["token"]),
                "X-Tickets": tickets,
            })
            if status != 200:
                self.problem = ("HTTP %d" % status if status
                                else "network error: %s" % text)
            if status in (401, 403):
                # A ticket the collector no longer takes: mint new ones next
                # time round instead of resending into the same refusal.
                self._tickets.clear()
                return False
            if status in (400, 413, 415, 422) and refusals < MAX_REFUSED:
                # Something in this batch, and it must not hold back the
                # rest: look for it in smaller ones, and leave it out alone.
                refusals += 1
                if len(batch) > 1:
                    size = len(batch) // 2
                else:
                    self.refused += 1
                    self._done_with(1)
                    size = MAX_BATCH
                continue
            if status != 200:
                return False
            self.problem = None
            accepted, refused = len(lines), 0
            try:
                answer = json.loads(text)
                accepted = int(answer.get("acc", accepted))
                refused = int(answer.get("rej", 0))
            except (ValueError, TypeError, AttributeError):
                pass
            self.dropped += dropped
            self.sent += accepted
            self.refused += refused
            awarded = sum(
                1 for record in batch
                if isinstance(record, dict)
                and record.get("event") == "AwardAchievement")
            if awarded:
                self.awarded += awarded
                now = self._clock()
                self._looks = [now + after for after in LOOK_AFTER_SECONDS]
            self._done_with(len(batch))
        return True

    # -- what became of them

    def _look(self):
        """Tell the player what Xbox Live unlocked since the last look."""
        current = self._unlocked(self.title)
        self._listed = current is not None
        if current is None:
            return
        known, self._known = self._known, current
        if known is None:
            return
        new = [achievement for key, achievement in current.items()
               if key not in known]
        if new:
            self.new_achievements += len(new)
            self._tell(new)

    def _settle(self):
        """Nothing more goes out: say so to who waits for it, once."""
        with self._lock:
            self._finished = True
            then, self._then = self._then, None
        self.settled.set()
        if then is not None:
            then()

    def _run(self):
        last_flush = 0.0
        delay = FLUSH_SECONDS
        try:
            self._look()  # what the account had before this session
            while True:
                stopping = self._stopped.wait(1.0)
                self.read_new()
                now = self._clock()
                due = (len(self._pending) >= MAX_BATCH
                       or now - last_flush >= delay or stopping)
                if self._pending and due:
                    if self._known is None and not stopping:
                        self._look()
                    if self.flush():
                        delay = FLUSH_SECONDS
                    else:
                        delay = RETRY_SECONDS
                    last_flush = now
                if stopping:
                    break
                if self._looks and now >= self._looks[0]:
                    del self._looks[0]
                    self._look()
            self._settle()
            if self.awarded and self._known is not None:
                if self._looks:
                    time.sleep(LAST_LOOK_SECONDS)
                    self._look()
                if self._listed and not self.new_achievements:
                    info("Xbox Live lists no new achievement after this "
                         "session.")
        except Exception:
            # What other people see is never worth a traceback in a launch.
            pass
        finally:
            if not self.settled.is_set():
                self._settle()

    def summary(self):
        """One line for the launch log, or None when nothing happened."""
        if not (self.sent or self.refused or self.dropped or self._pending):
            return None
        parts = ["%d game event%s sent to Xbox Live"
                 % (self.sent, "" if self.sent == 1 else "s")]
        if self.awarded:
            parts.append("%d achievement report%s among them"
                         % (self.awarded, "" if self.awarded == 1 else "s"))
        if self.refused:
            parts.append("%d refused" % self.refused)
        if self.dropped:
            parts.append("%d unusable" % self.dropped)
        if self._pending:
            parts.append("%d not sent%s, kept for the next session"
                         % (len(self._pending),
                            " (%s)" % self.problem if self.problem else ""))
        return ", ".join(parts) + "."


def start_session(title, path=None):
    """Forward this session's events; always returns a :class:`Forwarder`."""
    try:
        forwarder = Forwarder(path=path or _PREPARED[0], title=title,
                              xuid=_account_xuid(),
                              unlocked=unlocked_achievements)
        if forwarder.active:
            _LAST[:] = [last for last in _LAST if not last.settled.is_set()]
            _LAST.append(forwarder)
            forwarder.start()
        return forwarder
    except Exception:
        return Forwarder()


def stop_session(forwarder, timeout=STOP_TIMEOUT_SECONDS, background=False):
    """Stop forwarding and say in the log what was sent.

    ``background`` returns at once and says it once the last events are
    sent; see :meth:`Forwarder.stop`.
    """

    def report():
        try:
            line = forwarder.summary()
            if line:
                info(line)
        except Exception:
            pass

    try:
        forwarder.stop(timeout, background=background, then=report)
    except Exception:
        pass
