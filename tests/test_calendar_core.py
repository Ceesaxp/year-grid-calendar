"""Unit tests for calendar_core: parsing, text fitting, fonts, rendering."""

import io
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth

import calendar_core
from calendar_core import (
    DEFAULT_FONTS,
    FontSet,
    create_calendar_pdf,
    fit_text,
    parse_events_file,
    parse_events_text,
    register_font,
    setup_fonts,
)


# --- parsing -----------------------------------------------------------------


def test_should_parse_events_text_into_month_day_dict():
    text = "01jan  New Year\n# comment\n\n15MAR Ides\n"
    assert parse_events_text(text, 2026) == {(1, 1): "New Year", (3, 15): "Ides"}


def test_should_cap_event_text_at_max_event_length():
    events = parse_events_text("01jan " + "z" * 5000, 2026)
    assert calendar_core.MAX_EVENT_LENGTH == 200
    assert events[(1, 1)] == "z" * 200


def test_should_accept_feb_29_in_any_year():
    assert parse_events_text("29feb  Leap", 2026) == {(2, 29): "Leap"}


def test_should_reject_impossible_dates():
    text = "31apr  Nope\n00jan  Zero\n30feb  Nope\n32dec  Nope\n01xyz  Nope\n"
    assert parse_events_text(text, 2026) == {}


def test_should_accept_last_day_of_each_month():
    text = "31jan a\n30apr b\n31dec c\n"
    assert parse_events_text(text, 2026) == {(1, 31): "a", (4, 30): "b", (12, 31): "c"}


def test_should_skip_comments_and_blank_lines():
    text = "\n   \n# 01jan not an event\n  # indented comment\n02jan  Real\n"
    assert parse_events_text(text, 2026) == {(1, 2): "Real"}


def test_should_parse_events_file_via_text_parser(tmp_path):
    path = tmp_path / "events.txt"
    path.write_text("25dec  Christmas\n", encoding="utf-8")
    assert parse_events_file(str(path), 2026) == {(12, 25): "Christmas"}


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
    assert any("2" in m for m in debug_msgs)
    assert any("3" in m for m in debug_msgs)
    assert any("5" in m for m in debug_msgs)
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "3" in warnings[0].getMessage()


def test_should_not_warn_when_all_lines_parse(caplog):
    caplog.set_level(logging.DEBUG, logger="calendar_core")
    parse_events_text("01jan ok\n", 2026)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_should_not_print_or_log_title_when_rendering(caplog, capsys):
    caplog.set_level(logging.DEBUG)
    create_calendar_pdf(io.BytesIO(), 2026, SECRET, {(1, 1): SECRET})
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
    events = {(1, 1): "x" * 1_000_000, (6, 15): "y" * 1_000_000}
    start = time.perf_counter()
    create_calendar_pdf(io.BytesIO(), 2026, "2026", events)
    assert time.perf_counter() - start < 2.0


# --- rendering ---------------------------------------------------------------


def test_should_write_valid_pdf_to_bytesio_with_default_fonts():
    buf = io.BytesIO()
    create_calendar_pdf(buf, 2026, "2026", {(1, 1): "New Year"})
    assert buf.getvalue().startswith(b"%PDF")


def test_should_write_valid_pdf_with_explicit_fontset():
    fonts = FontSet("Courier", "Courier-Bold", "Courier-Oblique", "Times-Bold")
    buf = io.BytesIO()
    create_calendar_pdf(buf, 2024, "Leap", {(2, 29): "Leap day"}, fonts)
    assert buf.getvalue().startswith(b"%PDF")


def test_should_write_pdf_to_filesystem_path(tmp_path):
    out = tmp_path / "cal.pdf"
    create_calendar_pdf(str(out), 2026, "2026", {})
    assert out.read_bytes().startswith(b"%PDF")


def test_default_fonts_are_standard_helvetica():
    assert DEFAULT_FONTS == FontSet(
        "Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-Bold"
    )


# --- fonts -------------------------------------------------------------------

MAIN_CHECKOUT_FONTS = Path("/Users/andrei/Code/Python/year-grid-calendar/fonts")
REPO_FONTS = Path(__file__).resolve().parent.parent / "fonts"


@pytest.fixture
def ttf_fonts(monkeypatch):
    """Point font lookup at a dir holding the bundled TTFs; skip if absent."""
    needed = ["NotoSans-Regular", "NotoSans-Bold", "NotoSans-Italic",
              "Montserrat-Regular", "Montserrat-Bold", "Montserrat-Italic"]
    for font_dir in (REPO_FONTS, MAIN_CHECKOUT_FONTS):
        if all((font_dir / f"{n}.ttf").exists() for n in needed):
            monkeypatch.setattr(calendar_core, "FONT_PATHS", [font_dir])
            monkeypatch.setattr(calendar_core, "_REGISTERED_FONTS", {})
            return font_dir
    pytest.skip("bundled TTF fonts not available")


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


def test_register_font_uses_name_unique_to_file_and_registers_once(
    ttf_fonts, register_spy
):
    name = register_font("NotoSans-Regular", "Courier")
    assert name == "NotoSans-Regular"
    assert register_font("NotoSans-Regular.ttf", "Courier") == name
    assert register_font("NotoSans-Regular", "Courier") == name
    assert register_spy == ["NotoSans-Regular"]


def test_setup_fonts_returns_independent_fontsets_without_global_state(
    ttf_fonts, register_spy
):
    noto = setup_fonts(font="NotoSans-Regular", bold_font="NotoSans-Bold")
    mont = setup_fonts(
        font="Montserrat-Regular", bold_font="Montserrat-Bold", title_font="NotoSans-Bold"
    )
    again = setup_fonts(font="NotoSans-Regular", bold_font="NotoSans-Bold")

    assert noto == FontSet(
        "NotoSans-Regular", "NotoSans-Bold", "NotoSans-Italic", "NotoSans-Bold"
    )
    assert mont == FontSet(
        "Montserrat-Regular", "Montserrat-Bold", "Montserrat-Italic", "NotoSans-Bold"
    )
    assert again == noto
    # Six distinct TTFs (Noto R/B/I, Montserrat R/B/I), each registered once.
    assert sorted(register_spy) == sorted(set(register_spy))
    assert len(register_spy) == 6


def test_concurrent_renders_with_different_fonts_do_not_interfere(ttf_fonts):
    noto = setup_fonts(font="NotoSans-Regular", bold_font="NotoSans-Bold")
    mont = setup_fonts(font="Montserrat-Regular", bold_font="Montserrat-Bold")

    def render(fonts):
        buf = io.BytesIO()
        create_calendar_pdf(buf, 2026, "T", {(1, 1): "event"}, fonts)
        return buf.getvalue()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(render, [noto, mont] * 4))

    for i, pdf in enumerate(results):
        mine, other = (b"NotoSans", b"Montserrat") if i % 2 == 0 else (b"Montserrat", b"NotoSans")
        assert mine in pdf
        assert other not in pdf


def test_setup_fonts_with_standard_fonts_returns_fontset():
    assert setup_fonts() == DEFAULT_FONTS
    assert setup_fonts("Courier", "Courier-Bold", "Times-Bold") == FontSet(
        "Courier", "Courier-Bold", "Courier-Oblique", "Times-Bold"
    )
