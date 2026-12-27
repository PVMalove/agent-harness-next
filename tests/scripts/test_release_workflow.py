"""[R19] release.yml: publish after pushes to release/** and mark Latest only for the highest version.

The workflow is read as text (no YAML library in the venv). The `run` block of the step with
`id: latest` is executed by bash in a temporary repository whose `origin` is a local bare
repository holding release tags.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"


def _text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def _latest_step_script() -> str:
    lines = _text().splitlines()
    start = next(
        index for index, line in enumerate(lines) if line.strip() == "id: latest"
    )
    run = next(
        index for index in range(start, len(lines)) if lines[index].strip() == "run: |"
    )
    indent = len(lines[run]) - len(lines[run].lstrip()) + 2
    body: list[str] = []
    for line in lines[run + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) < indent:
            break
        body.append(line[indent:])
    return "\n".join(body) + "\n"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=CI", "-c", "user.email=ci@example.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture()
def clone(tmp_path: Path) -> Path:
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", str(origin))
    work.mkdir()
    _git(work, "init", "-q", "-b", "master")
    (work / "README.md").write_text("demo\n", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "init")
    for tag in ("v2.2.3", "v2.3.0", "v2.10.0-rc1", "vnext"):
        _git(work, "tag", tag)
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-q", "origin", "master", "--tags")
    return work


def _latest(clone: Path, tag: str) -> str:
    output = clone / "github_output"
    output.write_text("", encoding="utf-8")
    env = {**os.environ, "RELEASE_TAG": tag, "GITHUB_OUTPUT": str(output)}
    result = subprocess.run(
        [shutil.which("bash") or "bash", "-e", "-c", _latest_step_script()],
        cwd=clone,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    values = dict(
        line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines()
    )
    return values["latest"]


def test_an_older_line_release_after_a_newer_one_is_not_latest(clone: Path) -> None:
    assert _latest(clone, "v2.2.4") == "false"


def test_the_highest_version_is_latest(clone: Path) -> None:
    assert _latest(clone, "v2.3.1") == "true"
    assert _latest(clone, "v2.10.0") == "true"


def test_workflow_runs_on_release_branches_and_passes_latest_to_gh() -> None:
    text = _text()
    branches = re.search(r"(?m)^\s+branches:\s*\[(?P<items>[^\]]*)\]", text)
    assert branches is not None
    assert "'release/**'" in branches["items"]
    assert "master" in branches["items"]
    assert "latest: ${{ steps.latest.outputs.latest }}" in text
    assert "RELEASE_LATEST: ${{ needs.preflight.outputs.latest }}" in text
    create = text[text.index("gh release create") :]
    assert '--latest="$RELEASE_LATEST"' in create
