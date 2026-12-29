"""Git itself refuses a commit or a push to a protected branch in an agent session."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.health.hook_settings import render_settings

TEMPLATES = Path(__file__).resolve().parents[2] / "harness" / "project"
BRANCH = "feature/issue-1-x"


def _human() -> dict[str, str]:
    """The environment of a person: no Git settings of an agent session."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}


def _agent(project: Path) -> dict[str, str]:
    """The environment that the installed settings give to every command of an agent."""
    template = (TEMPLATES / "settings.local.json.tmpl").read_bytes()
    return {**_human(), **json.loads(render_settings(template, project))["env"]}


def _git(
    repo: Path, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        env=env or _human(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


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
    return root


def test_only_an_agent_is_refused_a_commit_or_a_push_to_a_protected_branch(
    repo: Path,
) -> None:
    commit = ("commit", "-q", "--allow-empty", "-m", "x")

    refused = _git(repo, *commit, env=_agent(repo))
    assert refused.returncode != 0
    assert "Zero Direct Commits" in refused.stderr
    assert _git(repo, *commit).returncode == 0

    _git(repo, "switch", "-q", "-c", BRANCH)
    assert _git(repo, *commit, env=_agent(repo)).returncode == 0
    codes = {
        target: _git(repo, "push", "-q", "origin", target, env=_agent(repo)).returncode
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


def test_the_hook_of_the_project_still_runs(repo: Path) -> None:
    _git(repo, "switch", "-q", "-c", BRANCH)
    own = repo / ".git/hooks/pre-commit"
    own.parent.mkdir(exist_ok=True)
    own.write_text("#!/bin/sh\necho own hook >&2\nexit 1\n", encoding="utf-8")
    own.chmod(0o755)

    refused = _git(repo, "commit", "--allow-empty", "-m", "x", env=_agent(repo))

    assert refused.returncode != 0
    assert "own hook" in refused.stderr


def test_a_protected_branch_moves_only_to_published_commits(repo: Path) -> None:
    """Whatever the command, Git reports the move of the branch to `reference-transaction`."""
    agent = _agent(repo)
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
    assert _git(repo, "pack-refs", "--all", env=agent).returncode == 0


def test_an_unreadable_project_json_refuses_a_commit(repo: Path) -> None:
    _git(repo, "switch", "-q", "-c", BRANCH)
    (repo / ".harness/project.json").write_text("{", encoding="utf-8")

    refused = _git(repo, "commit", "--allow-empty", "-m", "x", env=_agent(repo))

    assert refused.returncode != 0
    assert "project.json" in refused.stderr


def test_a_foreign_repository_runs_only_its_own_hooks(repo: Path, tmp_path: Path) -> None:
    foreign = tmp_path / "foreign"
    own = foreign / ".git/hooks/commit-msg"
    _git(repo, "init", "-q", "-b", "master", str(foreign))
    own.parent.mkdir(exist_ok=True)
    own.write_text('#!/bin/sh\ngrep -q ok "$1"\n', encoding="utf-8")
    own.chmod(0o755)
    author = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")

    codes = [
        _git(foreign, *author, "commit", "--allow-empty", "-m", text, env=_agent(repo)).returncode
        for text in ("ok", "bad")
    ]

    assert codes[0] == 0
    assert codes[1] != 0
