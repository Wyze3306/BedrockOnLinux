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

## 0043: open DOS files through GLOBALROOT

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

## What the rest are for

`0044` to `0049` are what Minecraft Dungeons II needs to go online (#537),
after `0042`, which gives it the Store's licence token. They began as patches
of BedrockOnMacOS (multision/BedrockOnMacOS, `patches/gdk`), under
LGPL-2.1-or-later, and each says what was changed.

Minecraft asks the runtime for part of it as well, has always been refused, and
has always gone on without. So nothing changes for it: `0044`, `0045`, `0047`,
`0049` and the user, the network state and the port of `0048` are served only
with `WINEGDK_TITLE_SERVICES=1`, which `bol/launch.py` sets for Dungeons II
alone. The two audiences of `0048` have a variable each, and `0046` only acts
on what WinHTTP refused or ignored before.

`scripts/engine-bench/services.py` asks for all of it as the game does, with
the variable and without, with an account made up for it and a stand-in for
Xbox Live.

## 0044: serve XError, XGameProtocol and XPersistentLocalStorage

Unreal Engine's GDK layer asks for these three classes when Minecraft Dungeons
II starts, and got `E_NOTIMPL`. BedrockOnMacOS saw the game quit without the
first one. Nothing in them decides anything for the title.

## 0045: serve XGameSave from the prefix

Minecraft Dungeons II keeps its settings there. Without the class it said that
its settings file is damaged, then `0041`, at every start. Containers are
folders under `%LOCALAPPDATA%\XGameSave`, one set for each account; there is
no cloud. Repair keeps them (`_GAME_DATA_GLOBS` in `bol/prefix.py`).

Changed from BedrockOnMacOS's: an update that writes a blob twice keeps the
newer one, accounts do not share their saves, half of an interrupted update is
neither shown nor kept, a name too long for a path is refused rather than cut,
and a call in the background no longer uses handles the title may have closed.

## 0046: send the requests Microsoft's XCurl makes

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
0 instead. It makes them now. The header that announces them does not follow a
redirect that turns the request into a GET, where the server would wait for a
body.

The bench checks this without the game's `XCurl.dll`, which is Microsoft's.
With it, Asumji tried bodies with and without their length given, on HTTP/1.1
and with HTTP/2 allowed, then each of 62 curl options, then those Unreal Engine
sets together.

## 0047: name the device in a title's token

With `0046` the login of Minecraft Dungeons II reached PlayFab, which answered
401 `InvalidXboxLiveToken`, "Unidentified DeviceType." The engine asked Xbox
Live for that token with the account alone. The request now has the device
token, the title token and the key of the launcher's session, and is signed, as
`bol.auth.mint_xsts_from_preauth` does. If it is refused, the old request is
made.

## 0048: tell a title its user, its services and its port

Minecraft Dungeons II waits to be told who is signed in, asks for its linked
account by ID, wants tokens for its own PlayFab title and for Minecraft's
services rather than for Bedrock's, and asks for the UDP port of online play.

Changed from BedrockOnMacOS's: an event still in the title's queue when it
unregisters is not delivered, unregistering can wait for one that is, one
registered without a queue comes on the process's, and the trace of a token
request no longer has the whole address.

The bench has Wine's own task queues, not those of the engine's
`xgameruntime.dll.threading`, which is Microsoft's. With the latter some events
were lost, as if canceled: a C++ `bool` was read as a `BOOL`. The type is right
now in `xtaskqueue.h`. So try a change to these events on a whole engine too.

## 0049: answer for the Store's add-on licences

The game has the Store list the add-ons the account has a licence for, and does
not go online without an answer. The list is empty: there is no Store client
here to know better, and the licence token of `0042` is what tells the game's
services what is owned. Whether an owner of its add-ons misses anything by that
is not known yet.

It then closes its Store context, which was a stub that logged an error. It
does nothing now, for every title: that function returns nothing to read.

With these, `0042` and the launcher's side of it, a player's Dungeons II signed
in and loaded the online hero of the account. That was with the patches as they
came: an owner of the game has yet to try them with the changes above.

## Wiring them in

* `scripts/build-winegdk-bullseye.sh` and `scripts/build-winegdk-container.sh`:
  each patch and its SHA-256, applied after `0042`;
* `scripts/package-engine.sh`: each file in the provenance lists;
* `SOURCE-SHA256SUMS`: the new hashes of the files they touch; then the new
  hash of that file in both builders and in `WINEGDK_SOURCE_MANIFEST_SHA256`;
* `LATE_PATCHES` and `PINNED_SOURCE_FILES` in
  `tests/test_winegdk_source_delta.py`;
* the entries above, in `../README.md`.
