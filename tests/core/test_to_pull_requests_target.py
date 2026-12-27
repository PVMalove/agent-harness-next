"""`/to-pull-requests --target` (#1542, R11): the PR opens into the target of the bugfix batch and
`ticket-impact` evidence confirms a pair only into `integration/*` or `release/*`."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / "skills/first-party/engineering/to-pull-requests"
ROUTE = SKILL_DIR / "references/integration-route.md"


def _text(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def _step(number: int) -> str:
    text = _text(SKILL_DIR / "SKILL.md")
    start = text.index(f" {number}. ")
    return text[start : text.index(f" {number + 1}. ", start)]


def _bugfix_target() -> str:
    route = _text(ROUTE)
    start = route.index("## Bugfix target")
    return route[start : route.index("## A.", start)]


def test_to_pull_requests_target_takes_the_flag_then_the_bugfix_batch_target() -> None:
    step = _step(1)
    assert step.index("`--target <branch>`") < step.index("the bugfix batch target")
    assert step.index("the bugfix batch target") < step.index(
        "`## Integration Branch` section"
    )
    assert "`references/integration-route.md`" in step
    section = _bugfix_target()
    assert (
        "the batch's `integration_ref` that `integration status <ticket-branch>` reports"
        in section
    )
    assert "If `--target` differs from that target, stop" in section


def test_to_pull_requests_target_matches_the_ticket_type() -> None:
    section = _bugfix_target()
    assert "A `release/*` target is allowed only for a `type::hotfix` ticket" in section
    assert (
        "a `type::bug` ticket of a bugfix batch targets only `integration/*`" in section
    )


def test_to_pull_requests_target_refuses_a_release_source_branch() -> None:
    assert "nor `integration/*`/`release/*`" in _step(2)


def test_to_pull_requests_target_accepts_ticket_impact_only_off_the_base_branch() -> (
    None
):
    route = _text(ROUTE)
    assert (
        "into an `integration/*` or `release/*` branch is confirmed by `ticket-impact`"
        in route
    )
    assert (
        "a pair into `base_branch` is confirmed only by `full`, never by `ticket-impact`"
        in route
    )
