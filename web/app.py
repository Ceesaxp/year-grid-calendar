"""FastAPI web application for year grid calendar generator."""

import hashlib
import html
import io
import json
import logging
import math
import mimetypes
import os
import posixpath
import re
import string
import sys
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qs, unquote, urlsplit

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
    NOTES_MODES,
    PAPER_SIZES,
    REQUIRED_CHARS,
    Events,
    RenderOptions,
    create_calendar_pdf,
    font_covers,
    parse_events_text,
    register_font,
    setup_style,
    with_font_overrides,
)
from styles import DEFAULT_STYLE, STYLES, PrintStyle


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

def register_media_types() -> None:
    """Media types StaticFiles needs that Python's defaults lack; slim and
    alpine images have no /etc/mime.types to supply them."""
    mimetypes.add_type("font/woff2", ".woff2")


register_media_types()

# Mount static files
STATIC_DIR = Path(__file__).parent / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# Get available fonts
FONTS_DIR = Path(__file__).parent.parent / "fonts"


def bundled_font_names(fonts_dir: Path) -> list[str]:
    """The stems of the .ttf files in fonts_dir ([] if it does not exist),
    skipping dotfiles such as macOS "._Name.ttf" resource forks."""
    if not fonts_dir.exists():
        return []
    return [font_file.stem for font_file in fonts_dir.glob("*.ttf")
            if not font_file.name.startswith(".")]


BUNDLED_FONTS = bundled_font_names(FONTS_DIR)


def offered_fonts(names: Iterable[str]) -> list[str]:
    """The custom fonts on offer: of names, the font files that register and
    have every character of REQUIRED_CHARS, sorted. The standard PDF fonts
    (Helvetica, Times, Courier) cover only WinAnsi, so they are never offered;
    Helvetica stays only the fallback for a style whose files are missing."""
    return sorted({name for name in names
                   if font_covers(register_font(name, ""), REQUIRED_CHARS)})


# The custom font menus and their allowlist. Registers each bundled TTF once,
# at startup, to read its character map.
ALL_FONTS = offered_fonts(BUNDLED_FONTS)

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
MIN_YEAR = 1900
MAX_YEAR = 2200
# From this month on, the form offers next year's calendar.
NEXT_YEAR_FROM_MONTH = 10


def default_year(today: date) -> int:
    """The year the form offers: this year, or next year from 1 October."""
    return today.year + 1 if today.month >= NEXT_YEAR_FROM_MONTH else today.year


def today_utc() -> date:
    return datetime.now(timezone.utc).date()


def site_credit() -> str | None:
    """The PDF's credit line, "© <year> <BASE_URL's hostname>"; None without a hostname."""
    host = urlsplit(BASE_URL).hostname
    return f"© {today_utc().year} {host}" if host else None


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
                # As with the 413: close rather than read the unread body.
                headers={
                    "Retry-After": str(rate_limiter.retry_after(key, now)),
                    "Connection": "close",
                },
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


STATIC_CACHE_CONTROL = "public, max-age=86400"
# Web font files are rebuilt with the image and never edited in place.
FONT_CACHE_CONTROL = "public, max-age=31536000, immutable"
CACHEABLE_STATUSES = frozenset({200, 206, 304})
# The page links these with ?v=<content hash>, so a new version is a new URL.
HASHED_ASSETS = ("app.js", "preview.js", "site.css")
ASSET_CACHE_CONTROL = "public, max-age=31536000, immutable"
# og-image-<year>.png: the URL moves on with the default year, but each build
# re-renders the file in place, so cached for a week, never immutable.
YEAR_OG_IMAGE = re.compile(r"og-image-\d{4}\.png")
YEAR_OG_IMAGE_CACHE_CONTROL = "public, max-age=604800"


def content_hash(path: Path) -> str:
    """The first 10 hex characters of the file's SHA-256."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:10]


# Computed once, at import: the files ship with the image and are not edited.
ASSET_VERSIONS = {name: content_hash(STATIC_DIR / name) for name in HASHED_ASSETS}


def static_cache_policy(path: str, query: str = "") -> str | None:
    """The Cache-Control policy for a request path and query, or None outside
    /static/.

    Decided on the decoded, normalised path, so "/static/fonts/../app.js" or
    "/static/fonts/..%2fapp.js" is not mistaken for a font. A path with any
    ".." segment never gets the immutable font policy. A hashed asset is
    immutable only at its plain path with v= its current hash; a year's
    og-image-<year>.png gets a week only at its plain path.
    """
    decoded = unquote(path)
    normalised = posixpath.normpath(decoded)
    if not normalised.startswith("/static/"):
        return None
    if ".." not in decoded.split("/") and normalised.startswith("/static/fonts/"):
        return FONT_CACHE_CONTROL
    name = decoded.removeprefix("/static/")
    if (decoded == normalised and name in ASSET_VERSIONS
            and parse_qs(query).get("v") == [ASSET_VERSIONS[name]]):
        return ASSET_CACHE_CONTROL
    if decoded == normalised and YEAR_OG_IMAGE.fullmatch(name):
        return YEAR_OG_IMAGE_CACHE_CONTROL
    return STATIC_CACHE_CONTROL


class StaticCacheMiddleware:
    """Pure ASGI middleware adding Cache-Control to successful /static/ responses.

    Errors (e.g. a 404 under /static/fonts/) are left uncached.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "") if scope["type"] == "http" else ""
        query = scope.get("query_string", b"").decode("latin-1") if path else ""
        policy = static_cache_policy(path, query)
        if policy is None:
            await self.app(scope, receive, send)
            return

        async def send_with_cache_control(message: Message) -> None:
            if (message["type"] == "http.response.start"
                    and message["status"] in CACHEABLE_STATUSES):
                MutableHeaders(scope=message)["Cache-Control"] = policy
            await send(message)

        await self.app(scope, receive, send_with_cache_control)


# Add middleware: the last added is the outermost, so security headers wrap
# every response produced by the inner middleware (429, 413) and the app.
app.add_middleware(StaticCacheMiddleware)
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


def validate_notes(notes: str) -> str:
    """Return notes if it is a notes mode; 400 with a fixed message otherwise."""
    if notes not in NOTES_MODES:
        raise HTTPException(
            status_code=400, detail="Unknown notes style; choose lines, dots or none."
        )
    return notes


WEEK_NUMBERS_ON = frozenset({"on", "true", "1"})


def parse_week_numbers(value: str) -> bool:
    """A checkbox: "on", "true" or "1" turn week numbers on; anything else, off."""
    return value in WEEK_NUMBERS_ON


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
    if not file.filename.lower().endswith(".txt"):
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

# Page copy for the style tiles, approved with the site mock-up. The longer
# PrintStyle.description stays for the CLI and other callers.
STYLE_NOTES: dict[str, str] = {
    "clear": "Easiest to read from across the room.",
    "compact": "Narrow letters, so longer events fit.",
    "classic": "Serif type, like a printed almanac.",
    "modern": "A heavy poster title over technical text.",
    "neutral": "Plain and even, no strong character.",
}


def generate_style_tiles(
    sample: str,
    styles: Iterable[PrintStyle] = STYLES.values(),
    selected: str = DEFAULT_STYLE,
) -> str:
    """HTML radio tiles for the print styles: a title sample (the preview
    script keeps it in step with the Title field), the label and a one-line
    note (STYLE_NOTES, else the style's description)."""
    sample_html = html.escape(sample)
    return "\n".join(
        f'<label class="style-option" data-key="{html.escape(s.key)}">\n'
        f'  <input type="radio" name="style" value="{html.escape(s.key)}"'
        f'{" checked" if s.key == selected else ""}>\n'
        f'  <span class="style-sample" data-title-sample>{sample_html}</span>\n'
        f'  <span class="style-name">{html.escape(s.label)}</span>\n'
        f'  <span class="style-note">{html.escape(STYLE_NOTES.get(s.key, s.description))}</span>\n'
        f"</label>"
        for s in styles
    )


def generate_paper_choices(selected: str = "A1") -> str:
    """HTML radio buttons for the paper sizes."""
    return "\n".join(
        f'<label><input type="radio" name="paper" value="{html.escape(p)}"'
        f'{" checked" if p == selected else ""}><span>{html.escape(p)}</span></label>'
        for p in PAPER_SIZES
    )


def generate_faq_details(faq: tuple[tuple[str, str], ...]) -> str:
    """HTML <details> for each question and answer; faq_page_ld builds the
    FAQPage JSON-LD from the same pairs, so the two cannot drift."""
    return "\n".join(
        f"<details>\n  <summary>{html.escape(q)}</summary>\n"
        f"  <p>{html.escape(a)}</p>\n</details>"
        for q, a in faq
    )


def web_font_families(css: str) -> dict[str, str]:
    """{font file stem: CSS family} of the per-file "ygc-<stem>" @font-face
    rules in site.css: the fonts the live preview can draw. Read from the
    served CSS, as the runtime image has the WOFF2 files but no SHA256SUMS."""
    return {family.removeprefix("ygc-"): family
            for family in re.findall(r'@font-face\s*{[^}]*font-family:\s*"(ygc-[^"]+)"', css)}


WEB_FONT_FAMILIES = web_font_families(
    (STATIC_DIR / "site.css").read_text(encoding="utf-8") if (STATIC_DIR / "site.css").exists() else "")


def font_select_options(fonts, selected=None):
    """HTML options for a custom font select: "Style default", then each font.
    A font the preview can draw carries its CSS family in data-family."""
    options = [STYLE_DEFAULT_OPTION]
    for font in fonts:
        sel = " selected" if font == selected else ""
        family = WEB_FONT_FAMILIES.get(font)
        data = f' data-family="{html.escape(family)}"' if family else ""
        options.append(f'<option value="{html.escape(font)}"{data}{sel}>{html.escape(font)}</option>')
    return "\n".join(options)


def generate_font_options(selected=None):
    """HTML options for the custom regular font select: no Bold, Black or Italic."""
    regular_fonts = [f for f in ALL_FONTS
                     if not any(w in f for w in ("Bold", "Black", "Italic"))]
    return font_select_options(regular_fonts, selected)


def generate_bold_font_options(selected=None):
    """HTML options for the custom bold font select: Bold and Black faces,
    or the regular ones if there are none."""
    bold_fonts = [f for f in ALL_FONTS if "Bold" in f or "Black" in f]
    if not bold_fonts:
        return generate_font_options(selected)
    return font_select_options(bold_fonts, selected)


def generate_title_font_options(selected=None):
    """HTML options for the custom title font select: any offered face."""
    return font_select_options(ALL_FONTS, selected)


TEMPLATES_DIR = Path(__file__).parent / "templates"
INDEX_TEMPLATE_PATH = TEMPLATES_DIR / "index.html"
# Loaded once, when the module is imported at startup.
INDEX_TEMPLATE = string.Template(INDEX_TEMPLATE_PATH.read_text(encoding="utf-8"))
INDEX_TEMPLATE_MTIME = INDEX_TEMPLATE_PATH.stat().st_mtime

FONT_NOTICE = (
    '<p class="font-notice">No font with full Latin and Cyrillic coverage is '
    "installed; run <code>./fonts/download_fonts.sh</code>.</p>"
)


def json_for_script(value: object) -> str:
    """JSON for an inline <script type="application/ld+json"> block.

    <, > and & are escaped as \\u sequences, so no value can close the
    script element or open a comment, whatever text it holds.
    """
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def render_template(
    template: string.Template,
    text: dict[str, object],
    markup: dict[str, str],
    json_values: dict[str, object],
) -> str:
    """Fill a template: text values are HTML-escaped, json_values are
    JSON-escaped for a script block, markup is HTML built from escaped parts."""
    mapping: dict[str, str] = {k: html.escape(str(v)) for k, v in text.items()}
    mapping.update(markup)
    mapping.update({k: json_for_script(v) for k, v in json_values.items()})
    return template.substitute(mapping)


PAGE_TITLE = (
    "{year} Year Calendar on One Sheet – Printable A1, A2, A3 PDF | Year Grid Calendar"
)
PAGE_DESCRIPTION = (
    "Make a printable {year} wall calendar: every day of the year on one sheet, "
    "31 columns, weekends in red, your own events. Free PDF for A1, A2 or A3."
)
OG_IMAGE_ALT = (
    "A {year} year calendar on one white sheet: every day in 31 columns, "
    "weekends in red, with a few events marked."
)

# The page's questions and answers, verbatim; the FAQPage JSON-LD repeats them.
FAQ: tuple[tuple[str, str], ...] = (
    ("Is it free?",
     "Yes. There is no account and nothing to install. The PDF is made when you "
     "press download and isn’t kept on the server."),
    ("Can I print it on A4 or Letter?",
     "Not well. With 403 cells on one page, A4 makes each day about 9 mm wide, too "
     "small to read or write in. A3 is the smallest size the layout is designed for."),
    ("Why do the months not start in the first column?",
     "So the year has no gaps. A calendar where every month starts at the left "
     "wastes up to six cells per row and breaks the flow of weeks between months."),
)


def web_application_ld(base_url: str, description: str) -> dict:
    """schema.org WebApplication data for the home page."""
    return {
        "@context": "https://schema.org",
        "@type": "WebApplication",
        "name": "Year Grid Calendar",
        "url": f"{base_url}/",
        "description": description,
        "applicationCategory": "UtilityApplication",
        "operatingSystem": "Any",
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        "featureList": [
            "Every day of the year on one sheet",
            "Printable PDF for A1, A2 or A3",
            "Five print styles",
            "Your own events and date ranges",
            "Latin and Cyrillic text",
            "Free, with no account",
        ],
    }


def faq_page_ld(faq: tuple[tuple[str, str], ...]) -> dict:
    """schema.org FAQPage data for the page's questions."""
    return {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": question,
                "acceptedAnswer": {"@type": "Answer", "text": answer},
            }
            for question, answer in faq
        ],
    }


GENERIC_OG_IMAGE = "og-image.png"


def og_image_name(year: int) -> str:
    """The social preview image the image build makes for year."""
    return f"og-image-{year}.png"


def og_image_path(year: int) -> str:
    """The URL path of the social preview image for year: the image build's
    og-image-<year>.png when present, else the committed generic one.

    Checked on every call (one stat), so the image follows the default year
    when 1 October passes without a restart.
    """
    name = og_image_name(year)
    if not (STATIC_DIR / name).is_file():
        name = GENERIC_OG_IMAGE
    return f"/static/{name}"


def render_home_page(year: int) -> str:
    """The home page HTML, offering a calendar for year."""
    description = PAGE_DESCRIPTION.format(year=year)
    return render_template(
        INDEX_TEMPLATE,
        text={
            "base_url": BASE_URL,
            "page_title": PAGE_TITLE.format(year=year),
            "page_description": description,
            "og_image_path": og_image_path(year),
            "og_image_alt": OG_IMAGE_ALT.format(year=year),
            "year": year,
            "min_year": MIN_YEAR,
            "max_year": MAX_YEAR,
            "max_event_lines": MAX_EVENT_LINES,
            "max_events_per_day": MAX_EVENTS_PER_DAY,
            "credit": site_credit() or "",
            "site_css_version": ASSET_VERSIONS["site.css"],
            "preview_js_version": ASSET_VERSIONS["preview.js"],
            "app_js_version": ASSET_VERSIONS["app.js"],
        },
        markup={
            "font_notice": FONT_NOTICE if not ALL_FONTS else "",
            "style_tiles": generate_style_tiles(str(year)),
            "paper_choices": generate_paper_choices(),
            "faq_details": generate_faq_details(FAQ),
            "regular_options": generate_font_options(),
            "bold_options": generate_bold_font_options(),
            "title_options": generate_title_font_options(),
        },
        json_values={
            "jsonld_web_application": web_application_ld(BASE_URL, description),
            "jsonld_faq_page": faq_page_ld(FAQ),
        },
    )


@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def home():
    """Serve the main page with calendar generation form.

    The page (web/templates/index.html) carries a title and description
    naming the default year, a canonical link, Open Graph and Twitter tags,
    and WebApplication and FAQPage JSON-LD.
    """
    return render_home_page(default_year(today_utc()))


@app.post("/generate")
async def generate_calendar(
    year: int | None = Form(None),
    title: str = Form(""),
    style: str = Form(DEFAULT_STYLE),
    paper: str = Form("A1"),
    font: str = Form(""),
    bold_font: str = Form(""),
    title_font: str = Form(""),
    notes: str = Form("lines"),
    week_numbers: str = Form(""),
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
        year = validate_year(default_year(today_utc()) if year is None else year)
        title = sanitize_title(title)
        style = validate_style(style)
        paper = validate_paper(paper)
        overrides = FontOverrides(
            regular=validate_optional_font(font, "regular font"),
            bold=validate_optional_font(bold_font, "bold font"),
            title=validate_optional_font(title_font, "title font"),
        )
        notes = validate_notes(notes)
        show_week_numbers = parse_week_numbers(week_numbers)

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
        "notes=%s week_numbers=%s events=%d title_len=%d",
        year, style, paper, overrides, notes, show_week_numbers, len(events),
        len(calendar_title),
    )

    pdf = await render_with_queue_limit(
        year, calendar_title, events, style, paper, overrides,
        notes, show_week_numbers, site_credit(),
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
        raise HTTPException(status_code=400, detail="Failed to process events")


async def render_with_queue_limit(
    year: int,
    title: str,
    events: Events,
    style: str,
    paper: str,
    overrides: "FontOverrides",
    notes: str = "lines",
    week_numbers: bool = False,
    credit: str | None = None,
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
            notes, week_numbers, credit, limiter=RENDER_LIMITER,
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
    notes: str = "lines",
    week_numbers: bool = False,
    credit: str | None = None,
) -> bytes:
    """CPU-bound: register fonts and render the PDF into memory. Run in a thread."""
    fonts = with_font_overrides(
        setup_style(style), overrides.regular, overrides.bold, overrides.title
    )
    buffer = io.BytesIO()
    options = RenderOptions(
        fonts=fonts, paper=paper, notes=notes, week_numbers=week_numbers,
        credit=credit,
    )
    create_calendar_pdf(buffer, year, title, events, options=options)
    return buffer.getvalue()


@app.api_route("/health", methods=["GET", "HEAD"])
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
@app.api_route("/robots.txt", methods=["GET", "HEAD"], response_class=PlainTextResponse)
async def robots():
    """Serve robots.txt for SEO."""
    return f"""User-agent: *
Allow: /
Disallow: /generate

Sitemap: {BASE_URL}/sitemap.xml
"""


BUILD_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")


def sitemap_lastmod(build_date: str | None, template_mtime: float) -> str:
    """The page's last change: build_date if it is a valid YYYY-MM-DD date,
    else the UTC date of the template file's modification time."""
    if build_date and BUILD_DATE_PATTERN.fullmatch(build_date):
        try:
            return date.fromisoformat(build_date).isoformat()
        except ValueError:
            pass
    return datetime.fromtimestamp(template_mtime, timezone.utc).date().isoformat()


@app.api_route("/sitemap.xml", methods=["GET", "HEAD"], response_class=Response)
async def sitemap():
    """Serve sitemap.xml for SEO."""
    lastmod = sitemap_lastmod(os.getenv("APP_BUILD_DATE"), INDEX_TEMPLATE_MTIME)
    content = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>{html.escape(BASE_URL)}/</loc>
    <lastmod>{lastmod}</lastmod>
    <changefreq>monthly</changefreq>
    <priority>1.0</priority>
  </url>
</urlset>
"""
    return Response(content=content, media_type="application/xml")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
