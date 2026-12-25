"""`harness health` reports a deleted skill-profile directory and `--fix` restores it (ADR 0044)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from tests.core.test_uninstall import git, harness


def _config(repo: Path, data: object) -> None:
    (repo / ".harness/skill-profiles.json").write_text(
        json.dumps(data), encoding="utf-8"
    )


def _checks(repo: Path, *flags: str) -> dict[str, dict[str, object]]:
    result = harness("health", str(repo), "--json", *flags)
    report = json.loads(result.stdout)
    return {check["id"]: check for check in report["checks"]}


def _isolation_only(check: dict[str, object]) -> bool:
    """Профиль без расхождений: остаётся только предупреждение об изоляции Claude Code (ADR 0044, H4)."""
    message = str(check["message"])
    return (
        check["status"] == "warn"
        and message.startswith("изоляция не гарантирована для runtime claude")
        and ";" not in message
        and not check.get("fix")
    )


def test_a_deleted_profile_directory_is_restored_by_health_fix(tmp_path: Path) -> None:
    repo = tmp_path / "project"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    assert (
        harness("init", str(repo), "--capability", "engineering-suite").returncode == 0
    )
    mentions = ["diagnosing-bugs", "fast-implement", "implement"]
    _config(
        repo, {"profiles": {"core": {"skills": ["tdd"], "ignore_mentions": mentions}}}
    )
    assert harness("update", str(repo)).returncode == 0
    assert _isolation_only(_checks(repo)["files.skill_profiles"])
    shutil.rmtree(repo / ".harness/skill-profiles/core")

    checks = _checks(repo)

    assert checks["files.skill_profiles"]["status"] == "warn"
    assert "harness" in str(checks["files.skill_profiles"]["fix"])
    assert "update" in str(checks["files.skill_profiles"]["fix"])
    assert checks["files.skill_snapshot"]["status"] == "ok"

    fixed = _checks(repo, "--fix")

    assert _isolation_only(fixed["files.skill_profiles"])
    assert fixed["files.skill_snapshot"]["status"] == "ok"
    assert (repo / ".harness/skill-profiles/core/tdd/SKILL.md").is_file()
