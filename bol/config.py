"""bol.config — constants, paths, repos and URLs (no logic, no side effects)."""
# SPDX-License-Identifier: MIT

import os
from pathlib import Path

APP = "bedrock-on-linux"
PRETTY = "BedrockOnLinux"
VERSION = "3.0.5"
# Published Flatpak identity; used to print a runnable command for that layout.
FLATPAK_APP_ID = "io.github.wyze3306.BedrockOnLinux"

HOME = Path.home()
XDG_DATA_HOME = Path(
    os.environ.get("XDG_DATA_HOME") or HOME / ".local" / "share"
).expanduser()
XDG_CONFIG_HOME = Path(
    os.environ.get("XDG_CONFIG_HOME") or HOME / ".config"
).expanduser()
DEFAULT_DATA = XDG_DATA_HOME / APP
LEGACY_DATA = HOME / ".local" / "share" / APP

# Resolve relocation before exporting DATA; imported path constants cannot be
# changed afterwards. BOL_HOME takes priority over the persistent pointer.
INSTALL_LOCATION_FILE = XDG_CONFIG_HOME / APP / "install_location"
LEGACY_INSTALL_LOCATION_FILE = HOME / ".config" / APP / "install_location"

_bol_home = os.environ.get("BOL_HOME", "").strip()
if _bol_home:
    _data_path = _bol_home
else:
    _data_path = str(DEFAULT_DATA)
    # Keep the pre-XDG pointer fallback so upgrades retain relocated data.
    _pointer_candidates = (INSTALL_LOCATION_FILE,)
    if LEGACY_INSTALL_LOCATION_FILE != INSTALL_LOCATION_FILE:
        _pointer_candidates += (LEGACY_INSTALL_LOCATION_FILE,)
    for _pointer in _pointer_candidates:
        try:
            if not _pointer.is_file():
                continue
            _custom_home = _pointer.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if _custom_home:
            _data_path = _custom_home
            break

DATA = Path(_data_path)
PROTON_DIR = DATA / "proton"
UMU_DIR = DATA / "umu"
COMPAT = DATA / "compatdata"
PFX = COMPAT / "pfx"
GAMES = DATA / "games"
CONTENT = DATA / "content"
CACHE = DATA / "cache"
LOGS = DATA / "logs"
MSA_DIR = DATA / "msa"
SETTINGS = DATA / "settings.json"

GDK_PROTON_REPO = "Weather-OS/GDK-Proton"
UMU_REPO = "Open-Wine-Components/umu-launcher"
UMU_VERSION = "1.4.3"
UMU_ASSET = "umu-launcher-1.4.3-zipapp.tar"
UMU_ARCHIVE_SHA256 = \
    "3f8fdc033f547afdb3408ea48ad07194769405148dcfa2b2f945b7fb368a33bb"
UMU_RUN_SHA256 = \
    "577181dbff2eccdaa78b411c0fd1aa7fde574028449c3e0e99f508536a76870e"
# The builds of Minecraft for Windows that came as UWP packages, 0.13 to
# 1.21.114 (#387, #472, bol.uwp), run on wine-uwp: Wine with Windows' UWP
# app model, from designgears/wine-uwp (LGPL-2.1-or-later). Everything it
# needs that the profiles can share lives in WINE_UWP: the runtime, the
# Windows files it borrows, the Direct3D runtime. The prefix is the
# profile's own, as the game's worlds and its Xbox sign-in are kept there.
WINE_UWP = DATA / "wine-uwp"
WINE_UWP_PREFIX = DATA / "wine-uwp-prefix"
# The wine-uwp commit the runtime is built from (scripts/build-wine-uwp.sh,
# .github/workflows/build-wine-uwp.yml), with third_party/wine-uwp/patches on
# top: what the UWP builds up to 1.21.114 need and wine-uwp does not have
# (third_party/wine-uwp/README.md). WINE_UWP_TAG is that tag, plus -p<n> for
# the n patches once the patched build is the one pinned below; the archive is
# then an asset of the launcher's file store, named after its own SHA-256.
WINE_UWP_UPSTREAM_TAG = "v2026.11.17"
WINE_UWP_SOURCE_COMMIT = "a55a17f354506a36e3f6d0d516def865e894c495"
WINE_UWP_TAG = "v2026.11.17-p10"
WINE_UWP_URL = ("https://github.com/Wyze3306/BedrockOnLinux/releases/download/"
                "files/wine-uwp-v2026.11.17-p10-2c3de82762ac-x86_64.tar.xz")
WINE_UWP_SHA256 = \
    "2c3de82762ac79fcade787f972b339691f6a500682b94f460c1090b9cf97486e"
# Microsoft's Windows 11 Enterprise evaluation ISO, which wine-uwp's own setup
# downloads: only the 2,700 files its manifest names are read out of it, by
# HTTP ranges (bol.wim). The size is the image wine-uwp was tested with.
WINDOWS_EVAL_ISO_URL = "https://go.microsoft.com/fwlink/?linkid=2334167"
WINDOWS_EVAL_ISO_SIZE = 7092807680
# Which Windows Update update holds each UWP build: MCMrARM's index, the one
# every UWP launcher has used since 2018. [version, update id, 0 = release].
MC_UWP_VERSIONDB_URL = ("https://raw.githubusercontent.com/MCMrARM/"
                        "mc-w10-versiondb/master/versions.json.min")
# It stops at 1.21.51. ddf8196's fork carries it on, from the same Windows
# Update queries, to 1.21.114, the last UWP release before 1.21.120's GDK
# package (#472). Read at the commit it was checked at: every row of the
# index above is in it with the same update id, and each build it adds is
# the x64 Microsoft.MinecraftUWP package of that version.
MC_UWP_VERSIONDB_FORK_URL = (
    "https://raw.githubusercontent.com/ddf8196/mc-w10-versiondb-auto-update/"
    "5fe86c15d6f7954674b072fc9ff0f29e7d9c1241/versions.json.min")
# DXVK and vkd3d-proton beside the exe, as wine-uwp's Minecraft profile asks:
# on Wine's own Direct3D the game's flip-model swap chain lags the mouse.
UWP_D3D_RUNTIME = (
    ("dxvk", "3.1.1",
     "https://github.com/doitsujin/dxvk/releases/download/v3.1.1/"
     "dxvk-3.1.1.tar.gz",
     "40565b4a724aadc4433fa4e010b4b23916d9b1f1baeee64e17186db94f54e608",
     ("dxgi.dll", "d3d11.dll")),
    ("vkd3d-proton", "3.0.1",
     "https://github.com/HansKristian-Work/vkd3d-proton/releases/download/"
     "v3.0.1/vkd3d-proton-3.0.1.tar.zst",
     "3cf2315522af5e43605ef6d3c41dad91387040bf97199934f3f7ab76caaa2f0c",
     ("d3d12.dll", "d3d12core.dll")),
)
# The Store Engagement framework the UWP builds depend on, which neither
# Windows nor the Store serves any more: Microsoft's Store Services SDK
# installer carries it, and the launcher reads it out of the MSI itself.
STORE_SERVICES_SDK_URL = (
    "https://marketplace.visualstudio.com/_apis/public/gallery/publishers/"
    "AdMediator/vsextensions/MicrosoftStoreServicesSDK/10.0.5/vspackage")
STORE_SERVICES_SDK_SHA256 = \
    "bfa19cd32ccd8954cf4305d5e5c5db92b6fa72f254edd89b14b038c2d237e11a"
STORE_ENGAGEMENT_APPX_SHA256 = \
    "90bb5222993ced8e8b848e60a9cc7df815f18b330a7ace21b3096b86a303a07d"
MINGW_CURL = "https://mirror.msys2.org/mingw/mingw64/mingw-w64-x86_64-curl-8.17.0-1-any.pkg.tar.zst"
# Its libcurl-4.dll becomes the game's XCurl.dll on the GE-Proton path.
MINGW_CURL_SHA256 = "928d63a65f2b47c313b2b8b5f34fe5bb5be2f388a00c1d32088d1b05cdb9c564"
CACERT_URL = "https://curl.se/ca/cacert.pem"

# Minecraft for Windows MSA application ID (matches MicrosoftGame.Config <MSAAppId>).
MSA_CLIENT_ID = "0000000040159362"
MSA_SCOPE = "service::user.auth.xboxlive.com::MBI_SSL"
MSA_CONNECT = "https://login.live.com/oauth20_connect.srf"
MSA_TOKEN = "https://login.live.com/oauth20_token.srf"
WINEGDK_REG = r"Software\Wine\WineGDK"
XBL_XODUS_HOME = DATA / "xbl-xodus-home"

# Exact WineGDK source used for the reviewed native-online engine.
WINEGDK_SOURCE_COMMIT = "75637b674e1f191e65753663c4c0c32bea05ba6e"
GDK_DEPS_URL = "https://github.com/minecraft-linux/mcpelauncher-gdk-dependencies/releases/download/v0.0.0"
GDK_DEPS_DLLS = ("libHttpClient.GDK.dll", "XCurl.dll")
# A third party's release under a tag that can be uploaded to again, and the
# DLLs run inside the game: only the reviewed bytes are installed. These are
# the ones every install since June 2026 has used (assets dated 2026-05-03).
GDK_DEPS_SHA256 = {
    "libHttpClient.GDK.dll": "718f0c6842c8e35d7cac5c18ec025404c83be03ec035f0d3904e70d6508b9e24",
    "XCurl.dll": "28443194e9860733f24294219bcb45226677636f9721d4bf145094d977f7161f",
}
# This OpenSSL XCurl payload avoids Wine secur32 failures against Azure and is
# built reproducibly by scripts/build-openssl-xcurl.sh.
OPENSSL_XCURL_SET = DATA / "xodus-xcurl" / "openssl-set"
OPENSSL_XCURL_REV = "504bb166e4e7"
# Integrity pin for the complete online-login payload.
OPENSSL_XCURL_ARCHIVE_SHA256 = "504bb166e4e737ad81c3ac8e7a917740b28478f69acd89e538c3bf921c29523f"
WINEGDK_OUT = PROTON_DIR / "GDK-Proton-xuser"
# Managed engines are accepted only when their archive and source identity
# match the reviewed pins below.
WINEGDK_PREBUILT_REPO = "Wyze3306/BedrockOnLinux"
# Every file the launcher downloads by itself -- the game engines, xodus-cli
# and its WebKitGTK runtime, the OpenSSL XCurl set -- is an asset of this one
# release of WINEGDK_PREBUILT_REPO (scripts/release-files.sh), so that its
# Releases page lists the launcher's versions and nothing else. A file
# published before the store existed has a release of its own (engine-<rev>,
# xodus-<rev>, xcurl-<rev>): launchers up to 3.0.0 and other projects
# download from those, and this one falls back to them.
FILES_TAG = "files"
# The commit alone does not identify vendored follow-up patches.
WINEGDK_SOURCE_MANIFEST_SHA256 = "fa0732f15ea9880d34178edf12b59ab93ab86874f47aa457cd9f82a48110f207"
# How the WineGDK prefix is built from that source, when not the way it first
# was: it is part of what the bytes are, so it is part of the name of the
# release that holds them (scripts/winegdk-release-tag.sh). "stripped"
# installs Wine's modules without their debugging sections.
WINEGDK_PREFIX_RECIPE = "stripped"
WINEGDK_BUILD_REV = "wow64-archs-native35"
# native22 carries the ntdll loader patches the Microsoft Store packages need:
# 0007 maps the main image from a descriptor, 0008 from a path so it survives
# the Steam Linux Runtime container. Their game executable stays encrypted on
# disk, so an engine without them cannot start the game -- which is why an
# unset pin here makes _verify_engine_archive() refuse every candidate rather
# than fall back. Produced by the reviewed build-engine.yml run of this branch,
# which refuses any archive that does not reproduce these bytes.
#
# It also carries the first Wayland driver of our own build (issue #180).
# native16 was published twice: once before that fix and once after, under the
# same release tag and the same file name, which replaced the bytes 2.2.2 was
# pinned against and left every fresh install of it rejecting the engine. A
# revision is a name for one set of bytes -- rebuild under a new one rather
# than overwrite a published archive.
#
# native18 adds the XSystem interface revisions of 0009: Minecraft 1.26.50
# ships the Xbox Live services thunks built against a newer GDK, which asks
# XSystem for an interface ID the engine refused, and friends and Realms never
# came up for a signed-in player (#266).
#
# native19 adds the Windows.Storage.Pickers.FileSavePicker of 0010, which every
# export Minecraft offers asks for -- a structure, a world, the album -- and
# which no engine had, so each of them stayed on its loading screen (#167).
#
# native20 binds the Wayland seat at the version its pointer listener
# handles (0011). Built against Bullseye's libwayland, the listener has no
# slot for the wheel event version 8 sends, and under the Wayland driver the
# first turn of the mouse wheel aborted the game (#296).
#
# native21 lets a title built against a newer Gaming Services run (0012).
# Minecraft Preview 1.26.70 asks for 7849, the runtime reports 6247, and the
# version check refused it, so it quit before its window opened -- on some
# launches only, because the switch that skips the check was read through
# uninitialised variables (#274).
#
# native22 makes GetProcessMemoryInfo report PrivateUsage (0013). Wine left
# the field unwritten, Minecraft read stack leftovers as its own memory use,
# and when that looked huge it gave players added to the world a default
# skin instead of theirs (#292).
#
# native23 shortens vkd3d-proton's frame-limiter busy-wait under Wine
# (#202), falls back to fsync on kernels without ntsync (0014), takes two
# per-frame Wine calls off Minecraft's main thread (0015, 0016) and serves
# the XGameEvent class achievements are graded from (0017, #152).
#
# native24 is native23 without what it never ran: Wine's modules are
# installed stripped of their debugging sections, and Wine Mono and the
# import libraries are left out. The code is the same; the engine is not
# 2.5 GB on disk any more, nor its archive 863 MB.
#
# native25 adds the ECMA-402 Intl object to jscript (0018): Minecraft
# Education signs in through the IE WebBrowser control, and the Microsoft
# account page it opens stayed an empty card without it (#351).
#
# native26 makes jscript call a method on the first use of an mshtml object
# instead of returning it (0019): the Office sign-in page Education opens
# first drew no form, because Knockout's first createElement got a function.
#
# native27 lets ieframe's WebBrowser control give OneAuth its window through
# SID_SShellBrowser (0020): Education's sign-in stopped on "Something went
# wrong [9zj22]" right after the e-mail address.
#
# native28 lets XUser sign in from the launcher's pre-auth alone (0021): the
# Xbox Live session is Xodus's now (#386), so there is no OAuth refresh
# token for the engine to trade, and the title token the pre-auth carries is
# what lets the game publish its own presence.
#
# native29 reads the XSTS age group claim word for word (0022), lets a Store
# title read its own executable back decrypted, as Windows shows it, so
# Minecraft Dungeons' self-check passes (0023, #383), keeps a window's frame
# and place across fullscreen switches on GNOME (0024, #324), and names the
# Vulkan device the game renders on in the launch log (0025, #333).
#
# native30 implements the Windows App SDK save picker Minecraft 1.26.65 asks
# for on every export (0026, #410, #401).
#
# native31 accepts a MicrosoftGame.config without an MSAAppId (0027), which
# Minecraft Dungeons' is: the engine refused it and the game quit at start
# (#420, #425).
#
# native32 exports RtlWow64SuspendThread (0028), which FEX-Emu calls on the
# ARM64EC engine (#455); it changes nothing for an x86-64 computer, and is
# built so that both engines come from one source.
#
# native33 answers a security query for an http:// URL without a request,
# where the first such URL a title opened took it down (0029), unlinks a
# woken wait-on-address entry before releasing it, Wine's fix for a crash
# after hours of play (0030, #483), and lets wininet accept
# INTERNET_OPTION_LISTEN_TIMEOUT, which Minecraft Education's sign-in sets
# (0031, #505).
#
# native34 serves the XGameInvite class Minecraft Dungeons registers with
# while it starts (0032, #541), and leaves an Unreal Engine title's main
# thread its COM apartment when the launcher asks for it (0033).
#
# native35 starts a Store title's other executables from the image map, which
# Minecraft Dungeons' sign-in page is drawn by (0034), keeps a window maximized
# behind its fullscreen, which left Minecraft black on GNOME (0035, #324),
# serves Minecraft Dungeons II's direct system calls when the launcher asks
# (0036, #537), implements the file open picker of Minecraft 1.21.120 (0037,
# #556), leaves held keys to the game under Plasma's Wayland (0038, #591),
# sends the Left Ctrl a desktop keeps to show the pointer (0039, #504), saves
# the vector registers xsavec leaves out (0040), and draws block edges from
# their own tile with the Legacy renderer (0041, #534). Its vkd3d-proton lets
# the game start one frame early while frames take longer than a refresh, when
# the launcher names the display's rate (#494). It also has Microsoft tell
# Minecraft Dungeons' own service that the account owns the game, through the
# launcher (0042, #599, bol/storebroker.py). Minecraft Dungeons II opens its
# own files through GLOBALROOT (0043) and finds what it needs to go online:
# its saves, its user, its tokens and its port, for that game alone (0044 to
# 0049, #537).
WINEGDK_ARCHIVE_SHA256 = "f295caf5a22c7d66e90a813b55894b10bf2dd5c67afcb093fa8e8c020e7f58cf"
# Build workflows verify this deterministic intermediate before reusing it.
WINEGDK_PREFIX_SHA256 = "a3e2abde4f6d99f297edc49c993eb791ae16aba2b83b8ef0c0cd79614dd85259"

# Experimental ARM64EC engine for aarch64 hosts (#250, docs/ARM64EC.md):
# the same WineGDK source built for arm64ec+aarch64(+i386, x86_64) on the
# GE-Proton11 aarch64 base, so Wine, vkd3d-proton, DXVK and the GPU driver
# run natively and FEX-Emu, inside the prefix, translates only the x64 game.
# Its revisions are counted on their own (arm64ec-native<n>) and name one set
# of bytes each, like the x86 ones. An empty rev means there is no published
# ARM engine and the launcher offers none; build-winegdk.yml and
# build-engine.yml read these pins when called with arch: aarch64.
WINEGDK_ARM64_BUILD_REV = "arm64ec-native5"
# The WineGDK source the ARM engine was built from. It moves to
# WINEGDK_SOURCE_MANIFEST_SHA256 when the ARM engine is next rebuilt: until
# then an x86 engine revision must not make the published ARM one refused.
# arm64ec-native5 is built from 0022 to 0042; native35 has 0043 to 0049 too.
WINEGDK_ARM64_SOURCE_MANIFEST_SHA256 = "a04af665eb53d967479f4f5cc6269962e35b6714dd78e3667b96150a10b13014"
WINEGDK_ARM64_ARCHIVE_SHA256 = "0a0b8873a5d6b3ee7aa99747c2e916d7e275ae14b3d70adabdb2c802cca7a378"
WINEGDK_ARM64_PREFIX_SHA256 = "df73b3b3f0c533be959147c5a7abf80675a277e18171b850581c858e4d0743fc"
WINEGDK_ARM64_OUT = PROTON_DIR / "GDK-Proton-xuser-arm64"

SELF_REPO = WINEGDK_PREBUILT_REPO

# Where the launcher points people who ask where it came from -- the two
# links Discord shows under a play session, and the ones printed elsewhere.
SITE_URL = "https://wyze3306.github.io/BedrockOnLinux/"
REPO_URL = f"https://github.com/{SELF_REPO}"
DISCORD_INVITE = "https://discord.gg/5YJq54Yhbu"

# Discord Rich Presence. Discord names the *application* in "Playing ...", so
# the application registered on discord.com/developers must be called like
# this launcher ("Bedrock on Linux"); the id below is the one it hands out.
# Empty means the feature is off everywhere, which is what a fork with no
# application of its own wants -- it must never advertise ours. While it was
# empty, the "Playing Minecraft" people saw was Discord recognising
# Minecraft.Windows.exe on its own, not this launcher. BOL_DISCORD_APP_ID
# overrides it.
DISCORD_APP_ID = "1576221860558020649"
# Rich Presence artwork. Each of these is either an asset key uploaded to the
# application (Rich Presence > Art Assets) or a full https:// URL, which
# Discord fetches and proxies itself -- and the URL form is why the image
# shows up at all here: an application can be configured and working while its
# Art Assets are still empty, and a key with no artwork behind it silently
# shows nothing. The default points at the icon this project already publishes
# on its own site, so the logo works with no developer-portal step. Empty
# means no image; the whole assets block is dropped when both are empty.
DISCORD_LARGE_IMAGE = f"{SITE_URL}discord-large.png"
DISCORD_SMALL_IMAGE = ""

# Minecraft is acquired through Xodus (GPL-3.0), which signs in to the user's
# own Microsoft account, obtains the title license and streams the MSIXVC
# package from the official Xbox CDN. It replaced a third-party repository that
# redistributed a DRM-stripped copy of the game. See third_party/xodus/README.md.
XODUS_SOURCE_COMMIT = "64d39eb87a56c7d0d7e7fde0b233654ac5477b0f"
# A patched binary is not the upstream commit's binary, so the rev names the
# patches too: <commit12>-p<n>, for the n patch files in
# third_party/xodus/patches. scripts/build-xodus-cli.sh derives it the same
# way, so adding a patch there and forgetting this makes the build produce an
# archive the workflow's assert cannot find -- which is the intended failure,
# not a silent replacement of a published one.
XODUS_REV = "64d39eb87a56-p18"
XODUS_ARCHIVE_SHA256 = "b6f85f719ade31ab88606526987ba8941aaf99cc37099a64290cdad1c7b0d088"
# The same rev built for aarch64 (experimental ARM64EC engine, #250), released
# under xodus-<rev>-aarch64 as xodus-cli-<rev>-aarch64.tar.gz. Empty = never
# published: the launcher then offers no native xodus-cli on ARM.
XODUS_ARM64_ARCHIVE_SHA256 = "6eaa8c7ce31ed8c6630b339e16e2bc1c74b5e04de0111acc9ac1a72305fe060a"
XODUS_DIR = DATA / "xodus"
XODUS_BIN = XODUS_DIR / "xodus-cli"
# xodus-cli links wry/tao unconditionally, so libwebkit2gtk-4.1 has to be
# loadable before main() runs -- not only for the sign-in window, but for the
# download and for `xodus-cli run`, which starts every encrypted game. Hosts
# that ship no WebKitGTK and cannot install one (SteamOS and other immutable
# images, issue #184) get this runtime instead: the closure of that stack,
# built by build-xodus.yml from the same pinned snapshot as xodus-cli.
XODUS_WEBVIEW_DIR = DATA / "xodus-webview"
XODUS_WEBVIEW_REV = "trixie-2"
# The snapshot.debian.org timestamp the runtime's packages are taken from,
# later than the one xodus-cli is compiled against (scripts/pin-apt-snapshot.sh)
# because Debian updates WebKitGTK within a stable release. 2.54, which reached
# trixie-security on 2026-10-02, is the first to draw a page with no EGL
# display; 2.52 aborted and left the sign-in window blank (#273). One line:
# build-xodus.yml reads it with grep + cut.
XODUS_WEBVIEW_SNAPSHOT = "20261008T000000Z"
# The first WebKitGTK that draws without an EGL display. An older one on the
# host hands the sign-in over to the bundled runtime when EGL cannot give it a
# display, instead of opening a window that stays blank.
WEBKIT_DRAWS_WITHOUT_EGL = (2, 54)
# Integrity pin for the CI-built runtime, produced by the reviewed
# build-xodus.yml run of this branch. Empty means "never published", and the
# launcher then reports the missing library instead of installing unverified
# bytes -- publish .github/workflows/build-xodus.yml and pin the SHA-256 it
# prints. One line, like every pin here: the build and CI checks read it with
# grep + cut, and a continuation makes them compare the variable name.
XODUS_WEBVIEW_SHA256 = "9685289ff178beaa74a6e8f1eea78e55c202176eadf25445d2e1670c8220064f"
# The compiled-in directory WebKitGTK spawns its helper processes from. Modern
# builds drop the WEBKIT_EXEC_PATH override (it is developer-mode only), so the
# bundled library carries this literal and the launcher rewrites it in place.
XODUS_WEBVIEW_EXEC_DIR = "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1"
# The aarch64 runtime (xodus-webview-<rev>-aarch64.tar.xz, released beside the
# aarch64 xodus-cli) and the helper directory its library carries.
XODUS_WEBVIEW_ARM64_SHA256 = "ed7fa489eca994680c2743d84ca35023a6a8831fc78ae5e6368cf8ebda9e8187"
XODUS_WEBVIEW_ARM64_EXEC_DIR = "/usr/lib/aarch64-linux-gnu/webkit2gtk-4.1"
# Xodus keeps its tokens in a file keyring (built with --features
# key-chain-file) instead of a D-Bus secret service, which does not exist in a
# Game Mode session or inside a Flatpak sandbox. It puts that file in $HOME,
# which is why xodus-cli is given a home of its own here: inside the Flatpak
# $HOME is a tmpfs thrown away with the sandbox, and a lost keyring is not
# merely a sign-out -- the next command provisions a *new* Microsoft device,
# and an account may hold ten before the Store refuses to license Minecraft at
# all ("Device group is full", issue #198). Under DATA the tokens persist
# wherever the rest of the launcher's state does, Flatpak included.
XODUS_HOME = DATA / "xodus-home"
XODUS_KEYRING = XODUS_HOME / ".xodus-keyring.ron"
# Where sign-ins made before that directory existed left their tokens.
LEGACY_XODUS_KEYRING = HOME / ".xodus-keyring.ron"

# GetBasePackage only ever answers with the current build, but Microsoft's CDN
# keeps the older ones reachable, and MinecraftBedrockArchiver/GdkLinks indexes
# where they live. That index holds no game data: every URL points at
# assets*.xboxlive.com, and Xodus still reads the package's own content id from
# the downloaded header and asks Microsoft for that licence, so the account
# still has to own Minecraft. It only restores the choice of build.
GDK_LINKS_URL = ("https://raw.githubusercontent.com/"
                 "MinecraftBedrockArchiver/GdkLinks/master/urls.json")
# The CDN serves these over plain HTTP only. The payload is AES-XTS encrypted
# and worthless without the licence, so this costs no confidentiality; the
# content id below is checked against every indexed URL so a bad or tampered
# index cannot point the downloader at a different product.
#
# Not every entry is Bedrock. "title" names the game an edition installs, and
# everything the launcher does to Minecraft itself -- its HBUI anchors, its
# options.txt, LeviLamina, the Editor, the server list, the world backups --
# is for "bedrock" alone. "catalogue" says where builds come from: "index" is
# the GdkLinks index above, which only knows Bedrock; "store" is whatever build
# the Store serves today, installed by product id into one folder that each
# update is a delta of. "exe" is None when the package's MicrosoftGame.config
# (or, for a UWP package, its AppxManifest.xml) is what names the executable,
# which is the only place that knows for sure.
# An entry without these keys is a Bedrock one (bol.games.edition_title).
MC_PRODUCTS = (
    {"id": "release", "product": "9NBLGGH2JHXJ", "channel": "release",
     "content_id": "7792d9ce-355a-493c-afbd-768f4a77c3b0",
     "name": "Minecraft for Windows", "beta": False,
     "title": "bedrock", "catalogue": "index", "short": "Stable",
     "exe": "Minecraft.Windows.exe"},
    {"id": "preview", "product": "9P5X4QVLC2XR", "channel": "preview",
     "content_id": "98bd2335-9b01-4e4c-bd05-ccc01614078b",
     "name": "Minecraft Preview for Windows", "beta": True,
     "title": "bedrock", "catalogue": "index", "short": "Preview",
     "exe": "Minecraft.Windows.exe"},
    # Unreal Engine 4, Direct3D 11 through DXVK. A 5.9 GB package; the Store
    # served 1.17.0.0 in November 2026.
    {"id": "dungeons", "product": "9P8MK4NC0LJB", "channel": None,
     "content_id": "911f6225-c9c8-4641-a6db-29d4ccafc666",
     "package_family": "Microsoft.Lovika_8wekyb3d8bbwe",
     "name": "Minecraft Dungeons", "beta": False,
     "title": "dungeons", "catalogue": "store", "short": "Dungeons",
     "exe": None},
    # Out on 2026-09-29 (issue #415), by Mojang and Double Eleven: Direct3D
    # 11, and Steam lists its own copy as Deck Verified. The Store page
    # (9NSN56SL5HC0) is a bundle; this is the game in it, an 11 GB MSIXVC
    # package for PC (an XVC one with another content id is the console's).
    {"id": "dungeons2", "product": "9P5786PJB9RP", "channel": None,
     "content_id": "c1c08142-2be1-4620-b13b-d84d58bd730d",
     "package_family": "Microsoft.MinecraftDungeons2_8wekyb3d8bbwe",
     "name": "Minecraft Dungeons II", "beta": False,
     "title": "dungeons2", "catalogue": "store", "short": "Dungeons II",
     "exe": None},
    # Bedrock's engine underneath, but its own game: none of Bedrock's
    # fixups apply. A 12.5 GB package; the Store served 1.18.19068.0 in
    # November 2026.
    {"id": "legends", "product": "9N98Z825TNFW", "channel": None,
     "content_id": "f8afac2c-44cd-4302-afc3-b6dc979e6656",
     "package_family": "Microsoft.BadgerWin10_8wekyb3d8bbwe",
     "name": "Minecraft Legends", "beta": False,
     "title": "legends", "catalogue": "store", "short": "Legends",
     "exe": None},
    # Not an Xbox title: a free Store app that Windows Update serves as a
    # plain AppxBundle, signed in to with a school or work account inside the
    # game (issue #351, bol.wustore). Its own "title": none of Bedrock's
    # fixups apply, and hiding Bedrock's sign-in button would take away the
    # only way into it. "xbox_live": False keeps the Xbox Live account and
    # its pre-auth away from it. "gameinput": False: it neither uses
    # GameInput nor ships its redist, and its mouse works without it.
    {"id": "education", "product": "9NBLGGH4R2R6", "channel": "education",
     "source": "windows-update",
     "family": "Microsoft.MinecraftEducationEdition_8wekyb3d8bbwe",
     "wu_category": "df31e196-d4c7-4a25-8e23-2788c261f328",
     "content_id": "ad6a119f-978a-62c1-5f10-c017dde2343a",
     "name": "Minecraft Education", "beta": False, "xbox_live": False,
     "gameinput": False, "title": "education", "catalogue": "windows-update",
     "short": "Education", "exe": "Minecraft.Windows.exe"},
    # Minecraft for Windows as it shipped up to 1.21.114: UWP packages, which
    # Windows Update still serves, run on wine-uwp (#387, bol.uwp). The same
    # product as "release", so it is the same copy: wine-uwp grants every app
    # a full licence, and the launcher asks the Store whether the account
    # owns Minecraft for Windows before it installs or starts one. Its own
    # "title", as none of the GDK build's fixups apply; "xbox_live": False,
    # as the game signs in to Xbox Live itself, through wine-uwp. No
    # "family": that is how a folder from outside the launcher is told
    # apart, and a GDK build has the same package name.
    {"id": "uwp", "product": "9NBLGGH2JHXJ", "channel": "release",
     "source": "wine-uwp",
     "uwp_family": "Microsoft.MinecraftUWP_8wekyb3d8bbwe",
     "wu_category": "d25480ca-36aa-46e6-b76b-39608d49558c",
     "content_id": "7792d9ce-355a-493c-afbd-768f4a77c3b0",
     "name": "Minecraft for Windows (UWP)", "beta": False,
     "xbox_live": False, "title": "uwp", "catalogue": "versiondb",
     # "exe" None: the package's manifest names it. Windows 10 Edition Beta
     # 0.14.x starts Minecraft.Win10.DX11.exe, and requiring
     # Minecraft.Windows.exe refused it as not installed although
     # wineuwp-install had installed it (#419).
     "short": "UWP", "exe": None},
)


def _legacy_install_location_file() -> Path:
    return HOME / ".config" / APP / "install_location"


def get_install_location() -> str:
    """Where the app's data directory currently resolves to."""
    return str(DATA)

def default_install_location() -> str:
    """The location used when no custom install location is set."""
    return str(DEFAULT_DATA)

def set_install_location(path) -> None:
    """Persist a custom data-directory location for future runs.

    Raises RuntimeError if BOL_HOME is set externally (relocation disabled).
    """
    if os.environ.get("BOL_HOME", "").strip():
        raise RuntimeError("Cannot change location when BOL_HOME is set externally")
    INSTALL_LOCATION_FILE.parent.mkdir(parents=True, exist_ok=True)
    INSTALL_LOCATION_FILE.write_text(
        str(Path(path).expanduser()), encoding="utf-8")
    legacy = _legacy_install_location_file()
    if legacy != INSTALL_LOCATION_FILE:
        legacy.unlink(missing_ok=True)

def clear_install_location() -> None:
    """Revert to the default location.

    Raises RuntimeError if BOL_HOME is set externally (relocation disabled).
    """
    if os.environ.get("BOL_HOME", "").strip():
        raise RuntimeError("Cannot change location when BOL_HOME is set externally")
    INSTALL_LOCATION_FILE.unlink(missing_ok=True)
    legacy = _legacy_install_location_file()
    if legacy != INSTALL_LOCATION_FILE:
        legacy.unlink(missing_ok=True)

def is_relocation_allowed() -> bool:
    """Return True if the data directory can be relocated via the GUI."""
    return not bool(os.environ.get("BOL_HOME", "").strip())
