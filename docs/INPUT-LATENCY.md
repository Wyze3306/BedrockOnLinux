# Input latency: mouse to screen (#150, #202, #494)

A player on 2.3.1 reported a camera that trails the mouse. This is what the
time from a mouse movement to the moved picture is made of, measured on the
real game, and what the launcher changes because of it.

## Results

Real game (Minecraft 1.26.60.5, a loaded Creative world standing still),
RTX 4060 with NVIDIA 550.163, headless gamescope at 1600x900 and 60 Hz.
40 injected camera motions per row; milliseconds after the motion, mean
[10th–90th percentile].

| Configuration | presented | shown |
|---|---|---|
| X11 client of Xwayland, vsync on (the default) | 73 [65–81] | **139** [131–147] |
| … `VKD3D_SWAPCHAIN_LATENCY_FRAMES=1` | 73 [66–80] | 139 [132–148] |
| … `VKD3D_SWAPCHAIN_LATENCY_FRAMES=2` | 71 [64–81] | 137 [130–149] |
| … *Keep the mouse inside the window* (Wine virtual desktop) | 72 [66–78] | 138 [132–145] |
| … paced by vkd3d-proton at 60 FPS (`BOL_FRAME_RATE=60`) | 61 [53–68] | 88 [81–94] |
| … paced at 59.82 FPS, just under the display (this change) | 60 [53–67] | **75** [57–92] |
| X11, vsync off, a 60 FPS cap (the launcher's up to 3.0.4) | 61 [54–68] | 113 [95–125] |
| X11, vsync off, uncapped (~1050 FPS) | 18 [15–19] | 42 [35–49] |
| cage (wlroots) + Xwayland, vsync on | 72 [65–79] | 154 [146–160] |
| cage + winewayland (`BOL_INPUT=wayland`), vsync on | 61 [53–67] | **73** [65–78] |

*presented* is the game's `vkQueuePresentKHR` of the first frame that moved:
everything the game itself does (input, simulation, a frame or more of
rendering). *shown* is gamescope compositing that frame. The two rows in cage
run gamescope → cage → the game, since winewayland needs `wl_subcompositor`,
which gamescope does not offer; the winewayland row counts 20 motions, since
only motions to the right reached the game through that nesting.

Whether it holds: the same world, a second train of 40 motions 90 s after
the first (*shown*, ms). gamescope's output runs at 60.00 Hz, and RandR
reports 59.95 Hz for it.

| vsync on, paced… | first train | 90 s later |
|---|---|---|
| not at all | 137 [131–144] | 141 [133–147] |
| at 60 FPS, the display's own rate | 89 [81–94] | 80 [73–85] |
| at 59.82 FPS, by the launcher (this change) | 75 [57–92] | 74 [62–89] |
| at 60 FPS by the game's own Max Framerate | 70 [63–76] | 69 [57–79] |

The paced rows spread wider: a frame paced just under the refresh lands
anywhere from just before a refresh to just after one, as its phase slides.

A Direct3D 12 test application (`tools/inputlat/latd3d.c`: raw input, a
waitable swap chain, a colour flip per motion) under the same Wine, DXVK dxgi
and vkd3d-proton isolates the swap chain from the game:

| Test application, 60 Hz | presented | shown |
|---|---|---|
| vsync on, `SetMaximumFrameLatency(1)` | 23 | 89 |
| vsync on, `SetMaximumFrameLatency(3)` | 56 | 122 |
| vsync on, no waitable object | 56 | 124 |
| … `VKD3D_SWAPCHAIN_LATENCY_FRAMES=1` | 24 | 91 |
| vsync on, latency 1, `VKD3D_SWAPCHAIN_IMAGES=2` | 25 | 91 |
| vsync on, latency 1, vkd3d-proton limiter at 60 | 8 | 34 |
| vsync off, limiter at 60 | 23 | 57 |
| cage + Xwayland, vsync on (windowed) | 54 | 107 |
| cage + winewayland, vsync on (windowed) | 8 | 25 |
| 144 Hz, vsync on | 10 | 37 |
| 144 Hz, vsync on, limiter at 144 | 5 | 26 |

## What the numbers say

- **Under Xwayland a vsync'd frame waits about four refreshes before it is
  shown.** The swap chain's present-wait (`vkWaitForPresentKHR`) returns
  0.3 ms after the present, when Xwayland passes the frame on, not when it is
  displayed. vkd3d-proton's frame-latency gating waits on exactly that, so
  neither the game's latency limit nor `VKD3D_SWAPCHAIN_LATENCY_FRAMES` ever
  sees the frames queued behind it: 66 ms between *presented* and *shown* in
  the game, 66 in the test application. `VKD3D_SWAPCHAIN_IMAGES=2` changes
  nothing (NVIDIA's minimum is 3), and MAILBOX hangs the swap chain on this
  driver under Xwayland.
- **Minecraft already asks for the lowest latency.** It calls
  `IDXGISwapChain2::SetMaximumFrameLatency(1)` and waits on the frame-latency
  object right after creating its swap chain (read from the decrypted
  1.26.60.5 image; *Enabling frame latency handles* in its log is that path).
  So `VKD3D_SWAPCHAIN_LATENCY_FRAMES` has nothing left to cut: 1, 2 and 3
  measure the same. It does cut a frame per step in an application that runs
  further ahead (test application with latency 3: 125 / 108 / 89 ms).
- **The virtual desktop is not the delay.** *Keep the mouse inside the
  window* measures the same as a plain window, in the game and in the test
  application.
- **Pacing the game at the display's rate empties the queue.** Unpaced, the
  game renders as fast as images come back: it waits 11.6 ms (median) in
  `vkAcquireNextImageKHR` for one, all three being held by Xwayland and
  gamescope, and the frame it then draws waits behind the other two. Paced
  by any limiter at the display's rate, that wait drops to 0.01 ms and the
  queue with it: 139 → 75 ms, still 74 ms 90 s later. The launcher's pace is
  just under the rate the display runs at, since there the display always
  takes frames faster than the game makes them and no queue can build up
  again; at the display's own rate the two clocks drift against each other,
  and vkd3d-proton's limiter at 60 FPS measured 89, then 80 ms. The game's
  own Max Framerate at 60 does as well as the pace (70, then 69 ms), but it
  waits by spinning a whole core in Wine's message loop, which is why the
  launcher paces the game just under it with vkd3d-proton's (#202).
- **winewayland halves it.** With true presentation feedback from the
  compositor the present-wait means *shown*, and the frame reaches the
  screen one refresh after the game presents it: 73 ms against 154 for the
  same game through cage's Xwayland.
- The rest is the game: about four frames from the motion to its own
  present at 60 FPS, 18 ms at 1050 FPS.

## What changed

Under Xwayland (an X11 game on a Wayland desktop, or in gamescope), with
vsync on and no limit of the player's under the refresh rate, the launcher now
paces Minecraft at the display's rate less 0.2 % (60 Hz → 59.88 FPS,
143.85 Hz → 143.56 FPS): 139 → 75 ms at 60 Hz in the table above. The
margin covers a reported rate a little off the real one (RandR says 59.95 Hz
for gamescope's 60.00). The cost:

- vkd3d-proton's limiter thread, which ends each wait spinning: a twentieth
  of a core at 60 FPS with engine native23, which shortened that spin (a
  fifth before it, #202). This undoes, under Xwayland only, the saving
  47b689a made for vsync'd games.
- One repeated frame every 8 s at 60 Hz (3.5 s at 144 Hz), where the pace
  falls a whole refresh behind the display.

*Limit frame rate to the display* in Settings ▸ Advanced turns it off. A plain
X11 server is left as it was: that queue was not measured there.

The pace needs its decimals, which `VKD3D_FRAME_RATE` cannot carry through
Proton: GE-Proton's protonfixes takes it out of the environment and passes
it on as DXVK's `dxgi.maxFrameRate`, a whole number, so `59.88` is no limit at
all (the reason the launcher's other caps are whole numbers, rounded up). Wine
also adds the prefix's `HKCU\Environment` to the environment of every process
it starts, behind Proton's back, and vkd3d-proton reads its own
`VKD3D_FRAME_RATE` there with decimals, ahead of the limit DXGI passes it. So
a `VKD3D_FRAME_RATE` that is not a whole number now goes into the prefix's
environment before the game starts, and every other launch removes it.

`VKD3D_SWAPCHAIN_LATENCY_FRAMES` stays at vkd3d-proton's default: the game's
own latency limit of 1 already bounds what it would.

## Not changed, for a decision

winewayland by default on Wayland desktops would halve the delay without the
limiter's cost. It was measured in cage only, nested in gamescope with the
game and headless with the test application, where its full-screen popup
window stalls after one frame and, nested, only rightward motions reached the
game. It needs a run of the game on a real GNOME or KDE session first, and on
an Intel or AMD card. Since #494 it is one click away, in Settings ▸ Advanced
▸ Graphics ▸ *Game window*.

## Measured again on 3.0.0 (2026-11-28)

Minecraft 1.26.65, engine `native28`, the same headless gamescope at
1600x900 and 60 Hz, a Creative world at render distance 16, standing at
0,0 then turning the camera for 20 s. The machine ran other work meanwhile
(load 22–33 on 12 threads), so the absolute numbers are higher than above;
the configurations were measured back to back under the same load.

| Configuration | shown, ms | turning: average FPS | turning: 1% low |
|---|---|---|---|
| vsync on, no pace (2.3.1) | 137 [109–160] | 56 | 22 |
| vsync on, paced at 59.82 FPS (3.0.0 default) | **102** [82–116] | 56 | 22 |
| vsync off, 60 FPS cap | 94 [74–111] | 59 | 21 |
| vsync off, 240 FPS cap | 87 [66–104] | 60 | 19 |
| vsync off, uncapped | 92 [76–113] | 66 | 19 |
| paced, *Improved Input Response* on | 98 [80–126] | 50 | 16 |

- The pace still takes about a third off the delay.
- **The pace does not cause the stutter.** The frame times while turning have
  the same spikes with and without it (1% low 22 FPS both), and the same
  again standing still (28 and 27). Here they come from the load on the
  machine: the game's main thread used 22% of a core and the GPU 25% at a
  low clock, so the game waited for a CPU to run on, not for work. Uncapped,
  it reached only 66–70 FPS for the same reason, so the caps above 60 could
  not show their lower delay.
- *Improved Input Response* changed nothing measurable; that run was also
  the most loaded one (load 33).
- Respawning in a single-player world (`/kill` far from spawn and near it,
  after four 3000-block teleports) froze nothing: worst frame 47–275 ms.
  The freeze reported on respawn needs other players around, which this
  setup cannot sign in to.
- Full screen with *Keep the mouse inside the window* (F11 in the virtual
  desktop): the picture fills the screen, with no white band and the
  hotbar on screen (d608b6f).

## The game's window on a Wayland desktop (#494, 2026-12-13)

A player on an i7-1370P (Iris Xe, Mesa's ANV driver), KDE Plasma 6.7 on
Wayland, reported 48–52 FPS in a world with vsync off and a heavy delay
between the mouse and the picture, "with wayland mode on in the launcher".
That switch is *Launcher display backend*, which sets `QT_QPA_PLATFORM` for
the launcher's own window and nothing else. The game's window is the
`input_backend` setting (`BOL_INPUT`), which had no switch in Settings, and
Automatic is XWayland: the game most likely drew through XWayland all
along.

The test application, in cage 0.2.0 (wlroots 0.18) running headless on the
RTX 4060 (NVIDIA 550.163) at 1280x720 and 60 Hz, under the engine's Wine
(native32), DXVK dxgi and vkd3d-proton 3.0.1; windowed, since winewayland's
full-screen popup stalls in cage. Motions went through cage's virtual
pointer (`wlinj`), and *shown* is the first composited frame that moved
(`wlcap`). 40 motions per row, milliseconds after the motion, mean
[10th–90th percentile], then the time per frame. *GPU 18 ms* loads the
GPU so that each frame takes 18 ms, a card that cannot hold 60 Hz as the
player's makes 50 FPS; *CPU 18 ms* spends the same time on the CPU instead.

| Load, configuration | XWayland | winewayland |
|---|---|---|
| light, vsync on | 89.9 [84.5–96.5], 16.3 ms | 25.7 [19.8–30.6], 16.6 ms |
| light, vsync on, paced at 59.88 FPS | 33.4 [18.1–46.5] | 23.4 [16.6–30.5] |
| light, vsync off, a 60 FPS cap | 26.9 [13.8–39.0] | 17.1 [5.2–31.4] |
| light, vsync off, paced at 59.88 FPS | 30.2 [22.5–37.8], 16.7 ms | 17.9 [10.4–27.1], 16.7 ms |
| light, vsync off, uncapped | 25.2 [19.5–31.9], 0.7 ms | 10.2 [4.6–16.8], 0.3 ms |
| GPU 18 ms, vsync on | 56.5 [46.2–67.2], 18.3 ms | 46.8 [35.2–58.8], **32.5 ms** |
| GPU 18 ms, vsync off, 60 FPS cap | 56.0 [44.9–67.7], 18.0 ms | 40.2 [29.8–48.6], 18.5 ms |
| GPU 18 ms, vsync off, uncapped | 65.2 [55.5–76.7], 20.4 ms | 39.0 [30.0–49.6], 19.0 ms |
| CPU 18 ms, vsync on | 39.2 [26.0–51.2], 18.8 ms | 51.5 [39.8–63.0], **32.6 ms** |
| CPU 18 ms, vsync off, 60 FPS cap | 42.7 [31.3–61.6], 19.0 ms | 38.8 [28.0–49.3], 18.9 ms |
| CPU 18 ms, vsync off, uncapped | 40.0 [29.6–50.6], 19.1 ms | 45.3 [35.2–53.9], 19.9 ms |

What the launcher now does through winewayland with vsync on, against FIFO
before. The *now* column is the matching vsync-off row above, paced or
capped at the display's rate (a cap that frames of 18 ms never reach):
vkd3d-proton picks mailbox with vsync off, and keeps it whatever the game's
sync interval once `VKD3D_SWAPCHAIN_PRESENT_MODE` asks for it. Checked with
vsync on in the application, 10 motions at nice 19 while the machine ran a
game (so a check, not a measurement): mailbox paced at 59.88 FPS held 16.70
ms a frame with a light load, and 18.6 ms with the CPU loaded, shown in 39
ms; FIFO beside it fell to 32.5 ms a frame, shown in 55.

| winewayland, vsync on | FIFO (before) | mailbox, paced (now) |
|---|---|---|
| light | 25.7 [19.8–30.6], 16.6 ms | 17.9 [10.4–27.1], 16.7 ms |
| GPU 18 ms | 46.8 [35.2–58.8], **32.5 ms** | 40.2 [29.8–48.6], 18.5 ms |
| CPU 18 ms | 51.5 [39.8–63.0], **32.6 ms** | 38.8 [28.0–49.3], 18.9 ms |

Two more series were ready, caps below what the loaded GPU can hold and
FIFO without present-wait; they did not run, since a game was being played
on the machine by then.

What the numbers say:

- **winewayland shows the picture sooner in all but two rows**, a third
  sooner in the player's case (GPU-bound near 50 FPS, vsync off: 40 ms
  against 56), but it is still experimental: XWayland stays the default,
  and Settings ▸ Advanced ▸ Graphics ▸ *Game window* now offers it.
- **With vsync on, winewayland halved the frame rate of a game that cannot
  hold the refresh rate**: 32.5 ms a frame, 30 FPS, where XWayland kept
  18.3. vkd3d-proton waits on the present (`vkWaitForPresentKHR`) only
  under FIFO, which is vsync; through winewayland that wait ends when the
  compositor shows the frame, and the game's frame latency of one then
  starts each frame only once the one before it is on screen. A frame that
  takes longer than a refresh misses the next one and is shown at the one
  after: a second refresh lost every frame, whether the time goes to the
  GPU or to the CPU. Without vsync, vkd3d-proton presents in mailbox or
  immediate and paces the game by the GPU's progress instead, and the
  frame rate stays whole (18.5 ms).
- **Mailbox keeps the frame rate whole, and does not tear.** The
  vsync-off rows through winewayland ran in mailbox (the layer logs the
  mode each swap chain is made with: immediate under XWayland, mailbox
  under winewayland), and capped at 60 FPS they kept 18.5 ms a frame with
  the GPU loaded and 18.9 with the CPU loaded, the moved picture shown in
  40 and 39 ms where FIFO took 47 and 52; with a light load, 17 ms against
  26. A compositor shows whole frames only, so mailbox is still vsync to
  the eye.

What is Intel's (ANV, Mesa) and what is not:

- **General**: the launcher's switch read as the game's; the halving under
  FIFO, which comes from vkd3d-proton waiting on the present, and Mesa's
  Wayland driver completes that wait on the compositor's presentation
  feedback in every present mode (`wsi_common_wayland.c`), as NVIDIA's did
  here; and vkd3d-proton's choice of mailbox or immediate without that
  wait when vsync is off.
- **Intel's (Mesa's)**: through Xwayland, Mesa's X11 driver presents an
  unsynced frame with `PresentOptionAsync`, tearing only where Xwayland
  and the compositor allow it, so Xwayland shows the newest frame at the
  compositor's next repaint. NVIDIA's X11 driver is its own, and the
  XWayland column above is NVIDIA's: how long the player's frames wait
  through XWayland, this machine cannot measure. With vsync on, Mesa's X11
  driver completes the present-wait when Xwayland completes the present,
  at the compositor's frame callback, so the halving above may well reach
  Intel and AMD cards through XWayland too; not measured. Through
  winewayland, Mesa offers immediate only when the compositor has the
  tearing-control protocol (KDE has it).
- **Not measured**: an Iris Xe, KDE or GNOME themselves, and the real game
  through winewayland outside cage.

## What changed for #494

- Settings ▸ Advanced ▸ Graphics has a *Game window* row: XWayland, the
  default, or Wayland (experimental), right above *Launcher display
  backend*, and each tooltip says which window it changes. The launch log
  names the game's window on every launch where it could be either:
  "Game window: XWayland, on this Wayland desktop", "… Wayland, through
  winewayland" or "… X11, in gamescope".
- Through winewayland with vsync on, the launcher presents in mailbox
  (`VKD3D_SWAPCHAIN_PRESENT_MODE=MAILBOX`) and paces the game just under
  the display's rate, or just under Minecraft's own Max Framerate when that
  is lower, as in the capped vsync-off rows above. *Limit frame rate to the
  display* turns it off; a `VKD3D_SWAPCHAIN_PRESENT_MODE` set by hand,
  `BOL_FRAME_RATE` and the Legacy renderer keep FIFO, and so does a display
  whose refresh rate cannot be read, since mailbox without a pace would draw
  as fast as the GPU goes.
- XWayland stays the default, and its pace (#202) as it was. Mailbox is not
  for XWayland: on NVIDIA it hangs the swap chain there (above).

## A GPU that cannot keep up (#494, 2026-12-24)

The report stayed open after 3.0.4: 48 to 52 FPS on an Iris Xe at 60 Hz, vsync
off, and "huge" latency on either window. The rows above with a loaded GPU
hide why, since their test application gives the CPU next to nothing to do.

With a frame latency of 1, the game starts a frame once the GPU is done with
the one before. The CPU then works while the GPU waits, and the GPU while the
CPU waits: a frame costs the sum of the two. While that sum fits in a refresh
there is nothing better, since the frame shows the newest input. When it does
not, 6 ms of CPU and 14 ms of GPU make 47 FPS where the GPU alone could do 70.
Minecraft is hurt twice, because its input goes through a pipeline counted in
frames (above): longer frames also show older input.

`scripts/engine-bench/pace.py` measures that with two threads like the game's,
Fedora's Wine setup of the engine bench, vkd3d-proton with this project's
patches, and Mesa's software Vulkan as the slow card. Input age is from the
simulation reading it to the GPU finishing the frame that shows it.

Three phases of five seconds each: 6 ms of CPU and 14 ms of GPU a frame, 3 and
4 ms, then the first again. The virtual display is at 60 Hz; the game is paced
at 60 with vsync off, as the launcher did then.

| 6 ms CPU + 14 ms GPU | FPS before | FPS after | input before | input after |
|---|---|---|---|---|
| vsync off, XWayland | 48 | 60 | 61 ms | 55 ms |
| vsync off, Wayland | 50 | 60 | 60 ms | 53 ms |
| vsync on, Wayland | 26 | 39 | 95 ms | 71 ms |
| vsync on, Wayland, display at 38 Hz | 22 | 36 | 111 ms | 76 ms |
| the same without present wait | 38 | 38 | 72 ms | 73 ms |

| 3 ms CPU + 4 ms GPU | FPS before | FPS after | input before | input after |
|---|---|---|---|---|
| vsync off, XWayland | 60 | 60 | 41 ms | 41 ms |
| vsync off, Wayland | 60 | 60 | 41 ms | 41 ms |
| vsync on, Wayland | 39 | 54 | 58 ms | 44 ms |
| vsync on, Wayland, display at 38 Hz | 38 | 38 | 59 ms | 59 ms |
| the same without present wait | 38 | 38 | 59 ms | 61 ms |

In the lighter phase the extra frame is gone again, so nothing is shown later
than it was. With vsync on, this compositor's own delay makes even those
frames miss every other refresh, and starting early gets most of them back.

The change is in two halves. vkd3d-proton lets the game start one frame early
while frames miss the rate they are wanted at, takes that back once they fit
again, and also when it gained nothing: a compositor slower than the display's
rate looks like a slow GPU to a driver without present wait, and the frame
would only wait in the queue there, which is the last row
(`third_party/vkd3d-proton-universal/`, since native35). The launcher tells it that
rate, `VKD3D_SWAPCHAIN_ADAPTIVE_LATENCY_RATE`: the display's, or the pace when
that is lower. Set it to 0 to keep the latency at 1 whatever happens.

Not measured: an Iris Xe, KDE, and the game itself on them. A software driver
shares the processor with the game, so the gain on a real card may be larger
or smaller than here.

## The cap on an unlimited game (#150, #202, 2026-12-28)

With vsync off and *Max Framerate* on Unlimited the launcher caps the game, or
its menu draws a still picture at four figures of FPS and takes most of the
GPU (#150). Up to 3.0.4 that cap was the display's rate. The first table shows
what it cost: 113 ms from the mouse to the screen at 60 FPS, 42 without it.
Minecraft's input goes through a pipeline counted in frames, so shorter frames
show it sooner even when the display cannot show them all.

`scripts/engine-bench/lag.py` measures the caps with the frame loop above, on
a plain X server that shows a frame as soon as it has it, reading the frame's
number back from the screen (`shown.c`). Input to screen, mean of three
runs (two at 120):

| CPU + GPU per frame | 60 FPS cap | 120 | 240 | no cap |
|---|---|---|---|---|
| 1 + 1 ms | 37 ms | 20 ms | **12 ms** | 10 ms (317 FPS) |
| 3 + 4 ms | 42 ms | 25 ms | **25 ms** (125 FPS) | 24 ms |
| 6 + 14 ms (48 FPS) | 63 ms | 64 ms | **62 ms** | 61 ms |

So the cap is now 240 FPS, or the next multiple of the display's rate: 240 at
60 and 120 Hz, 288 at 144, 330 at 165. That is most of what no cap gives, for
an eighth of the menu's frames. A machine that cannot reach the display's rate
is not held by either cap and keeps the delay it had. The cost is the GPU's
work between the two caps, which is what a player who turns vsync off and the
limit up has asked for; *Max Framerate* in the game's Video settings and
`BOL_FRAME_RATE` still set a lower one.

Not measured: this cap in the game itself on an idle machine (the loaded one
above shows 94 ms at 60 and 87 at 240), and vsync on without a compositor,
where the driver of the bench waits for ever. Vsync on is as it was.

## How it was measured

- `tools/inputlat/inputlat_layer.c` — a Vulkan layer. At each
  `vkQueuePresentKHR` it chains a copy of a 24×14 pixel grid in front of the
  present and logs, per frame, when it was presented and how many points
  changed; it also times `vkWaitForPresentKHR` and `vkAcquireNextImageKHR`.
  Loads in the game through pressure-vessel (it uses the host's glibc).
- `tools/inputlat/inj.c` — timestamped relative motions through XTest on the
  game's X server, or gamescope's EIS socket. Trains of 40 motions,
  alternating ±200 counts (±400 once night had fallen in the world and a
  smaller turn changed too few pixels), 450 ms + 0–17 ms apart so they do not
  lock to the refresh.
- `tools/inputlat/pwcap.py` — gamescope's own PipeWire output, compared on
  the same grid: the composited frame. It arrives 3.6 ms after gamescope
  presents (calibrated against winewayland's `wp_presentation` feedback),
  subtracted in *shown*.
- `tools/inputlat/analyze.py` pairs each motion with the first frame that
  moved, after a still frame; motions while the scene moved on its own are
  dropped.
- `tools/inputlat/wlinj.c` and `tools/inputlat/wlcap.c` — the same pair for
  a wlroots compositor (cage). `wlinj` takes `inj`'s commands and sends them
  through `zwlr_virtual_pointer_v1`, so motions reach an Xwayland client and
  a winewayland one by the same road; `wlcap` copies a small region of the
  compositor's output with `zwlr_screencopy_v1`, one copy per repaint, and
  compares it on the same grid. In cage the composited frame is the shown
  one, so it stands in for `pwcap.py`.
- `latd3d.c` can load the GPU (`LAT_GPU_MS`: buffer copies per frame, sized
  against timestamp queries at start, so the RTX 4060 can stand in for a
  GPU that cannot hold the refresh rate) and logs its frame time. The layer
  logs the present mode each swap chain is made with (`S` lines) and each
  present that switches it (`M` lines; vkd3d-proton switches per present
  with swapchain_maintenance1, which it leaves off on NVIDIA drivers before
  595).
- `tools/inputlat/cage-run.sh` — one row of the cage bench: the test
  application in a headless cage, through XWayland or winewayland, the
  motions, the capture and the analysis.
- Checked first on known cases: `latapp.c` (X11 + Vulkan) logs its own
  presents and present-waits, and the probe picks exactly its flipped frame
  (present times within 1 µs, present-waits within 25 µs, `crosscheck.py`); an
  added 25 ms delay moves the result by 32.5 ms (two refreshes, 33.3).

Build and run:

```bash
gcc -std=gnu11 -O2 -fPIC -shared -fvisibility=hidden -o tools/inputlat/libVkLayer_inputlat.so tools/inputlat/inputlat_layer.c -lpthread
```

```bash
gcc -O2 -o tools/inputlat/inj tools/inputlat/inj.c $(pkg-config --cflags --libs libei-1.0 x11 xtst)
```

```bash
VK_ADD_LAYER_PATH=tools/inputlat VK_INSTANCE_LAYERS=VK_LAYER_BOL_inputlat INPUTLAT_LOG=/tmp/lat/layer.log <game command>
```

then feed `inj` on stdin (`t 40 450 200`) and run
`analyze.py inj.log layer.log.<pid> - --pw pw.log`.

The cage tools need the two wlroots protocols, from
[wlr-protocols](https://gitlab.freedesktop.org/wlroots/wlr-protocols):

```bash
for p in virtual-pointer screencopy; do curl -fsSLO "https://gitlab.freedesktop.org/wlroots/wlr-protocols/-/raw/master/unstable/wlr-$p-unstable-v1.xml" && wayland-scanner client-header "wlr-$p-unstable-v1.xml" "wlr-$p-unstable-v1-client-protocol.h" && wayland-scanner private-code "wlr-$p-unstable-v1.xml" "wlr-$p-unstable-v1-protocol.c"; done
```

```bash
gcc -std=gnu11 -O2 -I. -o wlinj tools/inputlat/wlinj.c wlr-virtual-pointer-unstable-v1-protocol.c -lwayland-client
```

```bash
gcc -std=gnu11 -O2 -I. -o wlcap tools/inputlat/wlcap.c wlr-screencopy-unstable-v1-protocol.c -lwayland-client
```

```bash
x86_64-w64-mingw32-gcc -O2 -o latd3d.exe tools/inputlat/latd3d.c -ld3d12 -ldxgi -luser32 -lgdi32 -ldxguid
```

cage then runs headless on the GPU (`WLR_BACKENDS=headless
WLR_HEADLESS_OUTPUTS=1 WLR_RENDER_DRM_DEVICE=/dev/dri/renderD128 cage --
<app>`, with its own `XDG_RUNTIME_DIR`); `wlinj` and `wlcap` connect to its
`wayland-0`, and `analyze.py inj.log layer.log.<pid> - --pw cap.log` reads
`wlcap`'s log like `pwcap.py`'s. `cage-run.sh` does all of it for one row,
with `BENCH` naming a work folder that holds the binaries (its header says
which) and `ENGINE` an engine folder; the #494 rows are, for instance:

```bash
BENCH=~/bench ENGINE=~/bench/engine tools/inputlat/cage-run.sh gpu-vs1-mbx wayland 21 LAT_WINDOWED=1 LAT_VSYNC=1 LAT_GPU_MS=18 VKD3D_SWAPCHAIN_PRESENT_MODE=MAILBOX VKD3D_FRAME_RATE=59.88
```
