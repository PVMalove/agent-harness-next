"""Regression test for #1598: Standards RAG runtime packages must be installable from the lock."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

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
