"""Shared Git test helpers eliminating duplicate `_git` / `_commit` boilerplate."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path


def run_git(repo: Path, *args: str, timeout: float = 30.0) -> str:
    """Run one bounded Git command in `repo` and return stripped stdout."""
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return done.stdout.strip()


def init_git_repo(parent: Path, name: str = "repo") -> Path:
    """Create a fresh empty Git repository under `parent / name`."""
    repo = parent / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def legacy_test_names(root: Path, commit: str, path: str) -> list[str] | None:
    """List top-level `def test_*` names of `path` at `commit`, or None when commit is absent."""
    shown = subprocess.run(
        ["git", "show", f"{commit}:{path}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if shown.returncode != 0:
        return None
    return [
        line.split("(")[0].removeprefix("def ")
        for line in shown.stdout.splitlines()
        if line.startswith("def test_")
    ]


def commit_file(
    repo: Path,
    name: str,
    *,
    content: str | None = None,
    message: str | None = None,
) -> str:
    """Write `name` inside `repo`, stage it, commit with test identity, and return HEAD SHA."""
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"{name}\n" if content is None else content, encoding="utf-8")
    run_git(repo, "add", name)
    run_git(
        repo,
        "-c",
        "user.name=Harness Test",
        "-c",
        "user.email=harness-test@example.invalid",
        "commit",
        "-q",
        "-m",
        name if message is None else message,
    )
    return run_git(repo, "rev-parse", "HEAD")


def write_files(repo: Path, files: Mapping[str, str]) -> None:
    """Write every `(relative_path, content)` entry under `repo` with UTF-8 LF endings."""
    for name, content in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")


def init_configured_repo(
    repo: Path,
    *,
    name: str = "Harness Test",
    email: str = "harness-test@example.invalid",
) -> Path:
    """Initialise `repo` as a Git repository with deterministic test author config."""
    repo.mkdir(parents=True, exist_ok=True)
    run_git(repo, "init", "-q")
    run_git(repo, "config", "user.name", name)
    run_git(repo, "config", "user.email", email)
    return repo


def commit_files(
    repo: Path,
    files: Mapping[str, str],
    *,
    message: str = "fixture",
    init: bool = True,
) -> str:
    """Write `files` into `repo` (initialising git if `init`), commit all, and return HEAD SHA."""
    if init:
        init_configured_repo(repo)
    write_files(repo, files)
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-qm", message)
    return run_git(repo, "rev-parse", "HEAD")
