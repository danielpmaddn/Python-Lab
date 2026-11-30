import gzip
import io
import json
import os
from pathlib import Path

import pytest

from log_analyzer import inputs
from log_analyzer.analysis import Limits, analyze
from log_analyzer.inputs import iter_lines
from log_analyzer.models import Filters
from log_analyzer.parsing import Parser
from log_analyzer.reporting import render

STAMP = "2027-01-05T00:00:00Z"


class LimitedReads(io.BytesIO):
    def read1(self, size: int | None = -1, /) -> bytes:
        assert size is not None and 0 < size <= 65536
        return super().read(min(4, size))

    def read(self, size: int | None = -1, /) -> bytes:
        raise AssertionError("input must use bounded read1")

    def seek(self, offset: int, whence: int = 0, /) -> int:
        raise AssertionError("input must not be rewound")


def test_lines_stream_without_rewinding() -> None:
    stream = LimitedReads(b"abc\r\ndef\rhijk\r\nhello-long\nz")
    lines = iter_lines(stream, 4)
    assert next(lines) == b"abc"
    assert stream.tell() == 4
    assert list(lines) == [b"def", b"hijk", None, b"z"]


@pytest.mark.parametrize("chunk_size", [1, 2, 3, 7, 12])
def test_newline_boundaries_and_long_lines(
    chunk_size: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(inputs, "_CHUNK", chunk_size)
    stream = io.BytesIO(b"\r\nabc\r\n\nhello-too-long\r\n123\rlast-too-long")
    assert list(iter_lines(stream, 3)) == [b"", b"abc", b"", None, b"123", None]


def test_parse_counts_and_empty_selection() -> None:
    payload = f"{STAMP} INFO first\r\n\n \t\r\xffbad\r{STAMP} ERROR last".encode(
        "latin-1"
    )
    filters = Filters(contains="absent")
    result = analyze(("-",), io.BytesIO(payload), filters=filters)
    assert result.processing.lines == 5
    assert result.processing.parsed == 2
    assert result.processing.malformed == 1
    assert result.processing.skipped == 2
    assert result.processing.selected == 0
    assert result.parse_counts == {"invalid_utf8": 1}
    assert result.parse_examples[0].line == 4
    assert result.earliest is result.latest is None


def test_gzip_missing_and_truncation_continue(tmp_path: Path) -> None:
    valid = tmp_path / "events.gz"
    truncated = tmp_path / "truncated.gz"
    corrupt = tmp_path / "corrupt.gz"
    missing = tmp_path / "missing"
    data = gzip.compress(f"{STAMP} ERROR failure\n".encode() * 4000)
    valid.write_bytes(data)
    truncated.write_bytes(data[:-8])
    corrupt.write_bytes(b"bad gzip data")
    result = analyze(
        tuple(map(str, (missing, corrupt, truncated, valid))), io.BytesIO()
    )
    assert result.processing.input_errors == 3
    assert result.source_counts[str(valid)] == 4000
    assert 0 < result.source_counts[str(truncated)] <= 4000
    assert [error.source for error in result.input_errors] == [
        str(missing),
        str(corrupt),
        str(truncated),
    ]


def test_unreadable_source_keeps_later_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "unreadable"
    file.touch()
    real_open = os.open

    def denied(
        path: str | bytes | Path,
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if path == file:
            raise PermissionError(13, "Permission denied")
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", denied)
    result = analyze((str(file), "-"), io.BytesIO(f"{STAMP} INFO good\n".encode()))
    assert result.processing.input_errors == result.processing.selected == 1


def test_cardinality_and_oversize_limits() -> None:
    def source_data() -> bytes:
        return b"".join(
            f"{STAMP} ERROR {index:05d}\n".encode() for index in range(50_000)
        )

    stream = io.BytesIO(
        source_data() + f"{STAMP} ERROR 00000\n".encode() + b"x" * 150_000
    )
    result = analyze(("-",), stream, limits=Limits(128, 2, 1, 0))
    assert result.processing.lines == 50_002
    assert result.processing.selected == 50_001
    assert result.messages.omitted_events == 49_998
    assert {key: count.events for key, count in result.messages.rows.items()} == {
        "00000": 2,
        "00001": 1,
    }
    assert result.parse_examples == []
    assert result.parse_counts == {"line_too_long": 1}


def test_ranked_ties_and_exact_bucket_boundaries() -> None:
    log = (
        "2027-01-05T01:01:00+01:00 ERROR z\n"
        "2027-01-05T00:00:59.999999Z ERROR a\n"
        "2027-01-05T00:02:00Z WARN omitted_bucket\n"
        "2027-01-05T00:02:00Z ALERT q\n"
    )
    result = analyze(
        ("-",), io.BytesIO(log.encode()), bucket="minute", limits=Limits(buckets=2)
    )
    output = json.loads(render(result, "json", 2, False))
    assert output["severity_counts"] == {"ERROR": 2, "WARNING": 1, "ALERT": 1}
    assert output["frequent_errors"] == {
        "rows": [{"value": "a", "events": 1}, {"value": "q", "events": 1}],
        "omitted_events": 0,
        "undisplayed_keys": 1,
    }
    assert output["timeline"]["rows"] == [
        {"bucket_start_utc": "2027-01-05T00:00:00.000000Z", "events": 1, "errors": 1},
        {"bucket_start_utc": "2027-01-05T00:01:00.000000Z", "events": 1, "errors": 1},
    ]
    assert output["timeline"]["omitted_events"] == 2
    assert output["timeline"]["omitted_errors"] == 1
    assert output["time_range"]["span_seconds"] == 60.000001


def test_plain_missing_timestamps_and_empty_source() -> None:
    result = analyze(("-",), io.BytesIO(b"message\n"), parser=Parser("plain"))
    assert result.severity_counts == {"MISSING": 1}
    assert (
        result.processing.missing_timestamp
        == result.processing.selected_missing_timestamp
        == 1
    )
    assert not result.buckets.rows
    empty = analyze(("-",), io.BytesIO())
    assert empty.processing.lines == empty.processing.parsed == 0
    assert render(empty, "csv", 10, False).splitlines() == [
        "bucket_start_utc,events,errors"
    ]


def test_empty_gzip_member_is_valid_but_empty_gzip_file_is_not(tmp_path: Path) -> None:
    valid = tmp_path / "empty-member.gz"
    valid.write_bytes(gzip.compress(b""))
    invalid = tmp_path / "empty-file.gz"
    invalid.touch()
    result = analyze((str(valid), str(invalid)), io.BytesIO())
    assert result.processing.lines == 0
    assert result.processing.input_errors == 1
    assert result.input_errors[0].source == str(invalid)
