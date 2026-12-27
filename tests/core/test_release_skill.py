"""The /release skill: `release_cut.py plan/apply` over `harness.release` and the SKILL.md contract."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from harness.bin.harness import package_files
from harness.release import (
    ReleaseConfig,
    ReleaseError,
    VersionFileError,
    load_release_config,
    sync_uv_lock_version,
)
from tests.core.test_developer_skill import _frontmatter, _section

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


def test_plan_stops_on_ambiguous_root_version_files_and_names_both(
    tmp_path: Path,
) -> None:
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


def test_plan_shows_the_computed_version_and_fragments_without_writing(
    tmp_path: Path,
) -> None:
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
    assert [
        (item["issue"], item["bump"], item["category"]) for item in plan["fragments"]
    ] == [
        (10, "patch", "Fixed"),
        (12, "minor", "Added"),
    ]
    assert plan["fragments"][0]["path"] == "changelog.d/10.md"
    assert plan["fragments"][1]["text"] == "- **New:** Added. (#12)"
    assert {
        path: path.read_bytes() for path in repo.rglob("*") if path.is_file()
    } == before


def test_apply_refuses_a_version_that_differs_from_the_plan_and_changes_nothing(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {**BASE, "changelog.d/10.md": _fragment("patch", "Fixed", "- Fix. (#10)")},
    )
    before = {path: path.read_bytes() for path in repo.rglob("*") if path.is_file()}

    result = _run(
        "apply", "--repo", str(repo), "--version", "2.3.0", "--date", "2026-12-21"
    )

    assert result.returncode == 1
    assert "2.2.4" in result.stderr
    assert {
        path: path.read_bytes() for path in repo.rglob("*") if path.is_file()
    } == before


def test_apply_assembles_the_section_removes_fragments_and_bumps_every_version_file(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            **BASE,
            "changelog.d/10.md": _fragment("patch", "Fixed", "- **Fix:** Fixed. (#10)"),
            "changelog.d/11.md": _fragment(
                "patch", "Changed", "- **Change:** Changed. (#11)"
            ),
        },
    )

    result = _run(
        "apply", "--repo", str(repo), "--version", "2.2.4", "--date", "2026-12-21"
    )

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


def test_apply_stops_on_divergent_version_files_and_lists_their_values(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            **BASE,
            "pyproject.toml": '[project]\nname = "demo"\nversion = "2.2.2"\n',
            "changelog.d/10.md": _fragment("patch", "Fixed", "- Fix. (#10)"),
        },
    )

    result = _run(
        "apply", "--repo", str(repo), "--version", "2.2.4", "--date", "2026-12-21"
    )

    assert result.returncode == 1
    assert "harness/VERSION=2.2.3" in result.stderr
    assert "pyproject.toml=2.2.2" in result.stderr
    assert (repo / "changelog.d/10.md").exists()


def test_clean_clone_release_cut_bumps_both_versions_and_syncs_uv_lock(
    tmp_path: Path,
) -> None:
    """Clean clone without .harness/project.json uses tracked release config and syncs uv.lock (#1588)."""
    clone = tmp_path / "clean-clone"
    for relative in (
        "docs/settings/project.json",
        "harness/VERSION",
        "pyproject.toml",
        "uv.lock",
        "CHANGELOG.md",
        "README.md",
        "scripts/build_release.py",
    ):
        target = clone / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, target)

    current = (clone / "harness/VERSION").read_text(encoding="utf-8").strip()
    major, minor, patch = (int(part) for part in current.split("."))
    expected_next = f"{major}.{minor}.{patch + 1}"

    fragment = clone / "changelog.d/9999.md"
    fragment.parent.mkdir(parents=True, exist_ok=True)
    fragment.write_text(
        _fragment(
            "patch",
            "Fixed",
            "- **[Тест]:** Проверка выпуска из чистого клона. (#9999)",
        ),
        encoding="utf-8",
    )

    subprocess.run(["git", "init", "-q", str(clone)], check=True)
    subprocess.run(["git", "add", "-A"], cwd=clone, check=True)

    plan_run = _run("plan", "--repo", str(clone))
    assert plan_run.returncode == 0, plan_run.stderr
    plan = json.loads(plan_run.stdout)
    assert plan["current"] == current
    assert plan["version"] == expected_next
    assert plan["version_files"] == ["harness/VERSION", "pyproject.toml"]

    apply_run = _run(
        "apply",
        "--repo",
        str(clone),
        "--version",
        expected_next,
        "--date",
        "2026-12-25",
    )
    assert apply_run.returncode == 0, apply_run.stderr
    report = json.loads(apply_run.stdout)
    assert report["version"] == expected_next
    assert report["changed"] == [
        "CHANGELOG.md",
        "harness/VERSION",
        "pyproject.toml",
        "uv.lock",
    ]
    assert (clone / "harness/VERSION").read_text(encoding="utf-8").strip() == expected_next
    assert f'version = "{expected_next}"' in (clone / "pyproject.toml").read_text(
        encoding="utf-8"
    )

    check_run = subprocess.run(
        [
            sys.executable,
            str(clone / "scripts/build_release.py"),
            "--tag",
            f"v{expected_next}",
            "--check",
        ],
        cwd=clone,
        capture_output=True,
        text=True,
        check=False,
    )
    assert check_run.returncode == 0, check_run.stderr

    lock_data = tomllib.loads((clone / "uv.lock").read_text(encoding="utf-8"))
    packages = lock_data.get("package", [])
    assert isinstance(packages, list)
    root_entries = [
        pkg
        for pkg in packages
        if isinstance(pkg, dict)
        and pkg.get("name") == "claude-agent-harness"
        and pkg.get("source") == {"virtual": "."}
    ]
    assert len(root_entries) == 1
    assert root_entries[0].get("version") == expected_next

    if shutil.which("uv") is not None:
        uv_env = {**os.environ, "UV_CACHE_DIR": str(tmp_path / "uv-cache")}
        uv_check = subprocess.run(
            ["uv", "lock", "--check", "--offline"],
            cwd=clone,
            env=uv_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert uv_check.returncode == 0, uv_check.stderr


def test_load_release_config_falls_back_to_docs_settings(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/settings/project.json": json.dumps(
                {
                    "release": {
                        "version_files": ["harness/VERSION", "pyproject.toml"],
                        "changelog": "HISTORY.md",
                        "fragments_dir": "changes.d",
                    }
                }
            )
        },
    )

    assert load_release_config(repo) == ReleaseConfig(
        version_files=("harness/VERSION", "pyproject.toml"),
        changelog="HISTORY.md",
        fragments_dir="changes.d",
    )


def test_load_release_config_merges_explicit_primary_fields_with_fallback(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            ".harness/project.json": json.dumps({"release": {"changelog": "CUSTOM.md"}}),
            "docs/settings/project.json": json.dumps(
                {
                    "release": {
                        "version_files": ["harness/VERSION", "pyproject.toml"],
                        "changelog": "HISTORY.md",
                        "fragments_dir": "changes.d",
                    }
                }
            ),
        },
    )

    assert load_release_config(repo) == ReleaseConfig(
        version_files=("harness/VERSION", "pyproject.toml"),
        changelog="CUSTOM.md",
        fragments_dir="changes.d",
    )


def test_load_release_config_prefers_primary_version_files_without_reading_fallback(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            ".harness/project.json": json.dumps({"release": {"version_files": ["VERSION"]}}),
            "docs/settings/project.json": "{not valid json",
        },
    )

    assert load_release_config(repo) == ReleaseConfig(version_files=("VERSION",))


def test_load_release_config_fails_closed_on_invalid_fallback(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            ".harness/project.json": json.dumps({"release": {}}),
            "docs/settings/project.json": json.dumps({"release": {"version_files": "VERSION"}}),
        },
    )

    with pytest.raises(ReleaseError, match=r"docs/settings/project\.json"):
        load_release_config(repo)


def test_load_release_config_fails_closed_on_invalid_primary(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {".harness/project.json": "{invalid json"})

    with pytest.raises(ReleaseError, match=r"\.harness/project\.json"):
        load_release_config(repo)


def test_load_release_config_returns_defaults_without_either_file(tmp_path: Path) -> None:
    assert load_release_config(tmp_path) == ReleaseConfig()


def test_sync_uv_lock_version_returns_none_without_lock_file(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "demo"\nversion = "1.0.0"\n', encoding="utf-8")

    assert sync_uv_lock_version(pyproject, "1.0.1") is None


@pytest.mark.parametrize("source_expr", ['{ virtual = "." }', '{ editable = "." }', '{ directory = "." }'])
def test_sync_uv_lock_version_normalizes_name_and_preserves_other_packages(
    tmp_path: Path,
    source_expr: str,
) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "My_Demo.App"\nversion = "1.2.4"\n', encoding="utf-8")
    lock = tmp_path / "uv.lock"
    lock.write_text(
        "version = 1\n\n"
        "[[package]]\n"
        'name = "other-pkg"\n'
        'version = "1.2.3"\n'
        'source = { registry = "https://pypi.org/simple" }\n\n'
        "[[package]]\n"
        'name = "my-demo-app"\n'
        'version = "1.2.3"\n'
        f"source = {source_expr}\n",
        encoding="utf-8",
    )

    assert sync_uv_lock_version(pyproject, "1.2.4") == lock
    parsed = tomllib.loads(lock.read_text(encoding="utf-8"))
    assert parsed["package"][0]["version"] == "1.2.3"
    assert parsed["package"][1]["version"] == "1.2.4"


def test_sync_uv_lock_version_rejects_missing_or_duplicate_local_package(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "demo"\nversion = "1.0.1"\n', encoding="utf-8")
    lock = tmp_path / "uv.lock"
    original_missing = (
        "version = 1\n\n"
        "[[package]]\n"
        'name = "demo"\n'
        'version = "1.0.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
    )
    lock.write_text(original_missing, encoding="utf-8")

    with pytest.raises(VersionFileError, match="expected 1 local root package"):
        sync_uv_lock_version(pyproject, "1.0.1")
    assert lock.read_text(encoding="utf-8") == original_missing

    original_duplicate = (
        "version = 1\n\n"
        "[[package]]\n"
        'name = "demo"\n'
        'version = "1.0.0"\n'
        'source = { virtual = "." }\n\n'
        "[[package]]\n"
        'name = "demo"\n'
        'version = "1.0.0"\n'
        'source = { editable = "." }\n'
    )
    lock.write_text(original_duplicate, encoding="utf-8")

    with pytest.raises(VersionFileError, match="expected 1 local root package"):
        sync_uv_lock_version(pyproject, "1.0.1")
    assert lock.read_text(encoding="utf-8") == original_duplicate


def test_sync_uv_lock_version_rejects_corrupted_lock_file(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "demo"\nversion = "1.0.1"\n', encoding="utf-8")
    lock = tmp_path / "uv.lock"
    lock.write_text("[[package]\nbroken", encoding="utf-8")

    with pytest.raises(VersionFileError, match="cannot parse TOML"):
        sync_uv_lock_version(pyproject, "1.0.1")


def test_sync_uv_lock_version_skips_registry_package_with_same_name(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "demo"\nversion = "2.0.1"\n', encoding="utf-8")
    lock = tmp_path / "uv.lock"
    lock.write_text(
        "version = 1\n\n"
        "[[package]]\n"
        'name = "demo"\n'
        'version = "2.0.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n\n'
        "[[package]]\n"
        'name = "demo"\n'
        'version = "2.0.0"\n'
        'source = { virtual = "." }\n',
        encoding="utf-8",
    )

    assert sync_uv_lock_version(pyproject, "2.0.1") == lock
    parsed = tomllib.loads(lock.read_text(encoding="utf-8"))
    assert parsed["package"][0]["version"] == "2.0.0"
    assert parsed["package"][1]["version"] == "2.0.1"


SKILL = SKILL_DIR / "SKILL.md"


def _skill_text() -> str:
    return " ".join(SKILL.read_text(encoding="utf-8").split())


def test_release_skill_is_explicit_only_and_names_the_line_option() -> None:
    fields = _frontmatter(SKILL)
    assert fields["name"] == "release"
    assert fields["disable-model-invocation"] == "true"
    assert "--line X.Y" in fields["description"]
    codex = (SKILL_DIR / "agents/openai.yaml").read_text(encoding="utf-8")
    assert "allow_implicit_invocation: false" in codex


def test_release_shows_the_plan_before_the_first_yes_and_writes_only_after_it() -> None:
    plan = _section(SKILL, "2. Show the plan")
    assert "`release_cut.py plan" in plan
    assert "computed version" in plan
    assert "every fragment" in plan
    assert "first confirmation" in plan
    assert "before any tracker or Git write" in plan
    ticket = _section(SKILL, "3. Create the release ticket and branch")
    assert "Only after the first confirmation" in ticket
    assert "`type::chore`" in ticket
    assert "`Release vX.Y.Z`" in ticket
    assert "from the recorded SHA of the released branch" in ticket
    text = _skill_text()
    assert text.index("first confirmation") < text.index("gh issue create")
    assert text.index("gh issue create") < text.index("`release_cut.py apply")


def test_release_opens_the_pr_only_after_a_separate_second_yes() -> None:
    pr = _section(SKILL, "5. Confirm and open the release PR")
    assert "second, separate confirmation" in pr
    assert "never merged with the first" in pr
    assert "`pr::ticket`" in pr and "`type::chore`" in pr
    text = _skill_text()
    assert text.index("second, separate confirmation") < text.index("gh pr create")


def test_release_pr_title_is_exactly_the_ticket_title_that_ci_recognizes() -> None:
    pr = _section(SKILL, "5. Confirm and open the release PR")
    assert "exactly the ticket title" in pr
    assert "`Выпуск vX.Y.Z`" in pr
    assert "no prefix" in pr
    assert "--title 'Release vX.Y.Z'" not in pr
    assert "--title '<ticket-title>'" in pr
    assert "--title '<title>' --label pr::ticket" not in pr
    for page in ("site/docs/skills/release.md", "site/docs/skills/release.en.md"):
        assert "<ticket-title>" in (ROOT / page).read_text(encoding="utf-8"), page
    releases_ru = " ".join(
        (ROOT / "site/docs/agents/releases.md").read_text(encoding="utf-8").split()
    )
    assert (
        "Заголовок PR выпуска в точности совпадает с заголовком тикета" in releases_ru
    )
    releases_en = " ".join(
        (ROOT / "site/docs/agents/releases.en.md").read_text(encoding="utf-8").split()
    )
    assert "The release PR title is exactly the ticket title" in releases_en


def test_release_requires_a_full_run_on_the_final_sha_before_merge() -> None:
    full = _section(SKILL, "6. Require the full run before merge")
    assert "`/qa-gate`" in full
    assert "full CI" in full
    assert "final SHA" in full
    assert "`ticket-impact`" in full
    assert "must not be merged" in full
    assert "Never merge" in _skill_text()


def test_release_offers_the_sync_pr_chain_after_the_merge_and_the_tag() -> None:
    sync = _section(SKILL, "7. Offer the Sync-PR chain")
    assert "`vX.Y.Z` tag exists" in sync
    assert "into `base_branch`" in sync
    assert "each open `integration/*` branch" in sync
    assert "after its merge" in sync
    assert "`pr::sync`" in sync
    assert "no `type::*` label" in sync
    assert "no closing keyword" in sync
    assert "separate confirmation" in sync
    assert "never directly into an `integration/*` branch" in sync


def test_engineering_suite_ships_the_release_skill_and_its_script() -> None:
    files = package_files(["engineering-suite"])
    for relative in ("release/SKILL.md", "release/scripts/release_cut.py"):
        assert (
            files[f".harness/skills/{relative}"]
            == (SKILL_DIR.parent / relative).read_bytes()
        )
