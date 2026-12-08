"""FMEA dispatch-wrong-transport and review-checkout-dirty: a dispatch cannot be sent as given (ADR 0041)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.json_types import JsonObject
from harness.orchestration import coordinator
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow.delivery import _validate_checkout, _validate_sendable


def _assert_fmea(error: CoordinatorError, fmea: FmeaId) -> None:
    entry = find_entry(fmea)
    assert entry is not None
    assert error.fmea is fmea
    assert error.remedy == entry.recovery


BOUNDARIES: dict[str, tuple[JsonObject, list[str]]] = {
    "qa": ({"role": "qa", "purpose": "verification"}, ["qa", "run", "--dispatch", "d"]),
    "publish": (
        {"role": "developer", "purpose": "publish"},
        ["dispatch", "publish", "--dispatch", "d"],
    ),
}


@pytest.mark.fmea
@pytest.mark.parametrize(("dispatch", "boundary"), BOUNDARIES.values(), ids=BOUNDARIES.keys())
def test_dispatch_wrong_transport_recovers_through_its_coordinator_boundary(
    dispatch: JsonObject, boundary: list[str]
) -> None:
    with pytest.raises(CoordinatorError) as caught:
        _validate_sendable(dispatch)
    _assert_fmea(caught.value, FmeaId.DISPATCH_WRONG_TRANSPORT)

    parsed = coordinator.parser().parse_args(["--repo", ".", *boundary])
    assert parsed.dispatch == "d"


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


@pytest.mark.fmea
def test_review_checkout_dirty_recovers_after_the_checkout_is_cleaned(tmp_path: Path) -> None:
    repo = tmp_path / "review"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "a.txt").write_text("candidate\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "candidate")
    candidate = _git(repo, "rev-parse", "HEAD")
    stray = repo / "notes.txt"
    stray.write_text("left over\n", encoding="utf-8")

    with pytest.raises(CoordinatorError) as caught:
        _validate_checkout(repo, candidate, base, ["a.txt"])
    _assert_fmea(caught.value, FmeaId.REVIEW_CHECKOUT_DIRTY)
    assert "notes.txt" in caught.value.message

    stray.unlink()
    _validate_checkout(repo, candidate, base, ["a.txt"])
