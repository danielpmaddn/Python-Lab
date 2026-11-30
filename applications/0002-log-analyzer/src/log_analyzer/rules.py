"""Load and evaluate a small, literal JSON ruleset."""

import stat
from dataclasses import dataclass
from pathlib import Path

from .models import Record, severity
from .parsing import decode_json

_MAX_CONFIG_BYTES = 64 * 1024
_MAX_RULES = 32
_MAX_FIELD = 512
_FIELDS = {"id", "description", "contains", "severity", "service", "threshold"}


@dataclass(frozen=True)
class Rule:
    id: str
    description: str
    contains: str
    level: str | None
    service: str | None
    threshold: int

    def matches(self, record: Record) -> bool:
        return (
            (self.level is None or self.level == (record.level or "MISSING"))
            and (self.service is None or self.service == record.service)
            and self.contains in record.message
        )


def _string(data: dict[str, object], field: str) -> str:
    value = data.get(field)
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_FIELD:
        raise ValueError(
            f"{field} must be a nonblank string of at most {_MAX_FIELD} characters"
        )
    return value


def load_rules(path: Path) -> tuple[Rule, ...]:
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("rule configuration must be a regular file")
    with path.open("rb") as file:
        content = file.read(_MAX_CONFIG_BYTES + 1)
    if len(content) > _MAX_CONFIG_BYTES:
        raise ValueError("rule configuration exceeds 64 KiB")
    try:
        raw = decode_json(content.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ValueError("rule configuration must be valid UTF-8 JSON") from exc
    if not isinstance(raw, list) or len(raw) > _MAX_RULES:
        raise ValueError(
            f"rule configuration must be an array of up to {_MAX_RULES} objects"
        )
    rules = []
    seen: set[str] = set()
    for index, data in enumerate(raw, 1):
        if not isinstance(data, dict) or data.keys() - _FIELDS:
            raise ValueError(
                f"rule {index} must be an object using only supported fields"
            )
        try:
            identifier = _string(data, "id")
            if identifier in seen:
                raise ValueError("duplicate id")
            threshold = data.get("threshold", 1)
            if type(threshold) is not int or threshold < 1:
                raise ValueError("threshold must be a positive integer")
            level = (
                severity(_string(data, "severity"), selector=True)
                if "severity" in data
                else None
            )
            service = _string(data, "service") if "service" in data else None
            rules.append(
                Rule(
                    identifier,
                    _string(data, "description"),
                    _string(data, "contains"),
                    level,
                    service,
                    threshold,
                )
            )
            seen.add(identifier)
        except ValueError as exc:
            raise ValueError(f"rule {index}: {exc}") from exc
    return tuple(rules)
