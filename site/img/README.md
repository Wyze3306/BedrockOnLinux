# Site images

Every picture here comes from the launcher itself, so the site and the app
look the same. Nothing is taken from Mojang's or Microsoft's artwork.

| Files | What they are |
| --- | --- |
| `bg-*.png` | The pixel skies behind each edition, drawn by `MinecraftStage._ensure_backdrop` in `bol/mc_style.py` at 1600×800. |
| `ic-*.png` | The edition, block, chest and Steve icons, drawn by `make_edition_fallback_pixmap`, `make_block_pixmap`, `make_chest_pixmap` and `make_steve_pixmap` at 96 px. |
| `launcher.webp`, `addons.webp`, `mods.webp`, `profiles.webp` | Screenshots of the 3.0.0 launcher's Play, Add-ons & Maps, Mods and Profiles pages. |

To redraw the skies or icons, run the launcher's widgets offscreen
(`QT_QPA_PLATFORM=offscreen`) with a throwaway `BOL_HOME`, grab them to PNG,
and keep the same names.
