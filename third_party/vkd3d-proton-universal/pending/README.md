# vkd3d-proton patches waiting for the next engine release

As in `third_party/winegdk-native5/pending/`: a patch here is written, but no
published payload has it. Moving one up changes the engine's bytes, so it is
done when an engine is published. `.github/workflows/engine-bench.yml` builds
the payload's source with every patch here (`scripts/engine-bench/vkd3d.sh`)
and measures it (`pace.py`).

`vkd3d-3.2/` is apart: it is what moving to that version takes, which the bench
does not build.

## start-frames-early-while-they-miss-the-display.patch (#494)

Minecraft asks DXGI for a maximum frame latency of 1 and waits for the swap
chain's waitable object before each frame. vkd3d-proton releases that object
when the previous frame has left the GPU, or the screen with vsync on, as it
should: nothing shows the mouse sooner while frames fit in a refresh. When
they do not, the processor and the GPU take turns. A frame then costs the sum
of both, and the frame rate falls well below what either side can do. That is
the common case on an integrated GPU, where a report had 48 to 52 FPS.

`VKD3D_SWAPCHAIN_ADAPTIVE_LATENCY_RATE` names the rate frames are wanted at;
the launcher sets it to the display's, or to the pace when that is lower.
While at least a quarter of the last 16 frames took longer than that, with
both sides busy for a tenth of the frame, the object is released once more, so
the game can start one frame early. The extra frame is taken back once 64
frames in a row, two aside, were done a whole interval before they were due,
which is when they would have been on time without it. If it is needed again
within five seconds, eight times as many frames have to pass the next time, up
to 2048 or about half a minute, so a scene on the edge does not go back and
forth.

It is also taken back when 32 frames came no sooner for it than the 16 before,
by 5 % at least, and the rate is still missed: a compositor slower than the
rate we were given looks like that to a driver without present wait, and the
extra frame would only wait in its queue. The next try comes after 4 seconds,
then 8, and at most 32.

Without the variable nothing changes. An application without a waitable
object, or that asks for a latency above 1, overlaps its frames already and is
left alone.

## Wiring it in

* `provenance.env`: the patch's SHA-256, and the new `OUTPUT-SHA256SUMS` hash;
* `scripts/build-vkd3d-universal.sh` and `scripts/build-vkd3d-arm64x.sh`:
  apply it after `fix-frame-limiter-busy-wait.patch`;
* `scripts/package-engine.sh` and `scripts/package-engine-arm64.sh`: the
  provenance lists;
* `LOCKED_FILES` in `tests/test_vkd3d_provenance.py`;
* the entry above, in `../README.md`.
