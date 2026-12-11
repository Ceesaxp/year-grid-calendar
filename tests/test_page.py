"""Tests for the home page template (web/templates/index.html) and its head."""

import html
import json
import re
import string
import struct
from datetime import date
from pathlib import Path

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
    f'<link rel="stylesheet" href="/static/site.css?v={web_app.ASSET_VERSIONS["site.css"]}">',
    '<form class="controls" id="calendarForm" method="post" action="/generate" '
    'enctype="multipart/form-data"',
    '<input type="radio" name="style" value="clear" checked>',
    '<input type="radio" name="paper" value="A1" checked>',
    '<option value="" selected>Style default</option>',
    f"The first {web_app.MAX_EVENT_LINES} event lines are read, and each day keeps "
    f"up to {web_app.MAX_EVENTS_PER_DAY} events.",
    f'<script src="/static/preview.js?v={web_app.ASSET_VERSIONS["preview.js"]}" defer></script>',
    f'<script src="/static/app.js?v={web_app.ASSET_VERSIONS["app.js"]}" defer></script>',
    '<button type="submit" class="download" id="download">Download A1 PDF</button>',
    '<p class="form-error" id="form-error" role="alert"></p>',
    "</html>",
])
def test_home_page_keeps_key_fragments(page, fragment):
    assert fragment in page


@pytest.mark.parametrize("name", ["app.js", "preview.js", "site.css"])
def test_page_links_each_asset_by_its_content_hash(page, name):
    import hashlib
    static = Path(web_app.__file__).resolve().parent / "static"
    digest = hashlib.sha256((static / name).read_bytes()).hexdigest()[:10]
    assert web_app.ASSET_VERSIONS[name] == digest
    links = re.findall(rf'(?:src|href)="(/static/{re.escape(name)}[^"]*)"', page)
    assert links == [f"/static/{name}?v={digest}"]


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
    h1 = re.search(r"<h1\b[^>]*>(.*?)</h1>", page, re.S)[1]
    assert re.sub(r"<[^>]+>", "", h1) == "The whole of 2031 on one sheet"
    assert 'placeholder="2031"' in re.search(r'<input type="text" id="title"[^>]*>', page)[0]
    assert re.findall(r"<span class=\"style-sample\" data-title-sample>([^<]*)</span>",
                      page) == ["2031"] * 5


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
def no_year_og_images(monkeypatch, tmp_path):
    """A static dir with no og-image-<year>.png, as in a checkout without built images."""
    monkeypatch.setattr(web_app, "STATIC_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def seo_page(client, frozen_today, no_year_og_images):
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


def test_social_images_point_at_the_default_years_image_when_it_exists(
        client, frozen_today, no_year_og_images):
    (no_year_og_images / "og-image-2031.png").write_bytes(b"png")
    page = client.get("/").text
    expected = f"{web_app.BASE_URL}/static/og-image-2031.png"
    assert meta(page, "property", "og:image") == expected
    assert meta(page, "name", "twitter:image") == expected


def test_social_images_fall_back_to_the_generic_image_without_the_default_years(
        client, frozen_today, no_year_og_images):
    (no_year_og_images / "og-image-2030.png").write_bytes(b"png")
    (no_year_og_images / "og-image-2032.png").write_bytes(b"png")
    page = client.get("/").text
    expected = f"{web_app.BASE_URL}/static/og-image.png"
    assert meta(page, "property", "og:image") == expected
    assert meta(page, "name", "twitter:image") == expected


def test_social_image_follows_the_default_year_when_1_october_passes(
        client, monkeypatch, no_year_og_images):
    for year in (2030, 2031):
        (no_year_og_images / f"og-image-{year}.png").write_bytes(b"png")
    monkeypatch.setattr(web_app, "today_utc", lambda: date(2030, 9, 30))
    assert meta(client.get("/").text, "property", "og:image").endswith("/og-image-2030.png")
    monkeypatch.setattr(web_app, "today_utc", lambda: date(2030, 10, 1))
    assert meta(client.get("/").text, "property", "og:image").endswith("/og-image-2031.png")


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


# --- server-rendered parts of the redesigned page --------------------------------


def test_style_tiles_are_radios_with_label_description_and_title_sample():
    tiles = web_app.generate_style_tiles("2031")
    found = re.findall(
        r'<label class="style-option" data-key="([a-z]+)">\s*'
        r'<input type="radio" name="style" value="\1"( checked)?>\s*'
        r'<span class="style-sample" data-title-sample>2031</span>\s*'
        r'<span class="style-name">([^<]+)</span>\s*'
        r'<span class="style-note">([^<]+)</span>\s*</label>', tiles)
    assert [(k, checked, name, html.unescape(note)) for k, checked, name, note in found] == [
        (s.key, " checked" if s.key == web_app.DEFAULT_STYLE else "", s.label,
         web_app.STYLE_NOTES[s.key])
        for s in web_app.STYLES.values()
    ]


def test_every_style_has_a_short_page_note():
    assert set(web_app.STYLE_NOTES) == set(web_app.STYLES)
    assert web_app.STYLE_NOTES == {
        "clear": "Easiest to read from across the room.",
        "compact": "Narrow letters, so longer events fit.",
        "classic": "Serif type, like a printed almanac.",
        "modern": "A heavy poster title over technical text.",
        "neutral": "Plain and even, no strong character.",
    }


def test_a_style_without_a_page_note_shows_its_description():
    other = web_app.PrintStyle("other", "Other", "Its own description", "r", "b", "t")
    tiles = web_app.generate_style_tiles("2031", styles=[other], selected="")
    assert '<span class="style-note">Its own description</span>' in tiles


def test_style_tiles_escape_every_value():
    evil = web_app.PrintStyle('k"><b>', "<i>L</i>", "D & <s>", "r", "b", "t")
    tiles = web_app.generate_style_tiles("<script>", styles=[evil], selected="")
    assert "<b>" not in tiles and "<i>" not in tiles and "<s>" not in tiles
    assert "<script>" not in tiles
    assert "&lt;i&gt;L&lt;/i&gt;" in tiles and "D &amp; &lt;s&gt;" in tiles


def test_paper_choices_are_radios_for_each_size_with_a1_checked():
    choices = web_app.generate_paper_choices()
    assert re.findall(
        r'<label><input type="radio" name="paper" value="(A\d)"( checked)?>'
        r'<span>\1</span></label>', choices) == [("A1", " checked"), ("A2", ""), ("A3", "")]


def test_faq_details_render_each_question_and_answer_escaped():
    out = web_app.generate_faq_details((("Q <1>?", "A & <b>"), ("Q2", "A2")))
    assert re.findall(r"<details>\s*<summary>(.*?)</summary>\s*<p>(.*?)</p>\s*</details>",
                      out) == [("Q &lt;1&gt;?", "A &amp; &lt;b&gt;"), ("Q2", "A2")]


# --- the redesigned page ---------------------------------------------------------

STATIC = Path(web_app.__file__).resolve().parent / "static"
GENERATE_FIELDS = ("year", "title", "style", "paper", "notes", "week_numbers",
                   "events_text", "events_file", "font", "bold_font", "title_font")


def form_of(page):
    return re.search(r'<form\b[^>]*id="calendarForm".*?</form>', page, re.S)[0]


def test_form_has_every_generate_field_and_no_other(page):
    names = set(re.findall(r'\sname="([^"]+)"', form_of(page)))
    assert names == set(GENERATE_FIELDS)


def test_form_offers_the_notes_modes_and_week_numbers_checkbox(page):
    form = form_of(page)
    assert re.findall(r'name="notes" value="([a-z]+)"', form) == ["lines", "dots", "none"]
    assert re.search(r'<input type="checkbox" name="week_numbers" id="week_numbers" '
                     r'value="on">', form)


def test_page_shows_five_style_tiles_in_order(page):
    keys = re.findall(r'<label class="style-option" data-key="([a-z]+)">', page)
    assert keys == list(web_app.STYLES)
    assert len(keys) == 5


def test_faq_on_the_page_matches_the_json_ld(page):
    section = re.search(r'<section id="faq".*?</section>', page, re.S)[0]
    shown = re.findall(r"<details>\s*<summary>(.*?)</summary>\s*<p>(.*?)</p>\s*</details>",
                       section)
    (faq,) = [b for b in json_ld_blocks(page) if b["@type"] == "FAQPage"]
    pairs = [(q["name"], q["acceptedAnswer"]["text"]) for q in faq["mainEntity"]]
    assert [(html.unescape(q), html.unescape(a)) for q, a in shown] == pairs
    assert pairs == list(web_app.FAQ)


def test_page_has_no_inline_styles_and_no_old_design(page):
    assert not re.search(r"\sstyle\s*=", page, re.I)
    assert "<style" not in page
    assert "#667eea" not in page and "📅" not in page and "💡" not in page


def test_file_input_is_hidden_and_opened_by_a_text_button(page):
    form = form_of(page)
    file_input = re.search(r'<input type="file"[^>]*>', form)[0]
    assert 'name="events_file"' in file_input and 'tabindex="-1"' in file_input
    assert 'class="visually-hidden"' in file_input
    assert re.search(r'<button type="button" class="text-button" id="events-upload">'
                     r'upload a \.txt file</button>', form)
    assert re.search(r'<button type="button" class="text-button" id="file-remove">'
                     r'Remove</button>', form)


def test_default_events_show_a_range_and_cyrillic_and_nothing_personal(page):
    text = html.unescape(re.search(r'<textarea id="events_text"[^>]*>(.*?)</textarea>',
                                   page, re.S)[1])
    lines = text.splitlines()
    assert "10jul-24jul  Vacation" in lines
    assert "08mar  Международный женский день" in lines
    assert "Dad" not in text
    assert len(web_app.parse_events_text(text, 2027)) == 5 + 15


def test_custom_fonts_stay_in_an_advanced_details_in_the_form(page):
    details = re.search(r'<details class="advanced">.*?</details>', form_of(page), re.S)[0]
    assert "Advanced: Custom fonts" in details
    for name in ("font", "bold_font", "title_font"):
        assert re.search(rf'<select id="{name}" name="{name}">', details), name


def font_face_urls():
    css = (STATIC / "site.css").read_text(encoding="utf-8")
    faces = re.findall(r"@font-face\s*{[^}]*}", css)
    assert faces
    assert all("font-display: swap" in f for f in faces)
    assert not any("italic" in f for f in faces)
    return [u for f in faces for u in re.findall(r'url\("([^"]+)"\)', f)]


def test_every_font_face_url_is_a_woff2_that_build_webfonts_makes():
    from web import build_webfonts
    built = {f"/static/fonts/{Path(n).stem}.woff2" for n in build_webfonts.listed_ttfs()}
    urls = font_face_urls()
    assert urls and set(urls) <= built


def test_page_loads_no_external_resources(page):
    for url in re.findall(r'(?:src|href)="([^"]+)"', page):
        assert url.startswith(("/", "#", web_app.BASE_URL)), url
    css = (STATIC / "site.css").read_text(encoding="utf-8")
    assert "http" not in css and "@import" not in css


@pytest.mark.parametrize("script", ["preview.js", "app.js"])
def test_scripts_never_use_inner_html_or_alert(script):
    source = (STATIC / script).read_text(encoding="utf-8")
    assert "innerHTML" not in source and "outerHTML" not in source
    assert "insertAdjacentHTML" not in source and "alert(" not in source


# --- accessibility of the controls ------------------------------------------------


def site_css():
    return (STATIC / "site.css").read_text(encoding="utf-8")


def css_rules(selector_pattern):
    """Bodies of the rules whose selector list matches selector_pattern."""
    css = re.sub(r"/\*.*?\*/", "", site_css(), flags=re.S)
    return [body for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
            if re.search(selector_pattern, selectors)]


def contrast(a, b):
    def luminance(hex_colour):
        channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
                   for c in channels]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    hi, lo = sorted([luminance(a), luminance(b)], reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def css_token(name):
    return re.search(rf"--{name}:\s*(#[0-9A-Fa-f]{{6}})", site_css())[1]


def test_unselected_style_tiles_have_a_3_to_1_edge_against_the_wall():
    (tile,) = css_rules(r"^\s*\.style-option\s*$")
    assert "border: 1px solid var(--tile-edge)" in tile
    assert contrast(css_token("tile-edge"), css_token("wall")) >= 3


def test_selected_tile_shows_without_has_support():
    # A selector list with :has() is dropped whole where :has() is unknown,
    # so the class fallback needs a rule of its own.
    (fallback,) = css_rules(r"^\s*\.style-option\.is-checked\s*$")
    assert "border-color: var(--ink)" in fallback
    preview = (STATIC / "preview.js").read_text(encoding="utf-8")
    assert 'classList.toggle("is-checked"' in preview


def test_empty_alert_regions_stay_in_the_accessibility_tree(page):
    assert re.findall(r'<p class="([a-z-]+)" id="\1" role="alert"></p>', page) == [
        "file-error", "form-error"]
    for name in ("file-error", "form-error"):
        for body in css_rules(rf"\.{name}\b"):
            assert "display: none" not in body and "visibility: hidden" not in body
        (empty,) = css_rules(rf"\.{name}:empty")
        assert "clip: rect(0 0 0 0)" in empty and "position: absolute" in empty
        assert "padding: 0" in empty and "border: 0" in empty


def test_zoom_button_keeps_one_label_and_shows_its_state_by_style(page):
    assert re.search(r'<button type="button" class="text-button" id="zoom" '
                     r'aria-pressed="false">Zoom in</button>', page)
    preview = (STATIC / "preview.js").read_text(encoding="utf-8")
    assert "Fit to width" not in preview
    assert css_rules(r'#zoom\[aria-pressed="true"\]')


def test_events_hint_says_an_uploaded_file_replaces_the_examples(page):
    form = form_of(page)
    hint = re.search(r'<textarea id="events_text".*?</textarea>\s*<p class="hint">(.*?)</p>',
                     form, re.S)[1]
    assert "An uploaded file replaces the example events." in hint


def test_sheet_carries_the_site_credit_escaped(client, monkeypatch):
    monkeypatch.setattr(web_app, "BASE_URL", "https://exa<mple>.org/x")
    monkeypatch.setattr(web_app, "today_utc", lambda: date(2031, 3, 4))
    sheet = re.search(r'<div class="sheet" id="sheet"[^>]*>', client.get("/").text)[0]
    assert 'data-credit="© 2031 exa&lt;mple&gt;.org"' in sheet


def test_sheet_credit_is_empty_without_a_hostname(client, monkeypatch):
    monkeypatch.setattr(web_app, "BASE_URL", "")
    sheet = re.search(r'<div class="sheet" id="sheet"[^>]*>', client.get("/").text)[0]
    assert 'data-credit=""' in sheet


def test_preview_shows_the_credit_small_and_right_aligned_under_the_grid():
    source = (STATIC / "preview.js").read_text(encoding="utf-8")
    assert re.search(r'make\("div", "sheet-credit", sheet\.dataset\.credit\)', source)
    rule = re.search(r"\.sheet-credit \{(.*?)\}", site_css(), re.S)[1]
    assert "position: absolute" in rule and "right: 0" in rule
    assert "font-size: 0.294cqw" in rule  # 7 pt at A1, as the PDF


# --- custom fonts in the preview ---------------------------------------------------


def ygc_faces():
    """{family: [rule bodies]} of the per-file "ygc-" @font-face rules."""
    faces = {}
    for body in re.findall(r"@font-face\s*{([^}]*)}", site_css()):
        family = re.search(r'font-family:\s*"([^"]+)"', body)[1]
        if family.startswith("ygc-"):
            faces.setdefault(family, []).append(body)
    return faces


def test_every_bundled_font_has_exactly_one_ygc_face_on_its_built_woff2():
    from web import build_webfonts
    stems = [Path(n).stem for n in build_webfonts.listed_ttfs()]
    faces = ygc_faces()
    assert sorted(faces) == sorted(f"ygc-{s}" for s in stems)
    for stem in stems:
        [body] = faces[f"ygc-{stem}"]
        assert re.search(r'src:\s*url\("([^"]+)"\)', body)[1] == f"/static/fonts/{stem}.woff2"
        for decl in ("font-weight: normal", "font-style: normal", "font-display: swap"):
            assert decl in body, (stem, decl)


SLOTS = ("regular", "bold", "title")


@pytest.mark.parametrize("key", list(web_app.STYLES))
def test_sheet_style_faces_are_the_styles_files(key):
    from styles import STYLES
    [body] = css_rules(rf'^\s*\.sheet\[data-style="{key}"\]\s*$')
    for slot in SLOTS:
        stem = getattr(STYLES[key], slot)
        assert re.search(rf'--style-{slot}:\s*"ygc-{re.escape(stem)}"', body), (key, slot)


def slot_family(selector):
    [body] = css_rules(rf"^\s*{selector}\s*$")
    return re.search(r"font-family:\s*([^;]+);", body)[1], body


@pytest.mark.parametrize("selector, slot", [
    (r"\.sheet", "regular"),  # day numbers, weekdays, events, week numbers, credit, "20"
    (r"\.cell\.weekend \.n,\s*\.cell\.month span,\s*\.cell\.year b", "bold"),
    (r"\.sheet-title", "title"),
])
def test_preview_slots_map_as_the_pdf_does(selector, slot):
    family, body = slot_family(selector)
    assert family.startswith(f"var(--face-{slot}, var(--style-{slot})")
    # each face is one file at normal weight: never synthesise a bold
    assert re.search(r"font-weight:\s*normal", body)


def test_no_other_sheet_rule_sets_a_font_family_or_weight():
    css = re.sub(r"/\*.*?\*/", "", site_css(), flags=re.S)
    slot_selectors = (r"\.sheet", r"\.cell\.weekend \.n,\s*\.cell\.month span,\s*\.cell\.year b",
                      r"\.sheet-title")
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        selectors = selectors.strip()
        if any(re.fullmatch(s, selectors) for s in slot_selectors):
            continue
        if re.search(r"\.sheet|\.cell|\.grid", selectors):
            assert not re.search(r"font-family|font-weight", body), selectors


def test_web_font_families_are_the_ygc_faces_of_site_css():
    assert web_app.WEB_FONT_FAMILIES == {f.removeprefix("ygc-"): f for f in ygc_faces()}


def test_font_options_carry_the_family_of_a_bundled_woff2_only(monkeypatch):
    monkeypatch.setattr(web_app, "ALL_FONTS",
                        ["PT_Sans-Web-Regular", "PT_Sans-Web-Bold", "Dropped-In", "Dropped-Bold"])
    regular = web_app.generate_font_options()
    bold = web_app.generate_bold_font_options()
    assert ('<option value="PT_Sans-Web-Regular" data-family="ygc-PT_Sans-Web-Regular">'
            'PT_Sans-Web-Regular</option>') in regular
    assert ('<option value="PT_Sans-Web-Bold" data-family="ygc-PT_Sans-Web-Bold">'
            'PT_Sans-Web-Bold</option>') in bold
    assert '<option value="Dropped-In">Dropped-In</option>' in regular
    assert '<option value="Dropped-Bold">Dropped-Bold</option>' in bold
    assert regular.splitlines()[0] == web_app.STYLE_DEFAULT_OPTION
    assert "data-family" not in web_app.STYLE_DEFAULT_OPTION


def test_custom_fonts_hint_says_the_preview_uses_them(page):
    details = re.search(r'<details class="advanced">.*?</details>', page, re.S)[0]
    assert ('<p class="hint">Replace a face of the chosen style. '
            "The preview and the PDF both use it.</p>") in details
    assert "The preview keeps" not in page


def test_each_custom_font_select_has_a_hidden_no_preview_note(page):
    details = re.search(r'<details class="advanced">.*?</details>', page, re.S)[0]
    for name in ("font", "bold_font", "title_font"):
        assert (f'<p class="hint font-note" id="{name}-note" hidden>'
                "No preview for this font; the PDF will use it.</p>") in details


MENU_FONTS = ["Oswald-Bold", "Prata-Regular", "PT_Sans-Web-Bold", "PT_Sans-Web-Regular",
              "Some-Italic", "Unbounded-Black"]


def option_values(options_html):
    return re.findall(r'<option value="([^"]*)"', options_html)


def test_regular_menu_lists_fonts_without_bold_black_or_italic(monkeypatch):
    monkeypatch.setattr(web_app, "ALL_FONTS", MENU_FONTS)
    assert option_values(web_app.generate_font_options()) == [
        "", "Prata-Regular", "PT_Sans-Web-Regular"]


def test_bold_menu_lists_bold_and_black_fonts(monkeypatch):
    monkeypatch.setattr(web_app, "ALL_FONTS", MENU_FONTS)
    assert option_values(web_app.generate_bold_font_options()) == [
        "", "Oswald-Bold", "PT_Sans-Web-Bold", "Unbounded-Black"]


def test_title_menu_lists_every_offered_font(monkeypatch):
    monkeypatch.setattr(web_app, "ALL_FONTS", MENU_FONTS)
    assert option_values(web_app.generate_title_font_options()) == ["", *MENU_FONTS]


def test_page_uses_the_title_menu_for_the_title_select(client, monkeypatch):
    monkeypatch.setattr(web_app, "ALL_FONTS", MENU_FONTS)
    page = client.get("/").text
    title = re.search(r'<select id="title_font" name="title_font">(.*?)</select>', page, re.S)[1]
    assert option_values(title) == ["", *MENU_FONTS]


def test_font_options_escape_name_and_family(monkeypatch):
    monkeypatch.setattr(web_app, "ALL_FONTS", ['A"&x'])
    monkeypatch.setattr(web_app, "WEB_FONT_FAMILIES", {'A"&x': 'ygc-A"&x'})
    options = web_app.generate_font_options()
    assert '<option value="A&quot;&amp;x" data-family="ygc-A&quot;&amp;x">' in options
