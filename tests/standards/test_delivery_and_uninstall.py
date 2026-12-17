"""Tests for standards CLI, local overlay lock, update, cleanup, and uninstall."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

from harness.cleanup import apply_cleanup, plan_cleanup
from harness.standards import load_config, validate_standards
from harness.uninstall import CONFIRM_WORD, apply_uninstall, plan_uninstall

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "harness" / "bin" / "harness.py"


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return result.stdout.strip()


def _init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Test")
    _git(path, "config", "user.email", "test@example.invalid")
    (path / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    _git(path, "add", ".gitignore")
    _git(path, "commit", "-m", "test: initial fixture")
    return path


def _run_harness(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    from harness.bin import harness as cli

    stdout, stderr = io.StringIO(), io.StringIO()
    prev_cwd = Path.cwd()
    try:
        if cwd is not None:
            os.chdir(cwd)
        with (
            mock.patch.object(sys, "argv", [str(CLI), *args]),
            mock.patch.object(sys, "stdin", io.StringIO()),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            try:
                code = cli.main()
            except SystemExit as exc:
                code = int(exc.code or 0)
    finally:
        if cwd is not None:
            os.chdir(prev_cwd)
    return subprocess.CompletedProcess(
        [str(CLI), *args], code, stdout.getvalue(), stderr.getvalue()
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _local_extend_text(base_sha: str, *, inline: bool = False) -> str:
    if inline:
        overrides = (
            f"overrides: {{id: CS01-redis-caching, mode: extend, base_sha256: {base_sha}}}"
        )
    else:
        overrides = (
            "overrides:\n"
            "  id: CS01-redis-caching\n"
            "  mode: extend\n"
            f"  base_sha256: {base_sha}"
        )
    return (
        "---\n"
        "id: CS01-redis-caching\n"
        "title: C# Redis Caching\n"
        "audience:\n"
        "  - developer\n"
        "languages:\n"
        "  - csharp\n"
        "technologies:\n"
        "  - redis\n"
        "tier: core\n"
        "maturity: theory-only\n"
        "evidence: []\n"
        f"{overrides}\n"
        "---\n"
        "## Additional Rules\n\n"
        "- Service cache keys must include tenant prefix `t:`.\n"
    )


def test_init_and_adopt_deliver_standards_and_generate_index(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "init-repo")
    installed = _run_harness(
        "init",
        str(repo),
        "--capability",
        "engineering-suite",
        "--capability",
        "standards-core",
        "--capability",
        "standards-csharp",
    )
    assert installed.returncode == 0, installed.stderr

    lock = json.loads((repo / ".harness/harness.lock").read_text(encoding="utf-8"))
    assert ".harness/standards/architecture/A01-service-boundaries.md" in lock["files"]
    assert ".harness/standards/csharp/CS01-redis-caching.md" in lock["files"]
    assert ".harness/standards.schema.json" in lock["files"]
    assert ".harness/standards/INDEX.md" not in lock["files"]
    assert (repo / ".harness/standards/INDEX.md").is_file()
    assert not (repo / ".harness/standards/python").exists()
    assert not (repo / "docs").exists()

    adopt_repo = _init_git_repo(tmp_path / "adopt-repo")
    (adopt_repo / "AGENTS.md").write_text("# Existing\n", encoding="utf-8")
    adopted = _run_harness(
        "adopt",
        str(adopt_repo),
        "--capability",
        "engineering-suite",
        "--capability",
        "standards-python",
    )
    assert adopted.returncode == 0, adopted.stderr
    assert (adopt_repo / ".harness/standards/INDEX.md").is_file()
    assert (adopt_repo / ".harness/standards/python/P01-boundary-validation.md").is_file()
    assert not (adopt_repo / ".harness/standards/csharp").exists()


def test_standards_cli_validate_lock_local_and_verify_local_flow(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "cli-repo")
    assert (
        _run_harness(
            "init",
            str(repo),
            "--capability",
            "engineering-suite",
            "--capability",
            "standards-core",
            "--capability",
            "standards-csharp",
        ).returncode
        == 0
    )

    (repo / ".harness/standards.json").write_text(
        json.dumps(
            {
                "$schema": "./standards.schema.json",
                "languages": ["csharp"],
                "technologies": ["postgresql", "redis"],
                "scale_profile": "core",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    base_file = repo / ".harness/standards/csharp/CS01-redis-caching.md"
    old_sha = _sha256(base_file)
    local_file = repo / ".harness/standards/local/CS01-redis-caching.md"
    local_file.parent.mkdir(parents=True, exist_ok=True)
    local_file.write_text(_local_extend_text(old_sha), encoding="utf-8")

    val_file = _run_harness(
        "standards",
        "validate",
        str(repo),
        "--file",
        ".harness/standards/local/CS01-redis-caching.md",
    )
    assert val_file.returncode == 0, val_file.stderr

    locked = _run_harness("standards", "lock-local", str(repo))
    assert locked.returncode == 0, locked.stderr
    lock_path = repo / ".harness/overlays/standards-local.lock"
    assert lock_path.is_file()
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    assert lock_data["schema"] == 1
    assert lock_data["overlay_id"] == "standards-local"
    assert lock_data["source"] == {"type": "project-local"}
    assert lock_data["standards"] == [
        {
            "id": "CS01-redis-caching",
            "path": ".harness/standards/local/CS01-redis-caching.md",
            "sha256": _sha256(local_file),
            "overrides": {
                "id": "CS01-redis-caching",
                "mode": "extend",
                "base_path": ".harness/standards/csharp/CS01-redis-caching.md",
                "base_sha256": old_sha,
            },
        }
    ]

    # Must coexist with skill project-local locking without error.
    skill_lock = _run_harness("lock-project-skills", str(repo))
    assert skill_lock.returncode == 0, skill_lock.stderr

    indexed = _run_harness("standards", "index", str(repo))
    assert indexed.returncode == 0, indexed.stderr
    index_text = (repo / ".harness/standards/INDEX.md").read_text(encoding="utf-8")
    assert "local (extend)" in index_text
    assert "CS01-redis-caching" in index_text
    assert "M01-postgresql-transactions" in index_text
    assert "stale_extension" not in index_text

    # Mutate base file: lock-local must NOT silently rewrite base_sha256.
    base_file.write_text(
        base_file.read_text(encoding="utf-8") + "\n<!-- base updated -->\n",
        encoding="utf-8",
    )
    new_sha = _sha256(base_file)
    assert new_sha != old_sha

    assert _run_harness("standards", "lock-local", str(repo)).returncode == 0
    lock_after_drift = json.loads(lock_path.read_text(encoding="utf-8"))
    assert lock_after_drift["standards"][0]["overrides"]["base_sha256"] == old_sha

    val_stale = _run_harness("standards", "validate", str(repo), "--json")
    assert val_stale.returncode == 0
    val_payload = json.loads(val_stale.stdout)
    assert val_payload["ok"] is True
    assert any(item["code"] == "stale_extension" for item in val_payload["warnings"])

    # verify-local updates frontmatter base_sha256, local lock, and INDEX.md.
    verified = _run_harness(
        "standards", "verify-local", str(repo), "CS01-redis-caching"
    )
    assert verified.returncode == 0, verified.stderr
    assert new_sha in local_file.read_text(encoding="utf-8")
    assert "Service cache keys must include tenant prefix `t:`." in local_file.read_text(
        encoding="utf-8"
    )
    lock_verified = json.loads(lock_path.read_text(encoding="utf-8"))
    assert lock_verified["standards"][0]["overrides"]["base_sha256"] == new_sha
    assert "stale_extension" not in (repo / ".harness/standards/INDEX.md").read_text(
        encoding="utf-8"
    )
    assert validate_standards(repo).warnings == ()

    # Short form with inline overrides mapping: `harness standards verify-local <id>`.
    local_file.write_text(_local_extend_text(old_sha, inline=True), encoding="utf-8")
    verified_short = _run_harness(
        "standards", "verify-local", "CS01-redis-caching", cwd=repo
    )
    assert verified_short.returncode == 0, verified_short.stderr
    assert new_sha in local_file.read_text(encoding="utf-8")
    assert validate_standards(repo).warnings == ()


def test_update_cleanup_and_uninstall_preserve_local_standards_and_config(
    tmp_path: Path,
) -> None:
    repo = _init_git_repo(tmp_path / "lifecycle-repo")
    assert (
        _run_harness(
            "init",
            str(repo),
            "--capability",
            "engineering-suite",
            "--capability",
            "standards-core",
            "--capability",
            "standards-csharp",
        ).returncode
        == 0
    )

    config_path = repo / ".harness/standards.json"
    config_text = (
        json.dumps(
            {
                "$schema": "./standards.schema.json",
                "languages": ["csharp"],
                "technologies": ["postgresql", "redis"],
                "scale_profile": "core",
            },
            indent=2,
        )
        + "\n"
    )
    config_path.write_text(config_text, encoding="utf-8")
    base_file = repo / ".harness/standards/csharp/CS01-redis-caching.md"
    local_file = repo / ".harness/standards/local/CS01-redis-caching.md"
    local_file.parent.mkdir(parents=True, exist_ok=True)
    local_text = _local_extend_text(_sha256(base_file))
    local_file.write_text(local_text, encoding="utf-8")
    assert _run_harness("standards", "lock-local", str(repo)).returncode == 0
    assert _run_harness("standards", "index", str(repo)).returncode == 0

    # `harness update` leaves standards.json, local/, and standards-local.lock intact.
    updated = _run_harness("update", str(repo))
    assert updated.returncode == 0, updated.stderr
    assert config_path.read_text(encoding="utf-8") == config_text
    assert local_file.read_text(encoding="utf-8") == local_text
    assert (repo / ".harness/overlays/standards-local.lock").is_file()
    assert (repo / ".harness/standards/INDEX.md").is_file()
    assert load_config(repo).languages == ("csharp",)

    # `harness cleanup` (soft and hard) does not touch standards files.
    for mode in ("soft", "hard"):
        plan = plan_cleanup(repo, mode, min_age_hours=0)
        removed_paths = {item["path"] for item in plan["remove"]}
        assert str(config_path) not in removed_paths
        assert str(local_file) not in removed_paths
        assert str(repo / ".harness/overlays/standards-local.lock") not in removed_paths
        apply_cleanup(repo, plan, confirm="HARD" if mode == "hard" else None)
    assert config_path.is_file()
    assert local_file.is_file()

    # `harness uninstall` backs up standards.json and local/ but skips INDEX.md.
    uninstall_plan = plan_uninstall(repo)
    assert uninstall_plan["blocked"] is None
    assert ".harness/standards.json" in uninstall_plan["backup"]
    assert ".harness/standards/local/CS01-redis-caching.md" in uninstall_plan["backup"]
    assert ".harness/overlays/standards-local.lock" in uninstall_plan["backup"]
    assert ".harness/standards/INDEX.md" not in uninstall_plan["backup"]
    assert (
        ".harness/standards/csharp/CS01-redis-caching.md"
        not in uninstall_plan["backup"]
    )

    result = apply_uninstall(repo, uninstall_plan, confirm=CONFIRM_WORD)
    assert result["failed"] == []
    backup_dir = Path(result["backup_dir"] or "")
    assert (backup_dir / ".harness/standards.json").read_text(encoding="utf-8") == config_text
    assert (
        backup_dir / ".harness/standards/local/CS01-redis-caching.md"
    ).read_text(encoding="utf-8") == local_text
    assert not (backup_dir / ".harness/standards/INDEX.md").exists()
    assert not (repo / ".harness").exists()


def test_update_removes_index_only_when_disabling_standards(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "disable")
    result = _run_harness(
        "init",
        str(repo),
        "--capability",
        "engineering-suite",
        "--capability",
        "standards-core",
    )
    assert result.returncode == 0, result.stderr
    index = repo / ".harness/standards/INDEX.md"
    assert index.is_file()
    local = index.parent / "local/example.md"
    local.parent.mkdir(exist_ok=True)
    local.write_text("example", encoding="utf-8")
    result = _run_harness("update", str(repo), "--capability", "engineering-suite")
    assert result.returncode == 0, result.stderr
    assert not index.exists()
    assert local.read_text(encoding="utf-8") == "example"
    index.write_text("unmanaged", encoding="utf-8")
    assert _run_harness("update", str(repo)).returncode == 0
    assert index.read_text(encoding="utf-8") == "unmanaged"
