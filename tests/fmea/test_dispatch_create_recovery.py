"""FMEA dispatch-candidate-missing, dispatch-transition-digest-missing, dispatch-not-next-action (ADR 0041).

Every test drives a real batch on a file ledger to an accepted developer candidate, where the next
prepared dispatch is code-review.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration import coordinator
from harness.orchestration.core.utils import CoordinatorError
from tests.orchestration import test_coordinator as coordinator_tests

Reviewable = tuple["coordinator_tests.CoordinatorRetryRoutingTests", str, str]


@pytest.fixture
def reviewable() -> Iterator[Reviewable]:
    fixture = coordinator_tests.CoordinatorRetryRoutingTests()
    fixture.file_ledger = True
    fixture.setUp()
    try:
        batch_id = fixture._create_batch()["batch_id"]
        fixture._accepted_architect(batch_id)
        yield fixture, batch_id, fixture._accepted_candidate(batch_id, "x")
    finally:
        fixture.tearDown()


def _refused(call: Callable[[], object], fmea: FmeaId) -> CoordinatorError:
    with pytest.raises(CoordinatorError) as caught:
        call()
    entry = find_entry(fmea)
    assert entry is not None
    assert caught.value.fmea is fmea
    assert caught.value.remedy == entry.recovery
    return caught.value


@pytest.mark.fmea
def test_dispatch_candidate_missing_recovers_with_the_candidate_commit(
    reviewable: Reviewable,
) -> None:
    fixture, batch_id, candidate = reviewable

    error = _refused(
        lambda: fixture._dispatch(batch_id, "code-review"),
        FmeaId.DISPATCH_CANDIDATE_MISSING,
    )
    assert "code-review" in error.message

    assert fixture._dispatch(batch_id, "code-review", candidate=candidate)["brief"][
        "role"
    ] == ("code-review")


@pytest.mark.fmea
def test_dispatch_transition_digest_missing_recovers_with_the_proposed_digest(
    reviewable: Reviewable,
) -> None:
    fixture, batch_id, candidate = reviewable
    fields = fixture._proposal_fields(batch_id, "code-review", "work", candidate)

    error = _refused(
        lambda: coordinator.create_dispatch(
            fixture._args(**fields, **fixture._approval())
        ),
        FmeaId.DISPATCH_TRANSITION_DIGEST_MISSING,
    )
    assert "currently proposed:" in error.message
    digest = fixture._propose(batch_id, "code-review", candidate=candidate)[
        "transition_digest"
    ]

    created = coordinator.create_dispatch(
        fixture._args(transition_digest=digest, **fields, **fixture._approval())
    )
    assert created["brief"]["role"] == "code-review"


@pytest.mark.fmea
def test_dispatch_not_next_action_recovers_with_the_prepared_role(
    reviewable: Reviewable,
) -> None:
    fixture, batch_id, candidate = reviewable

    error = _refused(
        lambda: fixture._dispatch(batch_id, "qa", candidate=candidate),
        FmeaId.DISPATCH_NOT_NEXT_ACTION,
    )
    assert "code-review" in error.message
    # The mutation phase follows an accepted qa of a batch with a mutation policy, never a review.
    _refused(
        lambda: fixture._dispatch(batch_id, "mutation-qa", candidate=candidate),
        FmeaId.DISPATCH_NOT_NEXT_ACTION,
    )

    assert fixture._dispatch(batch_id, "code-review", candidate=candidate)["brief"][
        "role"
    ] == ("code-review")
