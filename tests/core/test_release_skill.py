"""The /release skill: `release_cut.py plan/apply` over `harness.release` and the SKILL.md contract."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / "skills/first-party/engineering/release"
RELEASE_CUT = SKILL_DIR / "scripts/release_cut.py"


def _fragment(bump: str, category: str, text: str) -> str:
    return f"---\nbump: {bump}\ncategory: {category}\n---\n\n{text}\n"


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    for relative, content in files.items():
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return repo


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(RELEASE_CUT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


BASE = {
    "harness/VERSION": "2.2.3\n",
    "pyproject.toml": '[project]\nname = "demo"\nversion = "2.2.3"\n',
    "CHANGELOG.md": "# Changelog\n\n## [2.2.3] - 2026-12-01\n\n### Fixed\n\n- Old fix. (#1)\n",
    ".harness/project.json": json.dumps(
        {"release": {"version_files": ["harness/VERSION", "pyproject.toml"]}}
    ),
}


def test_plan_without_fragments_stops_with_nothing_to_release(tmp_path: Path) -> None:
    repo = _repo(tmp_path, BASE)

    result = _run("plan", "--repo", str(repo))

    assert result.returncode == 1
    assert "changelog.d" in result.stderr
    assert result.stdout == ""


def test_plan_stops_on_ambiguous_root_version_files_and_names_both(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "VERSION": "1.0.0\n",
            "package.json": '{"name": "demo", "version": "1.0.0"}\n',
            "CHANGELOG.md": "# Changelog\n",
            "changelog.d/7.md": _fragment("patch", "Fixed", "- Fix. (#7)"),
        },
    )

    result = _run("plan", "--repo", str(repo))

    assert result.returncode == 1
    assert "VERSION" in result.stderr
    assert "package.json" in result.stderr


def test_plan_shows_the_computed_version_and_fragments_without_writing(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            **BASE,
            "changelog.d/10.md": _fragment("patch", "Fixed", "- **Fix:** Fixed. (#10)"),
            "changelog.d/12.md": _fragment("minor", "Added", "- **New:** Added. (#12)"),
        },
    )
    before = {path: path.read_bytes() for path in repo.rglob("*") if path.is_file()}

    result = _run("plan", "--repo", str(repo))

    assert result.returncode == 0, result.stderr
    plan = json.loads(result.stdout)
    assert plan["current"] == "2.2.3"
    assert plan["version"] == "2.3.0"
    assert plan["version_files"] == ["harness/VERSION", "pyproject.toml"]
    assert plan["changelog"] == "CHANGELOG.md"
    assert [(item["issue"], item["bump"], item["category"]) for item in plan["fragments"]] == [
        (10, "patch", "Fixed"),
        (12, "minor", "Added"),
    ]
    assert plan["fragments"][0]["path"] == "changelog.d/10.md"
    assert plan["fragments"][1]["text"] == "- **New:** Added. (#12)"
    assert {path: path.read_bytes() for path in repo.rglob("*") if path.is_file()} == before


def test_apply_refuses_a_version_that_differs_from_the_plan_and_changes_nothing(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, {**BASE, "changelog.d/10.md": _fragment("patch", "Fixed", "- Fix. (#10)")})
    before = {path: path.read_bytes() for path in repo.rglob("*") if path.is_file()}

    result = _run("apply", "--repo", str(repo), "--version", "2.3.0", "--date", "2026-12-21")

    assert result.returncode == 1
    assert "2.2.4" in result.stderr
    assert {path: path.read_bytes() for path in repo.rglob("*") if path.is_file()} == before


def test_apply_assembles_the_section_removes_fragments_and_bumps_every_version_file(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            **BASE,
            "changelog.d/10.md": _fragment("patch", "Fixed", "- **Fix:** Fixed. (#10)"),
            "changelog.d/11.md": _fragment("patch", "Changed", "- **Change:** Changed. (#11)"),
        },
    )

    result = _run("apply", "--repo", str(repo), "--version", "2.2.4", "--date", "2026-12-21")

    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["version"] == "2.2.4"
    assert report["changed"] == ["CHANGELOG.md", "harness/VERSION", "pyproject.toml"]
    assert report["removed"] == ["changelog.d/10.md", "changelog.d/11.md"]
    changelog = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [2.2.4] - 2026-12-21" in changelog
    assert changelog.index("## [2.2.4]") < changelog.index("## [2.2.3]")
    assert "- **Fix:** Fixed. (#10)" in changelog
    assert not (repo / "changelog.d/10.md").exists()
    assert (repo / "harness/VERSION").read_text(encoding="utf-8") == "2.2.4\n"
    assert 'version = "2.2.4"' in (repo / "pyproject.toml").read_text(encoding="utf-8")


def test_apply_stops_on_divergent_version_files_and_lists_their_values(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            **BASE,
            "pyproject.toml": '[project]\nname = "demo"\nversion = "2.2.2"\n',
            "changelog.d/10.md": _fragment("patch", "Fixed", "- Fix. (#10)"),
        },
    )

    result = _run("apply", "--repo", str(repo), "--version", "2.2.4", "--date", "2026-12-21")

    assert result.returncode == 1
    assert "harness/VERSION=2.2.3" in result.stderr
    assert "pyproject.toml=2.2.2" in result.stderr
    assert (repo / "changelog.d/10.md").exists()
