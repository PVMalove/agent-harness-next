"""Провайдеры версии, автоопределение корневого файла и разрешение `release.version_files`."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.release import (
    AmbiguousVersionFilesError,
    DivergentVersionsError,
    NoVersionFileError,
    ReleaseConfig,
    VersionFileError,
    VersionNotFoundError,
    detect_version_files,
    provider_for,
    resolve_version_files,
)

CSPROJ_BEFORE = (
    '<Project Sdk="Microsoft.NET.Sdk">\r\n'
    "  <PropertyGroup>\r\n"
    "    <TargetFramework>net8.0</TargetFramework>\r\n"
    "    <Version>1.2.3</Version>\r\n"
    "  </PropertyGroup>\r\n"
    "</Project>\r\n"
)

CASES = {
    "plain": ("VERSION", "1.2.3\n", "1.3.0\n"),
    "plain-no-newline": ("VERSION", "1.2.3", "1.3.0"),
    "pyproject": (
        "pyproject.toml",
        '[build-system]\nrequires = ["setuptools"]\n\n'
        '[project]\nname = "demo"\nversion = "1.2.3"  # keep\ndependencies = []\n\n'
        "[tool.ruff]\nline-length = 100\n",
        '[build-system]\nrequires = ["setuptools"]\n\n'
        '[project]\nname = "demo"\nversion = "1.3.0"  # keep\ndependencies = []\n\n'
        "[tool.ruff]\nline-length = 100\n",
    ),
    "cargo": (
        "Cargo.toml",
        "[package]\r\nname = 'demo'\r\nversion = '1.2.3'\r\nedition = \"2021\"\r\n\r\n"
        '[dependencies]\r\nserde = { version = "1.0.0" }\r\n',
        "[package]\r\nname = 'demo'\r\nversion = '1.3.0'\r\nedition = \"2021\"\r\n\r\n"
        '[dependencies]\r\nserde = { version = "1.0.0" }\r\n',
    ),
    "cargo-workspace": (
        "Cargo.toml",
        '[workspace]\nmembers = ["a"]\n\n[workspace.package]\nversion = "1.2.3"\n',
        '[workspace]\nmembers = ["a"]\n\n[workspace.package]\nversion = "1.3.0"\n',
    ),
    "package_json": (
        "package.json",
        '{\n  "name": "demo",\n  "engines": {"version": "9.9.9"},\n'
        '  "version": "1.2.3",\n  "description": "say \\"version\\": \\"0.0.1\\""\n}',
        '{\n  "name": "demo",\n  "engines": {"version": "9.9.9"},\n'
        '  "version": "1.3.0",\n  "description": "say \\"version\\": \\"0.0.1\\""\n}',
    ),
    "gradle": (
        "gradle.properties",
        "# version=0.0.1\norg.gradle.jvmargs=-Xmx2g\nversion : 1.2.3\ngroup=demo\n",
        "# version=0.0.1\norg.gradle.jvmargs=-Xmx2g\nversion : 1.3.0\ngroup=demo\n",
    ),
    "csproj": ("Demo.csproj", CSPROJ_BEFORE, CSPROJ_BEFORE.replace("1.2.3", "1.3.0")),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_version_provider_reads_and_writes_only_the_version(
    tmp_path: Path, case: str
) -> None:
    name, before, after = CASES[case]
    path = tmp_path / name
    path.write_bytes(before.encode("utf-8"))
    provider = provider_for(path)

    assert provider.read(path) == "1.2.3"
    provider.write(path, "1.3.0")

    assert path.read_bytes() == after.encode("utf-8")
    assert provider.read(path) == "1.3.0"


def test_version_provider_rejects_non_semver_write_without_touching_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "VERSION"
    path.write_text("1.2.3\n", encoding="utf-8")

    with pytest.raises(VersionFileError):
        provider_for(path).write(path, "v1.3")

    assert path.read_text(encoding="utf-8") == "1.2.3\n"


def test_version_provider_rejects_non_semver_read(tmp_path: Path) -> None:
    path = tmp_path / "VERSION"
    path.write_text("latest\n", encoding="utf-8")

    with pytest.raises(VersionFileError):
        provider_for(path).read(path)


def test_version_provider_pyproject_dynamic_version_is_not_found(
    tmp_path: Path,
) -> None:
    path = tmp_path / "pyproject.toml"
    path.write_text(
        '[project]\nname = "demo"\ndynamic = ["version"]\n', encoding="utf-8"
    )

    with pytest.raises(VersionNotFoundError):
        provider_for(path).read(path)


def test_version_provider_package_json_nested_version_only_is_not_found(
    tmp_path: Path,
) -> None:
    path = tmp_path / "package.json"
    path.write_text(
        '{"name": "demo", "engines": {"version": "1.2.3"}}', encoding="utf-8"
    )

    with pytest.raises(VersionNotFoundError):
        provider_for(path).read(path)


def test_version_provider_csproj_with_two_versions_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "Demo.csproj"
    path.write_text(
        "<Project><PropertyGroup><Version>1.2.3</Version></PropertyGroup>"
        "<PropertyGroup><Version>1.2.4</Version></PropertyGroup></Project>",
        encoding="utf-8",
    )

    with pytest.raises(VersionFileError):
        provider_for(path).read(path)


def test_version_provider_cargo_workspace_inherited_version_is_not_found(
    tmp_path: Path,
) -> None:
    path = tmp_path / "Cargo.toml"
    path.write_text(
        '[package]\nname = "a"\nversion.workspace = true\n', encoding="utf-8"
    )

    with pytest.raises(VersionNotFoundError):
        provider_for(path).read(path)


def test_version_provider_inline_toml_version_is_not_guessed(tmp_path: Path) -> None:
    path = tmp_path / "pyproject.toml"
    path.write_text(
        'project = { name = "demo", version = "1.2.3" }\n', encoding="utf-8"
    )

    with pytest.raises(VersionFileError):
        provider_for(path).write(path, "1.3.0")

    assert "1.2.3" in path.read_text(encoding="utf-8")


def test_version_provider_unknown_file_name_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(VersionFileError):
        provider_for(tmp_path / "setup.cfg")


def test_version_provider_broken_file_names_the_file(tmp_path: Path) -> None:
    path = tmp_path / "package.json"
    path.write_text("{broken", encoding="utf-8")

    with pytest.raises(VersionFileError, match="package.json"):
        provider_for(path).read(path)


def test_version_provider_detection_selects_the_single_candidate(
    tmp_path: Path,
) -> None:
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nversion = "0.4.0"\n', encoding="utf-8"
    )
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "VERSION").write_text("9.9.9\n", encoding="utf-8")

    assert detect_version_files(tmp_path) == ("Cargo.toml",)


def test_version_provider_detection_skips_manifests_without_version(
    tmp_path: Path,
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.ruff]\nline-length = 100\n", encoding="utf-8"
    )
    (tmp_path / "package.json").write_text('{"version": "1.0.0"}', encoding="utf-8")

    assert detect_version_files(tmp_path) == ("package.json",)


def test_version_provider_detection_stops_on_several_candidates(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nversion = "1.0.0"\n', encoding="utf-8"
    )
    (tmp_path / "package.json").write_text('{"version": "1.0.0"}', encoding="utf-8")
    config = ReleaseConfig()

    with pytest.raises(AmbiguousVersionFilesError) as caught:
        resolve_version_files(tmp_path, config)

    assert caught.value.candidates == ("package.json", "pyproject.toml")
    assert "package.json" in str(caught.value)
    assert "pyproject.toml" in str(caught.value)
    assert "release.version_files" in str(caught.value)


def test_version_provider_detection_without_candidates_is_an_error(
    tmp_path: Path,
) -> None:
    with pytest.raises(NoVersionFileError):
        resolve_version_files(tmp_path, ReleaseConfig())


def test_version_provider_listed_files_override_detection(tmp_path: Path) -> None:
    (tmp_path / "harness").mkdir()
    (tmp_path / "harness" / "VERSION").write_text("2.2.3\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nversion = "2.2.3"\n', encoding="utf-8"
    )
    (tmp_path / "package.json").write_text('{"version": "0.0.1"}', encoding="utf-8")
    config = ReleaseConfig(version_files=("harness/VERSION", "pyproject.toml"))

    resolution = resolve_version_files(tmp_path, config)

    assert resolution.files == ("harness/VERSION", "pyproject.toml")
    assert resolution.version == "2.2.3"


def test_version_provider_listed_files_with_divergent_versions_name_each(
    tmp_path: Path,
) -> None:
    (tmp_path / "harness").mkdir()
    (tmp_path / "harness" / "VERSION").write_text("2.2.3\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nversion = "2.2.4"\n', encoding="utf-8"
    )
    config = ReleaseConfig(version_files=("harness/VERSION", "pyproject.toml"))

    with pytest.raises(DivergentVersionsError) as caught:
        resolve_version_files(tmp_path, config)

    assert caught.value.versions == {
        "harness/VERSION": "2.2.3",
        "pyproject.toml": "2.2.4",
    }
    message = str(caught.value)
    for fragment in ("harness/VERSION", "2.2.3", "pyproject.toml", "2.2.4"):
        assert fragment in message


def test_version_provider_listed_missing_file_is_an_error(tmp_path: Path) -> None:
    config = ReleaseConfig(version_files=("VERSION",))

    with pytest.raises(VersionFileError, match="VERSION"):
        resolve_version_files(tmp_path, config)
