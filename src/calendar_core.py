"""Core calendar generation logic for year grid calendar."""

import logging
import re
import threading
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, BinaryIO

from reportlab.lib.colors import Color, black, red
from reportlab.lib.pagesizes import A1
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


@dataclass(frozen=True)
class RenderOptions:
    """Everything about how one calendar is drawn, apart from its content."""

    fonts: FontSet = DEFAULT_FONTS
    paper: str = "A1"
    notes: str = "dots"
    week_numbers: bool = False


# Page setup - A1 Landscape
PAGE_WIDTH, PAGE_HEIGHT = A1[1], A1[0]  # Landscape: swap dimensions
MARGIN = 15.5 * mm

# Grid setup
COLS: int = 31
ROWS: int = 13
CELL_WIDTH = 26 * mm
CELL_HEIGHT = 40 * mm
BORDER = 1  # 2 points

# Title
TITLE_HEIGHT = 32 * mm

# Calculate grid origin (bottom-left of grid)
GRID_WIDTH = COLS * CELL_WIDTH + 2 * BORDER
GRID_HEIGHT = ROWS * CELL_HEIGHT + 2 * BORDER
GRID_X = MARGIN
GRID_Y = MARGIN

# Colors
DIMMED_RED = Color(0.7, 0.3, 0.3)  # Dimmed bold red for next year's weekends
GRAY_50 = Color(0.5, 0.5, 0.5)  # 50% gray for next year's weekdays

# Event text
MAX_EVENT_LENGTH = 200  # characters kept per event at parse time
ELLIPSIS = "…"

# Month labels
MONTH_LABELS = ["J", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"]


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
    cells.append(("month", "J", None, False, None))

    while current_date.year == year:
        if current_date.month != current_month:
            # New month - add label
            current_month = current_date.month
            cells.append(("month", MONTH_LABELS[current_month - 1], None, False, None))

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
    cells.append(("month", "J", None, True, None))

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
):
    """Draw a single cell's contents (borders come from draw_grid)."""
    if cell_type == "empty":
        # Empty cell (Feb 29 on non-leap years) - just draw border, no content
        pass

    elif cell_type == "month":
        # Month label - large centered letter
        c.setFont(fonts.bold, 48)
        c.setFillColor(GRAY_50 if is_gray else black)
        text_width = c.stringWidth(value, fonts.bold, 48)
        text_x = x + (CELL_WIDTH - text_width) / 2
        text_y = y + CELL_HEIGHT / 2 - 16
        c.drawString(text_x, text_y, value)

    elif cell_type == "year":
        # Year label - split into two lines: regular "20", bold "27"
        c.setFillColor(GRAY_50)

        # Split year into two parts (e.g., "2027" -> "20" and "27")
        line1 = value[:2]  # First two digits (regular font)
        line2 = value[2:]  # Last two digits (bold font)

        font_size = 42

        # Calculate centered positions for each line
        text_width1 = c.stringWidth(line1, fonts.regular, font_size)
        text_width2 = c.stringWidth(line2, fonts.bold, font_size)

        text_x1 = x + (CELL_WIDTH - text_width1) / 2
        text_x2 = x + (CELL_WIDTH - text_width2) / 2

        # Calculate vertical centering
        # Total height of both lines plus spacing
        line_spacing = 4  # Small gap between lines
        total_text_height = font_size * 2 + line_spacing

        # Start from center and position both lines
        start_y = y + (CELL_HEIGHT + total_text_height) / 2
        text_y1 = start_y - font_size  # Top line
        text_y2 = start_y - font_size * 2 - line_spacing  # Bottom line

        # Draw first line (regular)
        c.setFont(fonts.regular, font_size)
        c.drawString(text_x1, text_y1, line1)

        # Draw second line (bold)
        c.setFont(fonts.bold, font_size)
        c.drawString(text_x2, text_y2, line2)

    elif cell_type == "day":
        # Day cell
        day_str: str = f"{value:02d}"
        weekday_str: str = get_weekday_name(date_obj)
        weekend: bool = is_weekend(date_obj)

        # Determine colors
        if is_gray:
            if weekend:
                text_color = DIMMED_RED
                font = fonts.bold
            else:
                text_color = GRAY_50
                font = fonts.regular
        else:
            if weekend:
                text_color = red
                font = fonts.bold
            else:
                text_color = black
                font = fonts.regular

        c.setFillColor(text_color)

        # First line: DD on left, Www on right
        c.setFont(font, 10)
        padding = 2 * mm
        line_y = y + CELL_HEIGHT - 4 * mm

        c.drawString(x + padding, line_y, day_str)
        weekday_width = c.stringWidth(weekday_str, font, 10)
        c.drawString(x + CELL_WIDTH - padding - weekday_width, line_y, weekday_str)

        # Event line (always reserve space)
        event_y = line_y - 6 * mm
        if event:
            # Draw event text (truncate if too long)
            c.setFont(fonts.italic, 7)
            c.setFillColor(black if not is_gray else GRAY_50)
            # Truncate event to fit cell width
            max_width = CELL_WIDTH - 2 * padding
            c.drawString(
                x + padding, event_y, fit_text(event, fonts.italic, 7, max_width)
            )

        # Bullet points (always 3, below event line)
        bullet_color = GRAY_50
        c.setFillColor(bullet_color)
        c.setFont(fonts.regular, 14)

        bullet_y_start = event_y - 6 * mm
        bullet_spacing = 6 * mm

        for i in range(3):
            bullet_y = bullet_y_start - i * bullet_spacing
            c.drawString(x + padding, bullet_y, "•")


def draw_grid(c: canvas.Canvas) -> None:
    """Draw every cell border once: the interior lines, then the outer frame."""
    left = GRID_X + BORDER
    right = left + COLS * CELL_WIDTH
    top = GRID_Y + GRID_HEIGHT - BORDER
    bottom = top - ROWS * CELL_HEIGHT
    interior = [(left + k * CELL_WIDTH, bottom, left + k * CELL_WIDTH, top)
                for k in range(1, COLS)]
    interior += [(left, top - k * CELL_HEIGHT, right, top - k * CELL_HEIGHT)
                 for k in range(1, ROWS)]
    c.setStrokeColor(black)
    c.setLineWidth(BORDER)
    c.lines(interior)
    c.rect(left, bottom, right - left, top - bottom)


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
    c: canvas.Canvas = canvas.Canvas(output, pagesize=(PAGE_WIDTH, PAGE_HEIGHT))

    # Draw title area
    title_y = GRID_Y + GRID_HEIGHT + 10 * mm
    c.setFont(fonts.title, 72)
    c.setFillColor(black)
    c.drawString(MARGIN, title_y, title)

    # Generate cells
    cells = generate_calendar_cells(year, events)

    # Draw grid from top-left
    row = 0
    col = 0

    for cell in cells:
        cell_type, value, date_obj, is_gray, event = cell

        # Calculate position (top-left origin, going right then down)
        x = GRID_X + col * CELL_WIDTH + BORDER
        y = GRID_Y + GRID_HEIGHT - (row + 1) * CELL_HEIGHT - BORDER

        draw_cell(c, x, y, cell_type, value, date_obj, is_gray, event, fonts)

        col += 1
        if col >= COLS:
            col = 0
            row += 1

    draw_grid(c)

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
