"""bol.netpolicy — what the launcher connects to, and the player's say in it.

Two things live here, and nothing that opens a socket:

* ENDPOINTS, the one list of every host the launcher contacts, with what is
  sent there and why. The first-run notice, the Network page of Settings, the
  ``network`` command and docs/network.md are all this list, so they
  cannot drift apart. tests/test_netpolicy.py holds the list against the
  hosts the source actually names.

* The update choice. "auto" checks for launcher updates and data fixes in the
  background, "ask" does it only when asked, "off" never does and plays on
  what the launcher shipped with. Until a choice is recorded nothing connects
  unprompted -- see decided().

No telemetry exists to opt out of: nothing here or anywhere else reports
usage, and no request carries an identifier of the install or the machine.
"""
# SPDX-License-Identifier: MIT

import os
from collections import namedtuple
from html import escape
from urllib.parse import urlsplit

from .config import APP, PRETTY
from .i18n import tr
from .report import ISSUE_REPO, RELAY_URL

SETTING = "network_updates"
CHANNEL_SETTING = "update_channel"
MODES = ("auto", "ask", "off")
CHANNELS = ("stable", "prerelease")
ENV = "BOL_NETWORK_UPDATES"

MODE_LABELS = {
    "auto": "Automatic",
    "ask": "Only when I ask",
    "off": "Off",
}
MODE_HELP = {
    "auto": "Check for launcher updates and data fixes when the launcher "
            "starts. Nothing is installed without your click, except the "
            "small signed data file.",
    "ask": "Never check unprompted. A button (or the update command) checks "
           "once, when you use it.",
    "off": "Never check, and ignore any data file fetched earlier. The "
           "launcher keeps the pins it shipped with.",
}

# group "updates": governed by the choice above. Every other group is reached
# only by the feature it names, when the player uses that feature.
Endpoint = namedtuple("Endpoint", "group hosts sends why")

GROUPS = (
    ("updates", "Updates and data fixes (your choice below)"),
    ("install", "Installing or updating Minecraft and its runtime"),
    ("signin", "Signing in and playing online"),
    ("content", "Browsing add-ons, mods and changelogs"),
    ("report", "Reporting a problem (only when you press Send)"),
)

_PLAIN_GET = ("A plain download request: your IP address and the launcher's "
              "name as User-Agent. No account, no identifier.")

# Not a host name: what the list says in place of one.
COMMUNITY_SERVERS = "the servers of the community list"

ENDPOINTS = (
    Endpoint(
        "updates", ("raw.githubusercontent.com",),
        _PLAIN_GET,
        "The signed data file: component pins, per-version Minecraft fixes "
        "and incident notices. Checked against a key built into the "
        "launcher, so the server cannot alter it."),
    Endpoint(
        "updates", ("api.github.com", "github.com",
                    "*.githubusercontent.com"),
        _PLAIN_GET,
        "The launcher's latest release, when the data file does not name "
        "one."),
    Endpoint(
        "updates", ("github.com", "api.github.com",
                    "*.githubusercontent.com"),
        _PLAIN_GET,
        "The launcher update itself, only after you click Update. Checked "
        "against its SHA-256 before it replaces anything."),
    Endpoint(
        "install", ("api.github.com", "github.com",
                    "*.githubusercontent.com", "codeload.github.com"),
        _PLAIN_GET,
        "The game engine, the Minecraft downloader, the online-login "
        "libraries, the sign-in web runtime, umu-launcher and GE-Proton -- "
        "and for the UWP builds wine-uwp, DXVK and vkd3d-proton -- each "
        "checked against a SHA-256, pinned in the launcher or published "
        "with it."),
    Endpoint(
        "install", ("raw.githubusercontent.com",),
        _PLAIN_GET,
        "The index of Minecraft builds (MinecraftBedrockArchiver/GdkLinks, "
        "and MCMrARM/mc-w10-versiondb with ddf8196's fork of it for the UWP "
        "builds) the version picker lists."),
    Endpoint(
        "install", ("mirror.msys2.org", "curl.se"),
        _PLAIN_GET,
        "libcurl and the CA certificate bundle the game's network stack "
        "uses."),
    Endpoint(
        "install", ("files.pythonhosted.org",),
        _PLAIN_GET,
        "The Qt interface (PySide6), only where the system has none and the "
        "launcher installs its own copy."),
    Endpoint(
        "install", ("repo.steampowered.com",),
        _PLAIN_GET,
        "The Steam Linux Runtime container, downloaded by umu-launcher on "
        "first launch."),
    Endpoint(
        "install", ("launcher.mojang.com",),
        _PLAIN_GET,
        "Mojang's own Linux launcher for Java Edition, only when you play "
        "that edition and this computer has none. Once open, it connects to "
        "Mojang and Microsoft by itself."),
    Endpoint(
        "install", ("displaycatalog.mp.microsoft.com",
                    "fe3.delivery.mp.microsoft.com",
                    "*.xboxlive.com", "*.dl.delivery.mp.microsoft.com",
                    "store-images.s-microsoft.com"),
        "Your Microsoft account's tokens, to Microsoft only: the Store "
        "checks that the account owns the game.",
        "The Minecraft package itself, its licence and its Store artwork, "
        "from Microsoft's own servers, and which build the Store serves "
        "now, so a new one is listed before the index has it."),
    Endpoint(
        "install", ("go.microsoft.com",
                    "software-static.download.prss.microsoft.com",
                    "msdl.microsoft.com", "marketplace.visualstudio.com",
                    "*.gallerycdn.vsassets.io"),
        _PLAIN_GET + " Microsoft's symbol server is asked for the debug "
        "symbols of Windows DLLs by their names and build identifiers.",
        "Only for the UWP builds of Minecraft (up to 1.21.114), once: the "
        "Windows files wine-uwp runs on, read out of Microsoft's Windows 11 "
        "evaluation image, the debug symbols it needs for them, and the "
        "Store Engagement framework the game uses."),
    Endpoint(
        "signin", ("login.live.com", "account.microsoft.com",
                   "*.auth.xboxlive.com", "sisu.xboxlive.com"),
        "Your Microsoft credentials, typed into Microsoft's own page, and "
        "the tokens it returns.",
        "Signing in to your Microsoft account for the Store and Xbox Live."),
    Endpoint(
        "signin", ("xnotify.xboxlive.com",),
        _PLAIN_GET,
        "Microsoft's public Xbox status page, asked only after a sign-in "
        "step failed, to tell an Xbox Live outage from a problem on your "
        "side."),
    Endpoint(
        "signin", ("userpresence.xboxlive.com", "peoplehub.xboxlive.com",
                   "profile.xboxlive.com", "images-eds-ssl.xboxlive.com",
                   "events.xboxlive.com", "vortex.data.microsoft.com",
                   "*.playfabapi.com",
                   "multiplayer.minecraft.net", "pocket.realms.minecraft.net"),
        "Your Xbox Live tokens and what the game itself would send: "
        "presence, profile gamerpic, achievements.",
        "Online play and launcher account avatar: presence, friends, "
        "achievements, gamerpic, Realms and multiplayer."),
    Endpoint(
        "content", ("api.mcpedl.com", "mcpedl.com", "www.curseforge.com",
                    "levimc.org", "bedrock.graphics"),
        _PLAIN_GET + " Search words when you search.",
        "The add-on catalogue, LeviLamina mods and BetterRTX presets you "
        "browse or install."),
    Endpoint(
        "content", ("raw.githubusercontent.com",
                    "minecraftpocket-servers.com"),
        _PLAIN_GET,
        "The community server list (Wyze3306/bedrock-servers-list) and its "
        "servers' logos, covers and banners, shown in the game's Servers tab "
        "while the "
        "BedrockOnLinux server browser is on. Refreshed at most twice a "
        "day."),
    Endpoint(
        "content", (COMMUNITY_SERVERS,),
        "One RakNet status request per server (UDP), the one the game "
        "itself sends to show a server's player count. No account, no "
        "identifier.",
        "How many players each server has online, at each launch while "
        "the BedrockOnLinux server browser is on, so the Servers tab can "
        "sort them and mark the ones that are down."),
    Endpoint(
        "content", ("feedback.minecraft.net", "api.github.com"),
        _PLAIN_GET,
        "The Minecraft and launcher changelogs, when you open them."),
    Endpoint(
        "content", ("launchercontent.mojang.com",),
        _PLAIN_GET,
        "Official Minecraft Launcher hero cover art for Bedrock versions, "
        "cached permanently on disk once downloaded."),
)

_REPORT_SENDS = (
    "The report exactly as the window shows it before you send: your title "
    "and comment, system information and log excerpts, with names, paths, "
    "addresses, account details and tokens removed. Your IP address, like "
    "any web request.")

# {app} and {repo} are filled in where the text is said (_fill), so a
# catalog translates the sentence and not one repository's name in it.
_RELAY_WHY = ("The {app} report relay, which files your report as a public "
              "issue on github.com/{repo}. It keeps no copy and does not log "
              "your address.")

ENDPOINTS += (
    Endpoint(
        "report", ("github.com",),
        "Nothing by the launcher itself: your browser opens the form, and "
        "you submit it with your own GitHub account.",
        "The new-issue form of {repo}, filled in with your report, when no "
        "report relay is used."),
)
if RELAY_URL:
    # Named the day a relay is deployed and RELAY_URL is set (bol.report).
    ENDPOINTS += (
        Endpoint(
            "report", (urlsplit(RELAY_URL).hostname,),
            _REPORT_SENDS,
            _RELAY_WHY),
    )

NO_TELEMETRY = ("No telemetry, no usage statistics and no install or machine "
                "identifier is ever sent, to anyone.")


def _settings(settings):
    if settings is not None:
        return settings
    from .util import load_settings
    return load_settings()


def mode(settings=None):
    """'auto', 'ask' or 'off'; None while the player has not chosen.

    BOL_NETWORK_UPDATES decides for one run without recording anything, for
    packagers and scripted runs.
    """
    forced = os.environ.get(ENV, "").strip().lower()
    if forced in MODES:
        return forced
    value = _settings(settings).get(SETTING)
    return value if value in MODES else None


def decided(settings=None):
    return mode(settings) is not None


def background_allowed(settings=None):
    """Whether the launcher may check for updates without being asked."""
    return mode(settings) == "auto"


def feed_allowed(settings=None):
    """Whether signed data fetched earlier may be applied at all."""
    return mode(settings) in ("auto", "ask")


def set_mode(value):
    if value not in MODES:
        raise ValueError(f"unknown update mode {value!r}")
    from .util import load_settings, save_settings
    settings = load_settings()
    settings[SETTING] = value
    save_settings(settings)
    return value


def channel(settings=None):
    value = _settings(settings).get(CHANNEL_SETTING)
    return value if value in CHANNELS else "stable"


def set_channel(value):
    if value not in CHANNELS:
        raise ValueError(f"unknown update channel {value!r}")
    from .util import load_settings, save_settings
    settings = load_settings()
    settings[CHANNEL_SETTING] = value
    save_settings(settings)
    return value


def by_group():
    """[(title, [Endpoint, ...]), ...] in display order."""
    return [(title, [e for e in ENDPOINTS if e.group == key])
            for key, title in GROUPS]


def _fill(text, translate=None):
    """An entry's text, in ``translate``'s language, with the names it
    leaves open filled in."""
    if translate is not None:
        return translate(text, app=PRETTY, repo=ISSUE_REPO)
    return text.format(app=PRETTY, repo=ISSUE_REPO)


def texts():
    """Every English text disclosure_html() hands to tr(), for the
    catalogs: the relay's entry is among them whether or not a relay is
    set, so its translation is there the day one is."""
    found = {title for _key, title in GROUPS}
    for endpoint in ENDPOINTS:
        found.update((endpoint.why, endpoint.sends))
    found.update((_RELAY_WHY, _REPORT_SENDS, COMMUNITY_SERVERS, NO_TELEMETRY))
    return found


def disclosure_text():
    """The whole list as plain text, for a terminal."""
    lines = [f"{PRETTY} connects to these hosts, and to no other:", ""]
    for title, endpoints in by_group():
        lines.append(title)
        for endpoint in endpoints:
            lines.append("  " + ", ".join(endpoint.hosts))
            lines.append("      why:  " + _fill(endpoint.why))
            lines.append("      sent: " + _fill(endpoint.sends))
        lines.append("")
    lines.append(NO_TELEMETRY)
    return "\n".join(lines)


def disclosure_html():
    """The same list as the rich text a QLabel shows, in the player's
    language: the host names stay as they are."""
    parts = []
    for title, endpoints in by_group():
        parts.append(f"<p><b>{escape(tr(title))}</b></p><ul>")
        for endpoint in endpoints:
            hosts = ", ".join(tr(host) if host == COMMUNITY_SERVERS else host
                              for host in endpoint.hosts)
            sent = tr("Sent: {what}", what=_fill(endpoint.sends, tr))
            parts.append(
                "<li><code>" + escape(hosts) + "</code>"
                "<br>" + escape(_fill(endpoint.why, tr))
                + "<br><i>" + escape(sent) + "</i></li>")
        parts.append("</ul>")
    parts.append(f"<p><b>{escape(tr(NO_TELEMETRY))}</b></p>")
    return "".join(parts)


def choose_in_terminal(ask=input, out=print, interactive=None):
    """Show the list and record a choice, once; the mode now in force.

    Without a terminal nothing is recorded and nothing is checked in the
    background: a script gets one line saying where the choice is made.
    """
    current = mode()
    if current is not None:
        return current
    if interactive is None:
        from .log import IS_TTY
        interactive = IS_TTY
    if not interactive:
        out(f":: Update checks are off until you choose: {APP} network")
        return None
    out(disclosure_text())
    out("")
    for key in MODES:
        out(f"  {key:<5} {MODE_HELP[key]}")
    while True:
        try:
            answer = ask("Check for updates and data fixes? "
                         "[auto/ask/off] ").strip().lower()
        except EOFError:
            return None
        picked = next((m for m in MODES if answer and m.startswith(answer)),
                      None)
        # "a" is both auto and ask: make the player spell it.
        if picked and not (answer == "a"):
            return set_mode(picked)
        out("Type auto, ask or off.")
