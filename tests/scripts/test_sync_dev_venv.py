"""`make` never re-syncs the main checkout's venv linked into a worktree (#1188, #1602)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "sync_dev_venv.py"

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake uv is a shell script")


def make_fake_uv(bin_dir: Path, uv_log: Path) -> None:
    bin_dir.mkdir(exist_ok=True)
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(
        "#!/bin/sh\n"
        f'printf "%s | UV_PROJECT_ENVIRONMENT=%s\\n" "$*" "$UV_PROJECT_ENVIRONMENT" >> "{uv_log}"\n'
        'if [ -n "${FAKE_UV_EXIT:-}" ] && [ "$FAKE_UV_EXIT" -ne 0 ]; then\n'
        '  exit "$FAKE_UV_EXIT"\n'
        "fi\n"
        'target="${UV_PROJECT_ENVIRONMENT:-.venv}"\n'
        'mkdir -p "$target"\n'
        ': > "$target/synced-marker"\n',
        encoding="utf-8",
    )
    fake_uv.chmod(0o755)


def run(
    checkout: Path,
    uv_log: Path,
    *,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    bin_dir = checkout.parent / "bin"
    make_fake_uv(bin_dir, uv_log)
    env = {
        key: value
        for key, value in os.environ.items()
        if key != "UV_PROJECT_ENVIRONMENT"
    }
    env["PATH"] = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(SCRIPT), ".harness/.venv", "python3"],
        cwd=checkout,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def checkouts(tmp_path: Path) -> tuple[Path, Path]:
    main, worktree = tmp_path / "main", tmp_path / "worktree"
    for checkout in (main, worktree):
        (checkout / ".harness").mkdir(parents=True)
        (checkout / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
        (checkout / "uv.lock").write_text("lock = 1\n", encoding="utf-8")
    main_venv = main / ".harness" / ".venv"
    main_venv.mkdir()
    (main_venv / "main-sentinel").write_text("main\n", encoding="utf-8")
    stamp = main_venv / ".requirements-installed"
    stamp.write_text("main-stamp\n", encoding="utf-8")
    os.utime(stamp, (2_000_000, 2_000_000))
    for checkout in (main, worktree):
        for name in ("pyproject.toml", "uv.lock"):
            os.utime(checkout / name, (1_000_000, 1_000_000))
    (worktree / ".harness" / ".venv").symlink_to(main_venv, target_is_directory=True)
    return main, worktree


def _assert_main_untouched(main: Path, worktree: Path) -> None:
    main_venv = main / ".harness" / ".venv"
    assert (main_venv / "main-sentinel").read_text(encoding="utf-8") == "main\n"
    assert not (main_venv / "synced-marker").exists()
    stamp = main_venv / ".requirements-installed"
    assert stamp.read_text(encoding="utf-8") == "main-stamp\n"
    assert stamp.stat().st_mtime == 2_000_000
    assert not (main / ".venv").exists()
    assert not (worktree / ".venv").exists()


def test_a_linked_venv_with_the_same_lock_is_not_synced(tmp_path: Path) -> None:
    main, worktree = checkouts(tmp_path)
    uv_log = tmp_path / "uv.log"

    result = run(worktree, uv_log)

    assert result.returncode == 0, result.stderr
    assert "no sync" in result.stdout
    assert (worktree / ".harness" / ".venv").is_symlink()
    assert not uv_log.exists()
    _assert_main_untouched(main, worktree)


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("uv.lock", "lock = 2\n"),
        ("pyproject.toml", '[project]\nname = "changed"\n'),
    ],
)
def test_a_linked_venv_with_another_lock_file_is_replaced_with_an_own_venv(
    tmp_path: Path,
    filename: str,
    content: str,
) -> None:
    main, worktree = checkouts(tmp_path)
    (worktree / filename).write_text(content, encoding="utf-8")
    uv_log = tmp_path / "uv.log"

    result = run(worktree, uv_log)

    assert result.returncode == 0, result.stderr
    assert f"{filename} differ" in result.stdout
    worktree_venv = worktree / ".harness" / ".venv"
    assert not worktree_venv.is_symlink()
    assert worktree_venv.is_dir()
    assert (worktree_venv / ".requirements-installed").is_file()
    assert (worktree_venv / "synced-marker").is_file()
    assert not (worktree_venv / "main-sentinel").exists()
    assert (
        uv_log.read_text(encoding="utf-8").strip()
        == "sync --locked --python python3 | UV_PROJECT_ENVIRONMENT=.harness/.venv"
    )
    _assert_main_untouched(main, worktree)


def test_a_linked_venv_keeps_an_installed_optional_group_when_replaced(
    tmp_path: Path,
) -> None:
    main, worktree = checkouts(tmp_path)
    pyproject = (
        "[project]\n[dependency-groups]\n"
        'dev = ["pytest==9.1.1"]\n'
        'standards-rag = ["numpy==2.2.6", "onnxruntime==1.22.1"]\n'
        'unused = ["textual==6.5.0"]\n'
    )
    for checkout in (main, worktree):
        (checkout / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    (worktree / "uv.lock").write_text("lock = 2\n", encoding="utf-8")
    site = main / ".harness" / ".venv" / "lib" / "python3.12" / "site-packages"
    for dist_info in ("numpy-2.2.6.dist-info", "onnxruntime-1.22.1.dist-info"):
        (site / dist_info).mkdir(parents=True)
    uv_log = tmp_path / "uv.log"

    result = run(worktree, uv_log)

    assert result.returncode == 0, result.stderr
    assert not (worktree / ".harness" / ".venv").is_symlink()
    assert (
        uv_log.read_text(encoding="utf-8").strip()
        == "sync --locked --python python3 --group standards-rag | UV_PROJECT_ENVIRONMENT=.harness/.venv"
    )
    _assert_main_untouched(main, worktree)


def test_a_failed_sync_after_unlinking_leaves_main_venv_untouched(
    tmp_path: Path,
) -> None:
    main, worktree = checkouts(tmp_path)
    (worktree / "uv.lock").write_text("lock = 2\n", encoding="utf-8")
    uv_log = tmp_path / "uv.log"

    result = run(worktree, uv_log, extra_env={"FAKE_UV_EXIT": "2"})

    assert result.returncode == 2
    worktree_venv = worktree / ".harness" / ".venv"
    assert not worktree_venv.is_symlink()
    assert not worktree_venv.exists()
    assert uv_log.exists()
    _assert_main_untouched(main, worktree)


def test_make_bootstrap_replaces_linked_venv_when_uv_lock_changes(
    tmp_path: Path,
) -> None:
    if shutil.which("make") is None:
        pytest.skip("make is not installed")
    main, worktree = checkouts(tmp_path)
    shutil.copy2(ROOT / "Makefile", worktree / "Makefile")
    (worktree / "scripts").mkdir()
    shutil.copy2(SCRIPT, worktree / "scripts" / "sync_dev_venv.py")
    (worktree / "harness").mkdir()
    shutil.copy2(
        ROOT / "harness" / "dependency_groups.py",
        worktree / "harness" / "dependency_groups.py",
    )
    (worktree / "uv.lock").write_text("lock = 2\n", encoding="utf-8")
    uv_log = tmp_path / "uv.log"
    bin_dir = tmp_path / "bin"
    make_fake_uv(bin_dir, uv_log)
    env = {
        key: value
        for key, value in os.environ.items()
        if key != "UV_PROJECT_ENVIRONMENT"
    }
    env["PATH"] = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"

    result = subprocess.run(
        ["make", "bootstrap", f"PYTHON_BOOTSTRAP={sys.executable}"],
        cwd=worktree,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    worktree_venv = worktree / ".harness" / ".venv"
    assert not worktree_venv.is_symlink()
    assert worktree_venv.is_dir()
    assert (worktree_venv / ".requirements-installed").is_file()
    assert (worktree_venv / "synced-marker").is_file()
    assert not (worktree_venv / "main-sentinel").exists()
    assert (
        uv_log.read_text(encoding="utf-8").strip()
        == f"sync --locked --python {sys.executable} | UV_PROJECT_ENVIRONMENT=.harness/.venv"
    )
    _assert_main_untouched(main, worktree)


def test_an_own_venv_is_synced_and_stamped(tmp_path: Path) -> None:
    main, _ = checkouts(tmp_path)
    uv_log = tmp_path / "uv.log"

    result = run(main, uv_log)

    assert result.returncode == 0, result.stderr
    assert (
        uv_log.read_text(encoding="utf-8").strip()
        == "sync --locked --python python3 | UV_PROJECT_ENVIRONMENT=.harness/.venv"
    )
    assert (main / ".harness" / ".venv" / ".requirements-installed").is_file()


def test_an_own_venv_keeps_an_installed_optional_group(tmp_path: Path) -> None:
    main, _ = checkouts(tmp_path)
    (main / "pyproject.toml").write_text(
        "[project]\n[dependency-groups]\n"
        'dev = ["pytest==9.1.1"]\n'
        'standards-rag = ["numpy==2.2.6", "onnxruntime==1.22.1"]\n'
        'unused = ["textual==6.5.0"]\n',
        encoding="utf-8",
    )
    site = main / ".harness" / ".venv" / "lib" / "python3.12" / "site-packages"
    for dist_info in ("numpy-2.2.6.dist-info", "onnxruntime-1.22.1.dist-info"):
        (site / dist_info).mkdir(parents=True)
    uv_log = tmp_path / "uv.log"

    result = run(main, uv_log)

    assert result.returncode == 0, result.stderr
    assert (
        uv_log.read_text(encoding="utf-8").strip()
        == "sync --locked --python python3 --group standards-rag | UV_PROJECT_ENVIRONMENT=.harness/.venv"
    )
