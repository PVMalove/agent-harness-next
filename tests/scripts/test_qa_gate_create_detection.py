"""require-qa-gate decides on the parsed command whether it creates a PR/MR (#1321)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

HOOKS = Path(__file__).resolve().parents[2] / "harness" / "project" / "hooks"


@pytest.fixture(scope="module")
def pr_commands() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "pr_commands_1321", HOOKS / "pr_commands.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


API = "GITLAB_HOST=gitlab.example glab api projects/7/merge_requests"

CREATES = [
    "gh pr create --base main --title t --body-file b.md",
    "gh pr new",
    "glab mr create -s feature/x",
    "cd repo && gh pr create --fill",
    "bash -c 'gh pr create --fill'",
    "echo $(gh pr create --fill)",
    f"{API} -X POST -f source_branch=x -f target_branch=main -f title=t",
    f"{API} --method POST -F description=@b.md",
    f"{API} -f source_branch=x",
    # A shell reading its commands from stdin cannot be told apart: fail closed.
    "bash <<'EOF'\ngh pr create --fill\nEOF",
    # Data printed into a shell's stdin runs there.
    "{ cat <<'EOF'\ngh pr create --head feature/x --fill\nEOF\n} | bash",
    "echo 'gh pr create --fill' | sh",
    # A backslash in a comment continues nothing: the next line runs.
    "true # note \\\ngh pr create --head feature/x --fill",
    # A quoted heredoc body ends at its delimiter even after a `\` line: the next line runs.
    "cat <<'EOF'\nx\\\nEOF\ngh pr create --head feature/x --fill\nEOF",
    # Outside the strict subset (`$`, a group): decided as before the parse.
    'echo "$X" && gh pr create --fill',
    # An unclosed quote leaves the text unparsed: fail closed.
    "echo 'unclosed && gh pr create --fill",
]

DATA = [
    'grep -n "gh pr create" file.md',
    'rg "glab mr create" skills',
    "git diff | grep '^+' | grep -i 'gh pr\\|label'",
    "python3 - <<'EOF'\ntext = 'run gh pr create --base main'\nprint(text)\nEOF",
    "cat > notes.md <<'EOF'\nglab mr create -s x\nEOF",
    "python3 -c \"print('gh pr create')\"",
    "echo gh pr create",
    "git commit -m 'docs: gh pr create needs a qa-gate pass'",
    f"{API} -X GET",
    f"{API} --method get",
    "gh pr view 12",
]


@pytest.mark.parametrize("command", CREATES)
def test_a_command_that_creates_a_pr_is_gated(
    pr_commands: ModuleType, command: str
) -> None:
    assert pr_commands.creates_pr(command) is True


@pytest.mark.parametrize("command", DATA)
def test_create_text_as_data_is_not_gated(
    pr_commands: ModuleType, command: str
) -> None:
    assert pr_commands.creates_pr(command) is False


def _require(project: Path, command: str) -> subprocess.CompletedProcess[str]:
    payload = json.dumps({"tool_input": {"command": command}, "cwd": str(project)})
    return subprocess.run(
        [sys.executable, str(HOOKS / "qa-gate-state.py"), "require"],
        input=payload,
        capture_output=True,
        text=True,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
        cwd=project,
        check=False,
    )


def test_the_hook_passes_data_and_blocks_a_create_without_a_qa_pass(
    tmp_path: Path,
) -> None:
    git = [
        "git",
        "-C",
        str(tmp_path),
        "-c",
        "user.email=t@example.invalid",
        "-c",
        "user.name=t",
    ]
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "base"], check=True)

    passed = _require(tmp_path, 'grep -n "gh pr create" release.md')
    blocked = _require(tmp_path, "gh pr create --fill")

    assert passed.returncode == 0, passed.stderr
    assert blocked.returncode == 2
    assert "[qa-gate-missing]" in blocked.stderr
