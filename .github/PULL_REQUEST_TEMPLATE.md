## Summary

<!-- Briefly describe what this change does and why. For visual UI changes, attach a screenshot or short screen recording. -->

## AI use

<!-- AI is welcome here, just say so. Tick one line; for the second, name the tool or model and what it did (code, tests, translations, text). -->

- [ ] No AI was used
- [ ] AI was used: 

## Checklist

<!-- The details are in CONTRIBUTING.md. Leave a box empty when it does not apply. -->

- [ ] Opened from a dedicated topic branch rather than `main`, covering a single focused change
- [ ] Passed `QT_QPA_PLATFORM=offscreen python3 -m pytest -q` and `ruff check --select F,E401,I bol/ tests/ tools/ scripts/ relay/`
- [ ] Updated every `bol/locales/*.json` catalog if any `tr()` or `trn()` strings changed
- [ ] Kept pinned `glibc` baseline lockfiles in `third_party/requirements-*.txt` intact unless deliberately re-baselining packaging
- [ ] Followed Minecraft Ore UI sharp `0px` geometry and preserved keyboard and controller navigation for UI changes
