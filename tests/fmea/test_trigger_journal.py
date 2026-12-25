"""The FMEA trigger journal of the top-level CLI handlers and the ADR 0046 attempt budget.

A `HarnessError` that carries an FMEA id and ends a command appends one trigger to the local
journal of the main checkout; the next success of the same command appends its recovery. A
`HarnessError` without an FMEA id appends one stop (ADR 0046: it stops at once), never recovered. The
journal records ids, codes and timestamps only, is bounded and never fails the command."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest

from harness.bin import harness as harness_cli
from harness.errors import HarnessError
from harness.fmea import triggers
from harness.fmea.ids import FmeaId
from harness.orchestration import coordinator
from harness.reporting import delivery_stats
from harness.repo_map import repo_map

JOURNAL = ".harness/.sandboxes/logs/fmea-triggers.jsonl"
SECRET = "private message text"


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / ".harness" / ".sandboxes").mkdir(parents=True)
    return root


def _records(root: Path) -> list[dict[str, object]]:
    path = root / JOURNAL
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _error() -> HarnessError:
    return HarnessError(SECRET, fmea=FmeaId.COORDINATOR_REPO_IS_LINKED_WORKTREE)


def test_the_attempt_budget_of_adr_0046_is_two() -> None:
    assert triggers.RECOVERY_ATTEMPTS == 2
    assert triggers.JOURNAL_REL == JOURNAL


def test_an_fmea_error_appends_one_trigger_of_ids_and_codes_only(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)

    triggers.record_error(
        root,
        _error(),
        source="coordinator",
        command="batch approve",
        batch="b-1",
        dispatch=None,
    )

    [record] = _records(root)
    assert set(record) == {
        "kind",
        "source",
        "command",
        "fmea",
        "title",
        "code",
        "batch",
        "dispatch",
        "at",
    }
    assert record["kind"] == "trigger"
    assert (record["source"], record["command"]) == ("coordinator", "batch approve")
    assert record["fmea"] == FmeaId.COORDINATOR_REPO_IS_LINKED_WORKTREE.value
    assert record["title"] == "coordinator-repo-is-linked-worktree"
    assert (record["code"], record["batch"], record["dispatch"]) == (
        "HarnessError",
        "b-1",
        None,
    )
    text = (root / JOURNAL).read_text(encoding="utf-8")
    assert SECRET not in text
    assert _error().remedy not in text


def test_an_error_without_fmea_appends_one_stop_of_ids_and_codes_only(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)

    triggers.record_error(
        root,
        HarnessError(SECRET, remedy="private remedy"),
        source="coordinator",
        command="batch approve",
        batch="b-1",
        dispatch="d-1",
    )

    [record] = _records(root)
    assert set(record) == {
        "kind",
        "source",
        "command",
        "code",
        "batch",
        "dispatch",
        "at",
    }
    assert (record["kind"], record["source"], record["command"]) == (
        "stop",
        "coordinator",
        "batch approve",
    )
    assert (record["code"], record["batch"], record["dispatch"]) == (
        "HarnessError",
        "b-1",
        "d-1",
    )
    text = (root / JOURNAL).read_text(encoding="utf-8")
    assert SECRET not in text
    assert "private remedy" not in text


def test_a_stop_has_no_recovery_and_a_project_without_sandboxes_writes_nothing(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    bare = tmp_path / "bare"
    bare.mkdir()

    triggers.record_error(
        root, HarnessError("x", remedy="y"), source="harness", command="doctor"
    )
    triggers.record_success(root, source="harness", command="doctor")
    triggers.record_error(
        bare, HarnessError("x", remedy="y"), source="harness", command="doctor"
    )
    triggers.record_error(bare, _error(), source="harness", command="doctor")
    triggers.record_success(bare, source="harness", command="doctor")

    assert [record["kind"] for record in _records(root)] == ["stop"]
    assert not (root / triggers.PENDING_REL).exists()
    assert list(bare.iterdir()) == []


def test_the_next_success_of_the_same_command_appends_the_recovery_once(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    triggers.record_error(root, _error(), source="coordinator", command="batch list")

    triggers.record_success(root, source="coordinator", command="batch status")
    triggers.record_success(root, source="coordinator", command="batch list")
    triggers.record_success(root, source="coordinator", command="batch list")

    kinds = [(record["kind"], record["command"]) for record in _records(root)]
    assert kinds == [("trigger", "batch list"), ("recovery", "batch list")]
    recovery = _records(root)[-1]
    assert set(recovery) == {"kind", "source", "command", "fmea", "at"}
    assert recovery["fmea"] == FmeaId.COORDINATOR_REPO_IS_LINKED_WORKTREE.value


def test_the_journal_rotates_at_its_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    monkeypatch.setattr(triggers, "JOURNAL_BYTES", 10)

    for _ in range(3):
        triggers.record_error(root, _error(), source="harness", command="doctor")

    assert len(_records(root)) == 1
    rotated = root / f"{JOURNAL}.1"
    assert len(rotated.read_text(encoding="utf-8").splitlines()) == 1


def test_an_unwritable_journal_never_fails_the_command(tmp_path: Path) -> None:
    root = _project(tmp_path)
    (root / JOURNAL).mkdir(parents=True)

    triggers.record_error(root, _error(), source="harness", command="doctor")
    triggers.record_success(root, source="harness", command="doctor")


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_the_coordinator_journals_its_fmea_refusal_in_the_main_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "master")
    _git(
        main,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "base",
    )
    worktree = main / ".harness" / ".sandboxes" / "worktrees" / "issue-1-x"
    _git(main, "worktree", "add", "-q", "-b", "feature/issue-1-x", str(worktree))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coordinator.py",
            "--repo",
            str(worktree),
            "batch",
            "approve",
            "--batch",
            "b-7",
        ],
    )

    assert coordinator.main() == 2

    [record] = _records(main)
    assert (record["source"], record["command"], record["batch"]) == (
        "coordinator",
        "batch approve",
        "b-7",
    )
    assert record["code"] == "CoordinatorError"
    assert not (worktree / ".harness" / ".sandboxes" / "logs").exists()


def _raising(*_: object, **__: object) -> object:
    raise _error()


def test_the_harness_cli_journals_its_fmea_error_and_the_later_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    outcomes: list[object] = [_error(), 0]

    def handler(_: argparse.Namespace) -> int:
        outcome = outcomes.pop(0)
        if isinstance(outcome, HarnessError):
            raise outcome
        assert isinstance(outcome, int)
        return outcome

    def parser() -> argparse.ArgumentParser:
        root_parser = argparse.ArgumentParser()
        commands = root_parser.add_subparsers(dest="command", required=True)
        fmea = commands.add_parser("fmea")
        operations = fmea.add_subparsers(dest="fmea_operation", required=True)
        operations.add_parser("show").set_defaults(func=handler)
        return root_parser

    monkeypatch.setattr(harness_cli, "parser", parser)
    monkeypatch.setattr(harness_cli, "_validate_test_options", lambda *_: None)
    monkeypatch.chdir(root)
    monkeypatch.setattr(sys, "argv", ["harness", "fmea", "show"])

    assert harness_cli.main() == 2
    assert harness_cli.main() == 0

    assert [(r["kind"], r["source"], r["command"]) for r in _records(root)] == [
        ("trigger", "harness", "fmea show"),
        ("recovery", "harness", "fmea show"),
    ]


def test_repo_map_and_delivery_stats_journal_their_fmea_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    monkeypatch.setattr(repo_map, "load_policy", _raising)
    monkeypatch.setattr(
        sys, "argv", ["repo_map.py", "--repo", str(root), "--commit", "HEAD"]
    )
    assert repo_map.main() == 2
    monkeypatch.setattr(delivery_stats, "build_report", _raising)
    monkeypatch.setattr(
        sys,
        "argv",
        ["delivery_stats.py", "--repo", str(root), "--epic", "1", "--tickets", "2"],
    )
    assert delivery_stats.main() == 2

    assert [(r["source"], r["command"]) for r in _records(root)] == [
        ("repo-map", "repo-map"),
        ("delivery-stats", "delivery-stats"),
    ]
