"""Tests for the pure functions of web/static/preview.js, run in Node.

The live preview mirrors calendar_core: the same events text must give the
same days, range positions, labels and lines. The cases follow the parser
tests in test_calendar_core.py; the parity tests run one text through both.

Skipped when Node is not installed.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import calendar_core
from calendar_core import (
    event_labels,
    event_lines,
    first_day_indices,
    generate_calendar_cells,
    parse_events_text,
)

PREVIEW_JS = Path(__file__).resolve().parent.parent / "web" / "static" / "preview.js"

# Loads preview.js in a context with no DOM and calls YGCPreview[name](...args).
# A "measure" argument of "__measure__" becomes the stub metric: one unit per
# code point; {"__bytes__": [...]} becomes an ArrayBuffer, as FileReader gives.
HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const [file, name, args] = [process.argv[1], process.argv[2], JSON.parse(process.argv[3])];
const sandbox = { TextDecoder };
vm.runInNewContext(fs.readFileSync(file, 'utf8'), sandbox);
const api = sandbox.YGCPreview;
const measure = (s) => Array.from(s).length;
const arg = (a) => (a === '__measure__' ? measure
  : a && a.__bytes__ ? new Uint8Array(a.__bytes__).buffer : a);
const result = api[name](...args.map(arg));
console.log(JSON.stringify(result === undefined ? null : result));
"""

MEASURE = "__measure__"


def node_or_skip():
    node = shutil.which("node")
    if node is None:
        reason = "node not installed: the preview.js tests need Node.js on PATH"
        print(reason)
        pytest.skip(reason)
    return node


def call(name, *args):
    out = subprocess.run(
        [node_or_skip(), "-e", HARNESS, str(PREVIEW_JS), name, json.dumps(list(args))],
        capture_output=True, text=True, timeout=20,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def as_js(events):
    """calendar_core Events in the shape preview.js returns."""
    return {
        "days": {f"{m}-{d}": [{"text": e.text, "rangeId": e.range_id, "pos": e.pos}
                              for e in day]
                 for (m, d), day in events.items()},
        "dropped": {f"{m}-{d}": n for (m, d), n in events.dropped.items()},
    }


def parse(text, year=2026):
    return call("parseEvents", text, year)


def single(text):
    return {"text": text, "rangeId": None, "pos": "single"}


# --- parsing: the same cases as test_calendar_core ---------------------------


def test_should_parse_single_days_skipping_comments_and_blank_lines():
    text = "01jan  New Year\n# comment\n\n   \n  # indented\n15MAR Ides\n"
    assert parse(text) == {"days": {"1-1": [single("New Year")], "3-15": [single("Ides")]},
                           "dropped": {}}


def test_should_keep_several_events_per_day_in_file_order():
    text = "01jan  New Year\n02jan  Other\n01JAN  Brunch\n01jan  Walk\n"
    assert parse(text)["days"]["1-1"] == [single("New Year"), single("Brunch"),
                                          single("Walk")]


def test_should_cap_events_per_day_and_count_the_dropped():
    text = "".join(f"05may  e{i}\n" for i in range(25))
    result = parse(text)
    assert result["days"]["5-5"] == [single(f"e{i}") for i in range(10)]
    assert result["dropped"] == {"5-5": 15}


def test_should_reject_impossible_dates_and_accept_feb_29_as_a_single_day():
    text = "31apr  Nope\n00jan  Zero\n30feb  Nope\n32dec  Nope\n01xyz  Nope\n29feb  Leap\n"
    assert parse(text, 2026)["days"] == {"2-29": [single("Leap")]}


def test_should_mark_range_days_start_mid_end_with_one_range_id():
    days = parse("10jul-24jul  Vacation\n")["days"]
    assert days["7-10"] == [{"text": "Vacation", "rangeId": 1, "pos": "start"}]
    assert all(days[f"7-{d}"][0]["pos"] == "mid" for d in range(11, 24))
    assert days["7-24"][0]["pos"] == "end"
    assert len(days) == 15


def test_should_accept_the_short_range_form():
    assert parse("10-24jul  Vacation\n") == parse("10jul-24jul  Vacation\n")


def test_should_accept_month_first_dates_at_either_end_of_a_range():
    assert parse("jan05  a\nFEB14  b\n") == parse("05jan  a\n14feb  b\n")
    expected = parse("05jan-10jan  Trip\n")
    for line in ("jan05-jan10", "05jan-jan10", "jan05-10JAN"):
        assert parse(f"{line}  Trip\n") == expected, line


def test_should_skip_reversed_year_wrapping_and_invalid_ranges():
    text = "24jul-10jul  Back\n28dec-03jan  Wrap\n10apr-31apr  Bad\n10-24xyz  Bad\n05  NoMonth\n"
    assert parse(text) == {"days": {}, "dropped": {}}


def test_should_include_feb_29_in_ranges_only_in_leap_years():
    assert "2-29" not in parse("27feb-02mar  Ski\n", 2026)["days"]
    assert parse("27feb-02mar  Ski\n", 2028)["days"]["2-29"][0]["pos"] == "mid"
    days = parse("29feb-02mar  Ski\n", 2026)["days"]
    assert [days["3-1"][0]["pos"], days["3-2"][0]["pos"]] == ["start", "end"]


def test_should_start_a_range_on_its_first_kept_day_when_its_start_day_is_full():
    result = parse("10jan  s\n" * 10 + "10jan-12jan  R\n")
    assert [e["text"] for e in result["days"]["1-10"]] == ["s"] * 10
    assert result["days"]["1-11"][-1]["pos"] == "start"
    assert result["dropped"] == {"1-10": 1}


def test_should_parse_at_most_max_event_lines():
    lines = [f"{1 + i % 28:02d}{calendar_core.MONTH_ABBR[i // 28 % 12]}  e{i}"
             for i in range(1005)]
    result = parse("\n".join(["# comment", ""] + lines))
    texts = {e["text"] for day in result["days"].values() for e in day}
    assert texts == {f"e{i}" for i in range(calendar_core.MAX_EVENT_LINES)}


def test_should_cap_event_text_at_200_code_points():
    days = parse("01jan  " + "😀" * 300)["days"]
    assert days["1-1"][0]["text"] == "😀" * calendar_core.MAX_EVENT_LENGTH


# --- cells, rows and lines ----------------------------------------------------


def test_cells_follow_the_ribbon_with_an_empty_feb_29_in_common_years():
    cells = call("calendarCells", 2026, parse(""))
    assert len(cells) == 403
    assert [c["type"] for c in cells[:2]] == ["month", "day"]
    feb28 = next(i for i, c in enumerate(cells) if c["date"] == [2026, 2, 28])
    assert cells[feb28 + 1]["type"] == "empty"
    assert cells[-25]["type"] == "year" and cells[-25]["value"] == "2027"
    assert cells[-24] == {"type": "month", "value": "JAN", "date": None, "gray": True,
                          "events": None, "hidden": 0}
    assert cells[-1]["date"] == [2027, 1, 23] and cells[-1]["gray"]


def test_leap_year_cells_have_feb_29_and_no_empty_cell():
    cells = call("calendarCells", 2028, parse(""))
    assert len(cells) == 403
    assert not any(c["type"] == "empty" for c in cells)


def test_first_day_indices_skip_markers_in_column_zero():
    cells = call("calendarCells", 2026, parse(""))
    assert call("firstDayIndices", cells) == sorted(
        first_day_indices(generate_calendar_cells(2026, {})))


def test_labels_show_single_and_range_starts_and_repeat_muted_at_row_starts():
    start = {"text": "Trip", "rangeId": 1, "pos": "start"}
    mid = {"text": "Trip", "rangeId": 1, "pos": "mid"}
    assert call("eventLabels", [single("A"), start], False) == [["A", False], ["Trip", False]]
    assert call("eventLabels", [mid], False) == []
    assert call("eventLabels", [mid], True) == [["Trip", True]]


def test_lines_fit_three_and_end_in_more_counting_hidden():
    labels = [["one", False], ["two", False], ["three", False], ["four", False]]
    assert call("eventLines", labels, 10, MEASURE) == [
        ["one", False], ["two", False], ["+2 more", True]]
    assert call("eventLines", labels[:1], 10, MEASURE, 3, 4) == [
        ["one", False], ["+4 more", True]]
    assert call("eventLines", [], 10, MEASURE, 3, 2) == [["+2 more", True]]


def test_lines_wrap_words_hyphenate_long_ones_and_end_in_an_ellipsis():
    assert call("wrapEvent", "aa bb cc", 5, MEASURE, 3) == ["aa bb", "cc"]
    assert call("wrapEvent", "abcdefghij", 5, MEASURE, 3) == ["abcd-", "efgh-", "ij"]
    assert call("wrapEvent", "aa bb cc dd ee ff gg", 5, MEASURE, 2) == ["aa bb", "cc d…"]


# --- parity with calendar_core ----------------------------------------------

PARITY_TEXT = """01jan  New Year
14feb  Valentine's Day
08mar  Международный женский день
12apr  Mum's birthday
10jul-24jul  Vacation
31dec  New Year's Eve at the lake house
28-30sep  Conference in a city with a very long name indeed
27feb-02mar  Ski
11jul  Dentist
11jul  Haircut
11jul  Call the bank about the mortgage renewal
11jul  Pick up parcel
05jan  Supercalifragilisticexpialidocious
20jan-05feb  Long trip
24jul-10jul  Reversed
28dec-03jan  Wraps
31apr  Bad
""" + "".join(f"15may  e{i}\n" for i in range(13)) + "﻿01jun  After a BOM\n"

WIDTH = 12


@pytest.fixture
def stub_metric(monkeypatch):
    """One unit per code point, for calendar_core's text measurement."""
    monkeypatch.setattr(calendar_core.pdfmetrics, "stringWidth",
                        lambda s, font, size: float(len(s)))


def python_sheet_lines(text, year):
    events = parse_events_text(text, year)
    cells = generate_calendar_cells(year, events)
    starts = first_day_indices(cells)
    sheet = []
    for index, (kind, _value, day, _gray, day_events) in enumerate(cells):
        if kind != "day" or not day_events:
            sheet.append([])
            continue
        labels = event_labels(day_events, index in starts)
        hidden = events.dropped.get((day.month, day.day), 0)
        sheet.append([[line, muted] for line, muted in
                      event_lines(labels, "F", 8, WIDTH, hidden=hidden)])
    return sheet


@pytest.mark.parametrize("year", [2026, 2028])
def test_parser_matches_calendar_core(year):
    assert parse(PARITY_TEXT, year) == as_js(parse_events_text(PARITY_TEXT, year))


DATE_FORMS_TEXT = """jan05  Month first
FEB14  Upper case
05mar-mar07  Mixed range
apr10-12apr  Mixed range the other way
jun01-jun03  Month first range
jan30-feb02  Across months
feb27-mar02  Over Feb 29
feb29  Leap day
feb30  Bad day
30feb  Bad day
apr31  Bad day
jan00  Zero
dec32  Too big
xyz01  Bad month
jan05-feb30  Bad end
jul24-jul10  Reversed
dec28-jan03  Wraps
10-jul24  Short form with month first
jan05-10  Bare end
2027-03-08  ISO
08.03  Dots
08/03  Slash
08-03  Dash
jan5  One digit
january05  Long month
mar٠٥  Arabic-Indic digits
"""


@pytest.mark.parametrize("year", [2026, 2028])
def test_parser_matches_calendar_core_on_both_date_forms(year):
    expected = as_js(parse_events_text(DATE_FORMS_TEXT, year))
    assert parse(DATE_FORMS_TEXT, year) == expected
    assert len(expected["days"]) > 10


@pytest.mark.parametrize("year", [2026, 2028])
def test_every_days_lines_match_calendar_core(stub_metric, year):
    expected = python_sheet_lines(PARITY_TEXT, year)
    assert call("sheetLines", year, PARITY_TEXT, WIDTH, MEASURE) == expected


# --- the events file ------------------------------------------------------------


def as_bytes(data: bytes):
    return {"__bytes__": list(data)}


def test_typed_events_come_before_the_file_events():
    assert call("mergeEventsText", "01jan  Typed", "02jan  File") == "01jan  Typed\n02jan  File"
    merged = call("mergeEventsText", "05may  t\n" * 10, "05may  f\n")
    assert [e["text"] for e in parse(merged)["days"]["5-5"]] == ["t"] * 10


SAMPLE = "01jan  New Year\n14feb  Valentine's Day\n"


def test_upload_clears_the_untouched_sample_events():
    assert call("textAfterUpload", SAMPLE, SAMPLE) == ""


def test_upload_keeps_events_the_user_edited():
    edited = SAMPLE + "05may  Mine\n"
    assert call("textAfterUpload", edited, SAMPLE) == edited


def test_upload_treats_crlf_and_lf_samples_as_the_same():
    assert call("textAfterUpload", SAMPLE.replace("\n", "\r\n"), SAMPLE) == ""
    assert call("textAfterUpload", SAMPLE, SAMPLE.replace("\n", "\r\n")) == ""


def test_should_decode_a_utf8_events_file_keeping_a_bom():
    data = "﻿01jan  Новый год\n".encode("utf-8")
    assert call("checkEventsFile", "events.txt", len(data), as_bytes(data)) == {
        "text": "﻿01jan  Новый год\n"}


def test_should_refuse_a_file_over_1_mb_before_reading_it():
    size = 1024 * 1024 + 1
    assert call("checkEventsFile", "events.txt", size) == {
        "error": "That file is larger than 1 MB. Keep events files under 1 MB."}
    assert call("checkEventsFile", "events.txt", size - 1) == {"text": None}


@pytest.mark.parametrize("name", ["events.csv", "events", "events.txt.pdf", "txt"])
def test_should_refuse_a_file_whose_name_does_not_end_in_txt(name):
    assert call("checkEventsFile", name, 10) == {"error": "Events file must be a .txt file"}


@pytest.mark.parametrize("name", ["events.txt", "EVENTS.TXT", "a.Txt"])
def test_should_accept_txt_names_in_any_case(name):
    assert call("checkEventsFile", name, 10) == {"text": None}


def test_should_refuse_a_file_that_is_not_utf8():
    data = "01jan  Café".encode("latin-1")
    assert call("checkEventsFile", "events.txt", len(data), as_bytes(data)) == {
        "error": "That file is not UTF-8 text. Save it as UTF-8 and try again."}


SLOT_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const sandbox = {};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
const slot = sandbox.YGCPreview.eventsFileSlot();
const log = [];
const first = slot.begin();
slot.clear();                                   // Remove pressed while reading
log.push([slot.accept(first, 'stale'), slot.text]);
const second = slot.begin();
const third = slot.begin();                     // another file chosen
log.push([slot.isCurrent(second), slot.isCurrent(third)]);
log.push([slot.accept(second, 'older'), slot.text]);
log.push([slot.accept(third, 'newest'), slot.text]);
slot.clear();
log.push([null, slot.text]);
console.log(JSON.stringify(log));
"""


def test_file_slot_ignores_reads_finished_after_a_clear_or_a_newer_file():
    out = subprocess.run([node_or_skip(), "-e", SLOT_HARNESS, str(PREVIEW_JS)],
                         capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [
        [False, ""], [False, True], [False, ""], [True, "newest"], [None, ""]]


# --- the sheet title ------------------------------------------------------------

TITLE_SAMPLES = [
    "",
    "  Family 2027  ",
    "Plans\tfor\n2027",
    "Our   year",
    "A B",          # NBSP is not printable: removed, not a space
    "A　B C",   # ideographic space and line separator: removed
    "Zero​width­soft",
    "Nul\x00and\x7fDEL\x1fUS",
    "   lead and trail   ",
    "Семья 😀 2027",
    "   ",
]


@pytest.mark.parametrize("raw", TITLE_SAMPLES)
def test_title_is_cleaned_as_the_server_does(raw):
    from web import app as web_app
    assert call("sanitizeTitle", raw) == web_app.sanitize_title(raw)


@pytest.mark.parametrize("text_width, inside", [(10, 20), (20, 20), (40, 20), (33.3, 10)])
def test_title_scale_shrinks_only_a_title_wider_than_the_grid(text_width, inside):
    # calendar_core.title_size: the cap-height size, times inside / width if wider.
    assert call("titleScale", text_width, inside) == pytest.approx(
        min(1.0, inside / text_width))


# --- constants shared with Python -----------------------------------------------


def js_number(name):
    source = PREVIEW_JS.read_text(encoding="utf-8")
    found = re.findall(rf"^\s*const {name} = ([0-9 *]+);", source, re.M)
    assert len(found) == 1, f"one plain numeric const {name} in preview.js"
    value = 1
    for factor in found[0].split("*"):
        value *= int(factor)
    return value


def test_preview_constants_match_python():
    from web import app as web_app
    mm = 72 / 25.4
    assert js_number("MAX_FILE_BYTES") == web_app.MAX_FILE_SIZE
    assert js_number("CELL_WIDTH_MM") * mm == pytest.approx(calendar_core.CELL_WIDTH)
    assert js_number("PADDING_MM") * mm == pytest.approx(calendar_core.PADDING)
    assert js_number("EVENT_SIZE_PT") == calendar_core.EVENT_SIZE
    assert js_number("MAX_EVENT_LINES") == calendar_core.MAX_EVENT_LINES
    assert js_number("MAX_EVENTS_PER_DAY") == calendar_core.MAX_EVENTS_PER_DAY
    assert js_number("MAX_EVENT_LENGTH") == calendar_core.MAX_EVENT_LENGTH
    assert js_number("EVENT_MAX_LINES") == calendar_core.EVENT_MAX_LINES
    source = PREVIEW_JS.read_text(encoding="utf-8")
    assert ("const LINE_WIDTH_EM = ((CELL_WIDTH_MM - 2 * PADDING_MM) * 72 / 25.4) / "
            "EVENT_SIZE_PT;") in source


# --- linear time on long whitespace runs --------------------------------------

# Times parseEvents inside node, so node's start-up is not counted.
TIMING_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const [file, text] = [process.argv[1], process.argv[2]];
const sandbox = {};
vm.runInNewContext(fs.readFileSync(file, 'utf8'), sandbox);
const start = process.hrtime.bigint();
const result = sandbox.YGCPreview.parseEvents(text, 2026);
const ms = Number(process.hrtime.bigint() - start) / 1e6;
console.log(JSON.stringify({ ms, result }));
"""


@pytest.mark.parametrize("space", [" ", " "], ids=["space", "nbsp"])
def test_should_parse_a_line_with_200k_inner_spaces_in_under_100_ms(space):
    text = "01jan x" + space * 200_000 + "y"
    out = subprocess.run([node_or_skip(), "-e", TIMING_HARNESS, str(PREVIEW_JS), text],
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr
    timed = json.loads(out.stdout)
    assert timed["result"]["days"]["1-1"][0]["text"].startswith("x" + space)
    assert timed["ms"] < 100, f"parseEvents took {timed['ms']:.0f} ms"


STRIP_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const sandbox = {};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
const strip = sandbox.YGCPreview.pyStrip;
const stripped = [];
for (let cp = 0; cp <= 0xFFFF; cp++) {
  if (cp >= 0xD800 && cp <= 0xDFFF) continue;
  const ch = String.fromCodePoint(cp);
  if (strip('a' + ch) === 'a' && strip(ch + 'a') === 'a') stripped.push(cp);
}
console.log(JSON.stringify({ stripped, sample: strip('   a b\t　'), blank: strip(' \t ') }));
"""


def test_strip_removes_exactly_pythons_whitespace():
    out = subprocess.run([node_or_skip(), "-e", STRIP_HARNESS, str(PREVIEW_JS)],
                         capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    result = json.loads(out.stdout)
    python = [cp for cp in range(0x10000) if not 0xD800 <= cp <= 0xDFFF and chr(cp).isspace()]
    assert result["stripped"] == python
    assert result["sample"] == "a b"
    assert result["blank"] == ""


# --- custom fonts: which file draws each slot of the preview -------------------

STYLE_FACES = {"regular": "ygc-PT_Sans-Web-Regular", "bold": "ygc-PT_Sans-Web-Bold",
               "title": "ygc-PT_Sans-Web-Bold"}
BLANK = {"value": "", "family": ""}


def test_effective_faces_without_overrides_are_the_style_faces():
    overrides = {"regular": BLANK, "bold": BLANK, "title": BLANK}
    assert call("effectiveFaces", STYLE_FACES, overrides) == STYLE_FACES
    assert call("effectiveFaces", STYLE_FACES, {}) == STYLE_FACES


def test_an_override_with_a_family_replaces_that_slot_only():
    overrides = {"regular": {"value": "SourceSerif4-Regular", "family": "ygc-SourceSerif4-Regular"},
                 "bold": BLANK, "title": BLANK}
    assert call("effectiveFaces", STYLE_FACES, overrides) == dict(
        STYLE_FACES, regular="ygc-SourceSerif4-Regular")
    overrides = {"title": {"value": "Oswald-Bold", "family": "ygc-Oswald-Bold"}}
    assert call("effectiveFaces", STYLE_FACES, overrides) == dict(STYLE_FACES, title="ygc-Oswald-Bold")


def test_an_override_without_a_family_keeps_the_style_face_and_has_no_preview():
    overrides = {"regular": BLANK, "bold": {"value": "Dropped-Bold", "family": ""}, "title": BLANK}
    assert call("effectiveFaces", STYLE_FACES, overrides) == STYLE_FACES
    assert call("unpreviewedSlots", overrides) == ["bold"]
    assert call("unpreviewedSlots", {"regular": BLANK, "bold": BLANK, "title": BLANK}) == []
    assert call("unpreviewedSlots", {"title": {"value": "Oswald-Bold",
                                               "family": "ygc-Oswald-Bold"}}) == []


RESET_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const sandbox = {};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
const api = sandbox.YGCPreview;
const selects = () => [{ value: 'SourceSerif4-Regular' }, { value: 'Oswald-Bold' }, { value: '' }];
const style = selects(), other = selects();
const changed = [api.fontsAfterChange('style', style), api.fontsAfterChange('notes', other)];
console.log(JSON.stringify({ changed, style: style.map((s) => s.value),
                             other: other.map((s) => s.value) }));
"""


def test_choosing_a_style_sets_every_custom_font_back_to_the_style_default():
    out = subprocess.run([node_or_skip(), "-e", RESET_HARNESS, str(PREVIEW_JS)],
                         capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    result = json.loads(out.stdout)
    assert result["style"] == ["", "", ""]
    assert result["other"] == ["SourceSerif4-Regular", "Oswald-Bold", ""]
    assert result["changed"] == [True, False]


def test_page_resets_the_custom_fonts_when_the_style_radio_changes():
    source = PREVIEW_JS.read_text(encoding="utf-8")
    page = source[source.index("function initPage()"):]
    handler = re.search(r'form\.addEventListener\("change", \(e\) => \{(.*?)\}\);', page, re.S)
    assert handler, "the form's change handler takes the event"
    body = handler[1]
    assert "fontsAfterChange(e.target.name" in body
    assert body.index("fontsAfterChange") < body.index("sync()")


def test_page_applies_the_font_overrides_as_custom_properties_and_reloads_widths():
    source = PREVIEW_JS.read_text(encoding="utf-8")
    page = source[source.index("function initPage()"):]
    assert 'setProperty("--face-" + slot' in page
    assert 'removeProperty("--face-" + slot' in page
    assert "document.fonts.load(" in page
    assert "No preview" not in source  # the note's text lives in the template
