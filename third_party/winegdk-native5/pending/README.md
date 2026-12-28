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
`.github/workflows/engine-bench.yml`, on the published prefix, except `0038`:
the bench builds Wine without its Wayland driver.

## 0034: start a title's other executables from the image map

Minecraft Dungeons reaches its menu and shows its Microsoft sign-in window,
which stays black. The page is drawn by Unreal Engine's embedded browser,
through `Engine/Binaries/Win64/UnrealCEFSubProcess.exe`. Like every executable
of a Store package it is ciphertext on disk; the launcher stages its plaintext
and lists it in `WINE_DLL_FILE_MAP`, but `0007` and `0008` only ever read the
main image from there, and `NtCreateUserProcess` read the file on disk and
refused it.

The process whose main image comes from the map now opens the others as well
and unlinks them, so that nothing is left staged behind it, and rewrites the
variable with descriptors for the processes it starts. `NtCreateUserProcess`
and the new process's loader both find an image by the inode of the file it
stands for. The descriptors are close-on-exec except across the start of
another Wine process, so a native program the title opens, a browser for
instance, inherits none of them.

The browser's own log says `WSALookupServiceBegin failed with: 8` at the same
moment (#565, #570). That is not the cause: Wine has only a stub of this
function, which always answers so, and Chromium then counts the network as
present. Its release builds write nothing when a helper cannot be started.

`scripts/engine-bench/mapped.py` runs that case: a title whose two executables
are scrambled on disk starts the second one directly, by a path in another
case, and from the second one itself.

## 0035: keep a maximized window maximized while it is fullscreen

Minecraft that starts in fullscreen on GNOME stays black, or shows a title bar
over a black window that ends above the bottom of the screen, until F11 (#324).

Wine asked the window manager for two things there, one after the other: make
the window fullscreen, then no longer maximized. GNOME Shell animates both. It
takes a picture of the window, stops taking new ones from Xwayland
(`_XWAYLAND_ALLOW_COMMITS = 0` on its frame), and goes on once Mutter has
moved or resized the window. The first request always does that. The second
one does when Mutter still had to take the title bar's room out of the frame,
which is most of the time; when it had not, nothing lets the picture go.

The maximized state now stays as it is while the window is fullscreen, which
is also what other applications do. Going fullscreen and back is one request
each way.

`scripts/engine-bench/gnome.py` starts the test window in fullscreen on a real
GNOME Shell 49, half of the time with a thread that looks at its messages
every 400 ms, as a game that loads. With the published engine 7 of 40 starts
stayed black, and GNOME's own trace ends in each on the second request
(`held`); with this patch none of 40 did, and no start sends that request.
GNOME leaves its animations out when it draws in software, so the bench turns
them on: without them it was 2 of 100, and none of 100.

## 0036: serve a title's direct system calls when asked

Minecraft Dungeons II stops while it loads, before it opens a window (#537,
#555). It makes some of its system calls itself, with a `syscall` instruction
in its own code and Windows' numbers, instead of going through `ntdll.dll`.
Nothing in Wine 11.1 sees those: Linux runs them as its own. Number 0x18 is
`NtAllocateVirtualMemory` on Windows and `sched_yield` on Linux, so the title
was told nothing went wrong, got no memory, and read address 0.

Wine 11.5 catches them with the kernel's Syscall User Dispatch (Linux 5.11).
This is that work, on our base. It is on only with
`WINEGDK_DIRECT_SYSCALLS=1`, which the launcher sets for Dungeons II alone:
while it is on, every system call of the process costs the kernel a look at a
flag. It makes Wine answer as Windows does; nothing of the title or of its
protection is read or changed.

Windows has a second way in, interrupt 0x2e, and says in
`KUSER_SHARED_DATA.SystemCall` which one a program is to use. Wine sets that
value to the one that asks for the interrupt, then refused it with an access
violation. It is served as well, with Wine's fix of November 2026, and for
every title: Linux has no system calls there to take it for.

A direct call is also served when `%gs` does not lead to the thread's own data,
which some protections do. That part is ours: Wine corrects `%gs` for calls made
through `ntdll.dll` only, and the test program stopped there.

`scripts/engine-bench/syscalls.py` runs a program that makes its own calls, by
both ways, on several threads, after every way back into it that Wine has (a
signal, an exception, an asynchronous call, a window's callback, a call to a
Unix half), with nine to eleven arguments and under a single step. It looks at
every register Windows keeps. The program passes on Windows 11 itself;
the published engine fails its first call the way the title did. It then stops
on purpose on an invalid instruction, to see that the crash report of a title
started this way is still written.

We have not tried the title itself. A player who compiled an engine of their
own says in #537 that this crash is gone and that the title then stops on an
illegal instruction, at `+0x7E8C0E4` in its own code. Their log does not hold
that instruction, so its cause is not known.

## 0037: implement the file open picker

Choosing a skin or a world to import closed Minecraft 1.21.120 (#556). Those
first GDK builds open the dialog through `Windows.Storage.Pickers`'
`FileOpenPicker`; later ones moved to the Windows App SDK's class of the same
name, the only one served so far. The older class was not registered, and the
game does not catch the exception it throws for that.

It is served next to the save picker of the same namespace, `0010`, with the
same dialog. The launcher registers the class in the prefix, as it does the
others (`wine_apply_winegdk_prereqs` in `bol/auth.py`).

`scripts/engine-bench/pickers.py` activates it as the game does and answers
its dialogs: one file, two files, and a dismissed dialog of each kind.

## 0038: leave the keys to the focused window

With Minecraft drawn through Wayland on Plasma, W walked and A, S and D did
nothing unless Ctrl was held, though all four could be typed in the chat
(#591, #592).

Since Plasma 6.7, Plasma's keyboard shows the accented variants of a letter
while its key is held in a text field. It takes the key for that, and sends the
window a press and a release at once. `w` has no variant in its table, and a
key pressed with Ctrl is left alone. `winewayland` declares every focused
window an ordinary text field, for as long as it has the focus, so the whole
game was one. KDE leaves that keyboard off by default, Fedora turns it on.

The driver now names the terminal purpose. Plasma's keyboard has let every key
of such a field through since the first version of this feature (6.7.0; read up
to 6.8.4). Input methods still compose, so the chat keeps them. Through XWayland
the game declares no text field, and its keys are not taken.

This comes from reading the sources of the driver, of KWin and of Plasma's
keyboard. It has been neither compiled nor tried on a desktop.

## 0039: send the modifiers a keyboard grab kept from the window

Ctrl+C, Ctrl+V and Ctrl+A did nothing in the chat and in command blocks with
Left Ctrl on Linux Mint, and worked with Right Ctrl (#504).

Cinnamon and GNOME can show where the pointer is when Left Ctrl is pressed. On
X11 their window manager takes the key for that with a grab, and gives the
window only the key that follows it. The window is told that both are down, and
Wine kept that to itself: the game, which follows the presses and the
releases, saw a plain C. Pressed on its own, or with W held first, Ctrl was
not seen at all.

The driver now sends the press of Ctrl when the grab starts. Should the game
look at its messages only once the grab is over, the press goes out right
before the key that ended it, and Shift and Alt with it if they are down. No
other key is sent, so the Tab of an Alt+Tab stays out of the game. The release
of Right Ctrl, when it was found after a grab, was sent as Left Ctrl's.

`scripts/engine-bench/keys.py` presses the shortcuts under Cinnamon's own
window manager, Muffin, with that option on. With the published engine every
one that has Left Ctrl fails and the one with Right Ctrl works, as reported.

One thing stays: the pointer can leave the window while Left Ctrl is held and
no other key has been pressed since. Wine gives the pointer up during any grab
of the keyboard, which the window manager needs to open its overview.

An engine that carries it needs no warning: `ctrl_key_problem` in
`bol/locatepointer.py` is then for older ones only.

## 0040: save the vector registers xsavec leaves out

Windows keeps `xmm6` to `xmm15` over a system call. Wine saves them with
`xsavec`, which leaves out registers that are all zero and says so in a header,
then reads them back without looking at the header. A program whose sixteen
vector registers were zero when it called Windows got those of an earlier call
back instead. This is Wine's own fix of December 2026 (its bug 60504) on our
base, for every title.

`scripts/engine-bench/syscalls.py` checks it with calls made through
`ntdll.dll`, which the published engine fails, and with direct ones, which an
engine with 0036 alone fails too. No report is known to come from this.

## 0041: interpolate at the centroid when a shader asks

With anti-aliasing on, the edges of far blocks had thin yellow, black or
reddish lines, the colours of other blocks; setting it to 1 removed them
(#534, and the pictures of #63).

A pixel at the edge of a face is shaded once, for its centre, which can be
outside the face. The game's textures are all in one atlas, so the shader then
reads the tile next to the right one. Minecraft avoids that by asking for the
coordinate inside the face (`linear centroid` in its block shaders). Wine's own
Direct3D 11, which draws through OpenGL, wrote a `FIXME` and dropped the word.
DXVK and vkd3d-proton keep it. The launcher uses Wine's own for the Legacy
compatibility renderer, which it also starts by itself where DXVK cannot use
the graphics card.

The word is passed on now, to both shader stages: Mesa does not link a pair in
which only one has it.

`scripts/engine-bench/edges.py` draws a wall of one grey tile with 4 samples
and counts the pixels that took a neighbour's colour, on OpenGL as Mesa offers
it and on 3.3. The published engine has 22213 of 161257, whether the shader
asks or not; with this patch there is none when it asks, and none through
DXVK 3.0.1 either. The game itself has not been tried, and #534 does not say
which renderer its player uses.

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

## Wiring them in

* `scripts/build-winegdk-bullseye.sh` and `scripts/build-winegdk-container.sh`:
  each patch and its SHA-256, applied after `0033`;
* `scripts/package-engine.sh`: each file in the provenance lists, and a
  `windows.storage.dll` without `Windows.Storage.Pickers.FileOpenPicker`
  refused, as it is for the other classes;
* `SOURCE-SHA256SUMS`: the new hashes of the files they touch; then the new
  hash of that file in both builders and in `WINEGDK_SOURCE_MANIFEST_SHA256`;
* `LATE_PATCHES` and `PINNED_SOURCE_FILES` in
  `tests/test_winegdk_source_delta.py`;
* the entries above, in `../README.md`.
