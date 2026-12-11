"""Write WOFF2 subsets of the bundled TTFs for the web page.

    python web/build_webfonts.py SRC_DIR OUT_DIR

Every TTF listed in fonts/SHA256SUMS must be in SRC_DIR; the run stops with
a non-zero exit before writing anything if one is missing. Each becomes
OUT_DIR/<name>.woff2, subset to Latin-1, Latin Extended bits used in
Western European text, general punctuation, the euro, numero and trade
marks, and basic Cyrillic plus Ukrainian. The default layout features (kern,
liga, locl, mark...) are kept, plus tnum for tabular figures.

The script only creates OUT_DIR and writes files in it; it deletes nothing.
Needs the "webfonts" dependency group (fonttools[woff]); it is a build step,
not a runtime dependency.
"""

import sys
from pathlib import Path

from fontTools import subset

SHA256SUMS = Path(__file__).resolve().parent.parent / "fonts" / "SHA256SUMS"

UNICODE_RANGES = (
    "U+0000-00FF", "U+0131", "U+0152-0153", "U+02C6", "U+02DA", "U+02DC",
    "U+2000-206F", "U+2116", "U+20AC", "U+2122", "U+2212",
    "U+0400-045F", "U+0490-0491",
)
EXTRA_LAYOUT_FEATURES = ("tnum", "kern")


def subset_unicodes() -> set[int]:
    """Code points of UNICODE_RANGES."""
    codepoints: set[int] = set()
    for spec in UNICODE_RANGES:
        first, _, last = spec.removeprefix("U+").partition("-")
        codepoints.update(range(int(first, 16), int(last or first, 16) + 1))
    return codepoints


def listed_ttfs(sums_file: Path = SHA256SUMS) -> list[str]:
    """The .ttf file names listed in a SHA256SUMS file."""
    names = []
    for line in sums_file.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].endswith(".ttf"):
            names.append(parts[1].lstrip("*"))
    return names


def subset_options() -> subset.Options:
    options = subset.Options()
    options.flavor = "woff2"
    options.layout_features = list(options.layout_features) + [
        f for f in EXTRA_LAYOUT_FEATURES if f not in options.layout_features
    ]
    options.name_IDs = ["*"]  # keep the licence and copyright names
    options.notdef_outline = True
    return options


def build_woff2(source: Path, target: Path, unicodes: set[int]) -> None:
    options = subset_options()
    font = subset.load_font(str(source), options)
    try:
        subsetter = subset.Subsetter(options=options)
        subsetter.populate(unicodes=sorted(unicodes))
        subsetter.subset(font)
        subset.save_font(font, str(target), options)
    finally:
        font.close()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    src_dir, out_dir = Path(args[0]), Path(args[1])

    names = listed_ttfs()
    missing = [n for n in names if not (src_dir / n).is_file()]
    if missing:
        print(f"missing source TTFs in {src_dir}: {', '.join(missing)}", file=sys.stderr)
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    unicodes = subset_unicodes()
    for name in names:
        target = out_dir / (Path(name).stem + ".woff2")
        build_woff2(src_dir / name, target, unicodes)
        print(f"{target} {target.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
