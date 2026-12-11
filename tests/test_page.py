"""Tests for the home page template (web/templates/index.html) and its head."""

import json
import re
import string
from datetime import date

import pytest
from fastapi.testclient import TestClient

import web.app as web_app


@pytest.fixture
def client():
    with TestClient(web_app.app) as c:
        yield c


@pytest.fixture
def page(client):
    return client.get("/").text


# --- snapshot of key strings (guards the template extraction) ----------------


@pytest.mark.parametrize("fragment", [
    "<!DOCTYPE html>",
    '<html lang="en">',
    f'<link rel="canonical" href="{web_app.BASE_URL}/">',
    f'<meta property="og:url" content="{web_app.BASE_URL}/">',
    '<meta name="twitter:card" content="summary_large_image">',
    '<script type="application/ld+json">',
    '"@type": "WebApplication"',
    '<link rel="manifest" href="/static/manifest.json">',
    "* { margin: 0; padding: 0; box-sizing: border-box; }",
    "@keyframes spin {",
    '<form id="calendarForm" method="post" enctype="multipart/form-data"',
    '<option value="clear" selected>',
    '<option value="A1" selected>A1</option>',
    '<option value="" selected>Style default</option>',
    '<option value="Helvetica">Helvetica</option>',
    '<option value="Helvetica-Bold">Helvetica-Bold</option>',
    f"Up to {web_app.MAX_EVENT_LINES} lines and {web_app.MAX_EVENTS_PER_DAY} events per day.",
    '<script src="/static/app.js" defer></script>',
    "</html>",
])
def test_home_page_keeps_key_fragments(page, fragment):
    assert fragment in page


def test_home_page_has_no_unsubstituted_placeholders(page):
    assert "${" not in page
    assert "{{" not in page and "}}" not in page


# --- template rendering -------------------------------------------------------


def test_render_template_html_escapes_text_values():
    out = web_app.render_template(
        string.Template("<p>${t}</p>"), text={"t": '<b>"x"&'}, markup={}, json_values={}
    )
    assert out == "<p>&lt;b&gt;&quot;x&quot;&amp;</p>"


def test_render_template_json_escapes_values_for_script_blocks():
    out = web_app.render_template(
        string.Template("${j}"), text={}, markup={},
        json_values={"j": '</script><!-- & "q"'},
    )
    assert "<" not in out and ">" not in out and "&" not in out
    assert json.loads(out) == '</script><!-- & "q"'


def test_home_page_template_is_loaded_once_at_import():
    assert web_app.INDEX_TEMPLATE.template.lstrip().startswith("<!DOCTYPE html>")


# --- default year -------------------------------------------------------------


@pytest.mark.parametrize("today, expected", [
    (date(2026, 1, 1), 2026),
    (date(2026, 9, 30), 2026),
    (date(2026, 10, 1), 2027),
    (date(2026, 12, 31), 2027),
    (date(2027, 1, 1), 2027),
])
def test_default_year_moves_to_next_year_from_first_october(today, expected):
    assert web_app.default_year(today) == expected


@pytest.fixture
def frozen_today(monkeypatch):
    monkeypatch.setattr(web_app, "today_utc", lambda: date(2030, 11, 2))


def test_home_page_uses_default_year_in_form_and_heading(client, frozen_today):
    page = client.get("/").text
    year_input = re.search(r'<input type="number" id="year"[^>]*>', page)[0]
    assert 'value="2031"' in year_input
    assert f'min="{web_app.MIN_YEAR}"' in year_input
    assert f'max="{web_app.MAX_YEAR}"' in year_input
    assert "2031" in re.search(r"<h1>.*?</h1>", page, re.S)[0]


def test_generate_uses_default_year_when_year_is_omitted(client, frozen_today, monkeypatch):
    years = []
    monkeypatch.setattr(web_app, "create_calendar_pdf",
                        lambda out, year, *a, **k: (years.append(year), out.write(b"%PDF")))
    for data in ({}, {"year": ""}):
        response = client.post("/generate", data=data)
        assert response.status_code == 200, response.text
        assert response.headers["content-disposition"] == (
            'attachment; filename="calendar_2031_A1.pdf"'
        )
    assert years == [2031, 2031]
