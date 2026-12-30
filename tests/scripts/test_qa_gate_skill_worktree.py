"""The qa-gate skill must work in a linked worktree, as its mark hook already does."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _text(path: Path) -> str:
    """The file's text with line wrapping collapsed, so a phrase may span lines."""
    return " ".join(path.read_text(encoding="utf-8").split())


SKILL = ROOT / "skills" / "first-party" / "engineering" / "qa-gate" / "SKILL.md"


def test_the_skill_falls_back_to_the_main_worktree_for_the_gitignored_harness() -> None:
    text = _text(SKILL)
    assert "git worktree list --porcelain" in text
    assert "linked worktree" in text
    # Only the config and the wrapper come from the main worktree; commands run in this one.
    assert "working directory" in text
    assert "`.harness/project.json`" in text
    assert "test_summary.py" in text
