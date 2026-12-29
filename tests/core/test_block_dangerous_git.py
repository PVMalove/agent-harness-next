"""block-dangerous-git: the table of git_rules.py and the verdict of the hook script."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

HOOKS = Path(__file__).resolve().parents[2] / "harness" / "project" / "hooks"
HOOK = HOOKS / "block-dangerous-git.sh"
BASH = shutil.which("bash")


def _load() -> ModuleType:
    """Import git_rules.py the way the installed copy runs: its siblings on sys.path."""
    sys.path.insert(0, str(HOOKS))
    bytecode = sys.dont_write_bytecode
    try:
        spec = importlib.util.spec_from_file_location(
            "git_rules_table", HOOKS / "git_rules.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = bytecode
        sys.path.remove(str(HOOKS))


git_rules = _load()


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
        "git -c core.hooksPath=/dev/null commit -m x",
        "GIT_CONFIG_COUNT=0 git commit -m x",
        "export GIT_CONFIG_COUNT=0; git commit -m x",
        "env -u GIT_CONFIG_COUNT git push",
        # Abbreviations that git accepts, and every spelling of the whole tree.
        "git reset --har HEAD~1",
        "git push --forc origin x",
        "git push origin HEAD:+x",
        "git push --mirror",
        "git checkout ./",
        "git checkout :/",
        "git checkout '*'",
        "git restore --source HEAD~1 ./",
        "git restore -SW .",
        "git rm -rf .",
        # Other commands that erase uncommitted work or the last way back to a commit.
        "git reset --merge",
        "git checkout -f master",
        "git switch --discard-changes master",
        "git worktree remove --force ../w",
        "git reflog expire --expire=now --all",
        "git gc --prune=now",
        "git prune",
        "git update-ref -d refs/heads/x",
        "gh repo delete o/r --yes",
        # A run that the shell reaches through its own syntax.
        "if true; then git reset --hard; fi",
        "f() { git reset --hard; }; f",
        "G=reset; git $G --hard",
        "timeout 5 git reset --hard",
        "find . -name x -exec git reset --hard ;",
        "echo 'git reset --hard' | sh",
        "bash <<< 'git reset --hard'",
        "sh <(echo 'git reset --hard')",
        "bash <<'EOF'\ngit reset --hard\nEOF",
        "bash <<'END OF'\ngit reset --hard\nEND OF",
        "bash -lc 'git reset --hard'",
        "echo $((1<<2)); git reset --hard",
        "source <(echo 'git reset --hard')",
        # Other ways to take the Git hooks or the last guard of a command away.
        "git merge --no-verify side",
        "git -c core.hooksPath=/dev/null cherry-pick side",
        "env -i git commit -m x",
        "git -c clean.requireForce=false clean -d",
        "git -c gc.pruneExpire=now gc",
    ],
)
def test_blocks_a_destructive_command_behind_any_global_option(command: str) -> None:
    assert git_rules.dangerous(command)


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
        # A preview, a single file and an operation that git can undo.
        "git clean -nfd",
        "git clean --dry-run -fd",
        "git restore app.py",
        "git rm -f app.py",
        "git merge --abort",
        "git worktree remove ../w",
        "git gc --prune=2.weeks.ago",
        "git push origin --delete feature/issue-1-x",
        "git push -o ci.skip origin feature/issue-1-x",
        "git stash push -m drop",
        "git fetch --force origin x",
        # The variable of another command, and text that no shell runs.
        "echo GIT_CONFIG_COUNT=0 && git commit -m x",
        "GIT_CONFIG_COUNT=0 pytest tests/x.py && git commit -m x",
        "GIT_CONFIG_GLOBAL=/dev/null git commit -m x",
        "bash scripts/x.sh -m 'docs: git reset --hard'",
        "git reflog expire --dry-run --all",
        "git merge -m --no-verify side",
        "cat <<< 'git reset --hard'",
        "echo 'git reset --hard' | tee notes.md",
        'echo "unclosed && git reset --hard',
    ],
)
def test_passes_a_safe_form(command: str) -> None:
    assert git_rules.dangerous(command) == ""


@pytest.mark.skipif(BASH is None, reason="the hook is a bash script")
def test_the_script_answers_by_the_table_and_blocks_without_it(tmp_path: Path) -> None:
    assert BASH is not None
    lone = tmp_path / HOOK.name
    shutil.copy(HOOK, lone)
    codes = [
        subprocess.run(
            [BASH, str(script)],
            input=json.dumps({"tool_input": {"command": command}}),
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        ).returncode
        for script, command in (
            (HOOK, "git status"),
            (HOOK, "git reset --hard"),
            (lone, "git status"),
        )
    ]
    assert codes == [0, 2, 2]


def test_branch_delete_refusal_names_the_harness_command() -> None:
    reason = git_rules.refusal("git -C /tmp/x branch -D feature/issue-1-x")
    assert "harness branch-delete <repo> <branch>" in reason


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
    assert way_out in git_rules.refusal(command)
