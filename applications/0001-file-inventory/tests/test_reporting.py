import csv
import io
import json
import os
from pathlib import Path

import pytest

from file_inventory.inventory import file_extension, scan
from file_inventory.reporting import render_report


def test_report_formats(tmp_path: Path) -> None:
    path = tmp_path / "café, notes.txt"
    path.write_bytes(b"abc")
    os.utime(path, (0, 0))
    result = scan(tmp_path)

    report = json.loads(render_report(result, "json"))
    row = {
        "relative_path": path.name,
        "name": path.name,
        "extension": "txt",
        "size_bytes": 3,
        "modified_utc": "1970-01-01T00:00:00.000000Z",
    }
    assert report["files"] == [row]
    assert report["summary"]["largest_file"] == row
    assert report["summary"]["by_extension"] == {
        "txt": {"file_count": 1, "total_bytes": 3}
    }
    assert report["scan"]["complete"] is True
    assert report["errors"] == []

    output = render_report(result, "csv")
    assert path.name.encode("utf-8") in output.encode("utf-8")
    assert list(csv.DictReader(io.StringIO(output, newline=""))) == [
        dict(row, size_bytes="3")
    ]

    text = render_report(result, "text")
    assert "Files included: 1" in text
    assert "Total apparent bytes: 3" in text
    assert path.name in text


def test_empty_reports(tmp_path: Path) -> None:
    result = scan(tmp_path)
    report = json.loads(render_report(result, "json"))
    assert report["files"] == []
    assert report["summary"]["average_bytes"] is None
    assert report["summary"]["largest_file"] is None
    assert report["summary"]["smallest_file"] is None
    csv_lines = list(csv.reader(io.StringIO(render_report(result, "csv"))))
    assert csv_lines == [
        ["relative_path", "name", "extension", "size_bytes", "modified_utc"]
    ]
    assert "Average bytes: n/a" in render_report(result, "text")


@pytest.mark.parametrize(
    ("name", "expected"),
    [("file.", ""), (".env", ""), (".env.LOCAL", "local"), ("x.tar.gz", "gz")],
)
def test_suffix_rules(name: str, expected: str) -> None:
    assert file_extension(name) == expected
