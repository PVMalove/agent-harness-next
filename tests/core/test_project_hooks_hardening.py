"""Hardening of the standalone project hooks: Python 3.9 import safety, fail-closed git calls in
direct_commits.py, pushes that may update every branch, and bounded git in qa-gate-state.py."""

from __future__ import annotations

import ast
import dataclasses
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
ISSUE_BRANCH = "feature/issue-1-demo"


def _load(filename: str, name: str) -> ModuleType:
    """Import a hook the way the installed copy imports itself (siblings on sys.path)."""
    sys.path.insert(0, str(HOOKS))
    bytecode = sys.dont_write_bytecode
    try:
        spec = importlib.util.spec_from_file_location(name, HOOKS / filename)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        # dataclasses resolve postponed annotations through sys.modules, as for `__main__`.
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = bytecode
        sys.path.remove(str(HOOKS))


@pytest.fixture(scope="module")
def direct_commits() -> ModuleType:
    return _load("direct_commits.py", "direct_commits_hardening")


@pytest.fixture(scope="module")
def qa_gate_state() -> ModuleType:
    return _load("qa-gate-state.py", "qa_gate_state_hardening")


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    )


def _repo(tmp_path: Path, branch: str) -> Path:
    """A repository with one commit on `branch`."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "checkout", "-q", "-b", branch)
    _git(
        repo,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "init",
    )
    return repo


@pytest.fixture
def no_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PATH without any git executable."""
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))


@pytest.mark.parametrize(
    "hook", sorted(path.name for path in HOOKS.glob("*.py")), ids=str
)
def test_every_python_hook_imports_on_python_3_9(hook: str) -> None:
    """The wrappers accept any Python 3.9+: `X | None` in a signature must stay unevaluated."""
    source = (HOOKS / hook).read_text(encoding="utf-8")
    tree = ast.parse(source, feature_version=(3, 9))
    imports = [
        node
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module == "__future__"
    ]
    assert any(alias.name == "annotations" for node in imports for alias in node.names)


def test_call_is_immutable(direct_commits: ModuleType, tmp_path: Path) -> None:
    found = direct_commits.calls("git -C sub commit -m x", tmp_path)
    assert found is not None and len(found) == 1
    call = found[0]
    assert call.location == (("-C", "sub"),)
    assert call.args == ("-m", "x")
    with pytest.raises(dataclasses.FrozenInstanceError):
        call.cwd = None


def test_a_wrapper_that_changes_directory_leaves_the_call_unresolved(
    direct_commits: ModuleType, tmp_path: Path
) -> None:
    found = direct_commits.calls("env -C /elsewhere git commit -m x", tmp_path)
    assert found is not None and [call.cwd for call in found] == [None]


@pytest.mark.usefixtures("no_git")
def test_a_commit_is_blocked_when_git_cannot_start(
    direct_commits: ModuleType, tmp_path: Path
) -> None:
    reason = direct_commits.block_reason("git commit -m x", tmp_path, tmp_path)
    assert reason == direct_commits.GIT_NO_ANSWER


def test_a_commit_is_blocked_when_git_does_not_answer(
    direct_commits: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[object] = []

    def timed_out(
        argv: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        timeout = kwargs["timeout"]
        assert timeout == direct_commits.GIT_TIMEOUT_SECONDS
        calls.append(timeout)
        raise subprocess.TimeoutExpired(argv, direct_commits.GIT_TIMEOUT_SECONDS)

    monkeypatch.setattr(subprocess, "run", timed_out)
    reason = direct_commits.block_reason("git commit -m x", tmp_path, tmp_path)
    assert reason == direct_commits.GIT_NO_ANSWER
    assert calls


@pytest.mark.usefixtures("no_git")
def test_the_grill_docs_exception_needs_an_answer_from_git(
    direct_commits: ModuleType, tmp_path: Path
) -> None:
    command = "git commit -m docs"
    found = direct_commits.calls(command, tmp_path)
    assert found is not None
    assert (
        direct_commits._grill_docs_commit(command, found[0], "integration/new") is False
    )


@pytest.mark.parametrize("path", ["app.py", "CONTEXT.md", "src/app.py"])
def test_grill_docs_exception_blocks_commit_path_arguments(
    tmp_path: Path, path: str
) -> None:
    repo = _repo(tmp_path, "integration/grill")
    remote = tmp_path / "origin.git"
    _git(repo, "init", "--bare", "-q", str(remote))
    _git(repo, "remote", "add", "origin", str(remote))
    (repo / "CONTEXT.md").write_text("# docs\n", encoding="utf-8")
    _git(repo, "add", "CONTEXT.md")
    payload = {
        "tool_input": {"command": f"git commit -m 'docs: grill' {path}"},
        "cwd": str(repo),
    }
    result = subprocess.run(
        [shutil.which("bash") or "bash", str(HOOKS / "block-direct-master.sh")],
        input=json.dumps(payload),
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=dict(os.environ, CLAUDE_PROJECT_DIR=str(repo)),
        check=False,
    )
    assert result.returncode == 2, (result.stdout, result.stderr)


@pytest.mark.parametrize("branch", ["master", "integration/grill", ISSUE_BRANCH])
def test_commit_is_blocked_when_git_cannot_resolve_the_branch(
    direct_commits: ModuleType, tmp_path: Path, branch: str
) -> None:
    repo = tmp_path / "unborn"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", branch)
    # rev-parse exits 128 before the first commit; an empty/HEAD response is not a branch.
    reason = direct_commits.block_reason("git commit -m init app.py", repo, repo)
    assert reason == direct_commits.GIT_NO_ANSWER


@pytest.mark.parametrize(
    "command",
    [
        "git push --all origin",
        "git push origin --branches",
        "git push --mirror origin",
        "git push origin 'refs/heads/*:refs/heads/*'",
        "git push origin '+refs/heads/*'",
    ],
)
def test_a_push_that_may_update_every_branch_is_blocked(
    direct_commits: ModuleType, tmp_path: Path, command: str
) -> None:
    repo = _repo(tmp_path, ISSUE_BRANCH)
    reason = direct_commits.block_reason(command, repo, repo)
    assert reason.startswith("Zero Direct Commits: ")


@pytest.mark.parametrize(
    "command",
    [
        f"git push origin {ISSUE_BRANCH}",
        "git push -u origin HEAD",
        f"git push origin HEAD:{ISSUE_BRANCH}",
        "git commit -m change",
    ],
)
def test_an_issue_branch_still_commits_and_pushes(
    direct_commits: ModuleType, tmp_path: Path, command: str
) -> None:
    repo = _repo(tmp_path, ISSUE_BRANCH)
    assert direct_commits.block_reason(command, repo, repo) == ""


@pytest.mark.parametrize(
    "command", ["git commit -m change", "git push origin HEAD:main"]
)
def test_a_protected_target_is_still_blocked(
    direct_commits: ModuleType, tmp_path: Path, command: str
) -> None:
    repo = _repo(tmp_path, "main")
    assert "запрещён" in direct_commits.block_reason(command, repo, repo)


def test_parsed_is_immutable() -> None:
    pr_commands = _load("pr_commands.py", "pr_commands_hardening")
    parsed = pr_commands.parse("git status; echo $(git log)")
    assert ["git", "status"] in parsed.commands
    with pytest.raises(dataclasses.FrozenInstanceError):
        parsed.opaque = []


def test_qa_gate_git_is_bounded(
    qa_gate_state: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A git that does not answer ends the hook with an error (exit 2), never a hang."""

    def timed_out(
        argv: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        assert kwargs["timeout"] == qa_gate_state.GIT_TIMEOUT_SECONDS
        raise subprocess.TimeoutExpired(argv, qa_gate_state.GIT_TIMEOUT_SECONDS)

    monkeypatch.setattr(subprocess, "run", timed_out)
    with pytest.raises(subprocess.TimeoutExpired):
        qa_gate_state.git(tmp_path, "rev-parse", "HEAD")


def test_literal_heredoc_does_not_taint_an_unrelated_computed_command(
    direct_commits: ModuleType, tmp_path: Path
) -> None:
    command = "$PY -c 'print(1)'\ncat <<'NOTE'\ngit metadata and commit plan\nNOTE\n"
    assert direct_commits.block_reason(command, tmp_path, tmp_path) == ""


@pytest.mark.parametrize(
    "command",
    [
        "bash <<'EOF'\ngit commit -m forbidden\nEOF",
        "cat <<EOF\n$(git commit -m forbidden)\nEOF",
        "PLAN=$(cat <<'EOF'\ncommit\nEOF\n)\n$GIT $PLAN",
        "cat <<'EOF' | $SHELL\ngit commit -m forbidden\nEOF",
        "$SHELL <<'EOF'\ngit commit -m forbidden\nEOF",
    ],
)
def test_executable_or_ambiguous_heredoc_git_stays_blocked(
    direct_commits: ModuleType, tmp_path: Path, command: str
) -> None:
    repo = _repo(tmp_path, "master")
    assert direct_commits.block_reason(command, repo, repo)


@pytest.mark.parametrize(
    ("session", "filename", "expected"),
    [
        ("session-716", "notes.md", 0),
        ("different-session", "notes.md", 2),
        ("session-716", "pr-body-716.md", 2),
    ],
)
def test_project_scratchpad_requires_the_current_runtime_session(
    tmp_path: Path,
    session: str,
    filename: str,
    expected: int,
) -> None:
    import json
    import shutil

    bash = shutil.which("bash")
    if not bash:
        pytest.skip("Bash hook")
    path = (
        tmp_path
        / ".harness/.sandboxes/scratch/sessions/session-716/scratchpad"
        / filename
    )
    process = subprocess.run(
        [bash, str(HOOKS / "block-scratch-outside-docs-tasks.sh")],
        input=json.dumps(
            {"session_id": session, "tool_input": {"file_path": str(path)}}
        ),
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert process.returncode == expected, process.stderr


def _scratch_guard(project: Path, file_path: Path) -> subprocess.CompletedProcess[str]:
    """Run the scratch-location hook for a `Write` of `file_path` in `project`."""
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("Bash hook")
    return subprocess.run(
        [bash, str(HOOKS / "block-scratch-outside-docs-tasks.sh")],
        input=json.dumps(
            {"tool_name": "Write", "tool_input": {"file_path": str(file_path)}}
        ),
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


INBOX = Path(".harness/.sandboxes/scratch/inbox")


def test_a_worktree_worker_may_write_its_report_to_the_main_checkout_inbox(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, "master")
    worker = _worktree(tmp_path, repo, "feature/issue-1-x")
    process = _scratch_guard(worker, repo / INBOX / "dispatch-1.json")
    assert process.returncode == 0, process.stderr


@pytest.mark.parametrize(
    "target",
    [
        lambda repo, other: repo / INBOX / "dispatch-1.md",
        lambda repo, other: repo / INBOX / "nested" / "dispatch-1.json",
        lambda repo, other: repo / "docs" / "x.json",
        lambda repo, other: other / INBOX / "dispatch-1.json",
    ],
    ids=[
        "markdown-in-inbox",
        "nested-in-inbox",
        "elsewhere-in-main",
        "other-repo-inbox",
    ],
)
def test_a_worktree_worker_is_still_blocked_outside_the_main_checkout_inbox(
    tmp_path: Path, target: object
) -> None:
    repo = _repo(tmp_path, "master")
    worker = _worktree(tmp_path, repo, "feature/issue-1-x")
    other = tmp_path / "other"
    other.mkdir()
    process = _scratch_guard(worker, target(repo, other))  # type: ignore[operator]
    assert process.returncode == 2
    assert "вне проекта" in process.stderr


def test_the_main_checkout_still_blocks_another_repository_inbox(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, "master")
    other = tmp_path / "other"
    other.mkdir()
    assert _scratch_guard(repo, other / INBOX / "dispatch-1.json").returncode == 2
    assert _scratch_guard(repo, repo / INBOX / "dispatch-1.json").returncode == 0


def _nested_worktree(repo: Path) -> Path:
    """A linked worktree of `repo` inside the project, where the coordinator creates them."""
    worktree = repo / ".harness" / ".sandboxes" / "worktrees" / "issue-1-x"
    _git(repo, "worktree", "add", "-q", "-b", "feature/issue-1-x", str(worktree))
    return worktree


@pytest.mark.parametrize(
    ("relative", "expected"),
    [
        (".harness/.sandboxes/pr_body/issue-comment-1-x.md", 0),
        (".harness/.sandboxes/pr_body/pr-body-1-x.md", 0),
        ("docs/tasks/issue-1-x/notes.md", 0),
        (".harness/.sandboxes/pr_body/notes.md", 2),
        ("docs/tasks/pr-body-1-x.md", 2),
    ],
)
def test_a_worktree_session_writes_artifacts_in_its_own_checkout_folders(
    tmp_path: Path, relative: str, expected: int
) -> None:
    repo = _repo(tmp_path, "master")
    worktree = _nested_worktree(repo)
    process = _scratch_guard(repo, worktree / relative)
    assert process.returncode == expected, process.stderr


def _runtime_scratchpad_guard(
    project: Path, file_path: Path, session: str
) -> subprocess.CompletedProcess[str]:
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("Bash hook")
    return subprocess.run(
        [bash, str(HOOKS / "block-scratch-outside-docs-tasks.sh")],
        input=json.dumps(
            {
                "session_id": session,
                "tool_name": "Write",
                "tool_input": {"file_path": str(file_path)},
            }
        ),
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    ("session", "name", "expected"),
    [
        ("session-1", "notes.md", 0),
        ("session-2", "notes.md", 2),
        ("session-1", "issue-comment-1-x.md", 2),
    ],
)
def test_the_runtime_scratchpad_of_this_session_is_allowed(
    tmp_path: Path, session: str, name: str, expected: int
) -> None:
    repo = _repo(tmp_path, "master")
    scratchpad = tmp_path / "tmp" / "claude-1001" / "-repo" / "session-1" / "scratchpad"
    process = _runtime_scratchpad_guard(repo, scratchpad / name, session)
    assert process.returncode == expected, process.stderr


def _worktree(tmp_path: Path, repo: Path, branch: str) -> Path:
    """A linked worktree of `repo` on `branch`, under the same temporary root."""
    worker = tmp_path / "worker"
    _git(repo, "worktree", "add", "-q", "-b", branch, str(worker))
    return worker


def _exec_payload(
    cwd: Path,
    workdir: object = None,
    command: str = "git add app.py\ngit commit -m change",
) -> dict[str, object]:
    """A second-runtime `exec_command` payload, as the hook receives it."""
    tool_input: dict[str, object] = {"command": command}
    if workdir is not None:
        tool_input["workdir"] = workdir
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "cwd": str(cwd),
        "tool_input": tool_input,
    }


def _direct_master(
    payload: dict[str, object], project: Path
) -> subprocess.CompletedProcess[str]:
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("the hook is a bash script")
    return subprocess.run(
        [bash, str(HOOKS / "block-direct-master.sh")],
        input=json.dumps(payload),
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def test_exec_command_workdir_selects_the_issue_checkout_over_the_payload_cwd(
    tmp_path: Path,
) -> None:
    main = _repo(tmp_path, "integration/harness-runtime-reliability")
    worker = _worktree(tmp_path, main, ISSUE_BRANCH)

    result = _direct_master(_exec_payload(main, str(worker)), main)

    assert result.returncode == 0, result.stderr
    verdict = json.loads(result.stderr.strip().splitlines()[-1])
    assert (verdict["hook_id"], verdict["decision"]) == ("block-direct-master", "allow")


def test_exec_command_workdir_blocks_a_protected_checkout_despite_an_issue_cwd(
    tmp_path: Path,
) -> None:
    main = _repo(tmp_path, "integration/harness-runtime-reliability")
    worker = _worktree(tmp_path, main, ISSUE_BRANCH)

    result = _direct_master(_exec_payload(worker, str(main)), main)

    assert result.returncode == 2, result.stderr
    assert "integration/harness-runtime-reliability" in result.stderr


def test_a_relative_exec_command_workdir_is_resolved_against_the_payload_cwd(
    tmp_path: Path,
) -> None:
    main = _repo(tmp_path, "integration/harness-runtime-reliability")
    worker = _worktree(tmp_path, main, ISSUE_BRANCH)

    result = _direct_master(_exec_payload(main, os.path.relpath(worker, main)), main)

    assert result.returncode == 0, result.stderr


def test_an_unusable_exec_command_workdir_blocks_a_commit(
    tmp_path: Path,
) -> None:
    main = _repo(tmp_path, "integration/harness-runtime-reliability")
    worker = _worktree(tmp_path, main, ISSUE_BRANCH)
    payload = _exec_payload(worker)
    payload["tool_input"]["workdir"] = 7  # type: ignore[index]

    result = _direct_master(payload, main)

    assert result.returncode == 2, result.stderr


_BASH = shutil.which("bash")


def _run_branch_hook(
    payload: str,
    *,
    env_extra: dict[str, str] | None = None,
    cwd: Path | None = None,
    hook: str = "check-branch-name.sh",
) -> subprocess.CompletedProcess[str]:
    assert _BASH is not None
    env = {
        key: value
        for key, value in os.environ.items()
        if key
        not in {"CLAUDE_PROJECT_DIR", "GEMINI_PROJECT_DIR", "HARNESS_HOOK_ENVELOPE"}
    }
    env["HARNESS_HOOK_ENVELOPE"] = "1"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [_BASH, str(HOOKS / hook)],
        input=payload,
        text=True,
        capture_output=True,
        env=env,
        cwd=cwd,
        check=False,
    )


@pytest.mark.skipif(_BASH is None, reason="check-branch-name.sh requires bash")
def test_check_branch_name_fails_closed_on_invalid_json(tmp_path: Path) -> None:
    result = _run_branch_hook(
        "{not valid json", env_extra={"CLAUDE_PROJECT_DIR": str(tmp_path)}
    )
    assert result.returncode == 2
    assert "[branch-name]" in result.stderr


@pytest.mark.skipif(_BASH is None, reason="check-branch-name.sh requires bash")
def test_check_branch_name_fails_closed_on_malformed_project_json(
    tmp_path: Path,
) -> None:
    harness_dir = tmp_path / ".harness"
    harness_dir.mkdir()
    (harness_dir / "project.json").write_text("{broken json", encoding="utf-8")

    payload = json.dumps(
        {"tool_input": {"command": "git checkout -b feature/issue-1-ok"}}
    )
    result = _run_branch_hook(payload, env_extra={"CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert result.returncode == 2
    assert "[branch-name]" in result.stderr


@pytest.mark.skipif(_BASH is None, reason="check-branch-name.sh requires bash")
def test_check_branch_name_fails_closed_on_unbalanced_quotes_in_git_checkout(
    tmp_path: Path,
) -> None:
    payload = json.dumps({"tool_input": {"command": "git checkout -b 'unterminated"}})
    result = _run_branch_hook(payload, env_extra={"CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert result.returncode == 2
    assert "[branch-name]" in result.stderr


@pytest.mark.skipif(_BASH is None, reason="check-branch-name.sh requires bash")
def test_check_branch_name_allows_unrelated_command_with_unbalanced_quote(
    tmp_path: Path,
) -> None:
    payload = json.dumps({"tool_input": {"command": "cat <<EOF\ndon't panic\nEOF"}})
    result = _run_branch_hook(payload, env_extra={"CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert result.returncode == 0


@pytest.mark.skipif(_BASH is None, reason="check-branch-name.sh requires bash")
def test_check_branch_name_resolves_gemini_project_dir_and_payload_cwd(
    tmp_path: Path,
) -> None:
    harness_dir = tmp_path / ".harness"
    harness_dir.mkdir()
    (harness_dir / "project.json").write_text(
        json.dumps({"branch_pattern": "^custom/[0-9]+$"}),
        encoding="utf-8",
    )

    bad = json.dumps({"tool_input": {"command": "git checkout -b feature/issue-1-ok"}})
    res_gemini = _run_branch_hook(bad, env_extra={"GEMINI_PROJECT_DIR": str(tmp_path)})
    assert res_gemini.returncode == 2

    res_cwd = _run_branch_hook(
        json.dumps(
            {
                "cwd": str(tmp_path),
                "tool_input": {"command": "git checkout -b feature/issue-1-ok"},
            }
        )
    )
    assert res_cwd.returncode == 2


def test_shell_parser_is_reexported_from_pr_commands() -> None:
    from harness.project.hooks import pr_commands, shell_parser

    assert pr_commands.parse is shell_parser.parse
    assert pr_commands.StrictLexer is shell_parser.StrictLexer
    assert shell_parser.parse("git status && echo hello").commands == [
        ["git", "status"],
        ["echo", "hello"],
    ]


def test_truncated_pr_commands_or_shell_parser_fails_closed_for_direct_commits(
    tmp_path: Path,
) -> None:
    """Truncating pr_commands.py or shell_parser.py between functions must fail closed."""
    hooks_src = Path(__file__).resolve().parents[2] / "harness" / "project" / "hooks"
    for target_name in ("pr_commands.py", "shell_parser.py"):
        hooks_dir = tmp_path / f"hooks-{target_name}"
        hooks_dir.mkdir()
        for name in ("direct_commits.py", "pr_commands.py", "shell_parser.py"):
            content = (hooks_src / name).read_text(encoding="utf-8")
            if name == target_name:
                cut = content.index("\ndef ", len(content) // 2)
                content = content[:cut]
            (hooks_dir / name).write_text(content, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(hooks_dir / "direct_commits.py")],
            input=json.dumps({"tool_input": {"command": "ls"}}),
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode != 0, f"{target_name} truncated did not fail closed"
        assert result.stdout.strip() != "allow"


RELEASE_BRANCH = "release/2.2"


def _with_origin(tmp_path: Path, repo: Path, *existing: str) -> None:
    """Attach a bare `origin` to `repo` that already holds the `existing` branches."""
    remote = tmp_path / "origin.git"
    _git(repo, "init", "--bare", "-q", str(remote))
    _git(repo, "remote", "add", "origin", str(remote))
    for branch in existing:
        _git(repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")


@pytest.mark.parametrize(
    "command", ["git commit -m change", f"git push origin {RELEASE_BRANCH}"]
)
def test_a_release_branch_checkout_blocks_commit_and_push(
    direct_commits: ModuleType, tmp_path: Path, command: str
) -> None:
    repo = _repo(tmp_path, RELEASE_BRANCH)
    _with_origin(tmp_path, repo, RELEASE_BRANCH)
    reason = direct_commits.block_reason(command, repo, repo)
    assert "запрещён" in reason and RELEASE_BRANCH in reason


def test_block_direct_master_blocks_a_commit_on_a_release_branch(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, RELEASE_BRANCH)
    payload: dict[str, object] = {
        "tool_input": {"command": "git commit -m change"},
        "cwd": str(repo),
    }
    result = _direct_master(payload, repo)
    assert result.returncode == 2, result.stderr
    assert RELEASE_BRANCH in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        f"git push origin HEAD:{RELEASE_BRANCH}",
        f"git push origin HEAD:refs/heads/{RELEASE_BRANCH}",
    ],
)
def test_a_push_into_an_existing_release_branch_is_blocked(
    direct_commits: ModuleType, tmp_path: Path, command: str
) -> None:
    repo = _repo(tmp_path, ISSUE_BRANCH)
    _with_origin(tmp_path, repo, RELEASE_BRANCH)
    reason = direct_commits.block_reason(command, repo, repo)
    assert "запрещён" in reason and RELEASE_BRANCH in reason


@pytest.mark.parametrize(
    ("branch", "command"),
    [
        (ISSUE_BRANCH, f"git push origin v2.2.3:refs/heads/{RELEASE_BRANCH}"),
        (RELEASE_BRANCH, f"git push origin {RELEASE_BRANCH}"),
        (RELEASE_BRANCH, f"git push -u origin {RELEASE_BRANCH}"),
        ("master", f"git push origin HEAD:{RELEASE_BRANCH}"),
    ],
)
def test_a_push_that_only_creates_a_missing_release_branch_is_allowed(
    direct_commits: ModuleType, tmp_path: Path, branch: str, command: str
) -> None:
    repo = _repo(tmp_path, branch)
    _git(repo, "tag", "v2.2.3")
    _with_origin(tmp_path, repo)
    assert direct_commits.block_reason(command, repo, repo) == ""


def test_a_push_creating_a_release_branch_cannot_carry_a_protected_ref(
    direct_commits: ModuleType, tmp_path: Path
) -> None:
    repo = _repo(tmp_path, RELEASE_BRANCH)
    _with_origin(tmp_path, repo)
    reason = direct_commits.block_reason(
        f"git push origin {RELEASE_BRANCH} HEAD:master", repo, repo
    )
    assert "запрещён" in reason


def test_a_release_push_is_blocked_when_the_remote_cannot_be_checked(
    direct_commits: ModuleType, tmp_path: Path
) -> None:
    repo = _repo(tmp_path, ISSUE_BRANCH)
    reason = direct_commits.block_reason(
        f"git push missing HEAD:{RELEASE_BRANCH}", repo, repo
    )
    assert "не удалось проверить" in reason


def test_any_release_prefixed_checkout_blocks_a_commit(
    direct_commits: ModuleType, tmp_path: Path
) -> None:
    repo = _repo(tmp_path, "release/next")
    reason = direct_commits.block_reason("git commit -m change", repo, repo)
    assert "запрещён" in reason and "release/next" in reason


@pytest.mark.skipif(_BASH is None, reason="check-branch-name.sh requires bash")
@pytest.mark.parametrize(
    "command",
    [
        f"git switch -c {RELEASE_BRANCH} v2.2.3",
        f"git checkout -b {RELEASE_BRANCH} v2.2.3",
    ],
)
def test_check_branch_name_allows_creating_a_release_branch(
    tmp_path: Path, command: str
) -> None:
    payload = json.dumps({"tool_input": {"command": command}})
    result = _run_branch_hook(payload, env_extra={"CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(_BASH is None, reason="check-branch-name.sh requires bash")
@pytest.mark.parametrize("name", [RELEASE_BRANCH, "release/next"])
def test_check_branch_name_does_not_inspect_git_branch(
    tmp_path: Path, name: str
) -> None:
    """`git branch <name>` is outside the hook: any name passes, so `release/X.Y` does too."""
    payload = json.dumps({"tool_input": {"command": f"git branch {name} v2.2.3"}})
    result = _run_branch_hook(payload, env_extra={"CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(_BASH is None, reason="check-branch-name.sh requires bash")
@pytest.mark.parametrize(
    "name", ["release/next", "release/2.2.3", "release/2.2-hotfix"]
)
def test_check_branch_name_rejects_other_release_names(
    tmp_path: Path, name: str
) -> None:
    payload = json.dumps({"tool_input": {"command": f"git switch -c {name}"}})
    result = _run_branch_hook(payload, env_extra={"CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert result.returncode == 2
    assert "[branch-name]" in result.stderr


@pytest.mark.skipif(_BASH is None, reason="check-worktree-branch-name.sh requires bash")
@pytest.mark.parametrize(("name", "code"), [(RELEASE_BRANCH, 0), ("release/next", 2)])
def test_check_worktree_branch_name_accepts_only_the_release_line_form(
    tmp_path: Path, name: str, code: int
) -> None:
    result = _run_branch_hook(
        json.dumps({"tool_input": {"name": name}}),
        env_extra={"CLAUDE_PROJECT_DIR": str(tmp_path)},
        hook="check-worktree-branch-name.sh",
    )
    assert result.returncode == code, result.stderr


@pytest.mark.parametrize(
    "command",
    [
        f"git push origin --delete {ISSUE_BRANCH}",
        f"git push origin -d {ISSUE_BRANCH}",
        f"git push origin :{ISSUE_BRANCH}",
        f"git push --delete origin {ISSUE_BRANCH}",
        f"git push origin {ISSUE_BRANCH}",
        f"git push origin HEAD:{ISSUE_BRANCH}",
        f"git push origin HEAD:refs/heads/{ISSUE_BRANCH}",
        f"git push origin {ISSUE_BRANCH} feature/issue-2-other",
        f"git push -o ci.skip origin {ISSUE_BRANCH}",
        f"git push origin +refs/heads/{ISSUE_BRANCH}",
    ],
)
def test_explicit_unprotected_push_refspecs_pass_from_protected_checkout(
    direct_commits: ModuleType, tmp_path: Path, command: str
) -> None:
    repo = _repo(tmp_path, "master")
    assert direct_commits.block_reason(command, repo, repo) == ""


@pytest.mark.parametrize(
    "command",
    [
        "git push",
        "git push origin",
        "git push -u origin",
        "git push origin HEAD",
        "git push origin @",
        "git push origin :",
        "git push origin HEAD:",
        "git push -o ci.skip origin",
        "git push --push-option ci.skip origin",
        "git push --receive-pack /bin/cat origin",
        "git push --exec /bin/cat origin",
        "git push --repo origin",
        f"git push origin {ISSUE_BRANCH} HEAD",
        "git commit -m change",
        f"git push origin {ISSUE_BRANCH} && git commit -m change",
    ],
)
def test_implicit_push_and_commit_stay_blocked_from_protected_checkout(
    direct_commits: ModuleType, tmp_path: Path, command: str
) -> None:
    repo = _repo(tmp_path, "master")
    assert "запрещён" in direct_commits.block_reason(command, repo, repo)


@pytest.mark.parametrize("checkout", ["master", ISSUE_BRANCH])
@pytest.mark.parametrize(
    "command",
    [
        "git push origin --delete master",
        "git push origin -d master",
        "git push origin :master",
        "git push origin :refs/heads/master",
        "git push origin HEAD:master",
        "git push origin -- master",
        "git push origin --delete main",
        "git push origin HEAD:main",
        "git push origin --delete develop",
        "git push origin HEAD:develop",
        "git push origin --delete integration/existing",
        "git push origin :integration/existing",
        "git push origin HEAD:integration/existing",
        f"git push origin --delete {RELEASE_BRANCH}",
        f"git push origin :{RELEASE_BRANCH}",
        f"git push origin HEAD:{RELEASE_BRANCH}",
        "git push origin --delete release/next",
        "git push origin HEAD:release/next",
        f"git push origin {ISSUE_BRANCH} master",
        f"git push origin {ISSUE_BRANCH} --delete master",
        "git push --all origin",
        "git push origin --branches",
        "git push --mirror origin",
        "git push origin 'refs/heads/*:refs/heads/*'",
    ],
)
def test_protected_ref_delete_or_update_stays_blocked(
    direct_commits: ModuleType, tmp_path: Path, checkout: str, command: str
) -> None:
    repo = _repo(tmp_path, checkout)
    harness_dir = repo / ".harness"
    harness_dir.mkdir()
    (harness_dir / "project.json").write_text(
        json.dumps({"base_branch": "develop"}), encoding="utf-8"
    )
    _with_origin(tmp_path, repo, "integration/existing", RELEASE_BRANCH)
    reason = direct_commits.block_reason(command, repo, repo)
    assert "запрещён" in reason, (checkout, command, reason)


def test_missing_integration_branch_creation_still_passes_from_master(
    direct_commits: ModuleType, tmp_path: Path
) -> None:
    repo = _repo(tmp_path, "master")
    _with_origin(tmp_path, repo)
    assert (
        direct_commits.block_reason("git push origin HEAD:integration/new", repo, repo)
        == ""
    )


def test_block_direct_master_allows_explicit_delete_and_blocks_protected_delete(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, "master")
    allowed = _direct_master(
        _exec_payload(repo, command=f"git push origin --delete {ISSUE_BRANCH}"), repo
    )
    assert allowed.returncode == 0, allowed.stderr
    blocked = _direct_master(
        _exec_payload(repo, command="git push origin --delete master"), repo
    )
    assert blocked.returncode == 2, blocked.stderr
    assert "master" in blocked.stderr
