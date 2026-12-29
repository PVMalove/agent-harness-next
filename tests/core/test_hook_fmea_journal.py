"""The verdict envelope journals FMEA triggers and their recoveries (ADR 0041, ADR 0046).

A deny or warn that carries an FMEA id appends one trigger to the local journal of the main
checkout; the next allow of the same hook appends its recovery. Records hold ids, codes and
timestamps, never tool input."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.fmea import triggers
from tests.core.test_hook_response import hook_response

JOURNAL = ".harness/.sandboxes/logs/fmea-triggers.jsonl"
GUID = hook_response.HOOK_FMEA["branch-name"][0]
EVENT = {
    "hook_event_name": "PreToolUse",
    "tool_name": "Bash",
    "tool_input": {"command": "git switch -c secret-branch-name"},
}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / ".harness" / ".sandboxes").mkdir(parents=True)
    monkeypatch.setattr(hook_response, "observation_root", lambda: tmp_path)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return tmp_path


def _observe(decision: str, reason: str, fmea: str | None = None) -> None:
    response = hook_response.build_response(
        "check-branch-name", "standard", decision, reason, "remedy", None, fmea
    )
    hook_response.observe(response, True, json.dumps(EVENT).encode("utf-8"))


def _records(root: Path) -> list[dict[str, object]]:
    path = root / JOURNAL
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_the_envelope_and_the_package_name_one_journal() -> None:
    assert hook_response.FMEA_JOURNAL == triggers.JOURNAL_REL
    assert hook_response.FMEA_JOURNAL_BYTES == triggers.JOURNAL_BYTES


def test_an_fmea_block_appends_one_trigger_without_tool_input(project: Path) -> None:
    _observe("block", "branch-name", GUID)

    [record] = _records(project)
    assert record == {
        "kind": "trigger",
        "source": "hook",
        "hook_id": "check-branch-name",
        "reason_code": "branch-name",
        "fmea": GUID,
        "decision": "block",
        "runtime": "unknown",
        "event": "PreToolUse",
        "tool": "Bash",
        "at": record["at"],
    }
    assert isinstance(record["at"], str)
    assert "secret-branch-name" not in (project / JOURNAL).read_text(encoding="utf-8")


def test_the_next_allow_appends_the_recovery_once(project: Path) -> None:
    _observe("block", "branch-name", GUID)
    _observe("block", "internal-error")
    _observe("allow", "ok")
    _observe("allow", "ok")

    records = _records(project)
    assert [record["kind"] for record in records] == ["trigger", "recovery"]
    recovery = records[1]
    assert set(recovery) == {"kind", "source", "hook_id", "fmea", "runtime", "at"}
    assert (recovery["hook_id"], recovery["fmea"]) == ("check-branch-name", GUID)


def test_a_verdict_without_fmea_appends_nothing(project: Path) -> None:
    _observe("block", "internal-error")
    _observe("allow", "ok")

    assert _records(project) == []
    assert (
        project / ".harness/.sandboxes/logs/hook-observations/check-branch-name.json"
    ).is_file()


def test_the_journal_rotates_at_its_cap(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hook_response, "FMEA_JOURNAL_BYTES", 10)

    for _ in range(3):
        _observe("block", "branch-name", GUID)

    assert len(_records(project)) == 1
    assert len((project / f"{JOURNAL}.1").read_text(encoding="utf-8").splitlines()) == 1


def test_an_unwritable_journal_keeps_the_observation(project: Path) -> None:
    (project / JOURNAL).mkdir(parents=True)

    _observe("block", "branch-name", GUID)

    observed = json.loads(
        (
            project
            / ".harness/.sandboxes/logs/hook-observations/check-branch-name.json"
        ).read_text(encoding="utf-8")
    )
    assert observed["decision"] == "block"
