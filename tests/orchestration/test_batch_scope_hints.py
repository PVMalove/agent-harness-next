"""``batch preflight`` names the tests of expected modules that the batch scope leaves out (#1330)."""

from __future__ import annotations

from pathlib import Path

from harness.orchestration.workflow.batch import _companion_tests

ROOT = Path(__file__).resolve().parents[2]


def test_a_test_of_an_expected_module_outside_the_scope_is_named() -> None:
    hints = _companion_tests(
        ROOT,
        ["harness/orchestration/workflow/commit_plan.py"],
        ["harness/orchestration/**"],
    )

    assert "tests/orchestration/test_commit_plan.py" in hints


def test_a_scope_that_covers_the_tests_gives_no_hint() -> None:
    hints = _companion_tests(
        ROOT,
        ["harness/orchestration/workflow/commit_plan.py"],
        ["harness/orchestration/**", "tests/**"],
    )

    assert hints == []


def test_non_python_expected_files_give_no_hint() -> None:
    assert (
        _companion_tests(ROOT, ["docs/adr/0045-batch-scope-extension.md"], ["docs/**"])
        == []
    )
