"""FMEA verification-plan-path-rejected: a ticket-diff stage got a test outside the pytest roots (ADR 0045)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration.workflow.auto_policy import configuration_stop
from harness.repo_map.change_impact import ticket_diff_selection

PYTEST_ARGV = ["python", "-m", "pytest", "-q", "tools/tests/test_tool.py"]


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _commit(repo: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.mark.fmea
def test_verification_plan_path_rejected_recovers_with_pytest_testpaths(tmp_path: Path) -> None:
    dispatch = {
        "verification_plan": {
            "stages": [{"stage_id": "pytest", "kind": "pytest", "argv": PYTEST_ARGV}]
        }
    }
    report = {
        "checks_run": [
            {
                "command": " ".join(PYTEST_ARGV),
                "result": "fail",
                "evidence": "ERROR: file or directory not found; exit code 4",
            }
        ]
    }
    stop = configuration_stop(report, dispatch)
    assert stop is not None
    entry = find_entry(FmeaId.VERIFICATION_PLAN_PATH_REJECTED)
    assert entry is not None
    assert stop.evidence["fmea"] == FmeaId.VERIFICATION_PLAN_PATH_REJECTED.value

    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    base = _commit(repo, {"pyproject.toml": "[project]\nname = 'x'\n"}, "base")
    tests = {"tests/test_app.py": "def test_app(): pass\n", "tools/tests/test_tool.py": "x = 1\n"}
    candidate = _commit(repo, tests, "tests")
    assert "tools/tests/test_tool.py" in ticket_diff_selection(repo, base, candidate).python_tests

    fixed = _commit(
        repo,
        {"pyproject.toml": "[project]\nname = 'x'\n\n[tool.pytest.ini_options]\ntestpaths = ['tests']\n"},
        "pytest roots",
    )
    assert ticket_diff_selection(repo, base, fixed).python_tests == ("tests/test_app.py",)
