"""BedrockOnLinux's own touches on the game's menus.

Two of them, both applied to the installed game before every launch and both
best-effort -- neither may ever keep the game from starting:

* the yellow splash line under the title-screen logo reads from our own list
  of Linux jokes instead of Mojang's (``splashes.json``, a loose file), stays
  the game's own, or is not there at all, as the player chose in Settings;
* the partner servers this launcher ships with (see ``prefix.DEFAULT_SERVERS``)
  are shown in the Servers tab's "Featured Servers" section, with their icon,
  banner and description, instead of among the player's own servers.

Featured servers come from a Microsoft service the game queries at runtime,
so there is no list on disk to add one to. The partner is therefore still the
external server ``seed_default_servers`` writes -- which is what joining it
goes through -- and the HBUI bundle that draws the Servers tab is patched to
present that entry as a featured one.
"""

import json
import pkgutil
import re
import shutil
from pathlib import Path

from . import serverbrowser
from .log import ok, warn

# --------------------------------------------------------------------------
# Title-screen splashes

SPLASHES_REL = "data/resource_packs/vanilla/splashes.json"

# Where the yellow line comes from, there and in the launcher's own banner.
SPLASH_SETTING = "splash_text"
SPLASH_LINUX = "linux"          # LINUX_SPLASHES, unless the player chose
SPLASH_MINECRAFT = "minecraft"  # the game's own
SPLASH_NONE = "none"            # no line
SPLASH_CHOICES = (SPLASH_LINUX, SPLASH_MINECRAFT, SPLASH_NONE)

# Shown one at a time, at random, in yellow under the logo. Short: the game
# shrinks a long line rather than wrapping it.
LINUX_SPLASHES = (
    "Now on Linux!",
    "Bedrock on Linux!",
    "Tux approved!",
    "I use Arch, btw!",
    "sudo make me a sandwich!",
    "Works on my distro!",
    "Year of the Linux desktop!",
    "Wine not?",
    "Not an emulator!",
    "No Windows were harmed!",
    "rm -rf /creepers",
    "chmod +x fun.sh",
    "apt install diamonds",
    "pacman -S cobblestone",
    "Penguins > creepers!",
    "GNU/Minecraft!",
    "Free as in freedom!",
    "Compiled from source!",
    "Now with 100% more penguins!",
    "Runs on a potato with Debian!",
    "Wayland ready!",
    "Vulkan-powered!",
    "Ctrl+Alt+Mine!",
    "Mining in userspace!",
    "It's a kernel feature!",
    "Sent to /dev/null: lag",
    "Flatpak, AppImage or .deb?",
    "Have you tried rebooting?",
    "Open source vibes!",
    "Tux says hi!",
    "There's no place like ~",
    "Distro-hopping to the Nether!",
    "Root access to the End!",
    "Linesia on Linux!",
)

# Vanilla Minecraft regional greetings paired with the active launcher language.
LOCALE_SPLASHES = {
    "zh_CN": ("你好中国！",),
    "zh_TW": ("你好台灣！",),
    "ja": ("日本ハロー！",),
    "ru": ("Привет, Россия!",),
}


def launcher_splashes(lang=None) -> tuple[str, ...]:
    """Return the splash pool: vanilla greeting for ``lang`` + LINUX_SPLASHES."""
    return LOCALE_SPLASHES.get(lang or "", ()) + LINUX_SPLASHES

# Marks a splashes.json this launcher wrote, so a game update that ships a
# new one is noticed and the original it brings is kept as the backup.
_SPLASHES_MARK = "Bedrock on Linux!"

# The whole file, for a title screen without the line: what the resource packs
# that remove it ship. Leaving out the ``conditional`` sets matters, or the
# trial would still show one of its own.
_NO_SPLASHES = {"canMerge": False, "splashes": []}


def splash_choice(settings):
    """Which of ``SPLASH_CHOICES`` the player keeps next to the logo."""
    chosen = (settings or {}).get(SPLASH_SETTING)
    return chosen if chosen in SPLASH_CHOICES else SPLASH_LINUX


def _read_splashes(path):
    """A splashes.json with a list of lines in it, or None."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("splashes"),
                                                    list):
        return None
    return data


def _is_ours(data):
    """Whether this launcher wrote that splashes.json, not the game."""
    return data == _NO_SPLASHES or _SPLASHES_MARK in data["splashes"]


def apply_splashes(game_dir, choice=SPLASH_LINUX):
    """Make the title screen's yellow line what ``choice`` says.

    The game's own file is kept beside it as ``splashes.json.bol-orig``, which
    is what goes back when the game's lines are asked for. Its ``conditional``
    sets (the trial-mode lines) are carried over untouched into ours. Returns
    True when the file now holds what was asked for.
    """
    path = Path(game_dir) / SPLASHES_REL
    kept = path.with_name(path.name + ".bol-orig")
    data = _read_splashes(path)
    if data is None:
        return False
    ours = _is_ours(data)
    if choice == SPLASH_MINECRAFT:
        if not ours:
            return True
        if _read_splashes(kept) is None:
            warn("The game's own title-screen splashes are not beside the "
                 "file any more, so they cannot be put back.")
            return False
        new = None
    elif choice == SPLASH_NONE:
        new = _NO_SPLASHES
    else:
        new = dict(_kept_splashes(kept) if data == _NO_SPLASHES else data,
                   splashes=list(LINUX_SPLASHES))
    if new == data:
        return True
    try:
        if not ours:
            shutil.copy2(path, kept)
        tmp = path.with_name(path.name + ".bol-tmp")
        if new is None:
            shutil.copy2(kept, tmp)
        else:
            tmp.write_text(json.dumps(new, indent=2, ensure_ascii=False)
                           + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError as e:
        warn(f"Could not write the title-screen splashes: {e}")
        return False
    ok({SPLASH_MINECRAFT: "Title-screen splashes set back to the game's own",
        SPLASH_NONE: "Title-screen splash text hidden"}.get(
            choice, "Title-screen splashes set to the Linux ones"))
    return True


def game_splashes(game_dirs):
    """The yellow lines of the first of ``game_dirs`` that has any, as the
    game shipped them: () when none is installed."""
    for folder in game_dirs:
        if not folder:
            continue
        path = Path(folder) / SPLASHES_REL
        data = _read_splashes(path)
        if data is not None and _is_ours(data):
            data = _read_splashes(path.with_name(path.name + ".bol-orig"))
        # Without the colour codes, which only the game draws.
        lines = [re.sub("§.", "", line).strip()
                 for line in (data or {}).get("splashes", ())
                 if isinstance(line, str)]
        lines = tuple(line for line in lines if line)
        if lines:
            return lines
    return ()


def _kept_splashes(kept):
    """The game's own splashes.json from the copy beside it, {} without one."""
    try:
        data = json.loads(kept.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------
# Partner servers in "Featured Servers"

HBUI_REL = "data/gui/dist/hbui"

# One entry per partner. ``host`` is what identifies the server in its
# details (they carry the address); ``key`` what identifies it in the list,
# which carries only the name the player sees -- the one
# ``prefix.DEFAULT_SERVERS`` gave it, unless they renamed it.
PARTNERS = (
    {
        "key": "linesia",
        "host": "play.linesia.net",
        "port": 19132,
        "label": "Linesia",
        "message": "SKYFACTION",
        "description": (
            "Linesia is a French Minecraft Bedrock server: SkyFaction, "
            "Kitmap and PvP Faction, with islands, jobs, prestiges and "
            "events. Playable on PC, mobile and console.\n\n"
            "BedrockOnLinux partner server."),
        "news_title": "play.linesia.net · port 19132",
        "news": "Featured by BedrockOnLinux. Have fun, from Tux!",
        "icon": "linesia-icon.png",
        "banner": "linesia-banner.jpg",
        # The "Activities" cards of a featured server's page: square image,
        # title, subtitle, a few lines.
        "activities": (
            {
                "title": "SkyFaction",
                "subtitle": "Your island, your empire!",
                "description": (
                    "Start on your own island in the sky, grow it with your "
                    "faction and rise to the top of the leaderboard."),
                "image": "linesia-skyfaction.jpg",
            },
            {
                "title": "Warzone",
                "subtitle": "Fight for the map!",
                "description": (
                    "Team up, form alliances and take on rival factions in "
                    "epic PvP events: Domination, Nexus, Outpost and more!"),
                "image": "linesia-warzone.jpg",
            },
            {
                "title": "Industry",
                "subtitle": "Build your factory!",
                "description": (
                    "Wire up machines, sell the power you don't use, light "
                    "your base with neon and take off with a jetpack."),
                "image": "linesia-industry.jpg",
            },
            {
                "title": "The Great Sea",
                "subtitle": "Set sail!",
                "description": (
                    "Take your own boat across five seas, find the best "
                    "fishing spots and explore the island forests."),
                "image": "linesia-sea.jpg",
            },
        ),
        # The server browser's page in other game languages: description,
        # news, then each activity's subtitle and description, in order.
        "translations": {
            "fr": {
                "description": (
                    "Linesia est un serveur Minecraft Bedrock français : "
                    "SkyFaction, Kitmap et Faction PvP, avec des îles, des "
                    "métiers, des prestiges et des events. Jouable sur PC, "
                    "mobile et console.\n\n"
                    "Serveur partenaire de BedrockOnLinux."),
                "news": "Mis en avant par BedrockOnLinux. Bon jeu de la "
                        "part de Tux !",
                "activities": (
                    ("Ton île, ton empire !",
                     "Commence sur ta propre île dans le ciel, agrandis-la "
                     "avec ta faction et grimpe au sommet du classement."),
                    ("Bats-toi pour la carte !",
                     "Forme des alliances et affronte les factions rivales "
                     "dans des events PvP épiques : Domination, Nexus, "
                     "Outpost et plus encore !"),
                    ("Construis ton usine !",
                     "Branche tes machines, revends l'énergie en trop, "
                     "éclaire ta base aux néons et décolle en jetpack."),
                    ("Prends le large !",
                     "Traverse cinq mers sur ton propre bateau, trouve les "
                     "meilleurs coins de pêche et explore les forêts des "
                     "îles."),
                ),
            },
        },
    },
)


def _partner_images(partner):
    """Every bundled image one partner's tiles and pages show."""
    names = [partner["icon"], partner["banner"]]
    names += [a["image"] for a in partner.get("activities", ())]
    return list(dict.fromkeys(names))

_ASSET_PREFIX = "bol-partner-"

# Everything the patch adds sits behind this name, which is also how an
# already-patched bundle is recognised.
_PARTNER_MARK = "__bolPartnerList"

# A useFacetMap call as each bundler writes it: `(0,r.useFacetMap)(` up to
# 1.26.52, a bare imported name from 1.26.60 on -- in which case it also drops
# the parentheses around a lone arrow function (see fixups._HBUI_FACET_MAP).
_FM = r'(?:\(0,[\w$]+\.useFacetMap\)|[\w$]+)\(\(?'

# The Servers-tab side menu: the one component listing both featured and
# external servers. Every list-side edit stays inside it.
_SIDE_MENU = re.compile(
    r'function [\w$]+\(\{loading:\w+,routePrefix:\w+="/play",'
    r'showFeaturedServers:')
# The featured list, rebuilt as partners + Microsoft's featured servers. The
# selector gains the external-server facet as a second input.
_FEATURED_LIST = re.compile(
    r'(?P<fm>' + _FM + r')e=>(?P<body>Array\.from\(e\.featuredExperiences\)'
    r'\.map\(\(?e=>\(\{message:e\.msgOfTheDay,image:e\.image,label:e\.name,'
    r'type:(?P<kd>[\w$]+)\.ThirdParty,value:e\.id\}\)\)?\))'
    r'(?P<close>\)?,\[\],\[)(?P<feat>[\w$]+)\]')
# Its count (the section title) and its visibility: both read the length.
_FEATURED_LENGTH = re.compile(
    r'(?P<fm>' + _FM + r')e=>(?P<body>(?:(?!=>)[^;])*?'
    r'e\.featuredExperiences\.length(?:(?!=>)[^;])*?)'
    r'(?P<close>\)?,\[[^\]]*\],\[)(?P<feat>[\w$]+)\]')
# The external-server facet, read off the selector that says whether the
# "External servers" section shows at all.
_EXTERNAL_FACET = re.compile(
    r'e=>e\.externalServerWorlds\.length>0\)?,\[\],\[(?P<ext>[\w$]+)\]')
# A list item hands its own type to the router; a partner goes as the
# external server it really is.
_SELECT_SERVER = "(e.value,e.type,e.label)"
_SELECT_SERVER_PATCHED = "(e.value,null!=e.bolType?e.bolType:e.type,e.label)"
# The details pane picks its layout on the server's type: a partner gets the
# featured-server one (banner, description, news) rather than the address
# form.
_DETAILS_LAYOUT = re.compile(
    r'(?P<head>' + _FM + r'e=>)(?P<body>e\.networkDetails\.type===[\w$]+'
    r'\.External)(?P<close>\)?,\[\],\[)')
# The fields that layout shows which an external server does not have.
_DETAILS_FIELDS = {
    "imagePath": "__bolDetail(e.networkDetails,\"banner\",\"imagePath\")",
    "description": "__bolDetail(e.networkDetails,\"description\","
                   "\"description\")",
    "newsTitle": "__bolDetail(e.networkDetails,\"news_title\",\"newsTitle\")",
    "newsDescription": "__bolDetail(e.networkDetails,\"news\","
                       "\"newsDescription\")",
    "activities": "__bolDetail(e.networkDetails,\"activities\","
                  "\"activities\")",
}
# Whether the "Activities" block shows at all.
_ACTIVITIES_SHOWN = "e=>e.networkDetails.activities.length>0"
_ACTIVITIES_SHOWN_PATCHED = (
    "e=>__bolDetail(e.networkDetails,\"activities\",\"activities\")"
    ".length>0")


def browser_partners(partners=PARTNERS, ui="en"):
    """The partners as the server browser's payload carries them, in the
    game's language where they have it: their box on the page, and their
    own page with its pictures and text."""
    out = []
    for p in partners:
        tr = p.get("translations", {}).get(ui, {})
        acts = list(p.get("activities", ()))
        texts = list(tr.get("activities", ()))
        asset = "assets/" + _ASSET_PREFIX
        dims = serverbrowser._image_dims(
            pkgutil.get_data("bol", "partners/" + p["banner"]) or b"")
        out.append({
            "k": "pt-" + p["key"].lower(),
            "n": p["label"],
            "a": p["host"].lower(),
            "p": int(p.get("port") or 19132),
            "msg": p["message"],
            "d": tr.get("description", p["description"]),
            "news": tr.get("news", p.get("news", "")),
            "lg": asset + p["icon"],
            "bn": asset + p["banner"],
            "bh": round(dims[1] * 100 / dims[0], 2) if dims else 30,
            # Every language's text, English included, for the tab to
            # follow the game's language live.
            "tr": dict({lang: {
                "d": t.get("description", p["description"]),
                "news": t.get("news", p.get("news", "")),
                "acts": [list(x) for x in t.get("activities", ())]}
                for lang, t in p.get("translations", {}).items()},
                en={"d": p["description"], "news": p.get("news", ""),
                    "acts": [[a["subtitle"], a["description"]]
                             for a in acts]}),
            "acts": [{"t": a["title"],
                      "st": texts[i][0] if i < len(texts) else a["subtitle"],
                      "d": texts[i][1] if i < len(texts)
                      else a["description"],
                      "img": asset + a["image"]}
                     for i, a in enumerate(acts)],
        })
    return out


def _partner_runtime(partners):
    """The helpers the patched bundle calls, as one line of JavaScript."""
    table = [{
        "key": p["key"].lower(),
        "host": p["host"].lower(),
        "label": p["label"],
        "message": p["message"],
        "description": p["description"],
        "news_title": p["news_title"],
        "news": p["news"],
        "icon": "assets/" + _ASSET_PREFIX + p["icon"],
        "banner": "assets/" + _ASSET_PREFIX + p["banner"],
        "activities": [{
            "title": a["title"],
            "subtitle": a["subtitle"],
            "description": a["description"],
            "imagePath": "assets/" + _ASSET_PREFIX + a["image"],
        } for a in p.get("activities", ())],
    } for p in partners]
    return (
        "var " + _PARTNER_MARK + "=" + json.dumps(table, ensure_ascii=True)
        + ";"
        # Which partner a server is: by address when the object has one (the
        # details do), by name otherwise (list entries carry none).
        "function __bolPartnerOf(s){if(!s)return null;"
        "var a=String(s.address||\"\").toLowerCase(),"
        "n=String(s.name||\"\").toLowerCase();"
        "for(var i=0;i<" + _PARTNER_MARK + ".length;i++){"
        "var p=" + _PARTNER_MARK + "[i];"
        "if(a?a===p.host:n.indexOf(p.key)>=0)return p}return null}"
        # The external entries promoted to partners: the first per partner.
        "function __bolPromoted(x){var w=x&&x.externalServerWorlds,"
        "out=[],seen=[];if(!w)return out;w=Array.from(w);"
        "for(var i=0;i<w.length;i++){var p=__bolPartnerOf({name:w[i].name});"
        "if(p&&seen.indexOf(p)<0){seen.push(p);out.push({p:p,s:w[i]})}}"
        "return out}"
        "function __bolFeatured(x,kd){return __bolPromoted(x).map("
        "function(e){return{message:e.p.message,image:e.p.icon,"
        "label:e.p.label,type:kd.ThirdParty,bolType:kd.External,"
        "value:e.s.id}})}"
        "function __bolCount(x){return __bolPromoted(x).length}"
        "function __bolRest(w){var ids=__bolPromoted({externalServerWorlds:w})"
        ".map(function(e){return e.s.id});"
        "return Array.from(w).filter(function(s){"
        "return ids.indexOf(s.id)<0})}"
        "function __bolDetail(d,k,f){var p=__bolPartnerOf(d);"
        "return p?p[k]:d[f]}\n")


def _patch_side_menu(data):
    """Rewrite the Servers-tab side menu; ``(text, ok)``."""
    m = _SIDE_MENU.search(data)
    if not m:
        return data, False
    end = data.find("}function ", m.end())
    alt = data.find("}const ", m.end())
    end = min(i for i in (end, alt) if i != -1) if max(end, alt) != -1 else -1
    if end == -1:
        return data, False
    menu = data[m.start():end]
    ext = _EXTERNAL_FACET.search(menu)
    featured = _FEATURED_LIST.search(menu)
    if not ext or not featured:
        return data, False
    ext, feat = ext.group("ext"), featured.group("feat")
    kd = featured.group("kd")

    # The player's own list no longer shows the promoted entry.
    menu = menu.replace("e.externalServerWorlds",
                        "__bolRest(e.externalServerWorlds)")
    menu = _FEATURED_LIST.sub(
        lambda f: (f.group("fm") + "(e,__bolX)=>__bolFeatured(__bolX,"
                   + kd + ").concat(" + f.group("body") + ")"
                   + f.group("close") + feat + "," + ext + "]"),
        menu, count=1)

    def widen(f):
        if f.group("feat") != feat:
            return f.group(0)
        body = f.group("body").replace(
            "e.featuredExperiences.length",
            "(e.featuredExperiences.length+__bolCount(__bolX))")
        return (f.group("fm") + "(e,__bolX)=>" + body + f.group("close")
                + feat + "," + ext + "]")

    menu, widened = _FEATURED_LENGTH.subn(widen, menu)
    if widened < 2 or menu.count("__bolCount(") < 2:
        return data, False
    return data[:m.start()] + menu + data[end:], True


def _partner_patch(data, partners=PARTNERS):
    """Present the partner servers as featured ones in one HBUI bundle.

    Returns ``(text, status)``: "applied", "already", "missing" (not the
    bundle holding the Servers tab) or "lost" (it is, but some anchor no
    longer matches, so nothing was changed). All or nothing: half a patch
    could list a server whose details then fail to load.
    """
    if data.startswith("var " + _PARTNER_MARK + "="):
        # Patched by this or an earlier launcher: the partner table and
        # helpers on the first line are brought up to date, and the call
        # sites added since that launcher are added now.
        body = data[data.index("\n") + 1:]
        for field, expr in _DETAILS_FIELDS.items():
            if expr not in body:
                body, n = _patch_detail_field(body, field, expr)
                if n != 1:
                    return data, "lost"
        if _ACTIVITIES_SHOWN_PATCHED not in body:
            if body.count(_ACTIVITIES_SHOWN) != 1:
                return data, "lost"
            body = body.replace(_ACTIVITIES_SHOWN, _ACTIVITIES_SHOWN_PATCHED)
        return _partner_runtime(partners) + body, "already"
    if _PARTNER_MARK in data:
        return data, "already"
    if not _SIDE_MENU.search(data):
        return data, "missing"
    new, side = _patch_side_menu(data)
    if not side or new.count(_SELECT_SERVER) != 1:
        return data, "lost"
    new = new.replace(_SELECT_SERVER, _SELECT_SERVER_PATCHED)
    new, layouts = _DETAILS_LAYOUT.subn(
        lambda f: (f.group("head") + "(" + f.group("body")
                   + "&&!__bolPartnerOf(e.networkDetails))"
                   + f.group("close")), new)
    if layouts != 1:
        return data, "lost"
    for field, expr in _DETAILS_FIELDS.items():
        new, n = _patch_detail_field(new, field, expr)
        if n != 1:
            return data, "lost"
    if new.count(_ACTIVITIES_SHOWN) != 1:
        return data, "lost"
    new = new.replace(_ACTIVITIES_SHOWN, _ACTIVITIES_SHOWN_PATCHED)
    return _partner_runtime(partners) + new, "applied"


def _patch_detail_field(text, field, expr):
    """Route one details-pane field through the partner table."""
    return re.subn(r'(?<=e=>)e\.networkDetails\.' + field
                   + r'(?=\)?,\[\],\[)', lambda _m: expr, text)


def _install_partner_assets(hbui, partners):
    assets = hbui / "assets"
    for p in partners:
        for name in _partner_images(p):
            blob = pkgutil.get_data("bol", "partners/" + name)
            if not blob:
                raise OSError(f"bundled partners/{name} is missing")
            dst = assets / (_ASSET_PREFIX + name)
            try:
                if dst.read_bytes() == blob:
                    continue
            except OSError:
                pass
            dst.write_bytes(blob)


def feature_partner_servers(game_dir, partners=PARTNERS, browser=None):
    """Show the partner servers under "Featured Servers". Never fatal.

    ``browser`` is the ``__bolServerBrowser`` payload (bol.serverbrowser),
    or None to leave the server browser out of this launch's patch.
    """
    hbui = Path(game_dir) / HBUI_REL
    bundles = sorted(p for p in hbui.glob("index-*.js"))
    if not bundles:
        return False
    try:
        _install_partner_assets(hbui, partners)
    except OSError as e:
        warn(f"Could not install the partner-server images: {e}")
        return False
    status = "missing"
    for js in bundles:
        try:
            disk = js.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        # Another version's page is made afresh too; with no copy of the
        # game's own to make it from, that one keeps working as it is.
        afresh = (serverbrowser.outdated(disk)
                  or browser is not None and serverbrowser.stale(disk))
        data = _from_vanilla(js) if afresh else disk
        new, status = _partner_patch(data or disk, partners)
        browser_status = None
        if status in ("applied", "already") and browser is not None:
            new, browser_status = _add_server_browser(new, browser)
        if status in ("applied", "already") and new != disk:
            try:
                bak = js.with_name(js.name + ".bol-orig")
                if not bak.exists():
                    shutil.copy2(js, bak)
                tmp = js.with_name(js.name + ".bol-tmp")
                tmp.write_text(new, encoding="utf-8")
                tmp.replace(js)
            except OSError as e:
                warn(f"Could not patch the Servers tab: {e}")
                return False
            if status == "applied":
                ok("Partner servers added to Featured Servers")
            if browser_status == "applied":
                ok("BedrockOnLinux server browser added to the Servers tab")
            _warn_browser_lost(browser_status)
            return True
        if status in ("already", "lost"):
            _warn_browser_lost(browser_status)
            break
    if status == "lost":
        warn("This Minecraft build rebundled its Servers tab, so the partner "
             "servers stay listed under your own servers instead of Featured "
             "Servers.")
    return status == "already"


def _from_vanilla(js):
    """The bundle ``js`` patched afresh from the game's own copy of it, or
    None: an earlier launcher's server browser cannot be taken out of the
    bundle it is in, so the sign-in patches are made again on the vanilla
    text and the partner patch and the browser follow as on a first launch.
    """
    try:
        data = js.with_name(js.name + ".bol-orig").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    if serverbrowser.outdated(data) or serverbrowser.MARK in data:
        return None
    from .fixups import hbui_signin_patched
    return hbui_signin_patched(data)


def _add_server_browser(data, payload):
    """Add the server browser to a bundle the partner patch holds.

    The partner patch writes the bundle's first line afresh every launch;
    the browser's settings, strings and list go at its end, so switching the
    browser off or refreshing the list only ever rewrites that line.
    """
    head, sep, body = data.partition("\n")
    body, status = serverbrowser.patch_body(body)
    if status in ("applied", "already"):
        head += serverbrowser.runtime_line(payload)
    return head + sep + body, status


def _warn_browser_lost(status):
    if status == "lost":
        warn("This Minecraft build rebundled its Servers tab, so the game's "
             "own tab shows instead of the BedrockOnLinux server browser.")


def _game_language():
    """``game_language`` from the options.txt PLAY's game reads, or ""."""
    try:
        from .perfcheck import find_options_file, read_game_options
        from .prefix import active_prefix
        return read_game_options(find_options_file(active_prefix())).get(
            "game_language", "")
    except Exception:  # only picks the tab's language
        return ""


def _player_servers():
    """The player's own servers by address, from every account's list."""
    try:
        from .perfcheck import find_game_data_dirs
        from .prefix import active_prefix
        return serverbrowser.player_servers(
            find_game_data_dirs(active_prefix()))
    except Exception:  # only matches catalogue servers to the player's
        return {}


def server_browser_payload(game_dir, settings):
    """This launch's ``__bolServerBrowser``: the list, banners, strings.

    The player counts are the last ping's; a fresh one starts here, and the
    bundle's first line takes its answers when it comes back.
    """
    on = serverbrowser.enabled(settings)
    entries = serverbrowser.fetch_list() if on else []
    hbui = Path(game_dir) / HBUI_REL
    images, mine = {}, {}
    if entries:
        images = serverbrowser.install_images(hbui, entries)
        serverbrowser.prefetch_images(entries)
        mine = _player_servers()
    ui = serverbrowser.ui_language(_game_language())
    args = dict(on=on, ui=ui, images=images,
                partner_hosts=[p["host"] for p in PARTNERS], mine=mine,
                partners=browser_partners(PARTNERS, ui),
                stock=serverbrowser.stock_pictures(hbui))
    if entries:
        def show(status):
            payload = serverbrowser.build_payload(entries, status=status,
                                                  **args)
            for js in sorted(hbui.glob("index-*.js")):
                serverbrowser.rewrite_runtime(js, payload)
        serverbrowser.refresh_status(
            serverbrowser.ping_targets(entries, mine), on_done=show)
    return serverbrowser.build_payload(
        entries, status=serverbrowser.cached_status() if entries else None,
        **args)


def apply_branding(game_dir, settings=None):
    """Everything above, for one installed game. Never raises."""
    try:
        apply_splashes(game_dir, splash_choice(settings))
    except Exception as e:  # cosmetic: never in the way of PLAY
        warn(f"apply_splashes: {e}")
    browser = None
    try:
        browser = server_browser_payload(game_dir, settings or {})
    except Exception as e:
        warn(f"server browser: {e}")
    try:
        feature_partner_servers(game_dir, browser=browser)
    except Exception as e:
        warn(f"feature_partner_servers: {e}")
