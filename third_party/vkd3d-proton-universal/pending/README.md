# vkd3d-proton patches waiting for the next engine release

As in `third_party/winegdk-native5/pending/`: a patch here is written, but no
published payload has it. Moving one up changes the engine's bytes, so it is
done when an engine is published. `.github/workflows/engine-bench.yml` builds
the payload's source with every patch here (`scripts/engine-bench/vkd3d.sh`)
and measures it (`pace.py`).

No patch waits here now: the one of #494 went into native35. `vkd3d-3.2/` is
apart: it is what moving to that version takes, which the bench does not build.

## Wiring it in

* `provenance.env`: the patch's SHA-256, and the new `OUTPUT-SHA256SUMS` hash;
* `scripts/build-vkd3d-universal.sh` and `scripts/build-vkd3d-arm64x.sh`:
  apply it after `start-frames-early-while-they-miss-the-display.patch`;
* `scripts/package-engine.sh` and `scripts/package-engine-arm64.sh`: the
  provenance lists;
* `LOCKED_FILES` in `tests/test_vkd3d_provenance.py`;
* its entry here, moved to `../README.md`.
