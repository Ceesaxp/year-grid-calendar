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

