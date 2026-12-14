"""Regression tests for Gemini completeness gaps across health, orchestration and reporting (#1492)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest

from harness.health.runtime_contract import GEMINI_CANONICAL_TO_NATIVE
from harness.orchestration import coordinator, hook_policy, worktree_session
from harness.orchestration.core.utils import CoordinatorError
from harness.reporting import baseline, delivery_stats, terminal
from harness.reporting.common import MISSING


def test_hook_policy_marks_gemini_paths_sensitive() -> None:
    assert hook_policy.is_sensitive_path(".gemini/settings.json")
    assert hook_policy.is_sensitive_path(".gemini/hooks/guard.sh")
    assert hook_policy.is_sensitive_path(".gemini/agents/reviewer.md")


def test_hook_drivers_maps_agree_with_runtime_contract() -> None:
    hooks_src = Path(__file__).resolve().parents[2] / "harness/project/hooks"
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(hooks_src))
    try:
        import hook_drivers  # type: ignore[import-not-found]
    finally:
        sys.path.remove(str(hooks_src))

    for (canon_event, canon_tool), (native_event, native_tool) in GEMINI_CANONICAL_TO_NATIVE:
        assert hook_drivers.GEMINI_EVENT_MAP[native_event] == canon_event
        if native_tool != "*":
            assert hook_drivers.GEMINI_TOOL_MAP[native_tool] == canon_tool


def test_worktree_prepare_supports_gemini_and_rejects_network_access(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    wt = tmp_path / "wt"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "feature/issue-1-demo", str(wt)], cwd=repo, check=True)

    parser = coordinator.parser()
    parsed = parser.parse_args(
        ["--repo", str(repo), "worktree", "prepare", "--runtime", "gemini", "--worktree", str(wt)]
    )
    assert parsed.runtime == "gemini"

    result = worktree_session.prepare_session(parsed)
    argv = result["argv"]
    assert isinstance(argv, list)
    assert argv[0] == "gemini"
    assert "--include-directories" in argv
    assert str(wt.resolve()) in argv

    bad_args = argparse.Namespace(
        repo=str(repo),
        worktree=str(wt),
        runtime="gemini",
        network_access="enabled",
        launch=False,
        state_dir=None,
    )
    with pytest.raises(CoordinatorError, match="--network-access"):
        worktree_session.prepare_session(bad_args)


def test_delivery_stats_derives_activity_window_without_claude_sessions(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
    (repo / "a.txt").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "init"],
        cwd=repo,
        env={
            "PATH": "/usr/bin:/bin",
            "GIT_AUTHOR_DATE": "2026-12-13T09:00:00Z",
            "GIT_COMMITTER_DATE": "2026-12-13T09:00:00Z",
        },
        check=True,
    )
    subprocess.run(["git", "switch", "-q", "-c", "feature/issue-42-gemini-only"], cwd=repo, check=True)
    (repo / "a.txt").write_text("step1\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "step1"],
        cwd=repo,
        env={
            "PATH": "/usr/bin:/bin",
            "GIT_AUTHOR_DATE": "2026-12-13T10:00:00Z",
            "GIT_COMMITTER_DATE": "2026-12-13T10:00:00Z",
        },
        check=True,
    )
    (repo / "a.txt").write_text("step2\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "step2"],
        cwd=repo,
        env={
            "PATH": "/usr/bin:/bin",
            "GIT_AUTHOR_DATE": "2026-12-13T11:00:00Z",
            "GIT_COMMITTER_DATE": "2026-12-13T11:00:00Z",
        },
        check=True,
    )

    home = tmp_path / "home"
    gemini_dir = home / ".gemini" / "tmp" / "proj-1"
    (gemini_dir / "chats").mkdir(parents=True)
    (gemini_dir / ".project_root").write_text(str(repo), encoding="utf-8")
    (gemini_dir / "chats" / "session-1.jsonl").write_text(
        json.dumps(
            {
                "id": "g1",
                "type": "gemini",
                "timestamp": "2026-12-13T10:30:00Z",
                "model": "gemini-3-pro-preview",
                "tokens": {"input": 500, "cached": 100, "output": 120},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    args = argparse.Namespace(
        epic=100,
        repo=str(repo),
        base="main",
        tickets="42",
        home=str(home),
        claude_projects=[],
        codex_sessions=str(home / ".codex/sessions"),
        gemini_sessions=str(home / ".gemini"),
        rates=None,
        orchestration_state_dir=None,
    )
    report = delivery_stats.build_report(args)
    assert report["claude"]["status"] == MISSING
    assert report["gemini"]["status"] == "ok"
    assert report["gemini"]["models"]["gemini-3-pro-preview"]["input_tokens"] == 500


def test_baseline_includes_gemini_and_stays_compatible_with_legacy_baselines(
    tmp_path: Path,
) -> None:
    report = {
        "generated_at": "2026-12-13T12:00:00Z",
        "repository": "/tmp/repo",
        "epic": {"number": 10, "title": "Demo"},
        "tickets_closed": 0,
        "tickets_total": 0,
        "claude": {"status": MISSING, "reason": "none"},
        "codex": {"status": MISSING, "reason": "none"},
        "gemini": {
            "status": "ok",
            "attribution": "estimated",
            "sessions": 1,
            "turns": 2,
            "models": {
                "gemini-3-pro-preview": {
                    "input_tokens": 1000,
                    "cached_input_tokens": 250,
                    "output_tokens": 200,
                    "turns": 2,
                }
            },
        },
        "cache": None,
        "cost": {"status": MISSING, "reason": "none"},
        "volume": {"totals": {"insertions": 0, "deletions": 0, "files": 0, "commits": 0}, "entries": []},
        "adr_added": 0,
        "tickets": [],
        "orchestration": {"status": MISSING, "reason": "none"},
    }
    snap = baseline.baseline_snapshot(report)
    assert "gemini" in snap["providers"]
    assert snap["providers"]["gemini"]["status"] == "ok"
    assert snap["providers"]["gemini"]["total_tokens"] == 1200
    assert snap["providers"]["gemini"]["cache_read_tokens"] == 250

    path = tmp_path / "baseline.json"
    baseline.save_baseline(snap, path)
    loaded = baseline.load_baseline(path)
    assert loaded == snap

    comparison = baseline.compare_baseline(loaded, snap)
    assert comparison["delta"]["providers"]["gemini"]["total_tokens"] == 0

    report["comparison"] = comparison
    rendered = terminal.render_terminal(report)
    assert "Gemini:" in rendered

    # Legacy baseline without gemini still loads cleanly.
    legacy = {**snap, "providers": {"claude": snap["providers"]["claude"], "codex": snap["providers"]["codex"]}}
    legacy_path = tmp_path / "legacy.json"
    baseline.save_baseline(legacy, legacy_path)
    assert "gemini" not in baseline.load_baseline(legacy_path)["providers"]
