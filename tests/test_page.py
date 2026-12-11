"""Tests for the home page template (web/templates/index.html) and its head."""

import html
import json
import re
import string
import struct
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
    outside_json_ld = re.sub(r"<script type=\"application/ld\+json\">.*?</script>", "",
                             page, flags=re.S)
    assert "{{" not in outside_json_ld and "}}" not in outside_json_ld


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


def test_home_page_does_not_read_the_template_file_per_request(client, monkeypatch):
    import builtins
    import io
    from pathlib import Path

    template = web_app.INDEX_TEMPLATE_PATH.resolve()
    reads = []

    def spy(original, path_of):
        def wrapper(*args, **kwargs):
            try:
                if Path(path_of(args)).resolve() == template:
                    reads.append(original.__name__)
            except TypeError:  # an fd or other non-path argument
                pass
            return original(*args, **kwargs)
        return wrapper

    for owner, name in ((builtins, "open"), (io, "open")):
        monkeypatch.setattr(owner, name, spy(getattr(owner, name), lambda a: a[0]))
    for name in ("open", "read_text", "read_bytes"):
        monkeypatch.setattr(Path, name, spy(getattr(Path, name), lambda a: a[0]))

    for _ in range(3):
        response = client.get("/")
        assert response.status_code == 200
        assert response.text.lstrip().startswith("<!DOCTYPE html>")
    assert reads == []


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


# --- SEO head -------------------------------------------------------------------

TITLE_2031 = ("2031 Year Calendar on One Sheet – Printable A1, A2, A3 PDF "
              "| Year Grid Calendar")
DESCRIPTION_2031 = ("Make a printable 2031 wall calendar: every day of the year on one "
                    "sheet, 31 columns, weekends in red, your own events. Free PDF for "
                    "A1, A2 or A3.")


@pytest.fixture
def seo_page(client, frozen_today):
    return client.get("/").text


def meta(page, attr, name):
    found = re.findall(rf'<meta {attr}="{re.escape(name)}" content="([^"]*)">', page)
    assert len(found) == 1, (name, found)
    return html.unescape(found[0])


def test_title_names_the_default_year(seo_page):
    assert re.findall(r"<title>(.*?)</title>", seo_page) == [TITLE_2031]


def test_meta_description_names_the_default_year(seo_page):
    assert meta(seo_page, "name", "description") == DESCRIPTION_2031


def test_keywords_meta_is_gone(seo_page):
    assert 'name="keywords"' not in seo_page


def test_canonical_open_graph_and_twitter_tags(seo_page):
    base = web_app.BASE_URL
    assert f'<link rel="canonical" href="{base}/">' in seo_page
    assert meta(seo_page, "property", "og:url") == f"{base}/"
    assert meta(seo_page, "property", "og:title") == TITLE_2031
    assert meta(seo_page, "property", "og:description") == DESCRIPTION_2031
    assert meta(seo_page, "property", "og:image") == f"{base}/static/og-image.png"
    assert meta(seo_page, "property", "og:image:width") == "1200"
    assert meta(seo_page, "property", "og:image:height") == "630"
    assert "2031" in meta(seo_page, "property", "og:image:alt")
    assert meta(seo_page, "name", "twitter:card") == "summary_large_image"
    assert meta(seo_page, "name", "twitter:title") == TITLE_2031
    assert meta(seo_page, "name", "twitter:description") == DESCRIPTION_2031
    assert meta(seo_page, "name", "twitter:image") == f"{base}/static/og-image.png"
    assert meta(seo_page, "name", "twitter:image:alt") == meta(
        seo_page, "property", "og:image:alt")


def json_ld_blocks(page):
    return [json.loads(b) for b in re.findall(
        r'<script type="application/ld\+json">(.*?)</script>', page, re.S)]


def test_json_ld_has_one_web_application_and_one_faq_page(seo_page):
    types = sorted(block["@type"] for block in json_ld_blocks(seo_page))
    assert types == ["FAQPage", "WebApplication"]


def test_json_ld_web_application(seo_page):
    (app,) = [b for b in json_ld_blocks(seo_page) if b["@type"] == "WebApplication"]
    assert app["@context"] == "https://schema.org"
    assert app["url"] == f"{web_app.BASE_URL}/"
    assert app["offers"]["price"] == "0"


# Verbatim from doc/mockups/site/index.html (#faq); the page shows the same text.
EXPECTED_FAQ = [
    ("Is it free?",
     "Yes. There is no account and nothing to install. The PDF is made when you "
     "press download and isn’t kept on the server."),
    ("Can I print it on A4 or Letter?",
     "Not well. With 403 cells on one page, A4 makes each day about 9 mm wide, too "
     "small to read or write in. A3 is the smallest size the layout is designed for."),
    ("Why do the months not start in the first column?",
     "So the year has no gaps. A calendar where every month starts at the left "
     "wastes up to six cells per row and breaks the flow of weeks between months."),
]


def test_json_ld_faq_page_has_the_three_questions_verbatim(seo_page):
    (faq,) = [b for b in json_ld_blocks(seo_page) if b["@type"] == "FAQPage"]
    assert faq["@context"] == "https://schema.org"
    pairs = [(q["name"], q["acceptedAnswer"]["text"]) for q in faq["mainEntity"]]
    assert pairs == EXPECTED_FAQ
    assert all(q["@type"] == "Question" for q in faq["mainEntity"])
    assert all(q["acceptedAnswer"]["@type"] == "Answer" for q in faq["mainEntity"])


def test_og_image_is_a_1200_by_630_png_under_300_kb(client):
    response = client.get("/static/og-image.png")
    assert response.status_code == 200
    png = response.content
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and png[12:16] == b"IHDR"
    width, height = struct.unpack(">II", png[16:24])
    assert (width, height) == (1200, 630)
    assert len(png) < 300 * 1024


def test_only_inline_scripts_are_json_ld_and_there_are_no_event_handlers(seo_page):
    tags = re.findall(r"<script\b[^>]*>", seo_page, flags=re.IGNORECASE)
    inline = [t for t in tags if "src=" not in t]
    assert inline == ['<script type="application/ld+json">'] * 2
    assert not re.search(r"\son[a-z]+\s*=", seo_page, flags=re.IGNORECASE)
