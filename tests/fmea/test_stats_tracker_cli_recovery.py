"""FMEA stats-tracker-cli-missing: detection in _gh/_glab and recovery with an offline --tickets run (ADR 0041)."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.reporting import delivery_stats
from harness.reporting.common import StatsError

TRACKERS = {
    "github": {"type": "github", "host": "github.com", "project": "owner/repo"},
    "gitlab": {
        "type": "gitlab",
        "host": "gitlab.example.test",
        "project": "group/project",
    },
}


class MissingTrackerCli:
    """Подмена `delivery_stats._run`: gh и glab отсутствуют (код 127), git выполняется по-настоящему."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self._real_run = delivery_stats._run

    def __call__(
        self,
        command: list[str],
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> tuple[int, str, str]:
        if command[0] in ("gh", "glab"):
            self.calls.append(command)
            return 127, "", f"{command[0]}: command not found"
        return self._real_run(command, cwd, env)


def _repo(root: Path, tracker: dict[str, str]) -> Path:
    repo = root / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "FMEA Test")
    git("commit", "-q", "--allow-empty", "-m", "chore: base")
    git("checkout", "-q", "-b", "feature/issue-11-widget")
    (repo / "app.py").write_text("widget\n", encoding="utf-8")
    git("add", "app.py")
    git("commit", "-q", "-m", "feat: widget")
    git("checkout", "-q", "main")
    (repo / ".harness").mkdir()
    (repo / ".harness" / "project.json").write_text(
        json.dumps({"base_branch": "main", "tracker": tracker}), encoding="utf-8"
    )
    return repo


@pytest.mark.fmea
@pytest.mark.parametrize("tracker", TRACKERS.values(), ids=TRACKERS.keys())
def test_stats_tracker_cli_missing_recovers_offline(
    tmp_path: Path, tracker: dict[str, str]
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    args = argparse.Namespace(
        repo=str(_repo(tmp_path, tracker)),
        epic=10,
        tickets=None,
        base=None,
        home=str(home),
        claude_projects=None,
        codex_sessions=None,
        rates=None,
        orchestration_state_dir=None,
        baseline=None,
    )
    missing = MissingTrackerCli()

    with patch.object(delivery_stats, "_run", missing):
        with pytest.raises(StatsError) as caught:
            delivery_stats.build_report(args)

        entry = find_entry(FmeaId.STATS_TRACKER_CLI_MISSING)
        assert entry is not None
        assert caught.value.fmea is FmeaId.STATS_TRACKER_CLI_MISSING
        assert caught.value.remedy == entry.recovery
        assert missing.calls

        missing.calls.clear()
        args.tickets = "11"
        report = delivery_stats.build_report(args)

    assert report["epic"]["number"] == 10
    assert missing.calls == []
