"""Core calendar generation logic for year grid calendar."""

import calendar
import logging
import math
import re
import threading
import weakref
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, BinaryIO, Literal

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
    title: str


DEFAULT_FONTS = FontSet("Helvetica", "Helvetica-Bold", "Helvetica-Bold")


def _char_range(first: int, last: int, *, without: str = "") -> str:
    """The characters first..last (inclusive), less those in without."""
    return "".join(chr(code) for code in range(first, last + 1) if chr(code) not in without)


# Latin Extended-A letters of the Latin alphabets in common use. Rarer ones
# (Maltese Ċ Ġ, Welsh Ŵ Ŷ, Sámi Ŋ, Ĳ, ŉ, ĸ, Ŀ...) are left to the per-string
# fallback (pick_user_face): PT Sans and Source Serif 4 lack some of them.
_LATIN_EXTENDED_A_LETTERS = "".join(dict.fromkeys(
    "ĄąĆćĘęŁłŃńŚśŹźŻż"              # Polish
    "ČčĎďĚěŇňŘřŠšŤťŮůŽž"           # Czech
    "ĹĺĽľŔŕ"                       # Slovak (with the Czech letters)
    "ŐőŰű"                         # Hungarian
    "ĂăŞşŢţ"                       # Romanian (cedilla forms)
    "ĐđĆćČčŠšŽž"                   # Croatian, Slovene
    "ĀāČčĒēĢģĪīĶķĻļŅņŠšŪūŽž"       # Latvian
    "ĄąČčĘęĖėĮįŠšŲųŪūŽž"           # Lithuanian
    "ŠšŽž"                         # Estonian, Finnish loanwords
    "ĞğİıŞş"                       # Turkish
    "ŌōŒœ"                         # French ligatures; Ō for transliteration
))

# Characters a font must have to be offered as a custom font: ordinary text in
# the EU's Latin-script languages (bar Maltese), Turkish and Croatian, and in
# Russian, Ukrainian, Belarusian, Bulgarian, Serbian and Macedonian Cyrillic.
REQUIRED_CHARS = (
    _char_range(0x20, 0x7E)                              # Basic Latin
    + _char_range(0xA0, 0xFF, without="­µ")    # Latin-1 but soft hyphen, µ
    + _LATIN_EXTENDED_A_LETTERS
    + "ȘșȚț"                                             # Romanian (comma-below forms)
    + _char_range(0x400, 0x45F, without="ЀЍѐѝ")          # basic Cyrillic but the graves
    + "Ґґ"                                               # Ukrainian
)

# The standard PDF fonts are drawn in WinAnsi encoding (about cp1252).
_WINANSI = frozenset(bytes(range(256)).decode("cp1252", errors="ignore"))

# Registered font object -> the characters it has glyphs for. Keyed on the
# object, not its name, so a name later bound to another font is not stale.
_COVERAGE: "weakref.WeakKeyDictionary[Any, frozenset[str]]" = weakref.WeakKeyDictionary()
_COVERAGE_LOCK = threading.Lock()


def _coverage(font_name: str) -> frozenset[str]:
    """Characters the registered font has glyphs for (empty if not registered)."""
    try:
        font = pdfmetrics.getFont(font_name)
    except KeyError:
        return frozenset()
    with _COVERAGE_LOCK:
        covered = _COVERAGE.get(font)
        if covered is None:
            char_to_glyph = getattr(font.face, "charToGlyph", None)
            covered = _WINANSI if char_to_glyph is None else frozenset(map(chr, char_to_glyph))
            _COVERAGE[font] = covered
        return covered


def font_covers(font_name: str, chars: str) -> bool:
    """True if the registered font has a glyph for every non-whitespace character
    of chars. TTFs are checked against their glyph map; the standard PDF fonts
    cover WinAnsi (cp1252)."""
    covered = _coverage(font_name)
    return all(ch.isspace() or ch in covered for ch in chars)


def _best_face(text: str, faces: tuple[str, ...]) -> tuple[str, bool]:
    """The first of faces that covers text, and True; if none does, the one
    covering the most distinct characters (earliest winning ties), and False.

    Each face's coverage is looked up once and intersected with the distinct
    characters of text, so the cost is O(len(faces)) lookups plus set work
    bounded by the alphabet of text, not its length (callers cap text at parse
    time).
    """
    chars = {ch for ch in text if not ch.isspace()}
    best, best_count = faces[0], -1
    for face in faces:
        count = len(chars & _coverage(face))
        if count == len(chars):
            return face, True
        if count > best_count:
            best, best_count = face, count
    return best, False


def pick_face(text: str, preferred: str, *fallbacks: str) -> str:
    """The first of preferred, *fallbacks that covers text; if none does, the one
    covering the most distinct characters, preferred winning ties."""
    if not fallbacks:
        return preferred
    return _best_face(text, (preferred, *fallbacks))[0]


# The bundled face with the widest script coverage, tried last for user text.
WIDE_FALLBACK = "NotoSans-Regular"


def _wide_fallback() -> tuple[str, ...]:
    """WIDE_FALLBACK's registered name, registering its file on first need;
    () if the file is not installed or fails to load."""
    for path, name in list(_REGISTERED_FONTS.items()):
        if name and Path(path).stem == WIDE_FALLBACK:
            return (name,)
    if find_font(WIDE_FALLBACK) is None:  # checked first: register_font warns on a miss
        return ()
    name = register_font(WIDE_FALLBACK, "")
    return (name,) if name else ()


def pick_user_face(text: str, preferred: str, *fallbacks: str) -> str:
    """pick_face for user text: when no face of the style covers text, also try
    WIDE_FALLBACK, registered only then, so plain renders never load it."""
    face, covered = _best_face(text, (preferred, *fallbacks))
    if covered:
        return face
    wide = _distinct(preferred, (*fallbacks, *_wide_fallback()))
    return pick_face(text, preferred, *wide)


def _distinct(preferred: str, faces: tuple[str, ...]) -> tuple[str, ...]:
    """faces in order, without duplicates or preferred itself."""
    return tuple(f for f in dict.fromkeys(faces) if f != preferred)


def title_fallbacks(fonts: FontSet) -> tuple[str, ...]:
    """The style's faces tried, in order, for a title fonts.title lacks glyphs for."""
    return _distinct(fonts.title, (fonts.bold, fonts.regular))


def event_fallbacks(fonts: FontSet) -> tuple[str, ...]:
    """The style's faces tried, in order, for event text fonts.regular lacks glyphs for."""
    return _distinct(fonts.regular, (fonts.bold,))


NOTES_MODES = ("lines", "dots", "none")


@dataclass(frozen=True)
class RenderOptions:
    """Everything about how one calendar is drawn, apart from its content.

    fonts: registered faces; paper: "A1", "A2" or "A3"; notes: "lines",
    "dots" or "none"; week_numbers: show ISO week numbers on Mondays;
    credit: a small line under the grid's bottom-right corner, or None.
    """

    fonts: FontSet = DEFAULT_FONTS
    paper: str = "A1"
    notes: str = "lines"
    week_numbers: bool = False
    credit: str | None = None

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
CREDIT_SIZE = 7
CREDIT_GAP = 5 * mm  # grid bottom to the credit's baseline, inside the margin
MAX_CREDIT_LENGTH = 100  # characters of the credit line kept

# Event text
MAX_EVENT_LENGTH = 200  # characters kept per event at parse time
MAX_EVENTS_PER_DAY = 10  # events kept per day; later ones are dropped
MAX_EVENT_LINES = 1000  # event lines parsed; later ones count as skipped
ELLIPSIS = "…"
HYPHEN = "-"  # ends the first part of a word broken across lines

# Month marker names. One table, so other languages can be added later.
MONTH_ABBR = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
              "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


@dataclass(frozen=True)
class DayEvent:
    """One event on one day: its text and where the day sits in a date range.

    pos is "single" for a one-day event, else "start", "mid" or "end" of the
    range numbered range_id (unique within one parse).
    """

    text: str
    range_id: int | None = None
    pos: Literal["single", "start", "mid", "end"] = "single"


# Events by (month, day), each day's list in file order.
EventMap = dict[tuple[int, int], list[DayEvent]]


class Events(EventMap):
    """Parsed events by (month, day), plus how many events each day dropped
    over MAX_EVENTS_PER_DAY (dropped), so the sheet can still count them."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.dropped: dict[tuple[int, int], int] = {}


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


def parse_events_file(filepath: str, year: int) -> Events:
    """Parse events file and return dictionary of events by (month, day).

    Args:
        filepath: Path to events file
        year: Year for the calendar (to parse month names correctly)

    Returns:
        Dictionary mapping (month, day) tuples to that day's events
    """
    if not filepath or not Path(filepath).exists():
        return {}

    with open(filepath, "r", encoding="utf-8") as f:
        return parse_events_text(f.read(), year)


_MONTH_NUMBERS = {abbr.lower(): n for n, abbr in enumerate(MONTH_ABBR, start=1)}
# Every (month, day) of a leap year in order, so 29 Feb has a place in ranges.
_LEAP_YEAR_DAYS = [(d.month, d.day)
                   for d in (date(2000, 1, 1) + timedelta(n) for n in range(366))]
_LEAP_YEAR_INDEX = {md: i for i, md in enumerate(_LEAP_YEAR_DAYS)}
# A date token: DDmmm, mmmDD, or a bare DD (only as the start of DD-DDmmm).
_DATE_TOKEN = r"(?:\d{2}[a-zA-Z]{3}|[a-zA-Z]{3}\d{2}|\d{2})"
# One date or a range of two, whitespace, then the event text.
_EVENT_LINE = re.compile(rf"^({_DATE_TOKEN}(?:-{_DATE_TOKEN})?)\s+(.+)$")
_DAY_FIRST = re.compile(r"(\d{2})([a-zA-Z]{3})")
_MONTH_FIRST = re.compile(r"([a-zA-Z]{3})(\d{2})")


def _month_day(token: str) -> tuple[str, str] | None:
    """(month name, day digits) of a DDmmm or mmmDD date, else None."""
    if match := _DAY_FIRST.fullmatch(token):
        return match[2], match[1]
    if match := _MONTH_FIRST.fullmatch(token):
        return match[1], match[2]
    return None


def _line_dates(dates: str) -> tuple[tuple[str, str], tuple[str, str]] | None:
    """(start, end) of an event line's dates as (month name, day digits), or
    None if they don't follow the format: DDmmm or mmmDD, either form at
    either end of a range, or DD-DDmmm, which takes the end's month.
    """
    first, _, second = dates.partition("-")
    start = _month_day(first)
    if not second:
        return (start, start) if start else None
    end = _month_day(second)
    if start is None and end and _DAY_FIRST.fullmatch(second):
        start = (end[0], first)
    return (start, end) if start and end else None


def _line_days(dates: tuple[tuple[str, str], tuple[str, str]],
               year: int) -> list[tuple[int, int]] | None:
    """The days an event line covers, in order, or None if its dates are invalid.

    A range runs start to end within one year; reversed ranges are invalid.
    29 Feb inside a range is kept only in leap years.
    """
    start, end = ((_MONTH_NUMBERS.get(name.lower()), int(day)) for name, day in dates)
    if not all(m and is_valid_month_day(m, d) for m, d in (start, end)):
        return None
    first, last = _LEAP_YEAR_INDEX[start], _LEAP_YEAR_INDEX[end]
    if first > last:
        return None
    days = _LEAP_YEAR_DAYS[first:last + 1]
    if first < last and not calendar.isleap(year):
        days = [md for md in days if md != (2, 29)]
    return days


def _day_events(text: str, days_count: int, range_id: int) -> list[DayEvent]:
    """One DayEvent per covered day: "single" for one day, else start/mid/end."""
    if days_count == 1:
        return [DayEvent(text)]
    return ([DayEvent(text, range_id, "start")]
            + [DayEvent(text, range_id, "mid")] * (days_count - 2)
            + [DayEvent(text, range_id, "end")])


def parse_events_text(text: str, year: int) -> Events:
    """Parse events text and return dictionary of events by (month, day).

    Lines are "DDmmm  text" for one day, or "DDmmm-DDmmm  text" (short form
    "DD-DDmmm  text" within a month) for every day of a range; a date may
    also be written mmmDD ("jan05"), at either end of a range. Only the first
    MAX_EVENT_LINES lines that are not blank or comments are parsed, and each
    day keeps at most MAX_EVENTS_PER_DAY events, in file order, so the result
    is bounded whatever the input size.

    Args:
        text: Events file contents
        year: Year for the calendar (decides whether ranges include 29 Feb)

    Returns:
        Dictionary mapping (month, day) tuples to that day's events
    """
    events = Events()
    ranges = 0

    # Never log line contents: event text is private (see doc/SECURITY.md).
    skipped = 0
    parsed = 0
    for line_no, line in enumerate(text.split("\n"), start=1):
        line = line.strip()

        # Skip empty lines and comments
        if not line or line.startswith("#"):
            continue
        if parsed == MAX_EVENT_LINES:
            skipped += 1
            continue
        parsed += 1

        match = _EVENT_LINE.match(line)
        dates = _line_dates(match[1]) if match else None
        if dates:
            days = _line_days(dates, year)
            if days:
                if len(days) > 1:
                    ranges += 1
                day_events = _day_events(match[2][:MAX_EVENT_LENGTH], len(days), ranges)
                started = False  # a range whose start day is full starts later
                for md, event in zip(days, day_events):
                    kept = events.setdefault(md, [])
                    if len(kept) < MAX_EVENTS_PER_DAY:
                        if not started and event.pos in ("mid", "end"):
                            event = replace(event, pos="start")
                        kept.append(event)
                        started = True
                    else:
                        events.dropped[md] = events.dropped.get(md, 0) + 1
                continue
            logger.debug("Events line %d: invalid date", line_no)
        else:
            logger.debug("Events line %d: unparseable", line_no)
        skipped += 1

    if skipped:
        logger.warning("Events: %d lines skipped", skipped)
    return events


def generate_calendar_cells(year: int, events: EventMap) -> list[Any]:
    """Generate all cells for the specified year calendar + partial next year.

    Args:
        year: The year to generate calendar for
        events: Dictionary of events by (month, day)

    Returns:
        List of cell tuples (type, value, date_obj, is_gray, events); events
        is the day's list of DayEvent (empty if none), None for non-day cells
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

        day_events = events.get((current_date.month, current_date.day), [])
        cells.append(("day", current_date.day, current_date, False, day_events))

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
        cells.append(("day", day, d, True, events.get((1, day), [])))

    return cells


def fit_text(text: str, font: str, size: float, max_width: float) -> str:
    """Return text, or its longest prefix plus an ellipsis, fitting max_width.

    Text longer than MAX_EVENT_LENGTH characters is always truncated, even if
    it would fit by width (zero-width glyphs measure 0), so the result has at
    most MAX_EVENT_LENGTH + 1 characters and the cost is
    O(MAX_EVENT_LENGTH * log MAX_EVENT_LENGTH) whatever len(text) is.
    Trailing spaces of the prefix are dropped, so "…" never follows a space.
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
    return capped[:lo].rstrip() + ELLIPSIS


def wrap_event(
    text: str, font: str, size: float, max_width: float, max_lines: int = EVENT_MAX_LINES
) -> list[str]:
    """Greedily wrap text on spaces into at most max_lines lines fitting max_width.

    Only the first MAX_EVENT_LENGTH characters are considered. If text does
    not fit (or was cut by that cap), the last line ends with an ellipsis via
    fit_text. Each word is measured once and line widths are summed, and a
    word wider than a line is split by binary search (see _break_word), so
    the cost is O(MAX_EVENT_LENGTH * log MAX_EVENT_LENGTH) whatever
    len(text) is.
    """

    def width(s: str) -> float:
        return pdfmetrics.stringWidth(s, font, size)

    capped = text[:MAX_EVENT_LENGTH]
    words = capped.split()
    space = width(" ")
    lines: list[str] = []
    line, line_width = "", 0.0
    broken = None  # the head of the word the last line breaks, if it does
    i = 0
    while i < len(words) and len(lines) < max_lines:
        word = words[i]
        word_width = width(word)
        if not line and word_width > max_width:  # split an over-long word
            broken, drawn = _break_word(word, width, max_width)
            lines.append(drawn)
            words[i] = word[len(broken):]
        elif not line:
            line, line_width = word, word_width
            i += 1
        elif line_width + space + word_width <= max_width:
            line, line_width = f"{line} {word}", line_width + space + word_width
            i += 1
        else:
            lines.append(line)
            line, broken = "", None
    if line:  # words ran out with lines to spare
        lines.append(line)
        broken = None

    rest = " ".join(words[i:])
    if lines and rest:  # the next word does not fit, so fit_text truncates
        if broken is not None:  # continue the broken word, without added hyphen or space
            joined = broken + rest
        else:
            joined = f"{lines[-1]} {rest}"
        lines[-1] = fit_text(joined, font, size, max_width)
    elif lines and len(capped) < len(text):  # cut by the cap: force an ellipsis
        last = lines[-1] + ELLIPSIS
        if width(last) > max_width:
            last = fit_text(last, font, size, max_width)
        lines[-1] = last
    return lines


BREAK_AFTER = "-/"  # a word wider than a line breaks after these first
MIN_FRAGMENT = 2  # characters of a broken word left on either side


def _break_word(word: str, width, max_width: float) -> tuple[str, str]:
    """Split a word wider than a line: (head, the head as drawn).

    Breaks after the last hyphen or slash that fits, adding nothing;
    otherwise after the longest prefix that fits with a hyphen drawn after
    it, except a digit-only prefix, drawn without one. Each side keeps at
    least MIN_FRAGMENT characters; on a line too narrow for that, the head is
    the longest prefix fitting with a hyphen, at least one character.
    """
    fits = _longest_prefix(word, len(word), lambda p: width(p) <= max_width)
    last = min(fits, len(word) - MIN_FRAGMENT)
    for end in range(last, MIN_FRAGMENT - 1, -1):
        if word[end - 1] in BREAK_AFTER:
            return word[:end], word[:end]
    hyphened = _longest_prefix(word, fits, lambda p: width(p + HYPHEN) <= max_width)
    end = min(hyphened, len(word) - MIN_FRAGMENT)
    if end < MIN_FRAGMENT:
        end = hyphened
    head = word[:end]
    return head, head if head.isdecimal() else head + HYPHEN


def _longest_prefix(word: str, hi: int, fits) -> int:
    """Length of the longest prefix of word, from 1 to hi, that fits (1 if none)."""
    lo = 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if fits(word[:mid]):
            lo = mid
        else:
            hi = mid - 1
    return lo


def event_labels(day_events: list[DayEvent], first_in_row: bool) -> list[tuple[str, bool]]:
    """The (text, muted) labels a day shows, in file order.

    One-day events and range starts show their text. A range's later days show
    nothing, except on the first day of a grid row, where the band starts
    again and its text repeats muted.
    """
    labels = []
    for event in day_events:
        if event.pos in ("single", "start"):
            labels.append((event.text, False))
        elif first_in_row:
            labels.append((event.text, True))
    return labels


def event_lines(
    labels: list[tuple[str, bool]], font: str, size: float, max_width: float,
    max_lines: int = EVENT_MAX_LINES, hidden: int = 0,
) -> list[tuple[str, bool]]:
    """Lay out a day's event labels, (text, muted) in file order, as
    (line, muted) pairs within max_lines.

    Each label starts on a new line and wraps (wrap_event) into the lines
    left. If some labels would get no line at all, or hidden (events dropped
    before layout) is not 0, the last line becomes a muted "+N more", N
    counting the labels not shown plus hidden.
    """
    return [(line, muted) for line, muted, _face in
            event_runs(labels, font, size, max_width, max_lines, hidden)]


def event_runs(
    labels: list[tuple[str, bool]], font: str, size: float, max_width: float,
    max_lines: int = EVENT_MAX_LINES, hidden: int = 0,
    fallbacks: tuple[str, ...] | None = None,
) -> list[tuple[str, bool, str]]:
    """event_lines, with the face each line is measured and drawn in:
    (line, muted, face).

    With fallbacks (a tuple, possibly empty), each label is set in
    pick_user_face(label, font, *fallbacks); with None, every label stays in
    font. "+N more" always stays in font.
    """
    if fallbacks is None:
        faces = [font] * len(labels)
    else:
        faces = [pick_user_face(text[:MAX_EVENT_LENGTH], font, *fallbacks)
                 for text, _ in labels]
    lines, shown = _fill_lines(labels, faces, size, max_width, max_lines)
    if shown == len(labels) and not hidden:
        return lines
    lines, shown = _fill_lines(labels, faces, size, max_width, max_lines - 1)
    return lines + [(f"+{len(labels) - shown + hidden} more", True, font)]


def _fill_lines(labels, faces, size, max_width, max_lines):
    """Greedy layout of labels, each in its face, into max_lines; returns
    (lines, labels shown)."""
    lines: list[tuple[str, bool, str]] = []
    shown = 0
    for (text, muted), font in zip(labels, faces):
        left = max_lines - len(lines)
        if left <= 0:
            break
        wrapped = wrap_event(text, font, size, max_width, left)
        lines += [(line, muted, font) for line in wrapped]
        shown += bool(wrapped)
    return lines, shown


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
    """Title size giving a TITLE_CAP_HEIGHT cap height, shrunk to fit between
    the grid's outer lines (the title starts at the left one)."""
    size = TITLE_CAP_HEIGHT / cap_height(font)
    inside = COLS * CELL_WIDTH
    text_width = pdfmetrics.stringWidth(title, font, size)
    if text_width > inside:
        size *= inside / text_width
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


def first_day_indices(cells: list[Any]) -> set[int]:
    """Index of the first day cell in each grid row (month markers come first
    in some rows, e.g. MAR always sits in column 0)."""
    firsts: dict[int, int] = {}
    for index, cell in enumerate(cells):
        if cell[0] == "day":
            firsts.setdefault(index // COLS, index)
    return set(firsts.values())


def month_rule_cells(cells: list[Any]) -> list[tuple[int, int]]:
    """(row, col) of each month marker and of the next-year cell."""
    return [divmod(i, COLS) for i, cell in enumerate(cells) if cell[0] in ("month", "year")]


def month_rule_segments(cells: list[Any]) -> list[tuple[float, float, float, float]]:
    """Strong vertical rules along the left edge of each month start."""
    segments = []
    for row, col in month_rule_cells(cells):
        x, y = _cell_origin(row * COLS + col)
        segments.append((x, y, x, y + CELL_HEIGHT))
    return segments


def draw_grid(c: canvas.Canvas, cells: list[Any]) -> None:
    """Draw every cell border once: hairlines, the frame, then the month rules,
    which cover the frame where a month starts in column 0."""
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
    c.setLineWidth(FRAME)
    c.setLineJoin(0)
    c.rect(left, bottom, right - left, top - bottom)
    c.setLineWidth(MONTH_RULE)
    c.lines(month_rule_segments(cells))
    c.restoreState()


def draw_credit(c: canvas.Canvas, credit: str, fonts: FontSet) -> None:
    """The credit line in the bottom margin, right-aligned to the grid's right edge."""
    c.setFillColor(GRAY_50)
    c.setFont(fonts.regular, CREDIT_SIZE)
    c.drawRightString(GRID_X + BORDER + COLS * CELL_WIDTH, GRID_Y - CREDIT_GAP,
                      credit[:MAX_CREDIT_LENGTH])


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


def _draw_day(c, x, y, value, date_obj, is_gray, day_events: list[DayEvent],
              options: RenderOptions, first_in_row: bool = False,
              hidden: int = 0) -> None:
    fonts = options.fonts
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
    if day_events:
        c.setFillColor(WEEKEND_RED if not is_gray else DIMMED_RED)
        c.rect(x, y + CELL_HEIGHT - EVENT_BAR, CELL_WIDTH, EVENT_BAR, stroke=0, fill=1)
        labels = event_labels(day_events, first_in_row)
        lines = event_runs(labels, fonts.regular, EVENT_SIZE, CELL_WIDTH - 2 * PADDING,
                           hidden=hidden, fallbacks=event_fallbacks(fonts))
        text_color = GRAY_50 if is_gray else TEXT
        muted_color = LIGHT_GREY if is_gray else GRAPHITE
        line_y = baseline - DAY_SIZE * 0.35 - EVENT_LEADING
        current_face = None
        for line, muted, face in lines:
            c.setFillColor(muted_color if muted else text_color)
            if face != current_face:
                c.setFont(face, EVENT_SIZE)
                current_face = face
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
    day_events: list[DayEvent] | None,
    options: RenderOptions = RenderOptions(),
    first_in_row: bool = False,
    hidden: int = 0,
):
    """Draw a single cell's contents (borders come from draw_grid).

    first_in_row: the cell is the first day cell of its grid row.
    hidden: events of the day dropped at parse time, counted in "+N more".
    """
    if cell_type == "month":
        _draw_month(c, x, y, value, is_gray, options.fonts)
    elif cell_type == "year":
        _draw_year(c, x, y, value, options.fonts)
    elif cell_type == "day":
        _draw_day(c, x, y, value, date_obj, is_gray, day_events or [], options,
                  first_in_row, hidden)
    # "empty" (29 Feb in common years) has no content


def create_calendar_pdf(
    output: str | BinaryIO,
    year: int,
    title: str,
    events: EventMap,
    options: RenderOptions = RenderOptions(),
) -> None:
    """Create the calendar PDF.

    Args:
        output: Output PDF path, or a writable binary file-like object
        year: Year to generate calendar for
        title: Title text to display
        events: Each day's events by (month, day)
        options: Fonts, paper and layout options (default: Helvetica on A1)
    """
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
    title_face = pick_user_face(title, fonts.title, *title_fallbacks(fonts))
    size = title_size(title, title_face)
    c.setFont(title_face, size)
    c.setFillColor(TEXT)
    c.drawString(GRID_X + BORDER, GRID_Y + GRID_HEIGHT + TITLE_GAP, title)

    cells = generate_calendar_cells(year, events)
    row_starts = first_day_indices(cells)
    dropped = events.dropped if isinstance(events, Events) else {}
    for index, cell in enumerate(cells):
        cell_type, value, date_obj, is_gray, day_events = cell
        x, y = _cell_origin(index)
        hidden = dropped.get((date_obj.month, date_obj.day), 0) if date_obj else 0
        draw_cell(c, x, y, cell_type, value, date_obj, is_gray, day_events, options,
                  first_in_row=index in row_starts, hidden=hidden)

    draw_grid(c, cells)
    if options.credit:
        draw_credit(c, options.credit, fonts)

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

