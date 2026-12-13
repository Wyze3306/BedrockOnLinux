"""bol.extrabuilds — Minecraft builds the GdkLinks index does not list yet.

The version list of Bedrock comes from MinecraftBedrockArchiver/GdkLinks, a
community index that a scheduled job fills from Microsoft's own package
service. It runs about once a day, so a build is out for up to a day before
the launcher can offer it (#427). Two ways close that gap:

* The Store itself. GdkLinks' job asks ``GetBasePackage`` on
  packagespc.xboxlive.com for the package the Store serves today, with an
  XSTS token for http://update.xboxlive.com. The launcher can mint that token
  from the Xbox Live pre-auth it already keeps for the game
  (bol.auth.mint_xsts_from_preauth), so it asks the same question for its own
  player and lists the answer when the index has not caught up. The service
  only answers for an account that owns the game, as every download does.

* The player. ``add_build`` takes the build's download link(s) -- what
  GdkLinks itself stores -- and keeps them in a local file.

Both land in DATA/extra-builds.json and are merged with the index by
``merge``: an entry stays until GdkLinks lists the same version, and from
then on the index's entry is the one used and the local one is dropped.
Nothing here downloads the game. The links only say where the package is:
xodus-cli still reads its content id, asks Microsoft for the licence of the
signed-in account and checks every segment against the package's own hashes.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request

from .config import APP, DATA, MC_PRODUCTS
from .log import BolError
from .neterrors import unreachable

FILE = DATA / "extra-builds.json"
# Where bol.auth.xbl_preauth keeps the device key and tokens of the Xbox Live
# sign-in. Without it there is nothing to ask the Store with.
PREAUTH_DIR = DATA / "winegdk-preauth"

UPDATE_RELYING_PARTY = "http://update.xboxlive.com"
PACKAGES_URL = "https://packagespc.xboxlive.com/GetBasePackage/{}"
# GdkLinks' job runs about once a day; asking the Store more than a few times
# a day would only repeat the same answer.
STORE_TTL = 6 * 3600

# A Bedrock package has never weighed less than 1 GiB; a link that answers
# with less is not a game package, whatever its name says.
MIN_PACKAGE_BYTES = 256 << 20
MAX_LINKS = 8

SOURCE_STORE = "store"
SOURCE_ADDED = "added"

# The package name in a GdkLinks URL, e.g.
# Microsoft.MinecraftUWP_1.26.6501.0_x64__8wekyb3d8bbwe.msixvc; up to
# 1.26.21 the Store spelled it MICROSOFT.MINECRAFTUWP_…
_PACKAGE_NAME = re.compile(
    r"^(?P<family>Microsoft\.[A-Za-z0-9]+)_"
    r"(?P<version>\d{1,5}\.\d{1,5}\.\d{1,6}\.\d{1,5})_x64__8wekyb3d8bbwe"
    r"\.msixvc$", re.IGNORECASE)
# Which package each channel of the index holds.
_FAMILIES = {
    "release": "Microsoft.MinecraftUWP",
    "preview": "Microsoft.MinecraftWindowsBeta",
}

_LOCK = threading.Lock()


class ExtraBuildError(BolError):
    """A build could not be added, worded for the player."""

    player_fixable = True


def indexed_editions():
    """The editions whose builds come from the GdkLinks index."""
    return [e for e in MC_PRODUCTS if e.get("catalogue") == "index"]


def edition(edition_id):
    return next((e for e in indexed_editions() if e["id"] == edition_id),
                None)


def version_from_package_name(name):
    """The index's version for a package file name, or None.

    GdkLinks' own rule (main.py get_version): the package's third number
    packs the minor and the patch, 6501 being 65 and 1, so
    Microsoft.MinecraftUWP_1.26.6501.0 is listed as 1.26.65.1 and
    Microsoft.MinecraftWindowsBeta_1.27.20.0 as 1.27.0.20. A build added
    here has to carry the same number as the index's entry for it, or the
    index listing it would not replace it, and the build folder
    (games/<edition>/<version>) would not be the same one.
    """
    match = _PACKAGE_NAME.match(str(name or ""))
    if not match:
        return None
    major, minor, packed, _last = match.group("version").split(".")
    packed = packed.rjust(2, "0")
    first = packed[:-2] or "0"
    last = packed[-2:].lstrip("0") or "0"
    return f"{major}.{minor}.{first}.{last}"


def _family(name):
    match = _PACKAGE_NAME.match(str(name or ""))
    return match.group("family") if match else None


def check_link(url, edition_id=None):
    """``(edition_id, version, url)`` for one package link, or raise.

    Only a link to Microsoft's own package CDN: http(s), a host under
    xboxlive.com (the one netpolicy declares for the game package), no
    account, port, query or fragment, and a path that names a Bedrock
    edition's content id and ends in that edition's MSIXVC package. The
    CDN serves these packages over plain HTTP only (its certificate does not
    cover assets*.xboxlive.com), so an https link is kept as http: the
    package is encrypted, and xodus-cli checks it against its own hashes.
    """
    text = str(url or "").strip()
    if not text:
        raise ExtraBuildError("The link is empty.")
    if len(text) > 2048 or any(c.isspace() or ord(c) < 32 for c in text):
        raise ExtraBuildError(f"This is not a download link: {text[:80]}")
    try:
        parts = urllib.parse.urlsplit(text)
        port = parts.port
    except ValueError:
        raise ExtraBuildError(
            f"This is not a download link: {text[:80]}") from None
    host = (parts.hostname or "").lower()
    if parts.scheme.lower() not in ("http", "https"):
        raise ExtraBuildError(
            "The link has to start with http:// (Microsoft's package "
            f"servers): {text[:80]}")
    if not (host == "xboxlive.com" or host.endswith(".xboxlive.com")):
        raise ExtraBuildError(
            f"Only Microsoft's package servers (*.xboxlive.com) are "
            f"accepted, not {host or 'this address'}.")
    if (parts.username is not None or parts.password is not None
            or port not in (None, 80, 443) or parts.query or parts.fragment):
        raise ExtraBuildError(
            "The link carries more than a package location (an account, a "
            "port or parameters): copy it again from its source.")
    path = parts.path
    name = path.rsplit("/", 1)[-1]
    version = version_from_package_name(name)
    if version is None:
        raise ExtraBuildError(
            "The link does not end in a Minecraft for Windows package "
            "(…_x64__8wekyb3d8bbwe.msixvc).")
    segments = [s.lower() for s in path.split("/")]
    owner = next((e for e in indexed_editions()
                  if e["content_id"].lower() in segments), None)
    if owner is None or (_FAMILIES.get(owner["channel"], "").lower()
                         != (_family(name) or "").lower()):
        raise ExtraBuildError(
            "The link is not a package of Minecraft for Windows or of "
            "Minecraft Preview.")
    if edition_id and owner["id"] != edition_id:
        raise ExtraBuildError(
            f"The link is a {owner['name']} package, not a "
            f"{(edition(edition_id) or {}).get('name', edition_id)} one.")
    clean = urllib.parse.urlunsplit(("http", host, path, "", ""))
    return owner["id"], version, clean


def check_links(links, edition_id=None):
    """``{"edition", "version", "urls"}`` for the links of one build.

    ``links`` is a list or a block of text with one link per line (or
    separated by spaces). Every link has to pass check_link and name the
    same edition and version: they are mirrors of one package.
    """
    if isinstance(links, str):
        links = links.split()
    urls, edition, version = [], None, None
    for link in links:
        found_edition, found_version, url = check_link(link, edition_id)
        if edition is None:
            edition, version = found_edition, found_version
        elif (found_edition, found_version) != (edition, version):
            raise ExtraBuildError(
                "These links are not the same build: "
                f"{version} and {found_version}.")
        if url not in urls:
            urls.append(url)
    if not urls:
        raise ExtraBuildError("Paste the build's download link first.")
    if len(urls) > MAX_LINKS:
        raise ExtraBuildError(
            f"At most {MAX_LINKS} links (mirrors of one build) at a time.")
    return {"edition": edition, "version": version, "urls": urls}


def _head_size(url, timeout=15):
    request = urllib.request.Request(
        url, method="HEAD", headers={"User-Agent": APP})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if getattr(response, "status", 200) != 200:
            raise OSError(f"HTTP {response.status}")
        return int(response.headers.get("Content-Length") or 0)


def check_package(urls, head=None):
    """The links that answer with the package, and its size, or raise.

    One HEAD per link, as a download does before it starts (xodus._package
    _size): each mirror has to answer, with a body big enough to be a game
    package, and all of them with the same size -- they are the same file.
    A mirror that does not answer is left out; none answering is an error.
    """
    head = head or _head_size
    sizes, answered, last_error, last_url = {}, [], None, None
    for url in urls:
        try:
            size = head(url)
        except (OSError, ValueError) as exc:
            last_error, last_url = exc, url
            continue
        if size < MIN_PACKAGE_BYTES:
            raise ExtraBuildError(
                "Microsoft's server answers that link with "
                f"{size} bytes, which is not a Minecraft package.")
        sizes[url] = size
        answered.append(url)
    if not answered:
        # Offline, this said "(<urlopen error [Errno -3] Temporary failure
        # in name resolution>)": a connection that failed is said plainly.
        said = unreachable(last_error,
                           urllib.parse.urlsplit(last_url).hostname)
        if said:
            raise ExtraBuildError(
                f"Microsoft's package server did not answer that link. "
                f"{said}")
        raise ExtraBuildError(
            "Microsoft's package server did not answer that link "
            f"({last_error}). Check the link and the connection.")
    if len(set(sizes.values())) > 1:
        raise ExtraBuildError(
            "The links do not point at the same package (their sizes "
            "differ).")
    return answered, sizes[answered[0]]


# ------------------------------------------------------------ the local file


def _empty():
    return {"builds": {}, "store_checked": {}}


def load():
    """The local catalogue, with anything malformed left out."""
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    out = _empty()
    for channel, builds in (data.get("builds") or {}).items():
        if channel not in _FAMILIES or not isinstance(builds, dict):
            continue
        kept = {}
        for version, entry in builds.items():
            if not isinstance(entry, dict) or not isinstance(
                    entry.get("urls"), list):
                continue
            # A file anyone can edit decides what gets downloaded: every
            # link is held to the rules of a pasted one, again, and has to
            # be the build it is filed under.
            urls = [u for u in entry["urls"]
                    if _filed_link(u, channel) == str(version)]
            if urls and entry.get("source") in (SOURCE_STORE, SOURCE_ADDED):
                kept[str(version)] = dict(entry, urls=urls)
        out["builds"][channel] = kept
    checked = data.get("store_checked")
    if isinstance(checked, dict):
        out["store_checked"] = {
            k: v for k, v in checked.items()
            if k in _FAMILIES and isinstance(v, (int, float))}
    return out


def _filed_link(url, channel):
    """The version a link kept for ``channel`` is of, or None."""
    owner = next((e for e in indexed_editions() if e["channel"] == channel),
                 None)
    if owner is None or not isinstance(url, str):
        return None
    try:
        _edition_id, version, clean = check_link(url, owner["id"])
    except ExtraBuildError:
        return None
    return version if clean == url else None


def _save(data):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    staged = FILE.with_name(f".{FILE.name}.{os.getpid()}.tmp")
    staged.write_text(json.dumps(data, indent=2, sort_keys=True),
                      encoding="utf-8")
    os.replace(staged, FILE)


def _update(change):
    """Run ``change(data)`` on the file under the lock, and save it."""
    with _LOCK:
        data = load()
        result = change(data)
        _save(data)
        return result


def _store(channel, version, urls, source, size=None, data=None):
    def change(data):
        builds = data["builds"].setdefault(channel, {})
        old = builds.get(version) or {}
        if old.get("source") == SOURCE_ADDED and source == SOURCE_STORE:
            # The Store's own answer for a build the player added: same
            # package, but keep the record of who added it.
            source_kept = SOURCE_ADDED
        else:
            source_kept = source
        entry = {"urls": list(urls), "source": source_kept,
                 "added": int(old.get("added") or time.time())}
        if size:
            entry["size"] = int(size)
        builds[version] = entry
    return change(data) if data is not None else _update(change)


def _index_versions(edition_id):
    """The versions the index lists for an edition; empty when unreadable."""
    from . import xodus  # noqa: PLC0415 (xodus imports this module)

    try:
        return {b["version"]
                for b in xodus._index_builds(xodus.edition(edition_id))}
    except Exception:  # noqa: BLE001
        return set()


def add_build(links, edition_id=None, index_versions=None, head=None):
    """Check and keep a build the player gives by its link(s).

    Returns ``{"edition", "version", "urls", "size"}``. Raises
    ExtraBuildError, in words for the player, when a link is not a Minecraft
    package on Microsoft's servers, when the links disagree, when the server
    does not answer with the package, or when the list already has it.
    """
    build = check_links(links, edition_id)
    if index_versions is None:
        index_versions = _index_versions(build["edition"])
    if build["version"] in set(index_versions):
        raise ExtraBuildError(
            f"{build['version']} is already in the list of builds.")
    urls, size = check_package(build["urls"], head=head)
    channel = edition(build["edition"])["channel"]
    _store(channel, build["version"], urls, SOURCE_ADDED, size)
    return dict(build, urls=urls, size=size)


def forget_build(edition_id, version):
    """Drop a build from the local catalogue. True when it was there."""
    entry = edition(edition_id)
    if entry is None:
        return False

    def change(data):
        return data["builds"].get(entry["channel"], {}).pop(
            str(version), None) is not None
    return _update(change)


# ---------------------------------------------------------------- the Store


def _preauth_ready(directory=None):
    directory = PREAUTH_DIR if directory is None else directory
    return ((directory / "device.json").is_file()
            and (directory / "device-key.pem").is_file())


def _mint_token(timeout):
    from .auth import mint_xsts_from_preauth  # noqa: PLC0415 (heavy import)

    return mint_xsts_from_preauth(UPDATE_RELYING_PARTY, timeout=timeout)


def _get_base_package(content_id, token, timeout):
    request = urllib.request.Request(
        PACKAGES_URL.format(content_id), headers={
            "Authorization": f"XBL3.0 x={token['uhs']};{token['token']}",
            "x-xbl-contract-version": "3",
            # GdkLinks' job notes the service refuses a library's default
            # User-Agent; the launcher's own name is what every other
            # request of it sends.
            "User-Agent": APP,
            "Accept": "application/json",
        })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def parse_base_package(edition_entry, answer):
    """The build a GetBasePackage answer describes, or None.

    ``{"version", "urls", "size"}``: every CDN root joined with the package's
    relative URL, as GdkLinks builds its entries, each one held to the same
    rules as a link the player pastes (check_link).
    """
    if not isinstance(answer, dict) or not answer.get("PackageFound"):
        return None
    for package in answer.get("PackageFiles") or []:
        if not isinstance(package, dict):
            continue
        name = str(package.get("FileName") or "")
        if not name.lower().endswith(".msixvc"):
            continue
        relative = str(package.get("RelativeUrl") or "")
        urls = []
        for root in package.get("CdnRootPaths") or []:
            try:
                _ed, version, url = check_link(
                    str(root) + relative, edition_entry["id"])
            except ExtraBuildError:
                continue
            if version != version_from_package_name(name):
                continue
            if url not in urls:
                urls.append(url)
        if urls:
            size = package.get("FileSize")
            return {"version": version_from_package_name(name),
                    "urls": urls,
                    "size": size if isinstance(size, int) else None}
    return None


def store_lookup(edition_id, force=False, timeout=10, fetch=None, mint=None):
    """Ask the Store which build of an edition it serves now.

    Returns the build (see parse_base_package) and keeps it in the local
    catalogue, or None: no Xbox Live sign-in to ask with yet, a lookup less
    than STORE_TTL old (unless ``force``), or no answer. Never raises -- the
    index is the list; this only fills the day it is behind.
    """
    entry = edition(edition_id)
    if entry is None:
        return None
    channel = entry["channel"]
    if mint is None:
        if not _preauth_ready():
            return None
        mint = _mint_token
    if not force:
        checked = load()["store_checked"].get(channel, 0)
        if 0 <= time.time() - checked < STORE_TTL:
            return None

    def mark(data):
        data["store_checked"][channel] = int(time.time())

    try:
        token = mint(timeout)
        if not token:
            _update(mark)
            return None
        answer = (fetch or _get_base_package)(
            entry["content_id"], token, timeout)
        build = parse_base_package(entry, answer)
    except Exception:  # noqa: BLE001 -- a side lookup: no answer is None
        build = None
    if build is None:
        _update(mark)
        return None

    def keep(data):
        mark(data)
        _store(channel, build["version"], build["urls"], SOURCE_STORE,
               build.get("size"), data=data)
    _update(keep)
    return build


# ------------------------------------------------------------------ merging


def merge(edition_id, index_builds, index_ok=True, lookup=True,
          force=False):
    """The index's builds plus the local ones it does not list yet.

    ``index_builds`` is the index's list for the edition (``{"version",
    "urls"}`` entries). A local build whose version the index lists is
    dropped from the file -- the index's entry wins from then on -- but only
    when the index was really read (``index_ok``): a list that failed to
    load says nothing about what it holds. ``lookup`` asks the Store first
    (store_lookup, at most every STORE_TTL unless ``force``).
    """
    entry = edition(edition_id)
    out = [dict(b) for b in index_builds]
    if entry is None:
        return out
    if lookup:
        store_lookup(edition_id, force=force)
    channel = entry["channel"]
    listed = {b["version"] for b in out}

    def prune(data):
        builds = data["builds"].get(channel, {})
        if index_ok:
            for version in [v for v in builds if v in listed]:
                del builds[version]
        return dict(builds)

    with _LOCK:
        data = load()
        before = json.dumps(data, sort_keys=True)
        local = prune(data)
        if json.dumps(data, sort_keys=True) != before:
            try:
                _save(data)
            except OSError:
                pass
    for version, build in local.items():
        if version in listed:
            continue
        out.append({"version": version, "urls": list(build["urls"]),
                    "source": build["source"]})
    return out
