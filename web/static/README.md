# Static Assets

This directory contains static files for the Year Grid Calendar web application.

## Contents

### Icons

The icons draw the printed sheet in the site palette (`site.css`): a white
sheet holding a small grid in the calendar's 31-column logic, a black
month-start rule and a pair of red weekend cells. No text and no emoji.

- **Favicons** (16, 32, 48 px): the grid fills the square and its black frame
  is the icon's edge, so it reads on light and dark tabs. Fewer, larger cells
  the smaller the icon: 3x3 at 16 px, 4x4 at 32 px, 5x5 at 48 px.
- **Larger icons** (96 px and up): the sheet, with a flat shadow, on the
  concrete-grey wall (`--wall`, #E3E4E0), opaque and full-bleed. The Android
  icons keep the sheet inside the maskable safe zone (a centred circle 80% of
  the icon wide) and are listed in the manifest as `"purpose": "any maskable"`.

Every icon is drawn on whole pixels with no antialiasing, so it holds only
palette colours.

**Apple Touch Icons:**
- `apple-touch-icon.png` (180x180) - Main iOS home screen icon
- `apple-touch-icon-precomposed.png` (180x180) - Fallback for older iOS devices
- `apple-touch-icon-120x120.png` (120x120) - iPhone retina
- `apple-touch-icon-152x152.png` (152x152) - iPad retina
- `apple-touch-icon-167x167.png` (167x167) - iPad Pro
- `apple-touch-icon-180x180.png` (180x180) - iPhone X and newer

**Favicons:**
- `favicon.ico` - Multi-size ICO file (16x16, 32x32, 48x48)
- `favicon-16x16.png` - Small favicon
- `favicon-32x32.png` - Standard favicon
- `favicon-96x96.png` - Large favicon

**Android Chrome Icons:**
- `android-chrome-192x192.png` (192x192) - Android home screen (maskable)
- `android-chrome-512x512.png` (512x512) - Android splash screen (maskable)

### PWA Support

**manifest.json**
- Web App Manifest for Progressive Web App functionality
- Enables "Add to Home Screen" feature
- Defines app name, colors, and icons
- Standalone display mode for app-like experience

## Regenerating Icons

`generate-icons.py` draws every icon from code with Pillow and reads its
colours from `site.css`. From the repository root:

```bash
uv run --with pillow web/static/generate-icons.py
```

It rewrites the PNGs and `favicon.ico` in place; commit them with the script.
To change the motif, edit the `SMALL_GRIDS` table (per favicon size: columns,
rows, red cells, the month-start rule's cell) or `LARGE_GRID`, `GRID_SPAN` and
`MASKABLE_GRID_SPAN` for the larger icons. `tests/test_icons.py` checks sizes,
the ICO's images, the palette and the maskable safe zone.

Icons are served from unversioned URLs with `Cache-Control: public,
max-age=86400`, so browsers may show the old icon for up to a day after a
change (longer in their own favicon caches).

## Usage

Icons are automatically served by FastAPI's StaticFiles middleware and referenced in the HTML head section of the web app. No manual configuration needed after generation.

## Notes

- Icons use PNG format (except favicon.ico)
- All icons are opaque RGB: iOS paints transparency black, and maskable icons
  need a full-bleed background
- Icons work both online and offline (PWA)

## Related Files

- `generate-icons.py` - Icon generation script
- `site.css` - The palette the icons are drawn in
- `manifest.json` - PWA manifest
- `../app.py` - Web app that serves these files
