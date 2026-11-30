"""Render stable summary reports and protect local inputs from report writes."""

import csv
import io
import json
import os
import stat
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO, Literal

from .analysis import Analysis, BoundedCounts
from .models import utc_string

ReportFormat = Literal["text", "json", "csv"]


def _frequency(table: BoundedCounts[str], top: int) -> dict[str, object]:
    rows = sorted(table.rows.items(), key=lambda item: (-item[1].events, item[0]))
    return {
        "rows": [{"value": key, "events": count.events} for key, count in rows[:top]],
        "omitted_events": table.omitted_events,
        "undisplayed_keys": max(0, len(rows) - top),
    }


def _timeline(table: BoundedCounts[datetime]) -> list[dict[str, str | int | None]]:
    return [
        {
            "bucket_start_utc": utc_string(start),
            "events": counts.events,
            "errors": counts.errors,
        }
        for start, counts in sorted(table.rows.items())
    ]


def _json(result: Analysis, top: int, strict: bool) -> str:
    filters = result.filters
    span = (
        result.latest - result.earliest if result.latest and result.earliest else None
    )
    payload = {
        "schema_version": 1,
        "processing": {
            "sources": result.sources,
            "input_format": result.parser.format,
            "input_timezone": str(result.parser.zone)
            if result.parser.zone is not None
            else None,
            "syslog_year": result.parser.year,
            "bucket": result.bucket,
            "limits": asdict(result.limits),
            "top": top,
            "strict": strict,
            "partial": bool(result.input_errors),
            "strict_failed": strict and bool(result.processing.malformed),
        },
        "filters": {
            "severity": sorted(filters.levels),
            "start": utc_string(filters.start),
            "end": utc_string(filters.end),
            "contains": filters.contains,
            "service": filters.service,
            "host": filters.host,
            "source": sorted(filters.sources),
        },
        "statistics": asdict(result.processing),
        "severity_counts": dict(result.severity_counts),
        "frequent_errors": _frequency(result.messages, top),
        "services": _frequency(result.services, top),
        "hosts": _frequency(result.hosts, top),
        "source_counts": dict(result.source_counts),
        "time_range": {
            "earliest": utc_string(result.earliest),
            "latest": utc_string(result.latest),
            "span_seconds": span.total_seconds() if span is not None else None,
        },
        "timeline": {
            "rows": _timeline(result.buckets),
            "omitted_events": result.buckets.omitted_events,
            "omitted_errors": result.buckets.omitted_errors,
        },
        "rules": [
            {
                "id": match.rule.id,
                "description": match.rule.description,
                "threshold": match.rule.threshold,
                "count": match.count,
                "triggered": match.count >= match.rule.threshold,
                "omitted_examples": match.count - len(match.examples),
                "examples": [
                    {**asdict(sample), "timestamp": utc_string(sample.timestamp)}
                    for sample in match.examples
                ],
            }
            for match in result.rules
        ],
        "parse_errors": {
            "counts": dict(result.parse_counts),
            "examples": [asdict(example) for example in result.parse_examples],
            "omitted_examples": result.processing.malformed
            - len(result.parse_examples),
        },
        "input_errors": [asdict(error) for error in result.input_errors],
    }
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def _csv(result: Analysis) -> str:
    with io.StringIO(newline="") as output:
        fields = ("bucket_start_utc", "events", "errors")
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows(_timeline(result.buckets))
        return output.getvalue()


def _text(result: Analysis, top: int, strict: bool) -> str:
    lines = ["Log File Analyzer"]
    if result.input_errors:
        lines.append("Status: partial report (input errors)")
    if strict and result.processing.malformed:
        lines.append("Status: strict validation failed (malformed lines)")
    for key, count in asdict(result.processing).items():
        lines.append(f"{key.replace('_', ' ').capitalize()}: {count}")

    for title, counts in (
        ("Severity distribution", result.severity_counts),
        ("Sources", result.source_counts),
        ("Malformed lines by category", result.parse_counts),
    ):
        if counts:
            lines.append(title)
            lines.extend(f"  {key!r}: {value}" for key, value in sorted(counts.items()))

    for title, table in (
        ("Frequent errors", result.messages),
        ("Services", result.services),
        ("Hosts", result.hosts),
    ):
        if table.rows or table.omitted_events:
            lines.append(title)
            ranked = sorted(
                table.rows.items(), key=lambda item: (-item[1].events, item[0])
            )
            lines.extend(f"  {key!r}: {count.events}" for key, count in ranked[:top])
            lines.append(f"  Events outside retained keys: {table.omitted_events}")
            lines.append(f"  Undisplayed retained keys: {max(0, len(ranked) - top)}")

    if result.earliest and result.latest:
        lines.append(
            f"Time range: {utc_string(result.earliest)} to {utc_string(result.latest)}"
        )
        lines.append(
            f"Span seconds: {(result.latest - result.earliest).total_seconds()}"
        )
    if result.buckets.rows:
        lines.append(f"UTC timeline ({result.bucket})")
        lines.extend(
            f"  {utc_string(start)}: {counts.events} events, {counts.errors} errors"
            for start, counts in sorted(result.buckets.rows.items())
        )
        lines.append(
            f"  Events outside retained buckets: {result.buckets.omitted_events}"
        )

    if result.rules:
        lines.append("Observed rule patterns")
        for match in result.rules:
            label = (
                "threshold reached"
                if match.count >= match.rule.threshold
                else "below threshold"
            )
            lines.append(
                f"  {match.rule.id!r} {match.rule.description!r}: {match.count} ({label})"
            )
            for sample in match.examples:
                suffix = " (clipped)" if sample.message_truncated else ""
                lines.append(
                    f"    {sample.source!r}:{sample.line} {utc_string(sample.timestamp) or '[no time]'}"
                    f" {sample.message!r}{suffix}"
                )
    return "\n".join(lines) + "\n"


def render(result: Analysis, format_name: ReportFormat, top: int, strict: bool) -> str:
    if format_name == "json":
        return _json(result, top, strict)
    if format_name == "csv":
        return _csv(result)
    return _text(result, top, strict)


def _target_metadata(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def write_report(
    output: Path,
    report: str,
    *,
    overwrite: bool,
    protected: tuple[Path, ...],
    stdin: BinaryIO | None = None,
) -> None:
    if os.name == "nt" and (":" in output.name or output.is_reserved()):
        raise ValueError("output must be a regular file path without a named stream")
    target = output.parent.resolve(strict=True) / output.name
    metadata = _target_metadata(target)
    for path in protected:
        if path.resolve() == target:
            raise ValueError("output collides with an input or rules path")
        if metadata is not None:
            try:
                if os.path.samestat(metadata, path.stat()):
                    raise ValueError("output is an alias of an input or rules file")
            except FileNotFoundError:
                pass

    if metadata is None:
        with target.open("x", encoding="utf-8", newline="") as file:
            file.write(report)
        return
    if not overwrite:
        raise FileExistsError(f"output already exists: {str(output)!r}")
    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_nlink != 1
        or getattr(metadata, "st_file_attributes", 0)
        & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("overwrite requires an existing single-link regular file")
    if stdin is not None and os.path.samestat(metadata, os.fstat(stdin.fileno())):
        raise ValueError("output collides with redirected standard input")

    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=target.parent,
            prefix=".log-analyzer-",
            delete=False,
        ) as file:
            temporary = Path(file.name)
            file.write(report)
        temporary.replace(target)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
