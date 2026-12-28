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

The patches here are compiled and tried on every change by
`.github/workflows/engine-bench.yml`, on the published prefix.

## 0042: ask the launcher for the title's license token

Minecraft Dungeons signs its player in and stops on "Unable to verify game
ownership", also for an account that owns it. It asks
`XStoreQueryLicenseTokenAsync` for a token in which Microsoft's licensing
service states, signed, what the account owns, and has its own service check
it. The runtime answered `E_NOTIMPL`.

The query now goes to the launcher, which has the player's Store session: a
request file in the folder `BOL_STORE_REQUESTS` names, and an answer beside it
(the format is at the top of `XStoreLicenseToken.c`). `bol/storebroker.py` gets
the token from Microsoft with `xodus-cli license-token`. The token is
Microsoft's or there is none; an account without the game is refused as it is
on Windows. An engine without this patch ignores the variable, and without the
variable the query fails as before.

`tools/licensetoken-probe.c` plays both the title and the launcher, and checks
a token, a refusal, an answer that is no token, a title that gives up, and
that nothing is left in the folder. It needs no account.
