"""Unit tests for the fast local POSIX relative-path lint check."""

from __future__ import annotations

from pathlib import Path

from scripts.check_posix_paths import find_violations, scan_repo


def test_find_violations_catches_str_relative_to() -> None:
    src = "def f(p, root):\n    return str(p.relative_to(root))\n"
    found = find_violations(src)
    assert len(found) == 1
    assert found[0][0] == 2
    assert "rel_posix" in found[0][1]


def test_find_violations_allows_as_posix_and_rel_posix() -> None:
    src = (
        "from harness.storage import rel_posix\n"
        "def f(p, root):\n"
        "    return p.relative_to(root).as_posix(), rel_posix(p, root)\n"
    )
    assert find_violations(src) == []


def test_scan_repo_passes_on_workspace_and_skips_vendor(tmp_path: Path) -> None:
    bad = tmp_path / "harness" / "sample.py"
    bad.parent.mkdir(parents=True)
    bad.write_text("x = str(a.relative_to(b))\n", encoding="utf-8")
    vendored = tmp_path / "harness" / "vendor" / "ignored.py"
    vendored.parent.mkdir(parents=True)
    vendored.write_text("y = str(a.relative_to(b))\n", encoding="utf-8")
    found = scan_repo(tmp_path)
    assert len(found) == 1
    assert found[0].startswith("harness/sample.py:1:")
