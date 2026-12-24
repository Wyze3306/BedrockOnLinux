# Building BedrockOnLinux

The engine and application are built by a **public, reproducible, attested**
CI pipeline. Every component is built from pinned public inputs, so anyone can
rebuild it and get identical bytes, and every published artifact carries a
[SLSA build-provenance](https://slsa.dev) attestation.

```
OpenSSL-XCurl (from source) ┐
vkd3d-proton ────────────────┼─▶ managed engine ─▶ app {.deb, .rpm, .pyz, AppImage, Flatpak}
WineGDK + public GDK base ───┘
```

## Trust model: verify, don't trust

The managed engine is a large binary. Rather than asking users to trust it, the
pipeline makes it **verifiable two ways**:

1. **Reproducibility.** Each build is byte-deterministic from pinned inputs, and
   its workflow asserts the result matches the SHA-256 committed in the repo
   (`bol/config.py`, `third_party/**`). A drift fails the build; it is never
   silently accepted.
2. **Attestation.** Each published release asset has a signed provenance record
   in a public transparency log:

   ```
   gh attestation verify <file> --repo <owner>/BedrockOnLinux
   ```

Because it is reproducible, you can also verify by rebuilding and comparing the
SHA-256 yourself.

## Components

| Component | Workflow | Source | Reproducibility |
|---|---|---|---|
| OpenSSL-XCurl set | `build-xcurl.yml` | msys2 MinGW curl closure (pinned in `third_party/xcurl-msys2.lock`) + `src/xcurl-cashim.c` + `src/cryptbase-stub.c` | `OPENSSL_XCURL_ARCHIVE_SHA256` |
| vkd3d-proton | `build-vkd3d.yml` | `HansKristian-Work/vkd3d-proton`, pinned Debian 13 (Trixie) mingw toolchain | `third_party/vkd3d-proton-universal/OUTPUT-SHA256SUMS` |
| WineGDK | `build-winegdk.yml` | `Weather-OS/WineGDK` (pinned commit), Debian 11 (Bullseye) container | packed-prefix hash |
| Managed engine | `build-engine.yml` | public base + WineGDK + vkd3d | `WINEGDK_ARCHIVE_SHA256` |
| xodus-cli | `build-xodus.yml` | `xodus-gaming/xodus` (pinned commit), Debian 13 (Trixie) container | `XODUS_ARCHIVE_SHA256` |
| WebKitGTK runtime | `build-xodus.yml` | the WebKitGTK/GTK closure of that binary, Trixie at `XODUS_WEBVIEW_SNAPSHOT` | `XODUS_WEBVIEW_SHA256` |
| Windows programs in `bol/` | `ci.yml`, `build-app.yml` | `src/desktop-bridge.c`, `src/fullscreen-nudge.c`, `src/injector.c`, `src/levi-loader.c`, pinned Debian 13 (Trixie) mingw toolchain | the committed files themselves ([below](#the-windows-programs-in-the-repository)) |
| App (4 formats) | `build-app.yml` | the launcher + attested engine/xcurl | per-artifact attestation |

Notes:

- **OpenSSL-XCurl** contains no opaque binary: the runtime DLLs are stock msys2
  packages (SHA-pinned), and the CA-shim + cryptbase RNG stub are compiled from
  `src/`. MinGW's per-link image-base + PE timestamps are pinned/zeroed
  (`--image-base`, `scripts/pe-zero-timestamps.py`) for byte reproducibility.
- **WineGDK** is compiled in a `debian:bullseye` container
  (`scripts/build-winegdk-container.sh`) rather than the original
  `scripts/build-winegdk-bullseye.sh`, whose debootstrap + unprivileged
  user-namespace path cannot run on hosted CI runners (`unshare --setgid` fails
  there even as root). The container build enforces the same glibc-2.31 ABI
  ceiling and writes the same provenance. `build-winegdk-bullseye.sh` is kept
  for local unprivileged builds.
  Determinism rests on pinned inputs: `SOURCE_DATE_EPOCH`, the digest-pinned
  Bullseye image + snapshot-pinned apt toolchain, and a **fixed install prefix**
  (`/prefix` in the container). Wine's `configure --prefix` is baked into the
  binaries, so the workflow always builds to the same path; changing it changes
  the bytes (the Wine analogue of pinning a timestamp). Two builds to the same
  fixed prefix in the pinned environment are byte-identical.
  Holding the glibc ceiling has one cost worth knowing about: Bullseye's
  `linux-libc-dev` is kernel 5.10, so it has no `linux/ntsync.h` and
  `configure` used to compile Wine's in-process synchronization backend out to
  stubs — every Win32 wait became a wineserver round-trip, which serialised
  Minecraft's worker threads. The reviewed upstream UAPI header is therefore
  vendored in `third_party/linux-uapi/` and installed into the build
  environment (hash-verified, refusing to overwrite a differing copy), and both
  build scripts assert afterwards that the built `wineserver` really carries
  the `/dev/ntsync` code path. Anything that changes the base image's headers
  must keep that assertion passing.
- **Engine** is assembled from the public, SHA-pinned `Weather-OS/GDK-Proton`
  `release10-32` base. `scripts/package-engine.sh` overlays the WineGDK prefix,
  installs the universal vkd3d DLLs, reconciles the `files/bin` wow64 launch
  aliases, and validates the result against `bol/vkd3d.py`'s manifest pins.
- **App** builds all four formats via `scripts/build-release.sh`. The AppImage's
  Tcl/Tk is compiled in a `debian:bullseye` container to meet the glibc-2.31
  baseline, then cached for the host build. The AppImage also gets update
  information and a `.zsync` sidecar for delta updates; the sidecar describes
  one exact AppImage, so it is published, checksummed and attested with it.

## The Windows programs in the repository

Four files in `bol/` are compiled Windows programs. They are the launcher's own,
from this repository, and nothing else in it is compiled:

| File | Source | What the launcher uses it for |
|---|---|---|
| `bol/desktop-bridge.exe` | `src/desktop-bridge.c` | with "Keep the mouse inside the window" on, reports when the game is minimized and where its picture sits |
| `bol/fullscreen-nudge.exe` | `src/fullscreen-nudge.c` | makes a game started in fullscreen redraw at the size of the screen |
| `bol/injector.exe` | `src/injector.c` | loads the client `.dll` picked on the Injector page into the running game |
| `bol/levi-loader.dll` | `src/levi-loader.c` | starts LeviLamina's mod loader with the game |

They run inside the game's Wine prefix, next to the game, so they have to be
Windows programs. They are committed built because the launcher also runs
straight from a checkout, from pip and from distribution packages, where there
is no Windows compiler.

Nobody has to trust them. `scripts/build-windows-helpers.sh` builds the four
from `src/`, and with `--check` it fails unless each committed file is the same,
byte for byte. CI does that on every push and pull request, and again before the
application is packaged. The Nix flake does not use the committed files at all:
it compiles its own from the same sources.

To check them, or to build them again after changing a source, with Docker:

```
docker run --rm -v "$PWD:/repo" -w /repo \
  debian:trixie@sha256:fac46bff2e02f51425b6e33b0e1169f55dfb053d83511ca28aa50c09fd5ed7a4 \
  bash -euc '
    bash scripts/pin-apt-snapshot.sh trixie
    apt-get update -qq
    apt-get install -y --no-install-recommends gcc-mingw-w64-x86-64
    scripts/build-windows-helpers.sh --check'
```

Without `--check` it writes the new files to `bol/`. A change to one of the
sources needs the rebuilt file in the same commit, or CI stops it.

## Bootstrap order

On a fresh repo, run once (each `publish: true`):

1. **Build WineGDK**, **Build vkd3d-proton**, **Build OpenSSL-XCurl set** — creates the three attested Tier-1 releases.
2. **Build managed engine** — reuses the Tier-1 releases (verifies each attestation + SHA), asserts the engine reproduces `WINEGDK_ARCHIVE_SHA256`, publishes.
3. **Build application artifacts** — consumes the engine + xcurl, publishes all four formats.

`build-engine.yml` also accepts `rebuild_from_source: true` to recompile WineGDK
+ vkd3d in the same run.

## Updating the pins (re-baselining)

The pins are the reproducibility gate. When a pinned input legitimately changes
(a new `WINEGDK_SOURCE_COMMIT`, an msys2 package rotation, a toolchain bump), a
build will fail its SHA assertion. That is the signal to **rebuild and re-pin**,
not to loosen the check:

- vkd3d output → `third_party/vkd3d-proton-universal/OUTPUT-SHA256SUMS` (+ its
  SHA in `provenance.env` and `package-engine.sh`).
- xcurl set → `OPENSSL_XCURL_REV` + `OPENSSL_XCURL_ARCHIVE_SHA256` (regenerate
  `third_party/xcurl-msys2.lock` if msys2 rotated a package off the mirror).
- WineGDK prefix → `WINEGDK_PREFIX_SHA256` (the reuse path and `build-winegdk.yml` both assert it).
- engine → `WINEGDK_ARCHIVE_SHA256` and the `bol/vkd3d.py` manifest pins.
- xodus-cli → `XODUS_SOURCE_COMMIT` + `XODUS_REV` + `XODUS_ARCHIVE_SHA256`.
  `XODUS_REV` is the commit's first 12 characters, plus `-p<n>` for the
  `n` patches in `third_party/xodus/patches/` that the build applies —
  a patched binary is not the upstream commit's binary and must not
  answer to its name.
- WebKitGTK runtime → `XODUS_WEBVIEW_REV` + `XODUS_WEBVIEW_SNAPSHOT` +
  `XODUS_WEBVIEW_SHA256`. It is the only pin that may legitimately be empty:
  the launcher then refuses to install it and asks for the host package
  instead, which is what a first publish looks like. Its packages come from
  their own, later snapshot (`XODUS_WEBVIEW_SNAPSHOT`): the container moves on
  to it once xodus-cli is built, because Debian updates WebKitGTK within a
  stable release and the sign-in depends on it (2.54 draws without an EGL
  display, #273). Bump the rev with that snapshot — the `PACKAGES` file inside
  the archive records what went in.

## Divergence from the upstream engine

This engine is rebuilt from public inputs, so it is verified two ways against
upstream's `Wyze3306` engine: components upstream took as prebuilt binaries are
reproduced **byte-identically**, and everything compiled is **functionally
equivalent** (same sources/versions, different bytes from a different toolchain).

- **Byte-identical to upstream:** the bundled `libunwind.so.8` (stock Debian 11
  package) and DXVK (stock **v3.0.1** release, swapped in by
  `scripts/apply-dxvk-301.sh` since the public GDK-Proton base ships 2.7.1;
  `.bol-pre301` backups preserved, exactly as upstream).
- **Functionally equivalent, different bytes (by design):** WineGDK, vkd3d-proton
  and the OpenSSL-XCurl set — built from source with pinned public toolchains
  instead of upstream's private build. This is the whole point of the pipeline.
- **One deliberate omission:** the optional Wine **gphoto2** (camera) and **sane**
  (scanner) drivers are not built (we don't install `libgphoto2-dev`/`libsane-dev`).
  Minecraft never loads them, and they link libraries the sniper runtime lacks, so
  even upstream's copies can't load there. Omitting them keeps the build lean; it
  is the only intentional file-set difference from upstream's engine.

A `build-engine.yml` smoke test runs the packaged engine's `wine --version` inside
the Steam Runtime sniper container and fails the build if it does not load, so a
"reproducible but unrunnable" engine can never ship.

## CI environment

The build environment itself is pinned, so the builds are reproducible across
*time*, not just run-to-run: a later Debian package update cannot silently
change the output bytes.

- **Hosted runners only** (no self-hosted) for public verifiability.
- All GitHub Actions are pinned by commit SHA.
- Every build container is pinned by `@sha256:` digest, not a floating tag.
- `apt` is pinned to a fixed `snapshot.debian.org` timestamp
  (`scripts/pin-apt-snapshot.sh`), so the compiler toolchain is frozen. Bump the
  timestamp only alongside a deliberate re-baseline of the affected hashes.
- The only non-source inputs are the public GDK-Proton base and the msys2
  packages, both SHA-pinned.
