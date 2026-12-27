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
        "message": "KitMap & KitFFA",
        # The server browser's banner: the game cuts it at 90 characters.
        "short": ("Pick your game in the lobby: factions and the Warzone, or "
                  "1v1 PvP."),
        "description": (
            "Linesia is a Minecraft Bedrock server built around PvP: KitMap "
            "(kits, factions and the Warzone) and KitFFA, playable on PC, "
            "mobile and console.\n\n"
            "You pick your game in the lobby. The server speaks English, "
            "French, German, Spanish and Italian.\n\n"
            "BedrockOnLinux partner server."),
        "news_title": "play.linesia.net · port 19132",
        "news": ("V6.5 is live: the Mine and the Farmzone, the Frost Keep and "
                 "its five difficulties, and ranked 1v1 in the arena."),
        "icon": "linesia-icon.png",
        # The name alone (16:9, no background), a card's picture (16:9), the
        # wide one (10:3) and the landscape the game draws behind the page.
        "logo": "linesia-logo.png",
        "cover": "linesia-cover.jpg",
        "banner": "linesia-banner.jpg",
        "backdrop": "linesia-backdrop.jpg",
        # The "Activities" cards of a featured server's page: square image,
        # title, subtitle, a few lines.
        "activities": (
            {
                "title": "KitMap",
                "subtitle": "Your kit, your faction and the Warzone",
                "description": (
                    "The main mode. Farm at the Mine and the Farmzone, "
                    "upgrade your gear and grow your faction's island."),
                "image": "linesia-kitmap.jpg",
            },
            {
                "title": "Warzone",
                "subtitle": "The factions' big battlefield",
                "description": (
                    "Anyone can attack you there, and you lose what you "
                    "carry if you die. Claim land for your faction and hold "
                    "it."),
                "image": "linesia-warzone.jpg",
            },
            {
                "title": "The Frost Keep",
                "subtitle": "Solo or in a group of four",
                "description": (
                    "Nine rooms, two bosses and thirty minutes at most. Win "
                    "it in Mythic to open Endless, with a boss every five "
                    "waves."),
                "image": "linesia-frostkeep.jpg",
            },
            {
                "title": "KitFFA",
                "subtitle": "1v1 PvP, plain and simple",
                "description": (
                    "The same address, another game: pick KitFFA in the "
                    "lobby and fight."),
                "image": "linesia-kitffa.jpg",
            },
        ),
        # The same text in the server's other languages, for a game in one
        # of them: each activity as (title, subtitle, description), in order.
        "translations": {
            "fr": {
                "short": ("Choisis ton jeu au lobby : factions et Warzone, "
                          "ou PvP en 1v1."),
                "description": (
                    "Linesia est un serveur Minecraft Bedrock francophone "
                    "centré sur le PvP : KitMap (kits, factions et Warzone) "
                    "et KitFFA, jouable sur PC, mobile et console.\n\n"
                    "Tu choisis ton jeu au lobby. Le serveur parle français, "
                    "anglais, allemand, espagnol et italien.\n\n"
                    "Serveur partenaire de BedrockOnLinux."),
                "news": ("La V6.5 est en ligne : la Mine et la Farmzone, le "
                         "Donjon de Glace et ses cinq difficultés, et le 1c1 "
                         "classé à l'arène."),
                "activities": (
                    ("KitMap", "Ton kit, ta faction et la Warzone",
                     "Le mode principal. Farme à la Mine et à la Farmzone, "
                     "monte ton équipement et fais grandir l'île de ta "
                     "faction."),
                    ("Warzone", "Le grand champ de bataille des factions",
                     "Tout le monde peut t'y attaquer, et tu perds ce que tu "
                     "portes si tu meurs. Prends un territoire pour ta "
                     "faction et tiens-le."),
                    ("Le Donjon de Glace", "Seul ou à quatre",
                     "Neuf salles, deux boss et trente minutes au plus. "
                     "Gagne-le en Mythique pour ouvrir l'Infini, avec un "
                     "boss toutes les cinq vagues."),
                    ("KitFFA", "Du PvP en 1v1, tout simplement",
                     "La même adresse, un autre jeu : choisis KitFFA au "
                     "lobby et bats-toi."),
                ),
            },
            "de": {
                "short": ("Wähle dein Spiel in der Lobby: Fraktionen und "
                          "Warzone oder PvP im 1v1."),
                "description": (
                    "Linesia ist ein Minecraft-Bedrock-Server rund um PvP: "
                    "KitMap (Kits, Fraktionen und die Warzone) und KitFFA, "
                    "spielbar auf PC, Handy und Konsole.\n\n"
                    "Du wählst dein Spiel in der Lobby. Der Server spricht "
                    "Deutsch, Englisch, Französisch, Spanisch und "
                    "Italienisch.\n\n"
                    "Partnerserver von BedrockOnLinux."),
                "news": ("Die V6.5 ist live: die Mine und die Farmzone, die "
                         "Eisfestung mit fünf Schwierigkeitsstufen und "
                         "Ranglisten-1v1 in der Arena."),
                "activities": (
                    ("KitMap", "Dein Kit, deine Fraktion und die Warzone",
                     "Der Hauptmodus. Farme in der Mine und der Farmzone, "
                     "verbessere deine Ausrüstung und baue die Insel deiner "
                     "Fraktion aus."),
                    ("Warzone", "Das große Schlachtfeld der Fraktionen",
                     "Jeder kann dich dort angreifen, und du verlierst, was "
                     "du trägst, wenn du stirbst. Sichere deiner Fraktion "
                     "ein Gebiet und halte es."),
                    ("Die Eisfestung", "Allein oder zu viert",
                     "Neun Räume, zwei Bosse und höchstens dreißig Minuten. "
                     "Gewinne sie auf Mythisch und schalte Endlos frei, mit "
                     "einem Boss alle fünf Wellen."),
                    ("KitFFA", "PvP im 1v1, ganz einfach",
                     "Dieselbe Adresse, ein anderes Spiel: Wähle KitFFA in "
                     "der Lobby und kämpfe."),
                ),
            },
            "es": {
                "short": ("Elige tu juego en el lobby: facciones y Warzone, "
                          "o PvP 1v1."),
                "description": (
                    "Linesia es un servidor de Minecraft Bedrock centrado en "
                    "el PvP: KitMap (kits, facciones y la Warzone) y KitFFA, "
                    "jugable en PC, móvil y consola.\n\n"
                    "Eliges tu juego en el lobby. El servidor habla español, "
                    "inglés, francés, alemán e italiano.\n\n"
                    "Servidor asociado de BedrockOnLinux."),
                "news": ("La V6.5 está en línea: la Mina y la Farmzone, la "
                         "Fortaleza de Hielo con cinco dificultades y el 1c1 "
                         "clasificatorio en la arena."),
                "activities": (
                    ("KitMap", "Tu kit, tu facción y la Warzone",
                     "El modo principal. Farmea en la Mina y la Farmzone, "
                     "mejora tu equipo y haz crecer la isla de tu facción."),
                    ("Warzone", "El gran campo de batalla de las facciones",
                     "Cualquiera puede atacarte allí, y pierdes lo que "
                     "llevas si mueres. Toma un territorio para tu facción "
                     "y defiéndelo."),
                    ("La Fortaleza de Hielo", "Solo o en grupo de cuatro",
                     "Nueve salas, dos jefes y treinta minutos como mucho. "
                     "Gánala en Mítico para abrir Infinito, con un jefe cada "
                     "cinco oleadas."),
                    ("KitFFA", "PvP 1v1, así de simple",
                     "La misma dirección, otro juego: elige KitFFA en el "
                     "lobby y lucha."),
                ),
            },
            "it": {
                "short": ("Scegli il tuo gioco nella lobby: fazioni e "
                          "Warzone, o PvP 1v1."),
                "description": (
                    "Linesia è un server Minecraft Bedrock incentrato sul "
                    "PvP: KitMap (kit, fazioni e la Warzone) e KitFFA, "
                    "giocabile su PC, mobile e console.\n\n"
                    "Scegli il tuo gioco nella lobby. Il server parla "
                    "italiano, inglese, francese, tedesco e spagnolo.\n\n"
                    "Server partner di BedrockOnLinux."),
                "news": ("La V6.5 è online: la Miniera e la Farmzone, la "
                         "Fortezza di Ghiaccio con cinque difficoltà e l'1c1 "
                         "classificato nell'arena."),
                "activities": (
                    ("KitMap", "Il tuo kit, la tua fazione e la Warzone",
                     "La modalità principale. Farma nella Miniera e nella "
                     "Farmzone, migliora il tuo equipaggiamento e fai "
                     "crescere l'isola della tua fazione."),
                    ("Warzone", "Il grande campo di battaglia delle fazioni",
                     "Chiunque può attaccarti lì, e perdi quello che porti "
                     "se muori. Prendi un territorio per la tua fazione e "
                     "difendilo."),
                    ("La Fortezza di Ghiaccio", "Da soli o in quattro",
                     "Nove stanze, due boss e trenta minuti al massimo. "
                     "Vincila in Mitico per aprire Infinito, con un boss "
                     "ogni cinque ondate."),
                    ("KitFFA", "PvP 1v1, semplice e diretto",
                     "Lo stesso indirizzo, un altro gioco: scegli KitFFA "
                     "nella lobby e combatti."),
                ),
            },
        },
    },
)


def _partner_images(partner):
    """Every bundled image one partner's tiles and pages show."""
    names = [partner[k] for k in ("icon", "banner", "logo", "cover",
                                 "backdrop")
             if partner.get(k)]
    names += [a["image"] for a in partner.get("activities", ())]
    return list(dict.fromkeys(names))


def _partner_in(partner, ui):
    """``partner`` with its text in the game's language where it has it."""
    tr = partner.get("translations", {}).get(ui)
    if not tr:
        return partner
    out = dict(partner)
    out.update({k: tr[k] for k in ("short", "description", "news")
                if tr.get(k)})
    texts = tr.get("activities", ())
    out["activities"] = tuple(
        dict(a, title=texts[i][0], subtitle=texts[i][1],
             description=texts[i][2]) if i < len(texts) else a
        for i, a in enumerate(partner.get("activities", ())))
    return out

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

# The pane's title and what a screen reader says of it, never the name in
# the "edit server" form, which is the player's own.
_DETAILS_NAME = re.compile(
    r'(?<=e=>)e\.networkDetails\.name(?=\)?,\[\],\[[\w$]+\]\)'
    r'(?:(?!e=>)[^;]){1,60}e=>(?:__bolDetail\(e\.networkDetails,"banner"'
    r'|e\.networkDetails\.(?:imagePath|pingStatus)))')

# The server the tab opens on: Microsoft's first featured one, whatever its
# list shows first. It took the partner's place in the details pane, Play
# button included, each time the tab was opened.
_DEFAULT_SERVER = re.compile(
    r'(?P<fm>' + _FM + r')e=>\{(?P<body>const (?P<l>[\w$]+)='
    r'\[\.\.\.Array\.from\(e\.featuredExperiences\),'
    r'\.\.\.Array\.from\(e\.creatorExperiences\)\];return )'
    r'(?P<first>(?P=l)\.length>0\?(?P=l)\[0\]\.id:"")\}'
    r'(?P<close>\)?,\[\],\[)(?P<feat>[\w$]+)\]')
_DEFAULT_EXTERNAL = re.compile(
    r'e=>e\.externalServerWorlds\)?,\[\],\[(?P<ext>[\w$]+)\]')
_DEFAULT_LOAD = re.compile(
    r'\?(?P<load>[\w$]+)\((?P<id>[\w$]+),(?P<kd>[\w$]+)\.ThirdParty\)'
    r':(?P=load)\(')
# "My servers" goes back to the first server of the list each time the game
# touches that list, whichever one the player had picked.
_MY_SERVERS_FIRST = re.compile(
    r'(?P<x>[\w$]+)\.externalServerWorlds\.length>0&&(?P<load>[\w$]+)\('
    r'(?P=x)\.externalServerWorlds\[0\]\.id\)')
_MY_SERVERS_LOAD = re.compile(
    r'(?P<head>\.loadNetworkWorldDetails\)\|\|void 0===(?P<f>[\w$]+)\|\|'
    r'(?P=f)\.call\([\w$]+,)(?P<id>[\w$]+)(?P<tail>,[\w$]+\.External\))')


def browser_partners(partners=PARTNERS, ui="en"):
    """The partners as the server browser's payload carries them, in the
    game's language where they have it: their box on the page, and their
    own page with its pictures and text."""
    def text(p):
        return {"s": p.get("short", ""), "d": p["description"],
                "news": p.get("news", ""),
                "acts": [[a["title"], a["subtitle"], a["description"]]
                         for a in p.get("activities", ())]}

    out = []
    asset = "assets/" + _ASSET_PREFIX
    for p in partners:
        here = _partner_in(p, ui)
        dims = serverbrowser._image_dims(
            pkgutil.get_data("bol", "partners/" + p["banner"]) or b"")
        out.append({
            "k": "pt-" + p["key"].lower(),
            "n": p["label"],
            "a": p["host"].lower(),
            "p": int(p.get("port") or 19132),
            "msg": p["message"],
            "s": here.get("short", ""),
            "d": here["description"],
            "news": here.get("news", ""),
            "lg": asset + p["icon"],
            "wm": asset + p["logo"] if p.get("logo") else "",
            "cv": asset + p["cover"] if p.get("cover") else "",
            "bn": asset + p["banner"],
            "bh": round(dims[1] * 100 / dims[0], 2) if dims else 30,
            "bg": asset + p["backdrop"] if p.get("backdrop") else "",
            # Every language's text, English included, for the tab to
            # follow the game's language live.
            "tr": {lang: text(_partner_in(p, lang))
                   for lang in ("en", *p.get("translations", {}))},
            "acts": [{"t": a["title"], "st": a["subtitle"],
                      "d": a["description"], "img": asset + a["image"]}
                     for a in here.get("activities", ())],
        })
    return out


def _partner_runtime(partners, ui="en", mine=None):
    """The helpers the patched bundle calls, as one line of JavaScript.

    ``ui`` is the language to write the partners' text in. ``mine`` maps the
    player's own servers' "host:port" to the name they have in their list:
    a partner is that one, whatever it is called there, before any other
    whose name only looks like it.
    """
    mine = mine or {}
    table = [{
        "key": p["key"].lower(),
        "host": p["host"].lower(),
        "own": str(mine.get("%s:%s" % (p["host"].lower(),
                                       p.get("port") or 19132)) or "").lower(),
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
    } for p in (_partner_in(p, ui) for p in partners)]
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
        # The external entries promoted to partners, one per partner: the one
        # with the partner's address, else the first with its name.
        "function __bolPromoted(x){var w=x&&x.externalServerWorlds,out=[];"
        "if(!w)return out;w=Array.from(w);"
        + _PARTNER_MARK + ".forEach(function(p){"
        "var e=p.own&&w.filter(function(s){"
        "return String(s.name).toLowerCase()===p.own})[0]||"
        "w.filter(function(s){return __bolPartnerOf({name:s.name})===p})[0];"
        "if(e)out.push({p:p,s:e})});return out}"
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
        "return p&&p[k]!=null?p[k]:d[f]}"
        # The server the tab opens on when none was picked: the partner at
        # the top of its list, as an external server ("bol:<id>").
        "function __bolDefault(x,v){var p=__bolPromoted(x);"
        "return p.length?\"bol:\"+p[0].s.id:v}"
        "function __bolOpen(f,id,kd){id=String(id);"
        "id.slice(0,4)===\"bol:\"?f(id.slice(4),kd.External)"
        ":f(id,kd.ThirdParty)}"
        # The one the player last picked under "My servers".
        "var __bolMine=null;"
        "function __bolPick(id){return __bolMine=id}"
        "function __bolMyServer(w){w=Array.from(w);"
        "return (w.filter(function(s){"
        "return String(s.id)===String(__bolMine)})[0]||w[0]).id}\n")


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


def _patch_extras(data):
    """What the tab gains where a build has the anchors for it, each on its
    own: it opens on the partner it lists first, "My servers" stays on the
    server picked there, and a partner's pane is titled with its name rather
    than with the one the player's list has for it."""
    data = _DETAILS_NAME.sub(
        "__bolDetail(e.networkDetails,\"label\",\"name\")", data)
    m = _DEFAULT_SERVER.search(data)
    if m:
        ext = None
        for ext in _DEFAULT_EXTERNAL.finditer(
                data, max(0, m.start() - 600), m.start()):
            pass
        load = _DEFAULT_LOAD.search(data, m.end(), m.end() + 600)
        if ext and load:
            data = (data[:m.start()] + m.group("fm") + "(e,__bolX)=>{"
                    + m.group("body") + "__bolDefault(__bolX,"
                    + m.group("first") + ")}" + m.group("close")
                    + m.group("feat") + "," + ext.group("ext") + "]"
                    + data[m.end():load.start()]
                    + "?__bolOpen({load},{id},{kd}):{load}(".format(
                        **load.groupdict())
                    + data[load.end():])
    first = _MY_SERVERS_FIRST.search(data)
    pick = _MY_SERVERS_LOAD.search(data)
    if first and pick:
        data = _MY_SERVERS_FIRST.sub(
            lambda f: "{x}.externalServerWorlds.length>0&&{load}("
                      "__bolMyServer({x}.externalServerWorlds))".format(
                          **f.groupdict()), data, count=1)
        data = _MY_SERVERS_LOAD.sub(
            lambda f: (f.group("head") + "__bolPick(" + f.group("id") + ")"
                       + f.group("tail")), data, count=1)
    return data


def _partner_patch(data, partners=PARTNERS, ui="en", mine=None):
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
        return (_partner_runtime(partners, ui, mine)
                + _patch_extras(body), "already")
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
    return (_partner_runtime(partners, ui, mine)
            + _patch_extras(new), "applied")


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


def feature_partner_servers(game_dir, partners=PARTNERS, browser=None,
                            ui="en", mine=None):
    """Show the partner servers under "Featured Servers". Never fatal.

    ``browser`` is the ``__bolServerBrowser`` payload (bol.serverbrowser),
    or None to leave the server browser out of this launch's patch. ``ui``
    and ``mine`` are ``_partner_runtime``'s.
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
        new, status = _partner_patch(data or disk, partners, ui, mine)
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
        feature_partner_servers(
            game_dir, browser=browser, mine=_player_servers(),
            ui=serverbrowser.ui_language(_game_language()))
    except Exception as e:
        warn(f"feature_partner_servers: {e}")
