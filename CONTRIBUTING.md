# Contributing to BedrockOnLinux

Thank you for contributing to BedrockOnLinux. Keeping changes small, focused,
and verified locally makes review fast and keeps the launcher reliable across
Linux distributions.

## Pull Request Scope and Branches

- Create a dedicated topic branch from `main` for every change, such as
  `fix/wayland-popup-clamp` or `docs/clarify-install`. Do not open pull requests
  directly from your fork's `main` branch, since any later commit pushed there
  will automatically append to the open pull request.
- Keep each pull request focused on one logical change. Do not bundle UI tweaks,
  string rewrites, packaging lockfile edits, and website changes into a single
  pull request.
- Include unit or headless GUI regression tests under `tests/` when fixing a bug
  or adding behavior.
- Write code comments, commit messages and pull requests in English. Commit
  subjects read `area: what changed`, such as `gui: keep the popup on screen`.
- Leave `CHANGELOG.md` and the `VERSION` of `bol/config.py` alone: the maintainer
  writes the changelog entry when merging, and versions move with releases.

## AI Tools

You may use AI tools here, for code, tests, translations or text. Say so in the
pull request, so that whoever reviews it knows what they are reading:

- whether AI was used at all;
- if it was, which tool or model, and for what. One line is enough, such as
  "AI used for the tests and the German strings (name of the tool), the fix is
  mine".

Using AI does not count against a pull request. The change is yours either way:
read it, run it, and be ready to explain it in review. Say plainly what you
could not test.

## Local Setup and Verification

Set up an environment once, with the versions CI uses:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install pytest 'cryptography==51.0.1' 'PySide6-Essentials==6.9.3' 'ruff==0.14.3'
```

PySide6 6.9.3 has no build for Python 3.14 and newer; take 6.12.0 there, as
`bol/deps.py` does.

Then run the checks that CI runs on every pull request:

```bash
# 1. Headless unit and GUI test suite
QT_QPA_PLATFORM=offscreen python3 -m pytest -q

# 2. Byte-compilation check
python3 -m compileall -q bol

# 3. Python static and import ordering checks
ruff check --select F,E401,I bol/ tests/ tools/ scripts/ relay/

# 4. Shell script checks when editing scripts/*.sh
shellcheck -S warning scripts/*.sh
```

`ruff` enforces Pyflakes rules, one import per line, and grouped, sorted imports
ordered by standard library, third-party packages, and `bol` modules.

## Translations

User-facing launcher strings pass through `tr()` and `trn()`, alongside dynamic
tables such as `NAMED_PROGRESS`, `_FRIENDLY`, and `NAV_LEGEND`.

`tests/test_i18n.py` enforces strict completeness across every catalog under
`bol/locales/`:

- Every English source string must exist in every `bol/locales/*.json` catalog.
- Unused keys left behind after editing or removing an English string fail CI.
- Format placeholders such as `{version}`, HTML tags, and `&` keyboard
  accelerators must match the English source string in every translation.

Avoid sweeping rewording of existing UI copy unless it fixes a clear factual or
usability defect, and update all locale catalogs in the same commit whenever a
translated string changes.

## Dependency and Compatibility Pins

`third_party/requirements-appimage.txt` and `third_party/requirements-deb.txt`
intentionally pin `PySide6-Essentials` and `shiboken6` to `6.9.3`, alongside
hash-pinned wheels, to preserve the `manylinux_2_28` and `glibc 2.28` baseline
required by older distributions and the Steam Runtime.

- Do not bump those lockfiles merely to build on a newer host Python version.
  Runtime wheel selection for Python 3.14 and newer is handled separately in
  `bol/deps.py`.
- Any deliberate packaging dependency update must keep `scripts/build-deb.sh`,
  `scripts/build-rpm.sh`, `scripts/build-appimage.sh`, Flatpak manifests, and
  `tests/test_application_packaging.py` synchronized.

## User Interface Guidelines

The launcher UI strictly follows the [Minecraft Ore UI](https://minecraft.wiki/w/Ore_UI)
design system:

- Use sharp `0px` corners on every container, card, thumbnail, button, toggle,
  tab, input field, badge, popup, and scrollbar. Do not introduce rounded cards,
  pill switches, glassmorphism, or soft drop shadows.
- Use matte dark charcoal surfaces, hard borders, and oblique 3D standalone
  buttons with a thicker bottom skirt that sinks when pressed.
- Keep standard sans-serif typography for general UI labels, cards, navigation,
  and settings; reserve the Minecraft pixel font for iconic display accents such
  as `PLAY` and title splashes.
- Preserve full keyboard focus and gamepad navigation managed by
  `bol/navigation.py`.
- Attach a screenshot or short screen recording to pull requests that alter
  visual layout or styling.

## Reproducible Binaries and Workflows

- The four Windows helper binaries in `bol/` are compiled reproducibly from
  `src/*.c` and verified byte-for-byte in CI via
  `scripts/build-windows-helpers.sh --check`. A change to one of their four
  sources must include the rebuilt binary, as documented in
  [`docs/BUILD.md`](docs/BUILD.md).
- The engine, OpenSSL-XCurl, `xodus-cli` and WebKitGTK runtime revisions and
  SHA-256 pins in `bol/config.py` are verified against the published files in
  CI, and the `vkd3d-proton` ones live in `bol/vkd3d.py` and
  `third_party/vkd3d-proton-universal/`. Do not change any of them in a pull
  request without agreeing on it in an issue first: each one needs a new
  attested build; see [`docs/BUILD.md`](docs/BUILD.md).
- GitHub Actions workflows under `.github/workflows/` must pin actions by full
  commit SHA, pin containers by `@sha256:` digest, grant least-privilege
  permissions, and pass `actionlint` and `zizmor`.

## Assets, Licensing, and Disclosures

- Contributions are licensed under the MIT License; see [`LICENSE`](LICENSE).
- Never commit Minecraft game files or unlicensed proprietary assets. Any
  third-party code or artwork must carry an MIT-compatible license and clear
  attribution.
- Keep technical, security, and privacy statements in `README.md`, `site/`,
  [`docs/network.md`](docs/network.md), [`docs/files.md`](docs/files.md), and
  [`docs/BUILD.md`](docs/BUILD.md) transparent and faithful to what the code
  actually does on disk and over the network.
