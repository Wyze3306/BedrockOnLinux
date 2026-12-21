# wine-uwp: the runtime of the UWP builds

Upstream: https://github.com/designgears/wine-uwp (LGPL-2.1-or-later)
Pinned commit: `a55a17f354506a36e3f6d0d516def865e894c495` (tag `v2026.11.17`)

`bol.uwp` runs the UWP releases of Minecraft for Windows (0.13 to 1.21.114;
1.21.60 and later not tried yet) on wine-uwp: Wine 11.20 with Windows' UWP
app model. Upstream's own release starts 1.21.51 but none of the builds
before it. The patches here are what those builds need, found by starting
them (1.2.10, 1.10.7, 1.16.2):

| Patch | What stopped the game |
|---|---|
| `0001` kernel32: forward `ResolveDelayLoadsFromDll` | 1.16 and later call it from kernel32 at start-up (MSVC's `__HrLoadAllImportsForDll` on `fmod_X64.dll`). kernelbase has it, kernel32 did not export it: the game ended before its window opened. |
| `0002` mfplat: `MFCreateTelemetrySession` and two more stubs | The narrator builds an AudioGraph at start-up, and Windows' `Windows.Media.Audio.dll` delay-loads `MFCreateTelemetrySession` from mfplat. The missing export ended every build up to 1.20 (exception `0x505`). AudioGraph checks the session for NULL, so E_NOTIMPL with none is enough. |
| `0003` windows.services.store: `GetCustomerPurchaseIdAsync`, `GetCustomerCollectionsIdAsync` | Asked once the account is signed in (StoreContext slots 9 and 10). An E_NOTIMPL was an unobserved task exception (`0x80000003` after `_ExceptionHolder::ReportUnhandledError`) a few seconds after the title screen. They now complete with an empty string. |
| `0004` windows.ui.core.textinput: `TextUpdating` from `WM_CHAR` (#417) | Not a stop: typing in chat, a sign or any text box gave no character, while every key bound to a game action worked. The game reads typed text from its `CoreTextEditContext`'s `TextUpdating`, which Windows raises from TSF, and Wine's edit context never raised an event. While a context the app made (not XAML's) has the focus, a printable `WM_CHAR` sent to the CoreWindow becomes a `TextUpdating` over the app's selection; control keys stay keys. |
| `0005` windows.storage.pickers: dialogs on their own thread (#417) | Not a stop: after the Import dialog closed, Minecraft hid its pointer in the menus and kept it confined, until the window was switched away from and back. The dialog ran modal on the game's UI thread, inside the game's own call, so its window's deactivation and activation reached the game mid-call. As with Windows' broker, `Pick*Async` now returns at once and the dialog runs on a thread of its own; the operation completes when it closes. |
| `0006` windows.services.store: `CurrentApp.LicenseInformation` | 1.12 reads it on its view thread at start-up. Windows' `CurrentApp` asks the licence manager, an out-of-process server (`{22f5b1df-...}`) a prefix does not have, and the getter failed with `REGDB_E_CLASSNOTREG`: the window closed five seconds in, the process left running. `CurrentApp` is now Wine's, with the licence `StoreContext` already answers (active, not a trial, no end date, no product licences). |
| `0007` wineuwp: confine the hidden pointer (#473) | Not a stop: in game the pointer was not held in the window. Windows.UI confines a hidden pointer only in game mode, whose check (`WindowServer::IsInGameMode`) also wants an input site nothing sets here, so every pointer change, move and activation freed the pointer instead. Minecraft hides it and turns the camera from raw mouse input; under XWayland the X server stops seeing the mouse once the pointer leaves the window, so the camera stopped and the desktop's pointer showed over the game. While the CoreWindow is in front with its pointer hidden, mouse input now confines the pointer to the client area, and it is freed once it shows or the window is left (`WINE_UWP_NO_POINTER_CLIP=1` turns this off). Not yet tried in a game. |
| `0008` windows.system.profile.systemid: `HardwareIdentification.GetPackageSpecificToken` (#472) | 1.21.114 asks for a hardware token of its package at start-up. Wine had no `HardwareIdentification`: activating it failed with `CLASS_E_CLASSNOTAVAILABLE` (`0x80040111`) and the game stopped on a C++ exception (`0xe06d7363`) right after. The token's Id is now an ASHWID: the component types Windows lists, each value a hash of the prefix's machine GUID and the package family name, so it stays the same for a build in a prefix. Signature and Certificate are empty. |
| `0009` wineuwp: give the CoreWindow its frame as it is created (#423, #424) | Not a stop: on GNOME with mutter 48, under X11 as under Wayland, the game ran and drew but its window never showed. Windows.UI creates the CoreWindow as a popup, which winex11 makes an override-redirect X window and makes managed later, and wineuwp gave it a frame afterwards. mutter 48's frame client only follows the windows that were not override-redirect when they were created, so the frame never came, and mutter keeps a decorated window unmapped and iconic until its frame is there; winex11 took that for a minimize. The CoreWindow now gets its frame style while it is created, so its X window is managed from the start (`WINE_UWP_POPUP_CORE_WINDOW=1` keeps the popup). mutter 49 follows the change itself (`4d194b8e`). |
| `0010` winex11.drv: an `IconicState` without `_NET_WM_STATE_HIDDEN` is not a minimize (#423, #424) | Not a stop: with `0009` the frame came, but under Xwayland it came late, and the window still never showed. mutter keeps a decorated window iconic until its frame is there; winex11 took that for a minimize, or remapped the window to work around mutter, which made the frame start over. A window mutter minimizes also gets `_NET_WM_STATE_HIDDEN`, so an `IconicState` without it is now ignored, and taken for a minimize once the window manager adds it. On GNOME Wayland at scale 2 (2880x1800) 1.21.51 then shows its title screen in its frame within 5 seconds, and F11 goes full screen and back. |

The patches apply to Wine's tree after wine-uwp's `wine/` files are copied
over it (`wine/FILES`), so paths are Wine's (`dlls/kernel32/...`).

## Building

`scripts/build-wine-uwp.sh WORKDIR` does what wine-uwp's
`.github/workflows/release.yml` does at the pinned commit: the Wine release
that workflow names (checked against its SHA-256), the `wine/FILES` overlay,
these patches, `autoreconf -f`, a WoW64 build (`--enable-archs=i386,x86_64`),
then `packaging/build-dist.sh`. `.github/workflows/build-wine-uwp.yml` runs it
on ubuntu-24.04, where the glibc 2.38 floor `bol.uwp` checks for comes from.

The archive is named `wine-uwp-<rev>-<sha12>-x86_64.tar.xz`: `<rev>` is the
upstream tag plus `-p<n>` for the n patches, `<sha12>` the start of its own
SHA-256, since a Wine build is not byte-reproducible. The patched source goes
beside it as `wine-uwp-src-<rev>-<sha12>.tar.xz`.

## Pinning a build

1. `gh workflow run build-wine-uwp.yml --ref <branch> -f publish=true`
   publishes both archives in the file store (`files` release).
2. Pin what the run prints in `bol/config.py`: `WINE_UWP_TAG`, the URL of
   `WINE_UWP_ASSET` in the store, `WINE_UWP_SHA256`.

A new runtime keeps the prefix: `before_launch` runs wine-uwp's
`install-overrides.sh`, and the runtime folder is named after `WINE_UWP_TAG`,
so the previous one is removed once the new one is unpacked.

## Direct3D 11 builds

wine-uwp's Minecraft profile sets `dxgi=n;d3d11=n` for every build, but its
installer links DXVK beside the executable only when the executable names
`d3d12.dll`, which only 1.21.51 does. `bol.uwp.link_d3d_runtime` links
DXVK's `dxgi.dll` and `d3d11.dll` beside a build that names `d3d11.dll`
before each start, for builds installed before and after.

## Shaders compiled at start

The builds before RenderDragon (1.16.100 and older) compile the HLSL in
`data/shaders/hlsl` when they start, through D3DCompiler_47. Wine's compiles
them to nothing the game draws with: 1.16.2's title screen stayed black while
DXVK's frame counter showed 144 frames a second. Microsoft's D3DCompiler_47
draws it. wine-uwp's harvest list does not name it, so
`bol.uwp.ensure_d3dcompiler` reads `Windows/System32/D3DCompiler_47.dll` out
of the same evaluation image (about 15 MB, into `ext/windows-extra`), and
`link_d3d_runtime` links it beside such a build and writes
`WINEDLLOVERRIDES+=d3dcompiler_47=n` into the build's `local.env`.
wineuwp-launch reads `local.env` last; with `--defaults` it reads the
runtime's profile instead of the build's `profile.env`, so a line added to
the latter does nothing.

## Not solved yet

- 1.10.7 runs and presents frames, but its CoreWindow was never shown: DXVK's
  surface sat under a 1x1 window and no top-level window appeared. That was
  on GNOME, as 1.21.51 was before `0009`; not tried again with it.
- 1.2.10 reads `[this+0x28]+0x40` with the pointer still NULL in the game's
  own loop on the view thread (0x1408E1A3E), before DXVK's first present.
