"""bol.storebroker — ask the Microsoft Store what a running title asks it.

Minecraft Dungeons and Dungeons II prove that the player owns them with a
license token: a statement signed by Microsoft's licensing service, which the
game sends to its own service. On Windows ``XStoreQueryLicenseTokenAsync``
gets it from Gaming Services, with the Store account of the PC. Here that
account's session is the launcher's (bol.xodus), so the engine leaves the
title's request in the folder ``BOL_STORE_REQUESTS`` names, and this module
asks Microsoft and leaves the answer beside it (the WineGDK
``XStoreLicenseToken`` patch has the format).

The token is Microsoft's, for the account that is signed in, or there is none:
an account that does not own the game gets the refusal it gets on Windows.
A token is never logged and never kept: the title's string in it makes it good
for one check.

Nothing here may raise into a launch or hold one up; requests are answered on
a thread of their own.
"""
# SPDX-License-Identifier: MIT

import atexit
import fcntl
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .config import DATA
from .log import info, warn

VARIABLE = "BOL_STORE_REQUESTS"
#: The titles seen to ask for a token. Another one is added once it was seen
#: to ask, and to take the answer.
TITLES = frozenset({"dungeons", "dungeons2"})

POLL_SECONDS = 0.1
#: Less than the engine waits (ANSWER_TIMEOUT_MS), so that it hears of it.
ASK_TIMEOUT_SECONDS = 60
MAX_REQUEST = 128 * 1024
MAX_PRODUCTS = 256

_REQUEST_NAME = re.compile(r"[0-9]{1,10}-[0-9]{1,10}\.request")
_PRODUCT = re.compile(r"[0-9A-Za-z]{1,64}")
# A JSON Web Token: three base64url parts.
_TOKEN = re.compile(r"[\w-]+={0,2}\.[\w-]+={0,2}\.[\w-]+={0,2}", re.ASCII)


class BadRequest(ValueError):
    """A request that is not one the engine writes."""


def parse(data):
    """(product ids, the title's string) of a request file's bytes."""
    try:
        kind, count, rest = data.split(b"\n", 2)
        if kind != b"license-token" or not count.isdigit():
            raise BadRequest("not a license-token request")
        count = int(count)
        if not 0 < count <= MAX_PRODUCTS:
            raise BadRequest("an impossible number of products")
        *products, string = rest.split(b"\n", count)
        products = [product.decode("ascii") for product in products]
        string = string.decode("utf-8")
    except BadRequest:
        raise
    except ValueError as exc:       # too few lines, or bytes that are no text
        raise BadRequest("a request cut short or damaged") from exc
    if len(products) != count or not string or \
            not all(_PRODUCT.fullmatch(product) for product in products):
        raise BadRequest("a request cut short or damaged")
    return products, string


def license_token(title_product, products, string,
                  timeout=ASK_TIMEOUT_SECONDS):
    """The token Microsoft gives the signed-in account, or None, and why."""
    from . import xodus
    binary = xodus.ensure_cli()
    try:
        done = subprocess.run(
            [str(binary), "license-token", title_product, *products],
            input=string.encode("utf-8"), env=xodus._env(binary),
            capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return None, "Microsoft's licensing service did not answer"
    token = done.stdout.decode("ascii", "replace").strip()
    if done.returncode == 0 and _TOKEN.fullmatch(token):
        return token, None
    said = done.stderr.decode("utf-8", "replace").strip().splitlines()
    return None, said[-1][:300] if said else f"exit {done.returncode}"


class Broker:
    """Answers the requests of one session, until stopped."""

    def __init__(self, folder=None, product=None, ask=license_token):
        self.folder = folder
        self.product = product
        self._ask = ask
        self._stop = threading.Event()
        self._thread = None
        # Says that the folder is in use, until the launcher ends in any way.
        self._hold = _hold(folder) if folder is not None else None

    def start(self):
        if self.folder is not None and self._thread is None:
            self._thread = threading.Thread(
                target=self._run, name="store-broker", daemon=True)
            self._thread.start()

    def stop(self):
        """Never waits for Microsoft: the title that asked is gone."""
        self._stop.set()
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)
        if self._hold is not None:
            os.close(self._hold)
            self._hold = None

    def _run(self):
        while not self._stop.wait(POLL_SECONDS):
            try:
                self.answer_waiting()
            except Exception as exc:  # noqa: BLE001 - never ends a session
                warn(f"The game's Store request could not be answered: {exc}")

    def answer_waiting(self):
        """Answer each request in the folder now."""
        try:
            names = sorted(entry.name for entry in os.scandir(self.folder))
        except FileNotFoundError:
            return
        for name in names:
            if _REQUEST_NAME.fullmatch(name):
                self._answer(self.folder / name)

    def _answer(self, path):
        data = _take(path)
        token = why = None
        try:
            if data is None:
                raise BadRequest("not a file of the engine's")
            products, string = parse(data)
            token, why = self._ask(self.product, products, string)
        except BadRequest as exc:
            why = str(exc)
        except Exception as exc:  # noqa: BLE001 - the title waits for a word
            why = str(exc) or type(exc).__name__
        if self._stop.is_set():
            return
        if token:
            info("Microsoft confirmed to the game that this account owns it.")
        else:
            warn("The game asked Microsoft for proof that this account owns "
                 f"it, and got none: {why}")
        _leave(path.with_suffix(".answer"),
               b"ok\n" + token.encode("ascii") if token else b"error\n")


def _take(path):
    """The bytes of a request, which is gone afterwards; None for anything
    but a plain file of a believable size."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        path.unlink(missing_ok=True)
        return None
    with os.fdopen(fd, "rb") as stream:
        status = os.fstat(fd)
        whole = stat.S_ISREG(status.st_mode) and status.st_size <= MAX_REQUEST
        data = stream.read(MAX_REQUEST + 1) if whole else None
    path.unlink(missing_ok=True)
    return data


def _leave(path, data):
    """Write an answer that appears whole, for this user only."""
    fd, staged = tempfile.mkstemp(prefix=".answer-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(staged, path)
    except OSError:
        Path(staged).unlink(missing_ok=True)
        raise


def _hold(folder):
    """A descriptor that keeps ``folder`` locked, or None when another
    launcher has it, or when that cannot be told."""
    fd = None
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except OSError:
        if fd is not None:
            os.close(fd)
        return None


def _sweep(parent):
    """Remove the folders of launchers that were killed. One made in the last
    minute may not be locked yet."""
    for folder in parent.glob("store-*"):
        try:
            recent = time.time() - folder.stat().st_mtime < 60
        except OSError:
            continue
        fd = None if recent else _hold(folder)
        if fd is not None:
            shutil.rmtree(folder, ignore_errors=True)
            os.close(fd)


def prepare(env, edition, online):
    """The session's Broker, not started yet; one that does nothing for a
    title that does not ask, or without a network to ask over."""
    from .gameevents import wine_path
    if not online or (edition or {}).get("title") not in TITLES:
        return Broker()
    try:
        parent = DATA / "run"
        parent.mkdir(parents=True, exist_ok=True)
        _sweep(parent)
        # mkdtemp's folder is this user's alone.
        folder = Path(tempfile.mkdtemp(prefix="store-", dir=parent))
    except OSError as exc:
        warn(f"The game cannot ask the Microsoft Store anything: {exc}")
        return Broker()
    env[VARIABLE] = wine_path(folder)
    broker = Broker(folder, edition["product"])
    # A launch can end before the game starts, where nothing stops this.
    atexit.register(broker.stop)
    return broker
