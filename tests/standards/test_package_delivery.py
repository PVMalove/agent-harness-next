"""Tests for opt-in standards capability delivery via package_snapshot."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.package_snapshot import (
    PACKAGE,
    ROOT,
    capabilities,
    package_files,
)
from harness.standards import validate_standards


def test_existing_capabilities_do_not_include_standards_without_opt_in() -> None:
    for cap in (
        "project-foundation",
        "mattpocock-suite",
        "engineering-suite",
        "backend-orchestration",
    ):
        files = package_files([cap])
        assert not any(path.startswith(".harness/standards/") for path in files), cap
        assert ".harness/standards.schema.json" not in files, cap
        assert not any(path.startswith("docs/") for path in files), cap


def test_standards_core_and_csharp_deliver_selected_slice_only() -> None:
    files = package_files(["engineering-suite", "standards-core", "standards-csharp"])

    assert ".harness/standards.schema.json" in files
    assert (
        files[".harness/standards.schema.json"]
        == (PACKAGE / "project" / "standards.schema.json").read_bytes()
    )
    assert ".harness/standards/architecture/A01-bounded-contexts.md" in files
    assert ".harness/standards/common/C01-folder-structure-checklist.md" in files
    assert ".harness/standards/_templates/architect-doc.md" in files
    assert ".harness/standards/_templates/developer-doc.md" in files
    assert ".harness/standards/csharp/S18-redis-stackexchange.md" in files

    assert not any(path.startswith(".harness/standards/python/") for path in files)
    assert ".harness/standards/INDEX.md" not in files
    assert not any(
        path.startswith(".harness/standards/") and path.endswith(".py")
        for path in files
    )
    assert not any(path.startswith("docs/") for path in files)


def test_standards_language_capability_extends_core_and_deduplicates() -> None:
    catalog = capabilities()
    assert catalog["standards-python"]["extends"] == "standards-core"
    assert catalog["standards-csharp"]["extends"] == "standards-core"

    assert package_files(["standards-csharp"]) == package_files(
        ["standards-core", "standards-csharp"]
    )
    assert package_files(["standards-python"]) == package_files(
        ["standards-core", "standards-python"]
    )

    py_files = package_files(["standards-python"])
    assert ".harness/standards/python/P01-project-layout.md" in py_files
    assert ".harness/standards/python/references/P01.py.txt" in py_files
    assert not any(path.startswith(".harness/standards/csharp/") for path in py_files)


@pytest.mark.parametrize(
    "selected",
    [
        ["standards-core"],
        ["standards-python"],
        ["standards-csharp"],
        ["standards-python", "standards-csharp"],
    ],
)
def test_shipped_smoke_standards_validate_cleanly_for_each_slice(
    tmp_path: Path, selected: list[str]
) -> None:
    files = package_files(selected)
    for rel, content in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    report = validate_standards(tmp_path)
    assert report.ok, report.errors
    assert report.warnings == ()


def test_smoke_standard_documents_are_minimal_and_bounded() -> None:
    expected = (
        ROOT / "standards/first-party/architecture/A01-bounded-contexts.md",
        ROOT / "standards/first-party/common/C01-folder-structure-checklist.md",
        ROOT / "standards/first-party/python/P01-project-layout.md",
        ROOT / "standards/first-party/csharp/S18-redis-stackexchange.md",
    )
    for path in expected:
        assert path.is_file(), path
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 60, f"{path} has {line_count} lines"
