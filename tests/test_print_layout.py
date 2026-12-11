"""Tests for the printed sheet's layout: grid, markers, notes, paper, wrapping."""

import io

import pytest
from reportlab.pdfgen import canvas as rl_canvas

import calendar_core
from calendar_core import RenderOptions, create_calendar_pdf


@pytest.fixture
def drawn(monkeypatch):
    """Record selected Canvas calls made while rendering: name -> list of args."""
    calls: dict[str, list[tuple]] = {}

    def recorder(name):
        real = getattr(rl_canvas.Canvas, name)

        def spy(self, *args, **kwargs):
            calls.setdefault(name, []).append(args)
            return real(self, *args, **kwargs)

        return spy

    for name in ("rect", "line", "lines", "drawString", "drawRightString",
                 "drawCentredString", "circle", "scale", "setLineWidth"):
        monkeypatch.setattr(rl_canvas.Canvas, name, recorder(name))
    return calls


def render(**option_kwargs) -> bytes:
    buf = io.BytesIO()
    events = option_kwargs.pop("events", {})
    create_calendar_pdf(buf, 2027, "T", events, options=RenderOptions(**option_kwargs))
    return buf.getvalue()


# --- grid pass ---------------------------------------------------------------


def test_should_draw_grid_as_one_line_pass_not_per_cell_rects(drawn):
    render()
    assert len(drawn.get("rect", [])) <= 1  # at most the outer frame
    segments = sum(len(a[0]) for a in drawn.get("lines", [])) + len(drawn.get("line", []))
    assert segments >= (calendar_core.COLS - 1) + (calendar_core.ROWS - 1)


def test_grid_hairlines_and_frame_use_the_print_weights():
    assert calendar_core.HAIRLINE == 0.35
    assert calendar_core.MONTH_RULE == 1.2
    assert calendar_core.FRAME == 1.0
    assert calendar_core.HAIRLINE_GREY.hexval() == "0x9a9a9a"


def test_month_rules_sit_only_on_left_edges_of_markers_and_next_year_cell():
    cells = calendar_core.generate_calendar_cells(2027, {})
    rules = calendar_core.month_rule_cells(cells)
    starts = [i for i, cell in enumerate(cells) if cell[0] in ("month", "year")]
    # Column 0 is the outer frame, so markers there need no extra rule.
    expected = [divmod(i, calendar_core.COLS) for i in starts if i % calendar_core.COLS]
    assert rules == expected
    assert (2, 0) not in rules   # March: index 62, row 2 col 0 (frame edge)
    assert (3, 1) in rules       # April: index 94, row 3 col 1
    year_index = next(i for i, cell in enumerate(cells) if cell[0] == "year")
    assert divmod(year_index, 31) in rules
    assert divmod(year_index + 1, 31) in rules  # grey next-year JAN marker


def test_month_rules_are_vertical_segments_one_row_high():
    cells = calendar_core.generate_calendar_cells(2027, {})
    segments = calendar_core.month_rule_segments(cells)
    assert len(segments) == len(calendar_core.month_rule_cells(cells))
    for x1, y1, x2, y2 in segments:
        assert x1 == x2
        assert y2 - y1 == pytest.approx(calendar_core.CELL_HEIGHT)
    april_x = calendar_core.GRID_X + calendar_core.BORDER + calendar_core.CELL_WIDTH
    top = calendar_core.GRID_Y + calendar_core.GRID_HEIGHT - calendar_core.BORDER
    april_row_top = top - 3 * calendar_core.CELL_HEIGHT
    april = pytest.approx((april_x, april_row_top - calendar_core.CELL_HEIGHT,
                           april_x, april_row_top))
    assert any(segment == april for segment in segments)


# --- month markers -----------------------------------------------------------


def test_month_abbreviations_are_three_letter_english_names():
    assert calendar_core.MONTH_ABBR == [
        "JAN", "FEB", "MAR", "APR", "MAY", "JUN",
        "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
    ]


def test_month_marker_cells_carry_the_abbreviation():
    cells = calendar_core.generate_calendar_cells(2027, {})
    markers = [cell[1] for cell in cells if cell[0] == "month"]
    assert markers == calendar_core.MONTH_ABBR + ["JAN"]


def test_month_markers_are_drawn_rotated_and_centred(drawn):
    render()
    centred = [a[2] for a in drawn.get("drawCentredString", [])]
    for abbr in calendar_core.MONTH_ABBR:
        assert abbr in centred
    assert centred.count("JAN") == 2


def test_marker_size_is_uniform_and_fills_about_70_percent_of_cell_height():
    size = calendar_core.month_marker_size("Helvetica-Bold")
    widest = max(calendar_core.pdfmetrics.stringWidth(m, "Helvetica-Bold", size)
                 for m in calendar_core.MONTH_ABBR)
    assert widest <= 0.7 * calendar_core.CELL_HEIGHT + 1e-6
    cap = calendar_core.cap_height("Helvetica-Bold") * size
    assert cap <= 0.7 * calendar_core.CELL_WIDTH
    assert widest >= 0.6 * calendar_core.CELL_HEIGHT or cap >= 0.6 * calendar_core.CELL_WIDTH


# --- day cells ---------------------------------------------------------------


def test_weekend_red_is_deep_print_safe_red():
    assert calendar_core.WEEKEND_RED.hexval() == "0xbf1f26"


def test_weekday_name_follows_day_number_not_right_aligned(drawn):
    render()
    right = {a[2] for a in drawn.get("drawRightString", [])}
    assert not right & {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"}
    strings = drawn["drawString"]
    i = next(k for k, a in enumerate(strings) if a[2] == "Sat")  # 2 Jan 2027
    number_x, number_y, number = strings[i - 1]
    assert number == "02"
    gap = 0.25 * calendar_core.DAY_SIZE
    expected_x = number_x + calendar_core.pdfmetrics.stringWidth(
        number, "Helvetica-Bold", calendar_core.DAY_SIZE) + gap  # weekend: bold
    assert strings[i][0] == pytest.approx(expected_x)
    assert strings[i][1] == number_y  # same baseline


def test_event_days_get_a_full_width_bar_along_the_cell_top(drawn):
    render(events={(3, 5): "a", (6, 7): "b"})
    bars = [a for a in drawn.get("rect", [])
            if a[3] == pytest.approx(calendar_core.EVENT_BAR)]
    assert calendar_core.EVENT_BAR == pytest.approx(0.8 * calendar_core.mm)
    assert len(bars) == 2
    assert all(w == pytest.approx(calendar_core.CELL_WIDTH) for _, _, w, _ in bars)
    # The bar's top edge is the cell's top edge.
    cells = calendar_core.generate_calendar_cells(2027, {(3, 5): "a"})
    index = next(i for i, c in enumerate(cells) if c[0] == "day" and c[2].month == 3
                 and c[2].day == 5 and not c[3])
    x, y = calendar_core._cell_origin(index)
    assert any(b == pytest.approx((x, y + calendar_core.CELL_HEIGHT - calendar_core.EVENT_BAR,
                                   calendar_core.CELL_WIDTH, calendar_core.EVENT_BAR))
               for b in bars)


# --- notes -------------------------------------------------------------------


def day_cell_count() -> int:
    return sum(1 for c in calendar_core.generate_calendar_cells(2027, {}) if c[0] == "day")


def test_notes_default_to_lines():
    assert RenderOptions().notes == "lines"


def test_notes_dots_draw_three_dots_per_free_day(drawn):
    render(notes="dots")
    dots = [a for a in drawn["drawString"] if a[2] == "•"]
    assert len(dots) == 3 * day_cell_count()


def test_notes_none_draw_nothing(drawn):
    render(notes="none")
    assert not [a for a in drawn["drawString"] if a[2] == "•"]
    assert len(drawn.get("lines", [])) == 2  # grid hairlines + month rules only


def test_notes_lines_draw_three_hairlines_per_free_day(drawn):
    render(notes="lines")
    assert not [a for a in drawn["drawString"] if a[2] == "•"]
    note_calls = drawn["lines"][:-2]  # the grid pass draws last
    assert len(note_calls) == day_cell_count()
    assert all(len(segments) == 3 for (segments,) in note_calls)


def test_event_days_keep_their_note_marks_at_the_fixed_rows(drawn):
    render(notes="lines", events={(3, 10): "Dentist"})  # a 1-line event
    note_calls = drawn["lines"][:-2]
    assert len(note_calls) == day_cell_count()
    assert all(len(segments) == 3 for (segments,) in note_calls)


def test_three_line_event_drops_only_rows_it_would_overlap(drawn):
    long_event = "Pick up the kids from school then dinner with grandparents"
    lines = calendar_core.wrap_event(long_event, "Helvetica", calendar_core.EVENT_SIZE,
                                     calendar_core.CELL_WIDTH - 2 * calendar_core.PADDING)
    assert len(lines) == 3
    render(notes="lines", events={(3, 10): long_event})
    counts = sorted(len(segments) for (segments,) in drawn["lines"][:-2])
    assert counts[0] >= 2 and counts[1:] == [3] * (day_cell_count() - 1)


def test_note_rows_fill_only_space_left_by_events():
    top = calendar_core.CELL_HEIGHT
    free = calendar_core.note_rows(cell_y=0, free_top=top - 20)
    assert len(free) == 3
    crowded = calendar_core.note_rows(cell_y=0, free_top=calendar_core.note_rows(0, top)[1])
    assert len(crowded) < 3
    assert all(y < calendar_core.note_rows(0, top)[1] for y in crowded)
    assert calendar_core.note_rows(cell_y=0, free_top=0) == []


def test_render_options_reject_unknown_notes_and_paper():
    with pytest.raises(ValueError):
        RenderOptions(notes="scribbles")
    with pytest.raises(ValueError):
        RenderOptions(paper="A4")


# --- week numbers ------------------------------------------------------------


def test_week_label_is_iso_week_on_mondays_only():
    from datetime import date

    assert calendar_core.week_label(date(2027, 3, 22)) == "W12"   # a Monday
    assert calendar_core.week_label(date(2027, 1, 4)) == "W1"
    assert calendar_core.week_label(date(2026, 12, 28)) == "W53"  # 2026 has 53
    assert calendar_core.week_label(date(2027, 3, 23)) is None    # Tuesday


def test_week_numbers_off_by_default_and_drawn_when_on(drawn):
    render()
    assert not [a for a in drawn.get("drawRightString", []) if a[2].startswith("W")]
    drawn.clear()
    render(week_numbers=True)
    labels = [a[2] for a in drawn.get("drawRightString", []) if a[2].startswith("W")]
    assert "W12" in labels
    mondays = sum(1 for c in calendar_core.generate_calendar_cells(2027, {})
                  if c[0] == "day" and c[2].weekday() == 0)
    assert len(labels) == mondays


# --- paper -------------------------------------------------------------------


@pytest.mark.parametrize("paper,width,height", [
    ("A1", 2383.937, 1683.780),
    ("A2", 1683.780, 1190.551),
    ("A3", 1190.551, 841.890),
])
def test_page_size_matches_paper_in_points(paper, width, height):
    assert calendar_core.PAPER_SIZES[paper] == (pytest.approx(width, abs=1e-3),
                                                pytest.approx(height, abs=1e-3))
    pdf = render(paper=paper)
    m = calendar_core.re.search(rb"/MediaBox \[\s*0 0 ([\d.]+) ([\d.]+)\s*\]", pdf)
    assert (float(m[1]), float(m[2])) == (pytest.approx(width, abs=0.01),
                                          pytest.approx(height, abs=0.01))


def test_paper_scale_factors():
    assert calendar_core.paper_scale("A1") == 1.0
    assert calendar_core.paper_scale("A2") == pytest.approx(2 ** -0.5)
    assert calendar_core.paper_scale("A3") == 0.5


def test_smaller_paper_scales_the_a1_drawing(drawn):
    render(paper="A3")
    assert drawn["scale"] == [(0.5, 0.5)]
    drawn.clear()
    render(paper="A1")
    assert "scale" not in drawn


# --- event wrapping ----------------------------------------------------------

FONT, SIZE = "Helvetica", 8


def width(s: str) -> float:
    return calendar_core.pdfmetrics.stringWidth(s, FONT, SIZE)


def test_wrap_returns_short_event_on_one_line():
    assert calendar_core.wrap_event("Dentist", FONT, SIZE, 60) == ["Dentist"]


def test_wrap_breaks_on_spaces_over_several_lines():
    text = "Pick up the kids from school"
    lines = calendar_core.wrap_event(text, FONT, SIZE, 60)
    assert 1 < len(lines) <= 3
    assert " ".join(lines) == text
    assert all(width(line) <= 60 for line in lines)


def test_wrap_truncates_last_line_with_ellipsis():
    text = "word " * 60
    lines = calendar_core.wrap_event(text, FONT, SIZE, 60)
    assert len(lines) == 3
    assert lines[-1].endswith("…")
    assert all(width(line) <= 60 for line in lines)


def test_wrap_adds_ellipsis_when_cap_cut_the_text_even_if_rest_fits():
    text = "i" * (calendar_core.MAX_EVENT_LENGTH + 5)
    lines = calendar_core.wrap_event(text, FONT, SIZE, 10_000)
    assert lines[-1].endswith("…")
    assert sum(len(line) for line in lines) <= calendar_core.MAX_EVENT_LENGTH + 1


def test_wrap_breaks_a_single_long_word():
    lines = calendar_core.wrap_event("x" * 200, FONT, SIZE, 60)
    assert len(lines) == 3
    assert all(width(line) <= 60 for line in lines)
    assert lines[-1].endswith("…")


@pytest.fixture
def measured(monkeypatch):
    """Count stringWidth calls and the characters they measure."""
    stats = {"calls": 0, "chars": 0}
    real = calendar_core.pdfmetrics.stringWidth

    def spy(text, *args, **kwargs):
        stats["calls"] += 1
        stats["chars"] += len(text)
        return real(text, *args, **kwargs)

    monkeypatch.setattr(calendar_core.pdfmetrics, "stringWidth", spy)
    return stats


@pytest.mark.parametrize("text", [
    "x" * 200,                       # one long word
    "y" * 1_000_000,                 # huge single word
    "ab " * 333_334,                 # huge many-word input
])
def test_wrap_cost_is_bounded_whatever_the_input(measured, text):
    calendar_core.wrap_event(text, FONT, SIZE, 60)
    cap = calendar_core.MAX_EVENT_LENGTH
    assert measured["calls"] <= 2 * cap
    assert measured["chars"] <= 20 * cap


# --- title -------------------------------------------------------------------


def test_title_size_scales_down_to_fit_grid_width():
    long_title = "W" * 80
    size = calendar_core.title_size(long_title, "Helvetica-Bold")
    assert calendar_core.pdfmetrics.stringWidth(long_title, "Helvetica-Bold", size) \
        <= calendar_core.GRID_WIDTH
    assert calendar_core.title_size("2027", "Helvetica-Bold") == pytest.approx(
        calendar_core.TITLE_CAP_HEIGHT / calendar_core.cap_height("Helvetica-Bold"))
