"""Optional dependency groups that a venv holds are kept by `uv sync` (#1598)."""

from __future__ import annotations

import tomllib
from pathlib import Path

from harness.dependency_groups import (
    group_args,
    installed_optional_groups,
    normalize_name,
    optional_groups,
)

_PYPROJECT = """[project]
name = "demo"
[dependency-groups]
dev = ["pytest==9.1.1"]
standards-rag = ["numpy==2.2.6", "onnxruntime==1.22.1", "Tokenizers==0.21.4"]
console = ["textual==6.5.0", {include-group = "dev"}]
"""


def _checkout(
    tmp_path: Path, *installed: str, windows: bool = False
) -> tuple[Path, Path]:
    (tmp_path / "pyproject.toml").write_text(_PYPROJECT, encoding="utf-8")
    venv = tmp_path / ".harness" / ".venv"
    site = (
        venv / "Lib" / "site-packages"
        if windows
        else venv / "lib" / "python3.12" / "site-packages"
    )
    for name in installed:
        (site / f"{name}-1.0.dist-info").mkdir(parents=True)
    return tmp_path, venv


def test_the_harness_has_no_runtime_dependencies() -> None:
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"

    project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]

    assert project["dependencies"] == []
    assert "optional-dependencies" not in project


def test_normalize_name_follows_pep_503() -> None:
    assert (
        normalize_name("Foo_Bar.baz") == normalize_name("foo-bar-baz") == "foo-bar-baz"
    )


def test_optional_groups_skip_the_default_group_and_non_string_entries(
    tmp_path: Path,
) -> None:
    checkout, _ = _checkout(tmp_path)

    assert optional_groups(checkout / "pyproject.toml") == {
        "standards-rag": frozenset({"numpy", "onnxruntime", "tokenizers"}),
        "console": frozenset({"textual"}),
    }


def test_optional_groups_of_a_missing_or_malformed_file_are_empty(
    tmp_path: Path,
) -> None:
    broken = tmp_path / "pyproject.toml"
    assert optional_groups(broken) == {}
    broken.write_text("[dependency-groups\n", encoding="utf-8")
    assert optional_groups(broken) == {}


def test_a_group_counts_as_installed_only_when_every_package_is_there(
    tmp_path: Path,
) -> None:
    checkout, venv = _checkout(tmp_path, "numpy", "pytest")

    assert installed_optional_groups(checkout, venv) == []


def test_fully_installed_groups_are_kept_in_file_order(tmp_path: Path) -> None:
    checkout, venv = _checkout(
        tmp_path, "textual", "onnxruntime", "tokenizers", "numpy"
    )

    assert installed_optional_groups(checkout, venv) == ["standards-rag", "console"]


def test_the_windows_venv_layout_is_read(tmp_path: Path) -> None:
    checkout, venv = _checkout(tmp_path, "textual", windows=True)

    assert installed_optional_groups(checkout, venv) == ["console"]


def test_group_args_select_each_group() -> None:
    assert group_args(["standards-rag", "console"]) == [
        "--group", "standards-rag", "--group", "console",
    ]  # fmt: skip
    assert group_args([]) == []
