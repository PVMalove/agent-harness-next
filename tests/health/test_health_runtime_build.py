"""Tests for `orchestration.runtime_build` health check and parity with `runtime_autostart` (#1524)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from harness.health import runtime_build
from harness.health.checks import orchestration as checks
from harness.health.context import HealthContext
from harness.project.hooks import runtime_autostart

_HARNESS_BIN = Path(__file__).resolve().parents[2] / "harness" / "bin" / "harness.py"
_ORCHESTRATION_LOCK: dict[str, object] = {"capabilities": ["backend-orchestration"]}


def _make_workspace(
    repo: Path,
    *,
    binary_name: str = "harness-runtime",
    create_binary: bool = True,
    create_dep_info: bool = True,
    dep_info_empty: bool = False,
    stale_target: str | None = None,
) -> tuple[Path, Path]:
    workspace = repo / "native" / "harness-runtime"
    source = workspace / "crates" / "harness-runtime" / "src" / "main.rs"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("fn main() {}\n", encoding="utf-8")
    root_toml = workspace / "Cargo.toml"
    lock_file = workspace / "Cargo.lock"
    crate_toml = source.parents[1] / "Cargo.toml"
    root_toml.write_text("[workspace]\n", encoding="utf-8")
    lock_file.write_text("version = 4\n", encoding="utf-8")
    crate_toml.write_text("[package]\n", encoding="utf-8")

    binary = workspace / "target" / "release" / binary_name
    binary.parent.mkdir(parents=True, exist_ok=True)
    if create_binary:
        binary.write_bytes(b"binary")
        base_mtime = binary.stat().st_mtime
        old_mtime = base_mtime - 100
        for tracked in (source, root_toml, lock_file, crate_toml):
            os.utime(tracked, (old_mtime, old_mtime))
        if create_dep_info:
            dep_path = binary.parent / "harness-runtime.d"
            if dep_info_empty:
                dep_path.write_text(f"{binary}: \n", encoding="utf-8")
            else:
                escaped = str(source).replace(" ", "\\ ")
                dep_path.write_text(f"{binary}: {escaped}\n", encoding="utf-8")
        if stale_target == "source":
            os.utime(source, (base_mtime + 100, base_mtime + 100))
        elif stale_target == "cargo_toml":
            os.utime(root_toml, (base_mtime + 100, base_mtime + 100))
        elif stale_target == "cargo_lock":
            os.utime(lock_file, (base_mtime + 100, base_mtime + 100))
        elif stale_target == "crate_toml":
            os.utime(crate_toml, (base_mtime + 100, base_mtime + 100))
    return workspace, binary


def _ctx(
    repo: Path, lock: dict[str, object] | None = _ORCHESTRATION_LOCK
) -> HealthContext:
    return HealthContext(repo=repo, lock=lock, online=False)


def _run_health_cli(repo: Path) -> dict[str, object]:
    proc = subprocess.run(
        [sys.executable, str(_HARNESS_BIN), "health", str(repo), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    payload = json.loads(proc.stdout)
    checks_list = payload["checks"]
    for item in checks_list:
        if item["id"] == "orchestration.runtime_build":
            return dict(item)
    raise AssertionError(
        "orchestration.runtime_build missing from harness health --json"
    )


@pytest.mark.parametrize(
    ("platform_name", "binary_name"),
    [("linux", "harness-runtime"), ("win32", "harness-runtime.exe")],
)
def test_runtime_build_fresh_stale_unbuilt_and_missing_dep_info_across_platforms(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    platform_name: str,
    binary_name: str,
) -> None:
    monkeypatch.setattr(sys, "platform", platform_name)

    # Fresh release build -> ok, matches runtime_autostart.binary() == ["source", ...]
    fresh_repo = tmp_path / f"fresh-{platform_name}"
    fresh_repo.mkdir()
    _, fresh_bin = _make_workspace(fresh_repo, binary_name=binary_name)
    assert runtime_autostart.binary(fresh_repo) == ["source", str(fresh_bin)]
    fresh_res = checks.check_runtime_build(_ctx(fresh_repo))
    assert fresh_res.status == "ok"
    assert fresh_res.fix is None
    assert str(fresh_bin) in fresh_res.message

    # Stale build (source newer) -> warn with rebuild remedy, matches hook == ["stale", ...]
    stale_repo = tmp_path / f"stale-{platform_name}"
    stale_repo.mkdir()
    _, stale_bin = _make_workspace(
        stale_repo, binary_name=binary_name, stale_target="source"
    )
    assert runtime_autostart.binary(stale_repo) == ["stale", str(stale_bin)]
    stale_res = checks.check_runtime_build(_ctx(stale_repo))
    assert stale_res.status == "warn"
    assert stale_res.fix is not None
    assert stale_res.fix.command == runtime_build.BUILD

    # Missing binary -> warn ("unbuilt"), matches hook == ["unbuilt", ...]
    unbuilt_repo = tmp_path / f"unbuilt-{platform_name}"
    unbuilt_repo.mkdir()
    _, missing_bin = _make_workspace(
        unbuilt_repo, binary_name=binary_name, create_binary=False
    )
    assert runtime_autostart.binary(unbuilt_repo) == ["unbuilt", str(missing_bin)]
    unbuilt_res = checks.check_runtime_build(_ctx(unbuilt_repo))
    assert unbuilt_res.status == "warn"
    assert unbuilt_res.fix is not None
    assert unbuilt_res.fix.command == runtime_build.BUILD

    # Missing dep-info -> warn ("stale"), matches hook == ["stale", ...]
    no_dep_repo = tmp_path / f"nodep-{platform_name}"
    no_dep_repo.mkdir()
    _, no_dep_bin = _make_workspace(
        no_dep_repo, binary_name=binary_name, create_dep_info=False
    )
    assert runtime_autostart.binary(no_dep_repo) == ["stale", str(no_dep_bin)]
    no_dep_res = checks.check_runtime_build(_ctx(no_dep_repo))
    assert no_dep_res.status == "warn"
    assert no_dep_res.fix is not None
    assert no_dep_res.fix.command == runtime_build.BUILD


@pytest.mark.parametrize("stale_target", ["cargo_toml", "cargo_lock", "crate_toml"])
def test_runtime_build_detects_manifest_and_lock_staleness(
    tmp_path: Path, stale_target: str
) -> None:
    repo = tmp_path / stale_target
    repo.mkdir()
    _make_workspace(
        repo, binary_name=runtime_build.binary_filename(), stale_target=stale_target
    )
    kind, _ = runtime_autostart.binary(repo)
    assert kind == "stale"
    res = checks.check_runtime_build(_ctx(repo))
    assert res.status == "warn"
    assert res.fix is not None and res.fix.command == runtime_build.BUILD


def test_runtime_build_skips_without_workspace_no_false_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "no-workspace"
    repo.mkdir()

    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/local/bin/harness-runtime")
    assert runtime_autostart.binary(repo) == ["path", "/usr/local/bin/harness-runtime"]
    res_path = checks.check_runtime_build(_ctx(repo))
    assert res_path.status == "skipped"
    assert "/usr/local/bin/harness-runtime" in res_path.message

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    assert runtime_autostart.binary(repo) == ["missing", ""]
    res_missing = checks.check_runtime_build(_ctx(repo))
    assert res_missing.status == "skipped"


def test_runtime_build_via_public_harness_health_cli(tmp_path: Path) -> None:
    binary_name = runtime_build.binary_filename()

    fresh = tmp_path / "cli-fresh"
    fresh.mkdir()
    _make_workspace(fresh, binary_name=binary_name)
    fresh_item = _run_health_cli(fresh)
    assert fresh_item["status"] == "ok"

    stale = tmp_path / "cli-stale"
    stale.mkdir()
    _make_workspace(stale, binary_name=binary_name, stale_target="source")
    stale_item = _run_health_cli(stale)
    assert stale_item["status"] == "warn"
    stale_fix = stale_item["fix"]
    assert isinstance(stale_fix, dict)
    assert stale_fix["command"] == runtime_build.BUILD

    unbuilt = tmp_path / "cli-unbuilt"
    unbuilt.mkdir()
    _make_workspace(unbuilt, binary_name=binary_name, create_binary=False)
    unbuilt_item = _run_health_cli(unbuilt)
    assert unbuilt_item["status"] == "warn"
    unbuilt_fix = unbuilt_item["fix"]
    assert isinstance(unbuilt_fix, dict)
    assert unbuilt_fix["command"] == runtime_build.BUILD

    plain = tmp_path / "cli-plain"
    plain.mkdir()
    plain_item = _run_health_cli(plain)
    assert plain_item["status"] == "skipped"
