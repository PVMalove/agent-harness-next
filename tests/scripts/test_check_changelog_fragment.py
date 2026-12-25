#!/usr/bin/env python3
"""Tests for scripts/check_changelog_fragment.py (#1540): the CI wrapper of the ticket PR check.

Each test builds a pull request in a temporary repository: `base` is the target branch, `head` the
ticket branch. The wrapper reads `git diff base...head`, so a change made on the target branch after
the fork never counts against the pull request. The version files are passed explicitly, as this
repository's CI does, because `.harness/project.json` is not tracked.
"""

from __future__ import annotations

import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts import check_changelog_fragment

VERSION_ARGS = ("--version-file", "harness/VERSION", "--version-file", "pyproject.toml")
FRAGMENT = (
    "---\nbump: patch\ncategory: Fixed\n---\n\n- **[Исправление]:** Текст. (#1540)\n"
)
_GIT = (
    "git",
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.invalid",
    "-c",
    "commit.gpgsign=false",
)


def _pyproject(version: str, dependencies: str = "") -> str:
    return f'[project]\nname = "demo"\nversion = "{version}"\ndependencies = [{dependencies}]\n'


class ChangelogFragmentCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name)
        self._git("init", "-q", "-b", "base")
        self._write(
            {
                "harness/VERSION": "2.2.3\n",
                "pyproject.toml": _pyproject("2.2.3"),
                "CHANGELOG.md": "# Changelog\n",
                "changelog.d/README.md": "# Фрагменты\n",
                "harness/code.py": "VALUE = 1\n",
                "docs/guide.md": "# Guide\n",
            }
        )
        self.base = self._commit("base")
        self._git("switch", "-q", "-c", "head")

    def _git(self, *args: str) -> str:
        return subprocess.run(
            (*_GIT, *args), cwd=self.repo, check=True, capture_output=True, text=True
        ).stdout.strip()

    def _write(self, files: dict[str, str]) -> None:
        for path, text in files.items():
            target = self.repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")

    def _commit(self, message: str) -> str:
        self._git("add", "-A")
        self._git("commit", "-q", "--allow-empty", "-m", message)
        return self._git("rev-parse", "HEAD")

    def _pull_request(
        self, files: dict[str, str], *, deleted: tuple[str, ...] = ()
    ) -> str:
        self._write(files)
        for path in deleted:
            (self.repo / path).unlink()
        return self._commit("ticket")

    def _check(
        self,
        head: str,
        *,
        title: str = "Правило developer о фрагменте",
        base: str | None = None,
        version_args: tuple[str, ...] = VERSION_ARGS,
    ) -> tuple[int, str]:
        title_file = self.repo.parent / f"{self.repo.name}-title.txt"
        self.addCleanup(title_file.unlink, missing_ok=True)
        title_file.write_text(f"{title}\n", encoding="utf-8")
        argv = [
            "--repo",
            str(self.repo),
            "--base",
            base or self.base,
            "--head",
            head,
            "--title-file",
            str(title_file),
            *version_args,
        ]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = check_changelog_fragment.main(argv)
        return code, out.getvalue()

    def test_a_ticket_pr_with_a_fragment_passes(self) -> None:
        head = self._pull_request(
            {"harness/code.py": "VALUE = 2\n", "changelog.d/1540.md": FRAGMENT}
        )

        code, output = self._check(head)

        self.assertEqual(code, 0, output)

    def test_a_ticket_pr_without_a_fragment_fails_with_the_reason(self) -> None:
        head = self._pull_request({"harness/code.py": "VALUE = 2\n"})

        code, output = self._check(head)

        self.assertEqual(code, 1)
        self.assertIn("::error::changelog.d: no changelog fragment", output)

    def test_a_ticket_pr_editing_the_changelog_fails_even_with_a_fragment(self) -> None:
        head = self._pull_request(
            {
                "CHANGELOG.md": "# Changelog\n\n## [2.2.4]\n",
                "changelog.d/1540.md": FRAGMENT,
            }
        )

        code, output = self._check(head)

        self.assertEqual(code, 1)
        self.assertIn(
            "::error::CHANGELOG.md: only a release cut edits the changelog", output
        )

    def test_a_ticket_pr_raising_harness_version_fails(self) -> None:
        head = self._pull_request(
            {"harness/VERSION": "2.2.4\n", "changelog.d/1540.md": FRAGMENT}
        )

        code, output = self._check(head)

        self.assertEqual(code, 1)
        self.assertIn(
            "::error::harness/VERSION: only a release cut changes the version", output
        )

    def test_a_ticket_pr_raising_the_pyproject_version_fails(self) -> None:
        head = self._pull_request(
            {"pyproject.toml": _pyproject("2.3.0"), "changelog.d/1540.md": FRAGMENT}
        )

        code, output = self._check(head)

        self.assertEqual(code, 1)
        self.assertIn(
            "::error::pyproject.toml: only a release cut changes the version", output
        )

    def test_a_pyproject_dependency_with_the_same_version_passes(self) -> None:
        head = self._pull_request(
            {
                "pyproject.toml": _pyproject("2.2.3", '"requests"'),
                "changelog.d/1540.md": FRAGMENT,
            }
        )

        code, output = self._check(head)

        self.assertEqual(code, 0, output)

    def test_the_version_files_are_required_and_never_detected(self) -> None:
        head = self._pull_request(
            {"harness/code.py": "VALUE = 2\n", "changelog.d/1540.md": FRAGMENT}
        )

        with (
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as raised,
        ):
            self._check(head, version_args=())

        self.assertEqual(raised.exception.code, 2)

    def test_an_invalid_fragment_fails_with_its_file_name(self) -> None:
        head = self._pull_request(
            {
                "harness/code.py": "VALUE = 2\n",
                "changelog.d/1540.md": FRAGMENT.replace("patch", "huge"),
            }
        )

        code, output = self._check(head)

        self.assertEqual(code, 1)
        self.assertRegex(output, r"::error::.*changelog\.d/1540\.md.*huge")

    def test_a_documentation_only_pr_passes_without_a_fragment(self) -> None:
        head = self._pull_request(
            {
                "docs/guide.md": "# Guide\n\nMore.\n",
                "site/docs/page.md": "# Page\n",
                "README.md": "# Readme\n",
                "CONTEXT.md": "# Context\n",
                "CONTEXT-MAP.md": "# Map\n",
            }
        )

        code, output = self._check(head)

        self.assertEqual(code, 0, output)

    def test_a_documentation_path_with_non_ascii_characters_is_documentation(
        self,
    ) -> None:
        head = self._pull_request({"docs/руководство.md": "# Руководство\n"})

        code, output = self._check(head)

        self.assertEqual(code, 0, output)

    def test_a_skill_markdown_change_is_not_documentation(self) -> None:
        head = self._pull_request(
            {"docs/guide.md": "# Guide\n\nMore.\n", "skills/demo/SKILL.md": "# Skill\n"}
        )

        code, output = self._check(head)

        self.assertEqual(code, 1)
        self.assertIn("no changelog fragment", output)

    def test_a_release_cut_titled_release_vxyz_may_edit_changelog_and_version(
        self,
    ) -> None:
        self._write({"changelog.d/1537.md": FRAGMENT})
        base = self._commit("fragment on the target branch")
        head = self._pull_request(
            {
                "CHANGELOG.md": "# Changelog\n\n## [2.2.4]\n",
                "harness/VERSION": "2.2.4\n",
                "pyproject.toml": _pyproject("2.2.4"),
            },
            deleted=("changelog.d/1537.md",),
        )

        code, output = self._check(head, title="Выпуск v2.2.4", base=base)

        self.assertEqual(code, 0, output)

    def test_a_title_that_only_mentions_a_release_is_a_ticket_pr(self) -> None:
        head = self._pull_request({"CHANGELOG.md": "# Changelog\n\n## [2.2.4]\n"})

        code, output = self._check(head, title="Подготовка: Выпуск v2.2.4 позже")

        self.assertEqual(code, 1)
        self.assertIn("CHANGELOG.md", output)

    def test_target_branch_changes_after_the_fork_do_not_count(self) -> None:
        head = self._pull_request(
            {"harness/code.py": "VALUE = 2\n", "changelog.d/1540.md": FRAGMENT}
        )
        self._git("switch", "-q", "base")
        self._write(
            {
                "CHANGELOG.md": "# Changelog\n\n## [2.2.4]\n",
                "harness/VERSION": "2.2.4\n",
            }
        )
        moved_base = self._commit("release on the target branch")

        code, output = self._check(head, base=moved_base)

        self.assertEqual(code, 0, output)


if __name__ == "__main__":
    unittest.main()
