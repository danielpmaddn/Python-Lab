"""Normalized log records and filter semantics."""

from dataclasses import dataclass
from datetime import UTC, datetime

LEVELS = (
    "TRACE",
    "DEBUG",
    "INFO",
    "NOTICE",
    "WARNING",
    "ERROR",
    "CRITICAL",
    "ALERT",
    "EMERGENCY",
    "UNKNOWN",
    "MISSING",
)
ERROR_LEVELS = frozenset({"ERROR", "CRITICAL", "ALERT", "EMERGENCY"})


def severity(value: str, *, selector: bool = False) -> str:
    normalized = value.upper()
    normalized = {"WARN": "WARNING", "FATAL": "CRITICAL"}.get(normalized, normalized)
    if normalized in LEVELS and (selector or normalized != "MISSING"):
        return normalized
    if selector:
        raise ValueError(f"unsupported severity {value!r}")
    return "UNKNOWN"


def utc_string(timestamp: datetime | None) -> str | None:
    if timestamp is None:
        return None
    return (
        timestamp.astimezone(UTC)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


@dataclass(frozen=True, slots=True)
class Record:
    timestamp: datetime | None
    level: str | None
    message: str
    source: str
    line: int
    parser: str
    service: str | None = None
    host: str | None = None
    pid: int | None = None


@dataclass(frozen=True)
class Filters:
    levels: frozenset[str] = frozenset()
    start: datetime | None = None
    end: datetime | None = None
    contains: str | None = None
    service: str | None = None
    host: str | None = None
    sources: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        for boundary in (self.start, self.end):
            if boundary is not None and boundary.utcoffset() is None:
                raise ValueError("filter timestamps require an explicit UTC offset")
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ValueError("--start must be at or before --end")

    def matches(self, record: Record) -> bool:
        if self.start is not None or self.end is not None:
            timestamp = record.timestamp
            if timestamp is None:
                return False
            if self.start is not None and timestamp < self.start:
                return False
            if self.end is not None and timestamp > self.end:
                return False
        return (
            (not self.levels or (record.level or "MISSING") in self.levels)
            and (self.contains is None or self.contains in record.message)
            and (self.service is None or self.service == record.service)
            and (self.host is None or self.host == record.host)
            and (not self.sources or record.source in self.sources)
        )
