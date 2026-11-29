from __future__ import annotations

import errno
import os
from collections.abc import Iterator
from contextlib import AbstractContextManager
from pathlib import Path

import pytest

from file_inventory import inventory
from file_inventory.inventory import Filters, SortField, scan


def test_empty_directory(tmp_path: Path) -> None:
    result = scan(tmp_path)
    assert result.records == []
    assert result.summary.directories_visited == 1
    assert result.summary.file_count == result.summary.total_bytes == 0
    assert result.summary.average_bytes is None
    assert result.summary.largest_file is result.summary.smallest_file is None
    assert result.summary.by_extension == {}


def test_single_file_metadata(tmp_path: Path) -> None:
    path = tmp_path / "café notes.TXT"
    path.write_bytes(b"abc")
    modified = 1_700_000_000_123_456_789
    os.utime(path, ns=(modified, modified))
    result = scan(tmp_path)
    (row,) = result.records
    assert row.name == row.relative_path == path.name
    assert row.extension == "txt"
    assert row.size_bytes == 3
    assert row.modified_ns == path.stat().st_mtime_ns
    assert row.modified_utc == "2023-11-14T22:13:20.123456Z"


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    (tmp_path / "sub").mkdir()
    for relative, contents in {
        "a.txt": b"xx",
        "sub/b.TXT": b"12345",
        "archive.tar.gz": b"789",
        ".profile": b"",
        "README": b"z",
    }.items():
        (tmp_path / relative).write_bytes(contents)
    return tmp_path


def test_recursive_statistics(tree: Path) -> None:
    summary = scan(tree).summary
    assert summary.directories_visited == 2
    assert summary.file_count == 5
    assert summary.total_bytes == 11
    assert summary.average_bytes == pytest.approx(2.2)
    assert summary.largest_file and summary.largest_file.relative_path == "sub/b.TXT"
    assert summary.smallest_file and summary.smallest_file.relative_path == ".profile"
    assert {
        extension: (group.file_count, group.total_bytes)
        for extension, group in summary.by_extension.items()
    } == {"": (2, 1), "gz": (1, 3), "txt": (2, 7)}


@pytest.mark.parametrize(
    ("filters", "paths"),
    [
        (Filters(frozenset({".TXT"})), ["a.txt", "sub/b.TXT"]),
        (Filters(frozenset({"gz", "txt"})), ["a.txt", "archive.tar.gz", "sub/b.TXT"]),
        (Filters(frozenset({""})), [".profile", "README"]),
        (Filters(min_size=3), ["archive.tar.gz", "sub/b.TXT"]),
        (Filters(max_size=1), [".profile", "README"]),
        (Filters(min_size=2, max_size=3), ["a.txt", "archive.tar.gz"]),
        (Filters(min_size=6), []),
    ],
)
def test_filtering(tree: Path, filters: Filters, paths: list[str]) -> None:
    result = scan(tree, filters)
    assert [row.relative_path for row in result.records] == paths
    assert result.summary.filtered_out == 5 - len(paths)
    assert result.summary.skipped_entries == 0
    assert result.summary.directories_visited == 2


@pytest.mark.parametrize(
    "kwargs",
    [{"min_size": -1}, {"max_size": -1}, {"min_size": 3, "max_size": 2}],
)
def test_invalid_ranges(kwargs: dict[str, int | None]) -> None:
    with pytest.raises(ValueError):
        Filters(min_size=kwargs.get("min_size"), max_size=kwargs.get("max_size"))


@pytest.mark.parametrize(
    ("field", "descending", "expected"),
    [
        ("path", False, ["a", "b", "c"]),
        ("path", True, ["c", "b", "a"]),
        ("size", False, ["c", "a", "b"]),
        ("size", True, ["a", "b", "c"]),
        ("modified", False, ["c", "a", "b"]),
        ("modified", True, ["a", "b", "c"]),
    ],
)
def test_sorting(
    tmp_path: Path, field: SortField, descending: bool, expected: list[str]
) -> None:
    for name, data, seconds in [("b", b"bb", 200), ("a", b"aa", 200), ("c", b"c", 100)]:
        path = tmp_path / name
        path.write_bytes(data)
        os.utime(path, (seconds, seconds))
    result = scan(tmp_path, sort=field, descending=descending)
    assert [row.relative_path for row in result.records] == expected
    assert result.summary.largest_file and result.summary.largest_file.name == "a"


def test_links_are_skipped(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "hidden").touch()
    (root / "keep").touch()
    try:
        (root / "outside").symlink_to(outside, target_is_directory=True)
        (root / "cycle").symlink_to(root, target_is_directory=True)
        (root / "broken").symlink_to(tmp_path / "missing")
        (root / "filelink").symlink_to(root / "keep")
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symbolic link creation unavailable: {exc}")
    result = scan(root)
    assert [row.relative_path for row in result.records] == ["keep"]
    assert result.summary.skipped_entries == 4
    assert not result.errors
    with pytest.raises(NotADirectoryError):
        scan(root / "outside")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO creation requires POSIX")
def test_fifo_is_skipped(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "fifo")
    assert scan(tmp_path).summary.skipped_entries == 1


def test_inaccessible_subdirectory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    denied = tmp_path / "denied"
    denied.mkdir()
    (tmp_path / "keep").touch()
    real_scandir = os.scandir

    def scandir(path: Path) -> AbstractContextManager[Iterator[os.DirEntry[str]]]:
        if path == denied:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir)
    result = scan(tmp_path)
    assert [row.relative_path for row in result.records] == ["keep"]
    assert result.summary.directories_visited == 1
    assert result.summary.scan_errors == 1
    assert result.summary.skipped_entries == 0
    assert result.errors == [
        inventory.ScanError("denied", "scan directory", "Permission denied")
    ]


def test_disappearing_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "gone").touch()
    real_stat = os.DirEntry.stat

    def entry_stat(
        entry: os.DirEntry[str], *, follow_symlinks: bool = True
    ) -> os.stat_result:
        if entry.name == "gone":
            raise FileNotFoundError(errno.ENOENT, "Entry disappeared")
        return real_stat(entry, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(os.DirEntry, "stat", entry_stat)
    result = scan(tmp_path)
    assert result.records == []
    assert result.errors == [inventory.ScanError("gone", "stat", "Entry disappeared")]
