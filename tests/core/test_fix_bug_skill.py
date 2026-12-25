"""The /fix-bug skill (#1542, R1 and R15): its SKILL.md contract and its place in the catalog."""

from __future__ import annotations

import json
from pathlib import Path

from harness.bin.harness import package_files
from tests.core.test_developer_skill import _frontmatter, _section

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / "skills/first-party/engineering/fix-bug"
SKILL = SKILL_DIR / "SKILL.md"


def _skill_text() -> str:
    return " ".join(SKILL.read_text(encoding="utf-8").split())


def test_fix_bug_skill_is_explicit_only_and_names_its_options() -> None:
    fields = _frontmatter(SKILL)
    assert fields["name"] == "fix-bug"
    assert fields["disable-model-invocation"] == "true"
    assert "`type::bug`" in fields["description"]
    assert "`type::hotfix`" in fields["description"]
    codex = (SKILL_DIR / "agents/openai.yaml").read_text(encoding="utf-8")
    assert "allow_implicit_invocation: false" in codex
    assert "--target hotfix|hotfix=X.Y|integration=<branch>" in _skill_text()


def test_fix_bug_stops_on_the_opt_in_and_the_label_before_any_write() -> None:
    opt_in = _section(SKILL, "1. Check the opt-in")
    assert "`backend-orchestration`" in opt_in
    assert "stop before any write" in opt_in
    assert "`/fast-implement`" in opt_in
    label = _section(SKILL, "2. Read the ticket")
    assert "exactly one of `type::bug` and `type::hotfix`" in label
    assert "stop before any write" in label
    text = _skill_text()
    assert text.index("1. Check the opt-in") < text.index("batch release-branch")
    assert text.index("2. Read the ticket") < text.index("tracker_actions` in order")


def test_fix_bug_confirms_before_the_release_branch_and_the_tracker_actions() -> None:
    confirm = _section(SKILL, "4. Confirm")
    assert "one explicit question" in confirm
    assert "no batch is created" in confirm
    apply = _section(SKILL, "5. Apply the confirmed actions")
    assert "Only after the yes" in apply
    assert "batch release-branch --line X.Y --confirmed-by <human>" in apply
    assert "`tracker_actions` empty" in apply
    text = _skill_text()
    assert text.index("4. Confirm") < text.index("batch release-branch --line")
    assert text.index("batch release-branch --line") < text.index(
        "batch create --kind bugfix"
    )


def test_fix_bug_writes_the_fragment_at_the_changelog_stage_and_never_opens_a_pr() -> (
    None
):
    drive = _section(SKILL, "7. Drive the batch to publish")
    assert "batch changelog --batch <id> --entry-file <path>" in drive
    assert "Changelog entries" in drive
    assert "always dispatch `code-review`" in drive
    assert "A hotfix always needs the human" in drive
    finish = _section(SKILL, "8. Finish")
    assert "`/to-pull-requests <ID>`" in finish
    assert "never merge" in finish
    assert "Never open a PR, never merge anything" in _skill_text()


def test_engineering_suite_ships_and_registers_the_fix_bug_skill() -> None:
    files = package_files(["engineering-suite"])
    assert files[".harness/skills/fix-bug/SKILL.md"] == SKILL.read_bytes()
    capabilities = json.loads(
        (ROOT / "harness/CAPABILITIES.json").read_text(encoding="utf-8")
    )
    assert (
        "first-party/engineering/fix-bug"
        in capabilities["engineering-suite"]["additions"]
    )
    registry = (ROOT / "skills/REGISTRY.md").read_text(encoding="utf-8")
    assert "| `fix-bug` | `skills/first-party/engineering/fix-bug` |" in registry
