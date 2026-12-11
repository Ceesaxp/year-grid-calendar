"""HTTP-level tests for the FastAPI front end (web/app.py)."""

import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import web.app as web_app
from conftest import (
    assert_security_headers,
    bundled_fonts_dir,
    bundled_ttf_stems,
    use_font_dir,
)


@pytest.fixture
def client():
    with TestClient(web_app.app) as c:
        yield c


def generate(client, **overrides):
    data = {"year": "2026", "title": "", "font": "", "bold_font": "", "title_font": ""}
    files = overrides.pop("files", None)
    data.update(overrides)
    return client.post("/generate", data=data, files=files)


# --- characterization -------------------------------------------------------


def test_should_serve_home_page(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "calendarForm" in response.text


def test_should_have_no_inline_executable_script_on_home_page(client):
    html = client.get("/").text
    tags = re.findall(r"<script\b[^>]*>", html, flags=re.IGNORECASE)
    assert f'<script src="/static/app.js?v={web_app.ASSET_VERSIONS["app.js"]}" defer>' in tags
    for tag in tags:
        assert "src=" in tag or 'type="application/ld+json"' in tag, tag
    assert not re.search(r"\son[a-z]+\s*=", html, flags=re.IGNORECASE)


def test_should_serve_client_script_with_security_headers(client):
    response = client.get("/static/app.js")
    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]
    assert "calendarForm" in response.text
    assert_security_headers(response)


def test_should_report_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_should_return_pdf_attachment_for_valid_form(client):
    response = generate(client, year="2027")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert response.headers["content-disposition"] == (
        'attachment; filename="calendar_2027_A1.pdf"'
    )


def test_should_reject_out_of_range_year(client):
    response = generate(client, year="1800")
    assert response.status_code == 400


def test_should_log_startup_banner_when_lifespan_runs(caplog):
    caplog.set_level(logging.INFO)
    with TestClient(web_app.app):
        pass
    assert any("ready to accept requests" in r.getMessage() for r in caplog.records)


# --- security headers -------------------------------------------------------

@pytest.mark.parametrize("path", ["/", "/health", "/static/favicon.ico", "/robots.txt"])
def test_should_set_security_headers_on_get(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert_security_headers(response)


def test_should_set_security_headers_on_404(client):
    response = client.get("/does-not-exist")
    assert response.status_code == 404
    assert_security_headers(response)


def test_should_set_security_headers_on_400(client):
    response = generate(client, year="1800")
    assert response.status_code == 400
    assert_security_headers(response)


def test_should_set_security_headers_on_generated_pdf(client):
    response = generate(client)
    assert response.status_code == 200
    assert_security_headers(response)


def test_should_not_set_hsts_over_http(client):
    assert "strict-transport-security" not in client.get("/health").headers


def test_should_answer_429_with_retry_after_detail_and_security_headers(
    client, monkeypatch
):
    monkeypatch.setattr(
        web_app, "rate_limiter", web_app.SlidingWindowLimiter(max_requests=1, window=60)
    )
    assert generate(client).status_code == 200
    response = generate(client)
    assert response.status_code == 429
    assert 1 <= int(response.headers["retry-after"]) <= 60
    assert "wait" in response.json()["detail"].lower()
    assert_security_headers(response)


def test_should_close_the_connection_after_429_so_the_body_is_not_read(
    client, monkeypatch
):
    monkeypatch.setattr(
        web_app, "rate_limiter", web_app.SlidingWindowLimiter(max_requests=1, window=60)
    )
    assert generate(client).status_code == 200
    response = generate(client)
    assert response.status_code == 429
    assert response.headers["connection"] == "close"


def test_should_not_rate_limit_other_paths(client, monkeypatch):
    monkeypatch.setattr(
        web_app, "rate_limiter", web_app.SlidingWindowLimiter(max_requests=1, window=60)
    )
    assert all(client.get("/health").status_code == 200 for _ in range(3))


def test_should_key_rate_limit_on_unknown_when_client_missing(fresh_rate_limiter):
    import anyio

    sent = []

    async def downstream(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    middleware = web_app.RateLimitMiddleware(downstream)
    scope = {"type": "http", "path": "/generate", "method": "POST", "headers": [],
             "client": None, "query_string": b""}
    anyio.run(middleware, scope, receive, send)
    assert sent[0]["status"] == 200
    assert fresh_rate_limiter.tracked_keys() == {"unknown"}


def test_should_read_int_settings_from_environment(monkeypatch):
    monkeypatch.setenv("YGC_TEST_SETTING", "42")
    assert web_app.env_int("YGC_TEST_SETTING", 7) == 42
    monkeypatch.delenv("YGC_TEST_SETTING")
    assert web_app.env_int("YGC_TEST_SETTING", 7) == 7


def test_should_set_hsts_over_https():
    with TestClient(web_app.app, base_url="https://testserver") as https_client:
        response = https_client.get("/health")
    assert response.headers["strict-transport-security"] == (
        "max-age=31536000; includeSubDomains"
    )


# --- style and paper ----------------------------------------------------------


@pytest.fixture
def captured(monkeypatch):
    calls = []

    def fake_render(output, year, title, events, options):
        calls.append(options)
        output.write(b"%PDF-fake")

    monkeypatch.setattr(web_app, "create_calendar_pdf", fake_render)
    return calls


def post(client, **data):
    return client.post("/generate", data={"year": "2027", **data})


def test_should_render_default_style_on_a1_when_only_year_posted(client, captured):
    response = post(client)
    assert response.status_code == 200
    (options,) = captured
    assert options.paper == "A1"
    assert options.fonts == web_app.setup_style("clear")
    assert response.headers["content-disposition"] == (
        'attachment; filename="calendar_2027_A1.pdf"'
    )


@pytest.mark.parametrize("style", ["clear", "compact", "classic", "modern", "neutral"])
def test_should_accept_each_named_style(client, captured, style):
    assert post(client, style=style).status_code == 200
    assert captured[0].fonts == web_app.setup_style(style)


def test_should_reject_unknown_style_with_fixed_message(client, captured):
    response = post(client, style="EVIL<b>STYLE-ZZQ")
    assert response.status_code == 400
    assert response.json()["detail"] == "Unknown style; choose one of the listed styles."
    assert "ZZQ" not in response.text
    assert captured == []


@pytest.mark.parametrize("paper", ["A1", "A2", "A3"])
def test_should_accept_each_paper_and_name_the_download_for_it(client, captured, paper):
    response = post(client, paper=paper)
    assert response.status_code == 200
    assert captured[0].paper == paper
    assert response.headers["content-disposition"] == (
        f'attachment; filename="calendar_2027_{paper}.pdf"'
    )


@pytest.mark.parametrize("paper", ["A4", "Letter", "a1", "A1 ", "../A1"])
def test_should_reject_unknown_paper_with_fixed_message(client, captured, paper):
    response = post(client, paper=paper)
    assert response.status_code == 400
    assert response.json()["detail"] == "Unknown paper size; choose A1, A2 or A3."
    assert captured == []


def test_should_treat_blank_custom_fonts_as_style_defaults(client, captured):
    response = post(client, style="classic", font="", bold_font="", title_font="")
    assert response.status_code == 200
    assert captured[0].fonts == web_app.setup_style("classic")


def test_custom_font_overrides_only_its_face(client, captured, monkeypatch):
    # a stand-in allowlist: Times-Bold needs no font file to register
    monkeypatch.setattr(web_app, "ALL_FONTS", ["Times-Bold"])
    response = post(client, style="classic", title_font="Times-Bold")
    assert response.status_code == 200
    style_fonts = web_app.setup_style("classic")
    assert captured[0].fonts.title == "Times-Bold"
    assert captured[0].fonts.regular == style_fonts.regular
    assert captured[0].fonts.bold == style_fonts.bold


def test_should_still_validate_custom_fonts_against_allowlist(client, captured):
    response = post(client, bold_font="../../etc/passwd")
    assert response.status_code == 400
    assert response.json()["detail"] == "Unknown bold font; choose one of the listed fonts."
    assert captured == []


def test_home_page_offers_style_and_paper_with_fonts_tucked_in_details(client):
    html = client.get("/").text
    values = re.findall(r'<input type="radio" name="style" value="([^"]*)"', html)
    assert values == ["clear", "compact", "classic", "modern", "neutral"]
    papers = re.findall(r'<input type="radio" name="paper" value="([^"]*)"', html)
    assert papers == ["A1", "A2", "A3"]
    details = re.search(r'<details class="advanced">.*?</details>', html, re.S)[0]
    assert "Custom fonts" in details
    for name in ("font", "bold_font", "title_font"):
        select = re.search(rf'<select id="{name}" name="{name}">(.*?)</select>', details, re.S)
        assert select, name
        first = re.search(r'<option value="([^"]*)"([^>]*)>', select[1])
        assert first[1] == "" and "selected" in first[2]


def test_home_page_form_has_an_events_textarea_next_to_the_file_input(client):
    html = client.get("/").text
    form = re.search(r'<form\b[^>]*id="calendarForm".*?</form>', html, re.S)[0]
    textarea = re.search(r'<textarea id="events_text" name="events_text"[^>]*>', form)
    assert textarea
    assert form.index('name="events_text"') < form.index('name="events_file"')
    events_format = re.search(r'<section id="events-format".*?</section>', html, re.S)[0]
    assert "28-30sep" in events_format  # the help shows the short range form


def test_home_page_shows_day_first_dates_and_mentions_month_first_ones(client):
    html = client.get("/").text
    events_format = re.search(r'<section id="events-format".*?</section>', html, re.S)[0]
    example = re.search(r"<pre><code>(.*?)</code></pre>", events_format, re.S)[1]
    assert example.startswith("01jan")  # the example shows DDmmm only
    assert not re.search(r"^[a-z]{3}\d{2}", example, re.M)
    assert "<code>jan05</code>" in events_format
    hint = re.search(r'<textarea id="events_text".*?<p class="hint">(.*?)</p>', html, re.S)[1]
    assert hint.index("05jan") < hint.index("jan05")


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_should_not_expose_api_docs(client, path):
    response = client.get(path)
    assert response.status_code == 404
    assert_security_headers(response)


# --- notes and week numbers ---------------------------------------------------


def test_should_default_to_ruled_notes_without_week_numbers(client, captured):
    assert post(client).status_code == 200
    assert captured[0].notes == "lines"
    assert captured[0].week_numbers is False


@pytest.mark.parametrize("notes", ["lines", "dots", "none"])
def test_should_pass_each_notes_mode_to_renderer(client, captured, notes):
    assert post(client, notes=notes).status_code == 200
    assert captured[0].notes == notes


def test_should_treat_blank_notes_as_the_default(client, captured):
    assert post(client, notes="").status_code == 200  # FastAPI: blank form value = absent
    assert captured[0].notes == "lines"


@pytest.mark.parametrize("notes", ["grid", "LINES", " lines", "<b>ZZQ"])
def test_should_reject_unknown_notes_mode_with_fixed_message(client, captured, notes):
    response = post(client, notes=notes)
    assert response.status_code == 400
    assert response.json()["detail"] == "Unknown notes style; choose lines, dots or none."
    assert "ZZQ" not in response.text
    assert captured == []


@pytest.mark.parametrize("value", ["on", "true", "1"])
def test_should_turn_week_numbers_on_for_checkbox_values(client, captured, value):
    assert post(client, week_numbers=value).status_code == 200
    assert captured[0].week_numbers is True


@pytest.mark.parametrize("value", ["", "off", "0", "false", "yes"])
def test_should_leave_week_numbers_off_for_other_values(client, captured, value):
    assert post(client, week_numbers=value).status_code == 200
    assert captured[0].week_numbers is False


# --- HEAD ---------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/robots.txt", "/sitemap.xml", "/health"])
def test_head_returns_get_status_and_headers_without_a_body(client, path):
    get = client.get(path)
    head = client.head(path)
    assert head.status_code == get.status_code == 200
    assert head.content == b""
    assert head.headers["content-type"] == get.headers["content-type"]
    assert head.headers["content-length"] == get.headers["content-length"]
    assert_security_headers(head)


# --- sitemap lastmod ------------------------------------------------------------

# 2026-03-04 23:30 UTC, which is already 2026-03-05 in UTC+1.
MTIME = 1772667000.0


def test_lastmod_is_the_utc_date_of_the_template_mtime_without_build_date():
    assert web_app.sitemap_lastmod(None, MTIME) == "2026-03-04"


def test_lastmod_prefers_a_valid_build_date():
    assert web_app.sitemap_lastmod("2026-12-11", MTIME) == "2026-12-11"


@pytest.mark.parametrize("bad", ["", "  ", "20261211", "2026-13-01", "2026-02-30",
                                 "2026-1-01", "2026-12-11\n", "<x>", "2026-12-11T00:00"])
def test_lastmod_ignores_an_invalid_build_date(bad):
    assert web_app.sitemap_lastmod(bad, MTIME) == "2026-03-04"


def test_sitemap_uses_build_date_from_environment(client, monkeypatch):
    monkeypatch.setenv("APP_BUILD_DATE", "2031-05-06")
    assert "<lastmod>2031-05-06</lastmod>" in client.get("/sitemap.xml").text


def test_sitemap_falls_back_to_template_mtime(client, monkeypatch):
    import datetime as dt
    monkeypatch.delenv("APP_BUILD_DATE", raising=False)
    mtime = web_app.INDEX_TEMPLATE_PATH.stat().st_mtime
    expected = dt.datetime.fromtimestamp(mtime, dt.timezone.utc).date().isoformat()
    assert f"<lastmod>{expected}</lastmod>" in client.get("/sitemap.xml").text


def test_sitemap_does_not_stat_the_template_per_request(client, monkeypatch, tmp_path):
    monkeypatch.delenv("APP_BUILD_DATE", raising=False)
    monkeypatch.setattr(web_app, "INDEX_TEMPLATE_PATH", tmp_path / "gone.html")
    response = client.get("/sitemap.xml")
    assert response.status_code == 200
    assert "<lastmod>" in response.text


# --- static caching -------------------------------------------------------------


def test_static_files_are_cached_for_a_day(client):
    for path in ("/static/app.js", "/static/og-image.png"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "public, max-age=86400", path
        assert_security_headers(response)


def run_cache_middleware(path, status, query=b""):
    import anyio
    sent = []

    async def downstream(scope, receive, send):
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "path": path, "method": "GET", "headers": [],
             "query_string": query}
    anyio.run(web_app.StaticCacheMiddleware(downstream), scope, receive, send)
    return dict(sent[0]["headers"]).get(b"cache-control")


@pytest.mark.parametrize("status", [200, 206, 304])
def test_web_fonts_are_cached_for_a_year_as_immutable(status):
    assert run_cache_middleware("/static/fonts/PT_Sans-Web-Regular.woff2", status) == (
        b"public, max-age=31536000, immutable")


@pytest.mark.parametrize("path", [
    "/static/fonts/../app.js",
    "/static/fonts/..%2fapp.js",
    "/static/fonts/..%2Fapp.js",
    "/static/fonts/%2e%2e/app.js",
])
def test_dot_dot_out_of_fonts_does_not_get_the_immutable_policy(path):
    assert run_cache_middleware(path, 200) == b"public, max-age=86400"


@pytest.mark.parametrize("path", ["/static/../web/app.py", "/static/..%2fapp.py"])
def test_dot_dot_out_of_static_gets_no_cache_control(path):
    assert run_cache_middleware(path, 200) is None


HASHED_ASSETS = ("app.js", "preview.js", "site.css")
YEAR_IMMUTABLE = b"public, max-age=31536000, immutable"
ONE_DAY = b"public, max-age=86400"


def current_hash(name):
    import hashlib
    data = (Path(web_app.STATIC_DIR) / name).read_bytes()
    return hashlib.sha256(data).hexdigest()[:10]


@pytest.mark.parametrize("name", HASHED_ASSETS)
@pytest.mark.parametrize("status", [200, 304])
def test_assets_asked_for_by_their_current_hash_are_immutable(name, status):
    query = f"v={current_hash(name)}".encode()
    assert run_cache_middleware(f"/static/{name}", status, query) == YEAR_IMMUTABLE


@pytest.mark.parametrize("name", HASHED_ASSETS)
@pytest.mark.parametrize("query", [b"", b"v=0123456789", b"v=", b"x=1"])
def test_assets_without_their_current_hash_keep_the_one_day_policy(name, query):
    assert run_cache_middleware(f"/static/{name}", 200, query) == ONE_DAY


def test_the_pages_asset_links_are_served_as_immutable(client):
    page = client.get("/").text
    links = re.findall(r'(?:src|href)="(/static/(?:app|preview)\.js\?v=[^"]+|'
                       r'/static/site\.css\?v=[^"]+)"', page)
    assert len(links) == 3
    for link in links:
        response = client.get(link)
        assert response.status_code == 200
        assert response.headers["cache-control"] == YEAR_IMMUTABLE.decode(), link


def test_a_hash_only_makes_its_own_file_immutable():
    query = f"v={current_hash('app.js')}".encode()
    assert run_cache_middleware("/static/preview.js", 200, query) == ONE_DAY
    assert run_cache_middleware("/static/og-image.png", 200, query) == ONE_DAY


@pytest.mark.parametrize("path", ["/static/fonts/../app.js", "/static/fonts/..%2fapp.js",
                                  "/static/./app.js", "/static//app.js"])
def test_unnormalised_asset_paths_never_get_the_immutable_policy(path):
    query = f"v={current_hash('app.js')}".encode()
    assert run_cache_middleware(path, 200, query) == ONE_DAY


ONE_WEEK = b"public, max-age=604800"


def test_year_named_og_images_are_cached_for_a_week():
    assert run_cache_middleware("/static/og-image-2031.png", 200) == ONE_WEEK
    assert run_cache_middleware("/static/og-image-2031.png", 304) == ONE_WEEK


def test_the_generic_og_image_keeps_the_one_day_policy():
    assert run_cache_middleware("/static/og-image.png", 200) == ONE_DAY


@pytest.mark.parametrize("path", ["/static/og-image-31.png", "/static/og-image-2031.png.bak",
                                  "/static/fonts/../og-image-2031.png",
                                  "/static/./og-image-2031.png", "/static//og-image-2031.png",
                                  "/static/x/og-image-2031.png"])
def test_only_the_plain_year_og_image_path_gets_the_week_policy(path):
    assert run_cache_middleware(path, 200) == ONE_DAY


def test_a_missing_year_og_image_is_not_cached():
    assert run_cache_middleware("/static/og-image-2031.png", 404) is None


def test_a_missing_asset_with_a_hash_is_not_cached():
    query = f"v={current_hash('app.js')}".encode()
    assert run_cache_middleware("/static/app.js", 404, query) is None


def test_missing_static_files_are_not_cached():
    assert run_cache_middleware("/static/fonts/nope.woff2", 404) is None
    assert run_cache_middleware("/static/nope.js", 404) is None


def test_registers_the_woff2_media_type_missing_from_slim_images(monkeypatch):
    import mimetypes
    # A db built from Python's defaults only, as in the alpine and slim images
    # that have no /etc/mime.types.
    monkeypatch.setattr(mimetypes, "_db", mimetypes.MimeTypes())
    assert mimetypes.guess_type("a.woff2")[0] is None
    web_app.register_media_types()
    assert mimetypes.guess_type("a.woff2")[0] == "font/woff2"


@pytest.mark.parametrize("path", ["/", "/health", "/sitemap.xml", "/staticx/a.js"])
def test_pages_outside_static_get_no_cache_control_from_the_middleware(path):
    assert run_cache_middleware(path, 200) is None


# --- the fonts on offer: bundled TTFs covering REQUIRED_CHARS ----------------------

@pytest.fixture
def font_dir(monkeypatch, tmp_path):
    """Font lookup over a tmp_path dir of symlinks to the bundled TTFs; skip if absent."""
    source = bundled_fonts_dir()
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    for stem in bundled_ttf_stems():
        (fonts / f"{stem}.ttf").symlink_to(source / f"{stem}.ttf")
    return use_font_dir(monkeypatch, fonts)


def test_bundled_font_names_skip_dotfiles(tmp_path):
    for name in ("Real-Regular.ttf", "._Real-Regular.ttf", ".Hidden.ttf", "notes.txt"):
        (tmp_path / name).write_bytes(b"")
    assert web_app.bundled_font_names(tmp_path) == ["Real-Regular"]


def test_bundled_font_names_of_a_missing_dir_are_empty(tmp_path):
    assert web_app.bundled_font_names(tmp_path / "absent") == []


def test_offered_fonts_are_the_bundled_ttfs_covering_the_required_chars(font_dir):
    stems = sorted(p.stem for p in font_dir.glob("*.ttf"))
    offered = web_app.offered_fonts(stems)
    assert "Prata-Regular" not in offered
    for stem in ("PT_Sans-Web-Regular", "PT_Sans-Web-Bold", "SourceSerif4-Regular",
                 "SourceSerif4-Bold", "Oswald-Bold", "Unbounded-Black",
                 "NotoSans-Regular", "IBMPlexSans-Regular", "IBMPlexSansCondensed-Bold"):
        assert stem in offered, stem
    assert offered == sorted(set(stems) - {"Prata-Regular"})


def test_an_extra_ttf_lacking_coverage_is_not_offered(font_dir):
    (font_dir / "Extra-Regular.ttf").symlink_to((font_dir / "Prata-Regular.ttf").resolve())
    (font_dir / "Wide-Regular.ttf").symlink_to((font_dir / "NotoSans-Regular.ttf").resolve())
    assert web_app.offered_fonts(["Extra-Regular", "Wide-Regular"]) == ["Wide-Regular"]


def test_unreadable_ttfs_are_not_offered_and_do_not_break_the_scan(font_dir):
    (font_dir / "Empty-Regular.ttf").write_bytes(b"")
    (font_dir / "Noise-Regular.ttf").write_bytes(bytes(range(256)) * 64)
    assert web_app.offered_fonts(["Empty-Regular", "Noise-Regular", "NotoSans-Regular"]) == [
        "NotoSans-Regular"]
    assert web_app.offered_fonts(web_app.bundled_font_names(font_dir)) == sorted(
        bundled_ttf_stems() - {"Prata-Regular"})


def test_real_offered_fonts_override_the_style_faces_they_replace(
        font_dir, client, captured, monkeypatch):
    monkeypatch.setattr(web_app, "ALL_FONTS",
                        web_app.offered_fonts(web_app.bundled_font_names(font_dir)))
    response = post(client, style="clear", title_font="Oswald-Bold", font="SourceSerif4-Regular")
    assert response.status_code == 200
    (options,) = captured
    assert options.fonts.title == "Oswald-Bold"
    assert options.fonts.regular == "SourceSerif4-Regular"
    assert options.fonts.bold == web_app.setup_style("clear").bold


def _custom_font_values(html: str, select_id: str) -> list[str]:
    body = re.search(rf'<select id="{select_id}"[^>]*>(.*?)</select>', html, re.S).group(1)
    return [v for v in re.findall(r'value="([^"]*)"', body) if v]


def test_fonts_dir_with_only_prata_shows_the_notice_and_empty_menus(
        monkeypatch, tmp_path, client):
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    (fonts / "Prata-Regular.ttf").symlink_to(bundled_fonts_dir() / "Prata-Regular.ttf")
    use_font_dir(monkeypatch, fonts)
    names = web_app.bundled_font_names(fonts)
    monkeypatch.setattr(web_app, "BUNDLED_FONTS", names)
    monkeypatch.setattr(web_app, "ALL_FONTS", web_app.offered_fonts(names))
    html = client.get("/").text
    for select_id in ("font", "bold_font", "title_font"):
        assert _custom_font_values(html, select_id) == [], select_id
    assert web_app.FONT_NOTICE in html


def test_font_notice_holds_when_only_fonts_lacking_coverage_are_present():
    text = web_app.FONT_NOTICE
    assert "bundled fonts are not installed" not in text
    assert "No font with full Latin and Cyrillic coverage is installed" in text
    assert "<code>./fonts/download_fonts.sh</code>" in text
    assert "falls back to Helvetica" not in text  # a style may still use Prata


def test_offered_fonts_hide_the_notice(client, monkeypatch):
    monkeypatch.setattr(web_app, "ALL_FONTS", ["NotoSans-Regular"])
    assert web_app.FONT_NOTICE not in client.get("/").text


def test_standard_pdf_fonts_are_never_offered():
    assert web_app.offered_fonts(["Helvetica", "Helvetica-Bold", "Times-Bold", "Courier"]) == []
    assert not {"Helvetica", "Helvetica-Bold", "Times-Roman", "Courier"} & set(web_app.ALL_FONTS)


def test_home_page_does_not_offer_helvetica(client):
    html = client.get("/").text
    assert 'value="Helvetica' not in html and 'value="Times' not in html
    assert 'value="Courier' not in html


@pytest.mark.parametrize("field, label", [("font", "regular font"), ("bold_font", "bold font"),
                                          ("title_font", "title font")])
def test_a_removed_standard_font_is_refused_with_the_fixed_message(client, captured, field, label):
    response = post(client, **{field: "Helvetica-Bold" if field != "font" else "Helvetica"})
    assert response.status_code == 400
    assert response.json()["detail"] == f"Unknown {label}; choose one of the listed fonts."
    assert captured == []


def test_health_counts_the_offered_fonts(client, monkeypatch):
    monkeypatch.setattr(web_app, "ALL_FONTS", ["NotoSans-Regular", "NotoSans-Bold"])
    assert client.get("/health").json()["total_fonts"] == 2
