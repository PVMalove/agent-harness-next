"""Unit tests for isolated antigravity_test_author.py and test_author registration."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import textwrap
from pathlib import Path
from unittest import mock

import pytest

from harness.health import antigravity_test_author, isolated_runner, test_author


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(
        ["git", "config", "user.email", "t@example.com"], cwd=repo, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "tests").mkdir()
    (repo / "tests/test_sample.py").write_text(
        "def test_one():\n    assert True\n", encoding="utf-8", newline="\n"
    )
    (repo / ".harness").mkdir()
    (repo / ".harness/project.json").write_text(
        json.dumps(
            {
                "language": "ru",
                "base_branch": "master",
                "branch_pattern": "^feature/issue-[0-9]+-.+",
                "qa_gate_commands": ["pytest -q"],
                "test_paths": ["tests/**"],
                "test_runner": {"command": ["python3", "-m", "pytest", "{test_id}"]},
                "test_author": {
                    "runtime": "antigravity",
                    "model": "gemini-helium-high",
                    "effort": "high",
                },
            }
        ),
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    return repo


def _valid_brief(repo: Path) -> dict[str, object]:
    return {
        "worktree": str(repo),
        "access": "write",
        "allowed_tools": ["Read", "Edit", "Bash", "Agent(test-author)"],
        "write_paths": ["tests/**"],
        "allowed_paths": ["tests/**"],
        "coordinator_approval": {
            "approved_by": "dev",
            "approved_at": "2026-12-24T10:00:00Z",
        },
    }


def _make_fake_agy(tmp_path: Path, payload: object, *, expect_home: str = "") -> Path:
    raw = json.dumps(payload)
    body = textwrap.dedent(
        f"""\
        #!/usr/bin/env python3
        import json, os, sys
        from pathlib import Path
        assert "--dangerously-skip-permissions" not in sys.argv
        assert "--mode" in sys.argv and sys.argv[sys.argv.index("--mode") + 1] == "plan"
        assert "--sandbox" in sys.argv
        assert "--settings" in sys.argv
        assert "--json-schema" in sys.argv
        assert sys.argv[-2:] == ["-p", ""]
        settings = json.loads(Path(sys.argv[sys.argv.index("--settings") + 1]).read_text())
        assert settings["allowNonWorkspaceAccess"] is False
        assert settings["enableTerminalSandbox"] is True
        assert "run_command(*)" in settings["permissions"]["deny"]
        assert "write_file(*)" in settings["permissions"]["deny"]
        assert "edit_file(*)" in settings["permissions"]["deny"]
        if {expect_home!r}:
            assert os.environ.get("HOME") == {expect_home!r}
        sys.stdin.read()
        sys.stdout.write({raw!r})
        """
    )
    if os.name == "nt":
        script_py = tmp_path / "fake-agy.py"
        script_py.write_text(body, encoding="utf-8")
        wrapper = tmp_path / "fake-agy.cmd"
        wrapper.write_text(
            f'@"{sys.executable}" "{script_py}" %*\r\n', encoding="utf-8"
        )
        return wrapper
    script = tmp_path / "fake-agy"
    script.write_text(body, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def test_select_author_and_adapter_for_antigravity() -> None:
    selection = test_author.select_author(
        {
            "test_author": {
                "runtime": "antigravity",
                "model": "gemini-helium-high",
                "effort": "high",
            }
        }
    )
    assert selection["runtime"] == "antigravity"
    assert (
        test_author.adapter_for(selection)
        == ".harness/health/antigravity_test_author.py"
    )
    assert test_author.RUNTIME_BINARIES["antigravity"] == "agy"


def test_preflight_refusal_reasons(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    brief = _valid_brief(repo)

    with mock.patch("shutil.which", return_value=None):
        with pytest.raises(
            antigravity_test_author.AntigravityRefused, match="runtime_unavailable"
        ):
            antigravity_test_author.preflight(repo, brief)

    with mock.patch("shutil.which", return_value="/usr/bin/agy") as which:
        with pytest.raises(
            antigravity_test_author.AntigravityRefused, match="checkout_mismatch"
        ):
            antigravity_test_author.preflight(
                repo, {**brief, "worktree": str(tmp_path / "other")}
            )
        which.assert_called_with("agy")

        with pytest.raises(
            antigravity_test_author.AntigravityRefused,
            match="test_author_config_invalid",
        ):
            antigravity_test_author.preflight(
                repo, {**brief, "coordinator_approval": {}}
            )

        with mock.patch.object(isolated_runner, "probe", return_value="no bwrap"):
            with pytest.raises(
                antigravity_test_author.AntigravityRefused,
                match="isolation_unavailable",
            ):
                antigravity_test_author.preflight(repo, brief)

        with mock.patch.object(isolated_runner, "probe", return_value=None):
            antigravity_test_author.preflight(repo, brief)


@pytest.mark.parametrize("envelope", ["structured_output", "response", "result", "raw"])
def test_run_applies_valid_proposal_and_respects_profile_home(
    envelope: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _init_repo(tmp_path)
    brief = _valid_brief(repo)
    before = (repo / "tests/test_sample.py").read_text(encoding="utf-8")
    after = before + "\ndef test_two():\n    assert 1 == 2\n"
    proposal = {
        "path": "tests/test_sample.py",
        "before": before,
        "after": after,
        "test_id": "tests/test_sample.py::test_two",
    }
    if envelope == "structured_output":
        payload: object = {"structured_output": proposal}
    elif envelope == "response":
        payload = {"response": f"```json\n{json.dumps(proposal)}\n```"}
    elif envelope == "result":
        payload = {"result": json.dumps(proposal)}
    else:
        payload = proposal

    profile_home = str(tmp_path / "agywork-home")
    monkeypatch.setenv("ANTIGRAVITY_CLI_HOME", profile_home)
    fake_agy = _make_fake_agy(tmp_path, payload, expect_home=profile_home)

    fake_outcome = isolated_runner.Outcome(
        test_id="tests/test_sample.py::test_two",
        result="fail",
        reason="test_failed",
        exit_code=1,
    )
    with mock.patch.object(
        isolated_runner, "run_test", return_value=fake_outcome
    ) as run_test:
        code = antigravity_test_author.run(
            repo,
            str(fake_agy),
            {
                "runtime": "antigravity",
                "model": "gemini-helium-high",
                "effort": "high",
            },
            "Add test_two",
            brief=brief,
        )
    assert code == 0
    assert (repo / "tests/test_sample.py").read_text(encoding="utf-8") == after
    run_test.assert_called_once_with(
        repo, "tests/test_sample.py::test_two", readonly_tests=True
    )
    assert '"result":"fail"' in capsys.readouterr().out.replace(" ", "")


def test_run_author_resolves_agy_binary_for_antigravity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path)
    prompt = repo / "prompt.txt"
    prompt.write_text("Add test_two", encoding="utf-8")
    before = (repo / "tests/test_sample.py").read_text(encoding="utf-8")
    after = before + "\ndef test_two():\n    assert True\n"
    proposal = {
        "path": "tests/test_sample.py",
        "before": before,
        "after": after,
        "test_id": "tests/test_sample.py::test_two",
    }
    fake_agy = _make_fake_agy(tmp_path, {"structured_output": proposal})

    def fake_which(name: str) -> str | None:
        return str(fake_agy) if name == "agy" else None

    fake_outcome = isolated_runner.Outcome(
        test_id="tests/test_sample.py::test_two",
        result="passed",
        reason="passed",
        exit_code=0,
    )
    monkeypatch.setattr("shutil.which", fake_which)
    monkeypatch.setattr(isolated_runner, "probe", lambda *_a, **_k: None)
    monkeypatch.setattr(isolated_runner, "run_test", lambda *_a, **_k: fake_outcome)

    code = test_author.main(["run", "--repo", str(repo), "--prompt-file", str(prompt)])
    assert code == 0
    assert (repo / "tests/test_sample.py").read_text(encoding="utf-8") == after


def test_negative_proposals_are_rejected_before_writing_worktree(
    tmp_path: Path,
) -> None:
    repo = _init_repo(tmp_path)
    brief = _valid_brief(repo)
    original = (repo / "tests/test_sample.py").read_text(encoding="utf-8")

    with pytest.raises(
        antigravity_test_author.AntigravityRefused, match="write_outside_test_paths"
    ):
        antigravity_test_author._patch(
            repo,
            {
                "path": "src/app.py",
                "before": "",
                "after": "x = 1\n",
                "test_id": "src/app.py::test_x",
            },
            brief,
        )

    with pytest.raises(
        antigravity_test_author.AntigravityRefused, match="write_outside_test_paths"
    ):
        antigravity_test_author._patch(
            repo,
            {
                "path": "tests/test_sample.py",
                "before": original,
                "after": original + "# x\n",
                "test_id": "tests/test_sample.py::test_one",
            },
            {**brief, "allowed_paths": ["tests/unit/**"]},
        )

    outside = tmp_path / "escape.py"
    outside.write_text("x = 1\n", encoding="utf-8", newline="\n")
    link = repo / "tests/test_link.py"
    link.symlink_to(outside)
    with pytest.raises(
        antigravity_test_author.AntigravityRefused, match="write_outside_test_paths"
    ):
        antigravity_test_author._patch(
            repo,
            {
                "path": "tests/test_link.py",
                "before": "x = 1\n",
                "after": "x = 2\n",
                "test_id": "tests/test_link.py::test_x",
            },
            brief,
        )

    with pytest.raises(
        antigravity_test_author.AntigravityRefused, match="test_proposal_stale"
    ):
        antigravity_test_author._patch(
            repo,
            {
                "path": "tests/test_sample.py",
                "before": "outdated content\n",
                "after": "new content\n",
                "test_id": "tests/test_sample.py::test_one",
            },
            brief,
        )

    huge = "a" * (antigravity_test_author.LIMIT + 10) + "\n"
    with pytest.raises(
        antigravity_test_author.AntigravityRefused, match="test_proposal_invalid"
    ):
        antigravity_test_author._patch(
            repo,
            {
                "path": "tests/test_sample.py",
                "before": original,
                "after": huge,
                "test_id": "tests/test_sample.py::test_one",
            },
            brief,
        )

    assert (repo / "tests/test_sample.py").read_text(encoding="utf-8") == original
