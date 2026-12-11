# Local Development Guide

This guide explains how to run the Year Grid Calendar web service locally without Docker.

## Prerequisites

- Python 3.10 or higher
- pip or uv package manager

## Setup

### 1. Install Dependencies

**Using uv (recommended):**
```bash
uv sync
```

**Using pip:**
```bash
pip install reportlab fastapi uvicorn[standard] python-multipart
```

## Running the Web Service Locally

### Method 1: Direct Python Execution

```bash
cd web
python app.py
```

The service will start on `http://localhost:8000`

### Method 2: Using Uvicorn with Auto-reload

For development with automatic reloading on code changes:

```bash
# From project root
uvicorn web.app:app --host 0.0.0.0 --port 8000 --reload
```

### Method 3: Custom Port

```bash
uvicorn web.app:app --host 127.0.0.1 --port 3000 --reload
```

## Accessing the Service

Once running, open your browser to:

- **Web Interface**: http://localhost:8000
- **Health Check**: http://localhost:8000/health
- **API Docs** (FastAPI auto-generated): http://localhost:8000/docs

## Testing Locally

### Via Web Browser

1. Open http://localhost:8000
2. Fill in the form:
   - Select year
   - Enter optional title
   - Choose a style and paper size (custom fonts under "Advanced")
   - Type events and/or upload an events file (optional)
3. Check the live preview, then click "Download A1 PDF" (the label follows the paper)
4. PDF downloads automatically

### Via curl

**Health check:**
```bash
curl http://localhost:8000/health
```

**Generate calendar:**
```bash
curl -X POST http://localhost:8000/generate \
  -F "year=2026" \
  -F "title=Test Calendar" \
  -F "style=clear" \
  -F "paper=A2" \
  -o test_calendar.pdf
```

**With events file:**
```bash
curl -X POST http://localhost:8000/generate \
  -F "year=2026" \
  -F "events_file=@events.txt" \
  -o test_calendar.pdf
```

**With typed events (merged before any file):**
```bash
curl -X POST http://localhost:8000/generate \
  -F "year=2026" \
  -F $'events_text=01jan  New Year\n10-24jul  Vacation' \
  -o test_calendar.pdf
```

## Development Workflow

### 1. Make Code Changes

Edit files in `src/` for core logic or `web/` for web interface.

### 2. Auto-reload (if using --reload flag)

Changes will be detected automatically and the server will restart.

### 3. Test Changes

Refresh browser or re-run curl commands.

## Project Structure

```
year-grid-calendar/
├── src/
│   └── calendar_core.py      # Core calendar logic (shared)
├── web/
│   └── app.py                 # Web application
└── main.py                    # CLI tool
```

Both `main.py` (CLI) and `web/app.py` (web) import from `src/calendar_core.py`.

## Common Development Tasks

### Run CLI Tool
```bash
./main.py -y 2026 -e events.txt
```

Add `--credit "© 2026 example.org"` for a small credit line under the grid (none by default).

### Run Web Service
```bash
uvicorn web.app:app --reload
```

### Test Core Functions
```bash
python3 << 'EOF'
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "src"))

from calendar_core import RenderOptions, create_calendar_pdf, setup_style

options = RenderOptions(fonts=setup_style("clear"), paper="A3")
create_calendar_pdf("test.pdf", 2026, "Test", {}, options=options)
print("✅ Generated test.pdf")
EOF
```

### Format Code (optional)
```bash
# Install formatter
pip install black

# Format code
black src/ web/ main.py
```

### Build the Web Fonts

The page serves WOFF2 subsets of the 13 bundled TTFs from
`/static/fonts/`. The Docker images build them; locally, run:

```bash
./fonts/download_fonts.sh                       # once, if fonts/*.ttf are missing
uv run --group webfonts python web/build_webfonts.py fonts web/static/fonts
```

`web/build_webfonts.py SRC_DIR OUT_DIR` needs the `webfonts` dependency
group (fontTools with WOFF2 support; `uv sync` installs it with `dev`). It
exits non-zero if a TTF listed in `fonts/SHA256SUMS` is missing from
`SRC_DIR`. It only writes `OUT_DIR/*.woff2` and deletes nothing.
`web/static/fonts/` is gitignored. Its tests run only when the TTFs are in
`fonts/` or in `$YGC_FONTS_DIR`.

Without the built WOFF2s the page still works: the custom font options keep
their `data-family`, but the browser cannot load those faces, so the live
preview draws in `sans-serif`. Build them with the command above.

### Build the Social Preview Images

The page's `og:image` and `twitter:image` point at
`/static/og-image-<year>.png` for the default year when that file exists,
else at the committed generic `og-image.png`. The Docker images build this
year's and next year's; locally, without them, the page uses the fallback.
To build them:

```bash
./fonts/download_fonts.sh                       # once, if fonts/*.ttf are missing
uv run --group ogimage python scripts/make_og_image.py --out-dir web/static
```

`--years 2027 2028` picks the years (default: the default year and the next).
The script needs the `ogimage` dependency group (PyMuPDF; `uv sync` installs
it with `dev`) and PT Sans in `fonts/` or `$YGC_FONTS_DIR`. It writes only
`og-image-<year>.png` files; they are gitignored. Without `--out-dir` it
rewrites the generic `web/static/og-image.png` (`--year`, `--out`). Its test
runs only when PyMuPDF and PT Sans are available.

## Troubleshooting

### Import Errors

**Problem**: `ModuleNotFoundError: No module named 'calendar_core'`

**Solution**: The code adds `src/` to Python path. Run from project root:
```bash
# Wrong (from web/ directory)
cd web && python app.py  # ❌

# Correct (from project root)
python web/app.py  # ✅
# or
uvicorn web.app:app  # ✅
```

### Port Already in Use

**Problem**: `Address already in use`

**Solution**: Use a different port:
```bash
uvicorn web.app:app --port 8001
```

Or find and kill the process using port 8000:
```bash
# macOS/Linux
lsof -ti:8000 | xargs kill -9

# Or use a different port
```

### Font Not Found

**Problem**: The styles print in Helvetica, or a custom font is ignored

**Solution**: Run `./fonts/download_fonts.sh` so the bundled TTFs are in
`fonts/`. Without them every style falls back to Helvetica, and the web
form's custom font menus are empty.

Custom fonts work differently in the CLI and on the web:

- **CLI** (`-r/--font`, `-b/--bold-font`, `-T/--title-font`): each flag takes
  a standard PDF font name (`Helvetica`, `Times-Bold`, `Courier`...) or a
  `.ttf`/`.ttc` file name, with or without the extension (`SourceSerif4-Regular`).
  Files are looked up in `fonts/`, then `~/Library/Fonts`, `/Library/Fonts`
  and `/System/Library/Fonts`; names containing a path are refused. A file
  that is not found or fails to load logs a warning, and that face keeps the
  style's font. The CLI does no coverage check: the standard PDF fonts set
  only WinAnsi (Western European) text. Where a title or event has letters
  the chosen face lacks, it is drawn in a style face that has them, or in
  Noto Sans.
- **Web**: the menus offer only the TTFs in `fonts/` that cover
  `calendar_core.REQUIRED_CHARS` (common European Latin and Cyrillic
  letters). The standard PDF fonts are not offered, and any other name gets
  a 400.

### File Upload Issues

**Problem**: Events file not parsed correctly

**Solution**: Check file format:
```
01jan  New Year
14feb  Valentine's Day
10jul-24jul  Vacation
10-24jul  Same range, short form
```
- Format: `DDMMM<spaces>Event description`, or a range `DDMMM-DDMMM` / `DD-DDMMM`;
  `MMMDD` (`jan05`) also works for any full date
- Ranges that run backwards or across New Year are skipped
- Only the first 1000 event lines and 10 events per day are kept
- Month names are case-insensitive
- Comments start with `#`

## Environment Variables

Optional environment variables:

```bash
# Set log level
export LOG_LEVEL=DEBUG
uvicorn web.app:app --log-level debug

# Set timezone
export TZ=America/New_York
uvicorn web.app:app
```

## Hot Reload Tips

When using `--reload` flag:

**Watched files:**
- `web/app.py`
- `src/calendar_core.py`

**Not watched:**
- Static files (HTML is inline)
- Config files
- Events files

**Trigger reload manually:**
- Save any `.py` file
- Or restart: `Ctrl+C` then re-run

## Production vs Development

### Development (Local)
```bash
uvicorn web.app:app --reload --log-level debug
```

### Production (Docker)
```bash
docker-compose up -d
```

**Differences:**
- Local: Single worker, auto-reload, verbose logging
- Docker: Multiple workers possible, no reload, production logging

## VS Code Setup (Optional)

Create `.vscode/launch.json`:

```json
{
  "version": "0.2.0",
  "configurations": [
    {
      "name": "Web Service",
      "type": "python",
      "request": "launch",
      "module": "uvicorn",
      "args": [
        "web.app:app",
        "--reload",
        "--port",
        "8000"
      ],
      "jinja": true
    }
  ]
}
```

Then press F5 to start debugging.

## Next Steps

- Make changes to `src/calendar_core.py` for calendar logic
- Make changes to `web/app.py` for web interface
- Test locally before deploying to Docker
- See [DEPLOYMENT.md](DEPLOYMENT.md) for production deployment

## Quick Commands Reference

```bash
# Install
uv sync

# Run web (dev)
uvicorn web.app:app --reload

# Run CLI
./main.py -y 2026

# Test
curl http://localhost:8000/health

# Stop
Ctrl+C
```

Happy coding! 🚀
