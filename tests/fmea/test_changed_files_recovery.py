"""FMEA report-changed-files-mismatch: changed_files differs from the reported commit's diff (ADR 0041)."""

from __future__ import annotations

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration.core.utils import CoordinatorError
from tests.orchestration import test_coordinator as coordinator_tests


@pytest.mark.fmea
def test_report_changed_files_mismatch_recovers_with_the_diff_of_commit_sha() -> None:
    fixture = coordinator_tests.CoordinatorRetryRoutingTests()
    fixture.file_ledger = True
    fixture.setUp()
    try:
        batch_id = fixture._create_batch()["batch_id"]
        fixture._accepted_architect(batch_id)
        brief = fixture._dispatch(batch_id, "developer")["brief"]
        fixture._start(brief["dispatch_id"])
        candidate, changed = fixture._developer_commit("x")

        with pytest.raises(CoordinatorError) as caught:
            fixture._submit(
                brief["dispatch_id"],
                fixture._developer_report(brief, candidate, [*changed, "extra.txt"]),
            )
        entry = find_entry(FmeaId.REPORT_CHANGED_FILES_MISMATCH)
        assert entry is not None
        assert caught.value.fmea is FmeaId.REPORT_CHANGED_FILES_MISMATCH
        assert caught.value.remedy == entry.recovery
        assert "extra.txt" in caught.value.message

        fixture._submit(
            brief["dispatch_id"], fixture._developer_report(brief, candidate, changed)
        )
    finally:
        fixture.tearDown()
