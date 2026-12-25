"""The inverse of `harness.health.report_json.to_json`: the console server sends the Diagnostics
report as that `--json` contract (schema version 1) and the TUI reads it back into a `Report`."""

from __future__ import annotations

from typing import cast

from ...health.model import CheckResult, Fix, Report, Status
from .home_snapshot import _bool, _int, _list, _optional, _str

SCHEMA_VERSION = 1
_REPORT_KEYS = frozenset(
    {"schema_version", "repo", "online", "summary", "checks", "fixes_applied"}
)
_REPORT_OPTIONAL = frozenset({"fix_errors"})
_CHECK_KEYS = frozenset({"id", "group", "status", "message", "fix"})
_CHECK_OPTIONAL = frozenset({"auto_fixable"})
_STATUSES = frozenset({"ok", "warn", "fail", "skipped"})


def _keys(
    value: object,
    keys: frozenset[str],
    kind: str,
    optional: frozenset[str] = frozenset(),
) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{kind}: unexpected fields")
    found = set(value)
    if not (keys <= found <= keys | optional):
        raise ValueError(f"{kind}: unexpected fields")
    return {str(key): item for key, item in value.items()}


def _fix_from(value: object) -> Fix:
    found = _keys(value, frozenset({"text", "command"}), "Fix")
    return Fix(_str(found["text"]), _optional(found["command"], _str))


def _check_from(value: object) -> CheckResult:
    found = _keys(value, _CHECK_KEYS, "CheckResult", _CHECK_OPTIONAL)
    status = _str(found["status"])
    if status not in _STATUSES:
        raise ValueError(f"CheckResult: unknown status {status!r}")
    auto_fixable = _bool(found["auto_fixable"]) if "auto_fixable" in found else False
    return CheckResult(
        id=_str(found["id"]),
        group=_str(found["group"]),
        status=cast(Status, status),
        message=_str(found["message"]),
        fix=_optional(found["fix"], _fix_from),
        auto_fixable=auto_fixable,
    )


def report_from_payload(payload: object) -> Report:
    """The report a `to_json` result describes; any schema break, including a summary that does
    not match the checks, is `ValueError`."""
    found = _keys(payload, _REPORT_KEYS, "Report", _REPORT_OPTIONAL)
    version = _int(found["schema_version"])
    if version != SCHEMA_VERSION:
        raise ValueError(f"unsupported health report schema: {version!r}")
    fix_errors = (
        [_str(item) for item in _list(found["fix_errors"])]
        if "fix_errors" in found
        else []
    )
    report = Report(
        schema_version=version,
        repo=_str(found["repo"]),
        online=_bool(found["online"]),
        checks=[_check_from(item) for item in _list(found["checks"])],
        fixes_applied=[_str(item) for item in _list(found["fixes_applied"])],
        fix_errors=fix_errors,
    )
    if found["summary"] != report.summary():
        raise ValueError("Report: summary does not match the checks")
    return report
