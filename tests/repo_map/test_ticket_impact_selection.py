"""Выбор `ticket-impact`: тесты diff тикета плюс `related_tests` ChangeImpact (#1539, R7)."""

from __future__ import annotations

from harness.repo_map.change_impact import (
    WIDEN_NO_TESTS,
    WIDEN_QA_SCOPE_FULL,
    ChangedPath,
    ImpactSet,
    TicketDiffSelection,
    UnknownReason,
    ticket_impact_selection,
)


def _impact(
    related: tuple[str, ...] = (), unknown: tuple[UnknownReason, ...] = ()
) -> ImpactSet:
    return ImpactSet(
        changed=(ChangedPath("modified", "harness/a.py"),),
        impacted_modules=("harness.a",),
        related_tests=related,
        unknown=unknown,
    )


def test_ticket_impact_is_the_union_of_diff_tests_and_importer_tests() -> None:
    diff = TicketDiffSelection(python_tests=("tests/test_a.py",))
    selection = ticket_impact_selection(diff, _impact(related=("tests/test_b.py",)))
    assert selection.python_tests == ("tests/test_a.py", "tests/test_b.py")
    assert selection.full is False
    assert selection.widened == ()


def test_ticket_impact_widens_to_full_on_an_unknown_reason() -> None:
    diff = TicketDiffSelection(python_tests=("tests/test_a.py",))
    reason = UnknownReason("non-python-file", "native/x.rs", "not Python")
    selection = ticket_impact_selection(diff, _impact(unknown=(reason, reason)))
    assert selection.full is True
    assert selection.widened == ("non-python-file",)
    assert selection.python_tests == ()
    assert selection.cargo_targets == ()


def test_ticket_impact_widens_to_full_on_a_requested_full_scope() -> None:
    diff = TicketDiffSelection(python_tests=("tests/test_a.py",))
    selection = ticket_impact_selection(
        diff, _impact(related=("tests/test_b.py",)), full_requested=True
    )
    assert selection.full is True
    assert selection.widened == (WIDEN_QA_SCOPE_FULL,)
    assert selection.python_tests == ()


def test_ticket_impact_widens_to_full_on_an_empty_selection() -> None:
    selection = ticket_impact_selection(TicketDiffSelection(), _impact())
    assert selection.full is True
    assert selection.widened == (WIDEN_NO_TESTS,)
