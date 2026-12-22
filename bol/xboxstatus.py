"""bol.xboxstatus — whether Microsoft says that Xbox Live sign-in is down.

On 2026-12-22, from 10:30 UTC, device.auth.xboxlive.com hung or cut nearly
every connection while the rest of Xbox Live went on answering. From here
that is a network that fails: the launcher told players to check their DNS,
VPN and firewall, and they reported a launcher that could not sign in (#543,
#545). Microsoft's public status page had the outage all along, so it is what
tells one from the other.

It is asked only once a sign-in step has failed, never ahead of one, and by
the thread that failed, never the window's. The request is a plain GET: no
account, no token, nothing about the player. Its answer is kept for a minute,
the time the page itself says it is good for, so the steps that fail
together ask once.

The answer is somebody else's text. Nothing of it is ever shown or logged but
an incident's number and start time, each checked for what it should be, and
a page that cannot be read says nothing: the launcher then words the failure
as it did before.
"""
# SPDX-License-Identifier: MIT

import json
import re
import threading
import time
import urllib.request
from collections import namedtuple
from datetime import datetime

from .config import APP
from .i18n import tr
from .log import warn

STATUS_URL = "https://xnotify.xboxlive.com/servicestatusv6/US/en-US"
# All the page gets, name lookup included: a player waits behind it.
TIMEOUT = 4.0
# The page is 150 kB.
_MAX_BYTES = 2_000_000
_KEEP_SECONDS = 60.0

# The page's own numbers, the same in every language it is served in.
_SIGN_IN = 35048            # "Sign-in", under "Account & profile"
_NO_IMPACT = 1              # a status of "None"; 2 is "Impacted"
_DEVICES = frozenset({2, 8})    # "Web services" and "XBOX on Windows"

_START = re.compile(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}):\d{2}(?:\.\d+)?"
                    r"(?:Z|\+00:00)")

# ``number`` is Microsoft's for the incident, ``since`` its start as
# "2026-12-22 10:30 UTC"; each is None when the page did not say.
Incident = namedtuple("Incident", "number since")

_LOCK = threading.Lock()
_LAST = None                # (time asked, Incident or None)


def _dicts(value):
    return [item for item in value if isinstance(item, dict)] \
        if isinstance(value, list) else []


def _impacted(status):
    number = status.get("Id") if isinstance(status, dict) else None
    return isinstance(number, int) and number != _NO_IMPACT


def _start(value):
    match = _START.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return None
    said = " ".join(match.groups())
    try:
        datetime.strptime(said, "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    return said + " UTC"


def reported_incident(payload):
    """The open incident of the Xbox Live sign-in in the status page's
    answer, or None when it reports none that Minecraft here can meet."""
    categories = payload.get("CoreServices") if isinstance(payload, dict) \
        else None
    for category in _dicts(categories):
        for scenario in _dicts(category.get("Scenarios")):
            if (scenario.get("Id") != _SIGN_IN
                    or not _impacted(scenario.get("Status"))):
                continue
            for incident in _dicts(scenario.get("Incidents")):
                devices = incident.get("ImpactedDevices")
                if incident.get("End") or (
                        isinstance(devices, list) and devices
                        and not any(device in _DEVICES for device in devices
                                    if isinstance(device, int))):
                    # Over, or an outage of the consoles alone.
                    continue
                number = incident.get("Id")
                return Incident(number if isinstance(number, int) else None,
                                _start(incident.get("Begin")))
    return None


def _fetch(timeout):
    # Without this Accept the page answers XML.
    request = urllib.request.Request(STATUS_URL, headers={
        "User-Agent": APP, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("the status page is larger than it should be")
    return json.loads(raw.decode("utf-8-sig"))


def _ask(timeout):
    """The incident the page reports, given up on after ``timeout`` seconds
    in all: urlopen's own timeout starts over with every packet, and does not
    cover the name lookup."""
    answer = []

    def work():
        try:
            answer.append(reported_incident(_fetch(timeout)))
        except Exception:  # noqa: BLE001 - unreadable is "says nothing"
            pass

    worker = threading.Thread(target=work, daemon=True,
                              name="bol-xbox-status")
    worker.start()
    worker.join(timeout)
    return answer[0] if answer else None


def sign_in_incident(timeout=TIMEOUT):
    """The Xbox Live sign-in outage Microsoft reports now, or None: none is
    reported, or the page could not be read.

    Only for a sign-in step that has just failed. Blocks for up to
    ``timeout`` seconds, so never on the UI thread. Never raises.
    """
    global _LAST
    with _LOCK:
        if (_LAST is None
                or time.monotonic() - _LAST[0] >= _KEEP_SECONDS):
            incident = _ask(timeout)
            _LAST = (time.monotonic(), incident)
        return _LAST[1]


def describe(incident):
    """What the page says of ``incident``, for a log line. In ASCII, since
    minecraft.log is written in the locale's encoding."""
    number = f" (incident {incident.number})" if incident.number else ""
    since = f" since {incident.since}" if incident.since else ""
    return ("Microsoft's status page reports an outage of the Xbox Live "
            f"sign-in{since}{number}")


def outage_message():
    """What a sign-in step that Microsoft did not carry out tells the player
    when Microsoft reports the outage behind it, or None when it reports
    none. Blocks and never raises, as sign_in_incident() does."""
    incident = sign_in_incident()
    if incident is None:
        return None
    warn(describe(incident) + ".")
    return tr("Microsoft reports an outage of the Xbox Live sign-in. It is "
              "not your connection: try again once Microsoft has fixed it.")


def forget():
    """Ask the page again at the next failure."""
    global _LAST
    with _LOCK:
        _LAST = None
