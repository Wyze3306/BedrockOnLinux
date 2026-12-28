"""bol.storelicence — the Store's licence tokens for a running game (#537).

Minecraft Dungeons II signs in to Xbox Live, PlayFab and Minecraft's own
services, then asks the Microsoft Store for a licence token
(``XStoreQueryLicenseTokenAsync``): a statement signed by the Store of which
of the game's products the account has, which the game hands to its service.
On Windows, Gaming Services gets it. Here the engine writes the request as a
file in the folder ``WINEGDK_STORE_BROKER`` names, and this module answers:

* ``<name>.request`` -- the game's own string on the first line, then one
  Store product ID per line;
* ``<name>.token`` -- the token, or ``<name>.error`` when there is none.

The token is Microsoft's: ``xodus-cli license-token`` asks for it with the
account that is signed in to the Store in this launcher, and what it lists is
what that account has. Nothing here makes one up or changes one, and an
account without the game gets the Store's own refusal.

A token speaks for the account. It is written for the engine alone, which
deletes it once read, and never to a log; the log has the reason of a failure.
"""
# SPDX-License-Identifier: MIT

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from . import xodus
from .config import DATA, LOGS, XODUS_BIN
from .log import warn

ENGINE_VARIABLE = "WINEGDK_STORE_BROKER"
LOG_NAME = "store-licence.log"

_PRODUCT = re.compile(r"[0-9A-Za-z]{12}")
_MAX_PRODUCTS = 32
_MAX_CUSTOM = 1024
_MAX_REQUEST = 4096
# The engine waits 90 s for an answer.
_ASK_TIMEOUT = 75
_TICK = 0.2


def folder():
    return DATA / "store-broker"


def prepare(env, edition):
    """Open the folder for the game about to start and name it to the engine.

    Returns the folder, or None for a game that is not from the Store or when
    it cannot be made: the game then goes without, as it did before.
    """
    if not (edition or {}).get("product"):
        return None
    path = folder()
    try:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path, 0o700)
        _clear(path)
    except OSError as exc:
        warn("The game cannot ask the Store for its licence "
             f"({type(exc).__name__}).")
        return None
    env[ENGINE_VARIABLE] = "Z:" + str(path).replace("/", "\\")
    return path


def _clear(path):
    """Remove what an earlier session left: its tokens, above all."""
    for item in path.glob("license-*"):
        item.unlink(missing_ok=True)


def read_request(text):
    """``(custom string, product IDs)`` of a request, or None if it is not one."""
    custom, _, rest = text.partition("\n")
    products = rest.split()
    if (len(custom.encode()) > _MAX_CUSTOM
            or (custom and not custom.isprintable())
            or not 1 <= len(products) <= _MAX_PRODUCTS
            or not all(_PRODUCT.fullmatch(item) for item in products)):
        return None
    return custom, products


def ask(product, products, custom):
    """The token Microsoft gives, as ``(token, None)``, or ``(None, why)``."""
    try:
        done = subprocess.run(
            [str(XODUS_BIN), "license-token", f"--custom={custom}",
             product, *products],
            env=xodus._env(), stdin=subprocess.DEVNULL, capture_output=True,
            text=True, errors="replace", timeout=_ASK_TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        return None, "the Store did not answer in time"
    except OSError as exc:
        return None, f"xodus-cli did not start ({type(exc).__name__})"
    if done.returncode != 0:
        # stderr only: a token goes to stdout.
        return None, (xodus._failure_line((done.stderr or "").splitlines())
                      or f"xodus-cli exited {done.returncode}")[:300]
    try:
        token = json.loads(done.stdout)["license_token"]
    except (ValueError, KeyError, TypeError):
        token = None
    if not isinstance(token, str) or not token:
        return None, "xodus-cli gave no licence token"
    return token, None


class Broker:
    """Answers the engine's requests for as long as the game runs."""

    def __init__(self, path=None, product=None, ask=ask):
        self.path = path
        self.product = product
        self._ask = ask
        self._stopped = threading.Event()
        self._thread = None

    def start(self):
        if self.path is not None and self.product:
            self._thread = threading.Thread(
                target=self._run, name="store-licence", daemon=True)
            self._thread.start()
        return self

    def stop(self):
        """End it without waiting: a request in hand may be on the network."""
        self._stopped.set()
        if self.path is not None:
            try:
                _clear(self.path)
            except OSError:
                pass

    def _run(self):
        while not self._stopped.wait(_TICK):
            try:
                self.tick()
            except Exception as exc:  # never into the game's session
                self._note(f"request not answered: {type(exc).__name__}")

    def tick(self):
        for request in sorted(self.path.glob("license-*.request")):
            self._answer(request)

    def _answer(self, request):
        base = request.with_suffix("")
        try:
            raw = request.read_bytes()[:_MAX_REQUEST + 1]
        finally:
            request.unlink(missing_ok=True)
        wanted = (None if len(raw) > _MAX_REQUEST
                  else read_request(raw.decode("utf-8", "replace")))
        if wanted is None:
            token, why = None, "not a licence request"
        else:
            try:
                token, why = self._ask(self.product, wanted[1], wanted[0])
            except Exception as exc:  # the game waits for an answer
                token, why = None, type(exc).__name__
        if self._stopped.is_set():
            return
        if token is None:
            self._note(f"no licence token: {why}")
            _write(base.with_suffix(".error"), "")
        else:
            self._note(f"licence token for {len(wanted[1])} products")
            _write(base.with_suffix(".token"), token)

    @staticmethod
    def _note(line):
        try:
            with (LOGS / LOG_NAME).open("a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%F %T')} {line}\n")
        except OSError:
            pass


def _write(path, text):
    """Write for the owner alone, and whole before the engine can see it."""
    part = Path(str(path) + ".part")
    handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        out.write(text)
    os.replace(part, path)


def start_session(path, edition):
    return Broker(path, (edition or {}).get("product")).start()
