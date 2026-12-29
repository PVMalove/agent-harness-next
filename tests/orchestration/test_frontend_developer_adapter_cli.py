"""Tests verifying adapters invoke the pinned Modern Web Guidance CLI, never npx/@latest (#1172)."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import tarfile
from pathlib import Path

import pytest

from harness.adapters import claude_worker, modern_web_guidance as mwg, worker_common
from harness.orchestration.adapters import base as observable_base


def _prepare_fixture_repo(tmp_path: Path) -> tuple[Path, mwg.InstalledCli]:
    repo = tmp_path / "repo"
    repo.mkdir()
    tgz = tmp_path / "mwg-1.0.5.tgz"
    lic = b"Apache License 2.0 fixture\n"
    notices = b"Third-party notices fixture\n"
    entry = (
        'const args = process.argv.slice(2);\n'
        'if (args[0] === "--version") { console.log("1.0.5"); process.exit(0); }\n'
        'console.log(JSON.stringify({ source: "pinned-fixture", version: "1.0.5", args }));\n'
    ).encode("utf-8")
    pkg = json.dumps(
        {
            "name": "modern-web-guidance",
            "version": "1.0.5",
            "engines": {"node": ">=22.0.0"},
        }
    ).encode("utf-8")

    with tarfile.open(tgz, "w:gz") as tf:
        for rel, content in (
            ("package/package.json", pkg),
            ("package/LICENSE", lic),
            ("package/THIRD_PARTY_NOTICES", notices),
            ("package/skills/modern-web-guidance/modern-web.mjs", entry),
        ):
            info = tarfile.TarInfo(rel)
            info.size = len(content)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(content))

    raw = tgz.read_bytes()
    pin: dict[str, object] = {
        "schema_version": 1,
        "id": "modern-web-guidance",
        "license": "Apache-2.0",
        "license_sha256": hashlib.sha256(lic).hexdigest(),
        "notices_sha256": hashlib.sha256(notices).hexdigest(),
        "git": {
            "url": "https://github.com/GoogleChrome/modern-web-guidance",
            "commit": "f86bda736bdb4cf7391e097b74adb0c2c8b700d0",
            "source_ref": "refs/tags/v1.0.5",
            "path": "skills/modern-web-guidance",
            "skill_sha256": "a" * 64,
        },
        "cli": {
            "package": "modern-web-guidance",
            "version": "1.0.5",
            "tarball_url": "https://registry.npmjs.org/modern-web-guidance/-/modern-web-guidance-1.0.5.tgz",
            "integrity": "sha512-"
            + base64.b64encode(hashlib.sha512(raw).digest()).decode("ascii"),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "shasum": hashlib.sha1(raw).hexdigest(),
            "entrypoint": "package/skills/modern-web-guidance/modern-web.mjs",
            "entrypoint_sha256": hashlib.sha256(entry).hexdigest(),
            "license_path": "package/LICENSE",
            "notices_path": "package/THIRD_PARTY_NOTICES",
            "min_node_major": 22,
        },
    }
    installed = mwg.prepare_cli(repo, tarball_path=tgz, pin=pin)
    return repo, installed


def _frontend_brief(repo: Path, worktree: Path) -> dict[str, object]:
    return {
        "dispatch_id": "dispatch-fe-1",
        "role": "frontend-developer",
        "resolved_model": "claude-sonnet-5-5",
        "allowed_tools": ["Read", "Bash", "Edit", "Write"],
        "report_staging_path": str(repo / ".harness/.sandboxes/scratch/inbox/dispatch-fe-1.json"),
        "context_package_id": "context-package-1",
        "liveness": {"heartbeat_every_seconds": 300},
        "resolved_transport": "external",
        "purpose": "work",
        "worktree": str(worktree),
        "snapshot_commit": "0" * 40,
    }


def test_requires_mwg_matches_role_or_flow_resource() -> None:
    assert mwg.requires_mwg({"role": "frontend-developer"}) is True
    assert (
        mwg.requires_mwg(
            {
                "role": "developer",
                "flow_stage": {"required_resources": ["skill:modern-web-guidance"]},
            }
        )
        is True
    )
    assert mwg.requires_mwg({"role": "developer"}) is False


def test_prompts_include_pinned_cli_instruction_and_forbid_latest(tmp_path: Path) -> None:
    # The prompt needs only the paths and the version: no Node.js process, no installation.
    repo = tmp_path / "repo"
    repo.mkdir()
    root = repo / "cli"
    installed = mwg.InstalledCli(
        root=root,
        package_dir=root / "package",
        entrypoint=root / "package/modern-web.mjs",
        bin_dir=root / "bin",
        wrapper=root / "bin/modern-web-guidance",
        version="1.0.5",
        pin_sha256="0" * 64,
        provenance={},
    )
    worktree = tmp_path / "wt"
    worktree.mkdir()
    brief = _frontend_brief(repo, worktree)
    brief_path = tmp_path / "brief.json"
    brief_path.write_text(json.dumps(brief), encoding="utf-8")

    common_prompt = worker_common.build_worker_prompt(
        brief, brief_path, repo, worktree, "0" * 40, mwg_cli=installed  # type: ignore[arg-type]
    )
    claude_prompt = claude_worker.build_prompt(
        brief, brief_path, repo, worktree, "0" * 40, mwg_cli=installed  # type: ignore[arg-type]
    )
    args = argparse.Namespace(
        repo=str(repo),
        brief=str(brief_path),
        endpoint="https://example.invalid",
        state_dir=None,
    )
    base_prompt = observable_base.build_worker_prompt(
        args,
        brief,
        adapter_file=Path(__file__),
        shell_tool="Bash",
        mwg_cli=installed,
    )

    for prompt in (common_prompt, claude_prompt, base_prompt):
        assert str(installed.wrapper) in prompt
        assert "$HARNESS_MWG_CLI" in prompt
        assert "1.0.5" in prompt
        assert "Never run npx modern-web-guidance@latest" in prompt


def test_cli_environment_invokes_pinned_cli_without_calling_npx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, installed = _prepare_fixture_repo(tmp_path)
    stub_dir = tmp_path / "stub-bin"
    stub_dir.mkdir()
    npx_marker = tmp_path / "npx-called"
    npx_stub = stub_dir / "npx"
    npx_stub.write_text(
        f'#!/bin/sh\necho called > "{npx_marker}"\nexit 99\n',
        encoding="utf-8",
    )
    os.chmod(npx_stub, stat.S_IRWXU)
    orig_path = f"{stub_dir}{os.pathsep}{os.environ.get('PATH', '')}"
    monkeypatch.setenv("PATH", orig_path)

    with mwg.cli_environment(installed):
        assert os.environ[mwg.CLI_ENV_VAR] == str(installed.wrapper)
        assert os.environ[mwg.VERSION_ENV_VAR] == "1.0.5"
        assert os.environ[mwg.ENTRYPOINT_ENV_VAR] == str(installed.entrypoint)

        resolved_wrapper = shutil.which("modern-web-guidance")
        assert resolved_wrapper is not None
        assert Path(resolved_wrapper).resolve() == installed.wrapper.resolve()
        res_wrapper = subprocess.run(
            [resolved_wrapper, "search", "dialog"],
            capture_output=True,
            text=True,
            check=False,
        )
        res_env = subprocess.run(
            [os.environ[mwg.CLI_ENV_VAR], "--version"],
            capture_output=True,
            text=True,
            check=False,
        )

    assert res_wrapper.returncode == 0
    assert json.loads(res_wrapper.stdout) == {
        "source": "pinned-fixture",
        "version": "1.0.5",
        "args": ["search", "dialog"],
    }
    assert res_env.returncode == 0
    assert res_env.stdout.strip() == "1.0.5"
    assert not npx_marker.exists()
    assert os.environ.get(mwg.CLI_ENV_VAR) is None
    assert os.environ["PATH"] == orig_path
