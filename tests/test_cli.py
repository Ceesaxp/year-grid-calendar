"""Tests for the command-line wrapper (main.py)."""

import re
import sys

import pytest

import main as cli
from calendar_core import RenderOptions, setup_style


def run_cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["main.py", *args])
    cli.main()


def media_box(path) -> tuple[float, float]:
    m = re.search(rb"/MediaBox \[\s*0 0 ([\d.]+) ([\d.]+)\s*\]", path.read_bytes())
    return float(m[1]), float(m[2])


def test_cli_defaults_to_clear_style_on_a1(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py"])
    args = cli.parse_args()
    assert args.style == "clear"
    assert args.paper == "A1"
    assert args.font is None and args.bold_font is None and args.title_font is None


def test_cli_renders_requested_paper(monkeypatch, tmp_path):
    out = tmp_path / "cal.pdf"
    run_cli(monkeypatch, "-y", "2027", "--style", "neutral", "--paper", "A3",
            "--notes", "dots", "--week-numbers", "-o", str(out))
    assert media_box(out) == (pytest.approx(1190.55, abs=0.01),
                              pytest.approx(841.89, abs=0.01))


def test_cli_passes_requested_options_to_the_renderer(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "create_calendar_pdf",
                        lambda output, year, title, events, options: seen.append(options))
    run_cli(monkeypatch, "-y", "2027", "--style", "neutral", "--paper", "A2",
            "--notes", "dots", "--week-numbers", "-o", str(tmp_path / "x.pdf"))
    assert seen == [RenderOptions(fonts=setup_style("neutral"), paper="A2",
                                  notes="dots", week_numbers=True)]


def test_cli_defaults_reach_the_renderer(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "create_calendar_pdf",
                        lambda output, year, title, events, options: seen.append(options))
    run_cli(monkeypatch, "-o", str(tmp_path / "x.pdf"))
    assert seen == [RenderOptions(fonts=setup_style("clear"))]
    assert seen[0].notes == "lines" and seen[0].week_numbers is False
    assert seen[0].credit is None


def test_cli_credit_flag_reaches_the_renderer(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "create_calendar_pdf",
                        lambda output, year, title, events, options: seen.append(options))
    run_cli(monkeypatch, "--credit", "© 2026 example.org", "-o", str(tmp_path / "x.pdf"))
    assert seen[0].credit == "© 2026 example.org"


def test_cli_rejects_unknown_style_and_paper(monkeypatch):
    for bad in (["--style", "comic"], ["--paper", "A4"]):
        monkeypatch.setattr(sys, "argv", ["main.py", *bad])
        with pytest.raises(SystemExit):
            cli.parse_args()


def test_cli_font_flags_override_style_faces(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--style", "clear", "-T", "Times-Bold"])
    fonts = cli.build_fonts(cli.parse_args())
    assert fonts.title == "Times-Bold"


def test_cli_reads_ranges_and_repeated_days_from_an_events_file(monkeypatch, tmp_path):
    events_file = tmp_path / "events.txt"
    events_file.write_text("10-12jul  Trip\n11jul  Dentist\n", encoding="utf-8")
    seen = []
    monkeypatch.setattr(cli, "create_calendar_pdf",
                        lambda output, year, title, events, options: seen.append(events))
    run_cli(monkeypatch, "-y", "2027", "-e", str(events_file), "-o", str(tmp_path / "x.pdf"))
    (events,) = seen
    assert [e.pos for d in (10, 11, 12) for e in events[(7, d)] if e.text == "Trip"] == [
        "start", "mid", "end"]
    assert [e.text for e in events[(7, 11)]] == ["Trip", "Dentist"]


def test_cli_renders_a_pdf_from_an_events_file_with_ranges(monkeypatch, tmp_path):
    events_file = tmp_path / "events.txt"
    events_file.write_text("28jan-03feb  Ski trip\n", encoding="utf-8")
    out = tmp_path / "cal.pdf"
    run_cli(monkeypatch, "-y", "2027", "-e", str(events_file), "-o", str(out))
    assert out.read_bytes().startswith(b"%PDF")
