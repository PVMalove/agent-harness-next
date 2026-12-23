"""Regression tests for #1598: the Standards RAG runtime packages install from the lock."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from harness.dependency_groups import normalize_name, optional_groups
from harness.standards.rag import RAG_RUNTIME_GROUP, RAG_RUNTIME_MODULES

_REPO = Path(__file__).resolve().parents[2]
_PIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*==[0-9][^,;\s]*$")
_REQUIRED = frozenset(normalize_name(name) for name in RAG_RUNTIME_MODULES)


def test_rag_runtime_packages_are_a_pinned_optional_group_recorded_in_uv_lock() -> None:
    pyproject = tomllib.loads((_REPO / "pyproject.toml").read_text(encoding="utf-8"))
    lock = tomllib.loads((_REPO / "uv.lock").read_text(encoding="utf-8"))
    groups = pyproject["dependency-groups"]
    base = [*pyproject["project"].get("dependencies", []), *groups.get("dev", [])]

    assert optional_groups(_REPO / "pyproject.toml").get(RAG_RUNTIME_GROUP) == _REQUIRED
    assert all(_PIN.match(requirement) for requirement in groups[RAG_RUNTIME_GROUP])
    assert (
        not {normalize_name(re.split(r"[=<>~!; \[]", req)[0]) for req in base}
        & _REQUIRED
    )
    assert RAG_RUNTIME_GROUP not in pyproject.get("tool", {}).get("uv", {}).get(
        "default-groups", []
    )
    locked = {normalize_name(str(package["name"])) for package in lock["package"]}
    assert _REQUIRED <= locked, f"uv.lock lacks: {sorted(_REQUIRED - locked)}"


_FAKE_UV = """
import os
import sys
from pathlib import Path

args = sys.argv[1:]
with open(os.environ["FAKE_UV_LOG"], "a", encoding="utf-8") as log:
    log.write(f"{os.getcwd()}|{' '.join(args)}\\n")
if args[0] == os.environ["FAKE_UV_FAIL"]:
    sys.exit(3)
if args[0] == "export":
    output = Path(args[args.index("--output-file") + 1])
    output.write_text("numpy==2.2.6 --hash=sha256:00\\n", encoding="utf-8")
elif args[0] == "pip" and os.environ["FAKE_UV_SITE"]:
    for module in ("onnxruntime", "tokenizers", "numpy"):
        package = Path(os.environ["FAKE_UV_SITE"]) / module
        package.mkdir(parents=True, exist_ok=True)
        (package / "__init__.py").touch()
"""


def _run_install(
    tmp_path: Path,
    *,
    fail: str = "",
    install_packages: bool = True,
    with_uv: bool = True,
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run `harness standards rag-runtime-install --json` with a fake `uv` on PATH."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    site = tmp_path / "site"
    log = tmp_path / "uv.log"
    if with_uv:
        fake_uv = bin_dir / "uv"
        fake_uv.write_text(f"#!{sys.executable}{_FAKE_UV}", encoding="utf-8")
        fake_uv.chmod(0o755)
    env = {
        **os.environ,
        "PATH": str(bin_dir),
        "PYTHONPATH": str(site),
        "FAKE_UV_LOG": str(log),
        "FAKE_UV_FAIL": fail,
        "FAKE_UV_SITE": str(site) if install_packages else "",
    }
    result = subprocess.run(
        [sys.executable, str(_REPO / "harness" / "bin" / "harness.py"), "standards",
         "rag-runtime-install", "--json"],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=False,
    )  # fmt: skip
    return result, log.read_text(encoding="utf-8").splitlines() if log.exists() else []


@pytest.mark.skipif(os.name == "nt", reason="the fake uv is a POSIX script")
def test_rag_runtime_install_puts_the_locked_group_into_the_running_python(
    tmp_path: Path,
) -> None:
    result, calls = _run_install(tmp_path)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "python": sys.executable,
        "group": RAG_RUNTIME_GROUP,
        "modules": list(RAG_RUNTIME_MODULES),
    }
    export, install = (call.split("|", 1) for call in calls)
    assert export[0] == install[0] == str(_REPO)
    requirements = export[1].split("--output-file ", 1)[1]
    assert export[1] == (
        f"export --locked --only-group {RAG_RUNTIME_GROUP} --no-emit-project "
        f"--format requirements-txt --output-file {requirements}"
    )
    assert install[1] == (
        f"pip install --python {sys.executable} --require-hashes --requirement {requirements}"
    )


@pytest.mark.skipif(os.name == "nt", reason="the fake uv is a POSIX script")
def test_rag_runtime_install_fails_when_the_running_python_cannot_import_the_packages(
    tmp_path: Path,
) -> None:
    result, calls = _run_install(tmp_path, install_packages=False)

    assert result.returncode == 2
    assert f"{sys.executable} cannot import onnxruntime" in result.stderr
    assert len(calls) == 2


@pytest.mark.skipif(os.name == "nt", reason="the fake uv is a POSIX script")
def test_rag_runtime_install_stops_at_a_failed_export(tmp_path: Path) -> None:
    result, calls = _run_install(tmp_path, fail="export")

    assert result.returncode == 2
    assert (
        "uv export of the standards-rag group from uv.lock failed (exit code 3)"
        in result.stderr
    )
    assert len(calls) == 1


@pytest.mark.skipif(os.name == "nt", reason="the fake uv is a POSIX script")
def test_rag_runtime_install_reports_a_failed_package_install(tmp_path: Path) -> None:
    result, _ = _run_install(tmp_path, fail="pip")

    assert result.returncode == 2
    assert (
        f"uv pip install of the standards-rag group into {sys.executable} failed"
        in (result.stderr)
    )
    assert "externally managed system Python" in result.stderr


def test_rag_runtime_install_needs_uv_on_path(tmp_path: Path) -> None:
    result, calls = _run_install(tmp_path, with_uv=False)

    assert result.returncode == 2
    assert "uv is not available on PATH" in result.stderr
    assert calls == []
