# Dockerfile for Digital Ocean App Platform (and the docker-compose image)
# Alpine-based multi-stage build (the ogimage build stage is Debian slim).
# Runtime dependencies come from uv.lock.

# Stage 1: Download fonts and verify them against fonts/SHA256SUMS
FROM alpine:3.23 AS fonts

RUN apk add --no-cache curl unzip

WORKDIR /app/fonts
COPY fonts/download_fonts.sh fonts/SHA256SUMS ./
RUN sh ./download_fonts.sh

# Stage 2: Install the locked runtime dependencies (no dev group) into a venv
FROM python:3.12-alpine AS deps

COPY --from=ghcr.io/astral-sh/uv:0.13.14 /uv /bin/uv

# Use the image's Python; never download one or honour .python-version
ENV UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Stage 3: WOFF2 web fonts subset from the verified TTFs. fonttools lives
# only in this stage's venv; the runtime gets the .woff2 files alone.
FROM python:3.12-alpine AS webfonts

COPY --from=ghcr.io/astral-sh/uv:0.13.14 /uv /bin/uv

ENV UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/build/.venv \
    UV_LINK_MODE=copy

WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --only-group webfonts --no-install-project
COPY fonts/SHA256SUMS /build/fonts/SHA256SUMS
COPY web/build_webfonts.py /build/web/build_webfonts.py
COPY --from=fonts /app/fonts/*.ttf /build/fonts/
RUN /build/.venv/bin/python web/build_webfonts.py fonts /build/webfonts

# Stage 4: Social preview images, og-image-<year>.png for the default year at
# build time and the next; the page links the one for its default year.
# PyMuPDF lives only in this stage's venv. Debian slim, not Alpine: PyMuPDF
# has no musllinux wheel for arm64. The runtime gets the PNGs alone.
FROM python:3.12-slim AS ogimage

COPY --from=ghcr.io/astral-sh/uv:0.13.14 /uv /bin/uv

ENV UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/build/.venv \
    UV_LINK_MODE=copy

WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --group ogimage --no-install-project
COPY src/ /build/src/
COPY web/ /build/web/
COPY scripts/make_og_image.py /build/scripts/make_og_image.py
COPY --from=fonts /app/fonts/*.ttf /build/fonts/
# The years come from the clock, so a cached layer keeps old years: a new
# APP_BUILD_DATE (deploy-do.sh passes today's) re-runs this step.
ARG APP_BUILD_DATE=""
RUN /build/.venv/bin/python scripts/make_og_image.py --fonts-dir fonts --out-dir /build/og

# Stage 5: Runtime (no uv, no build tools)
FROM python:3.12-alpine

WORKDIR /app

COPY --from=deps /app/.venv /app/.venv

# Application files
COPY src/ /app/src/
COPY web/ /app/web/

# Verified fonts from the fonts stage
COPY --from=fonts /app/fonts/*.ttf /app/fonts/
COPY --from=webfonts /build/webfonts/*.woff2 /app/web/static/fonts/
COPY --from=ogimage /build/og/og-image-*.png /app/web/static/

# Non-root user; /app stays root-owned so the app cannot modify its own code
RUN adduser -D -u 1000 appuser
USER appuser

# Sitemap <lastmod>; deploy-do.sh passes `date -u +%F`. Blank or invalid
# values fall back to the template file's modification date.
ARG APP_BUILD_DATE=""

# FORWARDED_ALLOW_IPS: uvicorn trusts X-Forwarded-For from any peer ("*").
# Acceptable ONLY because port 8080 is never published publicly (compose binds
# 127.0.0.1; DO exposes it only via its load balancer) and the proxy in front
# sets X-Forwarded-For itself. Override with the proxy's address/CIDR if known.
ENV PATH="/app/.venv/bin:$PATH" \
    APP_BUILD_DATE="${APP_BUILD_DATE}" \
    PYTHONUNBUFFERED=1 \
    FORWARDED_ALLOW_IPS="*"

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health')" || exit 1

CMD ["uvicorn", "web.app:app", "--host", "0.0.0.0", "--port", "8080"]
