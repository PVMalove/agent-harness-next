"""FMEA report-commit-map-incomplete: commit_map does not map the created commits; recovery after remapping (ADR 0041)."""

from __future__ import annotations

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.json_types import JsonObject
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow.commit_plan import check_report

FIRST, SECOND = "1" * 40, "2" * 40
PLAN = [
    {"id": "a", "summary": "first", "expected_paths": ["x"], "covers": [1]},
    {"id": "b", "summary": "second", "expected_paths": ["y"], "covers": [2]},
]
DISPATCH: JsonObject = {
    "role": "developer",
    "purpose": "work",
    "commit_plan": PLAN,
    "definition_of_done": ["one", "two"],
}
RETRY: JsonObject = {**DISPATCH, "transition": {"next_action": "developer-retry"}}
MAPPED = [
    {"commit_sha": FIRST, "plan_entry_id": "a"},
    {"commit_sha": SECOND, "plan_entry_id": "b"},
]

BROKEN: dict[str, tuple[JsonObject, list[object]]] = {
    "missing": (DISPATCH, []),
    "extra_key": (DISPATCH, [{**MAPPED[0], "note": "x"}, MAPPED[1]]),
    "not_string": (DISPATCH, [{"commit_sha": 1, "plan_entry_id": "a"}, MAPPED[1]]),
    "repeated_pair": (DISPATCH, [MAPPED[0], MAPPED[0], MAPPED[1]]),
    "unknown_entry": (
        DISPATCH,
        [MAPPED[0], {"commit_sha": SECOND, "plan_entry_id": "z"}],
    ),
    "foreign_commit": (
        DISPATCH,
        [*MAPPED, {"commit_sha": "3" * 40, "plan_entry_id": "a"}],
    ),
    "unmapped_commit": (DISPATCH, [MAPPED[0]]),
    "retry_missing": (RETRY, []),
    "retry_same_entry": (
        RETRY,
        [MAPPED[0], {"commit_sha": SECOND, "plan_entry_id": "a"}],
    ),
}


def _resolve(sha: str) -> str:
    if sha not in (FIRST, SECOND, "3" * 40):
        raise CoordinatorError("not a commit", remedy="pass a commit")
    return sha


@pytest.mark.fmea
@pytest.mark.parametrize(("dispatch", "commit_map"), BROKEN.values(), ids=BROKEN.keys())
def test_report_commit_map_incomplete_recovers_after_remapping(
    dispatch: JsonObject, commit_map: list[object]
) -> None:
    with pytest.raises(CoordinatorError) as caught:
        check_report({"commit_map": commit_map}, dispatch, [FIRST, SECOND], _resolve)

    entry = find_entry(FmeaId.REPORT_COMMIT_MAP_INCOMPLETE)
    assert entry is not None
    assert caught.value.fmea is FmeaId.REPORT_COMMIT_MAP_INCOMPLETE
    assert caught.value.remedy == entry.recovery

    check_report({"commit_map": MAPPED}, dispatch, [FIRST, SECOND], _resolve)
