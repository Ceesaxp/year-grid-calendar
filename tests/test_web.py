"""HTTP-level tests for the FastAPI front end (web/app.py)."""

import logging
import re

import pytest
from fastapi.testclient import TestClient

import web.app as web_app
from conftest import assert_security_headers


@pytest.fixture
def client():
    with TestClient(web_app.app) as c:
        yield c


def generate(client, **overrides):
    data = {"year": "2026", "title": "", "font": "Helvetica",
            "bold_font": "Helvetica-Bold", "title_font": "Helvetica-Bold"}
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
    assert '<script src="/static/app.js" defer>' in tags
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
        'attachment; filename="calendar_2027.pdf"'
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


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_should_not_expose_api_docs(client, path):
    response = client.get(path)
    assert response.status_code == 404
    assert_security_headers(response)
