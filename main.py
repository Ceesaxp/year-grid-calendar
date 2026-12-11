#!/usr/bin/env python3
"""CLI wrapper for year grid calendar generator."""

import argparse
import logging
import sys
from pathlib import Path

from reportlab.lib.units import mm

# Add src directory to path
sys.path.insert(0, str(Path(__file__).parent / "src"))

from calendar_core import (
    GRID_HEIGHT,
    GRID_WIDTH,
    NOTES_MODES,
    PAPER_SIZES,
    FontSet,
    RenderOptions,
    create_calendar_pdf,
    generate_calendar_cells,
    paper_scale,
    parse_events_file,
    setup_style,
    with_font_overrides,
)
from styles import DEFAULT_STYLE, STYLES


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Generate a year calendar PDF (landscape, A1, A2 or A3)"
    )
    parser.add_argument(
        "-y",
        "--year",
        type=int,
        default=2026,
        help="Year to generate calendar for (default: 2026)",
    )
    parser.add_argument(
        "-s",
        "--style",
        choices=list(STYLES),
        default=DEFAULT_STYLE,
        help=f"Print style (default: {DEFAULT_STYLE}): "
        + "; ".join(f"{s.key}: {s.description}" for s in STYLES.values()),
    )
    parser.add_argument(
        "-p",
        "--paper",
        choices=list(PAPER_SIZES),
        default="A1",
        help="Paper size, landscape (default: A1)",
    )
    parser.add_argument(
        "--notes",
        choices=list(NOTES_MODES),
        default="lines",
        help="Note marks in day cells (default: lines)",
    )
    parser.add_argument(
        "--week-numbers",
        action="store_true",
        help="Show ISO week numbers on Mondays",
    )
    parser.add_argument(
        "--credit",
        type=str,
        default=None,
        metavar="TEXT",
        help="Small credit line under the grid's bottom-right corner (default: none)",
    )
    parser.add_argument(
        "-r",
        "--font",
        type=str,
        default=None,
        help="Override the style's regular font (name or filename)",
    )
    parser.add_argument(
        "-b",
        "--bold-font",
        type=str,
        default=None,
        help="Override the style's bold font (name or filename)",
    )
    parser.add_argument(
        "-T",
        "--title-font",
        type=str,
        default=None,
        help="Override the style's title font (name or filename)",
    )
    parser.add_argument(
        "-t", "--title", type=str, default=None, help="Title text (default: YEAR)"
    )
    parser.add_argument(
        "-e",
        "--events",
        type=str,
        default=None,
        help="Events file path (lines: DDMMM, DDMMM-DDMMM or DD-DDMMM, then the "
        "event description; MMMDD also works for any full date)",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=str,
        default=None,
        help="Output PDF filename (default: calendar_YEAR.pdf)",
    )
    return parser.parse_args()


def build_fonts(args) -> FontSet:
    """The style's faces, with any -r/-b/-T overrides applied."""
    return with_font_overrides(
        setup_style(args.style), args.font, args.bold_font, args.title_font
    )


def main():
    """Main CLI entry point."""
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    options = RenderOptions(
        fonts=build_fonts(args),
        paper=args.paper,
        notes=args.notes,
        week_numbers=args.week_numbers,
        credit=args.credit,
    )

    # Parse events file if provided
    events = parse_events_file(args.events, args.year)
    if events:
        print(f"Loaded {len(events)} events from {args.events}")

    # Set default title and output filename
    title = args.title if args.title else str(args.year)
    output = args.output if args.output else f"calendar_{args.year}.pdf"

    # Generate calendar
    create_calendar_pdf(output, args.year, title, events, options=options)
    cells = len(generate_calendar_cells(args.year, events))
    print_summary(output, args.year, title, len(events), cells, args.style, options)


def print_summary(output, year, title, event_count, cells, style, options):
    """Print what was generated (CLI only; the library never logs titles)."""
    fonts = options.fonts
    page_width, page_height = PAPER_SIZES[options.paper]
    scale = paper_scale(options.paper)
    print(f"✅ Created {output}")
    print(f"   Title: '{title}'")
    print(f"   Year: {year}")
    print(f"   Events: {event_count}")
    print(f"   Style: {style} ({fonts.regular}, {fonts.bold}, title {fonts.title})")
    print(f"   Page size: {page_width/mm:.0f} x {page_height/mm:.0f} mm "
          f"({options.paper} landscape)")
    print(f"   Grid size: {GRID_WIDTH*scale/mm:.0f} x {GRID_HEIGHT*scale/mm:.0f} mm")
    print(f"   Cells: {cells}")


if __name__ == "__main__":
    main()
