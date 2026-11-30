"""Aggregate selected events and retain bounded evidence in a single pass."""

import zlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import BinaryIO, Generic, Literal, TypeVar

from .inputs import iter_lines, open_source
from .models import ERROR_LEVELS, Filters, Record
from .parsing import ParseError, Parser
from .rules import Rule

Bucket = Literal["minute", "hour", "day"]
Key = TypeVar("Key", str, datetime)
_KEY_CHARS = 512
_SAMPLE_CHARS = 256


@dataclass(frozen=True)
class Limits:
    line_bytes: int = 65536
    keys: int = 256
    buckets: int = 1024
    samples: int = 3

    def __post_init__(self) -> None:
        for name, value, minimum, maximum in (
            ("line bytes", self.line_bytes, 1, 1048576),
            ("keys", self.keys, 1, 4096),
            ("buckets", self.buckets, 1, 4096),
            ("samples", self.samples, 0, 20),
        ):
            if not minimum <= value <= maximum:
                raise ValueError(f"{name} must be between {minimum} and {maximum}")


@dataclass
class Counts:
    events: int = 0
    errors: int = 0


@dataclass
class BoundedCounts(Generic[Key]):
    capacity: int
    rows: dict[Key, Counts] = field(default_factory=dict, init=False)
    omitted_events: int = field(default=0, init=False)
    omitted_errors: int = field(default=0, init=False)

    def add(self, key: Key, is_error: bool = False) -> None:
        row = self.rows.get(key)
        if row is None:
            if len(self.rows) >= self.capacity or (
                isinstance(key, str) and len(key) > _KEY_CHARS
            ):
                self.omitted_events += 1
                self.omitted_errors += is_error
                return
            row = self.rows[key] = Counts()
        row.events += 1
        row.errors += is_error


@dataclass
class Processing:
    input_sources: int
    lines: int = 0
    parsed: int = 0
    malformed: int = 0
    skipped: int = 0
    selected: int = 0
    input_errors: int = 0
    missing_timestamp: int = 0
    selected_missing_timestamp: int = 0


@dataclass(frozen=True)
class ParseExample:
    source: str
    line: int
    category: str


@dataclass(frozen=True)
class InputError:
    source: str
    category: str


@dataclass(frozen=True)
class Evidence:
    message: str
    message_truncated: bool
    source: str
    line: int
    timestamp: datetime | None


@dataclass
class RuleResult:
    rule: Rule
    count: int = 0
    examples: list[Evidence] = field(default_factory=list)

    def observe(self, record: Record, sample_limit: int) -> None:
        if self.rule.matches(record):
            self.count += 1
            if len(self.examples) < sample_limit:
                self.examples.append(
                    Evidence(
                        record.message[:_SAMPLE_CHARS],
                        len(record.message) > _SAMPLE_CHARS,
                        record.source,
                        record.line,
                        record.timestamp,
                    )
                )


def _bucket_start(timestamp: datetime, bucket: Bucket) -> datetime:
    minute = timestamp.minute if bucket == "minute" else 0
    hour = 0 if bucket == "day" else timestamp.hour
    return timestamp.replace(hour=hour, minute=minute, second=0, microsecond=0)


@dataclass
class Analysis:
    sources: tuple[str, ...]
    parser: Parser
    filters: Filters
    limits: Limits
    bucket: Bucket
    rules: list[RuleResult]
    processing: Processing = field(init=False)
    messages: BoundedCounts[str] = field(init=False)
    services: BoundedCounts[str] = field(init=False)
    hosts: BoundedCounts[str] = field(init=False)
    buckets: BoundedCounts[datetime] = field(init=False)
    source_counts: Counter[str] = field(default_factory=Counter, init=False)
    severity_counts: Counter[str] = field(default_factory=Counter, init=False)
    parse_counts: Counter[str] = field(default_factory=Counter, init=False)
    parse_examples: list[ParseExample] = field(default_factory=list, init=False)
    input_errors: list[InputError] = field(default_factory=list, init=False)
    earliest: datetime | None = field(default=None, init=False)
    latest: datetime | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.processing = Processing(len(self.sources))
        self.messages = BoundedCounts(self.limits.keys)
        self.services = BoundedCounts(self.limits.keys)
        self.hosts = BoundedCounts(self.limits.keys)
        self.buckets = BoundedCounts(self.limits.buckets)

    def malformed(self, source: str, line: int, category: str) -> None:
        self.processing.malformed += 1
        self.parse_counts[category] += 1
        if len(self.parse_examples) < self.limits.samples:
            self.parse_examples.append(ParseExample(source, line, category))

    def observe(self, record: Record) -> None:
        self.processing.parsed += 1
        timestamp = record.timestamp
        if timestamp is None:
            self.processing.missing_timestamp += 1
        if not self.filters.matches(record):
            return

        self.processing.selected += 1
        level = record.level or "MISSING"
        self.severity_counts[level] += 1
        self.source_counts[record.source] += 1
        is_error = level in ERROR_LEVELS
        if is_error:
            self.messages.add(record.message)
        if record.service is not None:
            self.services.add(record.service)
        if record.host is not None:
            self.hosts.add(record.host)
        if timestamp is None:
            self.processing.selected_missing_timestamp += 1
        else:
            self.earliest = (
                timestamp if self.earliest is None else min(self.earliest, timestamp)
            )
            self.latest = (
                timestamp if self.latest is None else max(self.latest, timestamp)
            )
            self.buckets.add(_bucket_start(timestamp, self.bucket), is_error)
        for rule in self.rules:
            rule.observe(record, self.limits.samples)


def analyze(
    sources: tuple[str, ...],
    stdin: BinaryIO,
    *,
    parser: Parser = Parser(),
    filters: Filters = Filters(),
    limits: Limits = Limits(),
    bucket: Bucket = "hour",
    rules: tuple[Rule, ...] = (),
) -> Analysis:
    """Read supplied sources in order and continue after source-level errors."""
    if not 1 <= len(sources) <= 128 or sources.count("-") > 1:
        raise ValueError("supply 1–128 sources with standard input listed at most once")
    result = Analysis(
        sources, parser, filters, limits, bucket, [RuleResult(rule) for rule in rules]
    )
    for source in sources:
        try:
            with open_source(source, stdin) as stream:
                for line, raw in enumerate(iter_lines(stream, limits.line_bytes), 1):
                    result.processing.lines += 1
                    if raw is None:
                        result.malformed(source, line, "line_too_long")
                        continue
                    try:
                        value = raw.decode("utf-8")
                        if not value.strip():
                            result.processing.skipped += 1
                            continue
                        record = parser.parse(value, source, line)
                    except UnicodeDecodeError:
                        result.malformed(source, line, "invalid_utf8")
                    except ParseError as exc:
                        result.malformed(source, line, str(exc))
                    else:
                        result.observe(record)
        except (OSError, EOFError, zlib.error) as exc:
            result.processing.input_errors += 1
            result.input_errors.append(
                InputError(
                    source,
                    exc.strerror or str(exc) if isinstance(exc, OSError) else str(exc),
                )
            )
    return result
