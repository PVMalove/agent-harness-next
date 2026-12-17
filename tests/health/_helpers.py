"""Shared helpers for `tests/health/`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from harness.health import project_files

PROJECT_SCHEMA_PATH = (
    Path(project_files.__file__).resolve().parents[1]
    / "project"
    / "project.schema.json"
)

BASE_PROJECT_JSON: dict[str, object] = {
    "language": "ru",
    "base_branch": "master",
    "branch_pattern": "^feature/.+",
    "qa_gate_commands": ["make lint"],
}


def validate_project_with(tmp_path: Path, extra: dict[str, object]) -> list[str]:
    """Write a minimal valid `.harness/project.json` overlaid with `extra` and return problems."""
    path = tmp_path / ".harness" / "project.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**BASE_PROJECT_JSON, **extra}), encoding="utf-8")
    problems: list[str] = []
    project_files.validate_project_json(tmp_path, problems)
    return problems


_FAKE_TOOL_SCRIPT = """
import json, os, subprocess, sys
from pathlib import Path

spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
args = sys.argv[2:]
if spec["glab"] and args[:1] == ["api"]:
    # Like glab 1.120.0: a port in --hostname is rejected before any request, while GITLAB_HOST
    # names the host (with its port) and is recorded as the shell prefix it stands for.
    hostname = args[args.index("--hostname") + 1:][:1] if "--hostname" in args else []
    if hostname and ":" in hostname[0]:
        sys.stderr.write("ERROR Error parsing --hostname: invalid hostname.\\n")
        sys.exit(1)
    if os.environ.get("GITLAB_HOST"):
        args = ["GITLAB_HOST=" + os.environ["GITLAB_HOST"], *args]
with open(spec["log"], "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
key = list(args)
while len(key) >= 2 and key[0] in ("-c", "-C"):
    key = key[2:]
response = spec["responses"].get(" ".join(key))
if response is not None:
    code, out, err = response
    sys.stdout.write(out)
    sys.stderr.write(err)
    sys.exit(code)
if spec["passthrough"]:
    sys.exit(subprocess.run([spec["passthrough"], *args]).returncode)
sys.stderr.write("fake tool: unexpected arguments " + " ".join(args) + "\\n")
sys.exit(2)
"""

Responses = dict[str, tuple[int, str, str]]


def write_fake_tool(
    bin_dir: Path,
    name: str,
    responses: Responses,
    *,
    passthrough: str | None = None,
) -> Path:
    """Create a cross-platform fake CLI executable recording every invocation to a JSONL log."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    log = bin_dir / f"{name}.log"
    spec = bin_dir / f"{name}.json"
    spec.write_text(
        json.dumps(
            {
                "responses": responses,
                "passthrough": passthrough,
                "log": str(log),
                "glab": name == "glab",
            }
        ),
        encoding="utf-8",
    )
    script = bin_dir / f"{name}_fake.py"
    script.write_text(_FAKE_TOOL_SCRIPT, encoding="utf-8")
    if os.name == "nt":
        (bin_dir / f"{name}.cmd").write_text(
            f'@"{sys.executable}" "{script}" "{spec}" %*\r\n', encoding="utf-8"
        )
    else:
        launcher = bin_dir / name
        launcher.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "{spec}" "$@"\n',
            encoding="utf-8",
        )
        launcher.chmod(0o755)
    return log


def read_tool_invocations(log: Path) -> list[list[str]]:
    """Return every logged argv list recorded by `write_fake_tool`."""
    if not log.is_file():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


PROFILE_FLOWS: dict[str, object] = {
    "version": 1,
    "default_flow": "manual",
    "resources": {
        "alpha": {"kind": "skill", "source": {"type": "local", "path": ".harness/skills/alpha"}},
        "style": {"kind": "rule", "source": {"type": "local", "path": ".harness/rules/style.md"}},
    },
    "profiles": {"full": {"resources": ["alpha", "style"]}},
    "flows": {
        "manual": {
            "start": "approve",
            "stages": {
                "approve": {"kind": "gate", "gate": "human-approval", "on": {"approved": "end"}}
            },
        }
    },
}


def make_profile_checkouts(tmp_path: Path) -> tuple[Path, Path]:
    """A main checkout with a `full` resource profile and its linked worktree without a profile.

    The worktree starts like a harness checkout: `.claude/skills` is the full-set link."""
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-b", "main")
    _git(main, "config", "user.name", "Test")
    _git(main, "config", "user.email", "test@example.invalid")
    (main / ".gitignore").write_text("/.harness/\n/.agents/\n/.claude/*\n", encoding="utf-8")
    _git(main, "add", ".")
    _git(main, "commit", "-m", "test: initial fixture")
    _write(main / ".harness/skills/alpha/SKILL.md", "---\nname: alpha\ndescription: Alpha.\n---\nBody.\n")
    _write(main / ".harness/rules/style.md", "# Style\n")
    _write(main / ".harness/flows.json", json.dumps(PROFILE_FLOWS))
    worktree = tmp_path / "user-worktree"
    _git(main, "worktree", "add", "-b", "feature/demo", str(worktree), "main")
    (worktree / ".claude").mkdir()
    os.symlink("../.harness/skills", worktree / ".claude/skills", target_is_directory=True)
    return main.resolve(), worktree.resolve()
