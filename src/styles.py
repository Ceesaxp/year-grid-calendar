"""Named print styles: curated font combinations for the printed sheet.

Pure data. Every face is a bundled font file stem (see fonts/SHA256SUMS):
OFL licensed, with Cyrillic, static TrueType, and tabular digits by default
on the body faces so day numbers line up down the grid.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PrintStyle:
    """A named set of font file stems used to render one calendar."""

    key: str
    label: str
    description: str
    regular: str
    bold: str
    italic: str
    title: str


STYLES: dict[str, PrintStyle] = {
    style.key: style
    for style in (
        PrintStyle(
            "clear", "Clear", "PT Sans: open and friendly, easy to read at a distance",
            "PT_Sans-Web-Regular", "PT_Sans-Web-Bold", "PT_Sans-Web-Italic",
            "PT_Sans-Web-Bold",
        ),
        PrintStyle(
            "compact", "Compact",
            "IBM Plex Sans Condensed with an Oswald title: fits more event text",
            "IBMPlexSansCondensed-Regular", "IBMPlexSansCondensed-Bold",
            "IBMPlexSansCondensed-Italic", "Oswald-Bold",
        ),
        PrintStyle(
            "classic", "Classic", "Source Serif 4 with a Prata title: a bookish serif",
            "SourceSerif4-Regular", "SourceSerif4-Bold", "SourceSerif4-It",
            "Prata-Regular",
        ),
        PrintStyle(
            "modern", "Modern",
            "IBM Plex Sans with an Unbounded Black title: technical and bold",
            "IBMPlexSans-Regular", "IBMPlexSans-Bold", "IBMPlexSans-Italic",
            "Unbounded-Black",
        ),
        PrintStyle(
            "neutral", "Neutral", "Noto Sans: plain, with the widest script coverage",
            "NotoSans-Regular", "NotoSans-Bold", "NotoSans-Italic", "NotoSans-Bold",
        ),
    )
}

DEFAULT_STYLE = "clear"
