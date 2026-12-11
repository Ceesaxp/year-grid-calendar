"""FastAPI web application for year grid calendar generator."""

import html
import io
import logging
import math
import os
import sys
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import anyio
import anyio.to_thread
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Configure logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# Add src directory to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from calendar_core import (
    MAX_EVENT_LINES,
    MAX_EVENTS_PER_DAY,
    PAPER_SIZES,
    Events,
    RenderOptions,
    create_calendar_pdf,
    parse_events_text,
    setup_style,
    with_font_overrides,
)
from styles import DEFAULT_STYLE, STYLES


def log_startup_banner() -> None:
    """Log operational facts when the application starts."""
    logger.info("=" * 60)
    logger.info("Year Grid Calendar Generator - Web Service Starting")
    logger.info("=" * 60)
    logger.info(f"Bundled fonts available: {len(BUNDLED_FONTS)}")
    logger.info(f"Total fonts available: {len(ALL_FONTS)}")
    logger.info("Server is ready to accept requests")
    logger.info("=" * 60)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log_startup_banner()
    yield


# No /docs, /redoc or /openapi.json: they are not needed publicly and their
# CDN/inline scripts would be blocked by the Content-Security-Policy anyway.
app = FastAPI(
    title="Year Grid Calendar Generator",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

# Mount static files
STATIC_DIR = Path(__file__).parent / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# Get available fonts
FONTS_DIR = Path(__file__).parent.parent / "fonts"
BUNDLED_FONTS = []

if FONTS_DIR.exists():
    for font_file in FONTS_DIR.glob("*.ttf"):
        font_name = font_file.stem
        BUNDLED_FONTS.append(font_name)

# Standard PDF fonts
STANDARD_FONTS = [
    "Helvetica",
    "Helvetica-Bold",
    "Courier",
    "Courier-Bold",
    "Times-Roman",
    "Times-Bold",
]

ALL_FONTS = sorted(set(STANDARD_FONTS + BUNDLED_FONTS))

# Base URL configuration (set via environment variable or default)
BASE_URL = os.getenv("BASE_URL", "https://yeargridcalendar.com")


def env_int(name: str, default: int) -> int:
    """Read a positive integer setting from the environment."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    value = int(raw)
    if value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


# Validation constants
MAX_TITLE_LENGTH = 200
MAX_FILE_SIZE = 1024 * 1024  # 1MB
# Whole-request cap: the events file plus room for the other form fields and
# multipart framing. Enforced before Starlette parses or spools the body.
MAX_REQUEST_BYTES = env_int("MAX_REQUEST_BYTES", MAX_FILE_SIZE + 64 * 1024)
ALLOWED_FONTS = set(ALL_FONTS)  # Will be updated after font discovery
MIN_YEAR = 1900
MAX_YEAR = 2200

# Render concurrency: PDF rendering is CPU-bound and runs in worker threads;
# this caps how many run at once so a burst cannot exhaust the CPU/threadpool.
MAX_CONCURRENT_RENDERS = env_int("MAX_CONCURRENT_RENDERS", 2)
RENDER_LIMITER = anyio.CapacityLimiter(MAX_CONCURRENT_RENDERS)
# Requests allowed to wait for a render slot; beyond this the server says 503.
MAX_QUEUED_RENDERS = env_int("MAX_QUEUED_RENDERS", 8)
# Requests rendering or waiting to render. Only touched on the event loop
# thread, with no await between check and update, so no lock is needed.
renders_pending = 0

# Rate limiting
RATE_LIMIT_REQUESTS = env_int("RATE_LIMIT_REQUESTS", 10)  # Max requests
RATE_LIMIT_WINDOW = env_int("RATE_LIMIT_WINDOW", 60)  # Per this many seconds
RATE_LIMIT_MAX_TRACKED_IPS = env_int("RATE_LIMIT_MAX_TRACKED_IPS", 10_000)


class SlidingWindowLimiter:
    """Per-key sliding-window request counter with bounded memory.

    Pure: the caller supplies the time, so it is testable with a fake clock.
    Keys are kept ordered by their most recent accepted hit, so expired keys
    and the least recently active keys are always at the front.
    """

    def __init__(self, max_requests: int, window: float, max_tracked: int = 10_000):
        self.max_requests = max_requests
        self.window = window
        self.max_tracked = max_tracked
        self._hits: dict[str, deque[float]] = {}

    def hit(self, key: str, now: float) -> bool:
        """Record a request for key at time now; return False if over the limit."""
        self._purge_expired(now)
        hits = self._hits.get(key)
        if hits is not None:
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.max_requests:
                return False
        hits = self._hits.pop(key, None) or deque()
        hits.append(now)
        self._hits[key] = hits
        self._evict_over_cap()
        return True

    def retry_after(self, key: str, now: float) -> int:
        """Whole seconds until key's oldest hit leaves the window (at least 1)."""
        hits = self._hits.get(key)
        if not hits:
            return 1
        return max(1, math.ceil(hits[0] + self.window - now))

    def tracked_keys(self) -> set[str]:
        return set(self._hits)

    def _purge_expired(self, now: float) -> None:
        while self._hits:
            oldest_key = next(iter(self._hits))
            if now - self._hits[oldest_key][-1] < self.window:
                break
            del self._hits[oldest_key]

    def _evict_over_cap(self) -> None:
        while len(self._hits) > self.max_tracked:
            del self._hits[next(iter(self._hits))]


rate_limiter = SlidingWindowLimiter(
    RATE_LIMIT_REQUESTS, RATE_LIMIT_WINDOW, RATE_LIMIT_MAX_TRACKED_IPS
)


class RateLimitMiddleware:
    """Pure ASGI middleware rate limiting POST /generate per client address.

    The key is the ASGI client host, which uvicorn rewrites from the proxy's
    forwarding headers when FORWARDED_ALLOW_IPS trusts that proxy.
    """

    def __init__(self, app: ASGIApp, path: str = "/generate"):
        self.app = app
        self.path = path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] != self.path:
            await self.app(scope, receive, send)
            return

        client = scope.get("client")
        key = client[0] if client else "unknown"
        now = time.monotonic()
        if not rate_limiter.hit(key, now):
            logger.warning("Rate limit exceeded for %s", key)
            response = JSONResponse(
                {"detail": "Too many requests. Please wait a minute before "
                           "generating another calendar."},
                status_code=429,
                headers={"Retry-After": str(rate_limiter.retry_after(key, now))},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


class _BodyTooLarge(Exception):
    """Raised from the wrapped receive() once the request body exceeds the cap.

    It rarely reaches MaxBodySizeMiddleware unchanged: FastAPI's routing catches
    any exception raised while parsing the body and re-raises it as
    HTTPException(400). That 400 response is dropped by guarded_send, because
    the 413 has already been sent by then.
    """


class MaxBodySizeMiddleware:
    """Pure ASGI middleware capping request body size without buffering it.

    A declared Content-Length over the cap is refused before the app runs.
    Otherwise (e.g. chunked uploads) bytes are counted as the app reads them,
    and the request is answered with 413 as soon as the cap is crossed.
    """

    def __init__(self, app: ASGIApp, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = Headers(scope=scope).get("content-length")
        if declared is not None:
            try:
                declared_bytes = int(declared)
            except ValueError:
                await self._reply(scope, receive, send, 400, "Invalid Content-Length")
                return
            if declared_bytes > self.max_bytes:
                await self._reply_too_large(scope, receive, send)
                return

        received = 0
        response_started = False
        rejected = False

        async def counting_receive() -> Message:
            nonlocal received, rejected
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    # Current endpoints read the whole body before responding,
                    # so the response has not started yet here. A future
                    # streaming endpoint could already have started it; then a
                    # 413 is impossible and we can only abort the request.
                    if not response_started:
                        rejected = True
                        await self._reply_too_large(scope, receive, send)
                    raise _BodyTooLarge()
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            if rejected:
                return  # our 413 has been sent; drop whatever the app answers
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, guarded_send)
        except _BodyTooLarge:
            pass
        except Exception:
            if not rejected:
                raise

    async def _reply_too_large(self, scope: Scope, receive: Receive, send: Send) -> None:
        # "Connection: close" makes the server drop the connection after the
        # 413 instead of reading (and discarding) the rest of an endless body.
        await self._reply(
            scope, receive, send, 413,
            f"Request too large (max {self.max_bytes // 1024} KB)",
            headers={"Connection": "close"},
        )

    @staticmethod
    async def _reply(
        scope: Scope, receive: Receive, send: Send, status: int, detail: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        response = JSONResponse({"detail": detail}, status_code=status, headers=headers)
        await response(scope, receive, send)


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-XSS-Protection": "0",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
}
HSTS_HEADER = "max-age=31536000; includeSubDomains"


class SecurityHeadersMiddleware:
    """Pure ASGI middleware adding security headers to every HTTP response."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_https = scope.get("scheme") == "https"

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers[name] = value
                if is_https:
                    headers["Strict-Transport-Security"] = HSTS_HEADER
            await send(message)

        await self.app(scope, receive, send_with_headers)


# Add middleware: the last added is the outermost, so security headers wrap
# every response produced by the inner middleware (429, 413) and the app.
app.add_middleware(MaxBodySizeMiddleware, max_bytes=MAX_REQUEST_BYTES)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)


def sanitize_title(title: str) -> str:
    """Sanitize title input to prevent injection and ensure safe display.

    Args:
        title: Raw title input from user

    Returns:
        Sanitized title string

    Raises:
        HTTPException: If title is invalid
    """
    if not title:
        return ""

    # Remove leading/trailing whitespace
    title = title.strip()

    # Check length
    if len(title) > MAX_TITLE_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Title too long (max {MAX_TITLE_LENGTH} characters)",
        )

    # Remove control characters except newlines and tabs
    title = "".join(char for char in title if char.isprintable() or char in "\n\t")

    # Remove any null bytes
    title = title.replace("\x00", "")

    # Limit to single line (remove newlines/tabs for title)
    title = " ".join(title.split())

    # Check for potential script injection patterns
    dangerous_patterns = ["<script", "javascript:", "onerror=", "onclick="]
    title_lower = title.lower()
    for pattern in dangerous_patterns:
        if pattern in title_lower:
            raise HTTPException(
                status_code=400, detail="Title contains potentially unsafe content"
            )

    return title


def validate_year(year: int) -> int:
    """Validate year input.

    Args:
        year: Year value from user

    Returns:
        Validated year

    Raises:
        HTTPException: If year is invalid
    """
    if not isinstance(year, int):
        raise HTTPException(status_code=400, detail="Year must be an integer")

    if year < MIN_YEAR or year > MAX_YEAR:
        raise HTTPException(
            status_code=400, detail=f"Year must be between {MIN_YEAR} and {MAX_YEAR}"
        )

    return year


def validate_font(font_name: str, font_type: str = "font") -> str:
    """Validate font name input.

    Args:
        font_name: Font name from user
        font_type: Type of font (for error messages)

    Returns:
        Validated font name

    Raises:
        HTTPException: If font is invalid
    """
    if not font_name or not isinstance(font_name, str):
        raise HTTPException(status_code=400, detail=f"Invalid {font_type} name")

    # Remove any path traversal attempts
    font_name = os.path.basename(font_name)

    # Check against allowed fonts
    if font_name not in ALL_FONTS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown {font_type}; choose one of the listed fonts.",
        )

    return font_name


@dataclass(frozen=True)
class FontOverrides:
    """Custom fonts replacing a style's faces; None keeps the style's face."""

    regular: str | None = None
    bold: str | None = None
    title: str | None = None


def validate_optional_font(font_name: str, font_type: str) -> str | None:
    """A custom font override: None when left blank, else an allowed font name."""
    if not font_name:
        return None
    return validate_font(font_name, font_type)


def validate_style(style: str) -> str:
    """Return style if it names a print style; 400 with a fixed message otherwise."""
    if style not in STYLES:
        raise HTTPException(
            status_code=400, detail="Unknown style; choose one of the listed styles."
        )
    return style


def validate_paper(paper: str) -> str:
    """Return paper if it is a supported size; 400 with a fixed message otherwise."""
    if paper not in PAPER_SIZES:
        raise HTTPException(
            status_code=400, detail="Unknown paper size; choose A1, A2 or A3."
        )
    return paper


def validate_events_file(file: UploadFile) -> None:
    """Validate uploaded events file.

    Args:
        file: Uploaded file object

    Raises:
        HTTPException: If file is invalid
    """
    if not file.filename:
        return

    # Check file extension
    if not file.filename.endswith(".txt"):
        raise HTTPException(status_code=400, detail="Events file must be a .txt file")

    # Check filename for path traversal
    safe_filename = os.path.basename(file.filename)
    if safe_filename != file.filename:
        raise HTTPException(status_code=400, detail="Invalid filename")

    # Check for suspicious filenames
    if ".." in file.filename or "/" in file.filename or "\\" in file.filename:
        raise HTTPException(status_code=400, detail="Invalid filename")

    # File size will be checked during read


def validate_events_text(text: str) -> None:
    """Refuse events typed in the form whose UTF-8 size exceeds MAX_FILE_SIZE."""
    if len(text.encode("utf-8")) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=400,
            detail=f"Events text too large (max {MAX_FILE_SIZE // 1024}KB)",
        )


STYLE_DEFAULT_OPTION = '<option value="" selected>Style default</option>'


def generate_style_options(selected: str = DEFAULT_STYLE) -> str:
    """HTML options for the print style select: label and a one-line description."""
    return "\n".join(
        f'<option value="{s.key}"{" selected" if s.key == selected else ""}>'
        f"{html.escape(s.label)}: {html.escape(s.description)}</option>"
        for s in STYLES.values()
    )


def generate_paper_options(selected: str = "A1") -> str:
    """HTML options for the paper size select."""
    return "\n".join(
        f'<option value="{p}"{" selected" if p == selected else ""}>{p}</option>'
        for p in PAPER_SIZES
    )


def generate_font_options(selected=None):
    """Generate HTML options for a custom regular font select."""
    options = [STYLE_DEFAULT_OPTION]

    # Group fonts by family
    regular_fonts = [f for f in ALL_FONTS if "Bold" not in f and "Italic" not in f]

    for font in regular_fonts:
        sel = " selected" if font == selected else ""
        options.append(f'<option value="{font}"{sel}>{font}</option>')

    return "\n".join(options)


def generate_bold_font_options(selected=None):
    """Generate HTML options for a custom bold or title font select."""
    options = [STYLE_DEFAULT_OPTION]

    # Prefer bold variants
    bold_fonts = [f for f in ALL_FONTS if "Bold" in f]
    if not bold_fonts:
        bold_fonts = [f for f in ALL_FONTS if "Bold" not in f and "Italic" not in f]

    for font in bold_fonts:
        sel = " selected" if font == selected else ""
        options.append(f'<option value="{font}"{sel}>{font}</option>')

    return "\n".join(options)


@app.get("/", response_class=HTMLResponse)
async def home():
    """Serve the main page with calendar generation form.

    This page is SEO-optimized with:
    - Meta tags for search engines (description, keywords, canonical)
    - Open Graph tags for Facebook/LinkedIn sharing
    - Twitter Card tags for Twitter sharing
    - JSON-LD structured data for rich search results
    - Semantic HTML (header, main, footer) for accessibility

    See SEO_IMPROVEMENTS.md for complete documentation.
    """

    style_options = generate_style_options()
    paper_options = generate_paper_options()
    regular_options = generate_font_options()
    bold_options = generate_bold_font_options()
    title_options = generate_bold_font_options()

    return f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Year Grid Calendar Generator - Create Custom Printable Yearly Calendars</title>

        <!-- SEO Meta Tags -->
        <meta name="description" content="Free online year grid calendar generator. Create beautiful A1-sized printable yearly calendars in PDF format with custom fonts, titles, and events. Perfect for wall calendars and planning.">
        <meta name="keywords" content="calendar generator, yearly calendar, printable calendar, PDF calendar, wall calendar, A1 calendar, custom calendar, year planner, 2024 calendar, 2025 calendar, 2026 calendar">
        <meta name="author" content="Year Grid Calendar Generator">
        <meta name="robots" content="index, follow">
        <link rel="canonical" href="{BASE_URL}/">

        <!-- Open Graph / Facebook -->
        <meta property="og:type" content="website">
        <meta property="og:url" content="{BASE_URL}/">
        <meta property="og:title" content="Year Grid Calendar Generator - Create Custom Printable Yearly Calendars">
        <meta property="og:description" content="Free online year grid calendar generator. Create beautiful A1-sized printable yearly calendars in PDF format with custom fonts, titles, and events.">
        <meta property="og:image" content="{BASE_URL}/static/android-chrome-512x512.png">
        <meta property="og:site_name" content="Year Grid Calendar Generator">

        <!-- Twitter Card -->
        <meta name="twitter:card" content="summary_large_image">
        <meta name="twitter:url" content="{BASE_URL}/">
        <meta name="twitter:title" content="Year Grid Calendar Generator - Create Custom Printable Yearly Calendars">
        <meta name="twitter:description" content="Free online year grid calendar generator. Create beautiful A1-sized printable yearly calendars in PDF format with custom fonts, titles, and events.">
        <meta name="twitter:image" content="{BASE_URL}/static/android-chrome-512x512.png">

        <!-- JSON-LD Structured Data -->
        <script type="application/ld+json">
        {{
          "@context": "https://schema.org",
          "@type": "WebApplication",
          "name": "Year Grid Calendar Generator",
          "url": "{BASE_URL}/",
          "description": "Free online year grid calendar generator for creating beautiful A1-sized printable yearly calendars in PDF format",
          "applicationCategory": "UtilityApplication",
          "operatingSystem": "Any",
          "offers": {{
            "@type": "Offer",
            "price": "0",
            "priceCurrency": "USD"
          }},
          "featureList": [
            "Generate yearly calendars in PDF format",
            "A1 size printable calendars",
            "Custom fonts support",
            "Add custom events and holidays",
            "Unicode and Cyrillic support",
            "Free to use"
          ]
        }}
        </script>

        <!-- Favicons -->
        <link rel="icon" type="image/png" sizes="32x32" href="/static/favicon-32x32.png">
        <link rel="icon" type="image/png" sizes="96x96" href="/static/favicon-96x96.png">
        <link rel="icon" type="image/png" sizes="16x16" href="/static/favicon-16x16.png">
        <link rel="shortcut icon" href="/static/favicon.ico">

        <!-- Apple Touch Icons -->
        <link rel="apple-touch-icon" sizes="180x180" href="/static/apple-touch-icon.png">
        <link rel="apple-touch-icon-precomposed" href="/static/apple-touch-icon-precomposed.png">

        <!-- Android Chrome Icons -->
        <link rel="icon" type="image/png" sizes="192x192" href="/static/android-chrome-192x192.png">
        <link rel="icon" type="image/png" sizes="512x512" href="/static/android-chrome-512x512.png">

        <!-- PWA Meta Tags -->
        <meta name="theme-color" content="#667eea">
        <meta name="apple-mobile-web-app-capable" content="yes">
        <meta name="apple-mobile-web-app-status-bar-style" content="default">
        <meta name="apple-mobile-web-app-title" content="Year Grid Calendar">
        <link rel="manifest" href="/static/manifest.json">
        <style>
            * {{ margin: 0; padding: 0; box-sizing: border-box; }}
            body {{
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                min-height: 100vh;
                display: flex;
                align-items: center;
                justify-content: center;
                padding: 20px;
            }}
            .container {{
                background: white;
                border-radius: 16px;
                box-shadow: 0 20px 60px rgba(0,0,0,0.3);
                padding: 40px;
                max-width: 600px;
                width: 100%;
            }}
            h1 {{
                color: #333;
                margin-bottom: 10px;
                font-size: 2em;
            }}
            .subtitle {{
                color: #666;
                margin-bottom: 30px;
                font-size: 0.95em;
            }}
            .form-group {{
                margin-bottom: 20px;
            }}
            label {{
                display: block;
                margin-bottom: 8px;
                color: #444;
                font-weight: 500;
                font-size: 0.9em;
            }}
            input[type="number"],
            input[type="text"],
            input[type="file"],
            textarea,
            select {{
                width: 100%;
                padding: 12px;
                border: 2px solid #e0e0e0;
                border-radius: 8px;
                font-size: 1em;
                transition: border-color 0.3s;
            }}
            textarea {{
                font-family: monospace;
                resize: vertical;
            }}
            input:focus, select:focus, textarea:focus {{
                outline: none;
                border-color: #667eea;
            }}
            .file-input-wrapper {{
                position: relative;
                overflow: hidden;
            }}
            input[type="file"] {{
                cursor: pointer;
            }}
            button {{
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                color: white;
                border: none;
                padding: 14px 32px;
                font-size: 1.1em;
                border-radius: 8px;
                cursor: pointer;
                width: 100%;
                font-weight: 600;
                transition: transform 0.2s, box-shadow 0.2s;
            }}
            button:hover {{
                transform: translateY(-2px);
                box-shadow: 0 10px 20px rgba(102, 126, 234, 0.4);
            }}
            button:active {{
                transform: translateY(0);
            }}
            button:disabled {{
                opacity: 0.7;
                cursor: not-allowed;
                transform: none;
            }}
            .info {{
                background: #f0f4ff;
                border-left: 4px solid #667eea;
                padding: 15px;
                margin-top: 20px;
                border-radius: 4px;
                font-size: 0.85em;
                color: #555;
            }}
            .info strong {{ color: #333; }}
            .spinner {{
                display: none;
                border: 3px solid #f3f3f3;
                border-top: 3px solid #667eea;
                border-radius: 50%;
                width: 24px;
                height: 24px;
                animation: spin 1s linear infinite;
                margin: 10px auto 0;
            }}
            @keyframes spin {{
                0% {{ transform: rotate(0deg); }}
                100% {{ transform: rotate(360deg); }}
            }}
            .loading button {{ opacity: 0.7; pointer-events: none; }}
            .loading .spinner {{ display: block; }}
            .font-notice {{
                background: #fff3cd;
                border-left: 4px solid #ffc107;
                padding: 12px;
                margin-bottom: 20px;
                border-radius: 4px;
                font-size: 0.85em;
                color: #856404;
            }}
            .font-notice a {{
                color: #856404;
                font-weight: 600;
                text-decoration: underline;
            }}
        </style>
    </head>
    <body>
        <div class="container">
            <header>
                <h1>📅 Year Grid Calendar</h1>
                <p class="subtitle">Generate a beautiful A1-sized yearly calendar PDF</p>
            </header>

            {f'<div class="font-notice">💡 For best results and Unicode support, download fonts: <code>./fonts/download_fonts.sh</code></div>' if len(BUNDLED_FONTS) == 0 else ''}

            <main>
            <form id="calendarForm" method="post" enctype="multipart/form-data" aria-label="Calendar generation form">
                <div class="form-group">
                    <label for="year">Year</label>
                    <input type="number" id="year" name="year" value="2026" min="2000" max="2100" required>
                </div>

                <div class="form-group">
                    <label for="title">Title (optional)</label>
                    <input type="text" id="title" name="title" placeholder="Leave empty to use year as title">
                </div>

                <div class="form-group">
                    <label for="style">Style</label>
                    <select id="style" name="style">
                        {style_options}
                    </select>
                </div>

                <div class="form-group">
                    <label for="paper">Paper</label>
                    <select id="paper" name="paper">
                        {paper_options}
                    </select>
                </div>

                <details class="form-group">
                    <summary>Advanced: Custom fonts</summary>

                    <div class="form-group">
                        <label for="font">Regular Font</label>
                        <select id="font" name="font">
                            {regular_options}
                        </select>
                    </div>

                    <div class="form-group">
                        <label for="bold_font">Bold Font</label>
                        <select id="bold_font" name="bold_font">
                            {bold_options}
                        </select>
                    </div>

                    <div class="form-group">
                        <label for="title_font">Title Font</label>
                        <select id="title_font" name="title_font">
                            {title_options}
                        </select>
                    </div>
                </details>

                <div class="form-group">
                    <label for="events_text">Events (optional)</label>
                    <textarea id="events_text" name="events_text" rows="5" placeholder="01jan  New Year&#10;10-24jul  Vacation"></textarea>
                </div>

                <div class="form-group">
                    <label for="events_file">Events File (optional)</label>
                    <input type="file" id="events_file" name="events_file" accept=".txt">
                </div>

                <button type="submit" id="submitBtn">Generate Calendar PDF</button>
                <div class="spinner"></div>

                <div class="info">
                    <strong>Events format</strong> (typed above, in a file, or both):<br>
                    <code>01jan  New Year<br>01jan  Brunch<br>10jul-24jul  Vacation<br>28-30sep  Conference</code><br>
                    <small>One event per line: DDMMM, or a range DDMMM-DDMMM or DD-DDMMM, then spaces and the description. Several events per day are fine. Up to {MAX_EVENT_LINES} lines and {MAX_EVENTS_PER_DAY} events per day. Supports Unicode (Cyrillic, etc.)</small>
                </div>
            </form>
            </main>

            <footer style="margin-top: 30px; padding-top: 20px; border-top: 1px solid #e0e0e0; text-align: center; font-size: 0.85em; color: #666;">
                <p>Free year grid calendar generator for creating custom printable calendars</p>
            </footer>
        </div>

        <script src="/static/app.js" defer></script>
    </body>
    </html>
    """


@app.post("/generate")
async def generate_calendar(
    year: int = Form(2026),
    title: str = Form(""),
    style: str = Form(DEFAULT_STYLE),
    paper: str = Form("A1"),
    font: str = Form(""),
    bold_font: str = Form(""),
    title_font: str = Form(""),
    events_text: str = Form(""),
    events_file: UploadFile = File(None),
):
    """Generate calendar PDF with the provided parameters.

    font, bold_font and title_font are optional custom overrides of the
    style's faces; blank means "use the style's face". Events typed in
    events_text come first, then those in events_file, under shared caps.
    """

    try:
        # Validate inputs
        year = validate_year(year)
        title = sanitize_title(title)
        style = validate_style(style)
        paper = validate_paper(paper)
        overrides = FontOverrides(
            regular=validate_optional_font(font, "regular font"),
            bold=validate_optional_font(bold_font, "bold font"),
            title=validate_optional_font(title_font, "title font"),
        )

        validate_events_text(events_text)
        if events_file and events_file.filename:
            validate_events_file(events_file)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Validation error: %s", type(e).__name__)
        raise HTTPException(status_code=400, detail="Invalid input parameters")

    # Set title to year if not provided
    calendar_title = title if title else str(year)

    file_text = ""
    if events_file and events_file.filename:
        file_text = await read_events_file(events_file)
    events = parse_events(events_text, file_text, year)

    # Operational data only: never the title text or event contents.
    logger.info(
        "Calendar generation request: year=%d style=%s paper=%s overrides=%s "
        "events=%d title_len=%d",
        year, style, paper, overrides, len(events), len(calendar_title),
    )

    pdf = await render_with_queue_limit(
        year, calendar_title, events, style, paper, overrides
    )

    logger.info("Generated calendar PDF: year=%d bytes=%d", year, len(pdf))
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="calendar_{year}_{paper}.pdf"'
        },
    )


async def read_events_file(events_file: UploadFile) -> str:
    """Read, size-check and decode an uploaded events file in memory."""
    content = await events_file.read(MAX_FILE_SIZE + 1)
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=400,
            detail=f"Events file too large (max {MAX_FILE_SIZE // 1024}KB)",
        )
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="Events file must be UTF-8 encoded")


def parse_events(typed: str, file_text: str, year: int) -> Events:
    """Parse typed events, then file events, as one text: one set of caps
    (lines, events per day) covers both, and range ids stay unique."""
    try:
        return parse_events_text(f"{typed}\n{file_text}", year)
    except Exception as e:
        logger.error("Error processing events file: %s", type(e).__name__)
        raise HTTPException(status_code=400, detail="Failed to process events file")


async def render_with_queue_limit(
    year: int,
    title: str,
    events: Events,
    style: str,
    paper: str,
    overrides: "FontOverrides",
) -> bytes:
    """Render in a worker thread, refusing with 503 when the render queue is full."""
    global renders_pending
    if renders_pending >= MAX_CONCURRENT_RENDERS + MAX_QUEUED_RENDERS:
        logger.warning("Render queue full: pending=%d", renders_pending)
        raise HTTPException(
            status_code=503,
            detail="Server busy, please retry shortly",
            headers={"Retry-After": "5"},
        )
    renders_pending += 1
    try:
        return await anyio.to_thread.run_sync(
            render_calendar_pdf, year, title, events, style, paper, overrides,
            limiter=RENDER_LIMITER,
        )
    except Exception as e:
        logger.error("Error generating calendar: %s", type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to generate calendar PDF")
    finally:
        renders_pending -= 1


def render_calendar_pdf(
    year: int,
    title: str,
    events: Events,
    style: str,
    paper: str,
    overrides: "FontOverrides",
) -> bytes:
    """CPU-bound: register fonts and render the PDF into memory. Run in a thread."""
    fonts = with_font_overrides(
        setup_style(style), overrides.regular, overrides.bold, overrides.title
    )
    buffer = io.BytesIO()
    create_calendar_pdf(
        buffer, year, title, events, options=RenderOptions(fonts=fonts, paper=paper)
    )
    return buffer.getvalue()


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "bundled_fonts": len(BUNDLED_FONTS),
        "total_fonts": len(ALL_FONTS),
    }


#
# Helpers for SEO
#
@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots():
    """Serve robots.txt for SEO."""
    return f"""User-agent: *
Allow: /
Disallow: /generate

Sitemap: {BASE_URL}/sitemap.xml
"""


@app.get("/sitemap.xml", response_class=Response)
async def sitemap():
    """Serve sitemap.xml for SEO."""
    content = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>{BASE_URL}/</loc>
    <lastmod>2026-01-08</lastmod>
    <changefreq>monthly</changefreq>
    <priority>1.0</priority>
  </url>
</urlset>
"""
    return Response(content=content, media_type="application/xml")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
