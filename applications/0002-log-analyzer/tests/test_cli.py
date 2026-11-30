import csv
import io
import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

STAMP = "2027-01-05T00:00:00Z"
MESSAGE = f"{STAMP} ERROR database connection failed\n"
EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def run_cli(
    *args: str | Path, data: bytes | None = None, console: bool = False
) -> subprocess.CompletedProcess[bytes]:
    if console:
        name = "log-analyzer.exe" if os.name == "nt" else "log-analyzer"
        command = [str(Path(sysconfig.get_path("scripts")) / name)]
    else:
        command = [sys.executable, "-m", "log_analyzer"]
    return subprocess.run(
        [*command, *map(str, args)],
        input=data,
        capture_output=True,
        check=False,
        timeout=15,
    )


def test_help_and_version() -> None:
    help_result = run_cli("--help", console=True)
    assert help_result.returncode == 0 and b"usage: log-analyzer" in help_result.stdout
    version_result = run_cli("--version")
    assert (
        version_result.returncode == 0
        and version_result.stdout == b"log-analyzer 0.1.0\n"
    )


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("-", "-"),
        ("-", "--overwrite"),
        ("-", "--input-format", "syslog"),
        ("-", "--syslog-year", "2027"),
        ("-", "--severity", "mystery"),
        ("-", "--start", "2027-01-05T00:00:00"),
        ("-", "--start", "2027-01-05T00:00:00Z", "--end", "2027-01-04T00:00:00Z"),
        ("-", "--source", "not-supplied"),
        ("-", "--samples", "21"),
        ("-", "--max-line-bytes", "1048577"),
        ("-", "--max-keys", "0"),
        ("-", "--max-buckets", "0"),
        ("-", "--top", "0"),
        ("-", "--input-timezone=+24:00"),
    ],
)
def test_invalid_options(args: tuple[str, ...]) -> None:
    result = run_cli(*args, data=b"")
    assert result.returncode == 2
    assert not result.stdout
    assert b"error:" in result.stderr


def test_multiple_sources_and_stdin(tmp_path: Path) -> None:
    path = tmp_path / "first.log"
    path.write_bytes(MESSAGE.encode())
    result = run_cli(path, "-", "--format", "json", data=f"{STAMP} WARN café".encode())
    assert result.returncode == 0
    assert not result.stderr
    report = json.loads(result.stdout)
    assert report["schema_version"] == 1
    assert report["source_counts"] == {str(path): 1, "-": 1}
    assert report["severity_counts"] == {"ERROR": 1, "WARNING": 1}
    assert report["processing"]["input_format"] == "generic"
    assert report["time_range"]["span_seconds"] == 0


def test_partial_and_strict_reports(tmp_path: Path) -> None:
    partial = run_cli(
        tmp_path / "missing", "-", "--format", "json", data=MESSAGE.encode()
    )
    assert partial.returncode == 1
    report = json.loads(partial.stdout)
    assert report["statistics"]["selected"] == report["statistics"]["input_errors"] == 1
    assert report["processing"]["partial"]
    assert b"missing" in partial.stderr
    for strict in (False, True):
        args = ["--strict"] if strict else []
        result = run_cli(
            "-", "--format", "json", *args, data=b"malformed\n\n" + MESSAGE.encode()
        )
        assert result.returncode == int(strict)
        report = json.loads(result.stdout)
        assert report["statistics"]["malformed"] == report["statistics"]["skipped"] == 1
        assert report["processing"]["strict_failed"] is strict
        assert not report["processing"]["partial"]
        assert result.stderr.count(b"malformed lines") == 1


def test_csv_schema_and_limit_diagnostic() -> None:
    data = (MESSAGE + "2027-01-05T00:10:00Z INFO =SUM(1,2)\n").encode()
    result = run_cli(
        "-", "--format", "csv", "--bucket", "minute", "--max-buckets", "1", data=data
    )
    assert result.returncode == 0
    assert list(csv.DictReader(io.StringIO(result.stdout.decode()))) == [
        {
            "bucket_start_utc": "2027-01-05T00:00:00.000000Z",
            "events": "1",
            "errors": "1",
        }
    ]
    assert b"1 events outside retained time buckets" in result.stderr


def test_terminal_controls_escaped_and_unicode_displayed() -> None:
    payload = f"{STAMP} ERROR café\x1b[2J\t\x07\u202e\u2028end\n".encode()
    result = run_cli("-", data=payload)
    assert result.returncode == 0
    assert b"Frequent errors" in result.stdout
    assert "café".encode() in result.stdout
    for character in "\x1b\t\x07\u202e\u2028":
        assert character.encode() not in result.stdout
    assert b"\\x1b" in result.stdout


def test_rules_example_using_console_entry_point() -> None:
    result = run_cli(
        EXAMPLES / "application.log",
        "--rules",
        EXAMPLES / "rules.json",
        "--format",
        "json",
        console=True,
    )
    assert result.returncode == 0
    output = json.loads(result.stdout)
    assert output["statistics"]["selected"] == 4
    assert [
        (rule["id"], rule["count"], rule["triggered"]) for rule in output["rules"]
    ] == [
        ("auth-failure", 0, False),
        ("db-connection", 2, True),
        ("disk-warning", 1, True),
    ]


def test_output_file_should_be_exclusive_then_replace_explicitly(
    tmp_path: Path,
) -> None:
    path = tmp_path / "report"
    result = run_cli("-", "--format", "json", "--output", path, data=MESSAGE.encode())
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")
    assert json.loads(path.read_bytes())["statistics"]["selected"] == 1
    path.write_bytes(b"original")
    result = run_cli("-", "--output", path, data=b"")
    assert result.returncode == 1 and b"already exists" in result.stderr
    assert path.read_bytes() == b"original"
    result = run_cli("-", "--output", path, "--overwrite", data=b"")
    assert result.returncode == 0
    assert path.read_bytes().startswith(b"Log File Analyzer")
    assert not list(tmp_path.glob(".log-analyzer-*"))


@pytest.mark.parametrize(
    "alias_kind", ["same", "symlink", "hardlink", "parent_symlink"]
)
def test_output_cannot_replace_input(tmp_path: Path, alias_kind: str) -> None:
    directory = tmp_path / "source-dir"
    directory.mkdir()
    source = directory / "source.log"
    data = MESSAGE.encode()
    source.write_bytes(data)
    output = source if alias_kind == "same" else tmp_path / "alias"
    try:
        if alias_kind == "symlink":
            output.symlink_to(source)
        elif alias_kind == "hardlink":
            os.link(source, output)
        elif alias_kind == "parent_symlink":
            output.symlink_to(directory, target_is_directory=True)
            output /= source.name
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"{alias_kind} unavailable: {exc}")
    result = run_cli(source, "--output", output, "--overwrite")
    assert result.returncode == 1
    assert source.read_bytes() == output.read_bytes() == data


def test_output_cannot_replace_redirected_stdin(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.write_bytes(MESSAGE.encode())
    with source.open("rb") as stdin:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "log_analyzer",
                "-",
                "--output",
                str(source),
                "--overwrite",
            ],
            stdin=stdin,
            capture_output=True,
            check=False,
            timeout=15,
        )
    assert result.returncode == 1
    assert b"redirected standard input" in result.stderr
    assert source.read_bytes() == MESSAGE.encode()


def test_output_error_and_rule_config_rejected(tmp_path: Path) -> None:
    bad = run_cli("-", "--output", tmp_path / "missing" / "report", data=b"")
    assert bad.returncode == 1 and b"output failure" in bad.stderr
    rules = tmp_path / "invalid.json"
    rules.write_text("[", encoding="utf-8")
    invalid = run_cli("-", "--rules", rules, data=b"")
    assert invalid.returncode == 2 and not invalid.stdout
    rules.write_text("[]", encoding="utf-8")
    blocked = run_cli("-", "--rules", rules, "--output", rules, "--overwrite", data=b"")
    assert blocked.returncode == 1 and rules.read_bytes() == b"[]"
