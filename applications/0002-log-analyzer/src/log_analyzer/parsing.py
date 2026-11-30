"""Recognize explicitly selected formats and normalize their fields."""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from typing import Literal, Never

from .models import Record, severity

InputFormat = Literal["generic", "python", "jsonl", "syslog", "plain"]

_ISO = (
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:[.,][0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?"
)
_GENERIC = re.compile(rf"({_ISO})[ \t]+([^ \t]+)(?:[ \t](.*))?")
_PYTHON = re.compile(rf"({_ISO}) - ([^\s]+) - ([^\s]+)(?: - (.*))")
_SYSLOG = re.compile(
    r"([A-Z][a-z]{2})[ ]{1,2}([0-9]{1,2}) ([0-9]{2}:[0-9]{2}:[0-9]{2})"
    r" ([^\s]+) ([^\s:\[\]]+)(?:\[([0-9]{1,10})\])?:(?: (.*))?"
)
_MONTHS = {
    name: index
    for index, name in enumerate(
        "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1
    )
}
_OFFSET = re.compile(r"([+-])([0-9]{2}):([0-9]{2})")


class ParseError(ValueError):
    """A classification suitable for aggregate diagnostics."""


def input_zone(value: str) -> timezone:
    if value == "UTC":
        return UTC
    match = _OFFSET.fullmatch(value)
    if match is None:
        raise ValueError("input timezone must be UTC or a fixed offset such as +02:00")
    sign, hours, minutes = match.groups()
    if int(hours) > 23 or int(minutes) > 59:
        raise ValueError("UTC offset is out of range")
    if value == "-00:00":
        raise ValueError("-00:00 denotes an unknown UTC offset")
    delta = timedelta(hours=int(hours), minutes=int(minutes))
    return timezone(delta if sign == "+" else -delta)


def parse_timestamp(value: str, zone: tzinfo | None = None) -> datetime:
    if re.fullmatch(_ISO, value) is None:
        raise ParseError("invalid_timestamp")
    try:
        if value[-6:-5] in {"+", "-"}:
            input_zone(value[-6:])
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is None:
            if zone is None:
                raise ParseError("missing_timezone")
            timestamp = timestamp.replace(tzinfo=zone)
        return timestamp.astimezone(UTC)
    except ParseError:
        raise
    except (ValueError, OverflowError) as exc:
        raise ParseError("invalid_timestamp") from exc


def _reject_constant(value: str) -> Never:
    raise ValueError(f"invalid JSON constant {value!r}")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def decode_json(text: str) -> object:
    """Decode JSON with a single interpretation per object key."""
    return json.loads(
        text, parse_constant=_reject_constant, object_pairs_hook=_unique_object
    )


def _json_log(text: str, source: str, line: int, zone: tzinfo | None) -> Record:
    try:
        data = decode_json(text)
    except (ValueError, RecursionError) as exc:
        raise ParseError("invalid_json") from exc
    if not isinstance(data, dict):
        raise ParseError("expected_json_object")
    timestamp, level, message = (
        data.get(key) for key in ("timestamp", "level", "message")
    )
    if (
        not isinstance(timestamp, str)
        or not isinstance(level, str)
        or not level.strip()
    ):
        raise ParseError("invalid_required_field")
    if not isinstance(message, str):
        raise ParseError("invalid_required_field")
    service, host, pid = (data.get(key) for key in ("service", "host", "pid"))
    if any(
        value is not None and (not isinstance(value, str) or not value)
        for value in (service, host)
    ):
        raise ParseError("invalid_optional_field")
    if pid is not None and (type(pid) is not int or not 0 <= pid <= 2**31 - 1):
        raise ParseError("invalid_optional_field")
    return Record(
        parse_timestamp(timestamp, zone),
        severity(level),
        message,
        source,
        line,
        "jsonl",
        service,
        host,
        pid,
    )


@dataclass(frozen=True)
class Parser:
    format: InputFormat = "generic"
    zone: tzinfo | None = None
    year: int | None = None

    def __post_init__(self) -> None:
        if self.format == "syslog" and (
            self.zone is None or self.year is None or not 1 <= self.year <= 9999
        ):
            raise ValueError(
                "syslog requires --input-timezone and --syslog-year (1–9999)"
            )

    def parse(self, text: str, source: str, line: int) -> Record:
        if self.format == "plain":
            return Record(None, None, text, source, line, self.format)
        if self.format == "jsonl":
            return _json_log(text, source, line, self.zone)
        if self.format == "generic":
            match = _GENERIC.fullmatch(text)
            if match is None:
                raise ParseError("invalid_generic_record")
            stamp, level, message = match.groups()
            return Record(
                parse_timestamp(stamp, self.zone),
                severity(level),
                message or "",
                source,
                line,
                self.format,
            )
        if self.format == "python":
            match = _PYTHON.fullmatch(text)
            if match is None:
                raise ParseError("invalid_python_record")
            stamp, service, level, message = match.groups()
            return Record(
                parse_timestamp(stamp, self.zone),
                severity(level),
                message,
                source,
                line,
                self.format,
                service,
            )

        match = _SYSLOG.fullmatch(text)
        if match is None:
            raise ParseError("invalid_syslog_record")
        month, day, time, host, service, pid_text, message = match.groups()
        if month not in _MONTHS:
            raise ParseError("invalid_timestamp")
        assert self.year is not None
        stamp = f"{self.year:04d}-{_MONTHS[month]:02d}-{int(day):02d}T{time}"
        pid = int(pid_text) if pid_text is not None else None
        if pid is not None and pid > 2**31 - 1:
            raise ParseError("invalid_optional_field")
        return Record(
            parse_timestamp(stamp, self.zone),
            None,
            message or "",
            source,
            line,
            self.format,
            service,
            host,
            pid,
        )
