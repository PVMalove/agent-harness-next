"""Changelog fragments: format, writing, validation, next version and section assembly."""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from harness.release import (
    KEEP_A_CHANGELOG,
    AssembledRelease,
    ChangelogFormat,
    FragmentError,
    KeepAChangelog,
    NoFragmentsError,
    ReleaseConfig,
    ReleaseError,
    assemble_release,
    next_version,
    parse_fragment,
    read_fragments,
    validate_fragment,
    write_fragment,
)


def _fragment(bump: str, category: str, text: str) -> str:
    return f"---\nbump: {bump}\ncategory: {category}\n---\n\n{text}\n"


def test_changelog_fragment_write_overwrites_one_file(tmp_path: Path) -> None:
    directory = tmp_path / "changelog.d"
    first = write_fragment(
        directory, 1537, "patch", "Fixed", "- **[Первый текст]:** Исправлено. (#1537)"
    )
    second = write_fragment(
        directory, 1537, "patch", "Fixed", "- **[Второй текст]:** Исправлено. (#1537)"
    )

    assert first == second == directory / "1537.md"
    assert sorted(path.name for path in directory.iterdir()) == ["1537.md"]
    fragment = validate_fragment(second)
    assert (fragment.issue, fragment.bump, fragment.category) == (
        1537,
        "patch",
        "Fixed",
    )
    assert fragment.text == "- **[Второй текст]:** Исправлено. (#1537)"


def test_changelog_fragment_unknown_bump_names_file(tmp_path: Path) -> None:
    path = tmp_path / "1537.md"
    path.write_text(_fragment("huge", "Fixed", "- Текст. (#1537)"), encoding="utf-8")

    with pytest.raises(FragmentError, match=r"1537\.md.*huge"):
        validate_fragment(path)


def test_changelog_fragment_unknown_category_names_file(tmp_path: Path) -> None:
    path = tmp_path / "1537.md"
    path.write_text(_fragment("patch", "Misc", "- Текст. (#1537)"), encoding="utf-8")

    with pytest.raises(FragmentError, match=r"1537\.md.*Misc"):
        validate_fragment(path)


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("bump: patch\ncategory: Fixed\n---\n\n- Текст.\n", "1.md"),
        ("---\nbump: patch\n---\n\n- Текст.\n", "1.md"),
        ("---\nbump: patch\nbump: minor\ncategory: Fixed\n---\n\n- Текст.\n", "1.md"),
        ("---\nbump: patch\ncategory: Fixed\nextra: x\n---\n\n- Текст.\n", "1.md"),
        ("---\nbump: patch\ncategory: Fixed\n---\n\n", "1.md"),
        ("---\nbump: patch\ncategory: Fixed\n---\n\nТекст без маркера.\n", "1.md"),
        (_fragment("patch", "Fixed", "- Текст."), "notes.md"),
        (_fragment("patch", "Fixed", "- Текст."), "0.md"),
    ],
)
def test_changelog_fragment_malformed_raises_with_name(text: str, name: str) -> None:
    with pytest.raises(FragmentError, match=name.replace(".", r"\.")):
        parse_fragment(text, name)


def test_changelog_fragment_read_skips_readme_and_sorts_by_issue(
    tmp_path: Path,
) -> None:
    (tmp_path / "README.md").write_text("# Фрагменты\n", encoding="utf-8")
    (tmp_path / "20.md").write_text(
        _fragment("minor", "Added", "- Б. (#20)"), encoding="utf-8"
    )
    (tmp_path / "3.md").write_text(
        _fragment("patch", "Fixed", "- А. (#3)"), encoding="utf-8"
    )

    assert [fragment.issue for _, fragment in read_fragments(tmp_path)] == [3, 20]
    assert read_fragments(tmp_path / "missing") == ()

    (tmp_path / "notes.md").write_text(
        _fragment("patch", "Fixed", "- В."), encoding="utf-8"
    )
    with pytest.raises(FragmentError, match=r"notes\.md"):
        read_fragments(tmp_path)


@pytest.mark.parametrize(
    ("bumps", "expected"),
    [
        (["patch"], "2.2.4"),
        (["patch", "minor"], "2.3.0"),
        (["minor", "major", "patch"], "3.0.0"),
    ],
)
def test_changelog_fragment_next_version_takes_highest_bump(
    bumps: list[str], expected: str
) -> None:
    assert next_version("2.2.3", bumps) == expected


@pytest.mark.parametrize(
    ("current", "bumps"),
    [("2.2.3", []), ("2.2.3", ["huge"]), ("2.2.3-rc.1", ["patch"]), ("2.2", ["patch"])],
)
def test_changelog_fragment_next_version_rejects_invalid_input(
    current: str, bumps: list[str]
) -> None:
    with pytest.raises(ReleaseError):
        next_version(current, bumps)


CHANGELOG = (
    "# Changelog\n"
    "\n"
    "Все заметные изменения.\n"
    "\n"
    "## [2.2.3] - 2026-12-01\n"
    "\n"
    "### Fixed\n"
    "\n"
    "- **[Старое]:** Запись. (#1)\n"
)


def _release_repo(tmp_path: Path) -> Path:
    (tmp_path / "VERSION").write_text("2.2.3\n", encoding="utf-8")
    (tmp_path / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    fragments = tmp_path / "changelog.d"
    fragments.mkdir()
    (fragments / "README.md").write_text("# Фрагменты\n", encoding="utf-8")
    return tmp_path


def test_changelog_fragment_assemble_raises_minor(tmp_path: Path) -> None:
    from scripts.build_release import release_notes

    repo = _release_repo(tmp_path)
    fragments = repo / "changelog.d"
    write_fragment(
        fragments, 101, "patch", "Fixed", "- **[Исправление]:** Текст. (#101)"
    )
    write_fragment(fragments, 102, "minor", "Added", "- **[Новое]:** Текст. (#102)")

    result = assemble_release(repo, ReleaseConfig(), datetime.date(2026, 12, 18))

    assert isinstance(result, AssembledRelease)
    assert result.version == "2.3.0"
    assert result.removed == ("changelog.d/101.md", "changelog.d/102.md")
    text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [2.3.0] - 2026-12-18" in text
    assert text.index("## [2.3.0]") < text.index("## [2.2.3]")
    notes = release_notes(text, "2.3.0")
    assert "### Added" in notes and "### Fixed" in notes
    assert "### Changed" not in notes
    assert notes.index("### Added") < notes.index("### Fixed")
    assert sorted(path.name for path in fragments.iterdir()) == ["README.md"]
    assert (repo / "VERSION").read_text(encoding="utf-8") == "2.2.3\n"


def test_changelog_fragment_assemble_without_fragments_raises(tmp_path: Path) -> None:
    repo = _release_repo(tmp_path)

    with pytest.raises(NoFragmentsError):
        assemble_release(repo, ReleaseConfig(), datetime.date(2026, 12, 18))
    assert (repo / "CHANGELOG.md").read_text(encoding="utf-8") == CHANGELOG


@pytest.mark.parametrize(
    ("bump", "category", "bad"), [("huge", "Fixed", "huge"), ("patch", "Misc", "Misc")]
)
def test_changelog_fragment_assemble_names_invalid_file(
    tmp_path: Path, bump: str, category: str, bad: str
) -> None:
    repo = _release_repo(tmp_path)
    (repo / "changelog.d" / "1537.md").write_text(
        _fragment(bump, category, "- Текст. (#1537)"), encoding="utf-8"
    )

    with pytest.raises(FragmentError, match=rf"1537\.md.*{bad}"):
        assemble_release(repo, ReleaseConfig(), datetime.date(2026, 12, 18))
    assert (repo / "changelog.d" / "1537.md").exists()


def test_changelog_fragment_assemble_refuses_existing_section(tmp_path: Path) -> None:
    repo = _release_repo(tmp_path)
    write_fragment(repo / "changelog.d", 7, "patch", "Fixed", "- Текст. (#7)")
    (repo / "VERSION").write_text("2.2.2\n", encoding="utf-8")

    with pytest.raises(ReleaseError, match=r"2\.2\.3"):
        assemble_release(repo, ReleaseConfig(), datetime.date(2026, 12, 18))
    assert (repo / "changelog.d" / "7.md").exists()


def test_changelog_fragment_keep_a_changelog_appends_without_versions() -> None:
    fragment = parse_fragment(_fragment("patch", "Security", "- Текст. (#5)"), "5.md")
    changelog_format: ChangelogFormat = KEEP_A_CHANGELOG

    text = changelog_format.assemble(
        "# Changelog\n", "0.1.0", datetime.date(2026, 1, 2), [fragment]
    )

    assert isinstance(KEEP_A_CHANGELOG, KeepAChangelog)
    assert (
        text
        == "# Changelog\n\n## [0.1.0] - 2026-01-02\n\n### Security\n\n- Текст. (#5)\n"
    )
