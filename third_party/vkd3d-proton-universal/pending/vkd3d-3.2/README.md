# Moving the payload to vkd3d-proton 3.2 (#539)

What the next engine needs to leave v3.0.1 for v3.2
(`16ff748bd71a8662ac993fdf66f79370357608c4`, 2026-12-04, 597 commits later).
No pin has moved and no build reads this folder.

#539 is a Wine assertion in `vkCreateGraphicsPipelines` with the iterationT
3.2.0 shader pack in Arke. Its reporter does not get it with
GDK-Proton-CachyOS, whose vkd3d-proton is newer than ours. 3.1 and 3.2 changed
a good part of the shader translation, so 3.2 may well be the fix, but nobody
has tried it: the report names neither the GPU nor its driver.

## What becomes of each patch

| Patch | On v3.2 |
|---|---|
| `../../restore-nv-dgc.patch` | replaced by `restore-nv-dgc-3.2.patch`, below |
| `../../fix-occluded-frame-latency.patch` (#50) | drop it: upstream's `020fc944` no longer returns early from an occluded present, and a minimized window goes through a dummy one that releases the waitable object |
| `../../fix-frame-limiter-busy-wait.patch` (#202) | applies as it is |
| `../../start-frames-early-while-they-miss-the-display.patch` (#494) | applies as it is, after the limiter's |
| `../../../vkd3d-proton-arm64x/hybrid-patchable-command-queue.patch` | drop it: it is upstream's `20c0ab2095` |
| `../../../vkd3d-proton-arm64x/build-arm64x.txt` | drop it: upstream ships its own |

## restore-nv-dgc-3.2.patch (#539)

NVIDIA drivers without `VK_EXT_device_generated_commands` run a command
signature that changes root arguments through the older NV extensions. v3.2
creates such a signature even without either, so the freeze `force_raw_va_cbv`
guards against would not come back, but what the game draws with it would be
wrong. The patch follows the v3.0.1 one, with these differences:

* The compute path without any extension is gone, with its shader and its two
  `VKD3D_CONFIG` options. Only upstream's profiles for Halo Infinite and
  Starfield asked for it.
* The memory for rewritten arguments is aligned on four bytes at least. The
  v3.0.1 patch takes the NV extension's own alignment, which is 0 on AMD,
  Intel and any driver with the EXT extension, and `align()` asserts on 0. No
  report shows it, and Minecraft was not seen to use `ExecuteIndirect` in the
  menu or in one world, but the payload we ship has it.
* The NV path is not used with descriptor heaps, which v3.2 turns on where the
  driver has `VK_EXT_descriptor_heap`: the NV tokens write through a pipeline
  layout, and there is none then.
* A dispatch that is prepared early binds its descriptors again under the
  names v3.2 gave that state.

## What changes for players

* v3.2 requires `VK_KHR_maintenance5` and `VK_KHR_maintenance6`. NVIDIA's 535
  drivers do not have them; Mesa has since 24.0. Upstream recommends NVIDIA
  595 and Mesa 26.1. The launcher should say so rather than let the game
  close, as it does for DXVK (`dxvk_refusal()` in `bol/gpus.py`).
* `VK_EXT_descriptor_heap` is new and used by default;
  `VKD3D_CONFIG=no_descriptor_heap` is the way out for a player it breaks.
* `VKD3D_CONFIG=force_raw_va_cbv`, `VKD3D_FRAME_RATE` and the present mode are
  still there. With descriptor heaps the first one changes nothing: v3.2 sets
  raw addresses itself.
* Three log lines the launcher reads are not the same. `bol/raytracing.py`
  looks for `DXR on Deck.`, now `DXR on Deck/Frame.`; with descriptor heaps on
  its `(EXT_dgc)` line and the `Device supports` lines of `bol/report.py` are
  not written, and `VK_EXT_descriptor_heap enabled` comes instead.

## Wiring it in

* `../../provenance.env`: `VKD3D_TAG`, `VKD3D_BASE_COMMIT`, the patches'
  SHA-256, the submodule lock (`submodules.lock` here replaces the other), the
  output folder's name and the new `OUTPUT-SHA256SUMS` hash.
* `scripts/build-vkd3d-universal.sh` and `scripts/build-vkd3d-arm64x.sh` make
  the first patch with `git revert` and compare; on v3.2 that conflicts, so
  they have to apply the file. The occluded patch goes from both, and the
  ARM64X script loses its cross file and its backport.
* `scripts/engine-bench/vkd3d.sh` names `restore-nv-dgc.patch` and takes every
  `fix-*.patch` and `start-*.patch`.
* `3.0.1` is spelled out in `scripts/package-engine.sh`,
  `scripts/package-engine-arm64.sh`, `scripts/vkd3d-release-tag.sh`, the
  `build-vkd3d`, `build-engine`, `build-app`, `files-carry-over` and `release`
  workflows, `bol/vkd3d.py` (with the DLL hashes) and `UWP_D3D_RUNTIME` in
  `bol/config.py`, which is upstream's own build and can move by itself.
* `LOCKED_FILES` and the two tests about this folder in
  `tests/test_vkd3d_provenance.py`, and `../../README.md`.

## What was checked

The three patches together compile for x86_64 and i686 with llvm-mingw
20261215, glslang 16.7 and Meson 1.13, without a warning in `libs/vkd3d`. The
shaders ask for no GLSL extension v3.0.1 did not.

With them, v3.2 also builds in the engine bench (Fedora 43, GCC 15.2.1), its
submodules are those of `submodules.lock`, and it passed the `pace` check as
v3.0.1 does, on Mesa's software Vulkan with `force_raw_va_cbv`. That was its
first run; it says nothing of #539.

Not done: a build with the reviewed Debian toolchain or as ARM64X, and a run on
any real GPU or of any game. Before it ships, the bench's `pace` check and a real game
on an NVIDIA driver without the EXT extension, one with it, RADV and Intel
should come first.
