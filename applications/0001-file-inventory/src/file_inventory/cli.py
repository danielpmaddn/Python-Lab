"""Parse CLI options and map inventory outcomes to process exit codes."""

import argparse
import os
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

from .inventory import Filters, resolve_root, scan
from .reporting import render_report, write_report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="file-inventory", description="Inventory regular files under a directory."
    )
    parser.add_argument("directory", help="directory to scan")
    parser.add_argument("--format", choices=("text", "json", "csv"), default="text")
    parser.add_argument(
        "--output", type=Path, help="report path (default: standard output)"
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="allow replacing an eligible external report",
    )
    parser.add_argument(
        "--extension",
        action="append",
        default=[],
        help="select a suffix, repeat to include more",
    )
    parser.add_argument("--min-size", type=int, help="inclusive minimum size in bytes")
    parser.add_argument("--max-size", type=int, help="inclusive maximum size in bytes")
    parser.add_argument("--sort", choices=("path", "size", "modified"), default="path")
    parser.add_argument(
        "--descending", action="store_true", help="reverse the primary sort"
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('file-inventory')}"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run a scan and emit a report, using stderr for diagnostics."""
    parser = _parser()
    options = parser.parse_args(argv)
    if options.overwrite and options.output is None:
        parser.error("--overwrite requires --output")
    if not options.directory:
        parser.error("directory must not be empty")
    try:
        filters = Filters(
            frozenset(options.extension), options.min_size, options.max_size
        )
    except ValueError as exc:
        parser.error(str(exc))

    try:
        root = resolve_root(Path(options.directory))
        inventory = scan(
            root, filters, sort=options.sort, descending=options.descending
        )
        for error in inventory.errors:
            print(
                f"file-inventory: {error.operation} {error.relative_path!r}: {error.message}",
                file=sys.stderr,
            )
        report = render_report(inventory, options.format)
        if options.output is None:
            sys.stdout.buffer.write(report.encode("utf-8", errors="backslashreplace"))
            sys.stdout.buffer.flush()
        else:
            write_report(options.output, root, report, overwrite=options.overwrite)
    except BrokenPipeError:
        # Redirect the descriptor before interpreter shutdown can retry the flush.
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
        return 1
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"file-inventory: {exc}", file=sys.stderr)
        return 1
    return int(bool(inventory.errors))
