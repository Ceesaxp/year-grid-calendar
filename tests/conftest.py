"""Shared fixtures and assertions for the web tests."""

import anyio
import pytest

import web.app as web_app

EXPECTED_SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "strict-origin-when-cross-origin",
    "x-xss-protection": "0",
    "permissions-policy": "camera=(), microphone=(), geolocation=()",
    "content-security-policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
}


def assert_security_headers(response):
    for name, value in EXPECTED_SECURITY_HEADERS.items():
        assert response.headers.get(name) == value, f"{name} on {response.url}"


@pytest.fixture(autouse=True)
def fresh_rate_limiter(monkeypatch):
    """Limiters are module-global: give every test fresh ones (order-independent)."""
    limiter = web_app.SlidingWindowLimiter(
        max_requests=web_app.RATE_LIMIT_REQUESTS, window=web_app.RATE_LIMIT_WINDOW
    )
    monkeypatch.setattr(web_app, "rate_limiter", limiter)
    monkeypatch.setattr(
        web_app, "RENDER_LIMITER", anyio.CapacityLimiter(web_app.MAX_CONCURRENT_RENDERS)
    )
    return limiter
