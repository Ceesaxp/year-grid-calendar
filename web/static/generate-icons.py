#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow>=10.0.0"]
# ///
"""Draw the app icons and favicons for Year Grid Calendar.

The motif is the printed sheet: a white sheet holding a small grid in the
calendar's 31-column logic, with a black month-start rule and a pair of red
weekend cells. Everything is drawn on whole pixels in the site palette, read
from site.css, with no antialiasing, so each size is crisp and reproducible.

    uv run --with pillow web/static/generate-icons.py
"""

import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

STATIC = Path(__file__).resolve().parent


def site_palette(css: str) -> dict[str, tuple[int, int, int]]:
    """The six-digit custom-property colours in site.css, by name."""
    return {name: tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
            for name, value in re.findall(r"--([\w-]+):\s*#([0-9A-Fa-f]{6})\b", css)}


PALETTE = site_palette((STATIC / "site.css").read_text())
WALL, SHEET, INK, RED = (PALETTE[n] for n in ("wall", "sheet", "ink", "red"))
HAIR, GRID_HAIR = PALETTE["hair"], PALETTE["grid-hair"]


@dataclass(frozen=True)
class Grid:
    """A grid of cols x rows cells. red: (row, col) cells filled red.
    rule: (row, col) whose left edge carries the month-start rule."""

    cols: int
    rows: int
    red: tuple[tuple[int, int], ...]
    rule: tuple[int, int]


# Favicons: the sheet fills the square and the grid frame is the icon's edge.
# Fewer, larger cells the smaller the icon.
SMALL_GRIDS = {
    16: Grid(cols=3, rows=3, red=((1, 2),), rule=(1, 1)),
    32: Grid(cols=4, rows=4, red=((1, 2), (1, 3)), rule=(2, 1)),
    48: Grid(cols=5, rows=5, red=((1, 3), (1, 4)), rule=(3, 2)),
}

# Larger icons: the sheet, with a flat shadow, sits on the wall. GRID_SPAN is
# the grid's width as a share of the icon. Android icons are maskable, so their
# sheet stays inside the safe zone, a centred circle 80% of the icon wide.
LARGE_GRID = Grid(cols=8, rows=5, red=((1, 5), (1, 6)), rule=(3, 3))
GRID_SPAN = 0.64
MASKABLE_GRID_SPAN = 0.51

PNG_ICONS = {
    "favicon-16x16.png": 16,
    "favicon-32x32.png": 32,
    "favicon-96x96.png": 96,
    "apple-touch-icon.png": 180,
    "apple-touch-icon-precomposed.png": 180,
    "apple-touch-icon-120x120.png": 120,
    "apple-touch-icon-152x152.png": 152,
    "apple-touch-icon-167x167.png": 167,
    "apple-touch-icon-180x180.png": 180,
    "android-chrome-192x192.png": 192,
    "android-chrome-512x512.png": 512,
}
ICO_SIZES = (16, 32, 48)


def lines(start: int, length: int, cells: int, hair: int) -> list[int]:
    """Left (or top) edge of each cell, then the far edge, for cells of near
    equal size separated by hair-wide lines across length pixels."""
    span = length + hair
    return [start + round(i * span / cells) for i in range(cells)] + [start + length + hair]


def draw_grid(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int],
              grid: Grid, frame: int, hair: int, rule: int, hair_colour) -> None:
    """Draw grid inside box (left, top, right, bottom exclusive): a black
    frame, hairlines between cells, red cells and one month-start rule."""
    left, top, right, bottom = box
    draw.rectangle((left, top, right - 1, bottom - 1), fill=INK)
    inner_l, inner_t = left + frame, top + frame
    xs = lines(inner_l, right - frame - inner_l, grid.cols, hair)
    ys = lines(inner_t, bottom - frame - inner_t, grid.rows, hair)
    draw.rectangle((inner_l, inner_t, right - frame - 1, bottom - frame - 1), fill=hair_colour)
    for r in range(grid.rows):
        for c in range(grid.cols):
            fill = RED if (r, c) in grid.red else SHEET
            draw.rectangle((xs[c], ys[r], xs[c + 1] - hair - 1, ys[r + 1] - hair - 1), fill=fill)
    r, c = grid.rule
    x = xs[c] - hair
    draw.rectangle((x, ys[r] - hair, x + rule - 1, ys[r + 1] - 1), fill=INK)


def small_icon(size: int) -> Image.Image:
    """A favicon: the grid fills the square, its frame the icon's edge."""
    grid = SMALL_GRIDS[size]
    frame = 1 if size < 32 else 2
    img = Image.new("RGB", (size, size), SHEET)
    draw_grid(ImageDraw.Draw(img), (0, 0, size, size), grid,
              frame=frame, hair=1, rule=frame + 1, hair_colour=HAIR)
    return img


def large_icon(size: int, span: float = GRID_SPAN) -> Image.Image:
    """A touch or Android icon: the sheet, with a flat shadow, on the wall."""
    grid = LARGE_GRID
    frame = max(2, round(size / 100))
    hair = max(1, round(size / 180))
    rule = max(3, round(size / 60))
    pitch = round(size * span / grid.cols)
    grid_w = grid.cols * pitch - hair + 2 * frame
    grid_h = grid.rows * pitch - hair + 2 * frame
    pad = round(size * 0.045)
    sheet_w, sheet_h = grid_w + 2 * pad, grid_h + 2 * pad
    sheet_l, sheet_t = (size - sheet_w) // 2, (size - sheet_h) // 2
    shadow = max(1, round(size / 90))

    img = Image.new("RGB", (size, size), WALL)
    draw = ImageDraw.Draw(img)
    draw.rectangle((sheet_l + shadow, sheet_t + shadow,
                    sheet_l + sheet_w + shadow - 1, sheet_t + sheet_h + shadow - 1), fill=HAIR)
    draw.rectangle((sheet_l, sheet_t, sheet_l + sheet_w - 1, sheet_t + sheet_h - 1), fill=SHEET)
    gl, gt = sheet_l + pad, sheet_t + pad
    draw_grid(draw, (gl, gt, gl + grid_w, gt + grid_h), grid,
              frame=frame, hair=hair, rule=rule, hair_colour=GRID_HAIR)
    return img


def icon(name: str, size: int) -> Image.Image:
    if size in SMALL_GRIDS:
        return small_icon(size)
    if name.startswith("android-chrome-"):
        return large_icon(size, MASKABLE_GRID_SPAN)
    return large_icon(size)


def main() -> None:
    for name, size in PNG_ICONS.items():
        icon(name, size).save(STATIC / name, "PNG", optimize=True)
        print(f"{name} ({size}x{size})")
    base, *rest = (small_icon(s) for s in sorted(ICO_SIZES, reverse=True))
    base.save(STATIC / "favicon.ico", format="ICO",
              sizes=[(s, s) for s in ICO_SIZES], append_images=rest)
    print(f"favicon.ico ({', '.join(f'{s}x{s}' for s in ICO_SIZES)})")


if __name__ == "__main__":
    main()
