"""Regression test for #1598: Standards RAG runtime packages must be installable from the lock."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from harness.standards.rag import _REQUIRED_RUNTIME_MODULES

_REPO = Path(__file__).resolve().parents[2]
_PIN = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*[0-9][^,;\s]*\s*$")


def _pinned_names(requirements: object) -> set[str]:
    if not isinstance(requirements, list):
        return set()
    names: set[str] = set()
    for requirement in requirements:
        if isinstance(requirement, str) and (match := _PIN.match(requirement)):
            names.add(match.group(1).lower().replace("_", "-"))
    return names


def test_rag_runtime_packages_are_a_pinned_optional_group_recorded_in_uv_lock() -> None:
    pyproject = tomllib.loads((_REPO / "pyproject.toml").read_text(encoding="utf-8"))
    lock = tomllib.loads((_REPO / "uv.lock").read_text(encoding="utf-8"))
    required = {name.lower() for name in _REQUIRED_RUNTIME_MODULES}

    project = pyproject.get("project", {})
    groups = dict(pyproject.get("dependency-groups", {}))
    base = _pinned_names(project.get("dependencies")) | _pinned_names(
        groups.pop("dev", None)
    )
    optional = {**groups, **project.get("optional-dependencies", {})}

    assert not required & base, "RAG runtime packages must stay out of the base install"
    assert any(required <= _pinned_names(reqs) for reqs in optional.values()), (
        "pyproject.toml must declare onnxruntime, tokenizers and numpy with == pins "
        f"in one optional group or extra; found groups: {sorted(optional)}"
    )
    locked = {str(pkg.get("name", "")).lower() for pkg in lock.get("package", [])}
    assert required <= locked, f"uv.lock lacks: {sorted(required - locked)}"


@pytest.mark.skipif(os.name == "nt", reason="the fake uv is a shell script")
def test_rag_runtime_install_syncs_the_group_into_the_harness_venv(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "uv.log"
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(
        f'#!/bin/sh\necho "$PWD|$UV_PROJECT_ENVIRONMENT|$*" >> {log}\n',
        encoding="utf-8",
    )
    fake_uv.chmod(0o755)

    result = subprocess.run(
        [sys.executable, str(_REPO / "harness" / "bin" / "harness.py"), "standards",
         "rag-runtime-install"],
        cwd=tmp_path,
        env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )  # fmt: skip

    assert result.returncode == 0, result.stderr
    assert log.read_text(encoding="utf-8").splitlines() == [
        f"{_REPO}|{_REPO / '.harness' / '.venv'}|sync --locked --group standards-rag"
    ]
