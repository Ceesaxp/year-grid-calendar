# Deployment Guide

Complete guide to deploying the Year Grid Calendar Generator.

## Overview

This application can be deployed via Docker Hub to a Digital Ocean Droplet (or any VPS) with Caddy as a reverse proxy.

```
Local Machine → Build Image → Push to Docker Hub → Pull on Droplet → Run Container → Caddy → Internet
```

## Prerequisites

- Docker and Docker Compose installed locally
- Docker Hub account
- VPS/Droplet with Docker installed
- Caddy web server running on the droplet
- Domain pointing to your server

## Quick Start

### 1. Build and Push to Docker Hub

```bash
# From project root
./scripts/deploy-do.sh
```

This will:
- Build an AMD64 image using `Dockerfile.do`
- Push to Docker Hub as `$DOCKERHUB_USER/year-grid-calendar:latest`

The image build:
- downloads the fonts with `fonts/download_fonts.sh` and checks each TTF
  against `fonts/SHA256SUMS`. The build fails if any hash does not match.
  Local `fonts/*.ttf` files are not copied into the image.
- installs exactly the runtime dependencies locked in `uv.lock`
  (`uv sync --frozen --no-dev --no-install-project`, with a pinned uv binary
  and the image's Python 3.12). The `dev` group (pytest, httpx) is not
  installed. After changing dependencies, run `uv lock` and commit `uv.lock`.
- builds the web fonts in a separate `webfonts` stage: it installs only the
  `webfonts` dependency group (fontTools) and runs `web/build_webfonts.py`
  on the verified TTFs. Only the resulting `web/static/fonts/*.woff2` reach
  the runtime image; fontTools does not. Local `web/static/fonts/` is
  excluded from the build context.
- renders the social preview images in a separate `ogimage` stage (Debian
  slim in both Dockerfiles, as PyMuPDF has no musl arm64 wheel): it installs
  the runtime dependencies plus the `ogimage` group (PyMuPDF) and runs
  `scripts/make_og_image.py --out-dir` for the default year and the next.
  Only the resulting `web/static/og-image-<year>.png` reach the runtime
  image; PyMuPDF does not. Local `og-image-<year>.png` files are excluded
  from the build context.
- sets `APP_BUILD_DATE` from the build argument of the same name.
  `scripts/deploy-do.sh` passes `--build-arg APP_BUILD_DATE="$(date -u +%F)"`.
  The sitemap's `<lastmod>` uses it; if it is unset or not a valid
  YYYY-MM-DD date, the date of `web/templates/index.html` is used instead.
- runs as the non-root user `appuser` (uid 1000) and listens on port 8080.

For a local build, pass the date yourself:

```bash
docker buildx build --load -f Dockerfile.do \
  --build-arg APP_BUILD_DATE="$(date -u +%F)" -t year-grid-calendar .
```

`web/Dockerfile` is a Debian-slim variant built the same way
(`docker build -f web/Dockerfile .`).

### Updating font checksums

When you change a font URL or the list of installed fonts:

1. Download the pinned archive into a scratch directory, extract it, and run
   `sha256sum` (or `shasum -a 256`) on each TTF the script installs. Use the
   installed file name (e.g. `PT_Sans-Web-Regular.ttf`). Single-file fonts
   (`download_file` in the script) need no extraction.
2. Update `fonts/SHA256SUMS`. Where upstream publishes hashes, compare against them.
3. Confirm with a scratch copy:
   `tmp=$(mktemp -d) && cp fonts/download_fonts.sh fonts/SHA256SUMS "$tmp/" && sh "$tmp/download_fonts.sh"`

### 2. Deploy on Droplet

SSH to your droplet and run:

```bash
# Pull and start with docker-compose
cd /path/to/year-grid-calendar
docker compose pull
docker compose up -d
```

Or run directly:

```bash
docker pull $DOCKERHUB_USER/year-grid-calendar:latest
docker run -d \
  --name year-grid-calendar \
  --restart unless-stopped \
  --network shared_net \
  -e TZ=UTC \
  $DOCKERHUB_USER/year-grid-calendar:latest
```

Do not publish port 8080 on a public interface (`-p 8080:8080`). If you need
it on the host, bind to loopback: `-p 127.0.0.1:8080:8080`.

### 3. Configure Caddy

Add to your Caddyfile (see `Caddyfile` in the repo):

```
year-grid.yourdomain.com {
    request_body {
        max_size 2MB
    }
    reverse_proxy year-grid-calendar:8080
    encode gzip zstd
}
```

Do not add `X-Frame-Options`, `X-Content-Type-Options` or `Referrer-Policy`
headers in Caddy: the app sets its own security headers, and duplicates would
conflict.

Reload Caddy:

```bash
docker exec caddy caddy reload --config /etc/caddy/Caddyfile
# Or: systemctl reload caddy
```

## Directory Structure

```
year-grid-calendar/
├── src/
│   └── calendar_core.py      # Core calendar generation logic
├── web/
│   ├── app.py                # FastAPI web application
│   ├── templates/index.html  # Home page template
│   ├── build_webfonts.py     # Build step: WOFF2 subsets of the TTFs
│   ├── Dockerfile            # Debian-slim image (same build as Dockerfile.do)
│   └── static/               # Icons, manifest, app.js, og-image.png;
│                             # fonts/*.woff2 and og-image-<year>.png
│                             # are built into the image
├── fonts/
│   ├── download_fonts.sh     # Font download + SHA-256 verification
│   └── SHA256SUMS            # Expected hashes of the installed TTFs
├── scripts/
│   ├── deploy-do.sh          # Build and push to Docker Hub
│   ├── make_og_image.py      # Social preview images (run by the image build)
│   └── deploy.sh             # Local docker-compose deployment
├── Dockerfile.do             # Production Dockerfile (Alpine)
├── docker-compose.yml        # Docker orchestration
├── Caddyfile                 # Caddy configuration snippet
└── main.py                   # CLI tool
```

## Docker Compose Configuration

Example `docker-compose.yml` for the droplet (see the repo's file):

```yaml
services:
  calendar-web:
    image: docker.io/yourusername/year-grid-calendar:latest
    container_name: year-grid-calendar
    restart: unless-stopped
    ports:
      - "127.0.0.1:8080:8080"   # loopback only; Caddy uses shared_net
    networks:
      - shared_net
    environment:
      - TZ=UTC
      - FORWARDED_ALLOW_IPS=*
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8080/health')"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 40s

networks:
  shared_net:
    external: true
```

### Client IP behind the proxy

The app rate-limits per client IP. uvicorn trusts `X-Forwarded-For` only from
the addresses in `FORWARDED_ALLOW_IPS` (default `127.0.0.1`). Without it, every
request behind Caddy or DO's load balancer looks like it comes from the proxy,
and all clients share one rate-limit bucket. The images, `docker-compose.yml`
and `.do/*.yaml` set `FORWARDED_ALLOW_IPS=*`.

With `*`, uvicorn takes the leftmost `X-Forwarded-For` entry as the client IP.
That is safe only when:

1. port 8080 is not reachable except through the proxy (compose binds
   `127.0.0.1`; on DO only the load balancer reaches the container), and
2. the proxy replaces any client-supplied `X-Forwarded-For`. Caddy does this
   by default (no `trusted_proxies` configured). DO App Platform's load
   balancer behaviour here has not been verified. If it appends to a
   client-supplied header, clients can choose their own rate-limit key.

If you know the proxy's address or subnet (for example the `shared_net`
subnet), set `FORWARDED_ALLOW_IPS` to it instead of `*`.

### Restarting unhealthy containers

`restart: unless-stopped` restarts the container only when its process exits.
Docker does not restart a container whose healthcheck reports `unhealthy`; it
only marks it. Options:

- run an autoheal sidecar (for example `willfarrell/autoheal`) that restarts
  containers labelled `autoheal=true` when they become unhealthy,
- a cron job or systemd timer that restarts the container when
  `docker inspect -f '{{.State.Health.Status}}' year-grid-calendar` prints
  `unhealthy`,
- external uptime monitoring on `/health` that alerts you.

## Updating the Application

### From Local Machine

```bash
# Make code changes, then:
./scripts/deploy-do.sh
```

### On Droplet

```bash
docker compose pull
docker compose up -d
```

## Monitoring

### Health Check

```bash
curl http://localhost:8080/health
# Or via domain:
curl https://year-grid.yourdomain.com/health
```

Expected response:
```json
{"status": "healthy", "bundled_fonts": 14, "total_fonts": 20}
```

### View Logs

```bash
docker compose logs -f calendar-web
# Or:
docker logs -f year-grid-calendar
```

### Resource Usage

```bash
docker stats year-grid-calendar
```

## Troubleshooting

### Container Won't Start

```bash
# Check logs
docker logs year-grid-calendar

# Check if port is in use
netstat -tlnp | grep 8080
```

### Cannot Connect via Caddy

```bash
# Verify container is on shared network
docker network inspect shared_net

# Check Caddy logs
docker logs caddy

# Test direct connection
docker exec year-grid-calendar python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health')"
```

### exec format error

This means architecture mismatch. The image must be built for AMD64:

```bash
# Rebuild with correct platform
docker buildx build --platform linux/amd64 -f Dockerfile.do -t youruser/year-grid-calendar:latest --push .
```

### Font Issues

Fonts are downloaded and verified against `fonts/SHA256SUMS` at build time.
A checksum mismatch fails the build (`Font checksum verification FAILED`); it
means the upstream file changed or the download was tampered with. Do not
just update the hash: find out why it changed first. If fonts are missing at runtime:

```bash
# Check fonts in container
docker exec year-grid-calendar ls -la /app/fonts/
```

## Security Considerations

### Container Security
- Runs as non-root user (`appuser`); application files are root-owned
- Alpine-based minimal image; no uv or build tools in the runtime stage
- Dependencies pinned by `uv.lock`; fonts verified by SHA-256

### Network Security
- Container port bound to `127.0.0.1` only; access via Caddy reverse proxy
- Caddy caps request bodies at 2MB and handles HTTPS/TLS automatically

### Rate Limiting
Built into the application (10 requests per 60 seconds per IP).

## Performance

### Resource Usage
- Memory: ~50-100MB
- CPU: Spikes during PDF generation
- Disk: Temporary files cleaned automatically

### Scaling
For high traffic, increase container replicas behind a load balancer.

---

## Deployment Checklist

### Pre-Deployment

- [ ] `uv.lock` committed and up to date (`uv lock --check`)
- [ ] Docker Hub credentials configured
- [ ] Test build locally works (fonts verify, `/health` returns 200)

### Deployment

- [ ] Build and push: `./scripts/deploy-do.sh`
- [ ] Pull on droplet: `docker compose pull`
- [ ] Start container: `docker compose up -d`
- [ ] Configure Caddy reverse proxy
- [ ] Reload Caddy

### Post-Deployment Verification

- [ ] Health check passes: `curl https://yourdomain.com/health`
- [ ] Homepage loads correctly
- [ ] PDF generation works
- [ ] robots.txt accessible
- [ ] sitemap.xml accessible, with today's `<lastmod>`
- [ ] A web font is served: `curl -sI https://yourdomain.com/static/fonts/PT_Sans-Web-Regular.woff2`
  shows `content-type: font/woff2` and `cache-control: public, max-age=31536000, immutable`

### SEO Verification (if applicable)

The page title, description and social tags name the year the form offers
(next year from 1 October). Every image build runs `scripts/make_og_image.py`
in its `ogimage` stage and ships `og-image-<year>.png` for the default year at
build time and for the year after. The page's `og:image` and `twitter:image`
point at the file for its current default year, checked on each request, so
they move on by themselves when 1 October passes. If that file is missing,
they fall back to the committed `web/static/og-image.png`, which shows a fixed
year. A deploy at least once a year keeps the images current. The years come
from the build's clock: `deploy-do.sh` builds with `--no-cache`, and a new
`APP_BUILD_DATE` re-runs the step in a cached build.

- [ ] The social image is this year's:
  `curl -s https://yourdomain.com/ | grep og:image` names `og-image-<year>.png`

- [ ] Submit sitemap to Google Search Console
- [ ] Test social media previews (Facebook Debugger)
- [ ] Validate structured data (Google Rich Results Test)

---

## Quick Reference

### Build and Deploy

```bash
# Local: build and push
./scripts/deploy-do.sh

# Droplet: pull and restart
docker compose pull && docker compose up -d
```

### Useful Commands

```bash
# View logs
docker logs -f year-grid-calendar

# Restart
docker compose restart

# Stop
docker compose down

# Check status
docker compose ps

# Shell access
docker exec -it year-grid-calendar /bin/sh
```

### URLs

- Health: `/health`
- Robots: `/robots.txt`
- Sitemap: `/sitemap.xml`

---

**Image Size**: ~113MB (Alpine-based)
**Port**: 8080 (internal)
**Architecture**: linux/amd64
