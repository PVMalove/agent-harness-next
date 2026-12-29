"""Git itself refuses a commit or a push to a protected branch in an agent session."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parents[2] / "harness" / "project"
BRANCH = "feature/issue-1-x"


def _human() -> dict[str, str]:
    """The environment of a person: no Git settings of an agent session."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}


def _agent() -> dict[str, str]:
    """The environment that the settings template gives to every command of an agent."""
    template = json.loads(
        (TEMPLATES / "settings.local.json.tmpl").read_text(encoding="utf-8")
    )
    return {**_human(), **template["env"]}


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

    refused = _git(repo, *commit, env=_agent())
    assert refused.returncode != 0
    assert "Zero Direct Commits" in refused.stderr
    assert _git(repo, *commit).returncode == 0

    _git(repo, "switch", "-q", "-c", BRANCH)
    assert _git(repo, *commit, env=_agent()).returncode == 0
    codes = {
        target: _git(repo, "push", "-q", "origin", target, env=_agent()).returncode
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

    refused = _git(repo, "commit", "--allow-empty", "-m", "x", env=_agent())

    assert refused.returncode != 0
    assert "own hook" in refused.stderr
