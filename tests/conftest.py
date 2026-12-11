"""Shared fixtures and assertions for the tests."""

import os
from pathlib import Path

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


def font_registry_without_ttfs() -> dict:
    """A copy of ReportLab's font registry holding only the standard fonts.

    web.app registers the TTFs in fonts/ when it is imported (to check their
    coverage); a test that resets calendar_core's registration cache must not
    see those, or its fonts register under suffixed names ("-2").
    """
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    return {name: font for name, font in pdfmetrics._fonts.items()
            if not isinstance(font, TTFont)}


REPO_FONTS = Path(__file__).resolve().parent.parent / "fonts"


def bundled_ttf_stems() -> set[str]:
    """Every font file stem the bundled print styles use (see fonts/SHA256SUMS)."""
    from styles import STYLES
    return {getattr(s, slot) for s in STYLES.values() for slot in ("regular", "bold", "title")}


def bundled_fonts_dir() -> Path:
    """A dir holding every bundled TTF: the repo's fonts/, else $YGC_FONTS_DIR;
    skips the test if neither has them all."""
    stems = bundled_ttf_stems()
    for candidate in (REPO_FONTS, os.environ.get("YGC_FONTS_DIR")):
        if candidate and all((Path(candidate) / f"{s}.ttf").exists() for s in stems):
            return Path(candidate)
    pytest.skip("bundled TTFs not available: run fonts/download_fonts.sh "
                "or set YGC_FONTS_DIR to a directory containing them")


def use_font_dir(monkeypatch, font_dir: Path) -> Path:
    """Point font lookup at font_dir, with a fresh registration cache and a
    scratch copy of ReportLab's font registry."""
    from reportlab.pdfbase import pdfmetrics
    import calendar_core
    monkeypatch.setattr(calendar_core, "FONT_PATHS", [font_dir])
    monkeypatch.setattr(calendar_core, "_REGISTERED_FONTS", {})
    monkeypatch.setattr(pdfmetrics, "_fonts", font_registry_without_ttfs())
    return font_dir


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
