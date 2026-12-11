"""Tests for the printed sheet's layout: grid, markers, notes, paper, wrapping."""

import base64
import io
import re
import zlib

import pytest
from reportlab.pdfgen import canvas as rl_canvas

import calendar_core
from calendar_core import DayEvent, RenderOptions, create_calendar_pdf


@pytest.fixture
def drawn(monkeypatch):
    """Record selected Canvas calls made while rendering: name -> list of args.

    Also keeps "_order" (call names in sequence) and "_fill" (text, fill colour)
    for every drawString.
    """
    calls: dict[str, list] = {}

    def recorder(name):
        real = getattr(rl_canvas.Canvas, name)

        def spy(self, *args, **kwargs):
            calls.setdefault(name, []).append(args)
            calls.setdefault("_order", []).append(name)
            if name == "drawString":
                calls.setdefault("_fill", []).append((args[2], self._fillColorObj))
            return real(self, *args, **kwargs)

        return spy

    for name in ("rect", "line", "lines", "drawString", "drawRightString",
                 "drawCentredString", "circle", "scale", "translate", "setLineWidth"):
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
    assert rules == [divmod(i, calendar_core.COLS) for i in starts]
    assert (0, 0) in rules       # first JAN, column 0: drawn over the frame
    assert (2, 0) in rules       # March: index 62, row 2 col 0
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


def test_month_rules_are_drawn_after_the_frame_so_they_cover_it(drawn):
    render()
    order = drawn["_order"]
    last_frame = max(i for i, name in enumerate(order) if name == "rect")
    last_lines = max(i for i, name in enumerate(order) if name == "lines")
    assert last_frame < last_lines
    rules = drawn["lines"][-1][0]
    left = calendar_core.GRID_X + calendar_core.BORDER
    assert sum(1 for x1, *_ in rules if x1 == pytest.approx(left)) >= 2  # JAN, MAR
    widths = [a[0] for a in drawn["setLineWidth"]]
    assert widths[-1] == calendar_core.MONTH_RULE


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


def test_weekend_weekday_name_is_graphite_not_red(drawn):
    render()
    fills = drawn["_fill"]
    i = next(k for k, (text, _) in enumerate(fills) if text == "Sat")  # 2 Jan 2027
    number, number_color = fills[i - 1]
    assert number == "02" and number_color == calendar_core.WEEKEND_RED
    for text, color in fills:
        if text in ("Sat", "Sun"):
            assert color != calendar_core.WEEKEND_RED
            assert color in (calendar_core.GRAPHITE, calendar_core.LIGHT_GREY)
    assert fills[i][1] == calendar_core.GRAPHITE


def test_event_days_get_a_full_width_bar_along_the_cell_top(drawn):
    render(events={(3, 5): [DayEvent("a")], (6, 7): [DayEvent("b")]})
    bars = [a for a in drawn.get("rect", [])
            if a[3] == pytest.approx(calendar_core.EVENT_BAR)]
    assert calendar_core.EVENT_BAR == pytest.approx(0.8 * calendar_core.mm)
    assert len(bars) == 2
    assert all(w == pytest.approx(calendar_core.CELL_WIDTH) for _, _, w, _ in bars)
    # The bar's top edge is the cell's top edge.
    cells = calendar_core.generate_calendar_cells(2027, {(3, 5): [DayEvent("a")]})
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
    render(notes="lines", events={(3, 10): [DayEvent("Dentist")]})  # a 1-line event
    note_calls = drawn["lines"][:-2]
    assert len(note_calls) == day_cell_count()
    assert all(len(segments) == 3 for (segments,) in note_calls)


LONG_EVENT = "Pick up the kids from school then dinner with grandparents"


def test_three_line_event_keeps_all_three_note_rows_at_a1(drawn):
    lines = calendar_core.wrap_event(LONG_EVENT, "Helvetica", calendar_core.EVENT_SIZE,
                                     calendar_core.CELL_WIDTH - 2 * calendar_core.PADDING)
    assert len(lines) == 3
    render(notes="lines", events={(3, 10): [DayEvent(LONG_EVENT)]})
    counts = [len(segments) for (segments,) in drawn["lines"][:-2]]
    assert counts == [3] * day_cell_count()


def draw_one_day(event):
    from datetime import date

    c = rl_canvas.Canvas(io.BytesIO())
    calendar_core._draw_day(c, 0, 0, 10, date(2027, 3, 10), False,
                            [DayEvent(event)] if event else [],
                            RenderOptions(notes="lines"))


def test_three_line_event_drops_overlapped_rows_in_a_shorter_cell(drawn, monkeypatch):
    monkeypatch.setattr(calendar_core, "CELL_HEIGHT", 30 * calendar_core.mm)
    draw_one_day(None)
    draw_one_day(LONG_EVENT)
    free_day, event_day = (len(segments) for (segments,) in drawn["lines"])
    assert free_day == 3
    assert 0 < event_day < 3
    # The rows kept are the lowest, at the same heights as on the free day.
    assert drawn["lines"][1][0] == drawn["lines"][0][0][:event_day]
    texts = [a for a in drawn["drawString"] if a[2] in calendar_core.wrap_event(
        LONG_EVENT, "Helvetica", calendar_core.EVENT_SIZE,
        calendar_core.CELL_WIDTH - 2 * calendar_core.PADDING)]
    lowest_text = min(y for _, y, _ in texts)
    assert max(y for _, y, _, _ in drawn["lines"][1][0]) < lowest_text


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


@pytest.mark.parametrize("paper", ["A2", "A3"])
def test_smaller_paper_centres_the_scaled_drawing(drawn, paper):
    render(paper=paper)
    width, height = calendar_core.PAPER_SIZES[paper]
    f = calendar_core.paper_scale(paper)
    expected = ((width - calendar_core.PAGE_WIDTH * f) / 2,
                (height - calendar_core.PAGE_HEIGHT * f) / 2)
    first_transform = next(n for n in drawn["_order"] if n in ("translate", "scale"))
    assert first_transform == "translate"
    assert drawn["translate"][0] == pytest.approx(expected)
    assert drawn["scale"] == [(f, f)]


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


def test_wrap_breaks_a_single_long_word_with_hyphens():
    lines = calendar_core.wrap_event("x" * 200, FONT, SIZE, 60)
    assert len(lines) == 3
    assert all(width(line) <= 60 for line in lines)
    assert lines[0].endswith("-") and lines[1].endswith("-")
    assert lines[-1].endswith("…")


def test_wrap_hyphenates_a_word_that_fits_on_two_lines():
    word = "x" * 20
    lines = calendar_core.wrap_event(word, FONT, SIZE, width("x" * 12))
    assert len(lines) == 2
    assert lines[0].endswith("-")
    assert lines[0][:-1] + lines[1] == word
    assert all(width(line) <= width("x" * 12) for line in lines)


def test_ellipsis_is_never_preceded_by_a_space():
    text = "aa bb cc dd ee ff gg hh ii jj kk ll mm nn oo pp"
    cut_at_space = 0
    for tenth in range(50, 1500):
        result = calendar_core.fit_text(text, FONT, SIZE, tenth / 10)
        if result.endswith("…"):
            assert not result[:-1].endswith(" "), result
            cut_at_space += text[len(result) - 1] == " "
    assert cut_at_space  # the stripped-space path was exercised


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


# --- several events in one day -----------------------------------------------

CELL_TEXT_WIDTH = calendar_core.CELL_WIDTH - 2 * calendar_core.PADDING


def lay_out(*labels):
    """event_lines for (text, muted) labels in a day cell at A1, Helvetica 8."""
    return calendar_core.event_lines(list(labels), FONT, SIZE, CELL_TEXT_WIDTH)


def test_each_event_starts_on_a_new_line():
    assert lay_out(("Dentist", False), ("Gym", False)) == [
        ("Dentist", False), ("Gym", False)]


def test_three_one_line_events_fill_the_budget_without_a_more_line():
    assert [t for t, _ in lay_out(("a", False), ("b", False), ("c", False))] == ["a", "b", "c"]


def test_events_that_do_not_fit_become_a_muted_more_line():
    labels = [(f"Event {i}", False) for i in range(5)]
    assert lay_out(*labels) == [("Event 0", False), ("Event 1", False), ("+3 more", True)]


def test_a_long_first_event_is_cut_to_leave_room_for_the_more_line():
    lines = lay_out((LONG_EVENT, False), ("Gym", False))
    assert len(lines) == 3
    assert lines[1][0].endswith("…")
    assert lines[2] == ("+1 more", True)


def test_a_later_event_wraps_in_what_is_left_of_the_budget():
    lines = lay_out(("Dentist", False), (LONG_EVENT, False))
    assert lines[0] == ("Dentist", False)
    assert len(lines) == 3
    assert lines[2][0].endswith("…")
    assert not any(t.startswith("+") for t, _ in lines)


def test_more_line_counts_events_hidden_before_layout():
    labels = [(f"Event {i}", False) for i in range(10)]
    lines = calendar_core.event_lines(labels, FONT, SIZE, CELL_TEXT_WIDTH, hidden=5)
    assert lines == [("Event 0", False), ("Event 1", False), ("+13 more", True)]


def test_more_line_appears_for_hidden_events_even_if_the_rest_fit():
    lines = calendar_core.event_lines([("a", False)], FONT, SIZE, CELL_TEXT_WIDTH, hidden=2)
    assert lines == [("a", False), ("+2 more", True)]


def test_day_over_the_per_day_cap_counts_dropped_events_in_more_line(drawn):
    text = "".join(f"10mar  Event {i}\n" for i in range(15))
    render(events=calendar_core.parse_events_text(text, 2027))
    assert [a[2] for a in drawn["drawString"] if a[2].startswith("+")] == ["+13 more"]


def test_each_line_keeps_its_event_muted_flag():
    assert lay_out(("a", True), ("b", False)) == [("a", True), ("b", False)]


def test_day_with_two_events_draws_both(drawn):
    render(events={(3, 10): [DayEvent("Dentist"), DayEvent("Gym")]})
    texts = [a[2] for a in drawn["drawString"]]
    assert "Dentist" in texts and "Gym" in texts


def test_more_line_is_graphite_on_this_year_and_light_grey_on_next_year(drawn):
    five = [DayEvent(f"Event {i}") for i in range(5)]
    render(events={(1, 10): five})  # 10 Jan 2027 and grey 10 Jan 2028
    colours = [colour for text, colour in drawn["_fill"] if text == "+3 more"]
    assert colours == [calendar_core.GRAPHITE, calendar_core.LIGHT_GREY]


def test_only_one_bar_per_day_whatever_its_event_count(drawn):
    render(events={(3, 10): [DayEvent(f"Event {i}") for i in range(5)]})
    bars = [a for a in drawn.get("rect", []) if a[3] == pytest.approx(calendar_core.EVENT_BAR)]
    assert len(bars) == 1


# --- date ranges -------------------------------------------------------------


def test_first_day_indices_are_the_first_day_cell_of_each_row():
    cells = calendar_core.generate_calendar_cells(2027, {})
    firsts = calendar_core.first_day_indices(cells)
    assert len(firsts) == calendar_core.ROWS
    assert 31 in firsts and cells[31][2].day == 31  # 31 Jan in column 0
    assert 63 in firsts and cells[62][1] == "MAR"   # 1 Mar, behind MAR in column 0
    assert all(cells[i][0] == "day" and i % calendar_core.COLS <= 1 for i in firsts)


def test_range_label_shows_on_its_start_day_and_repeats_muted_at_a_row_start():
    trip = calendar_core.DayEvent("Trip", 1, "start")
    gym = DayEvent("Gym")
    assert calendar_core.event_labels([gym, trip], first_in_row=False) == [
        ("Gym", False), ("Trip", False)]
    for pos in ("mid", "end"):
        cont = calendar_core.DayEvent("Trip", 1, pos)
        assert calendar_core.event_labels([cont, gym], first_in_row=False) == [("Gym", False)]
        assert calendar_core.event_labels([cont, gym], first_in_row=True) == [
            ("Trip", True), ("Gym", False)]


def range_events(text, year=2027):
    return calendar_core.parse_events_text(text, year)


def drawn_texts(drawn, text):
    """(x, y, fill) of every drawString of text."""
    xys = [(a[0], a[1]) for a in drawn["drawString"] if a[2] == text]
    fills = [f for t, f in drawn["_fill"] if t == text]
    return [(x, y, f) for (x, y), f in zip(xys, fills)]


def day_origin(month, day, year=2027):
    cells = calendar_core.generate_calendar_cells(year, {})
    index = next(i for i, c in enumerate(cells) if c[0] == "day" and not c[3]
                 and (c[2].month, c[2].day) == (month, day))
    return calendar_core._cell_origin(index)


def test_range_in_one_row_draws_one_label_and_an_unbroken_bar(drawn):
    render(events=range_events("10-24jul  Vacation\n"))
    labels = drawn_texts(drawn, "Vacation")
    assert len(labels) == 1
    x, _ = day_origin(7, 10)
    assert labels[0][0] == pytest.approx(x + calendar_core.PADDING)
    assert labels[0][2] == calendar_core.TEXT
    bars = sorted(a for a in drawn["rect"] if a[3] == pytest.approx(calendar_core.EVENT_BAR))
    assert len(bars) == 15
    for left, right in zip(bars, bars[1:]):
        assert right[0] == pytest.approx(left[0] + left[2])  # flush, no gap
        assert right[1] == pytest.approx(left[1])


def test_range_wrapping_to_a_new_row_repeats_its_label_in_graphite(drawn):
    render(events=range_events("28jan-03feb  Ski trip\n"))
    labels = drawn_texts(drawn, "Ski trip")
    starts = [day_origin(1, 28), day_origin(1, 31)]  # 31 Jan is in column 0
    assert [(x, f) for x, _, f in labels] == [
        (pytest.approx(starts[0][0] + calendar_core.PADDING), calendar_core.TEXT),
        (pytest.approx(starts[1][0] + calendar_core.PADDING), calendar_core.GRAPHITE)]


def test_range_continuing_behind_the_mar_marker_repeats_its_label(drawn):
    render(events=range_events("26feb-03mar  Ski trip\n"))
    labels = drawn_texts(drawn, "Ski trip")
    x, _ = day_origin(3, 1)
    assert len(labels) == 2
    assert labels[1][0] == pytest.approx(x + calendar_core.PADDING)
    assert labels[1][2] == calendar_core.GRAPHITE


def test_middle_range_days_keep_all_note_rows_and_show_no_more_line(drawn):
    busy_mid_day = "15jul  Dentist\n15jul  Gym\n15jul  Swim\n"
    render(notes="lines", events=range_events("10-24jul  Vacation\n" + busy_mid_day))
    assert not [a for a in drawn["drawString"] if a[2].startswith("+")]
    counts = [len(segments) for (segments,) in drawn["lines"][:-2]]
    assert counts == [3] * day_cell_count()


# --- title -------------------------------------------------------------------


def test_title_size_scales_down_to_fit_inside_the_grid_lines():
    long_title = "W" * 80
    size = calendar_core.title_size(long_title, "Helvetica-Bold")
    inside = calendar_core.COLS * calendar_core.CELL_WIDTH  # frame to frame
    title_width = calendar_core.pdfmetrics.stringWidth(long_title, "Helvetica-Bold", size)
    assert title_width == pytest.approx(inside)
    assert title_width <= inside + 1e-9
    assert calendar_core.title_size("2027", "Helvetica-Bold") == pytest.approx(
        calendar_core.TITLE_CAP_HEIGHT / calendar_core.cap_height("Helvetica-Bold"))


# --- credit line -------------------------------------------------------------

CREDIT = "© 2026 year-grid.ceesaxp.org"


def page_content(pdf: bytes) -> bytes:
    """The PDF's decoded content streams (ReportLab: ASCII85 over Flate)."""
    out = b""
    for m in re.finditer(rb"/Filter \[ /ASCII85Decode /FlateDecode \].*?stream\r?\n(.*?)endstream",
                         pdf, re.S):
        raw = m[1].strip()
        out += zlib.decompress(base64.a85decode(raw.removesuffix(b"~>")))
    return out


@pytest.fixture
def right_strings(monkeypatch):
    """Every drawRightString as (text, x, y, font, size, fill colour)."""
    calls = []
    real = rl_canvas.Canvas.drawRightString

    def spy(self, x, y, text, *args, **kwargs):
        calls.append((text, x, y, self._fontname, self._fontsize, self._fillColorObj))
        return real(self, x, y, text, *args, **kwargs)

    monkeypatch.setattr(rl_canvas.Canvas, "drawRightString", spy)
    return calls


def credits(calls, prefix="©"):
    return [c for c in calls if c[0].startswith(prefix)]


def test_credit_text_is_in_the_pdf_content_stream():
    assert b"year-grid.ceesaxp.org" in page_content(render(credit=CREDIT))


def test_no_credit_is_drawn_by_default(right_strings):
    pdf = render()
    assert credits(right_strings) == []
    assert b"year-grid" not in page_content(pdf)


def test_credit_sits_right_aligned_under_the_grid_inside_the_page(right_strings):
    render(credit=CREDIT)
    [(text, x, y, font, size, color)] = credits(right_strings)
    assert text == CREDIT
    grid_right = calendar_core.GRID_X + calendar_core.BORDER + \
        calendar_core.COLS * calendar_core.CELL_WIDTH
    frame_bottom = calendar_core.GRID_Y + calendar_core.BORDER - calendar_core.FRAME / 2
    assert x == pytest.approx(grid_right)
    assert y + size < frame_bottom          # whole line clears the frame
    assert y - 0.25 * size > 0              # descenders stay on the page
    assert font == "Helvetica" and size == 7
    assert color == calendar_core.GRAY_50


def test_credit_uses_the_styles_regular_face(right_strings):
    fonts = calendar_core.FontSet("Times-Roman", "Times-Bold", "Times-Bold")
    render(credit=CREDIT, fonts=fonts)
    assert credits(right_strings)[0][3] == "Times-Roman"


def test_credit_is_cut_to_100_characters(right_strings):
    render(credit="x" * 150)
    assert credits(right_strings, "x")[0][0] == "x" * 100


def test_credit_scales_with_the_paper_and_stays_on_the_a3_page(drawn, right_strings):
    render(credit=CREDIT, paper="A3")
    assert drawn["scale"] == [(0.5, 0.5)]   # drawn in A1 units inside the scaled page
    [(_, x, y, *_rest)] = credits(right_strings)
    assert 0 < y and x <= calendar_core.PAGE_WIDTH
