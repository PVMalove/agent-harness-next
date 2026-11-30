"""FMEA integration-record-missing and qa-evidence-missing on a published ticket branch (ADR 0041)."""

from __future__ import annotations

import argparse
import subprocess
from collections.abc import Iterator

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration import coordinator
from harness.orchestration.core.utils import CoordinatorError
from tests.orchestration.test_integration_record import PublishedBranch


@pytest.fixture
def published() -> Iterator[tuple[PublishedBranch, str]]:
    branch = PublishedBranch()
    branch.keep_state_in_repo()
    try:
        yield branch, str(branch.publish()["candidate"])
    finally:
        branch.close()


def _assert_fmea(error: CoordinatorError, fmea: FmeaId) -> None:
    entry = find_entry(fmea)
    assert entry is not None
    assert error.fmea is fmea
    assert error.remedy == entry.recovery


@pytest.mark.fmea
def test_integration_record_missing_recovers_after_integration_prepare(
    published: tuple[PublishedBranch, str],
) -> None:
    branch, _ = published
    status = {"record": None, "ticket": branch.ticket, "branch": branch.branch, "batch": None}

    with pytest.raises(CoordinatorError) as caught:
        coordinator.integration_status(branch.args(**status))
    _assert_fmea(caught.value, FmeaId.INTEGRATION_RECORD_MISSING)

    record = branch.prepare()["integration_record_id"]
    assert coordinator.integration_status(branch.args(**status))["integration_record_id"] == record


@pytest.mark.fmea
def test_qa_evidence_missing_recovers_with_the_candidate_qa_accepted(
    published: tuple[PublishedBranch, str],
) -> None:
    branch, candidate = published

    def evidence(commit: str) -> dict[str, object]:
        return coordinator.qa_evidence(
            argparse.Namespace(
                repo=str(branch.repo),
                ticket=branch.ticket,
                branch=branch.branch,
                candidate_commit=commit,
            )
        )

    parent = subprocess.run(
        ["git", "-C", str(branch.repo), "rev-parse", f"{candidate}^"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    with pytest.raises(CoordinatorError) as caught:
        evidence(parent)
    _assert_fmea(caught.value, FmeaId.QA_EVIDENCE_MISSING)

    assert evidence(candidate)["candidate_commit"] == candidate
