"""block-dangerous-git finds the git subcommand after any global option (#1196)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HOOK = (
    Path(__file__).resolve().parents[2]
    / "harness"
    / "project"
    / "hooks"
    / "block-dangerous-git.sh"
)
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="the hook is a bash script")


def run_hook(command: str) -> subprocess.CompletedProcess[str]:
    assert BASH is not None
    return subprocess.run(
        [BASH, str(HOOK)],
        input=json.dumps({"tool_input": {"command": command}}),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


@pytest.mark.parametrize(
    "command",
    [
        # The Evidence table of #1196.
        "git branch -D foo",
        "git -C /tmp/x branch -D foo",
        "git --no-pager branch -D foo",
        "git -c a=b branch -D foo",
        "git -C /tmp/x reset --hard",
        "git -C /tmp/x clean -fd",
        "git -C /tmp/x checkout .",
        "git branch --delete --force foo",
        # The same patterns behind --git-dir, --work-tree and -p.
        "git --git-dir /tmp/x/.git branch -D foo",
        "git --git-dir=/tmp/x/.git reset --hard",
        "git --work-tree /tmp/x clean -f",
        "git --work-tree=/tmp/x restore .",
        "git -p checkout .",
        # Long and reordered synonyms.
        "git clean --force",
        "git clean -df",
        "git branch -d -f foo",
        "git reset HEAD~1 --hard",
        "git checkout -- .",
        "cd /tmp && git -C x branch -D foo",
        "bash -c 'git -C /tmp/x reset --hard'",
        # An unconditional overwrite of a remote branch, in every spelling.
        "git push --force",
        "git push -f origin feature/issue-1-x",
        "git push -uf origin feature/issue-1-x",
        "git push origin feature/issue-1-x --force",
        "git -C /tmp/x push --force origin HEAD",
        "git push origin +feature/issue-1-x",
        "git push origin +HEAD:feature/issue-1-x",
        "git push --force-with-lease --force origin feature/issue-1-x",
        "git add a && git commit -m x && git push -f",
        # Stash entries that no command brings back.
        "git stash drop",
        "git stash drop stash@{1}",
        "git -C /tmp/x stash clear",
        "git stash list && git stash clear",
        # A commit or push without the Git hooks of the project.
        "git commit --no-verify -m x",
        "git commit -m x --no-verify",
        "git commit --no-verif -m x",
        "git commit -n -m x",
        "git commit -anm x",
        "git add a && git -C /tmp/x commit -m x -n",
        "bash -c 'git commit -n -m x'",
        "git push --no-verify",
        "git push origin feature/issue-1-x --no-verify",
    ],
)
def test_blocks_a_destructive_command_behind_any_global_option(command: str) -> None:
    result = run_hook(command)
    assert result.returncode == 2, result.stderr
    assert "Заблокировано" in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        "git -C /tmp/x branch -d foo",
        "git -C /tmp/x status",
        "git --no-pager log --oneline -3",
        "git -C /tmp/x reset --soft HEAD~1",
        "git -C /tmp/x checkout -- file.py",
        "git -C /tmp/x clean -n",
        "git -C /tmp/x restore --staged .",
        "git -c core.pager=cat branch -f foo HEAD",
        'echo "git -C /tmp/x branch -D foo"',
        "python -c 'import os; os.system(\"git -C x reset --hard\")'",
        "rg -n 'git -C x clean -fd' docs",
        "git push",
        "git push -u origin feature/issue-1-x",
        "git push --force-with-lease origin feature/issue-1-x",
        "git push --force-with-lease=feature/issue-1-x:0123abc origin feature/issue-1-x",
        "git push --force-with-lease --force-if-includes origin feature/issue-1-x",
        "git push --follow-tags origin feature/issue-1-x",
        "git push origin feature/issue-1-x | tail -f",
        "git fetch origin +refs/heads/a:refs/remotes/origin/a",
        "git stash",
        "git stash push -m 'drop later' -- a.py",
        "git stash push -- clear",
        "git stash list",
        "git stash apply stash@{0}",
        "git stash pop",
        "git commit -m 'docs: why git push --force and git stash drop are blocked'",
        "cat > notes.md <<'EOF'\ngit push --force\ngit stash clear\nEOF",
        # `-n` of a push is a dry run; `n` in a value of another commit option is not `-n`.
        "git push -n origin feature/issue-1-x",
        "git push --dry-run",
        "git commit -m '-n --no-verify'",
        "git commit -m --no-verify",
        "git commit -mn",
        "git commit -uno -m x",
        "git commit -Fnotes.txt",
        "git commit -m x -- -n",
        "git commit --amend --no-edit",
        "git commit -F msg.txt | head -n 5",
        "git log -n 5",
        "git merge --no-ff feature/issue-1-x",
    ],
)
def test_passes_a_safe_form(command: str) -> None:
    result = run_hook(command)
    assert result.returncode == 0, result.stderr


def test_branch_delete_refusal_names_the_harness_command() -> None:
    result = run_hook("git -C /tmp/x branch -D feature/issue-1-x")
    assert result.returncode == 2
    assert "harness branch-delete <repo> <branch>" in result.stderr


@pytest.mark.parametrize(
    ("command", "way_out"),
    [
        ("git push --force origin feature/issue-1-x", "git push --force-with-lease"),
        ("git stash drop", "git stash apply"),
        ("git stash clear", "git stash apply"),
        ("git commit --no-verify -m x", "без --no-verify"),
        ("git push --no-verify", "без --no-verify"),
    ],
)
def test_a_refusal_names_the_way_out(command: str, way_out: str) -> None:
    result = run_hook(command)
    assert result.returncode == 2
    assert way_out in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        "git push --force origin x 'unclosed",
        "git push origin +x 'unclosed",
        "git stash drop 'unclosed",
        "git commit --no-verify -m 'unclosed",
        "git push --no-verify origin 'unclosed",
    ],
)
def test_an_unparsed_destructive_command_is_blocked(command: str) -> None:
    assert run_hook(command).returncode == 2


def test_an_unparsed_push_with_a_lease_passes() -> None:
    command = "git push --force-with-lease origin x 'unclosed"
    assert run_hook(command).returncode == 0


def test_unparsed_command_falls_back_to_raw_match_after_global_options() -> None:
    result = run_hook("git -C /tmp/x reset --hard 'unclosed")
    assert result.returncode == 2
    assert "git reset --hard" in result.stderr
