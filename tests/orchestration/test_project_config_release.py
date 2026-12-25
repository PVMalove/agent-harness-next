"""Оркестрация читает объект `release` тем же разбором, что и health."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.orchestration.core.project_config import _release
from harness.orchestration.core.utils import CoordinatorError
from harness.release import ReleaseConfig


def _write_project(repo: Path, data: dict[str, object]) -> None:
    (repo / ".harness").mkdir()
    (repo / ".harness" / "project.json").write_text(json.dumps(data), encoding="utf-8")


def test_release_defaults_without_release_object(tmp_path: Path) -> None:
    _write_project(tmp_path, {"language": "ru"})

    assert _release(tmp_path) == ReleaseConfig()


def test_release_reads_listed_version_files(tmp_path: Path) -> None:
    _write_project(
        tmp_path, {"release": {"version_files": ["harness/VERSION", "pyproject.toml"]}}
    )

    assert _release(tmp_path).version_files == ("harness/VERSION", "pyproject.toml")


def test_release_rejects_invalid_release_object(tmp_path: Path) -> None:
    _write_project(tmp_path, {"release": {"version_files": ["VERSION"], "owner": "x"}})

    with pytest.raises(CoordinatorError, match="invalid release in project config"):
        _release(tmp_path)
