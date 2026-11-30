import json
from datetime import UTC, datetime

import pytest

from log_analyzer.models import Filters, severity
from log_analyzer.parsing import (
    InputFormat,
    ParseError,
    Parser,
    input_zone,
    parse_timestamp,
)


def test_generic_normalizes_offset_alias_and_preserves_context() -> None:
    record = Parser().parse("2027-01-05T08:01:00.003+02:30 WARN café", "app", 7)
    assert record.timestamp == datetime(2027, 1, 5, 5, 31, 0, 3000, tzinfo=UTC)
    assert (
        record.level,
        record.message,
        record.source,
        record.line,
        record.parser,
    ) == (
        "WARNING",
        "café",
        "app",
        7,
        "generic",
    )
    assert (record.host, record.pid, record.service) == (None, None, None)


@pytest.mark.parametrize(
    ("level", "expected"), [("urgent", "UNKNOWN"), ("fatal", "CRITICAL")]
)
def test_empty_generic_message(level: str, expected: str) -> None:
    record = Parser().parse(f"2027-01-05T00:00:00Z {level}", "app", 1)
    assert record.message == ""
    assert record.level == expected


def test_python_requires_policy_for_naive_timestamps() -> None:
    text = "2027-01-05 08:15:00,123 - inventory.service - INFO - "
    with pytest.raises(ParseError, match="missing_timezone"):
        Parser("python").parse(text, "python.log", 1)

    record = Parser("python", input_zone("-05:00")).parse(text, "python.log", 1)
    assert record.timestamp == datetime(2027, 1, 5, 13, 15, 0, 123000, tzinfo=UTC)
    assert (record.service, record.message) == ("inventory.service", "")


def test_syslog_requires_context_and_keeps_severity_missing() -> None:
    with pytest.raises(ValueError, match="syslog requires"):
        Parser("syslog")
    parser = Parser("syslog", input_zone("+02:00"), 2028)
    record = parser.parse("Feb 29 01:00:00 server app[123]: message", "syslog", 3)
    assert record.timestamp == datetime(2028, 2, 28, 23, tzinfo=UTC)
    assert (record.host, record.service, record.pid, record.level) == (
        "server",
        "app",
        123,
        None,
    )
    assert parser.parse("Jan  5 00:00:00 server app:", "syslog", 4).message == ""
    with pytest.raises(ParseError, match="invalid_timestamp"):
        parser.parse("Foo 29 01:00:00 server app: message", "syslog", 4)


def test_jsonl_fields() -> None:
    result = Parser("jsonl").parse(
        '{"timestamp":"2027-01-05 08:00:00Z","level":"OTHER","message":"☃",'
        '"service":"scheduler","host":"node01","pid":0,"extra":{"ignored":true}}',
        "jsonl",
        1,
    )
    assert (result.level, result.message, result.service, result.host, result.pid) == (
        "UNKNOWN",
        "☃",
        "scheduler",
        "node01",
        0,
    )


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ('{"timestamp":', "invalid_json"),
        ('[{"timestamp":"2027-01-05T08:00:00Z"}]', "expected_json_object"),
        (
            '{"timestamp":"2027-01-05T08:00:00Z","level":"INFO"}',
            "invalid_required_field",
        ),
        ('{"timestamp":1,"level":"INFO","message":""}', "invalid_required_field"),
        (
            '{"timestamp":"2027-01-05T08:00:00Z","level":"INFO","message":1}',
            "invalid_required_field",
        ),
        ('{"timestamp":"bad","level":"INFO","message":""}', "invalid_timestamp"),
        (
            '{"timestamp":"2027-01-05T08:00:00Z","level":"INFO","message":"","pid":true}',
            "invalid_optional_field",
        ),
        (
            '{"timestamp":"2027-01-05T08:00:00Z","level":"INFO","message":"","host":[]}',
            "invalid_optional_field",
        ),
        (
            '{"timestamp":"2027-01-05T08:00:00Z","level":"INFO","message":"","pid":2147483648}',
            "invalid_optional_field",
        ),
        (
            '{"timestamp":"2027-01-05T08:00:00Z","level":"INFO","message":"","x":NaN}',
            "invalid_json",
        ),
        (
            '{"timestamp":"2027-01-05T08:00:00Z","level":"INFO","level":"DEBUG","message":""}',
            "invalid_json",
        ),
    ],
)
def test_invalid_jsonl(text: str, category: str) -> None:
    with pytest.raises(ParseError, match=f"^{category}$"):
        Parser("jsonl").parse(text, "jsonl", 1)


@pytest.mark.parametrize(
    "value",
    [
        "2027-02-29T00:00:00Z",
        "2027-01-05T00:00:60Z",
        "2027-01-05",
        "2027-01-05T00:00:00+02:60",
        "2027-01-05T00:00:00-00:00",
        "0001-01-01T00:00:00+01:00",
        "2027-01-05T00:00:00.1234567Z",
    ],
)
def test_invalid_timestamps(value: str) -> None:
    with pytest.raises(ParseError, match="invalid_timestamp"):
        parse_timestamp(value)


@pytest.mark.parametrize(
    ("format_name", "text"),
    [
        ("generic", "plain message"),
        ("python", "2027-01-05 08:00:00 INFO unsupported layout"),
        ("syslog", "<34>1 2027-01-05T08:00:00Z host app 1 ID - unsupported"),
    ],
)
def test_explicit_parser_does_not_fall_back(
    format_name: InputFormat, text: str
) -> None:
    with pytest.raises(ParseError, match=f"invalid_{format_name}_record"):
        Parser(format_name, UTC, 2027).parse(text, "logs", 1)


def test_plain_and_missing_field_filters() -> None:
    record = Parser("plain").parse("  plain message ☃ ", "-", 2)
    assert (
        record.timestamp,
        record.level,
        record.host,
        record.service,
        record.pid,
    ) == (None,) * 5
    assert record.parser == "plain"
    assert record.message == "  plain message ☃ "
    assert Filters(levels=frozenset({"MISSING"}), contains="plain").matches(record)
    assert not Filters(start=parse_timestamp("2027-01-05T00:00:00Z")).matches(record)
    assert not Filters(host="host").matches(record)
    assert not Filters(service="svc").matches(record)


def test_combined_filters_and_inclusive_normalized_time() -> None:
    parser = Parser("jsonl")
    record = parser.parse(
        '{"timestamp":"2027-01-05T01:00:00+01:00","level":"ERROR",'
        '"message":"Disk Usage","service":"svc","host":"node"}',
        "app",
        4,
    )
    boundary = parse_timestamp("2027-01-04T19:00:00-05:00")
    assert Filters(
        frozenset({"ERROR", "CRITICAL"}),
        boundary,
        boundary,
        "Disk",
        "svc",
        "node",
        frozenset({"app", "other"}),
    ).matches(record)
    assert not Filters(contains="disk").matches(record)
    assert not Filters(levels=frozenset({"WARNING"})).matches(record)
    assert not Filters(sources=frozenset({"other"})).matches(record)
    with pytest.raises(ValueError, match="explicit"):
        Filters(start=datetime(2027, 1, 5))
    with pytest.raises(ValueError, match="at or before"):
        Filters(start=boundary, end=parse_timestamp("2027-01-04T00:00:00Z"))
    with pytest.raises(ValueError, match="unsupported severity"):
        severity("informational", selector=True)


def test_json_decoder_recursion_limit_is_a_parse_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def too_deep(*args: object, **kwargs: object) -> object:
        raise RecursionError("JSON decoder nesting limit exceeded")

    monkeypatch.setattr(json, "loads", too_deep)
    with pytest.raises(ParseError, match="^invalid_json$"):
        Parser("jsonl").parse("{}", "app", 1)
