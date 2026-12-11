"""Tests for the app icons and favicons in web/static/ and the manifest that
lists them."""

import json
import re
import struct
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
TEMPLATE = ROOT / "web" / "templates" / "index.html"
MANIFEST = STATIC / "manifest.json"
SITE_CSS = STATIC / "site.css"

ICON_GLOBS = ("favicon-*.png", "apple-touch-icon*.png", "android-chrome-*.png")
ANDROID_ICONS = ("android-chrome-192x192.png", "android-chrome-512x512.png")


def css_colour(name: str) -> str:
    """The value of a custom property in site.css, e.g. css_colour("wall")."""
    match = re.search(rf"--{name}:\s*(#[0-9A-Fa-f]{{6}})", SITE_CSS.read_text())
    assert match, f"--{name} not found in site.css"
    return match.group(1).upper()


def rgb(hex_colour: str) -> tuple[int, int, int]:
    return tuple(int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))


def png_size(path: Path) -> tuple[int, int]:
    """Width and height from the PNG IHDR chunk."""
    data = path.read_bytes()[:24]
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} is not a PNG"
    assert data[12:16] == b"IHDR"
    return struct.unpack(">II", data[16:24])


def ico_sizes(path: Path) -> set[int]:
    """The square sizes listed in an ICO directory (0 means 256)."""
    data = path.read_bytes()
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind) == (0, 1), f"{path.name} is not an ICO"
    sizes = set()
    for i in range(count):
        width, height = struct.unpack("<BB", data[6 + 16 * i:8 + 16 * i])
        assert width == height
        sizes.add(width or 256)
    return sizes


def size_from_name(name: str) -> int | None:
    match = re.search(r"-(\d+)x(\d+)\.png$", name)
    return int(match.group(1)) if match else None


def html_icon_links() -> list[tuple[str, int | None]]:
    """(static file name, claimed size) for each icon <link> in the head."""
    links = []
    for tag in re.findall(r"<link\b[^>]*>", TEMPLATE.read_text()):
        rel = re.search(r'rel="([^"]+)"', tag).group(1)
        if "icon" not in rel:
            continue
        href = re.search(r'href="/static/([^"?]+)"', tag).group(1)
        sizes = re.search(r'sizes="(\d+)x\d+"', tag)
        links.append((href, int(sizes.group(1)) if sizes else None))
    return links


def manifest_icons() -> list[tuple[str, int]]:
    icons = json.loads(MANIFEST.read_text())["icons"]
    return [(i["src"].removeprefix("/static/"), int(i["sizes"].split("x")[0]))
            for i in icons]


def all_icon_files() -> list[Path]:
    return sorted({p for g in ICON_GLOBS for p in STATIC.glob(g)})


# --- references and sizes ----------------------------------------------------


def test_should_find_icon_links_in_the_head():
    assert len(html_icon_links()) >= 6


@pytest.mark.parametrize("name,claimed", html_icon_links() + manifest_icons())
def test_should_serve_each_referenced_icon_at_its_claimed_size(name, claimed):
    path = STATIC / name
    assert path.is_file(), f"{name} is referenced but missing"
    if name.endswith(".ico"):
        return
    width, height = png_size(path)
    assert width == height, f"{name} is {width}x{height}, not square"
    for expected in (claimed, size_from_name(name)):
        if expected is not None:
            assert width == expected, f"{name} is {width}px, claims {expected}px"


@pytest.mark.parametrize("path", all_icon_files(), ids=lambda p: p.name)
def test_should_match_the_size_in_the_file_name(path):
    width, height = png_size(path)
    assert width == height
    expected = size_from_name(path.name) or 180  # unsized apple-touch icons
    assert width == expected


def test_should_pack_16_32_and_48_px_images_into_favicon_ico():
    assert ico_sizes(STATIC / "favicon.ico") >= {16, 32, 48}


def test_should_put_the_hand_drawn_16_px_favicon_in_the_ico():
    with Image.open(STATIC / "favicon.ico") as ico:
        ico.size = (16, 16)
        from_ico = ico.convert("RGB")
    with Image.open(STATIC / "favicon-16x16.png") as png:
        assert from_ico.tobytes() == png.convert("RGB").tobytes()


# --- palette -----------------------------------------------------------------


def test_should_use_the_site_wall_colour_for_the_manifest():
    manifest = json.loads(MANIFEST.read_text())
    assert manifest["theme_color"].upper() == css_colour("wall")
    assert manifest["background_color"].upper() == css_colour("wall")


def test_should_match_the_meta_theme_colour_to_the_manifest():
    meta = re.search(r'<meta name="theme-color" content="([^"]+)">',
                     TEMPLATE.read_text()).group(1)
    assert meta.upper() == json.loads(MANIFEST.read_text())["theme_color"].upper()


def test_should_mark_android_icons_maskable():
    for icon in json.loads(MANIFEST.read_text())["icons"]:
        if icon["src"].removeprefix("/static/") in ANDROID_ICONS:
            assert "maskable" in icon.get("purpose", "").split()


ICON_PALETTE = {rgb(css_colour(n))
                for n in ("wall", "sheet", "ink", "red", "hair", "grid-hair")}


@pytest.mark.parametrize("path", all_icon_files(), ids=lambda p: p.name)
def test_should_draw_icons_only_in_site_colours_with_a_red_mark(path):
    with Image.open(path) as img:
        assert img.mode == "RGB", f"{path.name} is {img.mode}, want opaque RGB"
        colours = {c for _, c in img.getcolors(maxcolors=1 << 16)}
    stray = colours - ICON_PALETTE
    assert not stray, f"{path.name} has off-palette colours {sorted(stray)[:5]}"
    assert rgb(css_colour("red")) in colours, f"{path.name} has no red mark"


@pytest.mark.parametrize("name", ANDROID_ICONS)
def test_should_keep_android_artwork_inside_the_maskable_safe_zone(name):
    wall = rgb(css_colour("wall"))
    with Image.open(STATIC / name) as img:
        size = img.width
        pixels = img.load()
        radius = 0.4 * size
        centre = size / 2
        for y in range(size):
            for x in range(size):
                dx, dy = x + 0.5 - centre, y + 0.5 - centre
                if dx * dx + dy * dy > radius * radius:
                    assert pixels[x, y] == wall, f"{name} paints ({x},{y}) outside the safe zone"
