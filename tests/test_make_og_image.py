"""Tests for scripts/make_og_image.py, which renders the social preview images.

Run in a subprocess: the script repoints calendar_core's font paths and
registers fonts, which must not leak into the rest of the suite.
"""

import importlib.util
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO_FONTS

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "make_og_image.py"
PT_SANS = ("PT_Sans-Web-Regular.ttf", "PT_Sans-Web-Bold.ttf")


def pt_sans_dir() -> Path:
    """The repo's fonts/, else $YGC_FONTS_DIR, if it holds PT Sans; else skip."""
    for candidate in (REPO_FONTS, os.environ.get("YGC_FONTS_DIR")):
        if candidate and all((Path(candidate) / name).exists() for name in PT_SANS):
            return Path(candidate)
    pytest.skip("PT Sans not available: run fonts/download_fonts.sh "
                "or set YGC_FONTS_DIR")


def png_size(path: Path) -> tuple[int, int]:
    png = path.read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and png[12:16] == b"IHDR", path
    return struct.unpack(">II", png[16:24])


def test_writes_a_1200_by_630_png_for_each_requested_year(tmp_path):
    if importlib.util.find_spec("pymupdf") is None:
        pytest.skip("PyMuPDF not installed (uv sync --group ogimage)")
    fonts = pt_sans_dir()
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--fonts-dir", str(fonts),
         "--out-dir", str(tmp_path), "--years", "2030", "2031"],
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "og-image-2030.png", "og-image-2031.png"]
    for name in ("og-image-2030.png", "og-image-2031.png"):
        assert png_size(tmp_path / name) == (1200, 630)
