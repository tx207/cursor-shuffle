"""Headless command-line entry point for cursor conversion."""
import argparse
from pathlib import Path

from . import ConvertOptions, convert_cursor_file, convert_theme_dir


def main():
    parser = argparse.ArgumentParser(description='Convert a Windows cursor or pack to Xcursor')
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path, help='output file for CUR/ANI, theme directory for a pack')
    parser.add_argument('--scale', type=float, default=1.0)
    parser.add_argument('--shadow', action='store_true')
    args = parser.parse_args()
    options = ConvertOptions(scale=args.scale, shadow=args.shadow)
    if args.source.suffix.lower() in ('.cur', '.ani'):
        convert_cursor_file(args.source, args.destination, options)
    else:
        convert_theme_dir(args.source, args.destination, options=options)


if __name__ == '__main__':
    main()
