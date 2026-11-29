"""Walk a directory and aggregate metadata for the selected regular files."""

import os
import stat
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

SortField = Literal["path", "size", "modified"]
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class FileRecord:
    relative_path: str
    name: str
    extension: str
    size_bytes: int
    modified_ns: int

    @property
    def modified_utc(self) -> str:
        timestamp = _EPOCH + timedelta(microseconds=self.modified_ns // 1_000)
        return timestamp.isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Filters:
    extensions: frozenset[str] = frozenset()
    min_size: int | None = None
    max_size: int | None = None

    def __post_init__(self) -> None:
        normalized = frozenset(normalize_extension(value) for value in self.extensions)
        object.__setattr__(self, "extensions", normalized)
        if any(
            size is not None and size < 0 for size in (self.min_size, self.max_size)
        ):
            raise ValueError("size bounds must be nonnegative")
        if (
            self.min_size is not None
            and self.max_size is not None
            and self.min_size > self.max_size
        ):
            raise ValueError("minimum size cannot exceed maximum size")

    def matches(self, record: FileRecord) -> bool:
        return (
            (not self.extensions or record.extension in self.extensions)
            and (self.min_size is None or record.size_bytes >= self.min_size)
            and (self.max_size is None or record.size_bytes <= self.max_size)
        )


def normalize_extension(value: str) -> str:
    """Accept an optional leading dot and an empty extension selector."""
    extension = value.removeprefix(".").casefold()
    if value and (
        not extension or any(char in "./\\\x00" or char.isspace() for char in extension)
    ):
        raise ValueError(f"invalid extension selector {value!r}")
    return extension


def file_extension(name: str) -> str:
    """Use the last nonempty suffix after the leading dots."""
    stem, dot, suffix = name.lstrip(".").rpartition(".")
    return suffix.casefold() if stem and dot else ""


@dataclass(frozen=True)
class ScanError:
    relative_path: str
    operation: str
    message: str


@dataclass(frozen=True)
class ExtensionStats:
    file_count: int
    total_bytes: int


@dataclass(frozen=True)
class Summary:
    file_count: int
    directories_visited: int
    total_bytes: int
    average_bytes: float | None
    largest_file: FileRecord | None
    smallest_file: FileRecord | None
    by_extension: dict[str, ExtensionStats]
    filtered_out: int
    skipped_entries: int
    scan_errors: int


@dataclass(frozen=True)
class Inventory:
    records: list[FileRecord]
    summary: Summary
    errors: list[ScanError]
    filters: Filters
    sort: SortField
    descending: bool


def _is_link(metadata: os.stat_result) -> bool:
    attributes = getattr(metadata, "st_file_attributes", 0)
    return stat.S_ISLNK(metadata.st_mode) or bool(
        attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def resolve_root(path: Path) -> Path:
    """Reject a symbolic link or reparse point as the final root component."""
    metadata = path.lstat()
    if _is_link(metadata) or not stat.S_ISDIR(metadata.st_mode):
        raise NotADirectoryError(f"scan root must be a directory: {str(path)!r}")
    return path.resolve(strict=True)


def _error(path: Path, operation: str, exc: OSError) -> ScanError:
    return ScanError(path.as_posix(), operation, exc.strerror or str(exc))


def _summary(
    records: list[FileRecord], visited: int, filtered: int, skipped: int, errors: int
) -> Summary:
    counts: dict[str, ExtensionStats] = {}
    total = 0
    for record in records:
        stats = counts.get(record.extension, ExtensionStats(0, 0))
        counts[record.extension] = ExtensionStats(
            stats.file_count + 1, stats.total_bytes + record.size_bytes
        )
        total += record.size_bytes

    return Summary(
        file_count=len(records),
        directories_visited=visited,
        total_bytes=total,
        average_bytes=total / len(records) if records else None,
        largest_file=min(
            records, key=lambda row: (-row.size_bytes, row.relative_path), default=None
        ),
        smallest_file=min(
            records, key=lambda row: (row.size_bytes, row.relative_path), default=None
        ),
        by_extension=dict(sorted(counts.items())),
        filtered_out=filtered,
        skipped_entries=skipped,
        scan_errors=errors,
    )


def scan(
    root: Path,
    filters: Filters = Filters(),
    *,
    sort: SortField = "path",
    descending: bool = False,
) -> Inventory:
    """Scan a directory, retaining partial results after recoverable errors."""
    root = resolve_root(root)
    if sort not in ("path", "size", "modified"):
        raise ValueError(f"invalid sort field {sort!r}")

    records: list[FileRecord] = []
    errors: list[ScanError] = []
    pending = [Path(".")]
    visited = filtered = skipped = 0
    while pending:
        directory = pending.pop()
        try:
            # Recheck queued directories before opening them.
            metadata = (root / directory).lstat()
            if _is_link(metadata) or not stat.S_ISDIR(metadata.st_mode):
                errors.append(
                    ScanError(
                        directory.as_posix(), "scan directory", "directory changed"
                    )
                )
                continue
            with os.scandir(root / directory) as entries:
                visited += 1
                for entry in entries:
                    relative = directory / entry.name
                    try:
                        metadata = entry.stat(follow_symlinks=False)
                    except OSError as exc:
                        errors.append(_error(relative, "stat", exc))
                        continue
                    if _is_link(metadata):
                        skipped += 1
                    elif stat.S_ISDIR(metadata.st_mode):
                        pending.append(relative)
                    elif stat.S_ISREG(metadata.st_mode):
                        record = FileRecord(
                            relative.as_posix(),
                            entry.name,
                            file_extension(entry.name),
                            metadata.st_size,
                            metadata.st_mtime_ns,
                        )
                        if filters.matches(record):
                            records.append(record)
                        else:
                            filtered += 1
                    else:
                        skipped += 1
        except OSError as exc:
            errors.append(_error(directory, "scan directory", exc))

    records.sort(
        key=lambda row: row.relative_path, reverse=descending and sort == "path"
    )
    if sort == "size":
        records.sort(key=lambda row: row.size_bytes, reverse=descending)
    elif sort == "modified":
        records.sort(key=lambda row: row.modified_ns, reverse=descending)
    errors.sort(key=lambda error: (error.relative_path, error.operation, error.message))

    return Inventory(
        records,
        _summary(records, visited, filtered, skipped, len(errors)),
        errors,
        filters,
        sort,
        descending,
    )
