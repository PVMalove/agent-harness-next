"""Ticket pull-request check: a changelog fragment is required; changelog and version edits are not."""

from __future__ import annotations

from harness.release import ChangedFile, check_pull_request

VERSION_FILES = ("harness/VERSION", "pyproject.toml")
FRAGMENT = (
    "---\nbump: patch\ncategory: Fixed\n---\n\n- **[Исправление]:** Текст. (#1537)\n"
)
CODE = ChangedFile("harness/release/fragments.py", "M")
FRAGMENT_FILE = ChangedFile("changelog.d/1537.md", "A", after=FRAGMENT)


def _pyproject(version: str, dependencies: str = "") -> str:
    return f'[project]\nname = "demo"\nversion = "{version}"\ndependencies = [{dependencies}]\n'


def test_changelog_fragment_ticket_pr_with_fragment_is_accepted() -> None:
    assert (
        check_pull_request([CODE, FRAGMENT_FILE], False, version_files=VERSION_FILES)
        == ()
    )


def test_changelog_fragment_missing_is_rejected() -> None:
    reasons = check_pull_request([CODE], False, version_files=VERSION_FILES)

    assert len(reasons) == 1
    assert "changelog.d" in reasons[0] and "fragment" in reasons[0]


def test_changelog_fragment_invalid_is_rejected_with_file_name() -> None:
    bad = ChangedFile(
        "changelog.d/1537.md", "A", after=FRAGMENT.replace("patch", "huge")
    )

    reasons = check_pull_request([CODE, bad], False, version_files=VERSION_FILES)

    assert any(
        "changelog.d/1537.md" in reason and "huge" in reason for reason in reasons
    )


def test_changelog_fragment_ticket_pr_editing_changelog_is_rejected() -> None:
    reasons = check_pull_request(
        [CODE, FRAGMENT_FILE, ChangedFile("CHANGELOG.md", "M")],
        False,
        version_files=VERSION_FILES,
    )

    assert len(reasons) == 1
    assert reasons[0].startswith("CHANGELOG.md:")


def test_changelog_fragment_ticket_pr_raising_version_is_rejected() -> None:
    diff = [
        CODE,
        FRAGMENT_FILE,
        ChangedFile("harness/VERSION", "M", before="2.2.3\n", after="2.2.4\n"),
        ChangedFile(
            "pyproject.toml", "M", before=_pyproject("2.2.3"), after=_pyproject("2.3.0")
        ),
    ]

    reasons = check_pull_request(diff, False, version_files=VERSION_FILES)

    assert [reason.split(":", 1)[0] for reason in reasons] == [
        "harness/VERSION",
        "pyproject.toml",
    ]


def test_changelog_fragment_pyproject_dependency_with_same_version_is_accepted() -> (
    None
):
    edit = ChangedFile(
        "pyproject.toml",
        "M",
        before=_pyproject("2.2.3"),
        after=_pyproject("2.2.3", '"requests"'),
    )

    assert (
        check_pull_request(
            [CODE, FRAGMENT_FILE, edit], False, version_files=VERSION_FILES
        )
        == ()
    )


def test_changelog_fragment_version_file_without_text_fails_closed() -> None:
    diff = [CODE, FRAGMENT_FILE, ChangedFile("harness/VERSION", "M")]

    reasons = check_pull_request(diff, False, version_files=VERSION_FILES)

    assert len(reasons) == 1 and reasons[0].startswith("harness/VERSION:")


def test_changelog_fragment_release_cut_is_accepted() -> None:
    diff = [
        ChangedFile("CHANGELOG.md", "M"),
        ChangedFile("harness/VERSION", "M", before="2.2.3\n", after="2.3.0\n"),
        ChangedFile("changelog.d/1537.md", "D"),
    ]

    assert check_pull_request(diff, True, version_files=VERSION_FILES) == ()
