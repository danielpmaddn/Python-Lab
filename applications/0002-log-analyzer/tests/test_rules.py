import io
import json
from pathlib import Path

import pytest

from log_analyzer.analysis import Limits, analyze
from log_analyzer.parsing import Parser
from log_analyzer.reporting import render
from log_analyzer.rules import load_rules

RULE = {
    "id": "db",
    "description": "Database connection failures observed",
    "contains": "failure",
    "severity": "ERROR",
    "service": "db",
    "threshold": 2,
}


@pytest.mark.parametrize(
    "data",
    [
        {},
        [3],
        [RULE, RULE],
        [{**RULE, "threshold": True}],
        [{**RULE, "threshold": 0}],
        [{**RULE, "severity": "unrecognized"}],
        [{**RULE, "contains": ""}],
        [{**RULE, "unexpected": True}],
        [{**RULE, "description": None}],
        [{"id": "missing-fields"}],
        [{**RULE, "id": str(i)} for i in range(33)],
    ],
)
def test_invalid_rules(tmp_path: Path, data: object) -> None:
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        load_rules(path)


@pytest.mark.parametrize(
    "data",
    [
        b"[",
        b"\xff",
        b" " * 65537,
        b'[{"id":"one","id":"two","description":"d","contains":"x"}]',
    ],
)
def test_invalid_rule_file_bytes(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / "rules.json"
    path.write_bytes(data)
    with pytest.raises(ValueError):
        load_rules(path)


def test_rules_threshold_overlap_and_bounded_evidence(tmp_path: Path) -> None:
    path = tmp_path / "rules.json"
    path.write_text(
        json.dumps(
            [
                RULE,
                {**RULE, "id": "second", "threshold": 3},
            ]
        ),
        encoding="utf-8",
    )
    message = "failure " + "☃" * 300
    events = [
        {"service": "db", "level": "ERROR", "message": message},
        {"service": "db", "level": "ERROR", "message": "failure 2"},
        {"service": "db", "level": "INFO", "message": "failure 3"},
        {"service": "other", "level": "ERROR", "message": "failure 4"},
        {"service": "db", "level": "ERROR", "message": "success"},
    ]
    payload = "\n".join(
        json.dumps({"timestamp": "2027-01-05T00:00:00Z", **event}) for event in events
    )
    result = analyze(
        ("-",),
        io.BytesIO(payload.encode()),
        parser=Parser("jsonl"),
        rules=load_rules(path),
        limits=Limits(samples=1),
    )
    output = json.loads(render(result, "json", 10, False))
    db, second = output["rules"]
    assert db["count"] == second["count"] == 2
    assert db["triggered"] and not second["triggered"]
    assert db["omitted_examples"] == 1
    (example,) = db["examples"]
    assert example == {
        "message": message[:256],
        "message_truncated": True,
        "source": "-",
        "line": 1,
        "timestamp": "2027-01-05T00:00:00.000000Z",
    }
    assert output["services"]["rows"] == [
        {"value": "db", "events": 4},
        {"value": "other", "events": 1},
    ]
