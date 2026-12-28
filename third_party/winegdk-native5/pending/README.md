# Engine patches waiting for the next engine release

A patch in this folder is written, but no engine build applies it yet.
Moving one into `third_party/winegdk-native5/` changes the engine: both
builders must apply it, `SOURCE-SHA256SUMS` must pin the files it touches, the
packager must list it, and `WINEGDK_SOURCE_MANIFEST_SHA256` and
`WINEGDK_BUILD_REV` in `bol/config.py` move to the new engine. That is a
release decision, so it is taken when an engine is published, together with
whatever other patches are waiting, not by the change that wrote the patch.
`tests/test_winegdk_source_delta.py` keeps the two states apart: every patch
directly in `winegdk-native5/` must be wired everywhere, and nothing here is.

The patches here are compiled on every change by
`.github/workflows/engine-bench.yml`, against the published prefix.

## 0042: open DOS files through GLOBALROOT

With `0036`, Minecraft Dungeons II stopped a little further, on an illegal
instruction at `+0x7E8C0E4` in its own code (#537). A log of its system calls
shows what comes right before. It asks for the name of the file its image is
mapped from, puts `\\.\GLOBALROOT` in front of it and opens that, for its
executable and for `Splitmap-Shipping.dat` beside it. Windows opens a file
through that link as by its own name. Wine answered three times that there is
no such file.

Wine's server knows the link and follows it to devices. File names are
resolved before they reach the server, and that part did not know it. It now
drops the link in front of a file name. Upstream Wine has the same gap, as of
December 2026. It is for every title; nothing of the title or of its
protection is read or changed.

`scripts/engine-bench/mapped.py` runs that case: the title, scrambled on disk,
reads its own plaintext through that name, then a file in no map, a missing
one and a device.

## 0043: serve XError, XGameProtocol and XPersistentLocalStorage

Unreal Engine's GDK layer asks for these three classes when Minecraft Dungeons
II starts, and got `E_NOTIMPL`. This is `patches/gdk/0008` of BedrockOnMacOS,
whose copy of the game quit without the first one. Nothing in them decides
anything for the title.

## 0044: serve XGameSave from the prefix

Minecraft Dungeons II keeps its settings there. Without the class it said that
its settings file is damaged, then `0041`, at every start (#537). Containers
are folders under `%LOCALAPPDATA%\XGameSave`; there is no cloud. This is
`patches/gdk/0014` of BedrockOnMacOS, with a fix: an update that writes a blob
twice kept the older one.

A player's Dungeons II starts without either message with it.

## 0045: send the requests Microsoft's XCurl makes

Minecraft Dungeons II keeps the GDK's own `XCurl.dll`, which makes its requests
with WinHTTP; Minecraft's is replaced by the launcher. It gives up on a request,
before it connects, when WinHTTP refuses an option, and Wine 11.1 refuses two:
how fast to fall back from IPv6 to IPv4, which it sets on all of them, and
compressed answers, which Unreal Engine asks for. The game's login failed so,
with `0063`. Both are accepted now. Answers are asked for uncompressed
(`Accept-Encoding: identity`): Wine decompresses them since, but the change is
too large to bring back.

A body of unknown length goes out in chunks that WinHTTP is to make
(`WINHTTP_FLAG_AUTOMATIC_CHUNKING`). Wine ignored that, and sent a length of
0 instead. It makes them now.

Tried with the game's `XCurl.dll` against a local server, with and without
TLS: bodies with and without their length given, on HTTP/1.1 and with HTTP/2
allowed, then each of 62 curl options, then those Unreal Engine sets together.
All arrive whole. The DLL is Microsoft's, so the bench does not have this check.

## 0046: name the device in a title's token

With `0045` the login of Minecraft Dungeons II reached PlayFab, which answered
401 `InvalidXboxLiveToken`, "Unidentified DeviceType." (#537). The engine asked
Xbox Live for that token with the account alone. The request now has the device
token, the title token and the key of the launcher's session, and is signed, as
`bol.auth.mint_xsts_from_preauth` does. If it is refused, the old request is made.

Tried against a local stand-in for `xsts.auth.xboxlive.com` that checks the
signature: with and without a title token, and refused. With it the game signs
in to PlayFab and to Minecraft's services.

## 0047: tell a title its user, its services and its port

Minecraft Dungeons II waits to be told who is signed in, asks for its linked
account by ID, wants tokens for its own PlayFab title and for Minecraft's
services rather than for Bedrock's, and asks for the UDP port of online play.
The launcher sets the variables for it. These are `patches/gdk/0011`, `0012`,
`0015` and `0018` of BedrockOnMacOS, unchanged.

## 0048: ask the launcher for a Store licence token

Signed in, the game has the Store say which of its products the account owns,
and said `0060` without an answer. The engine hands the question to
`bol/storelicence.py`, which has `xodus-cli license-token` (patch `0018` of
`third_party/xodus`) put it to Microsoft with the account of the Store sign-in.
An account without the game gets Microsoft's refusal. This is
`patches/gdk/0013` of BedrockOnMacOS, unchanged.

With `0042` to `0048` and that `xodus-cli`, a player's Dungeons II signs in and
loads the online hero of the account (#537).

## Wiring them in

* `scripts/build-winegdk-bullseye.sh` and `scripts/build-winegdk-container.sh`:
  each patch and its SHA-256, applied after `0041`;
* `scripts/package-engine.sh`: each file in the provenance lists;
* `SOURCE-SHA256SUMS`: the new hashes of the files they touch; then the new
  hash of that file in both builders and in `WINEGDK_SOURCE_MANIFEST_SHA256`;
* `LATE_PATCHES` and `PINNED_SOURCE_FILES` in
  `tests/test_winegdk_source_delta.py`;
* the entries above, in `../README.md`.
