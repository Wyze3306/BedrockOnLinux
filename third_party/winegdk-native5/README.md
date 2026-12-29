# WineGDK native Xbox and WinAppSDK file-picker delta

This engine targets WineGDK commit
`75637b674e1f191e65753663c4c0c32bea05ba6e`, on top of the reviewed r12
commit `432f414b251cc6d668404825a1d0f05eca807a70`.

The cumulative delta retains the native GDK identity, XUser, Xbox context and
Realms implementation developed in the earlier native delta. It also implements the
WinAppSDK 1.8 `Microsoft.Windows.Storage.Pickers.FileOpenPicker` runtime class
inside Wine's `windows.storage.dll` for both PE architectures.

The picker implementation provides the exact WinRT ABI used by Minecraft,
including the `Microsoft.UI.WindowId` factory, validated file-type filters,
single- and multiple-file selection, immutable result vectors, cancellation,
and `PickFileResult.Path`.
It delegates the desktop UI to Wine's `IFileOpenDialog`; closing the chooser is
reported as a successful null result instead of raising an exception. Async
results and completion delegates have explicit ownership rules to avoid the
use-after-free and reference-cycle hazards found in earlier prototypes.
The follow-up `0002` patch routes single-file selection through
`GetOpenFileNameW`. Wine's Common Item Dialog can destroy itself before
initialization inside Minecraft; the legacy dialog avoids that failing path
without changing the WinRT async result ABI. The modal chooser runs on the
calling apartment and returns an already-completed operation, so C++/WinRT
installs and invokes its completion handler without a cross-apartment
thread-pool callback. Multiple-file selection remains asynchronous on
`IFileOpenDialog`, with its private STA kept alive through completion.
Minecraft then converts the returned path with
`Windows.Storage.StorageFile.GetFileFromPathAsync`. The same patch implements
that missing static operation and the `IStorageItem` name and path properties
used by the game, without adding unused stream support.

The former Minecraft process-memory patcher remains removed. Online state
comes from XGame, XUser and XSAPI, while world and skin imports use the native
WinRT picker rather than a package-identity shim.

The `0003` patch keeps Minecraft's Windows Achievements URL and title ID intact.
For the exact `achievements.xboxlive.com` host it selects a separately minted
user-only XSTS token and its matching user hash, with a safe in-Wine user-only
fallback. Cached and live user hashes are accepted only as non-zero decimal
`uint64` values. The in-memory fallback cache is synchronized, refreshed on
demand and replaced after a forced refresh, while Android SISU tokens remain in
use for the services that require title binding, including PlayFab, multiplayer,
Realms and licensing.

The `0004` patch backports Wine's complete `IContextCallback` implementation
and its required COM interfaces for other WinRT continuations that cross
apartments.

The `0005` patch keeps the X11 client surface in client coordinates instead
of offsetting it by the Win32 visible-window frame. This prevents fullscreen
render surfaces from being placed inside their X11 parent, which otherwise
exposes the parent background along the top and left edges. It is a narrow
semantic backport of the client-surface geometry behavior introduced by
upstream Wine commit `b868cd31d6b`.

The `0006` patch stops the XStore composite from fabricating store answers.
Nothing implements the Microsoft Store behind it, yet its game-license query
completed with a hard-coded license and its associated-products query completed
with a zeroed result, which reaches the caller as `S_OK` plus a null
product-query handle. A signed-in Minecraft reads that as a store that answered,
marks its offer repository loaded and then walks the containers the enumeration
was supposed to fill, faulting on the first null one while the main menu is
still assembling (issue #171). Both queries now report
`E_GAMESTORE_NETWORK_ERROR`, which needs no task queue and leaves the caller's
async block untouched; the title retries a few times and continues with the
store disabled. The same patch teaches `XAsync` that a task queue this DLL does
not own may still belong to the native GDK threading sidecar, where
`QueryApiImpl` sends `CLSID_XThreadingImpl`: such handles are duplicated,
driven and closed through the implementation that owns them instead of being
silently replaced by a thread-pool queue of our own.

The `0007` patch lets the loader map the main image straight from a file
descriptor. Minecraft is no longer installed from a repackaged copy of the
game: it is downloaded from the Microsoft Store with the user's own account,
and the package keeps the segments it flags `KEEP_ENCRYPTED_ON_DISK` — the game
executable on GDK titles — encrypted at rest, exactly as on Windows. What sits
on disk is not a loadable PE, so there is nothing for `open_dll_file` to open.
The launcher decrypts the executable into anonymous memory at launch and passes
the descriptor through `WINE_DLL_FILE_MAP`, whose `<fd>:<nt-name>` entries
`open_main_image` now consults before touching the filesystem; the plaintext
never reaches a file. Without a match, or without the variable, the loader takes
its usual path unchanged. This is a port of `xodus-gaming/wine` commit
`183d5d90b62a`, using `RtlUnicodeToUTF8N` in place of the `locale_private.h`
helpers this Wine base predates, and carrying only the loader change: the
upstream commit's standalone C launcher is replaced by the launcher's own
Python implementation in `bol/launch.py`.

The `0008` patch lets a `WINE_DLL_FILE_MAP` entry name a file instead of a
descriptor, chosen by a leading `/`. `0007` alone is enough on a bare Wine, but
not through a container: Minecraft runs inside the Steam Linux Runtime, where a
descriptor number means nothing, and Wine died on `sendmsg: Bad file
descriptor` before drawing a frame. The loader now opens such an entry, unlinks
it immediately, and maps the descriptor it is left holding — so the decrypted
image has no name from the first instant and is reachable only through that
process, exactly as an anonymous mapping would be. The launcher stages it on
`/dev/shm`, which is RAM, so nothing reaches durable storage either. Descriptor
entries are unchanged, and a map with no matching entry still falls through to
the ordinary on-disk path.

The `0009` patch lets `XSystem` answer every interface revision the GDK
libraries Minecraft ships ask it for. The GDK serves one XSystem object behind
several interface IDs, and each library queries the one its headers were built
with: `libHttpClient.GDK.dll` asks for `1861cf2e-e18b-4834-a9f5-b4a4e6efb4cf`,
`PlayFabMultiplayerGDK.dll` for `6fd71f09-7513-49f0-89bc-bfaf5df6f852`, and
`Microsoft.Xbox.Services.GDK.C.Thunks.dll`, new with Minecraft 1.26.50, for
`67ce4bfc-b1d1-4ac7-bc3a-cb9219a97a85`. `QueryInterface` accepted only the
`dadc2895-34b0-4ef5-a83e-45114d629b80` revision `provider.idl` declares, so all
three were refused with `E_NOINTERFACE`. The first two carry on without it; the
Xbox Live services thunks do not, and on 1.26.50 a signed-in player got a game
that was half offline (issue #266). Measured on 1.26.51.1: Social showed no
friends, the Realms tab spun forever with its buttons disabled, and featured
servers kept a disabled Play button; with this patch Social counts the friends
online, Realms offers its invitations and featured servers can be joined. Each of
the three libraries calls one method through the interface it obtains, vtable
slot 4 — `XSystemGetXboxLiveSandboxId` with the size, buffer and used-size
arguments the flattened vtable already implements — so the one vtable answers
them all. The patch also makes `XSystemHandleTrack`, which registers a
handle-lifetime debugging callback, report success instead of `E_NOTIMPL`; no
callback is ever delivered.

The `0010` patch implements `Windows.Storage.Pickers.FileSavePicker`, the
system save picker every export Minecraft offers goes through: a structure
block's, a world's, the album's PDF and ZIP, a model's GLB. The game activates
the class, gives it its window through `IInitializeWithWindow`, fills
`SuggestedFileName`, `SuggestedStartLocation` and `FileTypeChoices`, and reads
the chosen path back from the `StorageFile` `PickSaveFileAsync` completes
with. Nothing registered or implemented the class, so activation failed with
`REGDB_E_CLASSNOTREG` and every export stayed on its loading screen (issue
#167). The picker lives in `windows.storage.dll` beside the WinAppSDK open
picker and follows the single-file open picker's shape: a modal
`GetSaveFileNameW` owned by the caller's window, filtered by the file-type
choices in the order they were inserted, which asks before replacing a file
and appends the default extension to a name typed without one; an operation
that is already complete when `PickSaveFileAsync` returns; a picked file that
exists afterwards, empty unless it was already there, and no file for a
dismissed dialog. The file is the `Windows.Storage.StorageFile` that
`windows.storage.applicationdata.dll` serves. `windows.storage.pickers.idl`
declares the `Windows.Storage.Pickers` types; its `PickerLocationId` shares its
C enumerator names with the WinAppSDK one, so `savepicker.c` is the only file
that includes it. Wine registers a class only when it updates a prefix, which
the engine's reproducible `wine.inf` timestamp never triggers, so the launcher
registers this one in the prefix before every launch.

The `0011` patch binds `wl_seat` no newer than the pointer listener can
handle. Version 8 of the seat makes the compositor send
`wl_pointer.axis_value120` for every turn of the mouse wheel, and
`wayland_pointer.c` adds a handler for that event only when
`WL_POINTER_AXIS_VALUE120_SINCE_VERSION` exists, which wayland-client defines
from 1.21. The engine is built against Bullseye's 1.18, so its listener ends
at `axis_discrete` (72 bytes in the native18 `winewayland.so`) while the seat
was still bound at version 8: under the Wayland driver, the first wheel event
found a NULL handler and libwayland aborted the game with "listener function
for opcode 9 of wl_pointer is NULL" (issue #296). Built against those headers,
the seat is now bound at version 7, where the wheel arrives as
`axis_discrete`, which the driver already turns into the same `WHEEL_DELTA`
steps; with newer headers nothing changes.

The `0012` patch lets a title built against a newer Gaming Services run.
`GDKC_InitAPI` refused every title asking for more than the 6247 this runtime
reports, and Minecraft Preview 1.26.70 asks for 7849: it quit with exit code 0
before its window opened, with nothing on screen to say why (issue #274). On
Windows the answer is a Gaming Services update; here there is none to install,
so the difference is now a warning and the title continues, its calls this
runtime lacks failing one by one like any other unimplemented call. The
`HKLM\Software\Microsoft\GamingServices` `IgnoreVersionMismatch` switch was
read with an uninitialised buffer size and value and tested with `FAILED()`,
which never sees the positive Win32 error `RegGetValueW` returns, so whether
the title was refused depended on the stack: the same build started with Wine
tracing on and quit with it off. Both are initialised and the result is
compared with `ERROR_SUCCESS`; the switch now only silences the warning.

The `0013` patch makes `GetProcessMemoryInfo` report `PrivateUsage`. Given a
`PROCESS_MEMORY_COUNTERS_EX`, kernelbase filled the short structure, set `cb`
to the short size and returned `TRUE`, so the caller read whatever its stack
held in the last field. Minecraft uses that field to estimate how much memory
it has left, and when the leftover looked like a huge figure it stored a
default skin for every player added to the world instead of their own, at
random and for the rest of the session (issue #292, found and fixed by
ItsClairton). ntdll already answers `ProcessVmCounters` with `VM_COUNTERS_EX`;
kernelbase now asks for it, fills `PrivateUsage` when the caller's buffer has
room for it and reports the `_EX` size in `cb`, as Windows does. `psapi.h`
gains the structure.

The `0014` patch brings back a fast synchronization path for kernels without
ntsync. Upstream Wine 11 dropped esync and fsync, so its only in-process
backend is the ntsync driver, which mainline Linux ships from 6.14: on Debian
13's stock 6.12, Debian 12's 6.1 and the 6.8 of Ubuntu 22.04 HWE and Linux Mint
21 and 22, every wait, `SetEvent`, mutex and semaphore operation was a
wineserver round-trip, and the wineserver serialised Minecraft's worker
threads behind one another. The patch is Valve's futex-based backend for
Wine's inproc sync framework from the `proton_11.0` branch of
ValveSoftware/wine (`b62913d8cab`, with the `054473d56e3` alignment fix),
developed by Elizabeth Figura with later work by Paul Gofman and others. The
wineserver still opens `/dev/ntsync` first and only falls back to fsync when
that fails and `WINEFSYNC` is set, which Proton does unless `PROTON_NO_FSYNC`
is given, so a kernel with ntsync behaves exactly as before; fsync itself needs
`futex_waitv`, Linux 5.16 or later. Adapted to this tree: the system
`<linux/ntsync.h>` stays in place of Valve's bundled copy, the per-game
workarounds Proton's loader enables are environment switches read by
`fsync_init()` and off by default, `<linux/futex.h>` is included on Linux
rather than behind a new configure check, and the server protocol files that
`tools/make_requests` generates are regenerated (protocol version 931), and
clients receive the shared memory over their server socket, as they receive
`/dev/ntsync`, so a Wine process started outside the wineserver's container (a
Flatpak app instance, with a `/dev/shm` of its own) still finds it. Both
builders also refuse a wineserver that lacks the fallback.

Measured on a Ryzen 5 5600 with Linux 6.16, hiding `/dev/ntsync` from the
whole game tree in a private mount namespace. A Win32 micro-benchmark gives,
with ntsync / without it / with `0014`: event ping-pong 90k / 26k / 95k round
trips per second, a semaphore fed to four threads 705k / 36k / 520k items per
second, a mutex shared by four threads 194k / 45k / 2.4M lock-unlock pairs
per second. In Minecraft 1.26.60, flying over the same saved world at
1600x900 with no frame cap, the wineserver did four times the work without
ntsync (4.4 to 5.2% of a core, 4,900 to 6,300 context switches per second,
against 0.8 to 1.5% and 570 to 1,300 with ntsync) and the game averaged 200
FPS over three runs against 224 for three runs on ntsync at the same machine
load (two more ntsync runs, made while the machine was busier, gave 92 and
125); one run without ntsync fell to 166 FPS with a 1% low of 18 FPS and a
506 ms frame. With `0014` and ntsync
hidden, the wineserver went back to 1.5% of a core and the game ran at 255
and 250 FPS. The machine was shared with other workloads, so FPS varied by
run more than by mode; the wineserver figures did not.

`SOURCE-SHA256SUMS` pins every source file changed by the cumulative r12 to
native5 delta and its follow-ups through `0049`. The Bullseye builder applies
the reviewed r12 and native patches when the target commit is unavailable,
always applies `0002` through `0049`, then verifies the complete resulting
source tree; the container builder does the same on the target commit. Each
patch is also pinned by its own SHA-256 in both builders and in the
packager. `0014` to `0017` were first applied around the manifest, so that the
`WINEGDK_SOURCE_MANIFEST_SHA256` the launcher checks against the installed
engine stayed valid for native22; native23 adds the files they change to the
manifest and moves that pin with it. Because the prefix release is named
after the manifest hash, the native23 prefix is published under a new name
and the native22 one stays as it was.

The `0015` and `0016` patches take two Wine calls Minecraft makes on every
frame off its main thread, the one that builds each frame and caps the frame
rate. `GetProcessMemoryInfo` opened `/proc/self/status`, read it through stdio
and ran up to six `sscanf()` per line before closing it; ntdll now keeps the
file open for its own process, rereads it with one `pread()` from offset 0 and
picks the six fields out with `strncmp()` and `strtoull()`, for the same
values. `get_timezone_info()`, behind `GetTimeZoneInformation`, ran
`gmtime()`, `mktime()` and `localtime()` on each of the game's four calls per
frame, and glibc stats the zone file in two of them; it now compares
`time(NULL)` with the second it last checked, as `SystemTimeOfDayInformation`
already does, and only then asks libc. Measured on the game's main thread at
about 600 FPS, the two calls went from 2.8% and 1.9% of its time to almost
nothing.

The `0017` patch serves the `XGameEvent` runtime class,
`{bbfbdcc7-bfe7-409b-a5ca-edf054960b4d}`, which `QueryApiImpl` refused with
`E_NOTIMPL`, so XSAPI dropped every in-game event Minecraft wrote, and with
them every achievement (issue #152): Xbox Live grades Minecraft's achievements
from these events and refuses a client-side unlock. Each event is appended as
one JSON line to the file named by `BOL_GAME_EVENT_LOG`; `bol/gameevents.py`
sets that variable and uploads the events to the Xbox Live event collector
with the player's own tickets while the game runs. Without the variable the
write is accepted and dropped. Measured on 2026-11-12 with Minecraft 1.26.60.5
in a survival world without cheats, the game writes its events in batches,
every few minutes and when it is paused; the launcher sent all 56 of the
session's events, the collector refused none, the account's
`BlockBrokenTotal` and `DistanceTravelled` stats grew by what they carried,
and crafting a wooden hoe unlocked "Time to Farm!" and "MOAR Tools". The
packager refuses an `xgameruntime.dll` built without the class.

The `0018` patch adds the ECMA-402 `Intl` object to jscript, at the level
Internet Explorer 11 shipped it (`NumberFormat`, `DateTimeFormat`, `Collator`),
and implements `String.prototype.localeCompare`. Minecraft Education signs in
through the IE WebBrowser control, which is Wine's mshtml with jscript; the
Microsoft account page it opens is a React app that reads `Intl` while it
renders, and with none the sign-in window stayed an empty card (issue #351).
native25 is the first engine built with it; the packager refuses a jscript.dll
without `Intl` in either architecture.

`0019` makes jscript call, not read, a property when `IDispatchEx::InvokeEx`
gets `DISPATCH_METHOD|DISPATCH_PROPERTYGET` with positional arguments. Since
upstream treats that pair as a getter in ES5+ modes, while jscript's own
`disp_call()` still sends it for a call with arguments when it cannot see a
script object yet, the first `document.createElement("div")` of a page came
back as the `createElement` function: the document's script object is only
created by that call. Knockout's Internet Explorer detection throws on it,
and the Office sign-in page Minecraft Education opens first
(`odc.officeapps.live.com/odc/v2.1/hrd`) then drew its background and no form
(issue #351). A getter takes no arguments, so the change leaves every
argument-less case upstream tests as it was. native26 is the first engine
built with it.

`0020` lets the WebBrowser control answer
`QueryService(SID_SShellBrowser, ...)` itself, through the shell browser its
document already gets, and makes `IShellBrowser::GetWindow` return the
browser's window instead of `E_NOTIMPL`. OneAuth, which signs Minecraft
Education in, asks for that window right after the e-mail address, to hook
the browser's thread. Both calls failed, and sign-in ended on "Something went
wrong [9zj22]" (issue #351). native27 is the first engine built with it.

`0022` makes `RequestXstsToken` read the age group claim of the XSTS token
the engine gets when it signs the player in by itself, without the
launcher's pre-auth. It compared the claim with `wcsncmp` as though that
returned true on a match, so every account landed in the wrong group:
`XUserGetAgeGroup` reported an adult as a child, a child as a teen and a teen
as unknown. The pre-auth path already read `xbl_age_group` correctly. This is
not what turns Minecraft's profanity filter back on at each launch (issue
#398): measured with the pre-auth's correct `Adult`, the game does that too.

`0023` lets a title read its own executable back as Windows would show it.
The Store package keeps the executable encrypted at rest and, on Windows, its
file system decrypts it on every read; here `0007` and `0008` map the main
image from the plaintext the launcher decrypts once, while the file under the
executable's name stays ciphertext. A title that checks itself then finds a
file that is not its own: Minecraft Dungeons stopped on "File corrupted!. This
application has been manipulated", the Themida packer's anti-file-patching
message (issue #383). The loader now opens the plaintext descriptor as a file
object named after the executable, through its `/proc/<pid>/fd` entry, so
`GetMappedFileName()` and the process image name give the executable as on
Windows instead of failing; it keeps that descriptor, and `NtCreateFile` gives
a plain read-only open of the executable's inode the plaintext.
`NtQueryFullAttributesFile` reports the plaintext's size rather than the
ciphertext's, which is padded to whole pages. A write, a delete, a
metadata-only open and every other file still reach the disk, and without a
mapped main image, or without `/proc`, nothing changes. Checked with a test
program packed by Themida's demo with anti-file patching on, run through the
encrypted-launch path: the stock engine shows the same dialog, this one starts
it.

`0024` keeps a window's frame and place when it goes fullscreen and back.
Minecraft's F11 and its fullscreen setting drop the window's caption and
cover the monitor, then take the caption back and restore the window. Under
GNOME's Mutter about every other switch went wrong (issue #324): the window
stayed maximized under the top bar, was minimized for a moment, came back
lower and smaller by its title bar's height, or lost the keyboard focus, so
that the next F11 went nowhere. winex11 now keeps the decorations of a mapped
window while it is fullscreen, since window managers draw none then anyway:
Mutter took the frame away, or unmanaged the window and managed it again, at
each change. It no longer takes as the window's the windowed rect Mutter
still reports for a frame after it has set the fullscreen state. Leaving
fullscreen, it lets the window manager put the window back at the rect it
had instead of asking for that rect again while Mutter still counts no frame,
and it waits for a size of the window's own before following the window
manager: Openbox first moves the window at the monitor's size, which the
Win32 side clamped and then asked for. Checked with a test program that
switches as Minecraft does, eight switches in a row, on GNOME 49 (Mutter and
Xwayland), KWin 6.7 (Xwayland) and Openbox on Xvfb: every switch ends
fullscreen or back at the windowed rect, with the keyboard focus. The stock
engine failed on GNOME and on Openbox.

`0025` makes `vkCreateDevice` print one line on a debug channel of its own,
`vkdevice`, for each device it creates: the device's name, vendor and device
IDs and driver version. On a laptop with two graphics cards nothing said which
one the game rendered on (issue #333): Proton turns DXVK's log off,
vkd3d-proton's info log does not name the device, and the `vulkan` channel
prints thousands of lines. The launcher runs every game with
`WINEDEBUG=-all,+vkdevice`, which costs one line per device, and `doctor`
reads it back from the last launch log. Measured on 2026-11-28 with
`tools/dxr-probe.c`: the line named the RTX 4060 the D3D12 device was created
on, and llvmpipe when `VKD3D_FILTER_DEVICE_NAME` chose it. The packager
refuses a `winevulkan.dll` without the line in either architecture.

native29 is the first engine built with `0022` to `0025`.

`0026` implements `Microsoft.Windows.Storage.Pickers.FileSavePicker`, the
Windows App SDK 1.8 save picker. Minecraft 1.26.65 moved every export from
the UWP picker of `0010` to this class: its executable no longer names the
UWP one, and carries `IFileSavePickerFactory`'s interface ID next to the open
picker's. Nothing implemented it, so activation failed and the export button
did nothing (issue #410). The interface IDs and the method order come from
`Microsoft.Windows.Storage.Pickers.winmd` in Microsoft's
`Microsoft.WindowsAppSDK.Foundation` 1.8 package, whose open picker IDs match
`0001`'s. The class is made through its factory from the owner's `WindowId`,
takes `SuggestedStartLocation`, `CommitButtonText`, `FileTypeChoices`,
`DefaultFileExtension`, `SuggestedFileName` and `SuggestedFolder`, refusing
what the Windows App SDK refuses, and `PickSaveFileAsync` completes with a
`PickFileResult`. Both save pickers now show the same `GetSaveFileNameW`
dialog, from `savepicker.c`, which opens in `SuggestedFolder` when that is an
existing directory. As the Windows App SDK does, the picked file exists
afterwards, empty unless it was already there, and a dismissed dialog
completes with no result. Checked with a test program that calls the class
as the game does, in both architectures: the dialog showed the suggested
name, the choice and the suggested location, the path came back with the
choice's extension, and a dismissed dialog gave no result; the UWP picker
still answers older builds. The launcher registers the class in the prefix
before every launch, as it does the UWP one, and the packager refuses a
`windows.storage.dll` without it. native30 is the first engine built with it.

`0027` lets `parse_game_config` accept a `MicrosoftGame.config` without an
`MSAAppId`. Minecraft Dungeons' config has a `TitleId` and `MSAFullTrust` but
no `MSAAppId`, and the parser took a `TitleId` without one for a malformed
file: `GDKC_InitAPI` failed with `E_GAMERUNTIME_GAMECONFIG_BAD_FORMAT`
(`0x8924010b`) and the game quit at once (issues #420, #425). Microsoft's
schema makes `MSAAppId` optional under `configVersion` 0 and pairs it with
`TitleId` only from `configVersion` 1, which the submission validator
enforces, not the runtime: the same package runs on Windows. Nothing in this
runtime reads the value, so an absent one is accepted, and one that is not
sixteen hexadecimal digits (the schema also allows a GUID) is left out with a
warning; XML the parser cannot read is still refused. The packager refuses an
`xgameruntime.dll` without that warning's text. native31 is the first engine
built with it.

`0028` is Valve's `RtlWow64SuspendThread` (proton_11.0, 775ac064a3a2), taken
as is. FEX-Emu's `libarm64ecfex.dll` and `libwow64fex.dll` import it and call
it when a process ends, to stop every other emulated thread; Wine 11.1 has no
such export, so on the ARM64EC engine the first emulated process to end with a
second thread aborted, and wineboot left no prefix (issue #455). It is a
64-bit export only, and the packager refuses an x86-64 `ntdll.dll` without it.
native32 and arm64ec-native2 are the first engines built with it.

`0029` answers `XNetworkingQuerySecurityInformationForUrlAsync` for a URL
without TLS without sending a request. The runtime sent a GET to the URL it
was asked about, to read the server's certificate, and libHttpClient asks
before every request and WebSocket it opens, whatever the scheme; the runtime
reads a `ws://` URL as `http://`. An `http://` connection has no
certificate: Wine's WinHTTP then fails `WINHTTP_OPTION_SERVER_CERT_CONTEXT`
without setting an error, `HRESULT_FROM_WIN32(0)` made that `S_OK` with a NULL
context, and `httpclient_ObtainThumbprints` read the context's `hCertStore`,
so the first `http://` URL a title opened took it down from a thread-pool
thread. It was found by reading the code, not from a report. Without TLS
there is no certificate to pin and no protocol to pick, so such a URL now gets
no thumbprints and the default protocols without a request, as Windows
answers this from local state; a certificate query that fails without an
error gives no thumbprints instead of a NULL dereference. An `https://` URL
still sends its GET. `tools/xnetworking-probe.c` asks the question through the
runtime's own interfaces: with native32's DLL an `http://` URL crashed it in
both architectures after one GET reached the server; with the patch,
`http://` and `ws://` URLs are answered with no request at all, and an
`https://` URL gets the same three thumbprints as before. The packager
refuses an `xgameruntime.dll` without the line it traces for such a URL.
native33 and arm64ec-native3 are the first engines built with it.

`0030` is upstream Wine's 81e52628 (Paul Gofman, October 2026), taken as is.
Wine 11.1's `RtlWakeAddressSingle` and `RtlWakeAddressAll` cleared a waiter's
`entry->addr` before they unlinked the entry, and `RtlWaitOnAddress` returns
without the lock once it reads NULL there. A waiter whose wait timed out in
between returned and reused the stack its entry was on, and the next wake in
that bucket read through the stale link: Minecraft stopped on a read of
`0x112` at `ntdll.dll+0x3a2d5` in native32 after hours of play (issue #483).
The wakers now unlink first and publish the NULL with a release store, and
the waiter reads it with an acquire load. A program hammering
`RtlWaitOnAddress` with a zero timeout and `RtlWakeAddressSingle` stopped
native32's Wine on that line three times out of three within 53 seconds;
with the unlink moved first, two three-minute runs went through 218 million
waits without a fault. native33 and arm64ec-native3 are the first engines
built with it.

`0031` lets wininet accept `INTERNET_OPTION_LISTEN_TIMEOUT` on a handle.
Minecraft Education's sign-in library sets it on the request it makes after
redeeming the sign-in code; Wine refused it with
`ERROR_INTERNET_INVALID_OPTION`, so every sign-in stopped on "Something went
wrong [53u4r]", error code 12009, after the password. Windows accepts the
option and does not use it, and the patch does the same. The packager refuses
a `wininet.dll` without it. native33 and arm64ec-native3 are the first engines
built with it.

`0032` serves the XGameInvite class. Minecraft Dungeons registers for Xbox
game invites while it starts; `QueryApiImpl` had no such class,
`{0651aae2-4012-4077-bf84-8b9097090e2c}`, and answered `E_NOTIMPL`, the only
class it refuses in issue #541's engine log, and the game quit with exit
status 1. A registration now succeeds, and its callback never runs, since
nothing here delivers an invite accepted outside the game. The two methods'
slots, and that the title quits without the class, were found by the
BedrockOnMacOS project, which reached the menu of the same Store executable
with it served (multision/BedrockOnMacOS, `patches/gdk/0016`). That run also
had the behaviour of `0033`, and `patches/gdk/0011` there, which sends the
signed-in user's change event and the connectivity hint through the title's
task queue and is not here. The packager refuses an `xgameruntime.dll`
without the class's `FIXME` text.

`0033` leaves the title's thread its COM apartment when
`WINEGDK_TITLE_APARTMENT=keep` asks for it. `InitializeApiImplEx2` joined the
calling thread, the title's main one, to the multithreaded apartment; Unreal
Engine then could not make it single-threaded, and
`CLSID_TF_InputProcessorProfiles` came back through a marshaller that has no
proxy for `ITfInputProcessorProfiles` (issue #541's log has both halves). With
the variable, which `bol/launch.py` sets for Unreal Engine titles only, the
runtime holds that apartment for the process with `CoIncrementMTAUsage`.
Without it nothing changes, so Minecraft itself is unaffected. BedrockOnMacOS
found that this makes Minecraft Dungeons II quit after creating its window
(`patches/gdk/0010`). The packager refuses an `xgameruntime.dll` without the
line it traces.

Neither patch was run with its game before it shipped: native34 and
arm64ec-native4 are the first engines built with them.

`0034` starts a title's other executables from the image map. Minecraft
Dungeons reaches its menu and shows its Microsoft sign-in window, which stays
black: the page is drawn by Unreal Engine's embedded browser, through
`Engine/Binaries/Win64/UnrealCEFSubProcess.exe`. Like every executable of a
Store package it is ciphertext on disk; the launcher stages its plaintext and
lists it in `WINE_DLL_FILE_MAP`, but `0007` and `0008` only read the main image
from there, and `NtCreateUserProcess` read the file on disk and refused it. The
process whose main image comes from the map now opens the others as well and
unlinks them, so that nothing is left staged behind it, and rewrites the
variable with descriptors for the processes it starts. `NtCreateUserProcess`
and the new process's loader both find an image by the inode of the file it
stands for. The descriptors are close-on-exec except across the start of
another Wine process, so a native program the title opens, a browser for
instance, inherits none of them. The packager refuses a Unix `ntdll.so`
without the line it traces.

The browser's own log says `WSALookupServiceBegin failed with: 8` at the same
moment (#565, #570). That is not the cause: Wine has only a stub of this
function, which always answers so, and Chromium then counts the network as
present. `scripts/engine-bench/mapped.py` runs a title whose two executables
are scrambled on disk: it starts the second one directly, by a path in another
case, and from the second one itself.

`0035` keeps a maximized window maximized while it is fullscreen. Minecraft
that starts in fullscreen on GNOME stayed black, or showed a title bar over a
black window that ends above the bottom of the screen, until F11 (#324). Wine
asked the window manager to make the window fullscreen, then no longer
maximized. GNOME Shell animates both: it takes a picture of the window, stops
taking new ones from Xwayland (`_XWAYLAND_ALLOW_COMMITS = 0` on its frame), and
goes on once Mutter has moved or resized the window. The second request does
not always do that. The maximized state now stays as it is while the window is
fullscreen, which is also what other applications do, so going fullscreen and
back is one request each way. `scripts/engine-bench/gnome.py` starts the test
window in fullscreen on a real GNOME Shell 49, half of the time with a thread
that looks at its messages every 400 ms: 7 of 40 starts stayed black with
native34, none of 40 with the patch.

`0036` serves a title's direct system calls when `WINEGDK_DIRECT_SYSCALLS=1`
asks for it, which `bol/launch.py` does for Minecraft Dungeons II alone (#537,
#555). That title makes some of its system calls itself, with a `syscall`
instruction in its own code and Windows' numbers, instead of going through
`ntdll.dll`, and Linux ran them as its own: number 0x18 is
`NtAllocateVirtualMemory` on Windows and `sched_yield` on Linux, so the title
was told nothing went wrong, got no memory, and read address 0. Wine 11.5
catches them with the kernel's Syscall User Dispatch (Linux 5.11), and this is
that work on our base. It is asked for because every system call of the process
then costs the kernel a look at a flag. It makes Wine answer as Windows does;
nothing of the title or of its protection is read or changed.

Windows has a second way in, interrupt 0x2e, and says in
`KUSER_SHARED_DATA.SystemCall` which one a program is to use. Wine sets that
value to the one that asks for the interrupt, then refused it with an access
violation. It is served as well, with Wine's fix of November 2026, and for
every title: Linux has no system calls there to take it for. A direct call is
also served when `%gs` does not lead to the thread's own data, which some
protections do; that part is ours. `scripts/engine-bench/syscalls.py` runs a
program that makes its own calls, by both ways, and passes on Windows 11
itself. The packager refuses a Unix `ntdll.so` that does not read the variable.

`0037` implements `Windows.Storage.Pickers.FileOpenPicker`. Choosing a skin or
a world to import closed Minecraft 1.21.120 (#556): those first GDK builds open
the dialog through this class, later ones through the Windows App SDK's class
of the same name, the only one served so far. The game does not catch the
exception it throws for a class that is not registered. It is served next to
the save picker of the same namespace, `0010`, with the same dialog, and the
launcher registers it in the prefix as it does the others
(`wine_apply_winegdk_prereqs` in `bol/auth.py`).
`scripts/engine-bench/pickers.py` activates it as the game does and answers its
dialogs. The packager refuses a `windows.storage.dll` without it in either
architecture.

`0038` leaves the keys to the focused window. With Minecraft drawn through
Wayland on Plasma, W walked and A, S and D did nothing unless Ctrl was held,
though all four could be typed in the chat (#591, #592). Since Plasma 6.7,
Plasma's keyboard shows the accented variants of a letter while its key is held
in a text field, and sends the window a press and a release at once.
`winewayland` declares every focused window an ordinary text field, for as long
as it has the focus, so the whole game was one. The driver now names the
terminal purpose, which that keyboard has let every key through for since the
first version of this feature (read up to 6.8.4). Input methods still compose,
so the chat keeps them. This comes from reading the sources of the driver, of
KWin and of Plasma's keyboard: it has not been tried on a desktop, and the
bench builds Wine without its Wayland driver.

`0039` sends the modifiers a keyboard grab kept from the window. Cinnamon and
GNOME can show where the pointer is when Left Ctrl is pressed. On X11 their
window manager takes the key for that with a grab, and gives the window only
the key that follows it, so the game saw a plain C for Ctrl+C (#504). The
driver now sends the press of Ctrl when the grab starts. Should the game look
at its messages only once the grab is over, the press goes out right before the
key that ended it, and Shift and Alt with it if they are down. No other key is
sent, so the Tab of an Alt+Tab stays out of the game. The release of Right
Ctrl, when it was found after a grab, was sent as Left Ctrl's.
`scripts/engine-bench/keys.py` presses the shortcuts under Cinnamon's own
window manager, Muffin, with that option on: with native34 every one that has
Left Ctrl fails, with the patch none does. One thing stays: the pointer can
leave the window while Left Ctrl is held and no other key has been pressed
since, because Wine gives the pointer up during any grab of the keyboard. The
packager refuses a `winex11.so` without the line it traces. An engine that
carries it needs no warning: `ctrl_key_problem` in `bol/locatepointer.py` is
then for older ones only.

`0040` saves the vector registers `xsavec` leaves out. Windows keeps `xmm6` to
`xmm15` over a system call. Wine saves them with `xsavec`, which leaves out
registers that are all zero and says so in a header, then reads them back
without looking at the header, so a program whose sixteen vector registers were
zero got those of an earlier call back instead. This is Wine's own fix of
December 2026 (its bug 60504) on our base, for every title.
`scripts/engine-bench/syscalls.py` checks it. No report is known to come from
this.

`0041` interpolates at the centroid when a shader asks. With anti-aliasing on,
the edges of far blocks had thin yellow, black or reddish lines, the colours of
other blocks (#534, and the pictures of #63). A pixel at the edge of a face is
shaded once, for its centre, which can be outside the face, and the shader then
reads the tile next to the right one in the texture atlas. Minecraft avoids
that by asking for the coordinate inside the face (`linear centroid`). Wine's
own Direct3D 11, which draws through OpenGL and which the launcher uses for the
Legacy compatibility renderer, dropped the word; DXVK and vkd3d-proton keep it.
It is passed on now, to both shader stages: Mesa does not link a pair in which
only one has it. `scripts/engine-bench/edges.py` draws a wall of one grey tile
with 4 samples: 22213 of 161257 pixels took a neighbour's colour with native34,
none with the patch. The packager refuses a `wined3d.dll` without it in either
architecture.

None of `0034` to `0041` was run with its game before native35, the first
engine built with them.

`0042` asks the launcher for a title's license token (#599). Minecraft Dungeons
signs its player in and stopped on "Unable to verify game ownership", also for
an account that owns it. It asks `XStoreQueryLicenseTokenAsync` for a token in
which Microsoft's licensing service states, signed, what the account owns, and
has its own service check it. The runtime answered `E_NOTIMPL`. The query now
goes to the launcher, which has the player's Store session: a request file in
the folder `BOL_STORE_REQUESTS` names, and an answer beside it (the format is
at the top of `XStoreLicenseToken.c`). `bol/storebroker.py` gets the token from
Microsoft with `xodus-cli license-token`. The token is Microsoft's or there is
none; an account without the game is refused as it is on Windows. Without the
variable the query fails as before.

`tools/licensetoken-probe.c` plays both the title and the launcher, and checks a
token, a refusal, an answer that is no token, a title that gives up, and that
nothing is left in the folder. It needs no account. Its author also signed in
and played Dungeons with this patch on native34's `xgameruntime.dll`. An
account without the game was not tried.

`0043` opens DOS files through `GLOBALROOT`. With `0036`, Minecraft Dungeons II
stopped a little further, on an illegal instruction at `+0x7E8C0E4` in its own
code (#537). A log of its system calls shows what comes right before. It asks
for the name of the file its image is mapped from, puts `\\.\GLOBALROOT` in
front of it and opens that, for its executable and for `Splitmap-Shipping.dat`
beside it. Windows opens a file through that link as by its own name. Wine
answered three times that there is no such file.

Wine's server knows the link and follows it to devices. File names are
resolved before they reach the server, and that part did not know it. It now
drops the link in front of a file name. Upstream Wine has the same gap, as of
December 2026. It is for every title; nothing of the title or of its
protection is read or changed. `scripts/engine-bench/mapped.py` runs that case:
the title, scrambled on disk, reads its own plaintext through that name, then a
file in no map, a missing one and a device.

`0044` to `0049` are what Minecraft Dungeons II needs to go online (#537),
after `0042`, which gives it the Store's licence token. They began as patches
of BedrockOnMacOS (multision/BedrockOnMacOS, `patches/gdk`), under
LGPL-2.1-or-later, and each says what was changed.

Minecraft asks the runtime for part of it as well, has always been refused, and
has always gone on without. So nothing changes for it: `0044`, `0045`, `0047`,
`0049` and the user, the network state and the port of `0048` are served only
with `WINEGDK_TITLE_SERVICES=1`, which `bol/launch.py` sets for Dungeons II
alone. The two audiences of `0048` have a variable each, and `0046` only acts
on what WinHTTP refused or ignored before. `scripts/engine-bench/services.py`
asks for all of it as the game does, with the variable and without, with an
account made up for it and a stand-in for Xbox Live.

`0044` serves XError, XGameProtocol and XPersistentLocalStorage. Unreal
Engine's GDK layer asks for these three classes when Minecraft Dungeons II
starts, and got `E_NOTIMPL`. BedrockOnMacOS saw the game quit without the first
one. Nothing in them decides anything for the title.

`0045` serves XGameSave from the prefix. Minecraft Dungeons II keeps its
settings there. Without the class it said that its settings file is damaged,
then `0041`, at every start. Containers are folders under
`%LOCALAPPDATA%\XGameSave`, one set for each account; there is no cloud. Repair
keeps them (`_GAME_DATA_GLOBS` in `bol/prefix.py`). Changed from
BedrockOnMacOS's: an update that writes a blob twice keeps the newer one,
accounts do not share their saves, half of an interrupted update is neither
shown nor kept, a name too long for a path is refused rather than cut, and a
call in the background no longer uses handles the title may have closed.

`0046` has WinHTTP send the requests Microsoft's XCurl makes. Minecraft
Dungeons II keeps the GDK's own `XCurl.dll`, which makes its requests with
WinHTTP; Minecraft's is replaced by the launcher. It gives up on a request,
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
body. The bench checks this without the game's `XCurl.dll`, which is
Microsoft's. With it, Asumji tried bodies with and without their length given,
on HTTP/1.1 and with HTTP/2 allowed, then each of 62 curl options, then those
Unreal Engine sets together.

`0047` names the device in a title's token. With `0046` the login of Minecraft
Dungeons II reached PlayFab, which answered 401 `InvalidXboxLiveToken`,
"Unidentified DeviceType." The engine asked Xbox Live for that token with the
account alone. The request now has the device token, the title token and the key
of the launcher's session, and is signed, as `bol.auth.mint_xsts_from_preauth`
does. If it is refused, the old request is made.

`0048` tells a title its user, its services and its port. Minecraft Dungeons II
waits to be told who is signed in, asks for its linked account by ID, wants
tokens for its own PlayFab title and for Minecraft's services rather than for
Bedrock's, and asks for the UDP port of online play. Changed from
BedrockOnMacOS's: an event still in the title's queue when it unregisters is
not delivered, unregistering can wait for one that is, one registered without a
queue comes on the process's, and the trace of a token request no longer has
the whole address.

The bench has Wine's own task queues, not those of the engine's
`xgameruntime.dll.threading`, which is Microsoft's. With the latter some events
were lost, as if canceled: a C++ `bool` was read as a `BOOL`. The type is right
now in `xtaskqueue.h`. So try a change to these events on a whole engine too.

`0049` answers for the Store's add-on licences. The game has the Store list the
add-ons the account has a licence for, and does not go online without an
answer. The list is empty: there is no Store client here to know better, and
the licence token of `0042` is what tells the game's services what is owned.
Whether an owner of its add-ons misses anything by that is not known yet. It
then closes its Store context, which was a stub that logged an error. It does
nothing now, for every title: that function returns nothing to read.

With `0043` to `0049`, `0042` and the launcher's side of it, a player's
Dungeons II signed in and loaded the online hero of the account. That was with
the patches as they came: an owner of the game has yet to try them with the
changes above.
