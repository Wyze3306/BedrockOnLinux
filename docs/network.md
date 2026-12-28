# What the launcher connects to

The first time it starts, before it has contacted anything, the launcher shows
this list and asks how updates should be checked. Nothing connects by itself
until you have answered.

- **Automatic**: when the launcher starts, it looks for a launcher update and
  for a small signed data file of fixes (see below).
- **Only when I ask**: it looks when you press **Check now**, and not before.
- **Off**: it never looks, and keeps the versions it shipped with.

You can change this at any time in **Settings ▸ Network**, or with
`bedrock-on-linux network auto|ask|off`. `bedrock-on-linux network` prints the
list below.

**No telemetry, no usage statistics and no install or machine identifier is
ever sent, to anyone.** Requests to GitHub carry your IP address and the
launcher's name, like any download.

**Updates and data fixes (your choice below)**

| Hosts | Why | What is sent |
|---|---|---|
| `raw.githubusercontent.com` | The signed data file: component pins, per-version Minecraft fixes and incident notices. Checked against a key built into the launcher, so the server cannot alter it. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |
| `api.github.com` | The launcher's latest release, when the data file does not name one. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |
| `github.com`, `api.github.com`, `*.githubusercontent.com` | The launcher update itself, only after you click Update. Checked against its SHA-256 before it replaces anything. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |

**Installing or updating Minecraft and its runtime**

| Hosts | Why | What is sent |
|---|---|---|
| `api.github.com`, `github.com`, `*.githubusercontent.com`, `codeload.github.com` | The game engine, the Minecraft downloader, the online-login libraries, the sign-in web runtime, umu-launcher and GE-Proton -- and for the UWP builds wine-uwp, DXVK and vkd3d-proton -- each checked against a SHA-256, pinned in the launcher or published with it. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |
| `raw.githubusercontent.com` | The index of Minecraft builds (MinecraftBedrockArchiver/GdkLinks, and MCMrARM/mc-w10-versiondb with ddf8196's fork of it for the UWP builds) the version picker lists. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |
| `mirror.msys2.org`, `curl.se` | libcurl and the CA certificate bundle the game's network stack uses. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |
| `files.pythonhosted.org` | The Qt interface (PySide6), only where the system has none and the launcher installs its own copy. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |
| `repo.steampowered.com` | The Steam Linux Runtime container, downloaded by umu-launcher on first launch. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |
| `launcher.mojang.com` | Mojang's own Linux launcher for Java Edition, only when you play that edition and this computer has none. Once open, it connects to Mojang and Microsoft by itself. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |
| `displaycatalog.mp.microsoft.com`, `fe3.delivery.mp.microsoft.com`, `*.xboxlive.com`, `*.dl.delivery.mp.microsoft.com`, `store-images.s-microsoft.com` | The Minecraft package itself, its licence and its Store artwork, from Microsoft's own servers, and which build the Store serves now, so a new one is listed before the index has it. | Your Microsoft account's tokens, to Microsoft only: the Store checks that the account owns the game. |
| `licensing.mp.microsoft.com`, `login.live.com` | The licence of a Store title, and, each time Minecraft Dungeons or Dungeons II asks, the Store's signed statement of which of its products the account owns. The launcher hands that to the game, which sends it to Minecraft's services. | Your Microsoft account's tokens, the game's product IDs and a string of the game's own, to Microsoft only. |
| `go.microsoft.com`, `software-static.download.prss.microsoft.com`, `msdl.microsoft.com`, `marketplace.visualstudio.com`, `*.gallerycdn.vsassets.io` | Only for the UWP builds of Minecraft (up to 1.21.114), once: the Windows files wine-uwp runs on, read out of Microsoft's Windows 11 evaluation image, the debug symbols it needs for them, and the Store Engagement framework the game uses. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. Microsoft's symbol server is asked for the debug symbols of Windows DLLs by their names and build identifiers. |

**Signing in and playing online**

| Hosts | Why | What is sent |
|---|---|---|
| `login.live.com`, `account.microsoft.com`, `*.auth.xboxlive.com`, `sisu.xboxlive.com` | Signing in to your Microsoft account for the Store and Xbox Live. | Your Microsoft credentials, typed into Microsoft's own page, and the tokens it returns. |
| `xnotify.xboxlive.com` | Microsoft's public Xbox status page, asked only after a sign-in step failed, to tell an Xbox Live outage from a problem on your side. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |
| `userpresence.xboxlive.com`, `peoplehub.xboxlive.com`, `profile.xboxlive.com`, `achievements.xboxlive.com`, `images-eds-ssl.xboxlive.com`, `events.xboxlive.com`, `vortex.data.microsoft.com`, `*.playfabapi.com`, `multiplayer.minecraft.net`, `pocket.realms.minecraft.net` | Online play and launcher account avatar: presence, friends, achievements, gamerpic, Realms and multiplayer. | Your Xbox Live tokens and what the game itself would send: presence, profile gamerpic, achievements. |

**Browsing add-ons, mods and changelogs**

| Hosts | Why | What is sent |
|---|---|---|
| `api.mcpedl.com`, `mcpedl.com`, `www.curseforge.com`, `levimc.org`, `bedrock.graphics` | The add-on catalogue, LeviLamina mods and BetterRTX presets you browse or install. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. Search words when you search. |
| `raw.githubusercontent.com`, `minecraftpocket-servers.com` | The community server list (Wyze3306/bedrock-servers-list) and its servers' logos, covers, banners and pictures, shown in the game's Servers tab while the BedrockOnLinux server browser is on. Refreshed at most twice a day. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |
| `the servers of the community list` | How many players each server has online, at each launch while the BedrockOnLinux server browser is on, so the Servers tab can sort them, the ones that did not answer last. | One RakNet status request per server (UDP), the one the game itself sends to show a server's player count. No account, no identifier. |
| `feedback.minecraft.net`, `api.github.com` | The Minecraft and launcher changelogs, when you open them. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |
| `launchercontent.mojang.com` | Official Minecraft Launcher hero cover art for Bedrock versions, cached permanently on disk once downloaded. | A plain download request: your IP address and the launcher's name as User-Agent. No account, no identifier. |

**Reporting a problem (only when you press Send)**

| Hosts | Why | What is sent |
|---|---|---|
| `github.com` | The new-issue form of Wyze3306/BedrockOnLinux, filled in with your report, when no report relay is used. | Nothing by the launcher itself: your browser opens the form, and you submit it with your own GitHub account. |
| `reports.linesia.net` | The BedrockOnLinux report relay, which files your report as a public issue on github.com/Wyze3306/BedrockOnLinux. It keeps no copy and does not log your address. | The report exactly as the window shows it before you send: your title and comment, system information and log excerpts, with names, paths, addresses, account details and tokens removed. Your IP address, like any web request. |

The data file is how a fix reaches you without a new launcher release: new
anchors when a Minecraft build rearranges its menus, a rebuilt downloader, a
notice when Microsoft's sign-in is down. It is signed, and the launcher only
accepts it when the signature matches a key built into the launcher, so
neither the server it comes from nor anyone on the way can alter it. Every
download it points to is checked against a SHA-256 from that signed file.
[`updates.md`](updates.md) has the details.
