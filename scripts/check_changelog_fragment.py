#!/usr/bin/env python3
"""CI-проверка PR тикета на фрагмент changelog (#1540, ADR 0053).

Обёртка над `harness.release.check_pull_request`: читает `git diff base...head` и тексты файлов
версии и фрагментов, печатает каждую причину отказа аннотацией `::error::` и завершается с кодом 1.
Файлы версии передаются только явно (`--version-file`): `.harness/project.json` в этом репозитории
не отслеживается git, а автоопределение неоднозначно. PR, который меняет только документацию,
фрагмента не требует; PR с заголовком «Выпуск vX.Y.Z» — выпуск релиза. Запуск из корня репозитория:
`python -m scripts.check_changelog_fragment ...`.
"""

from __future__ import annotations

import argparse
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

from harness.release import ChangedFile, ReleaseConfig, check_pull_request

RELEASE_TITLE = re.compile(r"Выпуск v\d+\.\d+\.\d+")
DOCS_DIRS = ("docs/", "site/")
ROOT_DOCS = frozenset({"README.md", "CONTEXT.md", "CONTEXT-MAP.md"})
GIT_TIMEOUT = 60


def _git(repo: Path, *args: str) -> str:
    # quotePath=false: a non-ASCII path stays as is in `--name-status`, never quoted and escaped.
    return subprocess.run(
        ("git", "-c", "core.quotePath=false", *args),
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=GIT_TIMEOUT,
    ).stdout


def _is_documentation(path: str) -> bool:
    return path.startswith(DOCS_DIRS) or path in ROOT_DOCS


def _needs_text(path: str, version_files: Sequence[str], config: ReleaseConfig) -> bool:
    return path in version_files or path.startswith(f"{config.fragments_dir}/")


def _changed_files(
    repo: Path,
    base: str,
    head: str,
    version_files: Sequence[str],
    config: ReleaseConfig,
) -> list[ChangedFile]:
    fork = _git(repo, "merge-base", base, head).strip()
    changes = []
    for line in _git(
        repo, "diff", "--name-status", "--no-renames", f"{fork}...{head}"
    ).splitlines():
        status, path = line.split("\t", 1)
        before = after = None
        if _needs_text(path, version_files, config):
            if status != "A":
                before = _git(repo, "show", f"{fork}:{path}")
            if status != "D":
                after = _git(repo, "show", f"{head}:{path}")
        changes.append(ChangedFile(path, status, before, after))
    return changes


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--base", required=True, help="the SHA of the PR target branch")
    parser.add_argument("--head", required=True, help="the SHA of the ticket branch")
    parser.add_argument(
        "--title-file", type=Path, required=True, help="a file with the PR title"
    )
    parser.add_argument(
        "--version-file",
        action="append",
        required=True,
        dest="version_files",
        help="a version file of the repository; repeat for each",
    )
    args = parser.parse_args(argv)

    config = ReleaseConfig()
    changes = _changed_files(
        args.repo, args.base, args.head, args.version_files, config
    )
    if changes and all(_is_documentation(change.path) for change in changes):
        print(
            "changelog-fragment: documentation-only pull request, no fragment required"
        )
        return 0
    title = args.title_file.read_text(encoding="utf-8")
    is_release_cut = RELEASE_TITLE.fullmatch(title.strip()) is not None
    reasons = check_pull_request(
        changes, is_release_cut, version_files=args.version_files, config=config
    )
    for reason in reasons:
        print(f"::error::{reason}")
    if reasons:
        return 1
    print("changelog-fragment: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
