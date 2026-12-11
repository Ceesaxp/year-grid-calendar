"""Make the 1200x630 social preview images.

Renders a year in the clear style with a few sample events, then places the
sheet, with a soft shadow, on the site's wall colour. PyMuPDF comes from the
build-only "ogimage" dependency group (also in dev); the rest comes from the
project environment, as the default year is web.app's.

The image build (Dockerfile.do, ogimage stage) writes og-image-<year>.png for
the default year and the next into web/static/, and the page links the one
for its default year:

    uv run python scripts/make_og_image.py --out-dir web/static [--years Y ...]

--years defaults to the default year and the next. Without --out-dir it writes
the single generic fallback, web/static/og-image.png, which is committed:

    uv run python scripts/make_og_image.py [--year YEAR] [--out PATH]

Fonts come from --fonts-dir, else $YGC_FONTS_DIR, else the repo's fonts/.
The script refuses to run if PT Sans is missing rather than fall back to
Helvetica. It writes only the files named above.
"""

import argparse
import io
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

import calendar_core  # noqa: E402
from web.app import default_year, og_image_name  # noqa: E402

WIDTH, HEIGHT = 1200, 630
WALL = (0xE3 / 255, 0xE4 / 255, 0xE0 / 255)
SHEET_HEIGHT = 560
SAMPLE_EVENTS = """\
01jan  New Year
14feb  Valentine's Day
08mar  Women's Day
19apr  Easter
09may  Mum's birthday
12-26jul  Holiday by the sea
05sep  School starts
24-27oct  Conference
31dec  New Year's Eve
"""


def render_calendar(year: int) -> bytes:
    fonts = calendar_core.setup_style("clear")
    if "Helvetica" in fonts.regular:
        raise SystemExit("PT Sans not found: pass --fonts-dir or set YGC_FONTS_DIR")
    buffer = io.BytesIO()
    events = calendar_core.parse_events_text(SAMPLE_EVENTS, year)
    calendar_core.create_calendar_pdf(
        buffer, year, str(year), events,
        options=calendar_core.RenderOptions(fonts=fonts, paper="A1"),
    )
    return buffer.getvalue()


def compose(calendar_pdf: bytes) -> bytes:
    """The calendar sheet centred on the wall, with a soft shadow, as PNG."""
    src = pymupdf.open("pdf", calendar_pdf)
    embedded = {font[3] for font in src[0].get_fonts()}
    if not any("PTSans" in name or "PT_Sans" in name for name in embedded):
        raise SystemExit(f"calendar did not embed PT Sans: {sorted(embedded)}")
    sheet_w = SHEET_HEIGHT * src[0].rect.width / src[0].rect.height
    x0, y0 = (WIDTH - sheet_w) / 2, (HEIGHT - SHEET_HEIGHT) / 2
    sheet = pymupdf.Rect(x0, y0, x0 + sheet_w, y0 + SHEET_HEIGHT)

    out = pymupdf.open()
    page = out.new_page(width=WIDTH, height=HEIGHT)
    page.draw_rect(page.rect, color=None, fill=WALL)
    # Soft shadow: stacked translucent rects, wider and fainter outwards.
    for spread in range(14, 0, -1):
        shadow = pymupdf.Rect(sheet.x0 - spread, sheet.y0 - spread + 6,
                              sheet.x1 + spread, sheet.y1 + spread + 6)
        page.draw_rect(shadow, color=None, fill=(0, 0, 0), fill_opacity=0.012,
                       radius=min(0.5, spread / 40))
    page.draw_rect(sheet, color=None, fill=(1, 1, 1))
    page.show_pdf_page(sheet, src, 0)
    pixmap = page.get_pixmap(dpi=72, alpha=False)
    assert (pixmap.width, pixmap.height) == (WIDTH, HEIGHT)
    return pixmap.tobytes("png")


def write_png(year: int, out: Path) -> None:
    png = compose(render_calendar(year))
    out.write_bytes(png)
    print(f"wrote {out} ({len(png) // 1024} KB, {WIDTH}x{HEIGHT}, year {year})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fonts-dir", type=Path,
                        default=os.environ.get("YGC_FONTS_DIR") or ROOT / "fonts")
    this_year = default_year(datetime.now(timezone.utc).date())
    parser.add_argument("--year", type=int, default=this_year,
                        help="the generic image's year (default: the default year)")
    parser.add_argument("--out", type=Path, default=ROOT / "web/static/og-image.png",
                        help="the generic image's path")
    parser.add_argument("--out-dir", type=Path,
                        help="write og-image-<year>.png here for each of --years")
    parser.add_argument("--years", type=int, nargs="+",
                        default=[this_year, this_year + 1],
                        help="years for --out-dir (default: the default year and the next)")
    args = parser.parse_args(argv)

    calendar_core.FONT_PATHS[:] = [Path(args.fonts_dir)]
    if args.out_dir is None:
        write_png(args.year, args.out)
        return 0
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for year in args.years:
        write_png(year, args.out_dir / og_image_name(year))
    return 0


if __name__ == "__main__":
    sys.exit(main())
