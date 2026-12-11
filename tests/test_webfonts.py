"""Tests for web/build_webfonts.py: WOFF2 subsets of the bundled TTFs."""

from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from conftest import REPO_FONTS, bundled_fonts_dir
from web import build_webfonts



def listed_ttfs() -> list[str]:
    return build_webfonts.listed_ttfs(REPO_FONTS / "SHA256SUMS")


def source_dir() -> Path:
    return bundled_fonts_dir()


def test_sha256sums_lists_the_thirteen_ttfs():
    names = listed_ttfs()
    assert len(names) == 13
    assert all(n.endswith(".ttf") for n in names)
    assert "PT_Sans-Web-Regular.ttf" in names


def test_unicode_ranges_cover_latin_cyrillic_and_punctuation():
    codepoints = build_webfonts.subset_unicodes()
    for char in "AzÿŒœıˆ˚˜–—‘’“”…€№™−АЯаяЁёЄєІіЇїЎўҐґ":
        assert ord(char) in codepoints, char
    assert 0x0180 not in codepoints  # ƀ (Latin Extended-B): outside the subset


def test_unicode_ranges_cover_latin_extended_a_and_romanian_comma_below():
    codepoints = build_webfonts.subset_unicodes()
    assert set(range(0x0100, 0x0180)) <= codepoints  # Latin Extended-A
    for char in "ąćęłńśźżčřšžőűăĞğŒœȘșȚț":
        assert ord(char) in codepoints, char


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("webfonts") / "fonts"
    assert build_webfonts.main([str(source_dir()), str(out)]) == 0
    return out


def test_builds_one_woff2_per_ttf_under_120_kb(built):
    files = sorted(built.iterdir())
    assert [f.name for f in files] == sorted(
        n.removesuffix(".ttf") + ".woff2" for n in listed_ttfs())
    for f in files:
        assert f.stat().st_size < 120 * 1024, (f.name, f.stat().st_size)


def test_each_woff2_loads_and_has_cyrillic_zhe_and_euro(built):
    for f in built.iterdir():
        font = TTFont(f)
        assert font.flavor == "woff2", f.name
        cmap = font.getBestCmap()
        assert 0x0416 in cmap, f.name  # Ж
        assert 0x20AC in cmap, f.name  # €
        if f.stem != "Prata-Regular":  # Prata lacks most of Latin Extended-A
            assert {0x0105, 0x0107, 0x0219} <= set(cmap), f.name  # ą ć ș


def features(font, table):
    if table not in font:
        return set()
    return {r.FeatureTag for r in font[table].table.FeatureList.FeatureRecord}


def tnum_inputs(font) -> set[str]:
    """Glyphs that the font's tnum feature substitutes."""
    gsub = font["GSUB"].table
    lookups = {i for r in gsub.FeatureList.FeatureRecord if r.FeatureTag == "tnum"
               for i in r.Feature.LookupListIndex}
    inputs = set()
    for i in lookups:
        for sub in gsub.LookupList.Lookup[i].SubTable:
            inputs.update(getattr(getattr(sub, "ExtSubTable", sub), "mapping", {}))
    return inputs


def test_subset_options_keep_tnum_and_kern():
    assert {"tnum", "kern"} <= set(build_webfonts.subset_options().layout_features)


def test_keeps_tnum_wherever_it_applies_to_glyphs_in_the_subset(built):
    # Fonts whose default figures are already tabular (Source Serif 4) map
    # only figures outside the subset, so their tnum is rightly dropped.
    for f in built.iterdir():
        source = TTFont(source_dir() / (f.stem + ".ttf"))
        if "tnum" not in features(source, "GSUB"):
            continue
        out = TTFont(f)
        if tnum_inputs(source) & set(out.getGlyphOrder()):
            assert "tnum" in features(out, "GSUB"), f.name


def test_keeps_kerning_where_the_source_has_it(built):
    for f in built.iterdir():
        source = TTFont(source_dir() / (f.stem + ".ttf"))
        if "kern" in features(source, "GPOS"):
            assert "kern" in features(TTFont(f), "GPOS"), f.name


def test_exits_non_zero_when_a_listed_ttf_is_missing(tmp_path, capsys):
    src = tmp_path / "src"
    src.mkdir()
    (src / "PT_Sans-Web-Regular.ttf").write_bytes(b"not checked: run stops first")
    out = tmp_path / "out"
    assert build_webfonts.main([str(src), str(out)]) != 0
    assert "missing" in capsys.readouterr().err
    assert not out.exists()  # nothing written
    assert [p.name for p in src.iterdir()] == ["PT_Sans-Web-Regular.ttf"]  # nothing removed


# --- SHA256SUMS validation ---------------------------------------------------

HASH = "0" * 64


def sums_file(tmp_path, *lines: str) -> Path:
    path = tmp_path / "SHA256SUMS"
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return path


def test_listed_ttfs_accepts_plain_and_binary_mode_lines(tmp_path):
    sums = sums_file(tmp_path, f"{HASH}  A-Regular.ttf", f"{HASH} *B-Bold.ttf", "")
    assert build_webfonts.listed_ttfs(sums) == ["A-Regular.ttf", "B-Bold.ttf"]


@pytest.mark.parametrize("lines, reason", [
    ([f"{HASH}  ../evil.ttf"], "plain file name"),
    ([f"{HASH}  sub/A.ttf"], "plain file name"),
    ([f"{HASH}  /etc/A.ttf"], "plain file name"),
    ([f"{HASH}  .."], "plain file name"),
    ([f"{HASH}  A-Regular.otf"], ".ttf"),
    ([f"{HASH}  A-Regular.ttf", f"{HASH}  A-Regular.ttf"], "duplicate"),
    ([f"{HASH}  A-Regular.ttf", f"{HASH} *A-Regular.ttf"], "duplicate"),
    ([f"{HASH}  A-Regular.ttf", f"{HASH}  a-regular.ttf"], "duplicate"),
    ([f"{HASH}  A-Regular.ttf extra"], "malformed"),
    (["A-Regular.ttf"], "malformed"),
    ([f"{HASH[:-1]}  A-Regular.ttf"], "malformed"),
    ([f"{'g' * 64}  A-Regular.ttf"], "malformed"),
])
def test_listed_ttfs_rejects_bad_lines(tmp_path, lines, reason):
    with pytest.raises(build_webfonts.SumsError) as excinfo:
        build_webfonts.listed_ttfs(sums_file(tmp_path, *lines))
    message = str(excinfo.value)
    assert reason in message and "line" in message, message


def test_exits_non_zero_on_a_bad_sums_file_and_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(build_webfonts, "SHA256SUMS",
                        sums_file(tmp_path, f"{HASH}  ../evil.ttf"))
    src = tmp_path / "src"
    src.mkdir()
    out = tmp_path / "out"
    assert build_webfonts.main([str(src), str(out)]) == 1
    err = capsys.readouterr().err
    assert "SHA256SUMS" in err and "../evil.ttf" in err, err
    assert not out.exists()
