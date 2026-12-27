"""Fail-closed startup guard tests for frontend-developer and Modern Web Guidance (#1172)."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import subprocess
import tarfile
from pathlib import Path
from unittest.mock import patch

import pytest

from harness.adapters import (
    antigravity_worker,
    claude_worker,
    codex_worker,
    gemini_worker,
    modern_web_guidance as mwg,
    skill_session,
    worktree_profile_lock as profile_lock,
)
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow import delivery


def _make_pin_and_tarball(tmp_path: Path) -> tuple[Path, dict[str, object]]:
    tgz = tmp_path / "mwg-1.0.5.tgz"
    lic = b"Apache License 2.0 fixture\n"
    notices = b"Third-party notices fixture\n"
    entry = (
        'const args = process.argv.slice(2);\n'
        'if (args[0] === "--version") { console.log("1.0.5"); process.exit(0); }\n'
        'console.log(JSON.stringify({ version: "1.0.5", args }));\n'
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
    return tgz, pin


def _install_skill(worktree: Path, root: str = ".claude/skills") -> Path:
    skill = worktree / root / "modern-web-guidance" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text("---\nname: modern-web-guidance\n---\n", encoding="utf-8")
    return skill


def _init_git_worktree(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "master", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test"], check=True)
    (path / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "README.md"], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "init"], check=True)


def test_require_worker_ready_skips_non_mwg_dispatch(tmp_path: Path) -> None:
    assert (
        mwg.require_worker_ready(tmp_path / "repo", tmp_path / "wt", {"role": "developer"})
        is None
    )


def test_require_worker_ready_fails_when_skill_missing_or_flow_resource_absent(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    wt = tmp_path / "wt"
    repo.mkdir()
    wt.mkdir()
    tgz, pin = _make_pin_and_tarball(tmp_path)
    mwg.prepare_cli(repo, tarball_path=tgz, pin=pin)

    with pytest.raises(mwg.ModernWebGuidanceError, match="SKILL.md"):
        mwg.require_worker_ready(repo, wt, {"role": "frontend-developer"}, pin=pin)

    _install_skill(wt, ".agents/skills")
    with pytest.raises(mwg.ModernWebGuidanceError, match="skill:modern-web-guidance"):
        mwg.require_worker_ready(
            repo,
            wt,
            {"role": "frontend-developer", "flow_stage": {"required_resources": []}},
            pin=pin,
        )

    installed = mwg.require_worker_ready(
        repo,
        wt,
        {
            "role": "frontend-developer",
            "flow_stage": {"required_resources": ["skill:modern-web-guidance"]},
        },
        pin=pin,
    )
    assert installed is not None
    assert installed.version == "1.0.5"


def test_require_worker_ready_fails_when_cli_missing_or_tampered(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    wt = tmp_path / "wt"
    repo.mkdir()
    wt.mkdir()
    _install_skill(wt)
    _, pin = _make_pin_and_tarball(tmp_path)

    with pytest.raises(mwg.ModernWebGuidanceError) as missing_exc:
        mwg.require_worker_ready(repo, wt, {"role": "frontend-developer"}, pin=pin)
    assert "not prepared" in missing_exc.value.message
    assert "prepare --repo" in missing_exc.value.remedy


@pytest.mark.parametrize(
    ("adapter", "extra_args"),
    [
        (claude_worker, {"claude_bin": "claude"}),
        (codex_worker, {"codex_bin": "codex", "network_access": "disabled"}),
        (gemini_worker, {"gemini_bin": "gemini"}),
        (antigravity_worker, {"agy_bin": "agy", "sandbox": False}),
    ],
)
def test_all_four_adapters_fail_closed_in_dry_run_without_skill_or_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, adapter: object, extra_args: dict[str, object]
) -> None:
    repo = tmp_path / "repo"
    wt = tmp_path / "wt"
    repo.mkdir()
    inbox = repo / ".harness/.sandboxes/scratch/inbox"
    inbox.mkdir(parents=True)
    _init_git_worktree(wt)

    brief = {
        "dispatch_id": "dispatch-fe-guard",
        "role": "frontend-developer",
        "access": "write",
        "resolved_model": "test-model",
        "allowed_tools": ["Read", "Bash", "Edit", "Write"],
        "report_staging_path": str(inbox / "dispatch-fe-guard.json"),
        "context_package_id": "context-package-1",
        "liveness": {"heartbeat_every_seconds": 300},
        "resolved_transport": "external",
        "purpose": "work",
    }
    brief_path = tmp_path / "brief.json"
    brief_path.write_text(json.dumps(brief), encoding="utf-8")

    args = argparse.Namespace(
        repo=str(repo),
        brief=str(brief_path),
        extra_prompt_file=None,
        dry_run=True,
        **extra_args,
    )
    monkeypatch.chdir(wt)
    with pytest.raises(mwg.ModernWebGuidanceError, match="SKILL.md"):
        adapter.start(args)  # type: ignore[attr-defined]


def test_skill_session_missing_required_resource_names_profile(tmp_path: Path) -> None:
    main = tmp_path / "main"
    wt = tmp_path / "wt"
    main.mkdir()
    _init_git_worktree(wt)
    git_dir = profile_lock.git_dir(wt)
    assert git_dir is not None

    snapshot_id = "a" * 64
    snap_root = main / profile_lock.SNAPSHOTS_REL / snapshot_id
    snap_root.mkdir(parents=True)
    provenance_path = snap_root / profile_lock.PROVENANCE_NAME
    provenance_path.write_text(
        json.dumps({"schema": profile_lock.SCHEMA, "snapshot_id": snapshot_id, "resources": []}),
        encoding="utf-8",
    )
    manifest_path = git_dir / profile_lock.MANIFEST_NAME
    manifest_path.write_text(
        json.dumps(
            {
                "schema": profile_lock.SCHEMA,
                "profile": "frontend-minimal",
                "snapshot": snapshot_id,
                "links": {},
            }
        ),
        encoding="utf-8",
    )

    with (
        patch.object(profile_lock, "verify_snapshot", return_value=[]),
        pytest.raises(skill_session.SkillSessionError, match="frontend-minimal"),
    ):
        skill_session.require_profile_settled(
            main,
            wt,
            role_profile=False,
            expected_flow_stage={
                "profile": "frontend-minimal",
                "snapshot": snapshot_id,
                "required_resources": ["skill:modern-web-guidance"],
            },
        )


def test_delivery_reserve_handoff_refuses_before_marking_dispatched(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    wt = tmp_path / "wt"
    repo.mkdir()
    _init_git_worktree(wt)
    root = repo / ".harness/orchestration/state"
    root.mkdir(parents=True)
    dispatch = {
        "dispatch_id": "dispatch-fe-send",
        "batch_id": "batch-fe-1",
        "role": "frontend-developer",
        "access": "write",
        "worktree": str(wt),
        "branch": "master",
        "resolved_runtime": "claude",
        "resolved_transport": "external",
        "allowed_tools": ["Read", "Bash", "Edit", "Write"],
        "write_paths": ["**"],
    }
    batch = {
        "batch_id": "batch-fe-1",
        "state": "active",
        "dispatches": [
            {"dispatch_id": "dispatch-fe-send", "state": "approved"}
        ],
    }
    status = {"dispatch_id": "dispatch-fe-send", "state": "approved"}
    mark_called = False

    def fail_if_marked(*_args: object, **_kwargs: object) -> None:
        nonlocal mark_called
        mark_called = True

    with (
        patch.object(delivery, "_validated_dispatch", return_value=(dispatch, batch)),
        patch.object(
            delivery,
            "_select_checkout",
            return_value={"worktree": str(wt), "head_commit": "0" * 40},
        ),
        patch.object(delivery, "_load_dispatch_status", return_value=status),
        patch.object(delivery, "require_committable_worktree"),
        patch.object(delivery, "_mark_dispatched", side_effect=fail_if_marked),
        patch.object(delivery, "_unsent_entry", return_value=batch["dispatches"][0]),
        pytest.raises(CoordinatorError, match="not prepared"),
    ):
        delivery._reserve_handoff(
            argparse.Namespace(dispatch="dispatch-fe-send"),
            repo,
            root,
            object(),  # type: ignore[arg-type]
            "external",
            None,
        )
    assert mark_called is False
