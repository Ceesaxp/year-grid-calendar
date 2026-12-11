"""Tests for the home page template (web/templates/index.html) and its head."""

import json
import string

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
