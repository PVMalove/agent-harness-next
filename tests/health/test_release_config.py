"""Объект `release` в `.harness/project.json`: схема, шаблон, валидатор и предупреждение health."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.health import project_files
from harness.health.checks import files as checks
from harness.health.context import HealthContext
from harness.release import (
    RELEASE_PATH_PATTERN,
    VERSION_FILE_PATTERN,
    ReleaseConfig,
    parse_release,
)

_PROJECT_TEMPLATE_DIR = Path(__file__).resolve().parents[2] / "harness" / "project"

_VALID_PROJECT: dict[str, object] = {
    "language": "ru",
    "base_branch": "main",
    "branch_pattern": "^feature/.+",
    "qa_gate_commands": ["make lint"],
}


def _problems(release: object) -> list[str]:
    problems: list[str] = []
    project_files.validate_project_data(
        {**_VALID_PROJECT, "release": release}, problems
    )
    return problems


def _write_project(repo: Path, data: dict[str, object]) -> None:
    (repo / ".harness").mkdir(exist_ok=True)
    (repo / ".harness" / "project.json").write_text(json.dumps(data), encoding="utf-8")


def test_release_valid_object_is_accepted() -> None:
    release = {"version_files": ["harness/VERSION", "pyproject.toml", "src/App.csproj"]}

    assert (
        _problems(
            {**release, "changelog": "CHANGELOG.md", "fragments_dir": "changelog.d"}
        )
        == []
    )


@pytest.mark.parametrize(
    "release",
    [
        pytest.param({"version_files": "VERSION"}, id="not-a-list"),
        pytest.param({"version_files": []}, id="empty-list"),
        pytest.param({"version_files": ["VERSION"], "owner": "x"}, id="unknown-field"),
        pytest.param({"version_files": ["../VERSION"]}, id="parent-segment"),
        pytest.param({"version_files": ["/VERSION"]}, id="absolute"),
        pytest.param({"version_files": ["setup.cfg"]}, id="unsupported-name"),
        pytest.param({"version_files": ["VERSION", "VERSION"]}, id="duplicate"),
        pytest.param({"changelog": "docs/"}, id="changelog-trailing-slash"),
        pytest.param({"fragments_dir": 1}, id="fragments-not-string"),
        pytest.param(["VERSION"], id="not-an-object"),
    ],
)
def test_release_invalid_object_is_rejected(release: object) -> None:
    problems = _problems(release)

    assert len(problems) == 1
    assert problems[0].startswith(".harness/project.json release")


def test_release_defaults_without_object() -> None:
    assert parse_release({}) == ReleaseConfig(None, "CHANGELOG.md", "changelog.d")


def test_release_schema_matches_the_parser_contract() -> None:
    schema = json.loads(
        _PROJECT_TEMPLATE_DIR.joinpath("project.schema.json").read_text("utf-8")
    )
    release = schema["properties"]["release"]

    assert "release" in project_files.PROJECT_JSON_ALLOWED_FIELDS
    assert release["type"] == "object"
    assert release["additionalProperties"] is False
    assert "required" not in release
    assert set(release["properties"]) == {"version_files", "changelog", "fragments_dir"}
    version_files = release["properties"]["version_files"]
    assert version_files["type"] == "array"
    assert version_files["minItems"] == 1
    assert version_files["uniqueItems"] is True
    assert version_files["items"]["pattern"] == VERSION_FILE_PATTERN
    for key in ("changelog", "fragments_dir"):
        assert release["properties"][key]["pattern"] == RELEASE_PATH_PATTERN


def test_release_template_keeps_auto_detection() -> None:
    template = _PROJECT_TEMPLATE_DIR.joinpath("project.json.tmpl").read_text("utf-8")
    start = template.index('"release"')
    release = json.loads(
        template[template.index("{", start) : template.index("}", start) + 1]
    )

    assert release == {"changelog": "CHANGELOG.md", "fragments_dir": "changelog.d"}
    assert parse_release({"release": release}) == ReleaseConfig()


def test_release_health_reports_validator_error(tmp_path: Path) -> None:
    _write_project(
        tmp_path, {**_VALID_PROJECT, "release": {"version_files": "VERSION"}}
    )

    result = checks.check_project_json(
        HealthContext(repo=tmp_path, lock=None, online=False)
    )

    assert result.status == "fail"
    assert "release.version_files" in result.message


def test_release_health_warns_on_ambiguous_auto_detection(tmp_path: Path) -> None:
    _write_project(tmp_path, dict(_VALID_PROJECT))
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nversion = "1.0.0"\n', encoding="utf-8"
    )
    (tmp_path / "package.json").write_text('{"version": "1.0.0"}', encoding="utf-8")

    result = checks.check_project_json(
        HealthContext(repo=tmp_path, lock=None, online=False)
    )

    assert result.status == "warn"
    assert "package.json" in result.message
    assert "pyproject.toml" in result.message
    assert result.fix is not None
    assert "release.version_files" in result.fix.text


def test_release_health_listed_files_suppress_the_warning(tmp_path: Path) -> None:
    _write_project(
        tmp_path, {**_VALID_PROJECT, "release": {"version_files": ["package.json"]}}
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nversion = "1.0.0"\n', encoding="utf-8"
    )
    (tmp_path / "package.json").write_text('{"version": "1.0.0"}', encoding="utf-8")

    result = checks.check_project_json(
        HealthContext(repo=tmp_path, lock=None, online=False)
    )

    assert result.status == "ok"


def test_release_health_single_candidate_is_ok(tmp_path: Path) -> None:
    _write_project(tmp_path, dict(_VALID_PROJECT))
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nversion = "1.0.0"\n', encoding="utf-8"
    )

    result = checks.check_project_json(
        HealthContext(repo=tmp_path, lock=None, online=False)
    )

    assert result.status == "ok"


def test_repo_docs_settings_release_config_passes_health_check(tmp_path: Path) -> None:
    """Tracked docs/settings/project.json defines both version files and passes project.json health."""
    repo_root = Path(__file__).resolve().parents[2]
    data = json.loads((repo_root / "docs/settings/project.json").read_text(encoding="utf-8"))

    assert data["release"]["version_files"] == ["harness/VERSION", "pyproject.toml"]
    problems: list[str] = []
    project_files.validate_project_data(data, problems)
    assert problems == []

    _write_project(tmp_path, data)
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n', encoding="utf-8")
    (tmp_path / "package.json").write_text('{"version": "1.0.0"}', encoding="utf-8")

    result = checks.check_project_json(HealthContext(repo=tmp_path, lock=None, online=False))

    assert result.status == "ok"


def test_release_health_uses_docs_settings_fallback_to_suppress_warning(tmp_path: Path) -> None:
    _write_project(tmp_path, dict(_VALID_PROJECT))
    fallback = tmp_path / "docs/settings/project.json"
    fallback.parent.mkdir(parents=True)
    fallback.write_text(
        json.dumps({"release": {"version_files": ["harness/VERSION", "pyproject.toml"]}}),
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n', encoding="utf-8")
    (tmp_path / "package.json").write_text('{"version": "1.0.0"}', encoding="utf-8")

    result = checks.check_project_json(HealthContext(repo=tmp_path, lock=None, online=False))

    assert result.status == "ok"
