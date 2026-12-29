"""Keep standards discovery and review instructions aligned."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills/first-party/engineering"
REVIEW = SKILLS / "code-review/SKILL.md"
AGENT = ROOT / "harness/project/agents/code-review-standards.md"
ROLE = ROOT / "harness/orchestration/roles/code-review.md"


@pytest.mark.parametrize(
    "path",
    [SKILLS / "architect/SKILL.md", SKILLS / "developer/SKILL.md", REVIEW, AGENT, ROLE],
)
def test_standards_route(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert "**Engineering standards**" in text
    route = text.split("**Engineering standards**", 1)[1].split("\n\n", 2)[1]
    for phrase in (
        "Context Package" if path == ROLE else "Context Package standards first",
        "coordinator",
        ".harness/standards/INDEX.md",
        "harness standards search",
        "local overrides",
        "library is absent",
        "project rules",
        "theory-only",
        "warning",
    ):
        assert phrase in route
    if path == ROLE:
        assert "`standards` slot" in route
    if path == SKILLS / "architect/SKILL.md":
        assert "audience: architect" in route
        assert "standard IDs" in text
    if path == SKILLS / "developer/SKILL.md":
        assert "`common` and the target language" in route
    if path in (REVIEW, AGENT, ROLE):
        for phrase in (
            "Standards axis",
            "C06",
            "C06-standards-review-checklist.md",
            "C09",
            "C09-observability-checklist.md",
            "Spec",
            "read-only",
            "rebuild",
            "smell baseline",
        ):
            assert phrase in route


def test_review_handoff() -> None:
    text = REVIEW.read_text(encoding="utf-8")
    prompt = text.split("**`code-review-standards` prompt**")[1].split(
        "**`code-review-spec` prompt**"
    )[0]
    assert "C06" in prompt and "C09" in prompt and "sources" in prompt
