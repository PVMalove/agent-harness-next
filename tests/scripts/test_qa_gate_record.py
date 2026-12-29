"""The record hook writes the qa-gate marker where the only Python interpreter is ``python3``."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = (
    Path(__file__).resolve().parents[2]
    / "harness"
    / "project"
    / "hooks"
    / "record-qa-gate-pass.sh"
)


def git(cwd: Path, *args: str) -> str:
    """Run Git in ``cwd`` and return its stdout."""
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def python3_only_path(tmp_path: Path) -> str:
    """A PATH that offers ``python3`` and the tools the hook needs, but no ``python``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").symlink_to(sys.executable)
    for tool in ("git", "dirname"):
        found = shutil.which(tool)
        assert found, f"{tool} is required by the hook"
        (bin_dir / tool).symlink_to(found)
    return str(bin_dir)


@pytest.mark.fmea
@pytest.mark.skipif(
    sys.platform == "win32",
    reason="symlinking a venv python.exe without pyvenv.cfg fails on Windows (exit 106)",
)
def test_record_hook_writes_the_marker_when_path_offers_only_python3(
    tmp_path: Path,
) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    git(checkout, "init", "-q", "-b", "main")
    git(checkout, "config", "user.email", "t@example.com")
    git(checkout, "config", "user.name", "t")
    (checkout / ".gitignore").write_text(".claude/\n")
    git(checkout, "add", ".")
    git(checkout, "commit", "-q", "-m", "init")
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    env["PATH"] = python3_only_path(tmp_path)

    result = subprocess.run(
        [shutil.which("bash") or "/bin/bash", str(HOOK)],
        cwd=checkout,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 0, result.stderr
    marker = checkout / ".claude" / ".qa-gate" / "passed"
    assert marker.is_file()
    assert marker.read_text(encoding="utf-8").startswith(
        git(checkout, "rev-parse", "HEAD")
    )


@pytest.mark.parametrize(
    "hook", ["record-qa-gate-pass.sh", "require-qa-gate.sh", "mark-qa-gate-passed.sh"]
)
def test_qa_gate_hook_blocks_with_a_message_when_path_offers_no_python(
    tmp_path: Path, hook: str
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("git", "dirname"):
        found = shutil.which(tool)
        assert found, f"{tool} is required by the hook"
        (bin_dir / tool).symlink_to(found)
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    env["PATH"] = str(bin_dir)

    result = subprocess.run(
        [shutil.which("bash") or "/bin/bash", str(HOOK.parent / hook)],
        cwd=tmp_path,
        env=env,
        input="{}",
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 2, result.stderr
    assert "Python 3.9+ не найден" in result.stderr
