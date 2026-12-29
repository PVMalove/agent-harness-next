"""The structural diff-guard of Python tests (issue #1638)."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.health.isolated_runner_test_diff import (
    csharp_weakening,
    diff_guard_enabled,
    proposal_weakens,
    python_weakening,
    test_weakening as dispatch_test_weakening,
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


CS_BASE = """\
using System;
using System.Collections.Generic;
using Xunit;

#nullable enable

namespace Demo.Tests;

public class CalculatorTests
{
    public static IEnumerable<object[]> AddCases => new[]
    {
        new object[] { 1, 2, 3 },
        new object[] { 2, 3, 5 },
    };

    private static void AssertPositive(int value)
    {
        Assert.True(value > 0);
    }

    [Fact]
    public void AddsNumbers()
    {
        var result = 1 + 2;
        Assert.Equal(3, result);
        AssertPositive(result);
    }

    [Theory]
    [InlineData(1, 2)]
    [InlineData(2, 3)]
    public void TheoryInline(int a, int expected)
    {
        Assert.Equal(expected, a + 1);
    }

    [Theory]
    [MemberData(nameof(AddCases))]
    public void TheoryMember(int a, int b, int sum)
    {
        Assert.Equal(sum, a + b);
    }

    [Fact]
    public void FluentAndMocks()
    {
        var text = "hello";
        text.Should().NotBeNull().And.Be("hello");
        text.ShouldBe("hello");
        mock.Verify(x => x.Run(), Times.Once);
    }

    [Fact]
    public void Overload(int x)
    {
        Assert.True(x >= 0);
    }

    [Fact]
    public void Overload(string s)
    {
        Assert.NotNull(s);
    }
}
"""


def _cs_edit(old: str, new: str) -> str:
    assert CS_BASE.count(old) == 1, old
    return CS_BASE.replace(old, new)


@pytest.mark.parametrize(
    ("after", "reason"),
    [
        (None, "test_function_removed"),
        ("", "test_function_removed"),
        (_cs_edit("[Fact]\n    public void AddsNumbers()", "public void AddsNumbers()"), "test_function_removed"),
        (_cs_edit("public void AddsNumbers()", "public void AddsOther()"), "test_function_removed"),
        (_cs_edit("public void Overload(string s)", "public void Other(string s)"), "test_function_removed"),
        (_cs_edit("        Assert.Equal(3, result);\n", ""), "assertion_removed"),
        (_cs_edit("        Assert.Equal(3, result);\n", "        Assert.True(true);\n"), "assertion_removed"),
        (_cs_edit("        Assert.Equal(3, result);\n", "        Assert.Pass(\"ok\");\n"), "assertion_removed"),
        (_cs_edit("        Assert.True(value > 0);\n", ""), "assertion_removed"),
        (_cs_edit("        AssertPositive(result);\n", ""), "assertion_removed"),
        (_cs_edit(".And.Be(\"hello\")", ""), "assertion_removed"),
        (_cs_edit("        text.ShouldBe(\"hello\");\n", ""), "assertion_removed"),
        (_cs_edit("        mock.Verify(x => x.Run(), Times.Once);\n", ""), "assertion_removed"),
        (_cs_edit("    [InlineData(2, 3)]\n", ""), "parameter_case_removed"),
        (_cs_edit("[InlineData(1, 2)]", "[InlineData(1, 9)]"), "parameter_case_removed"),
        (_cs_edit("        new object[] { 2, 3, 5 },\n", ""), "parameter_case_removed"),
        (CS_BASE + "\0", "test_file_unparsable"),
        (_cs_edit("Assert.Equal(3, result);", "Assert.Equal(3, result)"), "test_file_unparsable"),
        (_cs_edit("    [Fact]\n    public void AddsNumbers()", "    [Fact]\n"), "test_file_unparsable"),
        (_cs_edit("    [Fact]\n    public void AddsNumbers()", "    []\n    public void AddsNumbers()"), "test_file_unparsable"),
        (_cs_edit("[InlineData(1, 2)]", "[InlineData(1, )]"), "test_file_unparsable"),
        (_cs_edit("public class CalculatorTests", "public class"), "test_file_unparsable"),
        (CS_BASE + '/* unterminated comment', "test_file_unparsable"),
        (CS_BASE + 'class X { void M() { var s = "open; } }', "test_file_unparsable"),
        (CS_BASE + 'class X { void M() { var s = @"open; } }', "test_file_unparsable"),
        (CS_BASE + 'class X { void M() { var s = """open; } }', "test_file_unparsable"),
    ],
)
def test_csharp_weakening_detects_removals_and_parse_errors(
    after: str | None, reason: str
) -> None:
    assert csharp_weakening(CS_BASE, after) == reason


@pytest.mark.parametrize(
    "after",
    [
        CS_BASE,
        CS_BASE.replace("\n", "\r\n"),
        "// header comment\n" + CS_BASE,
        _cs_edit(
            "        Assert.Equal(3, result);\n",
            "        Assert.Equal(3, result);\n        Assert.NotEqual(0, result);\n",
        ),
        _cs_edit(
            "    [InlineData(2, 3)]\n",
            "    [InlineData(2, 3)]\n    [InlineData(3, 4)]\n",
        ),
        _cs_edit(
            "        new object[] { 2, 3, 5 },\n",
            "        new object[] { 2, 3, 5 },\n        new object[] { 3, 4, 7 },\n",
        ),
        _cs_edit(
            "        var result = 1 + 2;\n",
            '        var result = 1 + 2;\n        int[] empty = [];\n        var raw = """\nhello\n""";\n        var interp = $"val={result}";\n        var verb = @"c:\\tmp\\a";\n',
        ),
        CS_BASE.replace("}\n", "    [Fact]\n    public void Extra() { Assert.Equal(2, 1 + 1); }\n}\n", 1),
    ],
)
def test_csharp_additive_edits_are_allowed(after: str) -> None:
    assert csharp_weakening(CS_BASE, after) is None


def test_csharp_nunit_mstest_and_member_data_variants() -> None:
    nunit = """\
using NUnit.Framework;
[TestFixture]
public class NUnitSuite
{
    public static IEnumerable<TestCaseData> Cases()
    {
        yield return new TestCaseData(1);
        yield return new TestCaseData(2);
    }

    [TestCase(1, 2)]
    [TestCase(2, 3)]
    public void WithCases(int a, int b)
    {
        ClassicAssert.AreEqual(b, a + 1);
    }

    [Test]
    public void WithValues([Values(1, 2)] int x, [Range(0, 5)] int y)
    {
        StringAssert.Contains("a", "ab");
        mock.Received().Execute();
    }

    [TestCaseSource(nameof(Cases))]
    public void WithSource(int x)
    {
        Assert.That(x, Is.GreaterThan(0));
    }
}
"""
    assert csharp_weakening(nunit, nunit.replace("        yield return new TestCaseData(2);\n", "")) == (
        "parameter_case_removed"
    )
    assert csharp_weakening(nunit, nunit.replace("[Values(1, 2)]", "[Values(1)]")) == (
        "parameter_case_removed"
    )
    assert csharp_weakening(nunit, nunit.replace("[TestCase(2, 3)]\n", "")) == (
        "parameter_case_removed"
    )
    assert csharp_weakening(nunit, nunit.replace("mock.Received().Execute();", "")) == (
        "assertion_removed"
    )
    assert csharp_weakening(nunit, nunit.replace("StringAssert.Contains(\"a\", \"ab\");", "")) == (
        "assertion_removed"
    )
    assert csharp_weakening(nunit, nunit.replace("ClassicAssert.AreEqual(b, a + 1);", "ClassicAssert.IsTrue(true);")) == (
        "assertion_removed"
    )

    mstest = """\
using Microsoft.VisualStudio.TestTools.UnitTesting;
[TestClass]
public class MsSuite
{
    [DataTestMethod]
    [DataRow(1)]
    [DataRow(2)]
    [ExpectedException(typeof(InvalidOperationException))]
    public void Throws(int x)
    {
        throw new InvalidOperationException();
    }
}
"""
    assert csharp_weakening(mstest, mstest.replace("    [DataRow(2)]\n", "")) == (
        "parameter_case_removed"
    )
    assert csharp_weakening(
        mstest, mstest.replace("    [ExpectedException(typeof(InvalidOperationException))]\n", "")
    ) == "assertion_removed"


def test_test_weakening_and_proposal_weakens_dispatch_csharp(tmp_path: Path) -> None:
    import json

    assert dispatch_test_weakening("tests/CalcTests.cs", CS_BASE, "") == "test_function_removed"
    assert dispatch_test_weakening("tests/test_calc.py", "def test_a():\n    assert f()\n", "") == (
        "test_function_removed"
    )
    assert dispatch_test_weakening("tests/CalcTests.ts", "test()", "") is None
    (tmp_path / ".harness").mkdir()
    (tmp_path / ".harness/project.json").write_text(json.dumps({}), encoding="utf-8")
    assert proposal_weakens(tmp_path, "tests/CalcTests.cs", CS_BASE, "") is True
    assert proposal_weakens(tmp_path, "tests/CalcTests.cs", CS_BASE, CS_BASE) is False
    assert proposal_weakens(tmp_path, "tests/CalcTests.ts", "a", "") is False
