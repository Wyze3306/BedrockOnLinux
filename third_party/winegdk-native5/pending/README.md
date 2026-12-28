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

## Wiring them in

* `scripts/build-winegdk-bullseye.sh` and `scripts/build-winegdk-container.sh`:
  each patch and its SHA-256, applied after `0041`;
* `scripts/package-engine.sh`: each file in the provenance lists;
* `SOURCE-SHA256SUMS`: the new hashes of the files they touch; then the new
  hash of that file in both builders and in `WINEGDK_SOURCE_MANIFEST_SHA256`;
* `LATE_PATCHES` and `PINNED_SOURCE_FILES` in
  `tests/test_winegdk_source_delta.py`;
* the entries above, in `../README.md`.
