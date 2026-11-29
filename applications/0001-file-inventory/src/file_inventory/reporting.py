"""Format reports and write them to explicitly chosen destinations."""

import csv
import io
import json
import os
import stat
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from .inventory import FileRecord, Inventory

ReportFormat = Literal["text", "json", "csv"]
_FIELDS = ("relative_path", "name", "extension", "size_bytes", "modified_utc")


def _record(row: FileRecord) -> dict[str, str | int]:
    return {
        "relative_path": row.relative_path,
        "name": row.name,
        "extension": row.extension,
        "size_bytes": row.size_bytes,
        "modified_utc": row.modified_utc,
    }


def _json(inventory: Inventory) -> str:
    summary = asdict(inventory.summary)
    largest = inventory.summary.largest_file
    smallest = inventory.summary.smallest_file
    summary["largest_file"] = _record(largest) if largest is not None else None
    summary["smallest_file"] = _record(smallest) if smallest is not None else None
    return (
        json.dumps(
            {
                "scan": {
                    "filters": {
                        "extensions": sorted(inventory.filters.extensions),
                        "min_size": inventory.filters.min_size,
                        "max_size": inventory.filters.max_size,
                    },
                    "sort": inventory.sort,
                    "descending": inventory.descending,
                    "complete": not inventory.errors,
                },
                "summary": summary,
                "files": [_record(row) for row in inventory.records],
                "errors": [asdict(error) for error in inventory.errors],
            },
            indent=2,
            ensure_ascii=True,
        )
        + "\n"
    )


def _csv(inventory: Inventory) -> str:
    with io.StringIO(newline="") as output:
        writer = csv.DictWriter(output, fieldnames=_FIELDS)
        writer.writeheader()
        for row in inventory.records:
            writer.writerow(_record(row))
        return output.getvalue()


def _file_label(row: FileRecord | None) -> str:
    if row is None:
        return "n/a"
    return f"{row.relative_path!r} ({row.size_bytes} bytes)"


def _text(inventory: Inventory) -> str:
    summary = inventory.summary
    average = "n/a" if summary.average_bytes is None else f"{summary.average_bytes:.2f}"
    lines = [
        "File Inventory",
        f"Files included: {summary.file_count}",
        f"Directories visited: {summary.directories_visited}",
        f"Total apparent bytes: {summary.total_bytes}",
        f"Average bytes: {average}",
        f"Largest file: {_file_label(summary.largest_file)}",
        f"Smallest file: {_file_label(summary.smallest_file)}",
        f"Files excluded by filters: {summary.filtered_out}",
        f"Entries skipped: {summary.skipped_entries}",
        f"Scan errors: {summary.scan_errors}",
    ]
    if summary.by_extension:
        lines.append("By extension:")
        for extension, stats in summary.by_extension.items():
            label = repr(extension) if extension else "(none)"
            lines.append(
                f"  {label}: {stats.file_count} files, {stats.total_bytes} bytes"
            )
    return "\n".join(lines) + "\n"


def render_report(inventory: Inventory, format_name: ReportFormat) -> str:
    """Render a report without accessing the filesystem."""
    if format_name == "csv":
        return _csv(inventory)
    if format_name == "json":
        return _json(inventory)
    return _text(inventory)


def write_report(output: Path, root: Path, report: str, *, overwrite: bool) -> None:
    """Create the report exclusively or replace an eligible external destination."""
    if os.name == "nt" and (":" in output.name or output.is_reserved()):
        raise ValueError("output must be a regular file path without a named stream")
    target = output.parent.resolve(strict=True) / output.name
    try:
        metadata = target.lstat()
    except FileNotFoundError:
        with target.open(
            "x", encoding="utf-8", errors="backslashreplace", newline=""
        ) as file:
            file.write(report)
        return

    if not overwrite:
        raise FileExistsError(f"output already exists: {str(output)!r}")
    if (
        target.is_relative_to(root.resolve(strict=True))
        or not stat.S_ISREG(metadata.st_mode)
        or metadata.st_nlink != 1
        or getattr(metadata, "st_file_attributes", 0)
        & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError(
            "overwrite requires an existing regular file with one link outside the scan root"
        )

    # Write beside the destination so replacement stays on the same filesystem.
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            errors="backslashreplace",
            newline="",
            dir=target.parent,
            prefix=".file-inventory-",
            delete=False,
        ) as file:
            temporary = Path(file.name)
            file.write(report)
        temporary.replace(target)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
