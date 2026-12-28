"""BedrockOnLinux's server list in the game's own Servers page.

Minecraft has two Servers tabs: the old one (the player's own servers next
to Microsoft's featured ones, one name per line) and a newer one some
accounts get, a page of banners and grids of server cards drawn from a
"layout" Microsoft serves. With the ``server_browser`` setting on (the
default) the game draws that newer page for every player, with what
Microsoft serves for it and what is added here:

* a search bar (name, address, category or any word of a description), a
  language choice and a game mode choice, made of the game's own text field
  and drop-downs;
* BedrockOnLinux's partners, each in the game's big banner, over a landscape
  of theirs that takes the place of the page's background;
* Microsoft's own blocks, as they are: the banner of the current event, then,
  under the player's own servers (the game's ``external_servers.txt``), its
  lists of featured and creator servers. A featured server (The Hive,
  CubeCraft...) those lists leave out, or all of them when Microsoft's
  layout does not come, gets a card with the banner and player count its
  details give;
* grids of cards: the most played servers in the game's language and
  overall, one per category, then every server of the community list
  github.com/Wyze3306/bedrock-servers-list, with the cover, screenshot or
  logo that list stores for it (else one of the game's own screenshots),
  and a "Show more" button under each.

A card opens the game's own server page (banner, name, Play, description; a
build that cuts the description after a line gets a section with all of it),
and Play there, or on a partner's banner, joins the server. A server of the
community list is first added to the player's own list, since the game only
joins servers it knows, then joined the way the game's own page does:
straight away when the player has turned the safety warning off, once the
game has that server's details, and through the game's warning screen
otherwise. The cards, grids, pages, scrolling, mouse
and controller handling are all the game's.

The player counts come from the RakNet status ping every Bedrock server
answers, sent to the whole list in the background at each launch: the page
shows the last answers, and the bundle's first line takes the new ones when
they arrive, usually before the game reaches its menu.

How it gets there: bol/hbui/serverbrowser.js holds the code, written
against placeholders. ``_discover`` reads, from anchors the Servers tab
cannot drop without being rewritten, the minified name each build gives
the components and hooks it uses, and the code is pasted into the bundle's
own scope next to the vanilla tab. ``_HOOKS`` then points the newer tab's
layout, block, picture and card hooks at that code for our ids ("bol.*")
alone, but only while the ``__bolServerBrowser`` global on the bundle's
first line says so: switching the setting off rewrites that line alone, and
the game is back to its own tab without the bundle being restored. Where that
is the newer one, the partners' banner is all it gets, above Microsoft's page
as it is; the old one lists them itself (bol.branding). A bundle
holding the first version of this page (a page of tiles of its own) is
patched afresh from the game's copy (bol.branding).

All or nothing, like the partner patch it rides on: a build whose Servers tab
no longer matches keeps its vanilla tab, and the launcher says so.
"""
# SPDX-License-Identifier: MIT

import functools
import hashlib
import http.client
import json
import pkgutil
import queue
import re
import shutil
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import serverbrowser_i18n, servercards
from .config import APP, CACHE, GAMES, VERSION
from .log import warn
from .neterrors import unreachable

SETTING = "server_browser"
LIST_URL = ("https://raw.githubusercontent.com/Wyze3306/bedrock-servers-list/"
            "main/servers.json")
LIST_CACHE = CACHE / "server-list"
_LIST_FILE = "servers.json"
_LIST_TTL = 12 * 3600
_LIST_TIMEOUT = 4
_MAX_LIST_BYTES = 8 << 20
_MAX_IMAGE_BYTES = 1 << 20
_IMAGE_HOSTS = ("minecraftpocket-servers.com", "raw.githubusercontent.com")
_IMAGE_TYPES = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg", b"GIF8": ".gif"}
_ASSET_PREFIX = "bol-srv-"
_DESCRIPTION_CHARS = 1500

# Marks a bundle carrying the components, and is the global they read.
MARK = "bol_registry"
# What an earlier launcher's version of the page left in a bundle.
_OLD_MARKS = ("bol_HubView",)
GLOBAL = "__bolServerBrowser"

# A tag every entry carries says nothing: the list's importer once stamped
# eight of them on all 659 servers. Those are left out of the categories.
_UBIQUITOUS_TAG = 0.6
_MIN_CATEGORY = 3

# --------------------------------------------------------------------------
# Strings the tab shows, by game language. Anything missing falls back to
# English.

STRINGS = {
    "en": {
        "search": "Search",
        "searchPlaceholder": "Name, address or keyword",
        "language": "Language",
        "allLanguages": "All",
        "gameMode": "Game mode",
        "allModes": "All",
        "myServers": "My servers",
        "featured": "Featured experiences",
        "partners": "BedrockOnLinux partner",
        "partnerTag": "Partner",
        "details": "Details",
        "activities": "Activities",
        "address": "Address: {0}",
        "website": "Website: {0}",
        "discord": "Discord: {0}",
        "popular": "Most played",
        "popularIn": "Most played in {0}",
        "results": "Results",
        "count": "{0} servers",
        "showMore": "Show more",
        "noMatch": "No server matches this search.",
        "listUnavailable": "The server list could not be downloaded. "
                           "It is fetched again at the next launch.",
        "online": "{0} online",
        "server": "Server",
        "play": "Play",
        "alreadyAdded": "This address is already in your servers under "
                        "another name.",
        "addFailed": "This server could not be added.",
        "version": "Version {0}",
    },
    "fr": {
        "search": "Rechercher",
        "searchPlaceholder": "Nom, adresse ou mot-clé",
        "language": "Langue",
        "allLanguages": "Toutes",
        "gameMode": "Mode de jeu",
        "allModes": "Tous",
        "myServers": "Mes serveurs",
        "featured": "Expériences en vedette",
        "partners": "Partenaire BedrockOnLinux",
        "partnerTag": "Partenaire",
        "details": "Détails",
        "activities": "Activités",
        "address": "Adresse : {0}",
        "website": "Site : {0}",
        "discord": "Discord : {0}",
        "popular": "Les plus joués",
        "popularIn": "Les plus joués en {0}",
        "results": "Résultats",
        "count": "{0} serveurs",
        "showMore": "Afficher plus",
        "noMatch": "Aucun serveur ne correspond à cette recherche.",
        "listUnavailable": "La liste des serveurs n'a pas pu être "
                           "téléchargée. Nouvel essai au prochain lancement.",
        "online": "{0} en ligne",
        "server": "Serveur",
        "play": "Jouer",
        "alreadyAdded": "Cette adresse est déjà dans vos serveurs sous un "
                        "autre nom.",
        "addFailed": "Ce serveur n'a pas pu être ajouté.",
        "version": "Version {0}",
    },
}

LANGUAGE_NAMES = {
    "en": {"en": "English", "fr": "French", "de": "German", "es": "Spanish",
           "pt": "Portuguese", "pt-BR": "Portuguese (Brazil)",
           "it": "Italian", "nl": "Dutch", "pl": "Polish", "ru": "Russian",
           "tr": "Turkish", "id": "Indonesian", "vi": "Vietnamese",
           "zh": "Chinese", "ja": "Japanese", "ko": "Korean", "ar": "Arabic",
           "th": "Thai", "uk": "Ukrainian", "cs": "Czech", "hu": "Hungarian",
           "ro": "Romanian", "sv": "Swedish", "fi": "Finnish", "da": "Danish",
           "no": "Norwegian", "el": "Greek", "he": "Hebrew", "hi": "Hindi",
           "ms": "Malay", "tl": "Filipino", "fa": "Persian"},
    "fr": {"en": "Anglais", "fr": "Français", "de": "Allemand",
           "es": "Espagnol", "pt": "Portugais",
           "pt-BR": "Portugais (Brésil)", "it": "Italien",
           "nl": "Néerlandais", "pl": "Polonais", "ru": "Russe",
           "tr": "Turc", "id": "Indonésien", "vi": "Vietnamien",
           "zh": "Chinois", "ja": "Japonais", "ko": "Coréen", "ar": "Arabe",
           "th": "Thaï", "uk": "Ukrainien", "cs": "Tchèque",
           "hu": "Hongrois", "ro": "Roumain", "sv": "Suédois",
           "fi": "Finnois", "da": "Danois", "no": "Norvégien", "el": "Grec",
           "he": "Hébreu", "hi": "Hindi", "ms": "Malais", "tl": "Filipino",
           "fa": "Persan"},
}


# The game's other languages.
for _code, _table in serverbrowser_i18n.STRINGS.items():
    STRINGS[_code] = _table
LANGUAGE_NAMES.update(serverbrowser_i18n.LANGUAGE_NAMES)


def enabled(settings):
    return bool(settings.get(SETTING, True))


def ui_language(game_language, environ=None):
    """The tab's language for the game's ``game_language`` (``fr_FR``).

    The game leaves the setting empty until the player picks a language,
    and then follows the system's, which under Wine is the launcher's
    locale: LC_ALL, then LC_MESSAGES, then LANG.
    """
    tag = str(game_language or "")
    if not tag:
        import os
        env = os.environ if environ is None else environ
        for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
            value = str(env.get(var) or "")
            if value and value not in ("C", "POSIX"):
                tag = value.split(".")[0].split("@")[0]
                break
    code, _, region = tag.replace("-", "_").partition("_")
    code, region = code.lower(), region.upper()
    # Traditional Chinese for Taiwan and Hong Kong, simplified elsewhere.
    if code == "zh" and region in ("TW", "HK", "MO"):
        return "zh-TW"
    return code if code in STRINGS else "en"


# --------------------------------------------------------------------------
# The community list


def _get(url, limit, timeout):
    request = urllib.request.Request(
        url, headers={"User-Agent": f"{APP}/{VERSION}"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        blob = response.read(limit + 1)
    if len(blob) > limit:
        raise ValueError(f"{url} is larger than {limit} bytes")
    return blob


def _valid_entries(data):
    if not isinstance(data, list):
        return None
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        name, ip = item.get("name"), item.get("ip")
        if not (isinstance(name, str) and name.strip()
                and isinstance(ip, str) and ip.strip()):
            continue
        out.append(item)
    return out


def fetch_list(cache=LIST_CACHE, now=None, timeout=_LIST_TIMEOUT,
               getter=_get):
    """The community list: refreshed when the cache is stale, else cached.

    Never raises. A failed refresh keeps the last list; with none ever
    downloaded the result is empty and the All section says so.
    """
    now = time.time() if now is None else now
    path = Path(cache) / _LIST_FILE
    cached = None
    try:
        cached = _valid_entries(json.loads(path.read_text(encoding="utf-8")))
        fresh = now - path.stat().st_mtime < _LIST_TTL
    except (OSError, ValueError):
        fresh = False
    if cached is not None and fresh:
        return cached
    try:
        blob = getter(LIST_URL, _MAX_LIST_BYTES, timeout)
        entries = _valid_entries(json.loads(blob.decode("utf-8")))
        if not entries:
            raise ValueError("the server list is empty")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(blob)
        tmp.replace(path)
        return entries
    except (OSError, ValueError, urllib.error.URLError) as e:
        if cached is None:
            # Offline, the log said "…: <urlopen error [Errno -3] Temporary
            # failure in name resolution>" at every PLAY.
            why = unreachable(e, urllib.parse.urlsplit(LIST_URL).hostname)
            warn(f"The community server list could not be downloaded: "
                 f"{why or e}")
        else:
            try:  # retried at the next refresh window, not every launch
                path.touch()
            except OSError:
                pass
        return cached or []


def _slug(entry):
    raw = str(entry.get("id") or entry.get("name") or "")
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    return slug or "server"


def _image_dims(blob):
    """(width, height) of a PNG, GIF or JPEG, or None."""
    try:
        if blob.startswith(b"\x89PNG"):
            return struct.unpack(">II", blob[16:24])
        if blob.startswith(b"GIF8"):
            return struct.unpack("<HH", blob[6:10])
        if blob.startswith(b"\xff\xd8"):
            i = 2
            while i + 9 < len(blob):
                if blob[i] != 0xFF:
                    return None
                marker = blob[i + 1]
                size = struct.unpack(">H", blob[i + 2:i + 4])[0]
                if marker in (0xC0, 0xC1, 0xC2):
                    h, w = struct.unpack(">HH", blob[i + 5:i + 9])
                    return w, h
                i += 2 + size
    except struct.error:
        return None
    return None


def _image_kind(blob):
    for magic, ext in _IMAGE_TYPES.items():
        if blob.startswith(magic):
            return ext
    return None


def _image_allowed(url):
    parts = urllib.parse.urlsplit(str(url or ""))
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(
        host == h or host.endswith("." + h) for h in _IMAGE_HOSTS)


# A server's pictures, by the payload key the tab reads them under: its
# square logo, its wide cover and the list's old banner strip, each cached
# in its own folder.
ART = (("lg", "logo", "logos"), ("cv", "cover", "covers"),
       ("img", "image", "images"))
# And a few more pictures for its page, cached as <slug>-<n>.
GALLERY_DIR = "gallery"
_GALLERY_MAX = 4
# The wide cards drawn for the servers without a cover (bol.servercards).
CARD_DIR = "cards"
_ART_WORKERS = 8


def _image_url(entry, field="image"):
    url = entry.get(field) or ""
    return url if isinstance(url, str) and _image_allowed(url) else ""


def _art_of(entry):
    """(payload key, URL, folder, file stem) of each picture of one entry:
    logo, cover, banner, then its gallery as g0, g1..."""
    slug = _slug(entry)
    for key, field, sub in ART:
        url = _image_url(entry, field)
        if url:
            yield key, url, sub, slug
    urls = entry.get("gallery")
    n = 0
    for url in urls if isinstance(urls, list) else ():
        if n == _GALLERY_MAX:
            break
        if isinstance(url, str) and _image_allowed(url):
            yield f"g{n}", url, GALLERY_DIR, f"{slug}-{n}"
            n += 1


def _art_rank(key):
    """Logos first, then covers, banners, drawn cards and the galleries."""
    keys = [k for k, _f, _s in ART] + ["cd"]
    return keys.index(key) if key in keys else len(keys) + int(key[1:])


def cached_images(cache=LIST_CACHE, folder="images"):
    """{slug: Path} of the pictures of one kind already downloaded."""
    out = {}
    try:
        for p in (Path(cache) / folder).iterdir():
            if p.suffix in (".png", ".jpg", ".gif") and p.stat().st_size:
                out[p.stem] = p
    except OSError:
        pass
    return out


def download_images(entries, cache=LIST_CACHE, getter=_get, budget=None,
                    workers=1):
    """Fetch the logos, covers, banners and galleries not cached yet;
    returns how many were added.

    Runs off the launch path (see ``prefetch_images``). ``entries`` are
    served in their order, every logo before the first cover.
    """
    deadline = None if budget is None else time.monotonic() + budget
    have, todo = {}, queue.SimpleQueue()
    for _key, url, sub, stem in sorted(
            (item for entry in entries for item in _art_of(entry)),
            key=lambda item: _art_rank(item[0])):
        if sub not in have:
            have[sub] = set(cached_images(cache, sub))
        if stem not in have[sub]:
            have[sub].add(stem)
            todo.put((url, sub, stem))
    added = []

    def work():
        while deadline is None or time.monotonic() <= deadline:
            try:
                url, sub, stem = todo.get_nowait()
            except queue.Empty:
                return
            folder = Path(cache) / sub
            try:
                blob = getter(url, _MAX_IMAGE_BYTES, 10)
                ext = _image_kind(blob)
                if not ext or not _image_dims(blob):
                    continue
                folder.mkdir(parents=True, exist_ok=True)
                (folder / (stem + ext)).write_bytes(blob)
                added.append(stem)
            except (OSError, ValueError, urllib.error.URLError,
                    http.client.HTTPException):
                continue

    if workers <= 1:
        work()
    else:
        threads = [threading.Thread(target=work, name="bol-server-art",
                                    daemon=True)
                   for _ in range(min(workers, todo.qsize()))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    return len(added)


_OWN_CARD = re.compile(r"my-[0-9a-f]{10}-")


def _own_slug(name):
    """What stands for the slug of a server of the player's own."""
    return "my-" + hashlib.sha1(
        name.encode("utf-8", "replace")).hexdigest()[:10]


def own_entries(mine):
    """The player's own servers as entries, for a card with their name."""
    return [{"id": _own_slug(name), "name": name,
             "ip": key.rpartition(":")[0]}
            for key, name in (mine or {}).items()]


def _cards_of(entries, cache):
    """(slug, name, logo or None, card's file stem) of each server whose
    wide picture has to be drawn: those without a cover."""
    logos = cached_images(cache, "logos")
    covers = cached_images(cache, "covers")
    for e in entries:
        slug = _slug(e)
        if slug not in covers:
            logo = logos.get(slug)
            yield slug, e["name"], logo, servercards.stem(
                slug, e["name"], logo)


def draw_cards(entries, cache=LIST_CACHE, hbui=None):
    """Draw the cards still missing; returns how many were.

    ``hbui`` is an installed game's page folder, whose landscapes and font
    the cards without a logo are made of: without it they wait.
    """
    folder = Path(cache) / CARD_DIR
    have, wanted = set(cached_images(cache, CARD_DIR)), set()
    names, drawn = None, 0
    for _slug_, name, logo, stem in _cards_of(entries, cache):
        wanted.add(stem)
        if stem in have:
            continue
        dst = folder / (stem + ".jpg")
        try:
            if logo is not None:
                drawn += servercards.draw_logo(logo, dst)
            elif hbui is not None:
                if names is None:
                    names = servercards.Names(
                        [Path(hbui) / p for p in stock_pictures(hbui)],
                        Path(hbui) / "fonts")
                drawn += names.draw(name, dst)
        except OSError:  # a full disk: the page does without
            break
    # The ones a new logo or name replaced. The player's own servers are
    # only judged when they are among ``entries``.
    own = any(_OWN_CARD.match(stem) for stem in wanted)
    for stem, path in cached_images(cache, CARD_DIR).items():
        if stem not in wanted and (own or not _OWN_CARD.match(stem)):
            try:
                path.unlink()
            except OSError:
                pass
    return drawn


# One at a time: the launcher's window and PLAY may both ask for it.
_ART_LOCK = threading.Lock()


def _most_played_first(entries, cache):
    status = cached_status(cache) or {}
    return sorted(entries, key=lambda e: -(status.get(_target_key(
        e["ip"], e.get("port") or 19132)) or {"o": 0})["o"])


def prefetch_images(entries, cache=LIST_CACHE, hbui=None, on_done=None):
    """Download then draw the missing pictures in a daemon thread, the most
    played servers' first, then ``on_done()`` if there were any. Never in
    PLAY's way."""
    def run():
        with _ART_LOCK:
            new = download_images(_most_played_first(entries, cache), cache,
                                  workers=_ART_WORKERS)
            new += draw_cards(entries, cache, hbui)
        if new and on_done is not None:
            try:
                on_done()
            except Exception as e:  # cosmetic: they show next launch
                warn(f"Could not show the servers' new pictures: {e}")
    t = threading.Thread(target=run, name="bol-server-art", daemon=True)
    t.start()
    return t


def _installed_hbui():
    """The page folder of an installed game, the newest, or None."""
    try:
        found = sorted(GAMES.glob("*/*/data/gui/dist/hbui"))
    except OSError:
        return None
    return found[-1] if found else None


def warm_up(settings, cache=LIST_CACHE):
    """What the page needs, fetched while the launcher is open.

    The game reads its page a few seconds after PLAY: on a first launch the
    list's pictures and counts could not be there in time, and every server
    showed one of the game's landscapes.
    """
    def run():
        entries = fetch_list(cache)
        if not entries:
            return
        if cached_status(cache) is None:
            refresh_status(ping_targets(entries), cache=cache).join()
        prefetch_images(entries, cache, _installed_hbui()).join()
    if not enabled(settings):
        return None
    t = threading.Thread(target=run, name="bol-server-warm-up", daemon=True)
    t.start()
    return t


# --------------------------------------------------------------------------
# Who is online: the RakNet "unconnected ping" every Bedrock server answers
# (the game's own LAN and server-list pings), sent once per launch.

_RAKNET_MAGIC = bytes.fromhex("00ffff00fefefefefdfdfdfd12345678")
_STATUS_FILE = "status.json"
_STATUS_TTL = 24 * 3600
_PING_TIMEOUT = 2.5
_RESOLVE_WORKERS = 48
# Asking the servers that no longer answer that ping (see join_status).
_JOIN_PATH = "/v1/join"
_JOIN_TIMEOUT = 3
_JOIN_BUDGET = 9
_JOIN_WORKERS = 64
_MAX_STATUS_BYTES = 16 << 10


def _target_key(host, port):
    return f"{str(host).strip().lower()}:{int(port)}"


def _ping_packet(stamp):
    return (b"\x01" + struct.pack(">q", stamp) + _RAKNET_MAGIC
            + struct.pack(">q", 0x424F4C))


def parse_pong(blob):
    """{"o": online, "m": max} from an unconnected pong, or None."""
    if len(blob) < 35 or blob[0] != 0x1C or blob[17:33] != _RAKNET_MAGIC:
        return None
    size = struct.unpack(">H", blob[33:35])[0]
    fields = blob[35:35 + size].decode("utf-8", "replace").split(";")
    if len(fields) < 6 or fields[0] not in ("MCPE", "MCEE"):
        return None
    try:
        online, most = int(fields[4]), int(fields[5])
    except ValueError:
        return None
    if online < 0 or most < 0:
        return None
    return {"o": online, "m": most}


def _resolve(host):
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_INET,
                                   socket.SOCK_DGRAM)
    except (OSError, UnicodeError):
        return None
    return infos[0][4][0] if infos else None


def _ask_all(items, ask, budget, workers, name):
    """{item: ask(item)} for the items answered within ``budget`` seconds,
    asked in their order. An ``ask`` that fails answers None.

    Daemon threads, not a pool: a pool's are waited for when the launcher
    quits, and a name that never resolves has no timeout of its own.
    """
    items = list(items)
    todo, done = queue.SimpleQueue(), queue.SimpleQueue()
    for item in items:
        todo.put(item)
    deadline = time.monotonic() + budget

    def work():
        while time.monotonic() < deadline:
            try:
                item = todo.get_nowait()
            except queue.Empty:
                return
            try:
                answer = ask(item)
            except Exception:  # one server's odd answer is only its own
                answer = None
            done.put((item, answer))

    for _ in range(min(workers, len(items))):
        threading.Thread(target=work, name=name, daemon=True).start()
    out = {}
    while len(out) < len(items):
        try:
            item, answer = done.get(
                timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            break
        out[item] = answer
    return out


def ping_servers(targets, timeout=_PING_TIMEOUT, resolve=_resolve,
                 sock=None):
    """{"host:port": {"o", "m"}} for every target that answered in time.

    ``targets`` is an iterable of (host, port). One UDP socket, one packet
    per server; names are resolved in parallel first. Never raises: no
    network means an empty answer.
    """
    targets = {(_target_key(h, p), str(h).strip().lower(), int(p))
               for h, p in targets}
    if not targets:
        return {}
    deadline = time.monotonic() + timeout
    hosts = sorted({h for _, h, _ in targets})
    found = _ask_all(hosts, resolve, max(0.1, timeout * 0.6),
                     _RESOLVE_WORKERS, "bol-resolve")
    addresses = {}
    for key, host, port in targets:
        ip = found.get(host)
        if ip:
            addresses.setdefault((ip, port), []).append(key)
    out = {}
    own = sock is None
    try:
        if own:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        packet = _ping_packet(int(time.monotonic() * 1000))
        for address in addresses:
            try:
                sock.sendto(packet, address)
            except OSError:
                continue
        import select
        while len(out) < len(targets):
            left = deadline - time.monotonic()
            if left <= 0:
                break
            ready, _, _ = select.select([sock], [], [], left)
            if not ready:
                break
            try:
                blob, address = sock.recvfrom(2048)
            except OSError:
                continue
            pong = parse_pong(blob)
            if pong:
                for key in addresses.get((address[0], address[1]), ()):
                    out[key] = pong
    except OSError:
        pass
    finally:
        if own and sock is not None:
            sock.close()
    return out


def parse_join(blob):
    """{"o": online, "m": max} from a server's /v1/join answer, or None."""
    try:
        data = json.loads(blob)
        online, most = int(data["players"]), int(data.get("maxPlayers") or 0)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if online < 0 or most < 0:
        return None
    return {"o": online, "m": most}


def _ask_join(host, port, timeout=_JOIN_TIMEOUT):
    """One server's /v1/join answer, or None.

    The certificate is the server's own, never one an authority signed, so
    it is not checked: nothing is sent, and all that is read is a number of
    players. Some servers only speak plain HTTP there.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    for secure in (True, False):
        conn = (http.client.HTTPSConnection(host, port, timeout=timeout,
                                            context=context) if secure
                else http.client.HTTPConnection(host, port, timeout=timeout))
        try:
            conn.request("GET", _JOIN_PATH,
                         headers={"User-Agent": "BedrockOnLinux"})
            answer = conn.getresponse()
            if answer.status != 200:
                return None
            blob, until = b"", time.monotonic() + timeout
            while len(blob) < _MAX_STATUS_BYTES and time.monotonic() < until:
                part = answer.read1(_MAX_STATUS_BYTES)
                if not part:
                    break
                blob += part
            return parse_join(blob)
        except (socket.timeout, socket.gaierror, ConnectionRefusedError):
            return None  # nobody there: not asked twice
        except (OSError, http.client.HTTPException, UnicodeError):
            continue
        finally:
            conn.close()
    return None


def join_status(targets, budget=_JOIN_BUDGET, ask=_ask_join,
                workers=_JOIN_WORKERS):
    """The same answers as ``ping_servers``, from the servers' own page.

    Since 1.26.60 a server may speak NetherNet only: it no longer answers
    the RakNet ping, and the game reads its players from
    ``https://<host>:<port>/v1/join``. More than half of the list is in
    that case, Linesia among them. ``targets`` are asked in their order, as
    many as ``budget`` seconds allow. Never raises.
    """
    keys = {}
    for host, port in targets:
        address = str(host).strip().lower(), int(port)
        keys.setdefault(address, _target_key(host, port))
    got = _ask_all(keys, lambda address: ask(*address), budget, workers,
                   "bol-server-status")
    return {keys[address]: live for address, live in got.items() if live}


def ping_targets(entries, mine=None, first=()):
    """Every (host, port) to ask: ``first``, the list's, the player's."""
    out = [(str(h).strip(), int(p)) for h, p in first]
    for e in entries:
        try:
            out.append((str(e["ip"]).strip(), int(e.get("port") or 19132)))
        except (KeyError, TypeError, ValueError):
            continue
    for key in mine or {}:
        host, _, port = key.rpartition(":")
        if host and port.isdigit():
            out.append((host, int(port)))
    return out


def cached_status(cache=LIST_CACHE, now=None):
    """The last ping's answers, or None when there is none from today."""
    now = time.time() if now is None else now
    try:
        data = json.loads((Path(cache) / _STATUS_FILE).read_text("utf-8"))
        if now - float(data["t"]) > _STATUS_TTL:
            return None
        status = data["s"]
        return status if isinstance(status, dict) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_status(status, cache=LIST_CACHE, now=None):
    path = Path(cache) / _STATUS_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"t": time.time() if now is None else now,
                                   "s": status}), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def refresh_status(targets, on_done=None, cache=LIST_CACHE):
    """Ping in a daemon thread, save the answers, then ``on_done(status)``.

    PLAY never waits on it: the game takes far longer to reach its menu than
    the ping takes, and ``on_done`` rewrites the bundle's first line in time
    in the usual case. Otherwise the counts saved here show next launch.
    """
    targets = list(targets)

    def run():
        status = ping_servers(targets)
        silent = [t for t in targets if _target_key(*t) not in status]
        if silent:
            # Asked a second time meanwhile: a slow name or a lost packet
            # must not take the largest servers off the top of the page.
            again = {}
            retry = threading.Thread(
                target=lambda: again.update(ping_servers(silent)),
                name="bol-server-ping", daemon=True)
            retry.start()
            status.update(join_status(silent))
            retry.join()
            status.update(again)
        if not status:  # offline: keep the last counts rather than none
            return
        last = cached_status(cache) or {}
        if len(status) < len(last) // 2:
            # Far fewer answers than last time: this round lost them (a
            # swapping machine, a flaky link), half the servers did not go
            # down. The silent ones keep their last counts.
            status = dict(last, **status)
        else:
            # Silent once is not down yet ("x"); silent twice is.
            status = dict({key: dict(live, x=1) for key, live in last.items()
                           if not live.get("x")}, **status)
        save_status(status, cache)
        if on_done is not None:
            try:
                on_done(status)
            except Exception as e:  # cosmetic: a stale count at worst
                warn(f"Could not show the live player counts: {e}")
    t = threading.Thread(target=run, name="bol-server-ping", daemon=True)
    t.start()
    return t


# --------------------------------------------------------------------------
# The player's own list, which the game hands the UI by name only: its
# addresses tell which catalogue servers the player already has.

def player_servers(data_dirs):
    """{"host:port": name} from every ``external_servers.txt`` given."""
    out = {}
    for folder in data_dirs:
        try:
            text = (Path(folder) / "external_servers.txt").read_text(
                encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            # id:name:host:port:timestamp -- a name may hold colons.
            parts = line.strip().split(":")
            if len(parts) < 5 or not parts[-2].isdigit():
                continue
            name = ":".join(parts[1:-3]).strip()
            host = parts[-3].strip()
            if name and host:
                out[_target_key(host, parts[-2])] = name
    return out


# --------------------------------------------------------------------------
# What the injected tab reads


def _language_name(code, ui):
    for names in (LANGUAGE_NAMES.get(ui, {}), LANGUAGE_NAMES["en"]):
        name = names.get(code) or names.get(code.split("-")[0])
        if name:
            return name
    return code.upper()


def _language_in_sentence(name, ui):
    # "Most played in French", but "Les plus joués en français".
    return name.lower() if ui in serverbrowser_i18n.LOWER_IN_SENTENCE \
        else name


# Each picture's height, in % of its width, under its own key.
_RATIO_KEYS = {"img": "ih", "lg": "lh", "cv": "ch"}


def build_payload(entries, *, on=True, ui="en", images=None,
                  partner_hosts=(), status=None, mine=None, partners=(),
                  stock=()):
    """The ``__bolServerBrowser`` object: settings, strings, servers.

    ``images`` maps a server's slug to its pictures (``install_images``):
    by payload key, the asset name each was copied under and its height as
    a percentage of its width. ``status`` is
    ``ping_servers``' answer ({"host:port": {"o", "m"}}), None when no ping
    ran: then nobody is shown offline. ``mine`` maps the player's own
    servers' "host:port" to the name they gave them. ``partners`` are
    BedrockOnLinux's partner servers as the page shows them, in their own
    box and on their own page (``branding.browser_partners``). ``stock``
    are the game's own pictures, one shown for each server that has none
    (``stock_pictures``).
    """
    images = images or {}
    total = len(entries) or 1
    counts = {}
    for e in entries:
        for tag in e.get("tags") or ():
            if isinstance(tag, str) and tag.strip():
                counts[tag.strip()] = counts.get(tag.strip(), 0) + 1
    noise = {t for t, n in counts.items()
             if n / total >= _UBIQUITOUS_TAG and total >= 20}
    partner_hosts = {h.lower() for h in partner_hosts}
    servers, langs, seen = [], {}, set()
    for e in entries:
        slug = _slug(e)
        if slug in seen:
            continue
        seen.add(slug)
        try:
            port = int(e.get("port") or 19132)
        except (TypeError, ValueError):
            port = 19132
        lang = str(e.get("lang") or "")
        tags = [t.strip() for t in e.get("tags") or ()
                if isinstance(t, str) and t.strip()
                and t.strip() not in noise]
        desc = str(e.get("description") or "").strip()
        if len(desc) > _DESCRIPTION_CHARS:
            desc = desc[:_DESCRIPTION_CHARS].rstrip() + "…"
        s = {"i": "bol-" + slug, "n": str(e["name"]).strip(),
             "a": str(e["ip"]).strip(), "p": port, "l": lang,
             "d": desc, "t": tags}
        if lang:
            s["ln"] = _language_name(lang, ui)
            langs[lang] = langs.get(lang, 0) + 1
        for key, field in (("c", "country"), ("v", "version")):
            if e.get(field):
                s[key] = str(e[field]).strip()
        for key, field in (("w", "website"), ("dc", "discord")):
            url = str(e.get(field) or "").strip()
            if url.startswith(("https://", "http://")):
                s[key] = url
        for key, (name, ratio) in sorted(images.get(slug, {}).items(),
                                         key=lambda kv: _art_rank(kv[0])):
            if key in _RATIO_KEYS:
                s[key], s[_RATIO_KEYS[key]] = name, ratio
            elif key == "cd":
                s[key] = name
            else:
                s.setdefault("gl", []).append([name, ratio])
        if s["a"].lower() in partner_hosts:
            s["pt"] = 1
        if status is not None:
            live = status.get(_target_key(s["a"], port))
            if live:
                s["on"], s["mx"] = live["o"], live["m"]
            else:
                s["off"] = 1
        servers.append(s)
    # The partners' players, and the players and card of the player's own
    # servers by the name the game gives them (it hands out no address).
    asked = status or {}
    partners = [dict(p, **({"on": live["o"], "mx": live["m"]} if live else {}))
                for p, live in ((p, asked.get(_target_key(p["a"], p["p"])))
                                for p in partners)]
    own = {}
    for key, name in (mine or {}).items():
        told = own.setdefault(name.lower(), {})
        if key in asked:
            told["on"] = asked[key]["o"]
        card = images.get(_own_slug(name), {}).get("cd")
        if card:
            told["cd"] = card[0]
    cats = sorted(((t, n) for t, n in counts.items()
                   if t not in noise and n >= _MIN_CATEGORY),
                  key=lambda c: (-c[1], c[0].lower()))
    lang_list = sorted(langs.items(), key=lambda c: (-c[1], c[0]))
    strings = dict(STRINGS["en"])
    strings.update(STRINGS.get(ui, {}))
    return {
        "on": bool(on),
        "ui": ui,
        "strings": strings,
        "servers": servers,
        "cats": [[t, n] for t, n in cats],
        "langs": [[c, n, _language_name(c, ui),
                   _language_in_sentence(_language_name(c, ui), ui)]
                  for c, n in lang_list],
        # Every language's text too: the tab follows the game's language
        # as the player changes it, without waiting for the next launch.
        "i18n": STRINGS,
        "names": {u: {c: _language_name(c, u) for c, _ in lang_list}
                  for u in STRINGS},
        "lower": sorted(serverbrowser_i18n.LOWER_IN_SENTENCE),
        "mine": dict(mine or {}),
        "own": own,
        "pinged": status is not None,
        "partners": partners,
        "stock": list(stock),
    }


def runtime_line(payload):
    """One line of JavaScript defining the global; no newline inside."""
    text = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    # Inside a <script>-less bundle "</" is harmless, but U+2028/9 and a
    # stray newline are not: ensure_ascii escapes both.
    return "var " + GLOBAL + "=" + text + ";"


def rewrite_runtime(js, payload):
    """Swap the global on a patched bundle's first line; True if done.

    Written to a temporary file and renamed over the bundle, so the game
    reading it at that moment sees the old file or the new one, whole.
    """
    js = Path(js)
    try:
        data = js.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    head, sep, body = data.partition("\n")
    at = head.find("var " + GLOBAL + "=")
    if at == -1 or MARK not in body:
        return False
    new = head[:at] + runtime_line(payload) + sep + body
    if new == data:
        return True
    try:
        tmp = js.with_name(js.name + ".bol-tmp")
        tmp.write_text(new, encoding="utf-8")
        tmp.replace(js)
    except OSError:
        return False
    return True


def stock_pictures(hbui):
    """The game's own landscapes, for servers without a picture: their
    asset paths in this build (its 16:9 screenshots, then its menu
    background), or []."""
    assets = Path(hbui) / "assets"
    out = []
    for pattern in ("screenshot_*.jpg", "world-preview-default-*.jpg",
                    "background-main-*.png"):
        try:
            out += ["assets/" + p.name for p in sorted(assets.glob(pattern))]
        except OSError:
            pass
    return out


def install_images(hbui, entries, cache=LIST_CACHE):
    """Copy the cached pictures into one game's HBUI assets.

    Returns the ``images`` mapping ``build_payload`` takes: {slug: {key:
    (asset, height %)}}, the gallery under g0, g1... A picture that cannot
    be read or copied is simply not shown. The drawn cards come as "cd".
    """
    assets = Path(hbui) / "assets"
    out, have = {}, {}
    cards = cached_images(cache, CARD_DIR)
    for slug, _name, _logo, stem in _cards_of(entries, cache):
        src = cards.get(stem)
        if src is None:
            continue
        name = f"{_ASSET_PREFIX}cd-{stem}{src.suffix}"
        try:
            if not (assets / name).is_file():
                shutil.copyfile(src, assets / name)
        except OSError:
            continue
        out.setdefault(slug, {})["cd"] = ("assets/" + name, 56.25)
    for e in entries:
        slug = _slug(e)
        for key, _url, sub, stem in _art_of(e):
            if sub not in have:
                have[sub] = cached_images(cache, sub)
            src = have[sub].get(stem)
            if src is None:
                continue
            kind = ("" if key == "img"
                    else "gl-" if sub == GALLERY_DIR else key + "-")
            try:
                blob = src.read_bytes()
                dims = _image_dims(blob)
                if not dims or not dims[0]:
                    continue
                name = _ASSET_PREFIX + kind + stem + src.suffix
                dst = assets / name
                if not dst.is_file() or dst.stat().st_size != len(blob):
                    shutil.copyfile(src, dst)
            except OSError:
                continue
            out.setdefault(slug, {})[key] = (
                "assets/" + name, round(dims[1] * 100 / dims[0], 2))
    return out


# --------------------------------------------------------------------------
# The bundle patch

_N = r"[\w$]+"
# A hook as each bundler writes it: a bare name, or `(0,r.useX)`.
_HOOK = r"(?:\(0,[\w$]+\.[\w$]+\)|[\w$]+)"
_COMPONENT = r"(?:[\w$]+\.)?[\w$]+"


def _template():
    blob = pkgutil.get_data("bol", "hbui/serverbrowser.js")
    if not blob:
        raise OSError("bundled hbui/serverbrowser.js is missing")
    return blob.decode("utf-8")


def _one(pattern, text, group=1):
    m = re.search(pattern, text)
    return m.group(group) if m else None


def _skip_string(data, i):
    """Index just past the string literal opening at ``data[i]``."""
    quote = data[i]
    i += 1
    while i < len(data):
        c = data[i]
        if c == "\\":
            i += 2
            continue
        if c == quote:
            return i + 1
        if quote == "`" and data.startswith("${", i):
            i = _match(data, i + 1, "{", "}")
            continue
        i += 1
    return len(data)


def _match(data, i, opening, closing):
    """Index just past the bracket matching the one at ``data[i]``."""
    depth = 0
    while i < len(data):
        c = data[i]
        if c in "\"'`":
            i = _skip_string(data, i)
            continue
        if c == opening:
            depth += 1
        elif c == closing:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(data)


def _function_at(data, start):
    """The text of the function declaration starting at ``start``.

    Brackets are matched, skipping string and template literals; the
    minified UI code holds no regular expression literal with a brace.
    """
    params = data.find("(", start)
    if params == -1:
        return data[start:]
    body = data.find("{", _match(data, params, "(", ")"))
    if body == -1:
        return data[start:]
    return data[start:_match(data, body, "{", "}")]


def _function_named(data, name):
    """``(start, text)`` of ``function name(``, or ``(None, None)``."""
    m = re.search(r"function " + re.escape(name) + r"\(", data)
    if not m:
        return None, None
    return m.start(), _function_at(data, m.start())


_TAB = re.compile(
    r"function (" + _N + r")\(\{routePrefix:" + _N + r'="/play",'
    r"showFeaturedServers:")
_TAB_ANCHOR = re.compile(
    r"(" + _N + r")\.createElement\((" + _N + r"),\{containerRef:" + _N
    + r",delegateFocusByAlias:(" + _N + r")\.SERVER_SIDE_MENU,"
    r"delegateFocusFromMemory:!0\}")


def _facet_def(data, name):
    return _one(r"(" + _N + r")=" + _HOOK + r'\("vanilla\.' + name + r'"\)',
                data)


def _tab_start(data):
    """Where the vanilla tab's function starts, or None."""
    anchor = _TAB_ANCHOR.search(data)
    if not anchor:
        return None
    tab = None
    for m in _TAB.finditer(data, 0, anchor.start()):
        tab = m
    if tab is None:
        return None
    if anchor.start() > tab.start() + len(_function_at(data, tab.start())):
        return None
    return tab.start()


def _discover(data):
    """{placeholder: minified name} for this bundle, or None.

    The names come from the vanilla tab (the player's lists, the details
    and join facets, the hooks that read them) and from the game's own
    forms and second Servers tab (text field, buttons, text). Also returns
    where the vanilla tab starts, which is where the code goes, as
    ``_tab_start``.
    """
    start = _tab_start(data)
    if start is None:
        return None
    anchor = _TAB_ANCHOR.search(data)
    tab_text = _function_at(data, start)
    R = re.escape(anchor.group(1))
    names = {"R": anchor.group(1)}
    ce = R + r"\.createElement\("
    side = _one(ce + r"(" + _N + r"),\{loading:" + _N + r",routePrefix:"
                + _N + r",showFeaturedServers:", tab_text)
    names["UFM"] = _one(r"=(" + _HOOK + r")\(\(?" + _N + r"=>" + _N
                        + r"\.fetchThirdPartyWorldsTaskState", tab_text)
    names["UFC"] = _one(r"=(" + _HOOK + r")\(\(?" + _N + r"=>\(" + _N + ","
                        + _N + r"\)=>\{" + _N + r"\.loadNetworkWorldDetails",
                        tab_text)
    m = re.search(r"===(" + _N + r")\((" + _N + r")\.External\)\?", tab_text)
    names["JU"], names["KD"] = (m.group(1), m.group(2)) if m else (None, None)
    names["EXT"] = _facet_def(data, "externalServerWorldList")
    names["TP"] = _facet_def(data, "thirdPartyWorldList")
    names["DET"] = _facet_def(data, "networkWorldDetails")
    names["JOINER"] = _facet_def(data, "networkWorldJoiner")
    names["NOTIF"] = _facet_def(data, "notificationOptions")
    if names["EXT"]:
        names["USF"] = _one(r"=(" + _HOOK + r")\(" + re.escape(names["EXT"])
                            + r"\)", tab_text)
    names["UNWRAP"] = _one(ce + r"(" + _COMPONENT + r"),\{data:" + _N
                           + r"\},\(?" + _N + r"=>\{switch\(" + _N
                           + r'\)\{case"banned"', data)
    _, side_text = _function_named(data, side) if side else (None, None)
    if side_text:
        names["BUTTON"] = _one(ce + r"(" + _N + r"),\{onClick:" + _N
                               + r",Icon:" + _N + r"\.Plus,inputLegend:",
                               side_text)
        router_var = _one(r"(" + _N + r")\.push\(`\$\{" + _N
                          + r"\}/servers/add`\)", side_text)
        if router_var:
            names["ROUTER"] = _one(r"[,{]" + re.escape(router_var) + r"=("
                                   + _N + r")\(\)[,;]", side_text)
    # The add-server form's text field and the facet state hook it uses.
    field = re.search(ce + r"(" + _N + r"),\{label:" + _N
                      + r'\("\.serverNameLabel"\),value:(' + _N + r")",
                      data)
    if field:
        names["TEXTFIELD"] = field.group(1)
        before = data[max(0, field.start() - 20000):field.start()]
        states = re.findall(r"\[" + re.escape(field.group(2)) + r","
                            + _N + r"\]=(" + _HOOK + r")\(", before)
        names["UFS"] = states[-1] if states else None
    # The world form's dropdown, the second tab's banner title (the game's
    # text) and its spacing.
    names["DROPDOWN"] = _one(ce + r"(" + _N + r"),\{label:" + _N
                             + r'\("\.generatorTypeLabel"\),options:', data)
    names["TEXT"] = _one(ce + r"(" + _N + r'),\{type:"header3",'
                         r'variant:"stronger"\}', data)
    names["SPACER"] = _one(ce + r"(" + _N + r"),\{size:7\}\)", data)
    # Optional. The hook for the window's size class ("narrow" puts the
    # search bar's buttons under the field), and the context the game's
    # translations read the current locale from ("fr_FR"), so the page
    # changes language with the game.
    names["SIZE"] = _one(r"function " + _N + r"\(\)\{const " + _N + r"=("
                         + _N + r')\(\),[^{}]{0,120}?"mc-servers-tab-layout-id"',
                         data)
    names["LOCALE"] = _one(r"[,;{ ](" + _N + r")=(?:\(0,[\w$]+\.createContext"
                           r"\)|[\w$]+\.createContext)\(\{translationPrefix:"
                           r"\"hbui\"", data)
    # The hook telling a page whether it is the one on screen: the game keeps
    # the pages behind it alive.
    names["SHOWN"] = _one(r"\]\.(?:pathname|hash):" + _N + r",\[\],\["
                          + _HOOK + r"\(" + _N + r"\),(" + _N + r")\(\)\]\)",
                          data)
    # The game's own layout and block hooks, to keep Microsoft's banners and
    # lists on the page: both, or neither.
    layout = _one(r"function (" + _N + r")\((" + _N + r")\)\{const " + _N
                  + r"=\(\(?" + _N + r"\)?=>" + _N
                  + r'\("vanilla\.menus\.layoutQuery",', data)
    block = _one(r"const (" + _N + r")=\(?(" + _N + r")\)?=>" + _N
                 + r'\("vanilla\.menus\.fabQuery",\2\)', data)
    if layout and block:
        names["LAYOUT"], names["BLOCK"] = layout, block
    # What a server page's news section is made of, for the "Description"
    # one: all of it, or the page keeps the line the game shows.
    news = re.search(
        r"\{title:" + _N + r"\}\)," + ce + _N + r",\{size:1\}\)," + ce + r"("
        + _N + r"),\{className:(\"[^\"]+\"),classNameFocused:(" + _N
        + r"),narrationText:" + _N + r",inputLegend:!1\}," + ce + _N
        + r',\{type:"header5B".{0,300}?' + ce + r"(" + _N
        + r"),\{interactive:!1\}", data)
    heading = re.search(ce + r"(" + _N + r"),\{title:" + _N + r"\}\)," + ce
                        + _N + r",\{size:1\}\)," + ce + r"\Z",
                        data[max(0, news.start(1) - 200):news.start(1)]) \
        if news else None
    translate = _one(r"\{t:" + _N + r"\}=(" + _HOOK
                     + r')\("PlayScreen\.serverTab"\)', data)
    if heading and translate and len(re.findall(_ABOUT, data)) == 1:
        names.update(ABOUT="true", TRANSLATE=translate,
                     HEADING=heading.group(1), FOCUS=news.group(1),
                     FOCUSCLASS=news.group(2), FOCUSED=news.group(3),
                     OUTLINE=news.group(4))
    if not all(names.get(k) for k in _PLACEHOLDERS):
        return None
    names["_tab_start"] = start
    return names


_PLACEHOLDERS = (
    "R", "UFM", "UFC", "JU", "KD", "EXT", "TP", "DET", "JOINER", "NOTIF",
    "USF", "UNWRAP", "BUTTON", "ROUTER", "TEXTFIELD", "UFS", "DROPDOWN",
    "TEXT", "SPACER",
)
# The optional names and their stand-ins.
_OPTIONAL_DEFAULTS = {"SIZE": "bol_wide", "LOCALE": "null", "SHOWN": "null",
                      "LAYOUT": "null", "BLOCK": "null", "ABOUT": "false",
                      "TRANSLATE": "null", "HEADING": "null", "FOCUS": "null",
                      "FOCUSCLASS": "null", "FOCUSED": "null",
                      "OUTLINE": "null"}
# A server's page in the builds that cut its description after a line: the
# "Description" section goes above its news.
_ABOUT = (r"(\.createElement\(" + _N + r",\{experiencePdpFacet:(" + _N
          + r"),experienceIdFacet:" + _N + r"\}\),(" + _N
          + r")\.createElement\(" + _N + r",\{size:7\}\),)(?=\3\.createElement"
          r"\(" + _N + r",\{experiencePdpFacet:\2\}\))")


# The game's second Servers tab, which draws the page (see the module's
# docstring): each edit as (name, pattern, replacement). The pattern must
# match exactly once; a name ending in "?" is optional.
_HOOKS = (
    # The tab draws its second version whenever the page is on.
    ("tab", r'(\("mc-servers-tab-v2"\);return ' + _N + r"\.createElement\("
     + _COMPONENT + r",\{data:" + _N + r"\},\(?" + _N + r"=>)(" + _N + r")\?",
     r"\1(bol_full()||\2)?"),
    # Its layout is ours, drawn with our blocks beside the game's.
    ("layout", r'(\("mc-servers-tab-layout-id"\).{0,200}?\{fabIds:' + _N
     + r",isLoading:" + _N + r",hasError:" + _N + r"\}=" + _N + r"\()("
     + _N + r"(?:\|\|" + _N + r")?)\)", r"\1bol_on()?bol_hubOf(\2):\2)"),
    ("registry", r'(\("mc-servers-tab-layout-id"\),' + _N + r"\).{0,900}?"
     r"\.createElement\(" + _N + r",\{fabIds:" + _N + r",registry:)(" + _N
     + r")\}\)", r"\1bol_on()?bol_registry(\2):\2})"),
    # The layout, block and picture hooks answer ours from here.
    ("layout hook", r"(function " + _N + r"\((" + _N + r")\)\{)(const " + _N
     + r"=\(\(?" + _N + r"\)?=>" + _N + r'\("vanilla\.menus\.layoutQuery",)',
     r"\1if(bol_on()&&bol_is(\2))return bol_layout(\2);\3"),
    ("block hook", r"(const " + _N + r"=\(?(" + _N + r")\)?=>)(" + _N
     + r'\("vanilla\.menus\.fabQuery",\2\))',
     r"\1bol_on()&&bol_is(\2)?bol_fab(\2):\3"),
    ("picture hook", r"(" + _N + r')\("vanilla\.menus\.imageQuery",('
     + _N + r")\)", r'bol_still(\2,\1("vanilla.menus.imageQuery",'
     r'bol_img(\2)!=null?"":\2))'),
    # A card opens our server page, a banner's Play and the page's join.
    ("card", r"(\(?(" + _N + r")\)?=>\(\)=>\{)(const " + _N + r"=(?:function\("
     + _N + r"\)\{var " + _N + r";const " + _N + r"=null===\(" + _N + r"="
     + _N + r"\.linksTo\)|" + _N + r"\(\2\);null!=" + _N + r"&&\(" + _N
     + r'\(\{button:"SelectExperience"))', r"\1if(bol_tap(\2))return;\3"),
    ("banner", r"(\(?(" + _N + r")\)?=>\(\)=>\{)(" + _N + r'\(\{button:'
     r'"SelectExperience",screen:"ServerTab",details:\{ExperienceId:\2\.'
     r"experienceId,ExperienceName:\2\.title\.value\}\}\)," + _N
     + r"\.push\(`/join-experience/\$\{\2\.experienceId\}`\))",
     r"\1if(bol_tap(\2,1))return;\3"),
    ("page", r"(\.createElement\(" + _N + r",\{layoutId:(" + _N
     + r"),experienceIdFacet:" + _N + r",onPlay:)(" + _N + r")\}\)",
     r"\1bol_pdpPlay(\2,\3)})"),
    # A partner's landscape is the launcher's file: the game has no color to
    # give for it.
    ("backdrop?", r'(\("vanilla\.menus\.imageBackgroundColorQuery",)('
     + _N + r")\)", r"\1bol_tint(\2))"),
    # A server's page shows its description a paragraph at a time.
    ("about?", r'(\.experiencePdp\},.{0,4000}?\("\.ServerDescription\.title"'
     r"\)\)," + _N + r"\.createElement\(" + _N + r",\{size:2\}\),)(" + _N
     + r")\.createElement\((" + _N + r"),null,(" + _N + r")\)",
     r"\1bol_on()?\2.createElement(bol_Paras,{text:\4,as:\3})"
     r":\2.createElement(\3,null,\4)"),
    ("about section?", _ABOUT,
     r"\1bol_about&&\3.createElement(bol_About,{pdp:\2}),"),
    # The players a server's page shows, and no "nothing to show" notice
    # over a page that has plenty.
    ("players?", r"(" + _N + r")\.playerCounts\.find\(\(?(" + _N + r")\)?=>"
     r"\2\.experienceId===(" + _N + r")\)",
     r"bol_counts(\1.playerCounts,\3).find(\2=>\2.experienceId===\3)"),
    ("live players?", r"(" + _N + r'\("vanilla\.menus\.playerCountsQuery"\))',
     r"bol_pulse(\1)"),
    ("notice?", r'\|\|(' + _N + r')\?"content":"no-service-content"',
     r'||\1||bol_on()?"content":"no-service-content"'),
)


def _hook(data):
    """``data`` with every edit of ``_HOOKS`` made, or None."""
    for name, pattern, repl in _HOOKS:
        new, n = re.subn(pattern, repl, data, flags=re.S)
        if n == 1:
            data = new
        elif not name.endswith("?"):
            return None
    return data


def _render(template, names):
    # Comments go: the bundle is minified, and nobody reads it there.
    code = re.sub(r"(?m)^\s*//.*\n", "", template)
    return re.sub(r"__([A-Z]+)__",
                  lambda m: names.get(m.group(1))
                  or _OPTIONAL_DEFAULTS[m.group(1)], code)


def outdated(data):
    """Whether a bundle holds an earlier launcher's version of the page,
    which only the vanilla bundle can be patched afresh from. An earlier
    launcher run after this one adds its page next to this one's, so a
    bundle holding both is outdated too."""
    return any(mark in data for mark in _OLD_MARKS)


@functools.lru_cache(maxsize=1)
def _revision_line():
    """The line naming this launcher's version of the page's code."""
    code = _template() + repr(_HOOKS)
    return ('var bol_rev="'
            + hashlib.sha256(code.encode("utf-8")).hexdigest()[:16] + '";')


def stale(data):
    """Whether a bundle holds this page with another version's code: one
    that works, but that a fix made since has not reached."""
    try:
        return MARK in data and _revision_line() not in data
    except OSError:
        return False


def patch_body(data):
    """Add the page to a bundle body; ``(text, status)``.

    The status is "applied", "already", "missing" (no Servers tab in this
    bundle) or "lost" (this build's tab no longer matches, or an earlier
    version of the page is in it; left untouched). The game's second
    Servers tab draws the page while the global says the browser is on.
    """
    if outdated(data):
        return data, "lost"
    if MARK in data:
        return data, "already"
    if not _TAB_ANCHOR.search(data):
        return data, "missing"
    names = _discover(data)
    if not names:
        return data, "lost"
    try:
        code = _revision_line() + "\n" + _render(_template(), names)
    except (OSError, KeyError):
        return data, "lost"
    out = _hook(data)
    start = _tab_start(out) if out else None
    if start is None:
        return data, "lost"
    return out[:start] + code + out[start:], "applied"
