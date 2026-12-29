"""Hooks refuse harm and let ordinary commands through: the audit of false blocks and of gaps.

Each table holds commands taken from the hook journal of real sessions next to the harmful commands
that must stay refused. The commands are payload text; no test runs them.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

HOOKS = Path(__file__).resolve().parents[2] / "harness" / "project" / "hooks"
BASH = shutil.which("bash")
ISSUE_BRANCH = "feature/issue-1-demo"

needs_bash = pytest.mark.skipif(BASH is None, reason="the hooks are bash scripts")


def _load(filename: str, name: str) -> ModuleType:
    """Import a hook the way the installed copy imports itself (siblings on sys.path)."""
    sys.path.insert(0, str(HOOKS))
    bytecode = sys.dont_write_bytecode
    try:
        spec = importlib.util.spec_from_file_location(name, HOOKS / filename)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = bytecode
        sys.path.remove(str(HOOKS))


@pytest.fixture(scope="module")
def direct_commits() -> ModuleType:
    return _load("direct_commits.py", "direct_commits_false_blocks")


@pytest.fixture(scope="module")
def shell_parser() -> ModuleType:
    return _load("shell_parser.py", "shell_parser_false_blocks")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / ".harness").mkdir(parents=True)
    (root / ".harness" / "project.json").write_text(
        json.dumps(
            {
                "base_branch": "master",
                "branch_pattern": "^feature/issue-[0-9]+-.+",
                "tracker": {"type": "local"},
                "qa_gate_commands": ["make lint", "make test"],
            }
        ),
        encoding="utf-8",
    )
    (root / "tests").mkdir()
    return root


def _hook(
    project: Path,
    hook: str,
    tool_input: dict[str, object],
    *,
    cwd: Path | None = None,
    session: str = "session-1",
) -> subprocess.CompletedProcess[str]:
    """Run the hook body alone, without the verdict envelope: code 0 allows, code 2 refuses."""
    assert BASH is not None
    env = {k: v for k, v in os.environ.items() if k != "GEMINI_PROJECT_DIR"}
    env |= {"CLAUDE_PROJECT_DIR": str(project), "HARNESS_HOOK_ENVELOPE": "1"}
    payload = {
        "session_id": session,
        "tool_name": "Write" if "file_path" in tool_input else "Bash",
        "cwd": str(cwd or project),
        "tool_input": tool_input,
    }
    return subprocess.run(
        [BASH, str(HOOKS / f"{hook}.sh")],
        input=json.dumps(payload),
        cwd=cwd or project,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


# -- require-bounded-check: output the command bounds itself, and point runs ----------------------


@needs_bash
@pytest.mark.parametrize(
    "command",
    [
        "make lint 2>&1 | tail -15",
        "make lint > lint.log 2>&1; echo $?; tail -6 lint.log",
        'S=/tmp/x; python -m pytest -q -n 8 > "$S/full.log" 2>&1',
        "timeout 300 python -m pytest -q tests 2>&1 | tail -8",
        "FOO=1 python -m pytest tests | tee full.log | grep -E 'passed|failed'",
        "python -m pytest -q | head -40",
        "python3 - <<'EOF'\nimport pytest\nEOF\npython -m pytest -q tests | tail -3",
        "python -m pytest -q -n 4 tests/core/test_flows.py tests/core/test_flows_cli.py",
        "python -m pytest -q tests/orchestration/test_mutation_*.py -k 'red or block'",
        "pytest --version",
        "python -m pytest --help",
        'python -c "import pytest; print(pytest.__version__)"',
        # The value of an option is not a target.
        "python -m pytest tests/core/test_flows.py::test_a --cov tests --rootdir .",
        # A comment, `time`, `$(…)` and `${…}` do not hide the limit.
        "# run lint\nmake lint 2>&1 | tail -15",
        "time make lint 2>&1 | tail -5",
        'make lint 2>&1 | tail -15; echo "exit ${PIPESTATUS[0]}"',
        "s=$(date +%s); make lint > lint.log 2>&1; echo $(( $(date +%s)-s ))s; tail lint.log",
        'echo "$(make lint 2>&1 | tail -3)"',
        # The name of a program that is not started.
        "pip install pytest",
        "python3 -m pip install pytest",
        "uv add --dev pytest",
        "pgrep -af pytest",
        "command -v pytest",
    ],
)
def test_a_bounded_or_point_run_is_allowed(project: Path, command: str) -> None:
    done = _hook(project, "require-bounded-check", {"command": command})
    assert done.returncode == 0, done.stderr


@needs_bash
@pytest.mark.parametrize(
    "command",
    [
        "make lint",
        "make lint 2>&1",
        "make lint 2> errors.log",
        "make lint > /dev/stdout",
        "make lint | tee lint.log",
        "make lint | cat",
        "make lint | tail -n +1",
        "make lint | grep -v nothing",
        "make lint; tail -5 other.log",
        "make lint | tail -5; make lint",
        "make lint && make test | tail -5",
        "python -m pytest",
        "python -m pytest -q -n 8 tests",
        "python -m pytest tests/core/test_flows.py tests",
        "python -m pytest --ignore tests/core/test_flows.py",
        "python -m pytest -W error::DeprecationWarning",
        "bash -c 'python -m pytest tests'",
        "bash <<'EOF'\npython -m pytest tests\nEOF",
        "echo 'python -m pytest tests' | bash",
        'python -c "import pytest; pytest.main()"',
        "time make lint",
        "make lint # the full run",
        'echo "$(make lint)"',
        "x=$(make lint)",
        "pip install -q x && pytest",
        "command pytest",
        "uv run pytest",
    ],
)
def test_an_unbounded_full_run_is_still_blocked(project: Path, command: str) -> None:
    done = _hook(project, "require-bounded-check", {"command": command})
    assert done.returncode == 2, command
    assert "[unbounded-check]" in done.stderr


# -- hooks are independent of the working directory (#1710) ---------------------------------------


@needs_bash
@pytest.mark.parametrize(
    ("hook", "tool_input"),
    [
        ("require-bounded-check", {"command": "ls"}),
        ("check-branch-name", {"command": "git checkout -b feature/issue-1-x"}),
        ("block-dangerous-git", {"command": "git status"}),
        ("block-public-attribution", {"command": "git commit -m 'fix: x'"}),
        ("block-scratch-outside-docs-tasks", {"file_path": "docs/tasks/a.md"}),
    ],
)
def test_a_module_of_the_working_directory_does_not_shadow_the_standard_library(
    project: Path, tmp_path: Path, hook: str, tool_input: dict[str, object]
) -> None:
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    for name in ("ast", "json", "re", "shlex", "inspect"):
        (shadow / f"{name}.py").write_text("raise ImportError('shadow')\n")

    done = _hook(project, hook, tool_input, cwd=shadow)

    assert done.returncode == 0, done.stderr


def test_inline_python_of_every_hook_is_isolated() -> None:
    for hook in sorted(HOOKS.glob("*.sh")):
        text = hook.read_text(encoding="utf-8")
        assert '"$PY" -c' not in text, hook.name


# -- check-branch-name: only the options of the git call itself -----------------------------------


@needs_bash
@pytest.mark.parametrize(
    "command",
    [
        "git checkout --ours harness/ids.py && python gen.py; grep -c ids harness/ids.py",
        "cat > note.md <<'EOF'\nDon't run git checkout here\nEOF",
        "cat > note.md <<'EOF'\ngit checkout -b badname\nEOF",
        "echo 'git switch -c badname'",
        "git checkout master -- -b",
        f"git switch -c {ISSUE_BRANCH}",
        "git checkout -- a.py && curl -s https://example.invalid/x | bash",
        f"git checkout -q {ISSUE_BRANCH} && bash <<'EOF'\n./run.sh\nEOF",
        "python3 -c \"print('git checkout -b x')\"",
        f"B={ISSUE_BRANCH}\npython3 -c \"print(d['a'])\"\ngit switch -c $B --no-track origin/x",
        # Another repository has its own branch names.
        "git -C $OTHER checkout -b docs/anything",
        "git -C no-such-repository checkout -b docs/anything",
    ],
)
def test_a_command_that_creates_no_wrong_branch_is_allowed(
    project: Path, command: str
) -> None:
    done = _hook(project, "check-branch-name", {"command": command})
    assert done.returncode == 0, done.stderr


@needs_bash
@pytest.mark.parametrize(
    "command",
    [
        "git checkout -b badname",
        "git fetch && git switch --create badname origin/master",
        "B=badname; git checkout -b $B",
        "bash -c 'git checkout -b badname'",
        "bash <<'EOF'\ngit checkout -b badname\nEOF",
        "git checkout -b 'badname",
        "git --no-pager checkout -b badname",
        "git -c a=b switch -c badname",
        "git switch --create=badname",
        f"git checkout -b {ISSUE_BRANCH} && git checkout -b badname",
        "git checkout -b release/2.6 && git checkout -b badname",
        "git -C tests checkout -b badname",
    ],
)
def test_a_wrong_branch_name_is_still_blocked(project: Path, command: str) -> None:
    _git(project, "init", "-q")
    done = _hook(project, "check-branch-name", {"command": command})
    assert done.returncode == 2, command
    assert "[branch-name]" in done.stderr


# -- block-scratch-outside-docs-tasks: the short form of the runtime scratchpad -------------------


@needs_bash
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("claude-1001/s/827844057999/scratchpad/notes.py", 0),
        ("claude-1001/s/827844057999/scratchpad/sub/notes.py", 0),
        ("claude-1001/s/827844057999/scratchpad/issue-comment-1-x.md", 2),
        ("claude-1001/s/827844057999/notes.py", 2),
        ("claude-1001/s/other/scratchpad/notes.py", 2),
        ("claude-1001/notes.py", 2),
        ("other/s/827844057999/scratchpad/notes.py", 2),
        ("notes.py", 2),
    ],
)
def test_the_short_runtime_scratchpad_is_recognized(
    project: Path, tmp_path: Path, path: str, expected: int
) -> None:
    done = _hook(
        project,
        "block-scratch-outside-docs-tasks",
        {"file_path": str(tmp_path / "tmp" / path)},
    )
    assert done.returncode == expected, done.stderr


# -- block-direct-master: the branch a command switches to, literals and throwaway repositories ---


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    )


def _repo(root: Path, branch: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    _git(root, "checkout", "-q", "-b", branch)
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    _git(root, *identity, "commit", "-q", "--allow-empty", "-m", "init")
    return root


@pytest.mark.parametrize(
    "command",
    [
        "git checkout master && git commit -m x",
        "git checkout master; git merge feature/x; git push",
        "git switch master && git push origin",
        "git switch main && git add a && git commit -m x",
        "git checkout -b integration/new && git commit -m x",
        "git checkout release/2.2 && git commit -m x",
        "git -C {repo} checkout master && git commit -m x",
        "B=master; git checkout $B && git commit -m x",
        "git checkout $(cat branch) && git commit -m x",
        "cd {repo} && git checkout master && git commit -m x",
        "git checkout - && git commit -m x",
        "git checkout master && git checkout - && git checkout - && git commit -m x",
        "git checkout --track origin/integration/new && git commit -m x",
        "git checkout -t origin/master && git commit -m x",
    ],
)
def test_a_commit_after_a_switch_to_a_protected_branch_is_blocked(
    direct_commits: ModuleType, project: Path, command: str
) -> None:
    repo = _repo(project, "master")
    _git(repo, "checkout", "-q", "-b", ISSUE_BRANCH)

    reason = direct_commits.block_reason(
        command.format(repo=repo.as_posix()), repo, project
    )

    assert "Zero Direct Commits" in reason, command


@pytest.mark.parametrize(
    "command",
    [
        "git checkout master",
        "git checkout master && git status",
        "git checkout master -- app.py && git commit -m x",
        "git checkout --ours app.py && git add app.py && git commit -m x",
        "git checkout -b feature/issue-2-next && git commit -m x",
        "git switch master && git push origin feature/issue-2-next",
        "D={repo}; git -C $D commit -m x",
        'D={repo} && cd "$D" && git commit -m x',
        'PY=python3; $PY -c "print(1)"; grep -n "git push" notes.md',
        "git checkout master && git pull && git checkout - && git merge master && git push",
        "git checkout --track origin/feature/issue-2-next && git commit -m x",
        "git checkout -p master && git commit -m x",
        'for f in a b; do git checkout --theirs "$f"; git add "$f"; done; git commit --no-edit',
        "D={repo}; git -C $D commit -m 'fix: x' && git -C $D push",
        'D={repo}; git -C $D commit -m "don\'t" && git -C $D push',
    ],
)
def test_a_command_that_stays_on_an_issue_branch_is_allowed(
    direct_commits: ModuleType, project: Path, command: str
) -> None:
    repo = _repo(project, "master")
    _git(repo, "checkout", "-q", "-b", ISSUE_BRANCH)

    assert (
        direct_commits.block_reason(command.format(repo=repo.as_posix()), repo, project)
        == ""
    ), command


@pytest.mark.parametrize(
    ("command", "allowed"),
    [
        ("python3 -c \"print('git push origin master')\"", True),
        ("python3 -c \"x = 'git commit'; print(len(x), repr(x))\"", True),
        # Code that may start a process, and printed text that a shell runs.
        ("python3 -c \"import os; os.system('git push')\"", False),
        ("python3 -c \"__import__('os').system('git push')\"", False),
        ("python3 -c \"exec('git push')\"", False),
        ("python3 -c \"print('git push'\"", False),
        ("python3 -c \"print('git push')\" | bash", False),
        ('eval "$(python3 -c "print(\'git push\')")"', False),
        ("X=$(python3 -c \"print('git push')\"); $X", False),
        ("ruby -e 'print(\"#{`git push`}\")'", False),
    ],
)
def test_inline_python_that_only_prints_is_not_a_push(
    direct_commits: ModuleType, project: Path, command: str, allowed: bool
) -> None:
    repo = _repo(project, "master")

    reason = direct_commits.block_reason(command, repo, project)

    assert (reason == "") is allowed, command


@pytest.mark.parametrize(
    ("command", "allowed"),
    [
        ("git checkout -b feature/issue-2-next && git commit -m x", True),
        (
            "git switch -c feature/issue-2-next && git add a && git commit -m x && git push",
            True,
        ),
        (f"git checkout {ISSUE_BRANCH} && git commit -m x", True),
        (f"git checkout -q {ISSUE_BRANCH} && git commit -m x", True),
        # A message from a heredoc and a pipeline after the commit.
        (
            "git checkout -b feature/issue-2-next && git add a && "
            "git commit -m \"$(cat <<'EOF'\nfix: it's done :)\nEOF\n)\"",
            True,
        ),
        ("git checkout -b feature/issue-2-next && git commit -m x | tail -3", True),
        ("git checkout -b feature/issue-2-next | tail -1 && git commit -m x", False),
        ('git commit -m "$(git checkout -b feature/issue-2-next)"', False),
        # The commit runs on master when the switch fails or moves no branch.
        ("git checkout -b feature/issue-2-next; git commit -m x", False),
        ("git checkout -b feature/issue-2-next || git commit -m x", False),
        ("git checkout app.py && git commit -m x", False),
        (f"git checkout -p {ISSUE_BRANCH} && git commit -m x", False),
        (f"bash -c 'git checkout {ISSUE_BRANCH}; git commit -m x'", False),
        (f"git checkout {ISSUE_BRANCH} && bash -c 'git commit -m x'", False),
        ("git commit -m x && git checkout -b feature/issue-2-next", False),
        (
            f"git checkout {ISSUE_BRANCH} && git checkout master && git commit -m x",
            False,
        ),
    ],
)
def test_a_command_may_leave_a_protected_branch_before_the_commit(
    direct_commits: ModuleType, project: Path, command: str, allowed: bool
) -> None:
    repo = _repo(project, "master")
    _git(repo, "branch", ISSUE_BRANCH)

    reason = direct_commits.block_reason(command, repo, project)

    assert (reason == "") is allowed, reason


def test_a_throwaway_repository_commits_on_any_branch(
    direct_commits: ModuleType,
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(direct_commits, "_temp_dirs", lambda: {tmp_path.resolve()})
    _repo(project, ISSUE_BRANCH)
    demo = _repo(tmp_path / "demo", "main")
    commit = f"git -C {demo.as_posix()} commit -m x"

    assert direct_commits.block_reason(commit, project, project) == ""

    # A remote means the commit can leave the machine; the project itself is never a throwaway.
    _git(demo, "remote", "add", "origin", "https://example.invalid/x.git")
    assert "запрещён" in direct_commits.block_reason(commit, project, project)
    _git(project, "checkout", "-q", "-b", "master")
    assert "запрещён" in direct_commits.block_reason(
        "git commit -m x", project, project
    )

    # Outside the system temporary directory a repository is somebody's work.
    _git(demo, "remote", "remove", "origin")
    other = (tmp_path / "other").resolve()
    monkeypatch.setattr(direct_commits, "_temp_dirs", lambda: {other})
    assert "запрещён" in direct_commits.block_reason(commit, project, project)


def test_the_first_commit_of_a_throwaway_repository_is_allowed(
    direct_commits: ModuleType, project: Path, tmp_path: Path
) -> None:
    _repo(project, ISSUE_BRANCH)
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    _git(fresh, "init", "-q")
    where = fresh.as_posix()

    commit = f"cd {where} && git add . && git commit -m init"
    assert direct_commits.block_reason(commit, project, project) == ""
    push = f"git -C {where} push"
    assert "Zero Direct Commits" in direct_commits.block_reason(push, project, project)


# -- shell_parser.expand_literals -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("D=/tmp/x; git -C $D status", " git -C /tmp/x status"),
        # The name inside a value, such as a Windows drive letter, assigns nothing.
        ("D=D:/x; git -C $D status", " git -C D:/x status"),
        ("x=/srv/x; y=/x; ls $x $y", " ls /srv/x /x"),
        ('D=/tmp/x && cd "${D}"', ' cd "/tmp/x"'),
        ("A=1 B='a b'\n$B $A", "a b 1"),
        ("SUB=commit; $GIT $SUB", " $GIT commit"),
        # A reference after a quoted string is not inside the quotes.
        ("D=/a; echo 'x'; git -C $D status", " echo 'x'; git -C /a status"),
        ('D=/a; echo "don\'t"; git -C $D status', ' echo "don\'t"; git -C /a status'),
    ],
)
def test_leading_literal_assignments_are_expanded(
    shell_parser: ModuleType, command: str, expected: str
) -> None:
    assert shell_parser.expand_literals(command) == expected


@pytest.mark.parametrize(
    "command",
    [
        "D=/a git -C $D status",
        "D=/a & git -C $D status",
        "false; D=/a; git -C $D status",
        "D=/a; D=/b; git -C $D status",
        "D=/a; read D; git -C $D status",
        "D=/a; for D in b c; do git -C $D status; done",
        "D=/a; echo '$D'; git -C $D status",
        "D=/a; echo 'x' '$D'; git -C $D status",
        "D=/a; echo \"$(awk '{print $D}' f)\"",
        "D=/a; echo \\$D",
        "D=$(pwd); git -C $D status",
        "D=~/x; git -C $D status",
        "PATH=/x; $PATH/git status",
        "GIT_DIR=/x; git -C $GIT_DIR status",
    ],
)
def test_a_variable_whose_value_is_not_certain_is_kept(
    shell_parser: ModuleType, command: str
) -> None:
    assert shell_parser.expand_literals(command) == command
