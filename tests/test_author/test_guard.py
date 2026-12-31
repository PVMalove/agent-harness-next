"""Behavior tests for the test-author scoped guard."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "harness" / "project" / "hooks" / "test-author-guard.py"
AGENT = ROOT / "harness" / "project" / "agents" / "test-author.md"
TEST_DIFF = ROOT / "harness" / "health" / "isolated_runner_test_diff.py"
TEST_CSHARP = ROOT / "harness" / "health" / "isolated_runner_csharp.py"


def _project(tmp_path: Path) -> Path:
    """Create the smallest configured project used by guard tests."""
    project = tmp_path / "project"
    (project / ".harness" / "health").mkdir(parents=True)
    for source in (TEST_DIFF, TEST_CSHARP):
        if source.exists():
            (project / ".harness" / "health" / source.name).write_bytes(
                source.read_bytes()
            )
    (project / ".claude" / "agents").mkdir(parents=True)
    (project / ".claude" / "hooks").mkdir()
    (project / "tests" / "unit").mkdir(parents=True)
    (project / "src").mkdir()
    (project / ".claude" / "hooks" / "run-test.sh").write_text(
        "#!/bin/sh\n", encoding="utf-8"
    )
    (project / ".claude" / "hooks" / "run-test.sh").chmod(0o755)
    (project / ".claude" / "agents" / "test-author.md").write_bytes(AGENT.read_bytes())
    (project / ".harness" / "project.json").write_text(
        json.dumps(
            {
                "language": "en",
                "base_branch": "main",
                "branch_pattern": "^feature/.+",
                "qa_gate_commands": [],
                "test_paths": ["tests/**"],
                "test_runner": {"command": ["python3", "-m", "pytest", "{test_id}"]},
            }
        ),
        encoding="utf-8",
    )
    return project


def _payload(
    tool: str, tool_input: dict[str, object], *, agent_type: str = "test-author"
) -> dict[str, object]:
    """Build the Claude Code PreToolUse payload for the target subagent."""
    return {
        "agent_type": agent_type,
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
    }


def _run_guard(
    project: Path,
    payload: dict[str, object],
    *,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Call the seed hook exactly as Claude Code does, without shell interpretation."""
    environment = dict(os.environ, CLAUDE_PROJECT_DIR=str(project))
    if extra_env:
        environment.update(extra_env)
    return subprocess.run(
        [sys.executable, str(GUARD)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment,
        check=False,
    )


def _deny(result: subprocess.CompletedProcess[str]) -> dict[str, object]:
    """Parse a deny answer and enforce the soft-deny process contract."""
    assert result.returncode == 0
    assert result.stderr == ""
    data = cast(dict[str, object], json.loads(result.stdout))
    output = cast(dict[str, object], data["hookSpecificOutput"])
    assert output["hookEventName"] == "PreToolUse"
    assert output["permissionDecision"] == "deny"
    assert isinstance(output["permissionDecisionReason"], str)
    return data


def test_write_inside_test_path_is_allowed(tmp_path: Path) -> None:
    project = _project(tmp_path)

    result = _run_guard(
        project,
        _payload("Write", {"file_path": "tests/unit/test_price.py"}),
    )

    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""


@pytest.mark.parametrize(
    "file_path",
    ["src/price.py", "tests/../src/price.py", str(Path("src") / "price.py")],
)
def test_write_outside_test_paths_is_softly_denied(
    tmp_path: Path, file_path: str
) -> None:
    project = _project(tmp_path)

    result = _run_guard(
        project,
        _payload("Write", {"file_path": file_path}),
    )

    answer = _deny(result)
    assert "src/price.py" not in json.dumps(answer)


def test_author_bound_to_a_worktree_cannot_write_tests_of_another_checkout(
    tmp_path: Path,
) -> None:
    main = _project(tmp_path / "main")
    worker = _project(tmp_path / "worker")

    allowed = _run_guard(
        worker,
        _payload("Write", {"file_path": str(worker / "tests/unit/test_price.py")}),
    )
    assert (allowed.returncode, allowed.stdout) == (0, "")
    # The same test_paths glob in the main checkout is outside the author's checkout.
    _deny(
        _run_guard(
            worker,
            _payload("Write", {"file_path": str(main / "tests/unit/test_price.py")}),
        )
    )


def test_symlink_resolving_outside_test_paths_is_denied(tmp_path: Path) -> None:
    project = _project(tmp_path)
    (project / "tests" / "unit" / "link").symlink_to(
        project / "src", target_is_directory=True
    )

    result = _run_guard(
        project,
        _payload("Edit", {"file_path": "tests/unit/link/price.py"}),
    )

    _deny(result)


def test_only_one_test_runner_command_is_allowed(tmp_path: Path) -> None:
    project = _project(tmp_path)

    allowed = _run_guard(
        project,
        _payload(
            "Bash",
            {"command": ".claude/hooks/run-test.sh tests.test_price.Price.test_total"},
        ),
    )
    assert allowed.returncode == 0
    assert allowed.stdout == ""

    for command in (
        ".claude/hooks/run-test.sh --probe",
        ".claude/hooks/run-test.sh tests.test_price.Price.test_total; touch pwned",
        ".claude/hooks/run-test.sh tests.test_price.Price.test_total extra",
        "pytest tests.test_price.Price.test_total",
    ):
        _deny(_run_guard(project, _payload("Bash", {"command": command})))


def test_bash_wrapper_requires_a_trusted_interpreter(tmp_path: Path) -> None:
    project = _project(tmp_path)
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_bash = fake_bin / "bash"
    fake_bash.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_bash.chmod(0o755)

    result = _run_guard(
        project,
        _payload(
            "Bash",
            {
                "command": "bash .claude/hooks/run-test.sh tests.test_price.Price.test_total"
            },
        ),
        extra_env={"PATH": str(fake_bin)},
    )

    _deny(result)
    absolute = _run_guard(
        project,
        _payload(
            "Bash",
            {
                "command": (
                    f"{fake_bash} .claude/hooks/run-test.sh "
                    "tests.test_price.Price.test_total"
                )
            },
        ),
    )
    _deny(absolute)


def test_guard_does_not_change_other_agent_route(tmp_path: Path) -> None:
    project = _project(tmp_path)

    result = _run_guard(
        project,
        _payload(
            "Write",
            {"file_path": "src/price.py"},
            agent_type="developer",
        ),
    )

    assert result.returncode == 0
    assert result.stdout == ""


def test_malformed_payload_is_denied_without_echoing_input(tmp_path: Path) -> None:
    project = _project(tmp_path)
    secret = "secret-canary-value"
    environment = dict(os.environ, CLAUDE_PROJECT_DIR=str(project))

    result = subprocess.run(
        [sys.executable, str(GUARD)],
        input=json.dumps({"secret": secret}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment,
        check=False,
    )

    answer = _deny(result)
    assert secret not in json.dumps(answer)


def test_denial_leaves_the_project_and_the_sandbox_untouched(tmp_path: Path) -> None:
    project = _project(tmp_path)
    before = sorted(path.relative_to(project).as_posix() for path in project.rglob("*"))

    result = _run_guard(project, _payload("Write", {"file_path": "src/canary.txt"}))

    _deny(result)
    after = sorted(path.relative_to(project).as_posix() for path in project.rglob("*"))
    assert after == before


def test_missing_agent_fails_closed(tmp_path: Path) -> None:
    project = _project(tmp_path)
    (project / ".claude" / "agents" / "test-author.md").unlink()

    result = _run_guard(
        project,
        _payload("Write", {"file_path": "tests/unit/test_price.py"}),
    )

    answer = _deny(result)
    output = cast(dict[str, object], answer["hookSpecificOutput"])
    assert output["permissionDecisionReason"] == ("test-author: agent_missing")


@pytest.mark.parametrize("artifact", ["artifacts/**", "tests/**", "src/**"])
def test_artifact_settings_do_not_expand_author_write_access(
    tmp_path: Path, artifact: str
) -> None:
    project = _project(tmp_path)
    (project / "artifacts").mkdir()
    config = project / ".harness/project.json"
    data = json.loads(config.read_text())
    data["test_runner"]["build"] = {
        "command": ["compiler"],
        "artifact_paths": [artifact],
    }
    config.write_text(json.dumps(data))
    denied = _run_guard(project, _payload("Write", {"file_path": "artifacts/out"}))
    _deny(denied)
    if artifact == "artifacts/**":
        assert (
            _run_guard(
                project, _payload("Write", {"file_path": "tests/test_ok.py"})
            ).stdout
            == ""
        )


# --- the structural diff-guard and --mutant-ref (issue #1638) --------------------------------

TEST_FILE = "tests/unit/test_price.py"
BASE = """\
import pytest


@pytest.mark.parametrize("value", [1, 2])
def test_total(value):
    assert value > 0
    assert value < 3


def test_other():
    assert len("ab") == 2
"""
WEAKENED = [
    ("\n\ndef test_other():\n    assert len(\"ab\") == 2\n", "\n", "test_function_removed"),
    ("    assert value < 3\n", "", "assertion_removed"),
    ("[1, 2]", "[1]", "parameter_case_removed"),
    ("def test_other():", "def test_other(:", "test_file_unparsable"),
]
STRENGTHENED = [
    ("[1, 2]", "[1, 2, 0]"),
    ("value < 3", "value in (1, 2)"),
    ("    assert value < 3\n", "    assert value < 3\n    assert value\n"),
]


def _with_test(tmp_path: Path, text: str = BASE) -> Path:
    project = _project(tmp_path)
    (project / TEST_FILE).write_text(text, encoding="utf-8", newline="")
    return project


def _reason(result: subprocess.CompletedProcess[str]) -> str | None:
    """The refusal reason without its prefix; None when the call is allowed."""
    if not result.stdout:
        assert (result.returncode, result.stderr) == (0, "")
        return None
    output = cast(dict[str, object], _deny(result)["hookSpecificOutput"])
    return str(output["permissionDecisionReason"]).removeprefix("test-author: ")


def _patch_payload(project: Path, body: str) -> dict[str, object]:
    payload = _payload(
        "apply_patch", {"command": f"*** Begin Patch\n{body}*** End Patch\n"}
    )
    return {**payload, "cwd": str(project)}


def _update(old: str, new: str) -> str:
    """An Update hunk that replaces whole lines of BASE."""
    after = BASE.replace(old, new)
    lines = [f"-{line}\n" for line in BASE.splitlines()]
    lines += [f"+{line}\n" for line in after.splitlines()]
    return f"*** Update File: {TEST_FILE}\n@@\n" + "".join(lines)


@pytest.mark.parametrize("tool", ["Write", "Edit", "apply_patch"])
@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [*WEAKENED, *((old, new, None) for old, new in STRENGTHENED)],
)
def test_only_an_additive_test_edit_is_allowed(
    tmp_path: Path, tool: str, old: str, new: str, reason: str | None
) -> None:
    project = _with_test(tmp_path)
    if tool == "Write":
        payload = _payload(
            tool, {"file_path": TEST_FILE, "content": BASE.replace(old, new)}
        )
    elif tool == "Edit":
        payload = _payload(
            tool, {"file_path": TEST_FILE, "old_string": old, "new_string": new}
        )
    else:
        payload = _patch_payload(project, _update(old, new))
    assert _reason(_run_guard(project, payload)) == reason


@pytest.mark.parametrize(
    "body",
    [
        f"*** Delete File: {TEST_FILE}\n",
        f"*** Update File: {TEST_FILE}\n*** Move to: tests/unit/notes.txt\n@@\n-import pytest\n+import pytest as p\n",
        f"*** Add File: {TEST_FILE}\n+x = 1\n",
        f"*** Update File: tests/unit/notes.txt\n*** Move to: {TEST_FILE}\n@@\n-a\n+b\n",
    ],
)
def test_a_patch_cannot_drop_a_test_file(tmp_path: Path, body: str) -> None:
    project = _with_test(tmp_path)
    (project / "tests" / "unit" / "notes.txt").write_text("a\n", encoding="utf-8")
    result = _run_guard(project, _patch_payload(project, body))
    assert _reason(result) == "test_function_removed"


@pytest.mark.parametrize(
    ("body", "cwd", "reason"),
    [
        ("*** Add File: tests/test_a.py\n+x\n", "", None),
        ("*** Add File: test_b.py\n+x\n", "tests", None),
        ("*** Add File: src/a.py\n+x\n", "", "write_outside_test_paths"),
        (
            "*** Add File: tests/test_a.py\n+x\n*** Delete File: src/a.py\n",
            "",
            "write_outside_test_paths",
        ),
        (
            "*** Update File: tests/test_a.py\n*** Move to: src/a.py\n@@\n-x\n+y\n",
            "",
            "write_outside_test_paths",
        ),
        (
            "*** Add File: .claude/hooks/run-test.sh\n+x\n",
            "",
            "write_outside_test_paths",
        ),
        ("*** Update File: tests/test_a.py\n", "", "patch_unparseable"),
    ],
)
def test_every_path_of_a_patch_is_checked_like_a_write(
    tmp_path: Path, body: str, cwd: str, reason: str | None
) -> None:
    project = _project(tmp_path)
    payload = {**_patch_payload(project, body), "cwd": str(project / cwd)}
    found = _reason(_run_guard(project, payload))
    assert (found and found.partition(":")[0]) == reason


def test_a_patch_is_checked_against_its_own_earlier_operations(tmp_path: Path) -> None:
    project = _with_test(tmp_path)
    body = "*** Add File: tests/unit/test_new.py\n+def test_a():\n+    assert f()\n"
    weaken = "*** Update File: tests/unit/test_new.py\n@@\n-    assert f()\n+    f()\n"
    assert _reason(_run_guard(project, _patch_payload(project, body))) is None
    both = _run_guard(project, _patch_payload(project, body + weaken))
    assert _reason(both) == "assertion_removed"


@pytest.mark.parametrize(
    "tool_input",
    [
        {"old_string": "missing", "new_string": "x"},
        # Two matches: the tool itself refuses such an edit without replace_all.
        {"old_string": "assert value", "new_string": "assert 1 + value"},
        {"old_string": "", "new_string": "x"},
        {"old_string": 1, "new_string": "x"},
        {},
    ],
)
def test_an_edit_without_a_computable_result_is_refused(
    tmp_path: Path, tool_input: dict[str, object]
) -> None:
    project = _with_test(tmp_path)
    payload = _payload("Edit", {"file_path": TEST_FILE, **tool_input})
    assert _reason(_run_guard(project, payload)) == "edit_unresolvable"
    write = _payload("Write", {"file_path": TEST_FILE})
    assert _reason(_run_guard(project, write)) == "edit_unresolvable"


def test_replace_all_is_applied_to_every_match(tmp_path: Path) -> None:
    project = _with_test(tmp_path)
    for new, reason in (("assert 1 + value", None), ("print(value)#", "assertion_removed")):
        payload = _payload(
            "Edit",
            {
                "file_path": TEST_FILE,
                "old_string": "assert value",
                "new_string": new,
                "replace_all": True,
            },
        )
        assert _reason(_run_guard(project, payload)) == reason


def test_a_crlf_test_file_is_edited_like_an_lf_file(tmp_path: Path) -> None:
    project = _with_test(tmp_path, BASE.replace("\n", "\r\n"))
    for new, reason in (("", "assertion_removed"), ("    assert value != 3\n", None)):
        payload = _payload(
            "Edit",
            {
                "file_path": TEST_FILE,
                "old_string": "    assert value < 3\n",
                "new_string": new,
            },
        )
        assert _reason(_run_guard(project, payload)) == reason


def test_a_deletion_that_joins_the_next_line_is_checked(tmp_path: Path) -> None:
    # An empty new_string also removes the newline after old_string.
    text = "def test_a():\n    f()  # OLD\n    assert f()\n"
    project = _with_test(tmp_path, text)
    payload = _payload(
        "Edit", {"file_path": TEST_FILE, "old_string": "OLD", "new_string": ""}
    )
    assert _reason(_run_guard(project, payload)) == "assertion_removed"


def test_other_languages_and_other_agents_are_not_compared(tmp_path: Path) -> None:
    project = _with_test(tmp_path)
    (project / "tests" / "unit" / "PriceTests.ts").write_text("export class A {}\n")
    other = _payload(
        "Write", {"file_path": "tests/unit/PriceTests.ts", "content": ""}
    )
    assert _reason(_run_guard(project, other)) is None
    developer = _payload(
        "Write", {"file_path": TEST_FILE, "content": ""}, agent_type="developer"
    )
    assert _reason(_run_guard(project, developer)) is None


CS_TEST_FILE = "tests/unit/CalcTests.cs"
CS_BASE = """\
using Xunit;

namespace Calc.Tests;

public class CalcTests
{
    [Fact]
    public void Adds()
    {
        Assert.Equal(3, 1 + 2);
        Assert.True(1 < 2);
    }

    [Theory]
    [InlineData(1, 2)]
    [InlineData(2, 3)]
    public void AddsTheory(int a, int expected)
    {
        Assert.Equal(expected, a + 1);
    }
}
"""


def _with_cs_test(tmp_path: Path, text: str = CS_BASE) -> Path:
    project = _project(tmp_path)
    (project / CS_TEST_FILE).write_text(text, encoding="utf-8", newline="\n")
    return project


@pytest.mark.parametrize(
    ("tool", "tool_input", "reason"),
    [
        ("Write", {"file_path": CS_TEST_FILE, "content": ""}, "test_function_removed"),
        (
            "Edit",
            {
                "file_path": CS_TEST_FILE,
                "old_string": "        Assert.True(1 < 2);\n",
                "new_string": "",
            },
            "assertion_removed",
        ),
        (
            "Edit",
            {
                "file_path": CS_TEST_FILE,
                "old_string": "    [InlineData(2, 3)]\n",
                "new_string": "",
            },
            "parameter_case_removed",
        ),
        (
            "Edit",
            {
                "file_path": CS_TEST_FILE,
                "old_string": "        Assert.True(1 < 2);\n",
                "new_string": "        Assert.True(1 < 2)\n",
            },
            "test_file_unparsable",
        ),
        (
            "Edit",
            {
                "file_path": CS_TEST_FILE,
                "old_string": "        Assert.True(1 < 2);\n",
                "new_string": "        Assert.True(1 < 2);\n        Assert.NotEqual(0, 1);\n",
            },
            None,
        ),
    ],
)
def test_cs_write_and_edit_are_diff_guarded(
    tmp_path: Path, tool: str, tool_input: dict[str, object], reason: str | None
) -> None:
    project = _with_cs_test(tmp_path)
    assert _reason(_run_guard(project, _payload(tool, tool_input))) == reason


def test_cs_patch_delete_move_and_crlf_are_diff_guarded(tmp_path: Path) -> None:
    project = _with_cs_test(tmp_path, CS_BASE.replace("\n", "\r\n"))
    update = (
        f"*** Update File: {CS_TEST_FILE}\n@@\n"
        "-    [InlineData(2, 3)]\n"
    )
    assert _reason(_run_guard(project, _patch_payload(project, update))) == (
        "parameter_case_removed"
    )
    delete = f"*** Delete File: {CS_TEST_FILE}\n"
    assert _reason(_run_guard(project, _patch_payload(project, delete))) == (
        "test_function_removed"
    )
    move = (
        f"*** Update File: {CS_TEST_FILE}\n"
        "*** Move to: tests/unit/MovedCalcTests.cs\n"
        "@@\n-        Assert.Equal(3, 1 + 2);\n"
    )
    assert _reason(_run_guard(project, _patch_payload(project, move))) == (
        "test_function_removed"
    )


def test_cs_diff_guard_can_be_disabled_in_project_json(tmp_path: Path) -> None:
    project = _with_cs_test(tmp_path)
    config = project / ".harness" / "project.json"
    data = json.loads(config.read_text(encoding="utf-8"))
    data["quality_metrics"] = {
        "mutation": {"mode": "off", "hardening": {"diff_guard": False}}
    }
    config.write_text(json.dumps(data), encoding="utf-8")
    payload = _payload("Write", {"file_path": CS_TEST_FILE, "content": ""})
    assert _reason(_run_guard(project, payload)) is None


def test_cs_unparsable_existing_file_fails_closed(tmp_path: Path) -> None:
    project = _with_cs_test(tmp_path, "public class CalcTests { [Fact] }")
    payload = _payload("Write", {"file_path": CS_TEST_FILE, "content": CS_BASE})
    assert _reason(_run_guard(project, payload)) == "test_file_unparsable"


def test_the_project_setting_turns_the_diff_guard_off(tmp_path: Path) -> None:
    project = _with_test(tmp_path)
    payload = _payload("Write", {"file_path": TEST_FILE, "content": "x = 1\n"})
    config = project / ".harness" / "project.json"
    data = json.loads(config.read_text(encoding="utf-8"))
    for enabled, reason in ((True, "test_function_removed"), (False, None)):
        data["quality_metrics"] = {
            "mutation": {"mode": "off", "hardening": {"diff_guard": enabled}}
        }
        config.write_text(json.dumps(data), encoding="utf-8")
        assert _reason(_run_guard(project, payload)) == reason


@pytest.mark.parametrize("content", [None, "raise RuntimeError\n"])
def test_a_missing_diff_module_fails_closed(
    tmp_path: Path, content: str | None
) -> None:
    project = _with_test(tmp_path)
    module = project / ".harness" / "health" / TEST_DIFF.name
    module.unlink()
    if content is not None:
        module.write_text(content, encoding="utf-8")
    payload = _payload("Write", {"file_path": TEST_FILE, "content": BASE})
    assert _reason(_run_guard(project, payload)) == "diff_guard_unavailable"


REFERENCE = "src/price.py:" + "0" * 64


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        (f"tests.a --mutant-ref {REFERENCE}", None),
        (f"tests.a --mutant-ref src/Price.cs:{'0' * 64}", None),
        (f"--mutant-ref {REFERENCE} tests.a", "runner_only"),
        (f"tests.a --mutant-ref {REFERENCE} extra", "runner_only"),
        (f"tests.a --mutant-ref={REFERENCE}", "runner_only"),
        (f"tests.a --other {REFERENCE}", "runner_only"),
        ("tests.a --mutant-ref", "runner_only"),
        (f"-k --mutant-ref {REFERENCE}", "test_id_invalid"),
        ("tests.a --mutant-ref src/price.py", "mutant_ref_invalid"),
        (f"tests.a --mutant-ref src/../price.py:{'0' * 64}", "mutant_ref_invalid"),
        (f"tests.a --mutant-ref '{REFERENCE}'; id", "runner_only"),
    ],
)
def test_the_runner_call_may_name_one_mutant(
    tmp_path: Path, arguments: str, reason: str | None
) -> None:
    project = _project(tmp_path)
    for prefix in ("", "/bin/bash ") if Path("/bin/bash").exists() else ("",):
        command = f"{prefix}.claude/hooks/run-test.sh {arguments}"
        assert _reason(_run_guard(project, _payload("Bash", {"command": command}))) == (
            reason
        )


def test_the_guard_repeats_the_rules_of_the_runner() -> None:
    from harness.health.hook_catalog import runtimes
    from harness.health.isolated_runner import PROTECTED_TOP_LEVEL
    from harness.health.isolated_runner_mutant import FINDING_REF_PATTERN

    spec = importlib.util.spec_from_file_location("test_author_guard", GUARD)
    assert spec is not None and spec.loader is not None
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    assert guard.FINDING_REF_PATTERN.pattern == FINDING_REF_PATTERN.pattern
    settings = {path for ai in runtimes() for path in ai.settings_files if "/" in path}
    folders = {path.partition("/")[0] for path in settings}
    assert guard.PROTECTED_TOP_LEVEL == {".git", ".harness", *folders}
    assert PROTECTED_TOP_LEVEL == guard.PROTECTED_TOP_LEVEL
