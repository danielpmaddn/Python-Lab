import csv
import io
import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from file_inventory.cli import main
from file_inventory.inventory import Filters, Inventory, ScanError, Summary


def run_cli(
    *args: str | Path, console: bool = False
) -> subprocess.CompletedProcess[str]:
    if console:
        name = "file-inventory.exe" if os.name == "nt" else "file-inventory"
        command = [str(Path(sysconfig.get_path("scripts")) / name)]
    else:
        command = [sys.executable, "-m", "file_inventory"]
    return subprocess.run(
        [*command, *(str(arg) for arg in args)],
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=15,
    )


def test_help_and_version() -> None:
    help_result = run_cli("--help", console=True)
    assert help_result.returncode == 0
    assert "usage: file-inventory" in help_result.stdout
    version_result = run_cli("--version")
    assert version_result.returncode == 0
    assert version_result.stdout == "file-inventory 0.1.0\n"


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("--min-size", "-1"),
        ("--max-size", "five"),
        ("--min-size", "2", "--max-size", "1"),
        ("--extension", "*.txt"),
        ("--extension", "tar.gz"),
        ("--overwrite",),
    ],
)
def test_invalid_arguments(tmp_path: Path, args: tuple[str, ...]) -> None:
    result = run_cli(tmp_path, *args) if args else run_cli()
    assert result.returncode == 2
    assert "error:" in result.stderr
    assert not result.stdout


def test_invalid_paths(tmp_path: Path) -> None:
    file = tmp_path / "file"
    file.touch()
    for path in (file, tmp_path / "missing"):
        result = run_cli(path)
        assert result.returncode == 1
        assert result.stderr.startswith("file-inventory:")
        assert not result.stdout


def test_json_and_csv_stdout(tmp_path: Path) -> None:
    path = tmp_path / "résumé, notes.txt"
    data = b"data"
    path.write_bytes(data)
    json_result = run_cli(tmp_path, "--format", "json", console=True)
    assert json_result.returncode == 0
    assert not json_result.stderr
    assert json.loads(json_result.stdout)["files"][0]["name"] == path.name
    csv_result = run_cli(tmp_path, "--format", "csv")
    assert csv_result.returncode == 0
    assert not csv_result.stderr
    (row,) = csv.DictReader(io.StringIO(csv_result.stdout))
    assert row["relative_path"] == path.name
    assert row["size_bytes"] == "4"
    assert path.read_bytes() == data


def test_report_file_creation_and_overwrite(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    output = tmp_path / "inventory.csv"
    result = run_cli(root, "--format", "csv", "--output", output)
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert output.read_bytes().startswith(b"relative_path,name,extension,")
    output.write_text("original", encoding="utf-8")
    result = run_cli(root, "--output", output)
    assert result.returncode == 1
    assert "already exists" in result.stderr
    assert output.read_text(encoding="utf-8") == "original"
    result = run_cli(root, "--output", output, "--overwrite")
    assert result.returncode == 0
    assert output.read_text(encoding="utf-8").startswith("File Inventory\n")
    assert not list(tmp_path.glob(".file-inventory-*"))


def test_inside_output_cannot_be_overwritten(tmp_path: Path) -> None:
    output = tmp_path / "inside.txt"
    assert run_cli(tmp_path, "--output", output).returncode == 0
    original = output.read_bytes()
    result = run_cli(tmp_path, "--output", output, "--overwrite")
    assert result.returncode == 1
    assert "outside the scan root" in result.stderr
    assert output.read_bytes() == original
    assert (
        json.loads(run_cli(tmp_path, "--format", "json").stdout)["files"][0]["name"]
        == output.name
    )


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_overwrite_refuses_link_to_scanned_file(tmp_path: Path, kind: str) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "data.txt"
    source.write_bytes(b"original")
    output = tmp_path / "alias"
    try:
        if kind == "symlink":
            output.symlink_to(source)
        else:
            os.link(source, output)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"{kind} creation unavailable: {exc}")
    result = run_cli(root, "--output", output, "--overwrite")
    assert result.returncode == 1
    assert os.path.samefile(source, output)
    assert source.read_bytes() == b"original"


def test_output_writer_failure(tmp_path: Path) -> None:
    result = run_cli(tmp_path, "--output", tmp_path / "missing" / "report")
    assert result.returncode == 1
    assert not result.stdout
    assert result.stderr.startswith("file-inventory:")


def test_partial_report_and_exit_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfdbinary: pytest.CaptureFixture[bytes],
) -> None:
    summary = Summary(0, 1, 0, None, None, None, {}, 0, 0, 1)
    result = Inventory(
        [],
        summary,
        [ScanError("denied", "scan directory", "Permission denied")],
        Filters(),
        "path",
        False,
    )
    monkeypatch.setattr("file_inventory.cli.scan", lambda *args, **kwargs: result)
    assert main([str(tmp_path), "--format", "json"]) == 1
    captured = capfdbinary.readouterr()
    payload = json.loads(captured.out)
    assert payload["scan"]["complete"] is False
    assert payload["summary"]["scan_errors"] == 1
    assert payload["errors"][0]["relative_path"] == "denied"
    assert b"Permission denied" in captured.err


def test_overwrite_refuses_output_inside_aliased_parent(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = root / "source"
    source.write_bytes(b"original")
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(root, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"directory symlink creation unavailable: {exc}")
    result = run_cli(root, "--output", alias / source.name, "--overwrite")
    assert result.returncode == 1
    assert source.read_bytes() == b"original"
