# Web fonts

Self-hosted so the page loads nothing from a third party. Each file is the
`latin` subset of the family's font, taken from the Google Fonts CDN and
served here unchanged.

| File | Family | Upstream | Licence |
| --- | --- | --- | --- |
| `noto-sans.woff2` | Noto Sans (v42, wght axis 400–800) | https://fonts.google.com/specimen/Noto+Sans | OFL-1.1, `OFL-notosans.txt` |
| `jersey-10.woff2` | Jersey 10 (v4) | https://fonts.google.com/specimen/Jersey+10 | OFL-1.1, `OFL-jersey10.txt` |
| `jetbrains-mono.woff2` | JetBrains Mono (v24, wght axis) | https://fonts.google.com/specimen/JetBrains+Mono | OFL-1.1, `OFL-jetbrainsmono.txt` |

Noto Sans is the launcher's own UI font. Jersey 10 is the pixel face for
headings and labels; the launcher's PLAY-button font is not used on the web
because its licence is unknown.

Noto Sans and JetBrains Mono are variable fonts, so one file covers every
weight the site uses: `style.css` declares one `@font-face` with a weight
range pointing at it, exactly as the Google Fonts CSS does.

To refresh a subset, request the family from `fonts.googleapis.com/css2` with a
current browser User-Agent, take the `/* latin */` block's woff2 URL and replace
the file in place.
