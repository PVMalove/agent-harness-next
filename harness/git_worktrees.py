"""Shared safe Git execution and registered worktree discovery helpers.

Used by ``harness.cleanup`` and ``harness.branch_delete`` without cross-importing private
symbols between feature modules.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Protocol


class GitRunner(Protocol):
    def __call__(
        self, repo: Path, *arguments: str
    ) -> subprocess.CompletedProcess[str]: ...


# Bound of each local git call; generous because `git worktree remove` deletes a whole checkout.
GIT_TIMEOUT_SECONDS = 300


def git_run(
    repo: Path,
    *arguments: str,
    timeout: int = GIT_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[str]:
    """Run a local Git command in ``repo`` without raising on missing git or timeout.

    Any launch error or timeout becomes a failed ``CompletedProcess`` with the reason in
    ``stderr`` so callers treat Git state as unknown and never perform destructive actions.
    """
    checkout = repo.resolve()
    argv = ["git", "-c", f"safe.directory={checkout}", "-C", str(checkout), *arguments]
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(argv, 1, "", f"git unavailable: {exc}")


def registered_worktrees(
    repo: Path,
    *,
    runner: GitRunner = git_run,
) -> dict[Path, str | None] | None:
    """Return registered Git worktrees mapped to their checked-out branch name (or None)."""
    result = runner(repo, "worktree", "list", "--porcelain")
    if result.returncode != 0:
        return None
    entries: dict[Path, str | None] = {}
    path: Path | None = None
    branch: str | None = None
    for line in [*result.stdout.splitlines(), ""]:
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree ")).resolve()
        elif line.startswith("branch refs/heads/"):
            branch = line.removeprefix("branch refs/heads/")
        elif not line and path is not None:
            entries[path] = branch
            path, branch = None, None
    return entries
