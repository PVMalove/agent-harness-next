"""The structural diff-guard of Python tests (issue #1638)."""

from __future__ import annotations

import pytest

from harness.health.isolated_runner_test_diff import (
    diff_guard_enabled,
    python_weakening,
)

BASE = """\
import pytest

CASES = [1, 2]
DYNAMIC = sorted(CASES)


def check(value):
    assert value > 0


@pytest.fixture(params=["a", "b"])
def letter(request):
    return request.param


@pytest.mark.parametrize("value", CASES)
def test_named(value):
    check(value)
    assert value < 3


@pytest.mark.parametrize("value, expected", [(1, 2), pytest.param(2, 3, id="two")])
def test_literal(value, expected):
    with pytest.raises(ValueError):
        int("x")
    assert value + 1 == expected


@pytest.mark.parametrize("value", DYNAMIC)
def test_dynamic(value):
    assert value


@pytest.mark.parametrize("size", [1, 2])
class TestBox:
    def test_size(self, size):
        self.assertEqual(size, size)
        assert size
"""


def _edit(old: str, new: str) -> str:
    assert BASE.count(old) == 1, old
    return BASE.replace(old, new)


@pytest.mark.parametrize(
    ("after", "reason"),
    [
        (None, "test_function_removed"),
        ("", "test_function_removed"),
        (_edit("def test_named(", "def check_named("), "test_function_removed"),
        (_edit("def test_size(", "def size("), "test_function_removed"),
        (_edit("class TestBox:", "class Box:"), "test_function_removed"),
        (_edit("    assert value < 3\n", ""), "assertion_removed"),
        (_edit("    assert value < 3\n", "    assert True\n"), "assertion_removed"),
        (_edit("    assert value > 0\n", "    pass\n"), "assertion_removed"),
        (_edit("        self.assertEqual(size, size)\n", ""), "assertion_removed"),
        (
            _edit("    with pytest.raises(ValueError):\n", "    if value:\n"),
            "assertion_removed",
        ),
        # A later, weaker definition replaces the test at import time.
        (BASE + "\n\ndef test_dynamic(value):\n    pass\n", "assertion_removed"),
        (BASE + "\n\nclass TestBox:\n    pass\n", "test_function_removed"),
        (_edit("CASES = [1, 2]", "CASES = [1]"), "parameter_case_removed"),
        (_edit("[(1, 2), ", "["), "parameter_case_removed"),
        (_edit("(1, 2), pytest", "(1, 1 + 1), pytest"), "parameter_case_removed"),
        (_edit('params=["a", "b"]', 'params=["a"]'), "parameter_case_removed"),
        (_edit('"value", DYNAMIC', '"value", [1]'), "parameter_case_removed"),
        (_edit('"size", [1, 2]', '"size", [1]'), "parameter_case_removed"),
        (BASE + "def broken(\n", "test_file_unparsable"),
        (BASE + "\0", "test_file_unparsable"),
    ],
)
def test_a_weakened_file_has_a_reason(after: str | None, reason: str) -> None:
    assert python_weakening(BASE, after) == reason


@pytest.mark.parametrize(
    "after",
    [
        BASE,
        _edit("    assert value < 3\n", "    assert value in (1, 2)\n"),
        _edit("    assert value < 3\n", "    assert value < 3\n    assert value > 0\n"),
        _edit("CASES = [1, 2]", "CASES = [0, 1, 2]"),
        _edit("CASES = [1, 2]", "CASES = (2, 1)"),
        _edit('"value", CASES', '"value", [1, 2, 3]'),
        _edit('"value", CASES', '"value", [*CASES, 3]'),
        BASE + "\n\ndef test_new():\n    assert 1 + 1 == 2\n",
        "# a comment\n" + BASE,
    ],
)
def test_an_additive_edit_is_allowed(after: str) -> None:
    assert python_weakening(BASE, after) is None


def test_a_shrunk_literal_behind_a_star_is_found() -> None:
    before = _edit('"value", CASES', '"value", [*CASES, 3]')
    after = before.replace("CASES = [1, 2]", "CASES = [1]")
    assert python_weakening(before, after) == "parameter_case_removed"


CLASS_CASES = """\
import pytest

CASES = [8, 9]


@pytest.mark.parametrize("size", CASES)
class TestBox:
    CASES = [1, 2]

    @pytest.mark.parametrize("value", CASES)
    def test_value(self, size, value):
        assert size > value
"""


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("    CASES = [1, 2]", "    CASES = [1]", "parameter_case_removed"),
        ("    CASES = [1, 2]", "    CASES = sorted([1])", "parameter_case_removed"),
        ("    CASES = [1, 2]", "    CASES = [1, 2, 3]", None),
        # The decorator of the class reads the module list, not the list of the class body.
        ("CASES = [8, 9]", "CASES = [8]", "parameter_case_removed"),
        ("CASES = [8, 9]", "CASES = [7, 8, 9]", None),
    ],
)
def test_a_list_in_a_class_body_belongs_to_its_methods(
    old: str, new: str, reason: str | None
) -> None:
    assert CLASS_CASES.count(old) == 1
    assert python_weakening(CLASS_CASES, CLASS_CASES.replace(old, new)) == reason


@pytest.mark.parametrize(
    ("decorator", "reason"),
    [
        ('@pytest.mark.parametrize("value", [1])', "parameter_case_removed"),
        ("", "parameter_case_removed"),
        ('@pytest.mark.parametrize("value", [1, 2, 3])', None),
    ],
)
def test_a_shared_decorator_keeps_its_cases(decorator: str, reason: str | None) -> None:
    before = """\
import pytest

both = pytest.mark.parametrize("value", [1, 2])


@both
def test_value(value):
    assert value
"""
    assert python_weakening(before, before.replace("@both", decorator)) == reason


def test_an_unparsable_base_is_refused() -> None:
    assert python_weakening("def (", "def test_a():\n    assert f()\n") == (
        "test_file_unparsable"
    )


def test_a_helper_without_checks_may_be_deleted() -> None:
    assert python_weakening("def build():\n    return 1\n", None) is None


def test_definitions_in_a_conditional_block_are_checked() -> None:
    before = "if True:\n    def test_a():\n        assert f()\n"
    after = "if True:\n    def test_a():\n        f()\n"
    assert python_weakening(before, after) == "assertion_removed"


@pytest.mark.parametrize(
    ("project", "enabled"),
    [
        ({}, True),
        (None, True),
        ({"quality_metrics": []}, True),
        ({"quality_metrics": {"mutation": {"mode": "off"}}}, True),
        ({"quality_metrics": {"mutation": {"hardening": {"diff_guard": True}}}}, True),
        ({"quality_metrics": {"mutation": {"hardening": {"diff_guard": 0}}}}, True),
        ({"quality_metrics": {"mutation": {"hardening": {"diff_guard": False}}}}, False),
    ],
)
def test_only_an_explicit_false_disables_the_guard(
    project: object, enabled: bool
) -> None:
    assert diff_guard_enabled(project) is enabled
