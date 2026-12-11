# Fonts for Year Grid Calendar

This directory holds the open-source fonts used by the calendar's print styles.
The font files are not committed; download them with one command.

## Quick Setup

```bash
./download_fonts.sh
```

The script downloads every file from a pinned URL (a release tag or a fixed
commit) into a temporary directory, verifies each one against `SHA256SUMS`,
and installs only if every checksum matches. If one check fails, nothing is
installed.

After upgrading from an older bundle, delete any `.ttf` here that
`SHA256SUMS` no longer lists: the web app offers every `*.ttf` in this
directory as a custom font. The script never deletes files.

## Print Styles

Every face is OFL licensed, covers Latin and Cyrillic, and is static
TrueType. The body faces use tabular digits by default, so day numbers line
up down the grid.

| Style | Regular / Bold | Title |
|---|---|---|
| `clear` (default) | PT Sans | PT Sans Bold |
| `compact` | IBM Plex Sans Condensed | Oswald Bold |
| `classic` | Source Serif 4 | Prata Regular |
| `modern` | IBM Plex Sans | Unbounded Black |
| `neutral` | Noto Sans | Noto Sans Bold |

## Files and Sources

| Files | Source (pinned) |
|---|---|
| `PT_Sans-Web-{Regular,Bold}.ttf` | google/fonts at commit `d09e8d5`, `ofl/ptsans` |
| `IBMPlexSansCondensed-{Regular,Bold}.ttf` | IBM/plex release `@ibm/plex-sans-condensed@2.3.1` (the google/fonts copy lacks Cyrillic) |
| `Oswald-Bold.ttf` | googlefonts/OswaldFont at commit `8979526` |
| `SourceSerif4-{Regular,Bold}.ttf` | adobe-fonts/source-serif release `4.005R` |
| `Prata-Regular.ttf` | google/fonts at commit `d09e8d5`, `ofl/prata` |
| `IBMPlexSans-{Regular,Bold}.ttf` | IBM/plex release `@ibm/plex-sans@1.3.6` |
| `Unbounded-Black.ttf` | googlefonts/unbounded at commit `f3ec432` |
| `NotoSans-{Regular,Bold}.ttf` | notofonts/latin-greek-cyrillic release `NotoSans-v2.013` |

To change a font, update its URL in `download_fonts.sh` and its line in
`SHA256SUMS` together, with the hash computed from the file you downloaded.

## Usage

### CLI
```bash
./main.py -y 2026 --style classic -e events_cyrillic.txt
./main.py -y 2026 --style clear -T NotoSans-Bold   # override one face
```

### Web Interface
Choose a style from the Style menu. Individual faces can be overridden under
"Advanced: Custom fonts"; every downloaded font appears there.

## License Information

All fonts are licensed under the **SIL Open Font License (OFL)** and are free
for personal and commercial use.

## Troubleshooting

**Script fails to download:**
- Check your internet connection
- Ensure `curl`, `unzip` and `sha256sum` (or `shasum`) are installed

**Checksum verification failed:**
- Nothing was installed. Re-run the script; if it fails again, the upstream
  file has changed and the pinned URL or hash needs review.

**Fonts not appearing in web app:**
- Restart the web service after downloading fonts
- Check that the `.ttf` files are in this directory

## Credits

- **PT Sans**: ParaType
- **IBM Plex Sans / Condensed**: Mike Abbink and Bold Monday for IBM
- **Oswald**: Vernon Adams and contributors
- **Source Serif 4**: Frank Grießhammer (Adobe)
- **Prata**: Cyreal
- **Unbounded**: NaN, for Unbounded Network
- **Noto Sans**: Google Fonts, design by Monotype
