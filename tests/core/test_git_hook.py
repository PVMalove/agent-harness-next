"""Git itself guards the protected branches: an AI is refused, a person is asked."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from harness.health import git_hooks
from harness.health.hook_catalog import call_programs_directly, runtimes, settings
from tests.core.hooks.support import TOKEN, payload, rule_module

HARNESS = Path(__file__).resolve().parents[2] / "harness"
TEMPLATES = HARNESS / "project"
CLI = HARNESS / "bin/harness.py"
BRANCH = "feature/issue-1-x"
COMMIT = ("commit", "-q", "--allow-empty", "-m")
# The two ways to the hooks: the variables of a Claude Code session, and the files that every
# other caller of Git finds.
WAYS = ("core.hooksPath", ".git/hooks")
ZERO = "0" * 40


def _setup() -> dict[str, str]:
    """The environment of the steps that no hook checks."""
    return {
        **{k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")},
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.hooksPath",
        "GIT_CONFIG_VALUE_0": os.devnull,
    }


def _agent(project: Path, way: str = WAYS[0]) -> dict[str, str]:
    """The environment of the commands of an AI."""
    env = {**_setup(), "XDG_STATE_HOME": str(project.parent / "state")}
    if way == ".git/hooks":
        return {**env, "GIT_CONFIG_COUNT": "0", "CODEX_THREAD_ID": "1"}
    [claude] = [item for item in runtimes() if item.runtime == "claude"]
    return {**env, **settings(claude, project)["env"], "CLAUDECODE": "1"}


def _git(
    repo: Path, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        env=env or _setup(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _script(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{text}\n", encoding="utf-8")
    path.chmod(0o755)


def _allow(repo: Path, reason: str, env: dict[str, str]) -> None:
    """A person allowed the command that the AI runs now."""
    approvals = rule_module("approvals")
    event = rule_module("adapters.base").Event(
        approvals.started_by(env), "PreToolUse", "Bash", "shell", {}, str(repo), str(repo)
    )
    assert approvals.request(event, reason, env)
    approvals.grant(event, [reason], env)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """An installed project on `master` with a published first commit."""
    root = tmp_path / "project"
    (root / ".harness").mkdir(parents=True)
    (root / ".harness/project.json").write_text(
        json.dumps({"base_branch": "develop"}), encoding="utf-8"
    )
    shutil.copytree(
        TEMPLATES / "hooks",
        root / ".claude/hooks",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (root / ".gitignore").write_text(".claude/\n.harness/\n", encoding="utf-8")
    for args in (
        ["init", "-q", "-b", "master"],
        ["config", "user.email", "t@example.invalid"],
        ["config", "user.name", "t"],
        ["add", ".gitignore"],
        ["commit", "-q", "-m", "init"],
        ["init", "-q", "--bare", str(tmp_path / "origin.git")],
        ["remote", "add", "origin", str(tmp_path / "origin.git")],
        ["push", "-q", "origin", "master"],
    ):
        done = _git(root, *args)
        assert done.returncode == 0, done.stderr
    git_hooks.install(root)
    return root


@pytest.mark.parametrize("way", WAYS)
def test_an_agent_is_refused_a_commit_or_a_push_to_a_protected_branch(
    repo: Path, way: str
) -> None:
    agent = _agent(repo, way)
    refused = _git(repo, *COMMIT, "x", env=agent)
    assert refused.returncode != 0
    assert "Zero Direct Commits" in refused.stderr
    assert _git(repo, *COMMIT, "x").returncode == 0

    _git(repo, "switch", "-q", "-c", BRANCH)
    assert _git(repo, *COMMIT, "x", env=agent).returncode == 0
    codes = {
        target: _git(repo, "push", "-q", "origin", target, env=agent).returncode
        for target in (
            "HEAD",
            "HEAD:master",
            ":master",
            "HEAD:develop",
            "HEAD:release/1.2",
            "HEAD~1:release/1.2",
        )
    }
    # A missing release line may be created, an existing protected branch never changes.
    assert [target for target, code in codes.items() if code == 0] == [
        "HEAD",
        "HEAD:release/1.2",
    ]


@pytest.mark.parametrize("way", WAYS)
def test_a_protected_branch_moves_only_to_published_commits(repo: Path, way: str) -> None:
    """Whatever the command, Git reports the move of the branch to `reference-transaction`."""
    agent = _agent(repo, way)
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "switch", "-q", "-c", BRANCH)
    (repo / "a").write_text("a", encoding="utf-8")
    _git(repo, "add", "a")
    assert _git(repo, "commit", "-q", "-m", "a", env=agent).returncode == 0
    _git(repo, "switch", "-q", "master")

    for args in (
        ["cherry-pick", BRANCH],
        ["merge", "-q", "--no-ff", "--no-verify", "-m", "x", BRANCH],
        ["merge", "-q", "--ff-only", BRANCH],
        ["update-ref", "refs/heads/master", BRANCH],
    ):
        refused = _git(repo, *args, env=agent)
        assert refused.returncode != 0, args
        assert "Zero Direct Commits" in refused.stderr, args
        assert _git(repo, "rev-parse", "master").stdout.strip() == base, args
        _git(repo, "reset", "-q", "--hard", base)

    # A commit that is already on the remote was accepted there: `git pull` brings it.
    _git(repo, "push", "-q", "origin", f"{BRANCH}:master")
    assert _git(repo, "pull", "-q", "--ff-only", "origin", "master", env=agent).returncode == 0

    # `git fetch` moves the branch before the repository learns that the remote has the commit.
    _git(repo, "reset", "-q", "--hard", base)
    _git(repo, "switch", "-q", BRANCH)
    _git(repo, "update-ref", "-d", "refs/remotes/origin/master")
    fetched = _git(repo, "fetch", "-q", "origin", "master:master", env=agent)
    assert fetched.returncode == 0, fetched.stderr
    assert _git(repo, "pack-refs", "--all", env=agent).returncode == 0


def _stage_a_secret(repo: Path) -> None:
    (repo / "config.py").write_text(f"\nKEY = '{TOKEN}'\n", encoding="utf-8")
    assert _git(repo, "add", "config.py").returncode == 0


def test_an_agent_adds_no_secret_or_signature_and_erases_no_commit_of_others(
    repo: Path, tmp_path: Path
) -> None:
    agent = _agent(repo, ".git/hooks")
    (repo / ".harness/.sandboxes").mkdir()
    _git(repo, "switch", "-q", "-c", BRANCH)
    _stage_a_secret(repo)
    leaked = _git(repo, *COMMIT, "x", env=agent)
    assert leaked.returncode != 0
    assert "config.py, строка 2: `KEY = '<секрет>'`" in leaked.stderr
    _allow(repo, "secret-in-commit", agent)
    assert _git(repo, *COMMIT, "x", env=agent).returncode == 0
    signed = _git(repo, *COMMIT, "fix: x\n\nGenerated by Codex", env=agent)
    assert signed.returncode != 0
    assert "session URL" in signed.stderr
    log = (repo / rule_module("journal").DECISIONS).read_text(encoding="utf-8")
    assert [(line["event"], line["decision"]) for line in map(json.loads, log.splitlines())] == [
        ("pre-commit", "block"),
        ("pre-commit", "warn"),
        ("commit-msg", "allow"),
        ("pre-commit", "allow"),
        ("commit-msg", "block"),
    ]
    assert _git(repo, *COMMIT, "x", env=agent).returncode == 0
    assert _git(repo, "push", "-q", "origin", BRANCH, env=agent).returncode == 0

    other = tmp_path / "other"
    _git(repo, "clone", "-q", "-b", BRANCH, str(tmp_path / "origin.git"), str(other))
    author = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    _git(other, *author, *COMMIT, "theirs")
    assert _git(other, "push", "-q", "origin", BRANCH).returncode == 0
    force = ("push", "-q", "--force", "origin", BRANCH)
    refused = _git(repo, *force, env=agent)
    assert refused.returncode != 0
    assert "git fetch" in refused.stderr
    _allow(repo, "dangerous-git", agent)
    assert _git(repo, *force, env=agent).returncode == 0


def test_a_commit_is_searched_whole_or_not_called_clean(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secrets = rule_module("commit_secrets")
    key = ["-----BEGIN PRIVATE KEY-----", "MIIEvQ" + "Ab1/" * 15, "-----END PRIVATE KEY-----"]
    text = "\n".join([*["some text"] * 9, *key, *["x"] * 9])
    (repo / "a.txt").write_text(text, encoding="utf-8")
    _git(repo, "add", "a.txt")
    monkeypatch.chdir(repo)
    for size in range(10, 120, 10):
        monkeypatch.setattr(secrets, "PART_CHARS", size)
        assert {found.number for found in secrets.search()} == {10}, size
    assert secrets.search(["--git-dir=absent"]) is None


@pytest.mark.skipif(os.name == "nt", reason="a script imitates the stub")
def test_the_stub_of_microsoft_store_is_not_python(repo: Path, tmp_path: Path) -> None:
    store, real, system = (tmp_path / name for name in ("Microsoft/WindowsApps", "real", "system"))
    for name in ("python3", "python"):
        _script(store / name, "exit 49")
    _script(real / "python", f'exec "{sys.executable}" "$@"')
    system.mkdir()
    for name in ("cat", "git", "sed", "sh"):
        (system / name).symlink_to(str(shutil.which(name)))
    _git(repo, "switch", "-q", "-c", BRANCH)
    for folders, code in ((f"{store}:{real}:{system}", 0), (f"{store}:{system}", 1)):
        done = _git(repo, *COMMIT, "x", env={**_agent(repo, ".git/hooks"), "PATH": folders})
        assert done.returncode == code, done.stderr


def test_a_person_confirms_in_the_terminal(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Whoever runs the tests may be an AI, so the person is not a separate process."""
    hook = rule_module("git_hook")
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    answers: list[bool] = []
    terminal = True
    clock = 1_000_000.0
    monkeypatch.chdir(repo)
    monkeypatch.setenv("HARNESS_ONLY_CHECK", "1")
    monkeypatch.setattr(hook, "PROJECT", repo)
    monkeypatch.setattr(rule_module("approvals"), "started_by", lambda env: "")
    monkeypatch.setattr(sys.stderr, "isatty", lambda: terminal, raising=False)
    monkeypatch.setattr(hook, "_confirms", lambda: answers.pop())
    monkeypatch.setattr(hook, "time", type("Clock", (), {"time": staticmethod(lambda: clock)}))

    def code(name: str, updates: str = "", *replies: bool) -> int:
        """Exit code of the hook; the person gives exactly these answers."""
        answers[:] = replies
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(updates.encode())))
        found: int = hook.main(["git_hook.py", name, *(["prepared"] if updates else [])])
        assert not answers
        return found

    push = f"HEAD {head} refs/heads/master {head}\n"
    assert code("pre-commit", "", False) == 1
    assert "отменена" in capsys.readouterr().err
    assert code("pre-commit", "", True) == 0
    # The answer holds for the same branch and the same action for ten minutes.
    assert code("pre-commit") == 0
    assert code("pre-push", push, True) == 0
    clock += 601
    assert code("pre-commit", "", False) == 1

    # Nobody has to be asked about a branch that the remote does not have yet.
    assert code("pre-push", f"HEAD {head} refs/heads/develop {ZERO}\n") == 0
    (repo / ".harness/project.json").write_text("{", encoding="utf-8")
    assert code("pre-commit") == 0
    terminal = False
    (repo / ".harness/project.json").write_text("{}", encoding="utf-8")
    assert code("pre-commit") == 1
    assert "повторите команду в терминале" in capsys.readouterr().err
    _git(repo, "switch", "-q", "--orphan", "main")
    assert code("pre-commit") == 0

    # The answer about a secret holds for the same secret on any branch.
    (repo / ".harness/.sandboxes").mkdir()
    _stage_a_secret(repo)
    terminal = True
    assert code("pre-commit", "", False) == 1
    assert "config.py, строка 2" in capsys.readouterr().err
    assert code("pre-commit", "", True) == 0
    assert code("pre-commit") == 0
    log = (repo / rule_module("journal").DECISIONS).read_text(encoding="utf-8")
    assert [json.loads(line)["human"] for line in log.splitlines()] == ["denied", "allowed"]
    assert TOKEN not in log


def test_the_hooks_of_the_project_still_run(repo: Path) -> None:
    folder = repo / ".git/hooks"
    _script(folder / "commit-msg", "echo own hook >&2; exit 1")
    # The way `pre-commit install` takes over a name.
    (folder / "pre-commit").rename(folder / "pre-commit.legacy")
    _script(folder / "pre-commit", 'exec "$0.legacy" "$@"')
    (folder / "pre-push").write_text(f"{git_hooks.MARK}\nold\n", encoding="utf-8")

    found = git_hooks.install(repo)

    assert found is not None
    assert found.taken == ("commit-msg",)
    assert "commit-msg" in found.gap
    assert [path.name for path in found.stale] == ["pre-push"]
    current = git_hooks.state(repo)
    assert current is not None and not current.stale
    refused = _git(repo, *COMMIT, "x", env=_agent(repo, ".git/hooks"))
    assert "Zero Direct Commits" in refused.stderr
    _git(repo, "switch", "-q", "-c", BRANCH)
    for way in WAYS:
        refused = _git(repo, *COMMIT, "x", env=_agent(repo, way))
        assert refused.returncode != 0, way
        assert "own hook" in refused.stderr, way
    names = {path.name for path in git_hooks.installed(repo)}
    assert names == {*git_hooks.GIT_HOOKS, "pre-commit.legacy"} - {"commit-msg", "pre-commit"}

    # A linked worktree shares the hooks of the main checkout; husky names its own directory.
    _git(repo, "worktree", "add", "-q", str(repo.parent / "linked"), "-b", "x")
    assert git_hooks.state(repo.parent / "linked") is None
    _git(repo, "config", "core.hooksPath", ".husky/_")
    husky = git_hooks.install(repo)
    assert husky is not None and not husky.stale
    assert ".husky/_" in husky.gap
    (repo / ".git/HEAD").unlink()
    broken = git_hooks.state(repo)
    assert broken is not None and "git не ответил" in broken.gap


def test_an_unreadable_project_json_refuses_a_commit(repo: Path) -> None:
    _git(repo, "switch", "-q", "-c", BRANCH)
    (repo / ".harness/project.json").write_text("{", encoding="utf-8")

    refused = _git(repo, *COMMIT, "x", env=_agent(repo))

    assert refused.returncode != 0
    assert "project.json" in refused.stderr


def test_a_foreign_repository_runs_only_its_own_hooks(repo: Path, tmp_path: Path) -> None:
    foreign = tmp_path / "foreign"
    _git(repo, "init", "-q", "-b", "master", str(foreign))
    _script(foreign / ".git/hooks/commit-msg", 'grep -q ok "$1"')
    author = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")

    codes = [
        _git(foreign, *author, *COMMIT, text, env=_agent(repo)).returncode
        for text in ("ok", "bad")
    ]

    assert codes[0] == 0
    assert codes[1] != 0


@pytest.mark.skipif(os.name == "nt", reason="Windows finds a program by `.exe`")
def test_a_call_inside_a_script_is_checked(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hook of the AI sees `make release`, the wrapper sees what the recipe runs."""
    for name in ("gh", "glab"):
        _script(tmp_path / "programs" / name, f'echo "real {name}"')
    session = tmp_path / "session.sh"
    env = _agent(repo, ".git/hooks")
    env["PATH"] = f"{tmp_path / 'programs'}{os.pathsep}{env['PATH']}"
    env["CLAUDE_ENV_FILE"] = str(session)
    for _ in range(2):
        started = subprocess.run(
            ["bash", str(repo / ".claude/hooks/guard.sh"), "claude", "SessionStart"],
            input=payload("claude", "SessionStart", str(repo), None),
            env={**env, "CLAUDE_PROJECT_DIR": str(repo)},
            capture_output=True,
            check=False,
        )
        assert started.returncode == 0, started.stderr
    assert session.read_text(encoding="utf-8").count("export PATH=") == 1

    def run(script: str, cwd: Path = repo) -> subprocess.CompletedProcess[str]:
        command = f". '{session}'; {script}"
        return subprocess.run(
            ["sh", "-c", command], cwd=cwd, env=env, capture_output=True, text=True, check=False
        )

    foreign = tmp_path / "foreign"
    _git(repo, "init", "-q", "-b", "master", str(foreign))
    refused = {
        "gh pr merge 5": "pr-merge",
        "glab mr merge 5": "pr-merge",
        "gh release create v1": "publication",
        "git push --no-verify origin HEAD:master": "direct-commit",
        "git push --force origin HEAD:x": "dangerous-git",
        "git -c core.hooksPath=/dev/null commit --allow-empty -m x": "dangerous-git",
    }
    for script, reason in refused.items():
        done = run(script)
        assert done.returncode == 126, script
        assert f"[{reason}]" in done.stderr, script
        assert "real" not in done.stdout, script
    for script in ("gh pr view 5", "glab mr list", "gh auth git-credential get"):
        assert run(script).stdout.startswith("real"), script
    for script in ("git status", "git push -q origin HEAD:feature/issue-1-x"):
        assert run(script).returncode == 0, script
    # Nobody's rules hold there, and Git answers itself.
    assert run("git push --no-verify nowhere", foreign).returncode not in (0, 126)

    # A person allowed the command of the model: its script does the same without a question.
    _allow(repo, "publication", env)
    assert "real" in run("gh release create v1").stdout
    assert run("gh pr merge 5").returncode == 126

    # Only Claude Code takes the PATH from a hook: the others get it from `harness run`.
    _script(tmp_path / "programs/codex", 'command -v gh; gh "$@"')
    launched = subprocess.run(
        [sys.executable, str(CLI), "run", "codex", "pr", "view", "5"],
        cwd=repo, env=env, capture_output=True, text=True, check=False,
    )
    assert launched.stdout.splitlines() == [f"{repo}/.claude/hooks/wrappers/gh", "real gh"]

    # harness checks its own calls itself, and a person needs no wrapper at all.
    path = {"PATH": f"{repo}/.claude/hooks/wrappers{os.pathsep}/usr/bin"}
    call_programs_directly(path)
    assert path == {"PATH": "/usr/bin"}
    monkeypatch.setenv("PATH", os.environ["PATH"])
    monkeypatch.setattr(rule_module("approvals"), "started_by", lambda env: "")
    assert rule_module("call_guard").main(["gh", "pr", "merge", "5"]) == 0
