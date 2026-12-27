"""Release artifacts must contain the tracked installation payload only."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from scripts.build_release import build_release, check_release, release_notes


def test_release_archive_excludes_repository_docs_and_checks_version(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    files = {
        "harness/VERSION": "1.0.0\n",
        "harness/bin/harness.py": "# installed CLI\n",
        "skills/example/SKILL.md": "# installed skill\n",
        "README.md": "# Agent Harness\n",
        "LICENSE": "MIT\n",
        "third_party/example/LICENSE": "upstream license\n",
        "native/harness-runtime/Cargo.toml": "[workspace]\n",
        "docs/README.md": "# Source only\n",
        "docs/LICENSE": "source-only license\n",
        "tests/test_example.py": "pass\n",
        ".github/workflows/verify.yml": "name: verify\n",
        "CHANGELOG.md": "## [1.0.0] - 2026-09-28\n\n### Added\n\n- First release.\n\n### Fixed\n\n- None.\n\n### Breaking Changes\n\n- None.\n",
    }
    for relative, content in files.items():
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)

    archive, checksum, notes = build_release(repo, "v1.0.0", tmp_path / "out")
    with tarfile.open(archive, "r:gz") as bundle:
        assert set(bundle.getnames()) == {
            "harness/VERSION",
            "harness/bin/harness.py",
            "skills/example/SKILL.md",
            "README.md",
            "LICENSE",
            "third_party/example/LICENSE",
            "native/harness-runtime/Cargo.toml",
        }
    assert checksum.read_text(encoding="utf-8").endswith(f"  {archive.name}\n")
    assert "First release." in notes.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="does not match"):
        build_release(repo, "v1.0.1", tmp_path / "wrong")


def test_release_notes_require_version_section() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        release_notes("## [0.9.0]\n\n### Added\n", "1.0.0")


def test_release_notes_list_only_the_categories_a_release_has() -> None:
    """Keep a Changelog: no placeholder categories; a present category needs an entry."""
    notes = release_notes("## [1.0.0]\n\n### Added\n\n- First.\n", "1.0.0")
    assert notes == "### Added\n\n- First.\n"
    for changelog, message in (
        ("## [1.0.0]\n\n### Added\n\n- First.\n\n### Fixed\n", "empty Fixed"),
        ("## [1.0.0]\n\n### Misc\n\n- Something.\n", "unknown category: Misc"),
        ("## [1.0.0]\n\n- Loose entry.\n", "no ### category"),
        ("## [1.0.0]\n", "no release notes"),
    ):
        with pytest.raises(ValueError, match=message):
            release_notes(changelog, "1.0.0")


def test_check_release_validates_without_building(tmp_path: Path) -> None:
    """The release workflow's preflight: a wrong tag, version or CHANGELOG fails before verify."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for relative, content in {
        "harness/VERSION": "1.0.0\n",
        "README.md": "# Agent Harness\n",
        "CHANGELOG.md": "## [1.0.0]\n\n### Added\n\n- First.\n\n### Fixed\n\n- None.\n\n"
        "### Breaking Changes\n\n- None.\n",
    }.items():
        (repo / relative).parent.mkdir(parents=True, exist_ok=True)
        (repo / relative).write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)

    notes, files = check_release(repo, "v1.0.0")

    assert "First." in notes
    assert files == ["README.md", "harness/VERSION"]
    assert not (repo / "out").exists()
    for tag, message in (
        ("v1.0", "SemVer"),
        ("v1.0.0-rc1", "SemVer"),
        ("v1.0.1", "does not match"),
    ):
        with pytest.raises(ValueError, match=message):
            check_release(repo, tag)


def test_release_archive_carries_the_untracked_console_build(tmp_path: Path) -> None:
    """The SPA build is gitignored, yet the release ships it (ADR 0029 §4, #1251)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    files = {
        "harness/VERSION": "1.0.0\n",
        "harness/console/frontend/.gitignore": "dist/\n",
        "README.md": "# Agent Harness\n",
        "CHANGELOG.md": "## [1.0.0]\n\n### Added\n\n- First release.\n",
    }
    for relative, content in files.items():
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)

    with pytest.raises(ValueError, match="index.html is missing"):
        build_release(repo, "v1.0.0", tmp_path / "none", require_console_build=True)

    build = repo / "harness/console/frontend/dist"
    (build / "assets").mkdir(parents=True)
    (build / "index.html").write_text("<!doctype html>\n", encoding="utf-8")
    (build / "assets/app.js").write_text("void 0;\n", encoding="utf-8")
    archive, _, _ = build_release(
        repo, "v1.0.0", tmp_path / "out", require_console_build=True
    )
    with tarfile.open(archive, "r:gz") as bundle:
        names = set(bundle.getnames())
    assert {
        "harness/console/frontend/dist/index.html",
        "harness/console/frontend/dist/assets/app.js",
    } <= names


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Release",
            "-c",
            "user.email=release@example.invalid",
            *args,
        ],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def test_check_passes_on_a_release_branch_cut_from_a_release_line(
    tmp_path: Path,
) -> None:
    """[R17] A release branch from release/2.2 with the assembled section passes --check for v2.2.4."""
    root = Path(__file__).resolve().parents[2]
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    for relative, content in {
        "harness/VERSION": "2.2.3\n",
        "pyproject.toml": '[project]\nname = "demo"\nversion = "2.2.3"\n',
        "README.md": "# Agent Harness\n",
        "CHANGELOG.md": "# Changelog\n\n## [2.2.3] - 2026-12-01\n\n### Fixed\n\n- Old fix. (#1)\n",
        ".harness/project.json": '{"release": {"version_files": ["harness/VERSION", "pyproject.toml"]}}\n',
    }.items():
        (repo / relative).parent.mkdir(parents=True, exist_ok=True)
        (repo / relative).write_text(content, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "chore: выпуск v2.2.3")
    _git(repo, "tag", "v2.2.3")
    _git(repo, "switch", "-q", "-c", "release/2.2", "v2.2.3")
    for issue, text in (
        (20, "- **Hotfix A:** Fixed A. (#20)"),
        (21, "- **Hotfix B:** Fixed B. (#21)"),
    ):
        fragment = repo / "changelog.d" / f"{issue}.md"
        fragment.parent.mkdir(exist_ok=True)
        fragment.write_text(
            f"---\nbump: patch\ncategory: Fixed\n---\n\n{text}\n", encoding="utf-8"
        )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "fix: два hotfix")
    _git(repo, "switch", "-q", "-c", "feature/issue-30-release-v2-2-4")

    cut = subprocess.run(
        [
            sys.executable,
            str(root / "skills/first-party/engineering/release/scripts/release_cut.py"),
            "apply",
            "--repo",
            str(repo),
            "--version",
            "2.2.4",
            "--date",
            "2026-12-21",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cut.returncode == 0, cut.stderr
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "chore: выпуск v2.2.4")
    (repo / "scripts").mkdir()
    shutil.copy2(root / "scripts/build_release.py", repo / "scripts/build_release.py")

    check = subprocess.run(
        [sys.executable, "scripts/build_release.py", "--tag", "v2.2.4", "--check"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )

    assert check.returncode == 0, check.stderr
    assert "v2.2.4: release checks passed" in check.stdout
    assert "Hotfix A" in release_notes(
        (repo / "CHANGELOG.md").read_text(encoding="utf-8"), "2.2.4"
    )


def test_check_passes_in_clean_clone_using_docs_settings_release_config(tmp_path: Path) -> None:
    """Clean clone without .harness/project.json reads docs/settings/project.json and passes --check."""
    root = Path(__file__).resolve().parents[2]
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    for relative, content in {
        "harness/VERSION": "2.2.3\n",
        "pyproject.toml": '[project]\nname = "demo"\nversion = "2.2.3"\n',
        "README.md": "# Agent Harness\n",
        "CHANGELOG.md": "# Changelog\n\n## [2.2.3] - 2026-12-01\n\n### Fixed\n\n- Old fix. (#1)\n",
        "docs/settings/project.json": (root / "docs/settings/project.json").read_text(
            encoding="utf-8"
        ),
        "changelog.d/99.md": "---\nbump: patch\ncategory: Fixed\n---\n\n- **Fix:** Fixed. (#99)\n",
    }.items():
        (repo / relative).parent.mkdir(parents=True, exist_ok=True)
        (repo / relative).write_text(content, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "chore: seed clean clone")

    release_cut = str(root / "skills/first-party/engineering/release/scripts/release_cut.py")
    plan = subprocess.run(
        [sys.executable, release_cut, "plan", "--repo", str(repo)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert plan.returncode == 0, plan.stderr
    assert '"version_files": [\n    "harness/VERSION",\n    "pyproject.toml"\n  ]' in plan.stdout

    cut = subprocess.run(
        [
            sys.executable,
            release_cut,
            "apply",
            "--repo",
            str(repo),
            "--version",
            "2.2.4",
            "--date",
            "2026-12-25",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cut.returncode == 0, cut.stderr
    (repo / "scripts").mkdir()
    shutil.copy2(root / "scripts/build_release.py", repo / "scripts/build_release.py")

    check = subprocess.run(
        [sys.executable, "scripts/build_release.py", "--tag", "v2.2.4", "--check"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )

    assert check.returncode == 0, check.stderr
    assert "v2.2.4: release checks passed" in check.stdout
