"""Validate options, analyze local sources, and emit the requested summary."""

import argparse
import os
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

from .analysis import Limits, analyze
from .models import Filters, severity
from .parsing import ParseError, Parser, input_zone, parse_timestamp
from .reporting import render, write_report
from .rules import load_rules


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="log-analyzer",
        description="Stream local logs and summarize selected events.",
    )
    parser.add_argument(
        "sources", nargs="+", metavar="SOURCE", help="log path or - for standard input"
    )
    parser.add_argument(
        "--input-format",
        default="generic",
        choices=("generic", "python", "jsonl", "syslog", "plain"),
    )
    parser.add_argument(
        "--input-timezone",
        metavar="ZONE",
        help="UTC or fixed offset for naive timestamps",
    )
    parser.add_argument(
        "--syslog-year", type=int, help="explicit year for traditional syslog"
    )
    parser.add_argument(
        "--severity", action="append", default=[], help="select severity (repeatable)"
    )
    parser.add_argument("--start", help="inclusive ISO 8601 start with explicit offset")
    parser.add_argument("--end", help="inclusive ISO 8601 end with explicit offset")
    parser.add_argument("--contains", help="case-sensitive literal message substring")
    parser.add_argument("--service", help="exact service or logger name")
    parser.add_argument("--host", help="exact hostname")
    parser.add_argument(
        "--source",
        action="append",
        default=[],
        help="exact supplied source label (repeatable)",
    )
    parser.add_argument("--bucket", choices=("minute", "hour", "day"), default="hour")
    parser.add_argument(
        "--top", type=int, default=10, help="maximum displayed keys per ranked table"
    )
    parser.add_argument(
        "--max-keys", type=int, default=256, help="retained keys per ranked table"
    )
    parser.add_argument(
        "--max-buckets", type=int, default=1024, help="retained UTC time buckets"
    )
    parser.add_argument(
        "--max-line-bytes", type=int, default=65536, help="limit before UTF-8 decoding"
    )
    parser.add_argument(
        "--samples",
        type=int,
        default=3,
        help="maximum parse examples and evidence per rule",
    )
    parser.add_argument("--rules", type=Path, help="JSON rule configuration")
    parser.add_argument(
        "--strict", action="store_true", help="return 1 after reporting malformed lines"
    )
    parser.add_argument("--format", choices=("text", "json", "csv"), default="text")
    parser.add_argument(
        "--output", type=Path, help="report path (default: standard output)"
    )
    parser.add_argument(
        "--overwrite", action="store_true", help="allow replacing an eligible report"
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('log-analyzer')}"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    options = parser.parse_args(argv)
    sources = tuple(options.sources)
    if not 1 <= len(sources) <= 128 or sources.count("-") > 1 or "" in sources:
        parser.error(
            "supply 1–128 nonempty sources with standard input listed at most once"
        )
    if options.overwrite and options.output is None:
        parser.error("--overwrite requires --output")
    if options.syslog_year is not None and options.input_format != "syslog":
        parser.error("--syslog-year requires --input-format syslog")
    if not 1 <= options.top <= 4096:
        parser.error("--top must be between 1 and 4096")
    if set(options.source).difference(sources):
        parser.error("--source must exactly match a supplied source label")

    try:
        zone = (
            input_zone(options.input_timezone)
            if options.input_timezone is not None
            else None
        )
        log_parser = Parser(options.input_format, zone, options.syslog_year)
        filters = Filters(
            frozenset(severity(level, selector=True) for level in options.severity),
            parse_timestamp(options.start) if options.start is not None else None,
            parse_timestamp(options.end) if options.end is not None else None,
            options.contains,
            options.service,
            options.host,
            frozenset(options.source),
        )
        limits = Limits(
            options.max_line_bytes,
            options.max_keys,
            options.max_buckets,
            options.samples,
        )
        rules = load_rules(options.rules) if options.rules is not None else ()
    except ParseError:
        parser.error(
            "--start and --end require valid ISO 8601 timestamps with explicit offsets"
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    stdin = sys.stdin.buffer
    result = analyze(
        sources,
        stdin,
        parser=log_parser,
        filters=filters,
        limits=limits,
        bucket=options.bucket,
        rules=rules,
    )
    for error in result.input_errors:
        print(
            f"log-analyzer: input {error.source!r}: {error.category!r}", file=sys.stderr
        )
    if result.processing.malformed:
        categories = ", ".join(
            f"{name}={count}" for name, count in sorted(result.parse_counts.items())
        )
        print(f"log-analyzer: malformed lines ({categories})", file=sys.stderr)
    if result.buckets.omitted_events:
        print(
            f"log-analyzer: {result.buckets.omitted_events} events outside retained time buckets",
            file=sys.stderr,
        )
    report = render(result, options.format, options.top, options.strict)
    try:
        if options.output is None:
            sys.stdout.buffer.write(report.encode("utf-8"))
            sys.stdout.buffer.flush()
        else:
            protected = tuple(Path(source) for source in sources if source != "-")
            if options.rules is not None:
                protected += (options.rules,)
            write_report(
                options.output,
                report,
                overwrite=options.overwrite,
                protected=protected,
                stdin=stdin if "-" in sources else None,
            )
    except BrokenPipeError:
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
        return 1
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"log-analyzer: output failure: {str(exc)!r}", file=sys.stderr)
        return 1
    return int(
        bool(result.input_errors or (options.strict and result.processing.malformed))
    )
