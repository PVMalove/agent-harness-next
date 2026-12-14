"""Regression tests for Wave 1 Block 1 security hooks and scripts (#1492)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRANCH_HOOK = ROOT / "harness" / "project" / "hooks" / "check-branch-name.sh"
BUILD_REGISTRY = ROOT / "scripts" / "build_registry.py"
SESSION_START = ROOT / "scripts" / "cloud" / "session-start.sh"


def _run_branch_hook(
    payload: str,
    *,
    env_extra: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"CLAUDE_PROJECT_DIR", "GEMINI_PROJECT_DIR", "HARNESS_HOOK_ENVELOPE"}
    }
    env["HARNESS_HOOK_ENVELOPE"] = "1"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        ["bash", str(BRANCH_HOOK)],
        input=payload,
        text=True,
        capture_output=True,
        env=env,
        cwd=cwd,
        check=False,
    )


def test_check_branch_name_fails_closed_on_invalid_json(tmp_path: Path) -> None:
    result = _run_branch_hook("{not valid json", env_extra={"CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert result.returncode == 2
    assert "[branch-name]" in result.stderr


def test_check_branch_name_fails_closed_on_malformed_project_json(tmp_path: Path) -> None:
    harness_dir = tmp_path / ".harness"
    harness_dir.mkdir()
    (harness_dir / "project.json").write_text("{broken json", encoding="utf-8")

    payload = json.dumps({"tool_input": {"command": "git checkout -b feature/issue-1-ok"}})
    result = _run_branch_hook(payload, env_extra={"CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert result.returncode == 2
    assert "[branch-name]" in result.stderr


def test_check_branch_name_fails_closed_on_unbalanced_quotes_in_git_checkout(
    tmp_path: Path,
) -> None:
    payload = json.dumps({"tool_input": {"command": "git checkout -b 'unterminated"}})
    result = _run_branch_hook(payload, env_extra={"CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert result.returncode == 2
    assert "[branch-name]" in result.stderr


def test_check_branch_name_allows_unrelated_command_with_unbalanced_quote(
    tmp_path: Path,
) -> None:
    payload = json.dumps({"tool_input": {"command": "cat <<EOF\ndon't panic\nEOF"}})
    result = _run_branch_hook(payload, env_extra={"CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert result.returncode == 0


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


def test_build_registry_metadata_parses_yaml_block_scalars(tmp_path: Path) -> None:
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text(
        "---\n"
        "name: demo-skill\n"
        "description: >\n"
        "  First line of description\n"
        "  and second line.\n"
        "---\n"
        "# Body\n",
        encoding="utf-8",
    )
    spec = importlib.util.spec_from_file_location("build_registry_mod", BUILD_REGISTRY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    name, description = module.metadata(skill_md)
    assert name == "demo-skill"
    assert description == "First line of description and second line."


def test_session_start_selects_python3_when_version_is_314(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_py = fake_bin / "python3"
    fake_py.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ]; then exit 0; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    fake_py.chmod(0o755)
    fake_repo = tmp_path / "repo"
    (fake_repo / ".harness" / ".venv" / "bin").mkdir(parents=True)
    (fake_repo / ".harness" / "harness.lock").write_text("{}", encoding="utf-8")
    fake_venv_py = fake_repo / ".harness" / ".venv" / "bin" / "python"
    fake_venv_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_venv_py.chmod(0o755)

    marker_home = tmp_path / "home"
    marker_home.mkdir()
    env = {
        "PATH": f"{fake_bin}:/usr/bin:/bin",
        "HOME": str(marker_home),
        "CLAUDE_CODE_REMOTE": "true",
        "CLAUDE_PROJECT_DIR": str(fake_repo),
    }
    # Ensure python3.12 / python3.13 aren't picked ahead of fake python3 by checking
    # that the script accepts python3 on a PATH containing only fake_bin + coreutils.
    # Symlink needed coreutils (`date`, `dirname`, `mkdir`, `cp`) into fake_bin so
    # host python3.12/3.13 in /usr/bin cannot mask the test.
    for tool in ("date", "dirname", "mkdir", "cp", "sh", "bash"):
        for directory in ("/usr/bin", "/bin"):
            candidate = Path(directory) / tool
            if candidate.exists():
                (fake_bin / tool).symlink_to(candidate)
                break
    env["PATH"] = str(fake_bin)

    result = subprocess.run(
        ["bash", str(SESSION_START)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert (marker_home / ".harness-setup-ok").is_file(), (
        f"session-start skipped python3: stderr={result.stderr!r}"
    )
