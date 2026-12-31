"""The test-author's only legitimate calls pass the project-wide hooks, not only its own guard."""

from __future__ import annotations

from pathlib import Path

from tests.core.hooks.support import ISSUE, Write, git, judge, make_project

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "harness" / "project" / "agents" / "test-author.md"
RUNNER = ".claude/hooks/run-test.sh tests.unit.test_price.TestPrice.test_total"


def test_the_project_rules_pass_the_calls_of_the_test_author(tmp_path: Path) -> None:
    root = make_project(tmp_path / "project")
    git(root, "switch", "-q", "-c", ISSUE)

    for action in (Write("tests/unit/test_price.py"), RUNNER):
        outcome = judge("claude", action, root, extra={"agent_type": "test-author"})
        assert outcome is not None and outcome.verdicts
        assert {v.decision for v in outcome.verdicts.values()} == {"allow"}, action


def test_the_agent_frontmatter_runs_only_its_own_guard() -> None:
    frontmatter = AGENT.read_text(encoding="utf-8").split("---", 2)[1]

    assert "test-author-guard.py" in frontmatter
    assert "guard.sh" not in frontmatter
