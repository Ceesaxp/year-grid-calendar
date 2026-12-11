"""Unit tests for calendar_core: parsing, text fitting, fonts, rendering."""

import dataclasses
import io
import logging
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from reportlab import rl_config
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth

import calendar_core
from conftest import REPO_FONTS, bundled_fonts_dir, use_font_dir
from calendar_core import (
    DEFAULT_FONTS,
    DayEvent,
    FontSet,
    RenderOptions,
    create_calendar_pdf,
    fit_text,
    parse_events_file,
    parse_events_text,
    register_font,
    setup_style,
    with_font_overrides,
)


# --- parsing -----------------------------------------------------------------


def test_should_parse_events_text_into_month_day_dict():
    text = "01jan  New Year\n# comment\n\n15MAR Ides\n"
    assert parse_events_text(text, 2026) == {(1, 1): [DayEvent("New Year")], (3, 15): [DayEvent("Ides")]}


def test_should_cap_event_text_at_max_event_length():
    events = parse_events_text("01jan " + "z" * 5000, 2026)
    assert calendar_core.MAX_EVENT_LENGTH == 200
    assert events[(1, 1)] == [DayEvent("z" * 200)]


def test_should_accept_feb_29_in_any_year():
    assert parse_events_text("29feb  Leap", 2026) == {(2, 29): [DayEvent("Leap")]}


def test_should_reject_impossible_dates():
    text = "31apr  Nope\n00jan  Zero\n30feb  Nope\n32dec  Nope\n01xyz  Nope\n"
    assert parse_events_text(text, 2026) == {}


def test_should_accept_last_day_of_each_month():
    text = "31jan a\n30apr b\n31dec c\n"
    assert parse_events_text(text, 2026) == {(1, 31): [DayEvent("a")], (4, 30): [DayEvent("b")],
                                              (12, 31): [DayEvent("c")]}


def test_should_skip_comments_and_blank_lines():
    text = "\n   \n# 01jan not an event\n  # indented comment\n02jan  Real\n"
    assert parse_events_text(text, 2026) == {(1, 2): [DayEvent("Real")]}


def test_should_keep_several_events_on_one_day_in_file_order():
    text = "01jan  New Year\n02jan  Other\n01JAN  Brunch\n01jan  Walk\n"
    assert parse_events_text(text, 2026)[(1, 1)] == [
        DayEvent("New Year"), DayEvent("Brunch"), DayEvent("Walk")]


def test_should_keep_at_most_max_events_per_day_dropping_later_ones():
    text = "".join(f"05may  e{i}\n" for i in range(25))
    assert calendar_core.MAX_EVENTS_PER_DAY == 10
    events = parse_events_text(text, 2026)
    assert events[(5, 5)] == [DayEvent(f"e{i}") for i in range(10)]
    assert events.dropped == {(5, 5): 15}


def test_should_count_range_days_dropped_by_the_per_day_cap():
    events = parse_events_text("10jan  s\n" * 10 + "10jan-12jan  R\n", 2026)
    assert events.dropped == {(1, 10): 1}


# --- date ranges -------------------------------------------------------------


def range_positions(events, text):
    """(month, day) -> pos for every day carrying an event with this text."""
    return {md: e.pos for md, day in events.items() for e in day if e.text == text}


def test_should_mark_every_day_of_a_range_start_mid_and_end():
    events = parse_events_text("10jul-24jul  Vacation\n", 2026)
    assert range_positions(events, "Vacation") == {
        (7, 10): "start", **{(7, d): "mid" for d in range(11, 24)}, (7, 24): "end"}
    ids = {e.range_id for day in events.values() for e in day}
    assert len(ids) == 1 and None not in ids


def test_should_accept_short_range_form_within_one_month():
    assert (parse_events_text("10-24jul  Vacation\n", 2026)
            == parse_events_text("10jul-24jul  Vacation\n", 2026))


def test_should_accept_month_first_dates_in_any_case():
    assert (parse_events_text("jan05  a\nFEB14  b\nMar08  c\n", 2026)
            == parse_events_text("05jan  a\n14feb  b\n08mar  c\n", 2026))


def test_should_accept_either_date_form_at_either_end_of_a_range():
    expected = parse_events_text("05jan-10jan  Trip\n", 2026)
    for line in ("jan05-jan10", "05jan-jan10", "jan05-10JAN", "Jan05-JAN10"):
        assert parse_events_text(f"{line}  Trip\n", 2026) == expected, line


def test_should_reject_impossible_month_first_dates():
    text = "apr31  Nope\njan00  Zero\nfeb30  Nope\ndec32  Nope\nxyz01  Nope\njan05-feb30  Bad\n"
    assert parse_events_text(text, 2026) == {}


def test_should_still_skip_numeric_iso_and_other_date_forms_as_unparseable(caplog):
    caplog.set_level(logging.DEBUG, logger="calendar_core")
    lines = ["2027-03-08  ISO", "08.03  Dots", "08/03  Slash", "08-03  Dash",
             "10-jan24  Short month first", "jan05-10  Bare end", "jan5  One digit",
             "5jan  One digit", "jan05jan  Both", "january05  Long"]
    assert parse_events_text("\n".join(lines), 2026) == {}
    debug = [r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG]
    assert debug == [f"Events line {n}: unparseable" for n in range(1, len(lines) + 1)]


def test_should_run_a_range_across_a_month_boundary():
    events = parse_events_text("30jan-02FEB  Trip\n", 2026)
    assert range_positions(events, "Trip") == {
        (1, 30): "start", (1, 31): "mid", (2, 1): "mid", (2, 2): "end"}


def test_should_give_each_range_its_own_id():
    events = parse_events_text("01-03mar  A\n02-04mar  B\n", 2026)
    assert events[(3, 2)][0].range_id != events[(3, 2)][1].range_id


def test_should_treat_a_one_day_range_as_a_single_event():
    assert parse_events_text("05may-05may  Once\n", 2026) == {(5, 5): [DayEvent("Once")]}


def test_should_append_range_days_after_earlier_events_on_those_days():
    events = parse_events_text("11jul  Dentist\n10-12jul  Trip\n", 2026)
    assert [e.text for e in events[(7, 11)]] == ["Dentist", "Trip"]


def test_range_starts_on_its_first_kept_day_when_its_start_day_is_full():
    text = "10jan  s\n" * 10 + "10jan-12jan  R\n"
    events = parse_events_text(text, 2026)
    assert [e.text for e in events[(1, 10)]] == ["s"] * 10
    assert range_positions(events, "R") == {(1, 11): "start", (1, 12): "end"}


def test_should_skip_and_count_reversed_year_wrapping_and_invalid_ranges(caplog):
    caplog.set_level(logging.DEBUG, logger="calendar_core")
    text = "24jul-10jul  Back\n28dec-03jan  Wrap\n10apr-31apr  Bad\n10-24xyz  Bad\n"
    assert parse_events_text(text, 2026) == {}
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings == ["Events: 4 lines skipped"]


def test_should_include_feb_29_in_a_range_only_in_leap_years():
    common = parse_events_text("27feb-02mar  Ski\n", 2026)
    assert (2, 29) not in common
    assert range_positions(common, "Ski") == {
        (2, 27): "start", (2, 28): "mid", (3, 1): "mid", (3, 2): "end"}
    assert range_positions(parse_events_text("27feb-02mar  Ski\n", 2028), "Ski")[(2, 29)] == "mid"


def test_should_start_a_range_from_feb_29_on_march_1_in_common_years():
    events = parse_events_text("29feb-02mar  Ski\n", 2026)
    assert range_positions(events, "Ski") == {(3, 1): "start", (3, 2): "end"}


def test_should_parse_at_most_max_event_lines_and_count_the_rest_as_skipped(caplog):
    caplog.set_level(logging.DEBUG, logger="calendar_core")
    lines = [f"{1 + i % 28:02d}{calendar_core.MONTH_ABBR[i // 28 % 12]}  e{i}"
             for i in range(1005)]
    text = "\n".join(["# comment", ""] + lines[:500] + ["# more", ""] + lines[500:])
    events = parse_events_text(text, 2026)
    assert calendar_core.MAX_EVENT_LINES == 1000
    texts = {e.text for day in events.values() for e in day}
    assert texts == {f"e{i}" for i in range(1000)}
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings == ["Events: 5 lines skipped"]


def test_should_parse_a_megabyte_of_ranges_quickly_within_the_caps():
    line = "01jan-31dec  Whole year\n"
    text = line * (1024 * 1024 // len(line))
    started = time.perf_counter()
    events = parse_events_text(text, 2028)
    elapsed = time.perf_counter() - started
    assert elapsed < 1.0, f"took {elapsed:.2f}s"
    assert len(events) == 366
    assert all(len(day) == calendar_core.MAX_EVENTS_PER_DAY for day in events.values())


def test_should_parse_events_file_via_text_parser(tmp_path):
    path = tmp_path / "events.txt"
    path.write_text("25dec  Christmas\n", encoding="utf-8")
    assert parse_events_file(str(path), 2026) == {(12, 25): [DayEvent("Christmas")]}


def test_should_return_empty_dict_for_missing_or_none_events_path(tmp_path):
    assert parse_events_file(None, 2026) == {}
    assert parse_events_file(str(tmp_path / "nope.txt"), 2026) == {}


# --- logging -----------------------------------------------------------------

SECRET = "SECRET-7f3a9c-do-not-log"


def test_should_never_log_or_print_event_text_from_bad_lines(tmp_path, caplog, capsys):
    path = tmp_path / "events.txt"
    path.write_text(
        f"01jan  good {SECRET}\n"
        f"garbage {SECRET}\n"
        f"31apr  {SECRET}\n"
        f"{SECRET * 1000}\n",
        encoding="utf-8",
    )
    caplog.set_level(logging.DEBUG)
    parse_events_file(str(path), 2026)

    out, err = capsys.readouterr()
    assert SECRET not in out
    assert SECRET not in err
    for record in caplog.records:
        assert SECRET not in record.getMessage()
        assert SECRET not in str(record.args)


def test_should_log_bad_line_numbers_at_debug_and_one_summary_warning(caplog):
    caplog.set_level(logging.DEBUG, logger="calendar_core")
    parse_events_text("01jan ok\nbad line\n31apr nope\n# c\nworse\n", 2026)

    debug_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG]
    assert debug_msgs == [
        "Events line 2: unparseable",
        "Events line 3: invalid date",
        "Events line 5: unparseable",
    ]
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings == ["Events: 3 lines skipped"]


def test_should_not_warn_when_all_lines_parse(caplog):
    caplog.set_level(logging.DEBUG, logger="calendar_core")
    parse_events_text("01jan ok\n", 2026)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_should_not_print_or_log_title_when_rendering(caplog, capsys):
    caplog.set_level(logging.DEBUG)
    create_calendar_pdf(io.BytesIO(), 2026, SECRET, {(1, 1): [DayEvent(SECRET)]})
    out, err = capsys.readouterr()
    assert SECRET not in out + err
    for record in caplog.records:
        assert SECRET not in record.getMessage()


# --- fit_text ----------------------------------------------------------------

ELLIPSIS = "…"


def test_fit_text_returns_input_unchanged_when_it_fits():
    assert fit_text("Hello", "Helvetica", 7, 1000) == "Hello"


def test_fit_text_truncates_with_ellipsis_within_max_width():
    text = "A fairly long event description that cannot fit" * 3
    max_width = 60.0
    result = fit_text(text, "Helvetica-Oblique", 7, max_width)
    assert result.endswith(ELLIPSIS)
    assert stringWidth(result, "Helvetica-Oblique", 7) <= max_width
    assert text.startswith(result[:-1])
    # Maximal: one more character would not fit.
    longer = text[: len(result)] + ELLIPSIS
    assert stringWidth(longer, "Helvetica-Oblique", 7) > max_width


def test_fit_text_handles_empty_string():
    assert fit_text("", "Helvetica", 7, 50) == ""


def test_fit_text_returns_empty_when_even_ellipsis_does_not_fit():
    assert fit_text("Hello", "Helvetica", 7, 0.5) == ""


def test_should_render_million_char_event_quickly():
    events = {(1, 1): [DayEvent("x" * 1_000_000)], (6, 15): [DayEvent("y" * 1_000_000)]}
    start = time.perf_counter()
    create_calendar_pdf(io.BytesIO(), 2026, "2026", events)
    assert time.perf_counter() - start < 5.0  # generous; O(n^2) took hours


def test_fit_text_caps_zero_width_text_at_max_event_length(ttf_fonts):
    regular = setup_style("neutral").regular
    for zero_width in ("​", "́"):
        assert stringWidth(zero_width * 10, regular, 7) == 0
        result = fit_text(zero_width * 1_000_000, regular, 7, 60.0)
        assert len(result) <= calendar_core.MAX_EVENT_LENGTH + 1  # + ellipsis


def test_fit_text_never_returns_more_than_max_event_length_chars():
    result = fit_text("i" * 1000, "Helvetica", 7, 1e9)  # fits by width
    assert len(result) <= calendar_core.MAX_EVENT_LENGTH + 1
    assert result.endswith(ELLIPSIS)


# --- rendering ---------------------------------------------------------------


def test_should_write_valid_pdf_to_bytesio_with_default_fonts():
    buf = io.BytesIO()
    create_calendar_pdf(buf, 2026, "2026", {(1, 1): [DayEvent("New Year")]})
    assert buf.getvalue().startswith(b"%PDF")


def test_should_write_valid_pdf_with_explicit_fontset():
    fonts = FontSet("Courier", "Courier-Bold", "Times-Bold")
    buf = io.BytesIO()
    create_calendar_pdf(buf, 2024, "Leap", {(2, 29): [DayEvent("Leap day")]},
                        options=RenderOptions(fonts=fonts))
    assert buf.getvalue().startswith(b"%PDF")


def test_should_write_pdf_to_filesystem_path(tmp_path):
    out = tmp_path / "cal.pdf"
    create_calendar_pdf(str(out), 2026, "2026", {})
    assert out.read_bytes().startswith(b"%PDF")


def test_default_fonts_are_standard_helvetica():
    assert DEFAULT_FONTS == FontSet("Helvetica", "Helvetica-Bold", "Helvetica-Bold")


# --- fonts -------------------------------------------------------------------

@pytest.fixture
def ttf_fonts(monkeypatch):
    """Point font lookup at a dir holding the bundled TTFs; skip if absent.

    Each test gets a fresh registration cache and a scratch copy of ReportLab's
    font registry.
    """
    return use_font_dir(monkeypatch, bundled_fonts_dir())


@pytest.fixture
def register_spy(monkeypatch):
    calls = []
    real = pdfmetrics.registerFont

    def spy(font):
        calls.append(font.fontName)
        return real(font)

    monkeypatch.setattr(pdfmetrics, "registerFont", spy)
    return calls


def test_register_font_returns_standard_font_as_is(register_spy):
    assert register_font("Times-Bold", "Courier") == "Times-Bold"
    assert register_spy == []


def test_register_font_returns_fallback_when_not_found(register_spy):
    assert register_font("NoSuchFont-zz9", "Courier-Bold") == "Courier-Bold"
    assert register_spy == []


def test_register_font_caches_failure_for_broken_ttf(tmp_path, monkeypatch, caplog):
    (tmp_path / "Broken-Regular.ttf").write_bytes(b"not a font" * 100)
    monkeypatch.setattr(calendar_core, "FONT_PATHS", [tmp_path])
    monkeypatch.setattr(calendar_core, "_REGISTERED_FONTS", {})
    constructed = []
    real_ttfont = calendar_core.TTFont

    def counting_ttfont(*args, **kwargs):
        constructed.append(args)
        return real_ttfont(*args, **kwargs)

    monkeypatch.setattr(calendar_core, "TTFont", counting_ttfont)

    assert register_font("Broken-Regular", "Courier") == "Courier"
    assert register_font("Broken-Regular", "Courier-Bold") == "Courier-Bold"
    assert len(constructed) == 1


def test_find_font_rejects_names_with_path_separators(tmp_path, monkeypatch):
    font_dir = tmp_path / "fonts"
    font_dir.mkdir()
    (tmp_path / "Outside.ttf").write_bytes(b"x")
    monkeypatch.setattr(calendar_core, "FONT_PATHS", [font_dir])

    assert calendar_core.find_font(str(tmp_path / "Outside.ttf")) is None
    assert calendar_core.find_font(str(tmp_path / "Outside")) is None
    assert calendar_core.find_font("../Outside") is None
    assert calendar_core.find_font("..\\Outside") is None


def test_register_font_avoids_names_already_in_pdfmetrics(ttf_fonts):
    taken = pdfmetrics.getFont("Helvetica")  # any font object
    pdfmetrics._fonts["NotoSans-Regular"] = taken  # registered by someone else
    name = register_font("NotoSans-Regular", "Courier")
    assert name != "NotoSans-Regular"
    assert name.startswith("NotoSans-Regular")
    assert pdfmetrics._fonts["NotoSans-Regular"] is taken


def test_register_font_uses_name_unique_to_file_and_registers_once(
    ttf_fonts, register_spy
):
    name = register_font("NotoSans-Regular", "Courier")
    assert name == "NotoSans-Regular"
    assert register_font("NotoSans-Regular.ttf", "Courier") == name
    assert register_font("NotoSans-Regular", "Courier") == name
    assert register_spy == ["NotoSans-Regular"]


def test_setup_style_returns_independent_fontsets_without_global_state(
    ttf_fonts, register_spy
):
    noto = setup_style("neutral")
    pt = with_font_overrides(setup_style("clear"), title="NotoSans-Bold")
    again = setup_style("neutral")

    assert noto == FontSet("NotoSans-Regular", "NotoSans-Bold", "NotoSans-Bold")
    assert pt == FontSet("PT_Sans-Web-Regular", "PT_Sans-Web-Bold", "NotoSans-Bold")
    assert again == noto
    # Four distinct TTFs (Noto R/B, PT Sans R/B), each registered once.
    assert sorted(register_spy) == sorted(set(register_spy))
    assert len(register_spy) == 4


def test_concurrent_renders_with_different_fonts_do_not_interfere(ttf_fonts):
    noto = setup_style("neutral")
    pt = setup_style("clear")

    def render(fonts):
        buf = io.BytesIO()
        create_calendar_pdf(buf, 2026, "T", {(1, 1): [DayEvent("event")]},
                            options=RenderOptions(fonts=fonts))
        return buf.getvalue()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(render, [noto, pt] * 4))

    for i, pdf in enumerate(results):
        mine, other = (b"NotoSans", b"PTSans") if i % 2 == 0 else (b"PTSans", b"NotoSans")
        assert mine in pdf
        assert other not in pdf


# Latin Extended Additional: ~250 accented letters, mostly composite glyphs,
# so font subsetting at save time does lots of seeking on the shared face.
ACCENTED = [chr(c) for c in range(0x1E00, 0x1F00)]


def _accented_events():
    cells = [(m, d) for m in range(1, 13) for d in range(1, 29, 2)]
    return {
        md: [DayEvent("".join(ACCENTED[(i * 12) % len(ACCENTED):][:12]))]
        for i, md in enumerate(cells)
    }


@pytest.fixture
def fast_thread_switching():
    """Force very frequent GIL switches so data races show up reliably."""
    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    yield
    sys.setswitchinterval(old)


def test_concurrent_renders_sharing_a_ttf_are_byte_identical_to_serial(
    ttf_fonts, monkeypatch, fast_thread_switching
):
    # Shared TTFont faces keep a read cursor that c.save() (font subsetting)
    # moves; concurrent saves must not corrupt each other's output.
    monkeypatch.setattr(rl_config, "invariant", 1)  # no timestamps / random IDs
    fonts = setup_style("neutral")
    events = _accented_events()

    def render(_):
        buf = io.BytesIO()
        create_calendar_pdf(buf, 2026, "Tïtlé ÀÉÎ", events,
                            options=RenderOptions(fonts=fonts))
        return buf.getvalue()

    baseline = render(0)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(render, range(16)))

    mismatched = sum(pdf != baseline for pdf in results)
    assert mismatched == 0, f"{mismatched}/16 concurrent renders differ from serial"


def test_font_overrides_with_standard_fonts_return_fontset():
    assert with_font_overrides(DEFAULT_FONTS) == DEFAULT_FONTS
    assert with_font_overrides(DEFAULT_FONTS, "Courier", "Courier-Bold", "Times-Bold") == (
        FontSet("Courier", "Courier-Bold", "Times-Bold")
    )


# --- render options ----------------------------------------------------------


def test_should_render_with_render_options_carrying_fonts():
    fonts = FontSet("Courier", "Courier-Bold", "Times-Bold")
    buf = io.BytesIO()
    create_calendar_pdf(buf, 2026, "T", {}, options=RenderOptions(fonts=fonts))
    pdf = buf.getvalue()
    assert pdf.startswith(b"%PDF")
    assert b"Courier" in pdf and b"Times-Bold" in pdf


def test_render_options_default_to_standard_fonts_on_a1():
    options = RenderOptions()
    assert options.fonts == DEFAULT_FONTS
    assert options.paper == "A1"
    assert options.week_numbers is False


# --- print styles ------------------------------------------------------------

from styles import DEFAULT_STYLE, STYLES, PrintStyle  # noqa: E402

CYRILLIC_EVENT = "День рождения бабушки Ёлки"


def test_style_registry_has_the_five_named_styles():
    assert list(STYLES) == ["clear", "compact", "classic", "modern", "neutral"]
    assert DEFAULT_STYLE == "clear"
    assert STYLES["clear"] == PrintStyle(
        "clear", "Clear", STYLES["clear"].description, "PT_Sans-Web-Regular",
        "PT_Sans-Web-Bold", "PT_Sans-Web-Bold",
    )
    assert STYLES["compact"].title == "Oswald-Bold"
    assert STYLES["classic"].bold == "SourceSerif4-Bold"
    assert not hasattr(STYLES["classic"], "italic")
    assert STYLES["modern"].title == "Unbounded-Black"
    assert STYLES["neutral"].regular == "NotoSans-Regular"
    for key, style in STYLES.items():
        assert style.key == key and style.label and style.description


def test_every_style_face_is_listed_in_sha256sums():
    sums = (REPO_FONTS / "SHA256SUMS").read_text().split()
    listed = {name.removesuffix(".ttf") for name in sums[1::2]}
    faces = {f for s in STYLES.values() for f in (s.regular, s.bold, s.title)}
    assert faces == listed


def test_setup_style_rejects_unknown_key():
    with pytest.raises(ValueError, match="Unknown style"):
        calendar_core.setup_style("comic-sans")


def test_setup_style_falls_back_to_standard_faces_when_fonts_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(calendar_core, "FONT_PATHS", [tmp_path])
    monkeypatch.setattr(calendar_core, "_REGISTERED_FONTS", {})
    assert calendar_core.setup_style("clear") == FontSet(
        "Helvetica", "Helvetica-Bold", "Helvetica-Bold"
    )


@pytest.mark.parametrize("key", list(STYLES))
def test_setup_style_registers_the_style_faces(ttf_fonts, key):
    style = STYLES[key]
    assert calendar_core.setup_style(key) == FontSet(
        style.regular, style.bold, style.title
    )


def test_font_overrides_replace_only_the_supplied_faces(ttf_fonts):
    fonts = calendar_core.setup_style("classic")
    overridden = calendar_core.with_font_overrides(fonts, bold="NotoSans-Bold")
    assert overridden == FontSet(
        "SourceSerif4-Regular", "NotoSans-Bold", "Prata-Regular"
    )
    assert calendar_core.with_font_overrides(fonts) == fonts
    assert calendar_core.with_font_overrides(fonts, title="Times-Bold").title == "Times-Bold"


def _postscript_name(face: str) -> str:
    return pdfmetrics.getFont(face).face.name.decode().split("+")[-1]


def _embedded_base_fonts(pdf: bytes) -> set[str]:
    return {m.split(b"+")[-1].decode() for m in re.findall(rb"/BaseFont /(\S+)", pdf)}


@pytest.mark.parametrize("key", list(STYLES))
def test_each_style_renders_embedding_its_own_fonts_with_cyrillic_glyphs(ttf_fonts, key):
    fonts = calendar_core.setup_style(key)
    for face in (fonts.regular, fonts.bold, fonts.title):
        char_to_glyph = pdfmetrics.getFont(face).face.charToGlyph
        missing = [ch for ch in CYRILLIC_EVENT + "Семья 2027" if ord(ch) not in char_to_glyph]
        assert missing == [], f"{face} lacks {missing}"

    buf = io.BytesIO()
    create_calendar_pdf(buf, 2027, "Семья 2027", {(3, 8): [DayEvent(CYRILLIC_EVENT)]},
                        options=RenderOptions(fonts=fonts))
    embedded = _embedded_base_fonts(buf.getvalue())
    expected = {_postscript_name(f) for f in (fonts.regular, fonts.bold, fonts.title)}
    assert expected <= embedded, (expected, embedded)
    other_styles = {
        _postscript_name(f)
        for k in STYLES if k != key
        for f in vars(calendar_core.setup_style(k)).values()
    } - expected
    assert not (other_styles & embedded)


def test_setup_fonts_is_gone_in_favour_of_styles():
    assert not hasattr(calendar_core, "setup_fonts")
    assert [f.name for f in dataclasses.fields(FontSet)] == ["regular", "bold", "title"]


# --- Cyrillic text fitting -----------------------------------------------------


def test_cyrillic_ellipsis_never_follows_a_space(ttf_fonts):
    regular = setup_style("classic").regular
    text = "Семейное празднование юбилея бабушки и дедушки"
    cut_at_space = 0
    for tenth in range(100, 2000):
        result = fit_text(text, regular, 8, tenth / 10)
        if result.endswith(ELLIPSIS):
            assert not result[:-1].endswith(" "), result
            cut_at_space += text[len(result) - 1] == " "
        for line in calendar_core.wrap_event(text, regular, 8, tenth / 10):
            assert not line.endswith(" " + ELLIPSIS), line
    assert cut_at_space


def test_cyrillic_word_wider_than_a_line_is_hyphenated(ttf_fonts):
    regular = setup_style("classic").regular
    max_width = calendar_core.CELL_WIDTH - 2 * calendar_core.PADDING
    word = "Международный"
    assert stringWidth(word, regular, calendar_core.EVENT_SIZE) > max_width
    lines = calendar_core.wrap_event(word + " женский день", regular,
                                     calendar_core.EVENT_SIZE, max_width)
    assert lines[0].endswith("-")
    assert lines[0][:-1] + lines[1].split(" ")[0] == word
    assert all(stringWidth(line, regular, calendar_core.EVENT_SIZE) <= max_width
               for line in lines)


# --- glyph coverage and font fallback --------------------------------------------


def test_required_chars_are_the_common_european_latin_and_cyrillic_letters():
    required = calendar_core.REQUIRED_CHARS
    assert len(set(required)) == len(required)
    codes = {ord(ch) for ch in required}
    assert set(range(0x20, 0x7F)) <= codes
    assert set(range(0xA0, 0x100)) - {0xAD, 0xB5} <= codes
    assert not {0xAD, 0xB5} & codes  # soft hyphen (invisible), micro sign
    assert set(range(0x400, 0x460)) - {0x400, 0x40D, 0x450, 0x45D} <= codes
    assert not {0x400, 0x40D, 0x450, 0x45D} & codes  # Ѐ Ѝ ѐ ѝ
    # Polish, Czech, Slovak, Hungarian, Romanian, Baltic, Turkish, Croatian, Ukrainian
    for ch in "ąćęłńśźż čďěňřšťůž ĺľŕ őű ăşţ Șș Țț āēģīķļņū ėįų ğıİ đ Œœ Ґґ":
        assert ch.isspace() or ch in required, ch
    # rarer Extended-A letters are left to the per-string fallback
    for ch in "ĊċĠġŴŵŶŷĲĳŉŊŋĸĿŀ":
        assert ch not in required, ch
    assert codes <= {*range(0x20, 0x7F), *range(0xA0, 0x180), *range(0x218, 0x21C),
                     *range(0x400, 0x460), 0x490, 0x491}


def test_every_bundled_font_but_prata_covers_the_required_chars(ttf_fonts):
    from styles import STYLES
    stems = {getattr(s, slot) for s in STYLES.values() for slot in ("regular", "bold", "title")}
    covering = {stem for stem in stems
                if calendar_core.font_covers(register_font(stem, ""), calendar_core.REQUIRED_CHARS)}
    assert covering == stems - {"Prata-Regular"}


def test_standard_fonts_cover_winansi_only():
    assert calendar_core.font_covers("Helvetica", "café é") is True
    assert calendar_core.font_covers("Helvetica", "ć") is False
    assert calendar_core.font_covers("Helvetica-Bold", "Καλημέρα") is False


def test_font_covers_ignores_whitespace():
    assert calendar_core.font_covers("Helvetica", " \t\n　") is True


def test_font_covers_reads_the_ttf_glyph_map(ttf_fonts):
    prata = register_font("Prata-Regular", "")
    pt_sans = register_font("PT_Sans-Web-Regular", "")
    assert calendar_core.font_covers(prata, "ć") is False
    assert calendar_core.font_covers(pt_sans, "ć") is True
    assert calendar_core.font_covers(prata, "Семья 2027") is True


@pytest.fixture
def stub_coverage(monkeypatch):
    """Font coverage backed by a face -> covered characters table."""
    table: dict[str, str] = {}
    monkeypatch.setattr(calendar_core, "_coverage", lambda face: frozenset(table[face]))
    return table


def test_pick_face_returns_the_first_covering_face(stub_coverage):
    stub_coverage.update(A="ab", B="abc", C="abc")
    assert calendar_core.pick_face("ab", "A", "B", "C") == "A"
    assert calendar_core.pick_face("a c", "A", "B", "C") == "B"


def test_pick_face_without_coverage_picks_the_best_partial_match(stub_coverage):
    stub_coverage.update(A="a", B="abc", C="ab")
    assert calendar_core.pick_face("abcd", "A", "B", "C") == "B"


def test_pick_face_ties_go_to_the_preferred_face(stub_coverage):
    stub_coverage.update(A="ab", B="bc", C="")
    assert calendar_core.pick_face("abcd", "A", "B", "C") == "A"


def test_pick_face_without_fallbacks_checks_nothing(monkeypatch):
    def boom(face):
        raise AssertionError("coverage looked up")
    monkeypatch.setattr(calendar_core, "_coverage", boom)
    assert calendar_core.pick_face("ć", "F") == "F"


@pytest.fixture
def get_font_calls(monkeypatch):
    """Count pdfmetrics.getFont calls (one per coverage lookup)."""
    calls = []
    real = pdfmetrics.getFont

    def spy(name):
        calls.append(name)
        return real(name)

    monkeypatch.setattr(pdfmetrics, "getFont", spy)
    return calls


# 200 distinct characters, none of the standard fonts covers them all
_MIXED_SCRIPT = "".join(chr(c) for c in [*range(0x41, 0x5B), *range(0x410, 0x450),
                                         *range(0x4E00, 0x4E00 + 110)])


def test_pick_face_looks_coverage_up_once_per_face_not_per_character(get_font_calls):
    assert len(set(_MIXED_SCRIPT)) == 200
    faces = ("Helvetica", "Helvetica-Bold", "Times-Roman")
    assert calendar_core.pick_face(_MIXED_SCRIPT, *faces) == "Helvetica"
    assert len(get_font_calls) <= len(faces), get_font_calls


def test_pick_user_face_does_not_recheck_a_covering_first_pick(get_font_calls):
    assert calendar_core.pick_user_face("Hello world", "Helvetica", "Helvetica-Bold") == "Helvetica"
    assert get_font_calls == ["Helvetica"]


def test_pick_user_face_without_a_covering_face_stays_bounded_by_faces(
        get_font_calls, tmp_path, monkeypatch):
    monkeypatch.setattr(calendar_core, "FONT_PATHS", [tmp_path])  # no WIDE_FALLBACK file
    monkeypatch.setattr(calendar_core, "_REGISTERED_FONTS", {})
    faces = ("Helvetica", "Helvetica-Bold", "Times-Roman")
    assert calendar_core.pick_user_face(_MIXED_SCRIPT, *faces) == "Helvetica"
    # once per face for the style, once more per face with WIDE_FALLBACK
    assert len(get_font_calls) <= 2 * (len(faces) + 1), get_font_calls


@pytest.fixture
def drawn_faces(monkeypatch):
    """Record (text, font name, font size) for every drawString while rendering."""
    from reportlab.pdfgen import canvas as rl_canvas
    calls: list[tuple[str, str, float]] = []
    real = rl_canvas.Canvas.drawString

    def spy(self, x, y, text, *args, **kwargs):
        calls.append((text, self._fontname, self._fontsize))
        return real(self, x, y, text, *args, **kwargs)

    monkeypatch.setattr(rl_canvas.Canvas, "drawString", spy)
    return calls


def _render_style(key, title, events=None):
    fonts = setup_style(key)
    create_calendar_pdf(io.BytesIO(), 2027, title, events or {},
                        options=RenderOptions(fonts=fonts))
    return fonts


def _face_of(calls, text):
    faces = [face for drawn, face, _size in calls if drawn == text]
    assert faces, f"{text!r} not drawn"
    return faces[0]


def test_classic_title_missing_from_prata_falls_back_to_the_bold_face(ttf_fonts, drawn_faces):
    fonts = _render_style("classic", "Ćevapi 2027")
    face = _face_of(drawn_faces, "Ćevapi 2027")
    assert face != fonts.title
    assert face == fonts.bold
    assert calendar_core.font_covers(face, "Ćevapi 2027")


def test_classic_title_measures_with_the_fallback_face(ttf_fonts, drawn_faces):
    fonts = _render_style("classic", "Ćevapi 2027")
    size = [s for text, _f, s in drawn_faces if text == "Ćevapi 2027"][0]
    assert size == pytest.approx(calendar_core.title_size("Ćevapi 2027", fonts.bold))


def test_classic_title_prata_covers_stays_in_prata(ttf_fonts, drawn_faces):
    fonts = _render_style("classic", "Evening 2027")
    assert _face_of(drawn_faces, "Evening 2027") == fonts.title


def test_classic_event_the_regular_face_covers_stays_regular(ttf_fonts, drawn_faces):
    fonts = _render_style("classic", "T", {(1, 5): [DayEvent("ćčšž")]})
    assert _face_of(drawn_faces, "ćčšž") == fonts.regular


def test_event_in_greek_falls_back_to_noto_sans_when_registered(ttf_fonts, drawn_faces):
    noto = register_font("NotoSans-Regular", "")
    fonts = _render_style("clear", "T", {(1, 6): [DayEvent("Καλημέρα")]})
    assert not calendar_core.font_covers(fonts.regular, "Καλημέρα")
    assert _face_of(drawn_faces, "Καλημέρα") == noto


def test_fallback_event_lines_wrap_to_the_cell_in_the_face_drawn(ttf_fonts, drawn_faces):
    noto = register_font("NotoSans-Regular", "")
    text = "Καλημέρα κόσμε, σήμερα γιορτάζουμε τα γενέθλια της γιαγιάς"
    _render_style("clear", "T", {(1, 6): [DayEvent(text)]})
    max_width = calendar_core.CELL_WIDTH - 2 * calendar_core.PADDING
    lines = [(t, f, s) for t, f, s in drawn_faces if t and t[0] in "Καλκσγτ"]
    assert len(lines) >= calendar_core.EVENT_MAX_LINES  # also next year's 6 Jan
    assert all(face == noto for _t, face, _s in lines)
    assert all(stringWidth(t, face, s) <= max_width for t, face, s in lines)


def test_event_in_greek_registers_noto_sans_on_demand(ttf_fonts, drawn_faces):
    assert calendar_core._REGISTERED_FONTS == {}
    _render_style("clear", "T", {(1, 6): [DayEvent("Καλημέρα")]})
    face = _face_of(drawn_faces, "Καλημέρα")
    assert face.startswith("NotoSans-Regular")
    assert calendar_core.font_covers(face, "Καλημέρα")


def test_event_in_greek_without_a_noto_sans_file_keeps_a_style_face(
        ttf_fonts, drawn_faces, tmp_path, monkeypatch):
    import shutil
    for stem in ("PT_Sans-Web-Regular", "PT_Sans-Web-Bold"):
        shutil.copy(ttf_fonts / f"{stem}.ttf", tmp_path)
    monkeypatch.setattr(calendar_core, "FONT_PATHS", [tmp_path])
    fonts = _render_style("clear", "T", {(1, 6): [DayEvent("Καλημέρα")]})
    assert _face_of(drawn_faces, "Καλημέρα") in (fonts.regular, fonts.bold)


def test_plain_latin_render_neither_registers_nor_embeds_noto_sans(ttf_fonts):
    fonts = setup_style("clear")
    buf = io.BytesIO()
    create_calendar_pdf(buf, 2027, "Family 2027 ćčš", {(1, 5): [DayEvent("Dentist ćčšž")]},
                        options=RenderOptions(fonts=fonts))
    assert not any("NotoSans" in name for name in _embedded_base_fonts(buf.getvalue()))
    assert not any(Path(p).stem.startswith("NotoSans")
                   for p in calendar_core._REGISTERED_FONTS)


def test_more_line_and_fixed_strings_stay_in_the_style_faces(ttf_fonts, drawn_faces):
    register_font("NotoSans-Regular", "")
    events = {(1, 6): [DayEvent("Καλημέρα")] * 4}
    fonts = _render_style("clear", "T", events)
    assert _face_of(drawn_faces, "Καλημέρα") != fonts.regular
    assert _face_of(drawn_faces, "+2 more") == fonts.regular
    assert _face_of(drawn_faces, "Wed") == fonts.regular
