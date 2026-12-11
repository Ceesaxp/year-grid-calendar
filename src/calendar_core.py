"""Core calendar generation logic for year grid calendar."""

import logging
import math
import re
import threading
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, BinaryIO

from reportlab.lib.colors import Color, HexColor, black
from reportlab.lib.pagesizes import A1, A2, A3, landscape
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from styles import STYLES

logger = logging.getLogger(__name__)

# Font search paths
FONT_PATHS = [
    Path(__file__).parent.parent / "fonts",  # Bundled fonts
    Path.home() / "Library" / "Fonts",
    Path("/Library/Fonts"),
    Path("/System/Library/Fonts"),
]

# PDF standard fonts that don't require file lookup
STANDARD_FONTS = {
    "Helvetica",
    "Helvetica-Bold",
    "Helvetica-Oblique",
    "Helvetica-BoldOblique",
    "Courier",
    "Courier-Bold",
    "Courier-Oblique",
    "Courier-BoldOblique",
    "Times-Roman",
    "Times-Bold",
    "Times-Italic",
    "Times-BoldItalic",
}


def find_font(font_name: str) -> str | None:
    """Search for a font file in system font directories.

    Args:
        font_name: Font name with or without .ttf/.ttc extension

    Returns:
        Full path to font file if found, None otherwise (including for names
        that are absolute or contain a path separator, which could otherwise
        escape FONT_PATHS)
    """
    if "/" in font_name or "\\" in font_name or Path(font_name).is_absolute():
        return None

    # If no extension provided, try both .ttf and .ttc
    if not (font_name.endswith(".ttf") or font_name.endswith(".ttc")):
        extensions = [".ttf", ".ttc"]
    else:
        extensions = [""]

    for font_dir in FONT_PATHS:
        if font_dir.exists():
            for ext in extensions:
                font_path = font_dir / (font_name + ext)
                if font_path.exists():
                    return str(font_path)
    return None


# Resolved font file path -> registered ReportLab font name, or None if the
# file failed to load. Each TTF is parsed at most once per process; guarded by
# _REGISTER_LOCK for thread safety.
_REGISTERED_FONTS: dict[str, str | None] = {}
_REGISTER_LOCK = threading.Lock()

# Registered TTFonts are shared process-wide. Their parser keeps a mutable
# read cursor that c.save() moves while subsetting glyphs (TTFontFile.makeSubset),
# so saves must be serialized. Drawing (stringWidth/splitString) only reads
# precomputed tables and per-document state, so it may run concurrently.
_SAVE_LOCK = threading.Lock()


def _unique_font_name(font_path: Path) -> str:
    """Font name for a file: its stem, suffixed if the name is already taken."""
    taken = STANDARD_FONTS | set(pdfmetrics.getRegisteredFontNames())
    taken |= {n for n in _REGISTERED_FONTS.values() if n}
    name, n = font_path.stem, 1
    while name in taken:
        n += 1
        name = f"{font_path.stem}-{n}"
    return name


def register_font(font_file: str, fallback: str) -> str:
    """Register a font once per process and return its ReportLab name.

    Args:
        font_file: Font filename to search for (or standard font name)
        fallback: Font name returned if the file is not found or fails to load

    Returns:
        Standard font name as given, the registered name unique to the
        resolved font file (e.g. "NotoSans-Regular"), or fallback
    """
    if font_file in STANDARD_FONTS:
        return font_file

    found = find_font(font_file)
    if not found:
        logger.warning("Font not found: %s", font_file)
        return fallback
    font_path = Path(found).resolve()

    with _REGISTER_LOCK:
        key = str(font_path)
        if key in _REGISTERED_FONTS:
            return _REGISTERED_FONTS[key] or fallback
        name = _unique_font_name(font_path)
        try:
            # For .ttc collections use the first font in the collection
            if font_path.suffix == ".ttc":
                pdfmetrics.registerFont(TTFont(name, key, subfontIndex=0))
            else:
                pdfmetrics.registerFont(TTFont(name, key))
        except Exception as e:
            _REGISTERED_FONTS[key] = None  # don't re-parse a broken file
            logger.warning("Failed to register font %s: %s", font_file, e)
            return fallback
        _REGISTERED_FONTS[key] = name
        logger.info("Registered font %s from %s", name, key)
        return name


@dataclass(frozen=True)
class FontSet:
    """Registered ReportLab font names used to render one calendar."""

    regular: str
    bold: str
    italic: str
    title: str


DEFAULT_FONTS = FontSet("Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-Bold")


NOTES_MODES = ("lines", "dots", "none")


@dataclass(frozen=True)
class RenderOptions:
    """Everything about how one calendar is drawn, apart from its content.

    fonts: registered faces; paper: "A1", "A2" or "A3"; notes: "lines",
    "dots" or "none"; week_numbers: show ISO week numbers on Mondays.
    """

    fonts: FontSet = DEFAULT_FONTS
    paper: str = "A1"
    notes: str = "lines"
    week_numbers: bool = False

    def __post_init__(self):
        if self.paper not in PAPER_SIZES:
            raise ValueError(f"Unknown paper: choose one of {', '.join(PAPER_SIZES)}")
        if self.notes not in NOTES_MODES:
            raise ValueError(f"Unknown notes mode: choose one of {', '.join(NOTES_MODES)}")


# Everything is drawn in A1 landscape coordinates, then scaled to the paper.
PAGE_WIDTH, PAGE_HEIGHT = landscape(A1)
PAPER_SIZES: dict[str, tuple[float, float]] = {
    "A1": landscape(A1),
    "A2": landscape(A2),
    "A3": landscape(A3),
}
_PAPER_SCALES = {"A1": 1.0, "A2": 1 / math.sqrt(2), "A3": 0.5}
MARGIN = 15.5 * mm

# Grid setup
COLS: int = 31
ROWS: int = 13
CELL_WIDTH = 26 * mm
CELL_HEIGHT = 40 * mm
BORDER = 1  # grid inset from its origin, in points

# Calculate grid origin (bottom-left of grid)
GRID_WIDTH = COLS * CELL_WIDTH + 2 * BORDER
GRID_HEIGHT = ROWS * CELL_HEIGHT + 2 * BORDER
GRID_X = MARGIN
GRID_Y = MARGIN

# Line weights (points at A1)
HAIRLINE = 0.35  # cell borders
MONTH_RULE = 1.2  # left edge of each month start
FRAME = 1.0  # outer frame
NOTE_LINE = 0.3  # writing lines in day cells

# Colors (CMYK-safe values; no pure RGB red)
TEXT = black
GRAPHITE = HexColor("#55585C")  # weekday names
HAIRLINE_GREY = HexColor("#9A9A9A")
NOTE_GREY = HexColor("#C8C8C8")
WEEKEND_RED = HexColor("#BF1F26")  # Color(0.75, 0.12, 0.15)
DIMMED_RED = Color(0.78, 0.45, 0.45)  # next year's weekend dates
GRAY_50 = Color(0.5, 0.5, 0.5)  # next year's numbers, dots, week numbers
LIGHT_GREY = Color(0.68, 0.68, 0.68)  # next year's weekday names and markers

# Type sizes (points at A1)
DAY_SIZE = 15
WEEKDAY_SIZE = 8
EVENT_SIZE = 8
EVENT_LEADING = 9.6
EVENT_MAX_LINES = 3
WEEK_SIZE = 6.5
DOT_SIZE = 14
TITLE_CAP_HEIGHT = 50  # title cap height: about 72 pt for a typical face
TITLE_GAP = 10 * mm  # grid top to title baseline
PADDING = 2 * mm
EVENT_BAR = 0.8 * mm  # accent bar along the top of days with events
NOTE_CLEARANCE = 1.5  # min gap between event text and a note row, points
NOTE_SPACING = 6.5 * mm  # writing lines, measured up from the cell bottom
MARKER_FILL = 0.7  # month name length as a share of the cell height

# Event text
MAX_EVENT_LENGTH = 200  # characters kept per event at parse time
ELLIPSIS = "…"

# Month marker names. One table, so other languages can be added later.
MONTH_ABBR = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
              "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def get_weekday_name(d: date) -> str:
    """Return 3-letter weekday name."""
    return d.strftime("%a")


def is_weekend(d: date) -> bool:
    """Check if date is Saturday or Sunday."""
    return d.weekday() >= 5


def is_valid_month_day(month: int, day: int) -> bool:
    """True if (month, day) is a real calendar day in a leap year (29 Feb ok)."""
    try:
        date(2000, month, day)  # 2000 is a leap year
    except ValueError:
        return False
    return True


def parse_events_file(filepath: str, year: int) -> dict[tuple[int, int], str]:
    """Parse events file and return dictionary of events by (month, day).

    Args:
        filepath: Path to events file
        year: Year for the calendar (to parse month names correctly)

    Returns:
        Dictionary mapping (month, day) tuples to event descriptions
    """
    if not filepath or not Path(filepath).exists():
        return {}

    with open(filepath, "r", encoding="utf-8") as f:
        return parse_events_text(f.read(), year)


def parse_events_text(text: str, year: int) -> dict[tuple[int, int], str]:
    """Parse events text and return dictionary of events by (month, day).

    Args:
        text: Events file contents (format: DDMMM  Event description)
        year: Year for the calendar

    Returns:
        Dictionary mapping (month, day) tuples to event descriptions
    """
    events: dict[tuple[int, int], str] = {}

    # Month name to number mapping
    month_map = {
        "jan": 1,
        "feb": 2,
        "mar": 3,
        "apr": 4,
        "may": 5,
        "jun": 6,
        "jul": 7,
        "aug": 8,
        "sep": 9,
        "oct": 10,
        "nov": 11,
        "dec": 12,
    }

    # Never log line contents: event text is private (see doc/SECURITY.md).
    skipped = 0
    for line_no, line in enumerate(text.split("\n"), start=1):
        line = line.strip()

        # Skip empty lines and comments
        if not line or line.startswith("#"):
            continue

        # Parse format: DDMMM  Event description
        # Match: 2 digits, 3 letters, whitespace, then event text
        match = re.match(r"^(\d{2})([a-zA-Z]{3})\s+(.+)$", line)
        if match:
            day_str, month_str, event_text = match.groups()
            day = int(day_str)
            month = month_map.get(month_str.lower())

            if month and is_valid_month_day(month, day):
                events[(month, day)] = event_text[:MAX_EVENT_LENGTH]
                continue
            logger.debug("Events line %d: invalid date", line_no)
        else:
            logger.debug("Events line %d: unparseable", line_no)
        skipped += 1

    if skipped:
        logger.warning("Events: %d lines skipped", skipped)
    return events


def generate_calendar_cells(year: int, events: dict[tuple[int, int], str]) -> list[Any]:
    """Generate all cells for the specified year calendar + partial next year.

    Args:
        year: The year to generate calendar for
        events: Dictionary of events by (month, day)

    Returns:
        List of cell tuples (type, value, date_obj, is_gray, event)
    """
    cells: list[Any] = []
    is_leap_year = (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0)

    # Main year calendar
    current_date = date(year, 1, 1)
    current_month = 1

    # Add January label
    cells.append(("month", MONTH_ABBR[0], None, False, None))

    while current_date.year == year:
        if current_date.month != current_month:
            # New month - add label
            current_month = current_date.month
            cells.append(("month", MONTH_ABBR[current_month - 1], None, False, None))

        # Get event for this date if any
        event = events.get((current_date.month, current_date.day))
        cells.append(("day", current_date.day, current_date, False, event))

        # If we just added Feb 28 and it's not a leap year, add empty Feb 29
        if current_date.month == 2 and current_date.day == 28 and not is_leap_year:
            cells.append(("empty", None, None, False, None))

        current_date += timedelta(days=1)

    # After Dec 31: Add next year cell
    next_year = year + 1
    cells.append(("year", str(next_year), None, True, None))

    # Add January next year label (gray)
    cells.append(("month", MONTH_ABBR[0], None, True, None))

    # Add partial days of January next year (gray)
    for day in range(1, 24):
        d = date(next_year, 1, day)
        event = events.get((1, day))
        cells.append(("day", day, d, True, event))

    return cells


def fit_text(text: str, font: str, size: float, max_width: float) -> str:
    """Return text, or its longest prefix plus an ellipsis, fitting max_width.

    Text longer than MAX_EVENT_LENGTH characters is always truncated, even if
    it would fit by width (zero-width glyphs measure 0), so the result has at
    most MAX_EVENT_LENGTH + 1 characters and the cost is
    O(MAX_EVENT_LENGTH * log MAX_EVENT_LENGTH) whatever len(text) is.
    Returns "" if not even the ellipsis fits.
    """

    def width(s: str) -> float:
        return pdfmetrics.stringWidth(s, font, size)

    capped = text[:MAX_EVENT_LENGTH]
    if len(capped) == len(text) and width(text) <= max_width:
        return text
    if width(ELLIPSIS) > max_width:
        return ""

    # Binary search for the longest prefix with width(prefix + ellipsis) fitting.
    lo, hi = 0, len(capped)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if width(capped[:mid] + ELLIPSIS) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return capped[:lo] + ELLIPSIS


def wrap_event(
    text: str, font: str, size: float, max_width: float, max_lines: int = EVENT_MAX_LINES
) -> list[str]:
    """Greedily wrap text on spaces into at most max_lines lines fitting max_width.

    Only the first MAX_EVENT_LENGTH characters are considered. If text does
    not fit (or was cut by that cap), the last line ends with an ellipsis via
    fit_text. Each word is measured once and line widths are summed, and a
    word wider than a line is split by binary search, so the cost is
    O(MAX_EVENT_LENGTH * log MAX_EVENT_LENGTH) whatever len(text) is.
    """

    def width(s: str) -> float:
        return pdfmetrics.stringWidth(s, font, size)

    capped = text[:MAX_EVENT_LENGTH]
    words = capped.split()
    space = width(" ")
    lines: list[str] = []
    line, line_width = "", 0.0
    i = 0
    while i < len(words) and len(lines) < max_lines:
        word = words[i]
        word_width = width(word)
        if not line and word_width > max_width:  # split an over-long word
            head = _longest_fitting_prefix(word, width, max_width)
            lines.append(head)
            words[i] = word[len(head):]
        elif not line:
            line, line_width = word, word_width
            i += 1
        elif line_width + space + word_width <= max_width:
            line, line_width = f"{line} {word}", line_width + space + word_width
            i += 1
        else:
            lines.append(line)
            line = ""
    if line:  # words ran out with lines to spare
        lines.append(line)

    rest = " ".join(words[i:])
    if lines and rest:  # the next word does not fit, so fit_text truncates
        lines[-1] = fit_text(f"{lines[-1]} {rest}", font, size, max_width)
    elif lines and len(capped) < len(text):  # cut by the cap: force an ellipsis
        last = lines[-1] + ELLIPSIS
        if width(last) > max_width:
            last = fit_text(last, font, size, max_width)
        lines[-1] = last
    return lines


def _longest_fitting_prefix(word: str, width, max_width: float) -> str:
    """Longest prefix of word (at least one character) whose width fits."""
    lo, hi = 1, len(word)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if width(word[:mid]) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return word[:lo]


def cap_height(font: str) -> float:
    """Cap height of font per point of size (0.7 if the face does not say)."""
    face = pdfmetrics.getFont(font).face
    cap = getattr(face, "capHeight", None)
    return cap / 1000 if cap else 0.7


def month_marker_size(font: str) -> float:
    """One size for every month name: the widest fills MARKER_FILL of the cell
    height, unless the rotated cap height would crowd the cell width."""
    widest = max(pdfmetrics.stringWidth(m, font, 1) for m in MONTH_ABBR)
    by_length = MARKER_FILL * CELL_HEIGHT / widest
    by_width = 0.6 * CELL_WIDTH / cap_height(font)
    return min(by_length, by_width)


def title_size(title: str, font: str) -> float:
    """Title size giving a TITLE_CAP_HEIGHT cap height, shrunk to fit the grid."""
    size = TITLE_CAP_HEIGHT / cap_height(font)
    text_width = pdfmetrics.stringWidth(title, font, size)
    if text_width > GRID_WIDTH:
        size *= GRID_WIDTH / text_width
    return size


def week_label(d: date) -> str | None:
    """ISO week label ("W12") for Mondays, None for other days."""
    if d.weekday() != 0:
        return None
    return f"W{d.isocalendar()[1]}"


def paper_scale(paper: str) -> float:
    """Factor from the A1 drawing to the paper (A2: 1/sqrt 2, A3: 0.5)."""
    return _PAPER_SCALES[paper]


def note_rows(cell_y: float, free_top: float) -> list[float]:
    """Heights of up to three note rows, at fixed steps up from the cell bottom,
    leaving out only rows the text above free_top would overlap."""
    rows = [cell_y + NOTE_SPACING * (k + 1) for k in range(3)]
    return [y for y in rows if y <= free_top - NOTE_CLEARANCE]


def _cell_origin(index: int) -> tuple[float, float]:
    """Bottom-left corner of the cell at a ribbon index (row-major from top-left)."""
    row, col = divmod(index, COLS)
    x = GRID_X + BORDER + col * CELL_WIDTH
    y = GRID_Y + GRID_HEIGHT - BORDER - (row + 1) * CELL_HEIGHT
    return x, y


def month_rule_cells(cells: list[Any]) -> list[tuple[int, int]]:
    """(row, col) of each month marker and the next-year cell, except in col 0
    where the outer frame already marks the edge."""
    return [
        divmod(i, COLS)
        for i, cell in enumerate(cells)
        if cell[0] in ("month", "year") and i % COLS
    ]


def month_rule_segments(cells: list[Any]) -> list[tuple[float, float, float, float]]:
    """Strong vertical rules along the left edge of each month start."""
    segments = []
    for row, col in month_rule_cells(cells):
        x, y = _cell_origin(row * COLS + col)
        segments.append((x, y, x, y + CELL_HEIGHT))
    return segments


def draw_grid(c: canvas.Canvas, cells: list[Any]) -> None:
    """Draw every cell border once: hairlines, then month rules, then the frame."""
    left = GRID_X + BORDER
    right = left + COLS * CELL_WIDTH
    top = GRID_Y + GRID_HEIGHT - BORDER
    bottom = top - ROWS * CELL_HEIGHT
    interior = [(left + k * CELL_WIDTH, bottom, left + k * CELL_WIDTH, top)
                for k in range(1, COLS)]
    interior += [(left, top - k * CELL_HEIGHT, right, top - k * CELL_HEIGHT)
                 for k in range(1, ROWS)]
    c.saveState()
    c.setLineCap(0)
    c.setStrokeColor(HAIRLINE_GREY)
    c.setLineWidth(HAIRLINE)
    c.lines(interior)
    c.setStrokeColor(black)
    c.setLineWidth(MONTH_RULE)
    c.lines(month_rule_segments(cells))
    c.setLineWidth(FRAME)
    c.setLineJoin(0)
    c.rect(left, bottom, right - left, top - bottom)
    c.restoreState()


def _draw_month(c, x, y, value, is_gray, fonts: FontSet) -> None:
    """Month name set vertically (reading bottom to top), centred in the cell."""
    size = month_marker_size(fonts.bold)
    c.saveState()
    c.setFillColor(LIGHT_GREY if is_gray else TEXT)
    c.setFont(fonts.bold, size)
    c.translate(x + CELL_WIDTH / 2, y + CELL_HEIGHT / 2)
    c.rotate(90)
    c.drawCentredString(0, -cap_height(fonts.bold) * size / 2, value)
    c.restoreState()


def _draw_year(c, x, y, value, fonts: FontSet) -> None:
    """Next year as two centred lines: "20" regular over "28" bold, in grey."""
    top_text, bottom_text = value[:2], value[2:]
    widest = max(pdfmetrics.stringWidth(top_text, fonts.regular, 1),
                 pdfmetrics.stringWidth(bottom_text, fonts.bold, 1))
    size = min(40, 0.66 * CELL_WIDTH / widest)
    cap = max(cap_height(fonts.regular), cap_height(fonts.bold)) * size
    gap = 0.45 * cap
    bottom_y = y + (CELL_HEIGHT - 2 * cap - gap) / 2
    c.setFillColor(GRAY_50)
    c.setFont(fonts.regular, size)
    c.drawCentredString(x + CELL_WIDTH / 2, bottom_y + cap + gap, top_text)
    c.setFont(fonts.bold, size)
    c.drawCentredString(x + CELL_WIDTH / 2, bottom_y, bottom_text)


def _draw_day(c, x, y, value, date_obj, is_gray, event, fonts: FontSet,
              options: RenderOptions) -> None:
    weekend = is_weekend(date_obj)
    if weekend:
        number_color = DIMMED_RED if is_gray else WEEKEND_RED
    else:
        number_color = GRAY_50 if is_gray else TEXT
    number_font = fonts.bold if weekend else fonts.regular

    # Date line: "17 Sat", the weekday right after the number on its baseline.
    day_str = f"{value:02d}"
    baseline = y + CELL_HEIGHT - PADDING - cap_height(number_font) * DAY_SIZE
    c.setFillColor(number_color)
    c.setFont(number_font, DAY_SIZE)
    c.drawString(x + PADDING, baseline, day_str)
    weekday_x = (x + PADDING + pdfmetrics.stringWidth(day_str, number_font, DAY_SIZE)
                 + 0.25 * DAY_SIZE)
    c.setFillColor(LIGHT_GREY if is_gray else GRAPHITE)
    c.setFont(fonts.regular, WEEKDAY_SIZE)
    c.drawString(weekday_x, baseline, get_weekday_name(date_obj))

    free_top = baseline - 0.3 * DAY_SIZE
    if event:
        c.setFillColor(WEEKEND_RED if not is_gray else DIMMED_RED)
        c.rect(x, y + CELL_HEIGHT - EVENT_BAR, CELL_WIDTH, EVENT_BAR, stroke=0, fill=1)
        lines = wrap_event(event, fonts.regular, EVENT_SIZE, CELL_WIDTH - 2 * PADDING)
        c.setFillColor(GRAY_50 if is_gray else TEXT)
        c.setFont(fonts.regular, EVENT_SIZE)
        line_y = baseline - DAY_SIZE * 0.35 - EVENT_LEADING
        for line in lines:
            c.drawString(x + PADDING, line_y, line)
            free_top = line_y - 0.3 * EVENT_SIZE
            line_y -= EVENT_LEADING

    if options.notes == "lines":
        rows = note_rows(y, free_top)
        if rows:
            c.setStrokeColor(NOTE_GREY)
            c.setLineWidth(NOTE_LINE)
            c.lines([(x + PADDING, r, x + CELL_WIDTH - PADDING, r) for r in rows])
    elif options.notes == "dots":
        c.setFillColor(GRAY_50)
        c.setFont(fonts.regular, DOT_SIZE)
        for r in note_rows(y, free_top):
            c.drawString(x + PADDING, r - 0.25 * DOT_SIZE, "•")

    label = week_label(date_obj) if options.week_numbers else None
    if label:
        c.setFillColor(GRAY_50)
        c.setFont(fonts.regular, WEEK_SIZE)
        c.drawRightString(x + CELL_WIDTH - PADDING, y + PADDING * 0.8, label)


def draw_cell(
    c: canvas.Canvas,
    x: float,
    y: float,
    cell_type: str,
    value: str,
    date_obj: date,
    is_gray: bool,
    event: str | None,
    fonts: FontSet = DEFAULT_FONTS,
    options: RenderOptions | None = None,
):
    """Draw a single cell's contents (borders come from draw_grid)."""
    if cell_type == "month":
        _draw_month(c, x, y, value, is_gray, fonts)
    elif cell_type == "year":
        _draw_year(c, x, y, value, fonts)
    elif cell_type == "day":
        _draw_day(c, x, y, value, date_obj, is_gray, event, fonts,
                  options or RenderOptions(fonts=fonts))
    # "empty" (29 Feb in common years) has no content


def create_calendar_pdf(
    output: str | BinaryIO,
    year: int,
    title: str,
    events: dict[tuple[int, int], str],
    fonts: FontSet = DEFAULT_FONTS,
    options: RenderOptions | None = None,
) -> None:
    """Create the calendar PDF.

    Args:
        output: Output PDF path, or a writable binary file-like object
        year: Year to generate calendar for
        title: Title text to display
        events: Dictionary of events by (month, day)
        fonts: Registered fonts to render with (ignored when options is given)
        options: Fonts, paper and layout options; defaults to RenderOptions(fonts)
    """
    if options is None:
        options = RenderOptions(fonts=fonts)
    fonts = options.fonts
    page_width, page_height = PAPER_SIZES[options.paper]
    c: canvas.Canvas = canvas.Canvas(output, pagesize=(page_width, page_height))

    # Draw in A1 coordinates, scaled and centred on the target paper.
    scale = paper_scale(options.paper)
    if scale != 1.0:
        c.translate((page_width - PAGE_WIDTH * scale) / 2,
                    (page_height - PAGE_HEIGHT * scale) / 2)
        c.scale(scale, scale)

    # Title: baseline a fixed distance above the grid
    size = title_size(title, fonts.title)
    c.setFont(fonts.title, size)
    c.setFillColor(TEXT)
    c.drawString(GRID_X + BORDER, GRID_Y + GRID_HEIGHT + TITLE_GAP, title)

    cells = generate_calendar_cells(year, events)
    for index, cell in enumerate(cells):
        cell_type, value, date_obj, is_gray, event = cell
        x, y = _cell_origin(index)
        draw_cell(c, x, y, cell_type, value, date_obj, is_gray, event, fonts, options)

    draw_grid(c, cells)

    with _SAVE_LOCK:  # see _SAVE_LOCK: font subsetting mutates shared faces
        c.save()
    logger.debug(
        "Rendered calendar: year=%d events=%d cells=%d", year, len(events), len(cells)
    )


def setup_style(key: str) -> FontSet:
    """Register a named print style's faces and return them. Mutates no module state.

    Faces that are not installed fall back to the matching Helvetica face.

    Raises:
        ValueError: if key is not one of STYLES
    """
    style = STYLES.get(key)
    if style is None:
        raise ValueError(f"Unknown style: choose one of {', '.join(STYLES)}")
    return FontSet(
        regular=register_font(style.regular, "Helvetica"),
        bold=register_font(style.bold, "Helvetica-Bold"),
        italic=register_font(style.italic, "Helvetica-Oblique"),
        title=register_font(style.title, "Helvetica-Bold"),
    )


def with_font_overrides(
    fonts: FontSet,
    regular: str | None = None,
    bold: str | None = None,
    title: str | None = None,
) -> FontSet:
    """Replace the supplied faces of fonts; a face that fails to load is kept."""
    return replace(
        fonts,
        regular=register_font(regular, fonts.regular) if regular else fonts.regular,
        bold=register_font(bold, fonts.bold) if bold else fonts.bold,
        title=register_font(title, fonts.title) if title else fonts.title,
    )


def setup_fonts(
    font: str = "Helvetica",
    bold_font: str = "Helvetica-Bold",
    title_font: str | None = None,
) -> FontSet:
    """Register fonts for calendar generation. Mutates no module state.

    Args:
        font: Regular font name or filename
        bold_font: Bold font name or filename
        title_font: Title font name or filename (defaults to bold_font)

    Returns:
        FontSet of registered ReportLab font names
    """
    regular = register_font(font, "Courier")
    bold = register_font(bold_font, "Courier-Bold")

    # Try to find italic variant
    italic_font = font.replace("-Regular", "-Italic").replace("Regular", "Italic")
    if italic_font == font:
        if "Helvetica" in font:
            italic_font = "Helvetica-Oblique"
        elif "Courier" in font:
            italic_font = "Courier-Oblique"
        else:
            italic_font = font
    italic = register_font(italic_font, "Courier-Oblique")

    # Use bold font for title if title-font not specified
    title_font_file = title_font if title_font else bold_font
    title = register_font(title_font_file, "Courier-Bold")

    return FontSet(regular, bold, italic, title)
