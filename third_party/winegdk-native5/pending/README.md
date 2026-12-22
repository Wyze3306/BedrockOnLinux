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

Both patches below are **unbuilt**: they were written and read against the
exported `75637b67` tree with `0002` to `0031` applied, where they apply in
order, and have been through no compiler. Neither has run with a game.

## 0032: serve the XGameInvite class (issue #541)

Minecraft Dungeons registers for Xbox game invites while it starts.
`QueryApiImpl` had no such class, `{0651aae2-4012-4077-bf84-8b9097090e2c}`,
and answered `E_NOTIMPL`; the game created its window and its Direct3D devices
and quit with exit status 1 (issue #541; #528 and the first title of #537
closed the same way). The class is now served: a registration succeeds, and its
callback never runs.

What is known, and from where:

* it is the only class the runtime refuses in issue #541's engine log, and each
  refused class is logged once;
* the BedrockOnMacOS project ran the same Store executable,
  `Dungeons\Binaries\Win64\Dungeons.exe`, on the same WineGDK runtime, found
  that it quits on this `E_NOTIMPL`, and reached its menu and sign-in with the
  class served (multision/BedrockOnMacOS, `patches/gdk/0016`, commit
  `e7725137`). Slots 3 and 4 are from there too;
* that run also had `0033`'s behaviour and a third change, `patches/gdk/0011`
  there, which sends the signed-in user's change event and the connectivity
  hint through the title's task queue. The third is not here, and whether
  Dungeons needs it for more than its online sign-in is not known.

## 0033: leave the title's thread its COM apartment when asked (issues #541, #537)

`InitializeApiImplEx2` joined the calling thread, the title's main one, to the
multithreaded apartment. Unreal Engine then could not make it single-threaded,
and `CLSID_TF_InputProcessorProfiles` came back through a marshaller that has
no proxy for `ITfInputProcessorProfiles`. Issue #541's log has both halves:

    0240:err:ole:CoMarshalInterface Failed to marshal the interface {1f02b6c5-...}, hr 0x80004002
    0024:fixme:ole:CoCreateInstanceEx no instance created for interface {1f02b6c5-...} of class {33c53a50-...}

With `WINEGDK_TITLE_APARTMENT=keep` the runtime holds that apartment for the
process with `CoIncrementMTAUsage` and leaves the calling thread to the title.
`bol/launch.py` sets the variable for Unreal Engine titles only; an engine
without the patch ignores it, and without the variable the patch changes
nothing, so Minecraft itself is unaffected.

BedrockOnMacOS found that this makes Minecraft Dungeons II quit after creating
its window (`patches/gdk/0010`). Whether it is enough to make the first Dungeons
quit is not known. Issue #537's Dungeons II stops earlier, before the runtime
is loaded, so this patch does not repair that crash.

## Wiring them in

* `scripts/build-winegdk-bullseye.sh` and `scripts/build-winegdk-container.sh`:
  both patches and their SHA-256, applied after `0031`;
* `scripts/package-engine.sh`: both files in the provenance lists, and an
  `xgameruntime.dll` without the text of 0032's `FIXME` ("a method after
  XGameInviteUnregisterForEvent") or of 0033's `TRACE` ("the title's thread
  keeps its own apartment") refused;
* `SOURCE-SHA256SUMS`: the new hashes of `dlls/xgameruntime/main.c`,
  `private.h` and `Makefile.in`, plus
  `dlls/xgameruntime/GDKComponent/System/XGameInvite.c`; then the new hash of
  that file in both builders and in `WINEGDK_SOURCE_MANIFEST_SHA256`;
* `LATE_PATCHES` and `PINNED_SOURCE_FILES` in
  `tests/test_winegdk_source_delta.py`;
* the two entries above, in `../README.md`.

With both applied, those files hash to:

    7882d179fb739b59aa15ac84b1ee880639891d3e3080760bc7922d8a9ac9521b  dlls/xgameruntime/main.c
    eacefb46e799fa57c6ea5e75a7103b7067d55cc82bcd4749601fd3104cad6b6a  dlls/xgameruntime/private.h
    b10d307b83ca3fe4f6d7d06e4ddf42ac7d25389022fe69068cf1162ac4fd55a9  dlls/xgameruntime/Makefile.in
    4dd5f19bbac784847a1897cc344b29ff90e5309f085ac8060300e2237c8e3c0b  dlls/xgameruntime/GDKComponent/System/XGameInvite.c
