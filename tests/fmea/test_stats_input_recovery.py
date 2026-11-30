"""FMEA stats-*: detection of bad delivery-stats input and recovery after the fix (ADR 0041)."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.health.project_tracker import resolve_project_tracker
from harness.reporting import delivery_stats
from harness.reporting.common import StatsError
from harness.reporting.cost import load_rates

GITLAB = {"type": "gitlab", "host": "gitlab.example.test", "project": "group/project"}


def _assert_fmea(error: StatsError, fmea: FmeaId) -> None:
    entry = find_entry(fmea)
    assert entry is not None
    assert error.fmea is fmea
    assert error.remedy == entry.recovery


def _write_config(repo: Path, config: dict[str, object] | str) -> None:
    text = config if isinstance(config, str) else json.dumps(config)
    (repo / ".harness" / "project.json").write_text(text, encoding="utf-8")


def _repo(root: Path, config: dict[str, object] | str) -> Path:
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
    _write_config(repo, config)
    return repo


def _args(repo: Path, home: Path, tickets: str | None) -> argparse.Namespace:
    home.mkdir(exist_ok=True)
    return argparse.Namespace(
        repo=str(repo),
        epic=10,
        tickets=tickets,
        base=None,
        home=str(home),
        claude_projects=None,
        codex_sessions=None,
        rates=None,
        orchestration_state_dir=None,
        baseline=None,
    )


class UnauthenticatedGlab:
    """Подмена `delivery_stats._run`: glab не авторизован, git выполняется по-настоящему."""

    def __init__(self) -> None:
        self._real_run = delivery_stats._run

    def __call__(
        self, command: list[str], cwd: Path | None = None, env: dict[str, str] | None = None
    ) -> tuple[int, str, str]:
        if command[0] == "glab":
            return 1, "", "To authenticate, run: glab auth login --hostname gitlab.example.test"
        return self._real_run(command, cwd, env)


RATE_CARDS = {
    "not_json": "{",
    "no_models": json.dumps({"rates": {}}),
    "bad_multiplier": json.dumps(
        {"models": {"m": {"input": 1.0, "output": 2.0, "cache_read_multiplier": "x"}}}
    ),
}


@pytest.mark.fmea
@pytest.mark.parametrize("text", RATE_CARDS.values(), ids=RATE_CARDS.keys())
def test_stats_rate_card_invalid_recovers_after_the_card_is_fixed(
    tmp_path: Path, text: str
) -> None:
    path = tmp_path / "rates.json"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(StatsError) as caught:
        load_rates(path)
    _assert_fmea(caught.value, FmeaId.STATS_RATE_CARD_INVALID)
    assert str(path) in caught.value.message

    path.write_text(json.dumps({"models": {"m": {"input": 1.0, "output": 2.0}}}), encoding="utf-8")
    assert load_rates(path)["status"] == "ok"


@pytest.mark.fmea
def test_stats_project_config_invalid_recovers_after_the_json_is_fixed(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "{not json")
    args = _args(repo, tmp_path / "home", "11")

    with pytest.raises(StatsError) as caught:
        delivery_stats.build_report(args)
    _assert_fmea(caught.value, FmeaId.STATS_PROJECT_CONFIG_INVALID)

    _write_config(repo, {"base_branch": "main"})
    assert delivery_stats.build_report(args)["epic"]["number"] == 10


@pytest.mark.fmea
def test_stats_glab_auth_missing_recovers_offline(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"base_branch": "main", "tracker": GITLAB})
    args = _args(repo, tmp_path / "home", None)

    with patch.object(delivery_stats, "_run", UnauthenticatedGlab()):
        with pytest.raises(StatsError) as caught:
            delivery_stats.build_report(args)
        _assert_fmea(caught.value, FmeaId.STATS_GLAB_AUTH_MISSING)
        assert GITLAB["host"] in caught.value.message

        args.tickets = "11"
        assert delivery_stats.build_report(args)["epic"]["number"] == 10


@pytest.mark.fmea
def test_stats_gitlab_tracker_unset_recovers_after_host_and_project_are_set(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, {"base_branch": "main"})
    subprocess.run(
        ["git", "remote", "add", "origin", "https://gitlab.example.test/"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    args = _args(repo, tmp_path / "home", None)

    with pytest.raises(StatsError) as caught:
        delivery_stats.build_report(args)
    _assert_fmea(caught.value, FmeaId.STATS_GITLAB_TRACKER_UNSET)

    _write_config(repo, {"base_branch": "main", "tracker": GITLAB})
    tracker = resolve_project_tracker(repo).effective
    assert tracker is not None
    project = delivery_stats._gitlab_project(tracker)
    assert project.url == "https://gitlab.example.test/group/project"


@pytest.mark.fmea
def test_stats_repo_not_git_recovers_with_a_git_checkout(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"base_branch": "main"})
    plain = tmp_path / "plain"
    plain.mkdir()
    args = _args(plain, tmp_path / "home", "11")

    with pytest.raises(StatsError) as caught:
        delivery_stats.build_report(args)
    _assert_fmea(caught.value, FmeaId.STATS_REPO_NOT_GIT)
    assert str(plain.resolve()) in caught.value.message

    args.repo = str(repo)
    assert delivery_stats.build_report(args)["epic"]["number"] == 10


@pytest.mark.fmea
def test_stats_tickets_invalid_recovers_with_issue_numbers(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"base_branch": "main"})
    args = _args(repo, tmp_path / "home", "11,#12")

    with pytest.raises(StatsError) as caught:
        delivery_stats.build_report(args)
    _assert_fmea(caught.value, FmeaId.STATS_TICKETS_INVALID)
    assert "'#12'" in caught.value.message

    args.tickets = "11"
    assert delivery_stats.build_report(args)["epic"]["number"] == 10


@pytest.mark.fmea
def test_stats_epic_without_activity_recovers_with_the_right_tickets(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"base_branch": "main"})
    args = _args(repo, tmp_path / "home", "99")

    with pytest.raises(StatsError) as caught:
        delivery_stats.build_report(args)
    _assert_fmea(caught.value, FmeaId.STATS_EPIC_WITHOUT_ACTIVITY)
    assert "#10" in caught.value.message

    args.tickets = "11"
    assert delivery_stats.build_report(args)["epic"]["number"] == 10
