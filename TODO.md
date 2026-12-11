# TODO

## Completed

### 2026-01-08: Documentation and Script Cleanup

Cleaned up transient documentation and scripts accumulated during development:

**Scripts removed:**
- `scripts/deploy-droplet.sh` - Redundant (used DOCR)
- `scripts/docker-debug.sh` - Debug script for BASE_URL fix
- `scripts/inspect-image.sh` - One-time troubleshooting
- `scripts/quick-fix.sh` - Debug script for BASE_URL fix
- `scripts/rebuild-and-push.sh` - Superseded
- `scripts/update-do-app.sh` - For DO App Platform (not used)
- `scripts/deploy-dockerhub.sh` - Merged into deploy-do.sh
- `scripts/rebuild-push-do.sh` - Merged into deploy-do.sh

**Scripts kept:**
- `scripts/deploy-do.sh` - Primary deployment (build + push to Docker Hub)
- `scripts/deploy.sh` - Local docker-compose deployment
- `scripts/test_local.sh` - Local development testing

**Documentation removed:**
- `doc/DEPLOY_DIGITALOCEAN.md` - For DO App Platform (not used)
- `doc/DEPLOYMENT_FIX.md` - BASE_URL bug fix (resolved)
- `doc/DEPLOYMENT_STEPS.txt` - BASE_URL bug checklist (resolved)
- `doc/DEPLOYMENT_OPTIONS.md` - Outdated comparison
- `doc/BUGFIX.md` - robots.txt fix (historical)
- `doc/FIXES.md` - UI fixes (historical)
- `doc/CHANGES.txt` - SEO changes (redundant)
- `doc/SEO_QUICK_REFERENCE.md` - Redundant
- `doc/SUMMARY.md` - SEO summary (redundant)
- `doc/README_WEB.md` - Redundant with main README
- `doc/DEPLOYMENT_CHECKLIST.md` - Merged into DEPLOYMENT.md
- `doc/DEPLOY_DROPLET.md` - Merged into DEPLOYMENT.md
- `doc/SEO_IMPROVEMENTS.md` - Removed

**Documentation kept:**
- `doc/DEPLOYMENT.md` - Consolidated deployment guide
- `doc/LOCAL_DEV.md` - Local development instructions
- `doc/QUICKSTART.md` - Quick reference
- `doc/STRUCTURE.md` - Project architecture
- `doc/SECURITY.md` - Security documentation

### 2026-01-08: Docker Image Optimization

- Changed base image from `python:3.12-slim` to `python:3.12-alpine`
- Reduced image size from ~280MB to ~113MB
- Fixed `#!/bin/bash` to `#!/bin/sh` in `fonts/download_fonts.sh` for Alpine compatibility
- Changed CMD from `uvicorn` to `python -m uvicorn` to fix exec format issues
- Added `--platform linux/amd64` for cross-platform builds from ARM Mac
- Fixed healthcheck to use Python instead of curl (not in Alpine)

## Pending

Face-lift plan agreed 2026-12-11. Three PRs, in this order.

### PR 1: print typography and paper sizes (`feat/print-typography`)

- [x] Font research: Cyrillic, static TrueType, default tabular digits, pinned URLs
- [x] Named print styles (4–5) replace the raw regular/bold/title font pickers; custom fonts stay under "Advanced"
- [x] Fonts: download script + SHA256SUMS updated for the new styles
- [x] Grid: hairline cell borders, stronger rule at month starts
- [x] Month markers: 3-letter names set vertically instead of single letters (J/J/J)
- [x] Weekend colour: print-safe deep red, date number only, no bold red weekday
- [x] Day numbers sized for wall reading (14–16 pt at A1)
- [x] Events: upright, wrap over 2–3 lines, event-day marker
- [x] Note lines: dots / lines / blank option
- [x] Optional ISO week numbers
- [x] Paper sizes: A1 (default), A2, A3 (vector scaling); no A4/Letter

Follow-ups: `test_live_server.py::test_should_close_connection_after_streamed_413` is timing-flaky under load; long words break greedily (no syllable hyphenation).

### PR 2: events format

- [x] Several events per day (today a later line silently overwrites)
- [x] Events typed on the page: `/generate` accepts an `events_text` field as well as the `.txt` upload (same parser, same size limit)
- [x] Date ranges, e.g. `10jul-24jul  Vacation`, drawn as a band
- [ ] Maybe: categories with colours (`#family`) and a legend
- [ ] Maybe: extra date formats (`2027-03-08`, `08.03`)
- [ ] Later / lowest priority: `.ics` import
- Out of scope: public holidays by country

### PR 3: site redesign and SEO

- [x] Mock-up approved 2026-12-11: `doc/mockups/site/` (concrete wall + white sheet, PT Sans, red only for weekends and events; live preview as hero, sticky on desktop; style samples show the title; events typed in a box)
- [x] Build the approved design (CSP-compatible: JS in static files only)
- [x] SEO: titles/descriptions that name the year, real content sections (how it works, events format, printing, FAQ + FAQPage JSON-LD)
- [x] SEO: 1200×630 social image, sitemap lastmod, `HEAD /` support, form default year, year range consistent with server
- [ ] Maybe: per-year pages (`/2027`) if they carry real content
- [ ] App icons and `web/static/README.md` still show the old purple 📅 design
- [ ] Regenerate `web/static/og-image.png` after 1 October each year (`doc/DEPLOYMENT.md`)
