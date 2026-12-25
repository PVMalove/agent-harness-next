#!/usr/bin/env python3
"""Focused public-contract tests for the standalone Context Package builder.

The default (offline, bundle-free) test run exercises Repo Map's minimal tier: no tree-sitter
grammar bundle is configured, so Repo Map returns empty `edges` and no `signatures` for every file
(ADR 0008 degradation). Graph widening, symbol-graph depth, and dependency-signature behaviour
that need real edges are therefore covered separately by the `HARNESS_PARSER_BUNDLE_DIR`-gated tests
below, following the pattern in tests/test_repo_map_tree_sitter.py: unset, they skip; set with a
missing bundle, they fail (an unavailable artifact is a failure, not a silent skip).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest

from harness.context_builder.context_builder import (
    ContextPackage,
    ContextPackageError,
    _dependency_context,
    _fallback_excerpt,
    _keywords_for,
    _python_sections,
    _redact_symbols,
    build_context_package,
    estimate_tokens,
)
from harness.errors import HarnessError
from harness.fmea.ids import FmeaId
from harness.token_estimator import TOKEN_ESTIMATOR_VERSION
from tests._support.git import run_git, write_files

MODULE_ROOT = Path(__file__).resolve().parents[2] / "harness" / "context_builder"
BUNDLE_ENV = "HARNESS_PARSER_BUNDLE_DIR"


def _run(*args: str, cwd: Path) -> None:
    """Выполнить команду git в указанной рабочей директории."""
    run_git(cwd, *args)


def _write(repo: Path, path: str, content: str) -> None:
    """Записать текстовый файл по указанному относительному пути в репозитории."""
    write_files(repo, {path: content})


def _head(repo: Path) -> str:
    """Получить хэш текущего HEAD-коммита репозитория."""
    return run_git(repo, "rev-parse", "HEAD")


class ContextBuilderFixture(unittest.TestCase):
    """Базовая фикстура для создания тестового git-репозитория с пакетом, тестом и ADR."""

    def setUp(self) -> None:
        """Инициализировать временный git-репозиторий и записать тестовые коммиты."""
        self._temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.repo = Path(self._temporary.name) / "repo"
        self.repo.mkdir()
        _run("init", "-q", cwd=self.repo)
        _run("config", "user.email", "test@example.invalid", cwd=self.repo)
        _run("config", "user.name", "Context Builder Test", cwd=self.repo)

        _write(self.repo, "pkg/base.py", "def helper():\n    return 1\n")
        _write(
            self.repo,
            "pkg/dependency.py",
            "from pkg import second_hop\n\n"
            "class Service:\n    pass\n\n"
            "def compose(value: int) -> Service:\n    return Service()\n\n"
            "async def fetch() -> None:\n    return None\n",
        )
        _write(
            self.repo,
            "pkg/second_hop.py",
            "def hidden_detail():\n    return 'not direct'\n",
        )
        _write(
            self.repo,
            "pkg/consumer.py",
            "from pkg import base\n\ndef use():\n    return base.helper()\n",
        )
        _write(
            self.repo,
            "pkg/indirect.py",
            "from pkg import consumer\n\ndef call():\n    return consumer.use()\n",
        )
        _write(
            self.repo,
            "tests/test_base.py",
            "from pkg import base\n\ndef test_helper():\n    assert base.helper() == 1\n",
        )
        _write(
            self.repo,
            "docs/adr/0001-base-module.md",
            "# Base module contract\n\nDescribes the base helper contract used across the pkg package.\n",
        )
        _run("add", ".", cwd=self.repo)
        _run("commit", "-qm", "feat: base module and its adr", cwd=self.repo)
        self.base_commit = _head(self.repo)

        _write(
            self.repo,
            "pkg/base.py",
            "from pkg import dependency\n\n\ndef helper():\n    return dependency.compose(2)\n",
        )
        _run("add", ".", cwd=self.repo)
        _run("commit", "-qm", "fix: change base helper return value", cwd=self.repo)
        self.candidate_commit = _head(self.repo)

    def tearDown(self) -> None:
        """Очистить временную директорию после выполнения теста."""
        self._temporary.cleanup()


class ContextBuilderTests(ContextBuilderFixture):
    def test_explicit_read_input_survives_a_changed_file_limit(self) -> None:
        package = build_context_package(
            self.repo,
            self.base_commit,
            self.candidate_commit,
            min_starting_files=1,
            max_starting_files=1,
            required_paths=["docs/adr/0001-base-module.md"],
        )
        self.assertEqual(
            [item.path for item in package.starting_files],
            ["docs/adr/0001-base-module.md"],
        )

    def test_explicit_read_inputs_cannot_exceed_the_starting_file_limit(self) -> None:
        with self.assertRaisesRegex(ContextPackageError, "starting files exceed"):
            build_context_package(
                self.repo,
                self.base_commit,
                self.candidate_commit,
                min_starting_files=1,
                max_starting_files=1,
                required_paths=["pkg/base.py", "docs/adr/0001-base-module.md"],
            )

    """Набор тестов для сборщика контекста при использовании минимального (безбандлового) уровня Repo Map."""

    def test_builds_diff_starting_files_cards_and_hashes(self) -> None:
        """Проверить сборку диффа, начальных файлов, карточек прецедентов и хэшей файлов."""
        package = build_context_package(
            self.repo,
            self.base_commit,
            self.candidate_commit,
            min_starting_files=1,
            max_starting_files=10,
        )

        self.assertEqual(package.base_commit, self.base_commit)
        self.assertEqual(package.candidate_commit, self.candidate_commit)
        self.assertIn("dependency.compose(2)", package.diff)
        self.assertIn("return 1", package.diff)

        paths = {item.path for item in package.starting_files}
        self.assertIn("pkg/base.py", paths)
        base_reason = next(
            item.reason for item in package.starting_files if item.path == "pkg/base.py"
        )
        self.assertIn("changed in diff", base_reason)

        # Repo Map has no grammar bundle configured, so it runs at minimal tier: no edges are
        # returned at all, and `symbol_graph` reflects that honestly instead of inventing a graph.
        self.assertEqual(
            package.symbol_graph["pkg/base.py"],
            {"imports": [], "imported_by": [], "references": [], "referenced_by": []},
        )
        self.assertEqual(package.related_tests, [])

        self.assertTrue(package.precedent_cards)
        self.assertEqual(package.precedent_cards[0].id, "0001-base-module")
        self.assertEqual(package.precedent_cards[0].title, "Base module contract")

        self.assertIn("pkg/base.py", package.file_hashes)
        self.assertGreater(package.size_bytes, 0)

        self.assertEqual(package.schema_version, 5)
        self.assertEqual(package.token_estimator_version, TOKEN_ESTIMATOR_VERSION)
        self.assertEqual(package.parser, "path-only")
        assert package.parser_provenance is not None
        self.assertEqual(package.parser_provenance["tier"], "minimal")
        self.assertEqual(package.parser_provenance["parser"], "path-only")
        self.assertIn("degradation_reason", package.parser_provenance)
        self.assertIn("token_estimator_version", package.parser_provenance)
        self.assertIsInstance(package.parser_provenance["parser_provenance"], dict)

    def test_the_default_no_policy_diff_still_includes_every_changed_file(self) -> None:
        """Проверить, что по умолчанию без политики diff включает каждый измененный файл."""
        _write(
            self.repo,
            "pkg/consumer.py",
            "from pkg import base\n\ndef use():\n    return base.helper() + 1\n",
        )
        _run("add", ".", cwd=self.repo)
        _run("commit", "-qm", "fix: also touch consumer", cwd=self.repo)
        candidate = _head(self.repo)

        package = build_context_package(
            self.repo, self.base_commit, candidate, min_starting_files=1
        )

        self.assertIn("dependency.compose(2)", package.diff)
        self.assertIn("base.helper() + 1", package.diff)

    def test_output_is_byte_identical_across_repeated_builds(self) -> None:
        """Проверить детерминированность вывода и побайтовое совпадение при повторной сборке."""
        first = build_context_package(
            self.repo, self.base_commit, self.candidate_commit, min_starting_files=1
        )
        second = build_context_package(
            self.repo, self.base_commit, self.candidate_commit, min_starting_files=1
        )

        self.assertEqual(first.to_json(), second.to_json())

    def test_fails_clearly_instead_of_truncating_when_the_size_limit_is_exceeded(
        self,
    ) -> None:
        """Проверить понятную ошибку вместо усечения при превышении лимита размера пакета."""
        with self.assertRaises(ContextPackageError):
            build_context_package(
                self.repo,
                self.base_commit,
                self.candidate_commit,
                min_starting_files=1,
                max_package_size_bytes=1,
            )

    def test_reports_a_deterministic_token_estimate_and_enforces_it(self) -> None:
        """Проверить детерминированную оценку токенов и соблюдение лимита токенов."""
        package = build_context_package(
            self.repo,
            self.base_commit,
            self.candidate_commit,
            min_starting_files=1,
            max_package_tokens=10_000,
        )

        self.assertGreater(package.estimated_tokens, 0)
        with self.assertRaisesRegex(ContextPackageError, "max_package_tokens"):
            build_context_package(
                self.repo,
                self.base_commit,
                self.candidate_commit,
                min_starting_files=1,
                max_package_tokens=1,
            )

    def _commit_mirror_pair(self, content: str) -> str:
        """Создать коммит с парой зеркальных (байт-в-байт идентичных) файлов."""
        _write(self.repo, "docs/agents/guide.md", content)
        _write(self.repo, "harness/project/docs-agents/guide.md", content)
        _run("add", ".", cwd=self.repo)
        _run("commit", "-qm", "docs: add a mirrored guide", cwd=self.repo)
        return _head(self.repo)

    def test_byte_identical_seed_files_are_counted_once_and_noted_as_a_mirror(
        self,
    ) -> None:
        """Проверить, что побайтово идентичные seed-файлы учитываются один раз и помечаются как зеркала."""
        guide = "".join(
            f"## Раздел {index}\n\nТекст раздела {index}.\n\n" for index in range(400)
        )
        snapshot = self._commit_mirror_pair(guide)
        one_copy = build_context_package(
            self.repo,
            snapshot,
            snapshot,
            min_starting_files=1,
            seed_paths=["docs/agents/guide.md"],
            max_package_tokens=None,
        )

        package = build_context_package(
            self.repo,
            snapshot,
            snapshot,
            min_starting_files=2,
            seed_paths=["docs/agents/guide.md", "harness/project/docs-agents/guide.md"],
            max_package_tokens=None,
        )

        reasons = {item.path: item.reason for item in package.starting_files}
        self.assertEqual(
            set(reasons),
            {"docs/agents/guide.md", "harness/project/docs-agents/guide.md"},
        )
        self.assertNotIn("mirror", reasons["docs/agents/guide.md"])
        self.assertIn(
            "byte-identical mirror of docs/agents/guide.md",
            reasons["harness/project/docs-agents/guide.md"],
        )
        # Only the second path's symbol-graph entry is added; its content is not charged again.
        self.assertLess(
            package.estimated_tokens - one_copy.estimated_tokens,
            estimate_tokens(guide) // 10,
        )

    def test_byte_identical_changed_files_are_counted_once(self) -> None:
        """Проверить, что побайтово идентичные измененные файлы тарифицируются один раз."""
        before = self._commit_mirror_pair("# Guide\n\nOld text.\n")
        guide = "# Guide\n\n" + "".join(f"Строка {index}.\n" for index in range(400))
        after = self._commit_mirror_pair(guide)

        package = build_context_package(
            self.repo, before, after, min_starting_files=2, max_package_tokens=None
        )

        reasons = {item.path: item.reason for item in package.starting_files}
        self.assertIn(
            "byte-identical mirror of docs/agents/guide.md",
            reasons["harness/project/docs-agents/guide.md"],
        )
        # The diff carries both hunks, but the full mirrored content is charged only once.
        self.assertLess(
            package.estimated_tokens,
            estimate_tokens(package.diff) + estimate_tokens(guide) * 1.5,
        )

    def _commit_large_guide(self) -> tuple[str, str]:
        """Создать коммит с большим markdown-руководством для тестов разбивки на разделы."""
        guide = (
            "# Guide\n\nIntro.\n\n"
            "## Первый раздел\n\n" + "Текст первого раздела.\n" * 300 + "\n"
            "```md\n## not a heading inside a fence\n```\n\n"
            "### Подраздел\n\n" + "Текст подраздела.\n" * 300 + "\n"
            "## Second\n\n" + "Second text.\n" * 300
        )
        _write(self.repo, "docs/guide.md", guide)
        _run("add", ".", cwd=self.repo)
        _run("commit", "-qm", "docs: add a large guide", cwd=self.repo)
        return _head(self.repo), guide

    def test_a_large_markdown_starting_file_is_seeded_as_a_section_index(
        self,
    ) -> None:
        """Проверить, что большой markdown-файл включается в виде индекса разделов."""
        snapshot, guide = self._commit_large_guide()
        lines = guide.split("\n")

        package = build_context_package(
            self.repo,
            snapshot,
            snapshot,
            min_starting_files=1,
            seed_paths=["docs/guide.md"],
            section_index_min_tokens=1_000,
        )

        (starting,) = package.starting_files
        self.assertIn("section index", starting.reason)
        self.assertEqual(
            [(section.heading, section.level) for section in starting.sections],
            [("Guide", 1), ("Первый раздел", 2), ("Подраздел", 3), ("Second", 2)],
        )
        first, sub, second = starting.sections[1:]
        self.assertEqual(lines[first.start_line - 1], "## Первый раздел")
        self.assertEqual(first.end_line, sub.start_line - 1)
        self.assertEqual(lines[second.start_line - 1], "## Second")
        self.assertEqual(second.end_line, len(lines))
        self.assertIn("docs/guide.md", package.file_hashes)
        self.assertLess(package.estimated_tokens, estimate_tokens(guide) // 10)

    def test_a_markdown_file_below_the_threshold_keeps_its_full_content(
        self,
    ) -> None:
        """Проверить, что markdown-файл меньше порогового размера сохраняет полное содержимое."""
        snapshot, guide = self._commit_large_guide()

        package = build_context_package(
            self.repo,
            snapshot,
            snapshot,
            min_starting_files=1,
            seed_paths=["docs/guide.md"],
            section_index_min_tokens=estimate_tokens(guide) + 1,
            max_package_tokens=None,
        )

        (starting,) = package.starting_files
        self.assertEqual(starting.sections, [])
        self.assertGreaterEqual(package.estimated_tokens, estimate_tokens(guide))

    def _commit_files(self, files: dict[str, str], message: str) -> str:
        """Закоммитить файлы и вернуть хэш коммита."""
        for path, text in files.items():
            _write(self.repo, path, text)
        _run("add", ".", cwd=self.repo)
        _run("commit", "-qm", message, cwd=self.repo)
        return _head(self.repo)

    def _commit_module(self, path: str, text: str, message: str) -> str:
        """Закоммитить один модуль и вернуть хэш коммита."""
        return self._commit_files({path: text}, message)

    def _seeded_package(
        self, snapshot: str, *, section_index_min_tokens: int | None
    ) -> ContextPackage:
        """Собрать пакет по одному стартовому файлу `pkg/big.py` из снимка `snapshot`."""
        return build_context_package(
            self.repo,
            snapshot,
            snapshot,
            min_starting_files=1,
            seed_paths=["pkg/big.py"],
            section_index_min_tokens=section_index_min_tokens,
        )

    @staticmethod
    def _large_module(functions: int = 60, body_lines: int = 40) -> str:
        """Собрать большой Python-модуль из функций с длинными телами."""
        return "import os\n\n\n" + "\n".join(
            f"def func_{index}():\n"
            + "".join(
                f"    value_{line} = os.sep + '{index}'\n" for line in range(body_lines)
            )
            + "    return value_0\n\n"
            for index in range(functions)
        )

    def test_a_large_python_starting_file_is_seeded_as_a_section_index(self) -> None:
        """Проверить, что большой Python-файл включается индексом символов, а не целиком."""
        module = self._large_module()
        snapshot = self._commit_module("pkg/big.py", module, "feat: add a big module")

        package = self._seeded_package(snapshot, section_index_min_tokens=1_000)

        (starting,) = package.starting_files
        self.assertIn("section index", starting.reason)
        self.assertEqual(starting.sections[0].heading, "module header")
        lines = module.split("\n")
        function = starting.sections[1]
        self.assertEqual(lines[function.start_line - 1], "def func_0():")
        self.assertIn("pkg/big.py", package.file_hashes)
        self.assertLess(package.estimated_tokens, estimate_tokens(module) // 10)

    def test_a_python_file_below_the_threshold_keeps_its_full_content(self) -> None:
        """Проверить, что Python-файл меньше порога остаётся целиком."""
        module = self._large_module()
        snapshot = self._commit_module("pkg/big.py", module, "feat: add a big module")

        package = self._seeded_package(
            snapshot, section_index_min_tokens=estimate_tokens(module) + 1
        )

        (starting,) = package.starting_files
        self.assertEqual(starting.sections, [])
        self.assertGreaterEqual(package.estimated_tokens, estimate_tokens(module))

    def test_a_python_file_whose_index_costs_more_than_the_file_stays_whole(
        self,
    ) -> None:
        """Проверить, что индекс не применяется, если он дороже самого файла."""
        # One-line bodies make each index entry (~70 bytes) larger than the function itself.
        module = self._large_module(functions=1500, body_lines=1)
        snapshot = self._commit_module("pkg/big.py", module, "feat: add many tiny defs")

        package = self._seeded_package(snapshot, section_index_min_tokens=1_000)

        (starting,) = package.starting_files
        self.assertEqual(starting.sections, [])

    def _commit_three_modules(self) -> tuple[str, dict[str, str]]:
        """Закоммитить три модуля разного размера и вернуть коммит и их содержимое."""
        modules = {
            "pkg/large.py": self._large_module(functions=40),
            "pkg/medium.py": self._large_module(functions=30),
            "pkg/small.py": self._large_module(functions=20),
        }
        return self._commit_files(modules, "feat: add three modules"), modules

    def test_a_package_over_budget_indexes_its_heaviest_starting_files_first(
        self,
    ) -> None:
        """Проверить, что нехватка бюджета заменяет индексом самые тяжёлые файлы, а не роняет пакет."""
        snapshot, modules = self._commit_three_modules()
        sizes = {path: estimate_tokens(text) for path, text in modules.items()}
        limit = sizes["pkg/medium.py"] + sizes["pkg/small.py"] + 5_000

        package = build_context_package(
            self.repo,
            snapshot,
            snapshot,
            min_starting_files=1,
            seed_paths=list(modules),
            max_package_tokens=limit,
            section_index_min_tokens=sizes["pkg/large.py"] + 1,
        )

        indexed = {item.path for item in package.starting_files if item.sections}
        self.assertEqual(indexed, {"pkg/large.py"})
        self.assertLessEqual(package.estimated_tokens, limit)

    def test_a_package_within_budget_indexes_nothing_below_the_threshold(self) -> None:
        """Проверить, что без нехватки бюджета файлы ниже порога остаются целиком."""
        snapshot, modules = self._commit_three_modules()
        total = sum(estimate_tokens(text) for text in modules.values())

        package = build_context_package(
            self.repo,
            snapshot,
            snapshot,
            min_starting_files=1,
            seed_paths=list(modules),
            max_package_tokens=total + 5_000,
            section_index_min_tokens=total,
        )

        self.assertFalse([item for item in package.starting_files if item.sections])

    def test_a_package_over_budget_without_an_index_still_fails_clearly(self) -> None:
        """Проверить, что файл без индекса не скрывает превышение бюджета: ошибка прежняя."""
        text = "line of plain text\n" * 2_000
        snapshot = self._commit_module("notes/big.txt", text, "docs: add big notes")

        with self.assertRaisesRegex(
            ContextPackageError, r"exceeds max_package_tokens=1000"
        ):
            build_context_package(
                self.repo,
                snapshot,
                snapshot,
                min_starting_files=1,
                seed_paths=["notes/big.txt"],
                max_package_tokens=1_000,
                section_index_min_tokens=100,
            )

    def test_redact_symbols_does_not_turn_a_large_python_file_back_into_full_content(
        self,
    ) -> None:
        """Проверить, что скрытые символы после def не отключают индекс крупного модуля."""
        (self.repo / ".harness").mkdir(exist_ok=True)
        (self.repo / ".harness" / "orchestration.json").write_text(
            json.dumps({"repo_map_policy": {"redact_symbols": ["func_3"]}}),
            encoding="utf-8",
        )
        module = self._large_module()
        snapshot = self._commit_module("pkg/big.py", module, "feat: add a big module")

        package = self._seeded_package(snapshot, section_index_min_tokens=1_000)

        (starting,) = package.starting_files
        self.assertIn(
            "def [REDACTED-SYMBOL]", [item.heading for item in starting.sections]
        )
        self.assertLess(package.estimated_tokens, estimate_tokens(module) // 10)

    def test_a_mirror_copy_stays_a_pointer_when_the_budget_forces_an_index(
        self,
    ) -> None:
        """Проверить, что зеркальная копия при деградации остаётся указателем, а оригинал получает индекс."""
        module = self._large_module()
        snapshot = self._commit_files(
            {"pkg/a.py": module, "pkg/b.py": module}, "feat: add a mirrored module"
        )

        package = build_context_package(
            self.repo,
            snapshot,
            snapshot,
            min_starting_files=1,
            seed_paths=["pkg/a.py", "pkg/b.py"],
            max_package_tokens=estimate_tokens(module) // 2,
            section_index_min_tokens=estimate_tokens(module) + 1,
        )

        by_path = {item.path: item for item in package.starting_files}
        self.assertTrue(by_path["pkg/a.py"].sections)
        self.assertEqual(by_path["pkg/b.py"].sections, [])
        self.assertIn("byte-identical mirror of pkg/a.py", by_path["pkg/b.py"].reason)

    def test_a_large_added_python_file_is_not_saved_by_its_index(self) -> None:
        """Проверить, что добавленный большой файл по-прежнему упирается в лимит: его текст уже в diff."""
        before = self._commit_module("pkg/small.py", "VALUE = 1\n", "feat: add small")
        module = self._large_module()
        after = self._commit_module("pkg/big.py", module, "feat: add a big module")

        with self.assertRaisesRegex(ContextPackageError, "exceeds max_package_tokens"):
            build_context_package(
                self.repo,
                before,
                after,
                min_starting_files=1,
                max_package_tokens=estimate_tokens(module) // 2,
                section_index_min_tokens=1_000,
            )

    def test_a_large_python_file_with_a_syntax_error_stays_whole(self) -> None:
        """Проверить, что неразбираемый Python-файл остаётся целиком без индекса."""
        module = self._large_module() + "def broken(:\n"
        snapshot = self._commit_module(
            "pkg/big.py", module, "feat: add a broken module"
        )

        package = self._seeded_package(snapshot, section_index_min_tokens=1_000)

        (starting,) = package.starting_files
        self.assertEqual(starting.sections, [])
        self.assertGreaterEqual(package.estimated_tokens, estimate_tokens(module))

    def test_a_changed_large_python_file_fits_the_budget_as_an_index(self) -> None:
        """Проверить, что изменённый большой модуль не срывает пакет, когда помещается индекс."""
        module = self._large_module()
        before = self._commit_module("pkg/big.py", module, "feat: add a big module")
        after = self._commit_module(
            "pkg/big.py", module + "def extra():\n    return 1\n", "feat: extend it"
        )
        limit = estimate_tokens(module) // 2

        with self.assertRaises(ContextPackageError):
            build_context_package(
                self.repo, before, after, min_starting_files=1, max_package_tokens=limit
            )
        package = build_context_package(
            self.repo,
            before,
            after,
            min_starting_files=1,
            max_package_tokens=limit,
            section_index_min_tokens=1_000,
        )

        (starting,) = package.starting_files
        self.assertTrue(starting.sections)
        self.assertLessEqual(package.estimated_tokens, limit)

    def test_fails_clearly_instead_of_silently_returning_fewer_than_the_minimum_starting_files(
        self,
    ) -> None:
        """Проверить ошибку при невозможности набрать минимальное число начальных файлов."""
        # At minimal tier the import graph is empty, so widening below the minimum can never
        # succeed from a single changed file -- it fails clearly instead of under-delivering.
        with self.assertRaises(ContextPackageError):
            build_context_package(
                self.repo, self.base_commit, self.candidate_commit, min_starting_files=2
            )

    def test_added_file_content_is_not_double_counted_against_its_diff(self) -> None:
        """Проверить, что содержимое добавленного файла не учитывается дважды по отношению к его диффу."""
        _write(
            self.repo,
            "pkg/generated.py",
            "\n".join(f"VALUE_{index} = {index}" for index in range(400)),
        )
        _run("add", ".", cwd=self.repo)
        _run("commit", "-qm", "feat: add a large generated file", cwd=self.repo)
        candidate_with_addition = _head(self.repo)

        package = build_context_package(
            self.repo,
            self.candidate_commit,
            candidate_with_addition,
            min_starting_files=1,
        )

        self.assertIn(
            "pkg/generated.py", {item.path for item in package.starting_files}
        )
        # A brand-new file's unified diff already contains 100% of its content as `+` lines.
        # Re-reading and re-counting that same content for the token estimate would roughly
        # double it for this dominant file; assert it stays close to the diff-only estimate
        # instead of drifting toward double.
        diff_only_estimate = estimate_tokens(package.diff)
        self.assertLess(package.estimated_tokens, diff_only_estimate * 1.5)

    def test_every_raise_path_is_a_harness_error_with_a_message_and_a_remedy(
        self,
    ) -> None:
        """Проверить, что все ветки исключений возбуждают HarnessError с понятным сообщением и решением."""
        repo, base, candidate = self.repo, self.base_commit, self.candidate_commit
        cases: tuple[tuple[str, str, Callable[[], object]], ...] = (
            (
                "git diff",
                "git diff",
                lambda: build_context_package(repo, base, "0" * 40),
            ),
            (
                "direct import-graph neighbours",
                "lower min_starting_files to the available count",
                lambda: build_context_package(
                    repo, base, candidate, min_starting_files=2
                ),
            ),
            (
                "must be >=1",
                "got min=3, max=2",
                lambda: build_context_package(
                    repo, base, candidate, min_starting_files=3, max_starting_files=2
                ),
            ),
            (
                "static starting file",
                "seed paths that exist at the pinned commit",
                lambda: build_context_package(
                    repo,
                    candidate,
                    candidate,
                    min_starting_files=999,
                    max_starting_files=1000,
                ),
            ),
            (
                "max_package_size_bytes=1",
                "raise the limit named in the message",
                lambda: build_context_package(
                    repo,
                    base,
                    candidate,
                    min_starting_files=1,
                    max_package_size_bytes=1,
                ),
            ),
            (
                "max_package_tokens=1",
                "above the measured size",
                lambda: build_context_package(
                    repo, base, candidate, min_starting_files=1, max_package_tokens=1
                ),
            ),
        )
        for expected_message, expected_remedy, build in cases:
            with self.subTest(expected_message=expected_message):
                with self.assertRaises(ContextPackageError) as raised:
                    build()
                self.assertIsInstance(raised.exception, HarnessError)
                self.assertIn(expected_message, raised.exception.message)
                self.assertIn(expected_remedy, raised.exception.remedy)

    def test_makes_no_model_call_and_stays_pure_python_over_git_plumbing(self) -> None:
        """Проверить отсутствие вызовов моделей и сетевых библиотек в модуле сборщика контекста."""
        module_source = (MODULE_ROOT / "context_builder.py").read_text(encoding="utf-8")
        for banned in ("anthropic", "openai", "requests.post", "http://", "https://"):
            self.assertNotIn(banned, module_source)

    def test_a_policy_denied_changed_file_never_reaches_the_package(self) -> None:
        """Проверить, что запрещенный политикой deny_paths измененный файл не попадает в пакет контекста."""
        (self.repo / ".harness").mkdir(exist_ok=True)
        (self.repo / ".harness" / "orchestration.json").write_text(
            json.dumps({"repo_map_policy": {"deny_paths": ["pkg/base.py"]}}),
            encoding="utf-8",
        )

        package = build_context_package(
            self.repo,
            self.base_commit,
            self.candidate_commit,
            min_starting_files=1,
        )

        paths = {item.path for item in package.starting_files}
        self.assertNotIn("pkg/base.py", paths)
        self.assertNotIn("pkg/base.py", package.symbol_graph)
        self.assertNotIn("pkg/base.py", package.file_hashes)

    def test_a_policy_denied_changed_files_patch_is_absent_from_the_diff(self) -> None:
        """Проверить, что патч запрещенного политикой deny_paths файла отсутствует в итоговом диффе пакета."""
        (self.repo / ".harness").mkdir(exist_ok=True)
        (self.repo / ".harness" / "orchestration.json").write_text(
            json.dumps({"repo_map_policy": {"deny_paths": ["pkg/base.py"]}}),
            encoding="utf-8",
        )

        package = build_context_package(
            self.repo, self.base_commit, self.candidate_commit, min_starting_files=1
        )

        self.assertEqual(package.diff, "")
        self.assertNotIn("dependency.compose(2)", package.diff)

    def test_a_redact_paths_changed_file_is_also_absent_from_the_diff(self) -> None:
        """Проверить, что измененный файл из redact_paths исключается из диффа и хэшей пакета."""
        (self.repo / ".harness").mkdir(exist_ok=True)
        (self.repo / ".harness" / "orchestration.json").write_text(
            json.dumps({"repo_map_policy": {"redact_paths": ["pkg/base.py"]}}),
            encoding="utf-8",
        )

        package = build_context_package(
            self.repo, self.base_commit, self.candidate_commit, min_starting_files=1
        )

        self.assertEqual(package.diff, "")
        self.assertNotIn("pkg/base.py", package.file_hashes)

    def test_allow_paths_restricts_the_diff_to_the_allowed_slice(self) -> None:
        """Проверить, что фильтр allow_paths ограничивает дифф только разрешенным набором путей."""
        _write(
            self.repo,
            "pkg/consumer.py",
            "from pkg import base\n\ndef use():\n    return base.helper() + 1\n",
        )
        _run("add", ".", cwd=self.repo)
        _run("commit", "-qm", "fix: also touch consumer", cwd=self.repo)
        candidate = _head(self.repo)

        (self.repo / ".harness").mkdir(exist_ok=True)
        (self.repo / ".harness" / "orchestration.json").write_text(
            json.dumps({"repo_map_policy": {"allow_paths": ["pkg/base.py"]}}),
            encoding="utf-8",
        )

        package = build_context_package(
            self.repo, self.base_commit, candidate, min_starting_files=1
        )

        self.assertIn("dependency.compose(2)", package.diff)
        self.assertNotIn("base.helper() + 1", package.diff)
        self.assertNotIn("pkg/consumer.py", package.file_hashes)

    def test_redact_symbols_scrubs_matching_identifiers_from_diff_and_hashed_content(
        self,
    ) -> None:
        """Проверить удаление скрываемых символов из диффа и хэшируемого содержимого файлов пакета."""
        (self.repo / ".harness").mkdir(exist_ok=True)
        (self.repo / ".harness" / "orchestration.json").write_text(
            json.dumps({"repo_map_policy": {"redact_symbols": ["helper"]}}),
            encoding="utf-8",
        )

        package = build_context_package(
            self.repo, self.base_commit, self.candidate_commit, min_starting_files=1
        )

        self.assertNotIn("helper", package.diff)
        self.assertIn("[REDACTED-SYMBOL]", package.diff)

        raw_base_py = subprocess.run(
            ["git", "show", f"{self.candidate_commit}:pkg/base.py"],
            cwd=self.repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        expected_hash = hashlib.sha256(
            _redact_symbols(raw_base_py, ("helper",)).encode("utf-8")
        ).hexdigest()
        self.assertEqual(package.file_hashes["pkg/base.py"], expected_hash)

    def test_redact_symbols_defaults_to_a_no_op(self) -> None:
        """Проверить, что redact_symbols по умолчанию без изменений возвращает переданный текст."""
        self.assertEqual(
            _redact_symbols("def helper(): pass", ()), "def helper(): pass"
        )
        self.assertEqual(_redact_symbols("", ("helper",)), "")


def _patch_repo_map_call(
    fake: subprocess.CompletedProcess[str],
) -> AbstractContextManager[object]:
    """Подменить in-process вызов `build_repo_map` для проверки контракта Context Builder."""
    import re

    def _fake_build_map(*_args: object, **_kwargs: object) -> str:
        if fake.returncode != 0:
            text = (fake.stderr or "").strip()
            match = re.match(
                r"ERROR:\s*(.+?)\s*\nREMEDY:\s*(.+?)(?:\s*\nFMEA:[^\n]*)?\s*\Z",
                text,
                re.DOTALL,
            )
            if match:
                raise HarnessError(
                    match.group(1).strip(), remedy=match.group(2).strip()
                )
            raise HarnessError(
                text or "unknown error",
                remedy="inspect the Repo Map error above and retry",
            )
        return fake.stdout

    return patch(
        "harness.context_builder.context_builder.build_repo_map",
        side_effect=_fake_build_map,
    )


class RepoMapContractTests(ContextBuilderFixture):
    """Набор тестов для контракта взаимодействия и обработки ошибок Repo Map."""

    def test_invalid_json_on_stdout_raises_a_contract_error_with_a_remedy(self) -> None:
        """Проверить ошибку контракта с рекомендацией при некорректном JSON в выводе Repo Map."""
        fake = subprocess.CompletedProcess(
            args=["repo_map"], returncode=0, stdout="not json", stderr=""
        )
        with _patch_repo_map_call(fake):
            with self.assertRaises(ContextPackageError) as raised:
                build_context_package(
                    self.repo,
                    self.base_commit,
                    self.candidate_commit,
                    min_starting_files=1,
                )
        self.assertIn("invalid JSON", raised.exception.message)
        self.assertTrue(raised.exception.remedy)

    def test_a_missing_required_field_raises_a_contract_error_with_a_remedy(
        self,
    ) -> None:
        """Проверить ошибку контракта при отсутствии обязательного поля в ответе Repo Map."""
        incomplete = json.dumps({"schema_version": 1, "commit": "x" * 40})
        fake = subprocess.CompletedProcess(
            args=["repo_map"], returncode=0, stdout=incomplete, stderr=""
        )
        with _patch_repo_map_call(fake):
            with self.assertRaises(ContextPackageError) as raised:
                build_context_package(
                    self.repo,
                    self.base_commit,
                    self.candidate_commit,
                    min_starting_files=1,
                )
        self.assertIn("contract violation", raised.exception.message)
        self.assertIn("repo_map.schema.json", raised.exception.remedy)

    def test_an_unsupported_schema_version_raises_a_contract_error_with_a_remedy(
        self,
    ) -> None:
        """Проверить ошибку контракта при неподдерживаемой версии схемы Repo Map."""
        payload = json.dumps(
            {
                "schema_version": 2,
                "commit": "x" * 40,
                "tier": "minimal",
                "parser": "path-only",
                "degradation_reason": "n/a",
                "token_estimator_version": "n/a",
                "parser_provenance": {},
                "files": [],
                "edges": [],
                "diagnostics": [],
                "estimated_tokens": 0,
            }
        )
        fake = subprocess.CompletedProcess(
            args=["repo_map"], returncode=0, stdout=payload, stderr=""
        )
        with _patch_repo_map_call(fake):
            with self.assertRaises(ContextPackageError) as raised:
                build_context_package(
                    self.repo,
                    self.base_commit,
                    self.candidate_commit,
                    min_starting_files=1,
                )
        self.assertIn("schema_version", raised.exception.message)
        self.assertTrue(raised.exception.remedy)

    def test_invalid_tier_and_edge_are_rejected_at_the_repo_map_boundary(self) -> None:
        """Проверить отклонение некорректных значений tier и связей edges на границе Repo Map."""
        valid = {
            "schema_version": 1,
            "commit": self.candidate_commit,
            "tier": "minimal",
            "parser": "path-only",
            "degradation_reason": "policy requested minimal tier",
            "token_estimator_version": "1",
            "parser_provenance": {
                "policy_mode": "portable",
                "policy_sha256": None,
                "max_file_bytes": 1,
                "max_files": 1,
                "timeout_seconds": 1,
                "max_tokens": 4000,
            },
            "files": [{"path": "pkg/base.py"}],
            "edges": [],
            "diagnostics": [],
            "estimated_tokens": 1,
        }
        for change in ({"tier": "unknown"}, {"edges": [{"source": 7}]}):
            with self.subTest(change=change):
                fake = subprocess.CompletedProcess(
                    args=["repo_map"],
                    returncode=0,
                    stdout=json.dumps({**valid, **change}),
                    stderr="",
                )
                with _patch_repo_map_call(fake):
                    with self.assertRaises(ContextPackageError) as raised:
                        build_context_package(
                            self.repo,
                            self.base_commit,
                            self.candidate_commit,
                            min_starting_files=1,
                        )
                self.assertIn("contract violation", raised.exception.message)

    def test_a_nonzero_exit_parses_the_error_remedy_stderr_contract(self) -> None:
        """Проверить разбор ошибок и рекомендаций из stderr при ненулевом коде завершения Repo Map."""
        fake = subprocess.CompletedProcess(
            args=["repo_map"],
            returncode=2,
            stdout="",
            stderr="ERROR: something went wrong\nREMEDY: do the specific fix\n",
        )
        with _patch_repo_map_call(fake):
            with self.assertRaises(ContextPackageError) as raised:
                build_context_package(
                    self.repo,
                    self.base_commit,
                    self.candidate_commit,
                    min_starting_files=1,
                )
        self.assertIn("something went wrong", raised.exception.message)
        self.assertIn("do the specific fix", raised.exception.remedy)

    def test_a_trailing_fmea_line_does_not_reach_the_parsed_remedy(self) -> None:
        """Проверить, что строка FMEA после REMEDY в stderr Repo Map не попадает в рекомендацию."""
        for stderr in (
            "ERROR: git timed out\nREMEDY: do the specific fix\n",
            "ERROR: git timed out\nREMEDY: do the specific fix\n"
            "FMEA: 00000000-0000-4000-8000-000000000000 (some-mode)\n",
        ):
            with self.subTest(stderr=stderr):
                fake = subprocess.CompletedProcess(
                    args=["repo_map"], returncode=2, stdout="", stderr=stderr
                )
                with _patch_repo_map_call(fake):
                    with self.assertRaises(ContextPackageError) as raised:
                        build_context_package(
                            self.repo,
                            self.base_commit,
                            self.candidate_commit,
                            min_starting_files=1,
                        )
                self.assertEqual(
                    "Repo Map failed: git timed out", raised.exception.message
                )
                self.assertEqual("do the specific fix", raised.exception.remedy)

    def test_a_nonzero_exit_with_unrecognised_stderr_still_raises_with_a_remedy(
        self,
    ) -> None:
        """Проверить генерацию ошибки с рекомендацией при нераспознанном выводе stderr аварийно завершенного процесса."""
        fake = subprocess.CompletedProcess(
            args=["repo_map"],
            returncode=1,
            stdout="",
            stderr="totally unexpected crash\n",
        )
        with _patch_repo_map_call(fake):
            with self.assertRaises(ContextPackageError) as raised:
                build_context_package(
                    self.repo,
                    self.base_commit,
                    self.candidate_commit,
                    min_starting_files=1,
                )
        self.assertIn("totally unexpected crash", raised.exception.message)
        self.assertTrue(raised.exception.remedy)


class PolicySliceGuardTests(ContextBuilderFixture):
    """Набор тестов для защиты от чтения файлов git в обход среза политики Repo Map."""

    def test_an_edge_target_outside_files_never_triggers_a_raw_read_of_it(self) -> None:
        """Проверить, что целевой файл ребра за пределами разрешенных файлов никогда не читается напрямую из git."""
        payload = json.dumps(
            {
                "schema_version": 1,
                "commit": self.candidate_commit,
                "tier": "minimal",
                "parser": "path-only",
                "degradation_reason": "n/a",
                "token_estimator_version": "n/a",
                "parser_provenance": {
                    "policy_mode": "portable",
                    "policy_sha256": None,
                    "max_file_bytes": 1,
                    "max_files": 1,
                    "timeout_seconds": 1,
                    "max_tokens": 4000,
                },
                "files": [{"path": "pkg/base.py", "signatures": []}],
                "edges": [
                    {
                        "source": "pkg/base.py",
                        "target": "pkg/dependency.py",
                        "kind": "import",
                        "confidence": "high",
                    }
                ],
                "diagnostics": [],
                "estimated_tokens": 0,
            }
        )
        fake = subprocess.CompletedProcess(
            args=["repo_map"], returncode=0, stdout=payload, stderr=""
        )
        with _patch_repo_map_call(fake):
            package = build_context_package(
                self.repo, self.base_commit, self.candidate_commit, min_starting_files=1
            )

        serialized = package.to_json()
        # `pkg/dependency.py`'s own source (never in `files`) must not leak anywhere in the
        # package, regardless of which field a future change might route a raw read through.
        self.assertNotIn("class Service", serialized)
        self.assertNotIn("async def fetch", serialized)
        self.assertNotIn("pkg/dependency.py", package.file_hashes)


def _repo_map_stdout(
    commit: str,
    files: list[str],
    edges: list[tuple[str, str, str, str]],
    *,
    omitted: dict[str, list[str]] | None = None,
    estimated_tokens: int = 0,
) -> str:
    """Repo Map CLI stdout of a minimal-shaped map with the given files and edges.

    `omitted` is the CLI's per-reason list of the files it left out; None leaves the field out, as
    an older CLI does."""
    extra: dict[str, object] = {} if omitted is None else {"omitted": omitted}
    return json.dumps(
        {
            **extra,
            "schema_version": 1,
            "commit": commit,
            "tier": "full",
            "parser": "bundle",
            "degradation_reason": "parser bundle applied",
            "token_estimator_version": "n/a",
            "parser_provenance": {
                "policy_mode": "portable",
                "policy_sha256": None,
                "max_file_bytes": 1,
                "max_files": 1,
                "timeout_seconds": 1,
                "max_tokens": 4000,
            },
            "files": [{"path": path, "signatures": []} for path in files],
            "edges": [
                {
                    "source": source,
                    "target": target,
                    "kind": kind,
                    "confidence": confidence,
                }
                for source, target, kind, confidence in edges
            ],
            "diagnostics": [],
            "estimated_tokens": estimated_tokens,
        }
    )


class MapSelectionTests(ContextBuilderFixture):
    """Schema version 5: the package keeps the kind of a low-confidence reference in its symbol
    graph and records which policy-allowed files the task map left out, and why."""

    def _build(
        self,
        omitted: dict[str, list[str]] | None = None,
        estimated_tokens: int = 0,
        **kwargs: object,
    ) -> ContextPackage:
        stdout = _repo_map_stdout(
            self.candidate_commit,
            ["pkg/base.py", "pkg/consumer.py", "pkg/indirect.py", "pkg/second_hop.py"],
            [
                ("pkg/base.py", "pkg/consumer.py", "unique-name-ref", "medium"),
                ("pkg/base.py", "pkg/indirect.py", "ambiguous-name-ref", "low"),
                ("pkg/base.py", "pkg/indirect.py", "ambiguous-name-ref", "low"),
            ],
            omitted=omitted,
            estimated_tokens=estimated_tokens,
        )
        fake = subprocess.CompletedProcess(
            args=["repo_map"], returncode=0, stdout=stdout, stderr=""
        )
        with _patch_repo_map_call(fake):
            return build_context_package(
                self.repo,
                self.base_commit,
                self.candidate_commit,
                min_starting_files=1,
                **kwargs,  # type: ignore[arg-type]
            )

    def test_a_low_confidence_reference_keeps_its_kind_on_both_ends(self) -> None:
        package = self._build()

        self.assertEqual(package.schema_version, 5)
        self.assertEqual(
            package.symbol_graph["pkg/base.py"]["references"],
            ["pkg/consumer.py", "pkg/indirect.py"],
        )
        self.assertEqual(
            package.symbol_graph["pkg/base.py"]["ambiguous_references"],
            ["pkg/indirect.py"],
        )
        self.assertEqual(
            package.symbol_graph["pkg/indirect.py"]["ambiguous_referenced_by"],
            ["pkg/base.py"],
        )
        self.assertNotIn(
            "ambiguous_referenced_by", package.symbol_graph["pkg/consumer.py"]
        )
        self.assertNotIn(
            "ambiguous_references", package.symbol_graph["pkg/consumer.py"]
        )

    def test_the_package_records_the_files_left_out_with_their_reason(self) -> None:
        (self.repo / ".harness").mkdir()
        (self.repo / ".harness" / "orchestration.json").write_text(
            json.dumps({"repo_map_policy": {"deny_paths": ["docs/**"]}}),
            encoding="utf-8",
        )

        # A path the policy denies is never named, even when the Repo Map lists it.
        package = self._build(
            {
                "budget": ["docs/adr/0001-base-module.md", "pkg/dependency.py"],
                "unreachable": ["tests/test_base.py"],
            },
            estimated_tokens=3_210,
            symbol_graph_depth=1,
            memory_max_tokens=700,
            max_package_tokens=90_000,
        )

        self.assertEqual(
            package.map_selection,
            {
                "reasons_version": 2,
                "policy_allowed": 6,
                "policy_excluded": 1,
                "repo_map_files": 4,
                "repo_map_tokens": 3_210,
                "included": 3,
                "budget_excluded": 1,
                "unreachable": 1,
                "no_path": 1,
                "excluded": [
                    {"path": "pkg/dependency.py", "reason": "budget"},
                    {"path": "tests/test_base.py", "reason": "unreachable"},
                    {"path": "pkg/second_hop.py", "reason": "no-path"},
                ],
                "excluded_truncated": False,
                "symbol_graph_depth": 1,
                "memory_max_tokens": 700,
                "package_max_tokens": 90_000,
                "seed_paths": [],
                "seeds_truncated": [],
            },
        )
        # A file the policy excludes is counted, never named.
        self.assertNotIn("docs/adr", json.dumps(package.map_selection))

    def test_seed_manifests_without_edges_leave_files_unreachable_not_over_budget(
        self,
    ) -> None:
        # #1358: the seeds have no edge to the rest, so nothing was dropped for the token budget.
        package = self._build(
            {
                "budget": [],
                "unreachable": [
                    "docs/adr/0001-base-module.md",
                    "pkg/dependency.py",
                    "tests/test_base.py",
                ],
            },
            estimated_tokens=15_986,
        )

        self.assertEqual(package.map_selection["budget_excluded"], 0)
        self.assertEqual(package.map_selection["unreachable"], 3)
        self.assertEqual(package.map_selection["repo_map_tokens"], 15_986)
        excluded = cast(list[dict[str, str]], package.map_selection["excluded"])
        self.assertNotIn("budget", {item["reason"] for item in excluded})

    def test_a_repo_map_without_reasons_never_blames_the_budget(self) -> None:
        package = self._build(None, estimated_tokens=500)

        self.assertIsNone(package.map_selection["budget_excluded"])
        self.assertIsNone(package.map_selection["unreachable"])
        self.assertEqual(package.map_selection["no_path"], 1)
        self.assertEqual(
            package.map_selection["excluded"],
            [{"path": "pkg/second_hop.py", "reason": "no-path"}],
        )

    def test_a_manifest_edge_reaches_its_target_like_an_import(self) -> None:
        stdout = _repo_map_stdout(
            self.candidate_commit,
            ["pkg/base.py", "pkg/consumer.py", "pkg/second_hop.py"],
            [("pkg/base.py", "pkg/second_hop.py", "manifest", "high")],
            omitted={"budget": [], "unreachable": []},
        )
        fake = subprocess.CompletedProcess(
            args=["repo_map"], returncode=0, stdout=stdout, stderr=""
        )
        with _patch_repo_map_call(fake):
            package = build_context_package(
                self.repo, self.base_commit, self.candidate_commit, min_starting_files=1
            )

        self.assertEqual(
            package.symbol_graph["pkg/base.py"]["imports"], ["pkg/second_hop.py"]
        )
        excluded = cast(list[dict[str, str]], package.map_selection["excluded"])
        self.assertNotIn("pkg/second_hop.py", {item["path"] for item in excluded})

    def test_the_excluded_list_is_bounded_while_counts_stay_exact(self) -> None:
        omitted = {
            "budget": ["docs/adr/0001-base-module.md", "pkg/dependency.py"],
            "unreachable": ["tests/test_base.py"],
        }
        with patch("harness.context_builder.context_builder.MAP_SELECTION_LIMIT", 2):
            package = self._build(omitted)

        self.assertEqual(
            package.map_selection["excluded"],
            [
                {"path": "docs/adr/0001-base-module.md", "reason": "budget"},
                {"path": "pkg/dependency.py", "reason": "budget"},
            ],
        )
        self.assertTrue(package.map_selection["excluded_truncated"])
        self.assertEqual(package.map_selection["budget_excluded"], 2)
        self.assertEqual(package.map_selection["unreachable"], 1)
        self.assertEqual(package.map_selection["no_path"], 1)


class DependencyContextUnitTests(unittest.TestCase):
    """Набор модульных тестов для выбора контекста зависимостей (сигнатуры Repo Map или первые 30 строк)."""

    def test_uses_repo_map_signatures_when_present(self) -> None:
        """Проверить использование сигнатур Repo Map для контекста зависимости при их наличии."""
        context = _dependency_context(
            import_graph={"seed.py": {"dep.py"}},
            seeds=["seed.py"],
            files={"dep.py": "def f():\n    pass\n"},
            signatures_by_path={"dep.py": ["def f()"]},
        )
        self.assertEqual(context, {"dep.py": ["def f()"]})

    def test_falls_back_to_the_first_thirty_lines_without_signatures(self) -> None:
        """Проверить откат к первым 30 строкам файла при отсутствии сигнатур Repo Map."""
        text = "\n".join(f"line {index}" for index in range(35))
        context = _dependency_context(
            import_graph={"seed.py": {"dep.txt"}},
            seeds=["seed.py"],
            files={"dep.txt": text},
            signatures_by_path={},
        )
        self.assertEqual(context, {"dep.txt": [f"line {index}" for index in range(30)]})

    def test_fallback_excerpt_is_bounded_at_thirty_lines(self) -> None:
        """Проверить, что резервная выдержка контекста ограничена максимум 30 строками."""
        text = "\n".join(str(index) for index in range(40))
        self.assertEqual(_fallback_excerpt(text), [str(index) for index in range(30)])


class PythonSectionsTests(unittest.TestCase):
    """Модульные тесты индекса символов Python-файла для крупных стартовых файлов."""

    SOURCE = "\n".join(
        [
            "import os",
            "",
            "LIMIT = 3",
            "",
            "",
            "def plain():",
            "    return 1",
            "",
            "",
            "@decorator",
            "@other",
            "async def decorated():",
            "    return 2",
            "",
            "",
            "class Box:",
            '    """Doc."""',
            "",
            "    def first(self):",
            "        def inner():",
            "            return 1",
            "",
            "        return inner",
            "",
            "    @property",
            "    async def second(self):",
            "        return 2",
            "",
        ]
    )

    def test_indexes_the_module_header_definitions_and_methods_with_line_ranges(
        self,
    ) -> None:
        """Проверить заголовок модуля, функции, классы и методы с диапазонами строк."""
        sections = _python_sections(self.SOURCE)

        self.assertEqual(
            [
                (item.heading, item.level, item.start_line, item.end_line)
                for item in sections
            ],
            [
                ("module header", 1, 1, 5),
                ("def plain", 1, 6, 7),
                ("async def decorated", 1, 10, 13),
                ("class Box", 1, 16, 27),
                ("def first", 2, 19, 23),
                ("async def second", 2, 25, 27),
            ],
        )

    def test_covers_module_code_between_after_and_inside_blocks_of_definitions(
        self,
    ) -> None:
        """Проверить, что код вне определений (между ними, в хвосте и в блоке if) попадает в индекс."""
        source = "\n".join(
            [
                "import os",
                "",
                "def a():",
                "    return 1",
                "X = 1",
                "Y = 2",
                "def b():",
                "    return 2",
                "",
                "if os.name:",
                "    def c():",
                "        return 3",
                "",
            ]
        )

        sections = _python_sections(source)

        self.assertEqual(
            [(item.heading, item.start_line, item.end_line) for item in sections],
            [
                ("module header", 1, 2),
                ("def a", 3, 4),
                ("module code", 5, 6),
                ("def b", 7, 8),
                ("module code", 9, 12),
            ],
        )

    def test_a_redacted_symbol_marker_does_not_break_the_index(self) -> None:
        """Проверить, что AST разбирает сырой код до редакции и редактирует заголовки секций без подмены текста."""
        source = "\n".join(
            [
                "from pkg import secret_helper",
                "",
                "class secret_service:",
                "    def secret_method(self):",
                "        REDACTED_SYMBOL = 1",
                "        return pkg.secret_helper + REDACTED_SYMBOL",
                "",
                "def REDACTED_SYMBOL():",
                "    return 0",
                "",
            ]
        )

        sections = _python_sections(source, redact_patterns=("secret_*",))

        self.assertEqual(
            [(item.heading, item.start_line, item.end_line) for item in sections],
            [
                ("module header", 1, 2),
                ("class [REDACTED-SYMBOL]", 3, 6),
                ("def [REDACTED-SYMBOL]", 4, 6),
                ("def REDACTED_SYMBOL", 8, 9),
            ],
        )

    def test_a_file_that_starts_with_a_definition_has_no_module_header(self) -> None:
        """Проверить, что без кода перед первым определением заголовок модуля не добавляется."""
        sections = _python_sections("def only():\n    return 1\n")

        self.assertEqual([item.heading for item in sections], ["def only"])

    def test_invalid_empty_or_definition_free_python_has_no_index(self) -> None:
        """Проверить, что синтаксическая ошибка, пустой файл и файл без определений дают пустой индекс."""
        self.assertEqual(_python_sections("def broken(:\n    pass\n"), [])
        self.assertEqual(_python_sections("x = 1\0\n"), [])
        self.assertEqual(_python_sections(""), [])
        self.assertEqual(_python_sections("LIMIT = 3\nNAME = 'x'\n"), [])


class GuardHotPathTests(unittest.TestCase):
    """Набор тестов для проверки отсутствия сетевых вызовов, venv и uv run на критическом пути."""

    def test_repo_map_is_invoked_with_sys_executable_and_no_uv(self) -> None:
        """Проверить прямой in-process вызов Repo Map без подпроцессов CLI/uv и батчевое чтение blob через cat-file."""
        subprocess_calls: list[list[str]] = []
        real_run = subprocess.run

        def _spy(
            args: list[str],
            *pos: object,
            **kwargs: object,
        ) -> object:
            subprocess_calls.append([str(item) for item in args])
            return real_run(args, *pos, **kwargs)  # type: ignore[call-overload]

        fixture = ContextBuilderFixture()
        fixture.setUp()
        try:
            with (
                patch(
                    "harness.context_builder.context_builder.subprocess.run",
                    side_effect=_spy,
                ),
                patch(
                    "harness.repo_map.git_source.subprocess.run",
                    side_effect=_spy,
                ),
            ):
                build_context_package(
                    fixture.repo,
                    fixture.base_commit,
                    fixture.candidate_commit,
                    min_starting_files=1,
                )
        finally:
            fixture.tearDown()

        # No repo_map.py CLI subprocess and no N+1 `git show` calls.
        self.assertFalse(
            any(
                any(token.endswith("repo_map.py") for token in cmd)
                for cmd in subprocess_calls
            )
        )
        self.assertFalse(
            any("show" in cmd and cmd[0] == "git" for cmd in subprocess_calls)
        )
        self.assertTrue(
            any("cat-file" in cmd and "--batch" in cmd for cmd in subprocess_calls)
        )
        for cmd in subprocess_calls:
            self.assertNotIn("uv", cmd)

    def test_a_real_invocation_writes_no_bytecode_cache_under_the_harness_package(
        self,
    ) -> None:
        """Проверить, что реальный запуск не создает кэш байткода __pycache__ в пакете harness."""
        # The child process gets a private cache location: whatever it writes lands there, and
        # the imports of pytest workers running in parallel do not (they share the package tree).
        with tempfile.TemporaryDirectory() as written:
            fixture = ContextBuilderFixture()
            fixture.setUp()
            try:
                with patch.dict(os.environ, {"PYTHONPYCACHEPREFIX": written}):
                    build_context_package(
                        fixture.repo,
                        fixture.base_commit,
                        fixture.candidate_commit,
                        min_starting_files=1,
                    )
            finally:
                fixture.tearDown()
            self.assertEqual(list(Path(written).iterdir()), [])

    def test_hot_path_source_has_no_network_venv_requirements_or_uv_run(self) -> None:
        """Проверить отсутствие упоминаний сети, venv, requirements.txt и uv run в исходном коде сборщика."""
        module_source = (MODULE_ROOT / "context_builder.py").read_text(encoding="utf-8")
        for banned in (
            "uv run",
            ".venv",
            "requirements.txt",
            "urlopen",
            "requests.get",
            "socket.",
        ):
            self.assertNotIn(banned, module_source)


# --- Repo Map full (bundle) tier: graph widening, symbol-graph depth, and signature-based
# dependency context need real edges, which only exist with a verified tree-sitter grammar bundle
# (ADR 0008). Follows the skip/fail pattern of tests/test_repo_map_tree_sitter.py.


@pytest.fixture
def bundle_dir() -> Path:
    """Фикстура для получения пути к каталогу с бандлом парсеров из окружения."""
    configured = os.environ.get(BUNDLE_ENV)
    if not configured:
        pytest.skip(f"{BUNDLE_ENV} is not set; the bundle CI job runs these tests")
    path = Path(configured)
    if not (path / "parser_bundle.lock.json").is_file():
        pytest.fail(f"{BUNDLE_ENV}={configured} has no parser_bundle.lock.json")
    return path


def _bundle_repo(tmp_path: Path, bundle: Path) -> tuple[Path, str, str]:
    """Создать тестовый git-репозиторий с конфигурацией полного уровня (full tier) Repo Map."""
    repo = tmp_path / "project"
    repo.mkdir()
    _run("init", "-q", cwd=repo)
    _run("config", "user.email", "test@example.invalid", cwd=repo)
    _run("config", "user.name", "Test", cwd=repo)

    (repo / ".harness").mkdir()
    (repo / ".harness" / "orchestration.json").write_text(
        json.dumps(
            {
                "repo_map_policy": {
                    "tier": "full",
                    "parser_bundle_registry_paths": [str(bundle)],
                    "parser_bundle_timeout_seconds": 120,
                }
            }
        ),
        encoding="utf-8",
    )

    _write(repo, "pkg/__init__.py", "")
    _write(repo, "pkg/base_util.py", "def util() -> int:\n    return 1\n")
    _write(
        repo,
        "pkg/helper.py",
        "from pkg import base_util\n\n\ndef render(value: int) -> str:\n    return str(base_util.util())\n",
    )
    _write(
        repo,
        "pkg/consumer.py",
        "from pkg import helper\n\n\ndef use() -> str:\n    return helper.render(1)\n",
    )
    _write(
        repo,
        "pkg/caller.py",
        "from pkg import consumer\n\n\ndef trigger() -> str:\n    return consumer.use()\n",
    )
    _write(
        repo,
        "tests/test_consumer.py",
        "from pkg import consumer\n\n\ndef test_use() -> None:\n    assert consumer.use() == '1'\n",
    )
    _write(
        repo,
        "docs/adr/0001-consumer.md",
        "# Consumer contract\n\nDescribes the consumer module used across pkg.\n",
    )
    _run("add", ".", cwd=repo)
    _run("commit", "-qm", "feat: base package", cwd=repo)
    base_commit = _head(repo)

    _write(
        repo,
        "pkg/consumer.py",
        "from pkg import helper\n\n\ndef use() -> str:\n    return helper.render(2)\n",
    )
    _run("add", ".", cwd=repo)
    _run("commit", "-qm", "fix: change consumer value", cwd=repo)
    candidate_commit = _head(repo)
    return repo, base_commit, candidate_commit


def test_full_tier_symbol_graph_depth_bounds_indirect_dependents(
    tmp_path: Path, bundle_dir: Path
) -> None:
    """Проверить ограничение глубины графа символов для косвенных зависимостей на уровне full."""
    repo, base, candidate = _bundle_repo(tmp_path, bundle_dir)

    shallow = build_context_package(
        repo, base, candidate, min_starting_files=1, symbol_graph_depth=1
    )
    deep = build_context_package(
        repo, base, candidate, min_starting_files=1, symbol_graph_depth=2
    )

    assert "pkg/base_util.py" not in shallow.symbol_graph
    assert "pkg/base_util.py" in deep.symbol_graph


def test_full_tier_expands_below_minimum_starting_files_via_the_import_graph(
    tmp_path: Path, bundle_dir: Path
) -> None:
    """Проверить расширение списка начальных файлов через граф импортов при нехватке до минимума."""
    repo, base, candidate = _bundle_repo(tmp_path, bundle_dir)

    package = build_context_package(
        repo, base, candidate, min_starting_files=2, max_starting_files=10
    )

    paths = {item.path for item in package.starting_files}
    assert len(paths) >= 2
    assert "pkg/consumer.py" in paths


def test_full_tier_uses_repo_map_signatures_for_a_direct_dependency(
    tmp_path: Path, bundle_dir: Path
) -> None:
    """Проверить извлечение сигнатур Repo Map для прямой зависимости на уровне full."""
    repo, base, candidate = _bundle_repo(tmp_path, bundle_dir)

    package = build_context_package(repo, base, candidate, min_starting_files=1)

    assert package.symbol_graph["pkg/helper.py"]["context"] == [
        "def render(value: int) -> str"
    ]
    assert package.related_tests == ["tests/test_consumer.py"]
    assert package.parser == "bundle"
    assert package.parser_provenance is not None
    assert package.parser_provenance["tier"] == "full"


def test_full_tier_fails_clearly_instead_of_silently_including_too_many_related_tests(
    tmp_path: Path, bundle_dir: Path
) -> None:
    """Проверить ошибку при превышении максимально допустимого количества связанных тестов."""
    repo, base, candidate = _bundle_repo(tmp_path, bundle_dir)

    with pytest.raises(ContextPackageError, match="max_related_tests"):
        build_context_package(
            repo, base, candidate, min_starting_files=1, max_related_tests=0
        )


if __name__ == "__main__":
    unittest.main()


class MemoryPackageTests(ContextBuilderFixture):
    """Memory pointers freeze separately from pinned code and ADR cards."""

    def test_memory_freezes_goal_and_source_free_pointers(self) -> None:
        baseline = build_context_package(
            self.repo, self.base_commit, self.candidate_commit, min_starting_files=1
        )
        memory: dict[str, object] = {
            "status": "ok",
            "diagnostic": "",
            "identity": {
                "mode": "enabled",
                "query_input_hash": "a" * 64,
                "selection_policy": "fts-type-quota-v1",
            },
            "pointers": [
                {
                    "title": "Prior decision",
                    "status": "accepted",
                    "source_type": "adr",
                    "path": "docs/adr/prior.md",
                    "source_hash": "b" * 64,
                    "inclusion_reason": "literal relevance; historical source requires verification",
                    "history_to_verify": True,
                    "date": "unknown",
                    "superseded_by": "",
                }
            ],
        }
        package = build_context_package(
            self.repo,
            self.base_commit,
            self.candidate_commit,
            min_starting_files=1,
            goal="Freeze project memory",
            definition_of_done=["Preserve ADR cards"],
            memory=memory,
        )
        payload = json.loads(package.to_json())
        self.assertEqual(payload["schema_version"], 5)
        self.assertEqual(payload["token_estimator_version"], TOKEN_ESTIMATOR_VERSION)
        self.assertEqual(payload["goal"], "Freeze project memory")
        self.assertEqual(payload["definition_of_done"], ["Preserve ADR cards"])
        self.assertEqual(payload["memory"], memory)
        self.assertEqual(package.precedent_cards, baseline.precedent_cards)
        self.assertGreater(package.estimated_tokens, baseline.estimated_tokens)
        self.assertNotIn("body", payload["memory"]["pointers"][0])

    def test_workflow_freezes_local_memory_once_and_reuses_matching_query(self) -> None:
        from harness.memory import build
        from harness.orchestration.ledger.ledger_ops import _load_context_package
        from harness.orchestration.workflow.context_package import (
            _persist_context_package,
        )
        from tests.memory.test_build import configure, source
        from tests.orchestration.legacy_state import seed_file_ledger

        configure(self.repo, min_similarity=0)
        source(
            self.repo,
            "CONTEXT.md",
            "# Prior memory\nStatus: accepted\ntransaction private body",
        )
        build(self.repo)
        root = self.repo / "state"
        # The Context Package reads records as files of a generation: a 1.x ledger (ADR 0036,
        # section 5, rules 2 and 3).
        ledger = seed_file_ledger(root)
        batch = {
            "batch_id": "batch-memory",
            "base_commit": self.base_commit,
            "goal": "transaction",
            "definition_of_done": ["Freeze pointers"],
            "context_packages": [],
        }
        first = _persist_context_package(
            self.repo,
            root,
            ledger,
            batch,
            role="shared",
            snapshot=self.candidate_commit,
            inclusion_reason="test",
        )
        self.assertEqual(first["memory"]["pointers"][0]["title"], "Prior memory")
        self.assertEqual(first["memory"]["pointers"][0]["source_type"], "glossary")
        self.assertNotIn("private body", json.dumps(first["memory"]))
        second = _persist_context_package(
            self.repo,
            root,
            ledger,
            batch,
            role="shared",
            snapshot=self.candidate_commit,
            inclusion_reason="test",
        )
        self.assertEqual(first, second)
        source(self.repo, "CONTEXT.md", "# Edited after freeze")
        refreshed = _persist_context_package(
            self.repo,
            root,
            ledger,
            batch,
            role="shared",
            snapshot=self.candidate_commit,
            inclusion_reason="test",
        )
        self.assertNotEqual(
            first["context_package_id"], refreshed["context_package_id"]
        )
        self.assertEqual(
            _load_context_package(root, first["context_package_id"]), first
        )
        batch["goal"] = "different query"
        third = _persist_context_package(
            self.repo,
            root,
            ledger,
            batch,
            role="shared",
            snapshot=self.candidate_commit,
            inclusion_reason="test",
        )
        self.assertNotEqual(first["context_package_id"], third["context_package_id"])

    def test_memory_ceiling_counts_envelope_and_skips_large_pointer_without_slot(
        self,
    ) -> None:
        memory: dict[str, object] = {
            "status": "ok",
            "diagnostic": "d" * 240,
            "identity": {
                "mode": "enabled",
                "query_input_hash": "a" * 64,
                "selection_policy": "fts-type-quota-v1",
            },
            "pointers": [
                {
                    "title": "Too large",
                    "status": "accepted",
                    "source_type": "adr",
                    "path": "docs/adr/" + "long" * 220 + ".md",
                    "source_hash": "b" * 64,
                    "inclusion_reason": "literal relevance; historical source requires verification",
                },
                {
                    "title": "Later small",
                    "status": "accepted",
                    "source_type": "adr",
                    "path": "docs/adr/small.md",
                    "source_hash": "c" * 64,
                    "inclusion_reason": "literal relevance; historical source requires verification",
                },
                {
                    "title": "Another small",
                    "status": "accepted",
                    "source_type": "adr",
                    "path": "docs/adr/another.md",
                    "source_hash": "d" * 64,
                    "inclusion_reason": "literal relevance; historical source requires verification",
                },
            ],
        }
        package = build_context_package(
            self.repo,
            self.base_commit,
            self.candidate_commit,
            min_starting_files=1,
            memory=memory,
            memory_top_k=1,
            memory_max_tokens=300,
        )
        self.assertEqual(
            [p["title"] for p in json.loads(package.to_json())["memory"]["pointers"]],
            ["Later small"],
        )
        self.assertLessEqual(
            estimate_tokens(json.dumps(package.memory, ensure_ascii=False)), 300
        )
        tight = build_context_package(
            self.repo,
            self.base_commit,
            self.candidate_commit,
            min_starting_files=1,
            memory=memory,
            memory_top_k=2,
            memory_max_tokens=200,
        )
        self.assertEqual(tight.memory["pointers"], [])

    def test_memory_uses_remaining_package_token_and_byte_budgets(self) -> None:
        memory: dict[str, object] = {
            "status": "ok",
            "diagnostic": "",
            "identity": {
                "mode": "enabled",
                "query_input_hash": "a" * 64,
                "selection_policy": "fts-type-quota-v1",
            },
            "pointers": [
                {
                    "title": "Too large",
                    "status": "accepted",
                    "source_type": "adr",
                    "path": "docs/adr/" + "long" * 220 + ".md",
                    "source_hash": "b" * 64,
                    "inclusion_reason": "literal relevance; historical source requires verification",
                },
                {
                    "title": "Later small",
                    "status": "accepted",
                    "source_type": "adr",
                    "path": "docs/adr/small.md",
                    "source_hash": "c" * 64,
                    "inclusion_reason": "literal relevance; historical source requires verification",
                },
            ],
        }
        empty: dict[str, object] = {**memory, "pointers": []}
        baseline = build_context_package(
            self.repo,
            self.base_commit,
            self.candidate_commit,
            min_starting_files=1,
            memory=empty,
        )
        for limit in ("tokens", "bytes"):
            with self.subTest(limit=limit):
                package = build_context_package(
                    self.repo,
                    self.base_commit,
                    self.candidate_commit,
                    min_starting_files=1,
                    memory=memory,
                    memory_top_k=1,
                    memory_max_tokens=10000,
                    max_package_tokens=baseline.estimated_tokens + 180
                    if limit == "tokens"
                    else 80000,
                    max_package_size_bytes=baseline.size_bytes + 360
                    if limit == "bytes"
                    else None,
                )
                self.assertEqual(
                    [
                        p["title"]
                        for p in json.loads(package.to_json())["memory"]["pointers"]
                    ],
                    ["Later small"],
                )
                self.assertEqual(package.diff, baseline.diff)
                self.assertEqual(package.starting_files, baseline.starting_files)
                self.assertEqual(package.file_hashes, baseline.file_hashes)
                self.assertEqual(package.precedent_cards, baseline.precedent_cards)
                self.assertLessEqual(package.size_bytes, baseline.size_bytes + 360)
                self.assertLessEqual(
                    package.estimated_tokens, baseline.estimated_tokens + 180
                )
        empty_only = build_context_package(
            self.repo,
            self.base_commit,
            self.candidate_commit,
            min_starting_files=1,
            memory=memory,
            max_package_tokens=baseline.estimated_tokens,
        )
        self.assertEqual(empty_only.memory["pointers"], [])
        no_cards_baseline = build_context_package(
            self.repo,
            self.base_commit,
            self.candidate_commit,
            min_starting_files=1,
            memory=empty,
            include_precedent_cards=False,
        )
        with self.assertRaises(ContextPackageError):
            build_context_package(
                self.repo,
                self.base_commit,
                self.candidate_commit,
                min_starting_files=1,
                memory=memory,
                max_package_size_bytes=no_cards_baseline.size_bytes - 1,
            )

    def test_empty_memory_envelope_must_fit_its_own_token_ceiling(self) -> None:
        envelope: dict[str, object] = {
            "status": "ok",
            "diagnostic": "",
            "identity": {
                "mode": "enabled",
                "query_input_hash": "a" * 64,
                "selection_policy": "fts-type-quota-v1",
            },
            "pointers": [],
        }
        oversized: dict[str, object] = {
            "title": "Too large",
            "source_type": "adr",
            "path": "docs/adr/" + "long" * 200,
            "status": "accepted",
            "source_hash": "b" * 64,
            "inclusion_reason": "literal relevance; historical source requires verification",
        }
        for candidates in ([], [oversized]):
            with self.subTest(candidates=bool(candidates)):
                with self.assertRaisesRegex(
                    ContextPackageError, "memory section estimate"
                ):
                    build_context_package(
                        self.repo,
                        self.base_commit,
                        self.candidate_commit,
                        min_starting_files=1,
                        memory={**envelope, "pointers": candidates},
                        memory_max_tokens=1,
                    )
        package = build_context_package(
            self.repo,
            self.base_commit,
            self.candidate_commit,
            min_starting_files=1,
            memory={**envelope, "pointers": [oversized]},
            memory_max_tokens=300,
        )
        self.assertEqual(package.memory["pointers"], [])
        self.assertLessEqual(
            estimate_tokens(json.dumps(package.memory, ensure_ascii=False)), 300
        )


def _two_commit_repo(
    root: Path, base_files: dict[str, str], change: dict[str, str]
) -> tuple[Path, str, str]:
    """Create a repository with a base commit and a candidate commit that writes `change`."""
    repo = root / "repo"
    repo.mkdir()
    _run("init", "-q", cwd=repo)
    _run("config", "user.email", "test@example.invalid", cwd=repo)
    _run("config", "user.name", "Context Builder Test", cwd=repo)
    for path, content in base_files.items():
        _write(repo, path, content)
    _run("add", ".", cwd=repo)
    _run("commit", "-qm", "base", cwd=repo)
    base = _head(repo)
    for path, content in change.items():
        _write(repo, path, content)
    _run("add", ".", cwd=repo)
    _run("commit", "-qm", "candidate", cwd=repo)
    return repo, base, _head(repo)


def test_a_non_ascii_changed_path_reaches_the_diff_and_the_starting_files(
    tmp_path: Path,
) -> None:
    repo, base, candidate = _two_commit_repo(
        tmp_path, {"pkg/base.py": "value = 1\n"}, {"pkg/модуль.py": "value = 2\n"}
    )

    package = build_context_package(repo, base, candidate, min_starting_files=1)

    assert [item.path for item in package.starting_files] == ["pkg/модуль.py"]
    assert "+value = 2" in package.diff


# #1358: the preflight seeds of a Rust toolchain task, in the sorted brief order.
_RUST_TASK_SEEDS = [
    "native/harness-runtime/Cargo.toml",
    "native/harness-runtime/README.md",
    "native/harness-runtime/crates/cli/Cargo.toml",
    "native/harness-runtime/crates/cli/src/main.rs",
    "native/harness-runtime/crates/ipc/Cargo.toml",
    "native/harness-runtime/crates/ipc/src/lib.rs",
    "native/harness-runtime/crates/platform-ffi/Cargo.toml",
    "native/harness-runtime/crates/platform-ffi/src/lib.rs",
    "native/harness-runtime/crates/state/Cargo.toml",
    "native/harness-runtime/crates/state/src/lib.rs",
    "native/harness-runtime/crates/supervisor/Cargo.toml",
    "native/harness-runtime/crates/supervisor/src/lib.rs",
    "native/harness-runtime/rust-toolchain.toml",
]


def _seed_package(tmp_path: Path, seeds: list[str]) -> ContextPackage:
    """Build a package without a diff from `seeds` with the default starting-file ceiling."""
    repo, _, snapshot = _two_commit_repo(
        tmp_path, {path: f"// {path}\n" for path in seeds}, {"README.md": "# Project\n"}
    )
    return build_context_package(
        repo,
        snapshot,
        snapshot,
        min_starting_files=1,
        seed_paths=seeds,
        max_package_tokens=None,
    )


def test_the_default_ceiling_keeps_every_seed_of_a_thirteen_file_task(
    tmp_path: Path,
) -> None:
    package = _seed_package(tmp_path, _RUST_TASK_SEEDS)

    assert [item.path for item in package.starting_files] == _RUST_TASK_SEEDS
    assert package.map_selection["seed_paths"] == _RUST_TASK_SEEDS
    assert "native/harness-runtime/rust-toolchain.toml" in cast(
        list[str], package.map_selection["seed_paths"]
    )
    assert package.map_selection["seeds_truncated"] == []


def test_seeds_over_the_ceiling_are_recorded_as_truncated(tmp_path: Path) -> None:
    seeds = [f"pkg/module_{index:02}.py" for index in range(35)]

    package = _seed_package(tmp_path, seeds)

    assert [item.path for item in package.starting_files] == seeds[:30]
    assert package.map_selection["seed_paths"] == seeds
    assert package.map_selection["seeds_truncated"] == seeds[30:]


def test_a_nested_adr_precedent_is_read_from_its_own_path(tmp_path: Path) -> None:
    repo, base, candidate = _two_commit_repo(
        tmp_path,
        {
            "pkg/base.py": "value = 1\n",
            "docs/adr/archive/0001-base-module.md": "# Base module\n\nThe base contract.\n",
        },
        {"pkg/base.py": "value = 2\n"},
    )

    package = build_context_package(repo, base, candidate, min_starting_files=1)

    assert [card.id for card in package.precedent_cards] == ["0001-base-module"]
    assert package.precedent_cards[0].title == "Base module"
    assert package.precedent_cards[0].summary == "The base contract."
    assert "docs/adr/archive/0001-base-module.md" not in package.file_hashes


def test_a_matched_adr_precedent_is_a_card_without_its_full_text(
    tmp_path: Path,
) -> None:
    """A long matched ADR stays a precedent card; its full text is reached through memory."""
    adr_body = (
        "# Base module\n\nКонтракт базового модуля.\n\n"
        + "Подробности решения. " * 5000
    )
    repo, base, candidate = _two_commit_repo(
        tmp_path,
        {"pkg/base.py": "value = 1\n", "docs/adr/0001-base-module.md": adr_body},
        {"pkg/base.py": "value = 2\n"},
    )

    package = build_context_package(repo, base, candidate, min_starting_files=1)

    assert [card.id for card in package.precedent_cards] == ["0001-base-module"]
    assert "docs/adr/0001-base-module.md" not in package.file_hashes
    assert package.estimated_tokens < estimate_tokens(adr_body)


def _cyrillic_adr(title: str, keywords: str, *, paragraphs: int = 80) -> str:
    summary = f"Решение по {keywords}: " + ("подробное описание контракта модуля " * 10)
    body = "\n\n".join(
        f"Абзац {index}: контекст архитектурного решения для {keywords}."
        for index in range(paragraphs)
    )
    return f"# {title}\n\n{summary}\n\n{body}\n"


def test_r1_matched_cyrillic_adr_full_text_is_excluded_from_file_hashes_and_tokens(
    tmp_path: Path,
) -> None:
    large_adr = _cyrillic_adr("Базовый модуль", "base", paragraphs=120)
    repo, base, candidate = _two_commit_repo(
        tmp_path,
        {
            "pkg/base.py": "value = 1\n",
            "docs/adr/0001-base-contract.md": large_adr,
        },
        {"pkg/base.py": "value = 2\n"},
    )

    package = build_context_package(repo, base, candidate, min_starting_files=1)

    assert [card.id for card in package.precedent_cards] == ["0001-base-contract"]
    assert "docs/adr/0001-base-contract.md" not in package.file_hashes
    assert package.estimated_tokens < estimate_tokens(large_adr)


def test_r2_include_precedent_cards_false_returns_empty_cards(tmp_path: Path) -> None:
    repo, base, candidate = _two_commit_repo(
        tmp_path,
        {
            "pkg/base.py": "value = 1\n",
            "docs/adr/0001-base-contract.md": "# Base\n\nDescribes base behavior.\n",
        },
        {"pkg/base.py": "value = 2\n"},
    )

    package = build_context_package(
        repo,
        base,
        candidate,
        min_starting_files=1,
        include_precedent_cards=False,
    )

    assert package.precedent_cards == []


def test_r3_keywords_for_ignores_docs_adr_paths_adr_token_and_digits(
    tmp_path: Path,
) -> None:
    assert _keywords_for(["docs/adr/ADR-0081-foo.md"]) == set()
    assert (
        _keywords_for(["./docs/adr/ADR-0081-foo.md", "docs\\adr\\0002-bar.md"]) == set()
    )
    assert _keywords_for(["harness/ADR_0081_parser.py"]) == {"parser"}

    repo, base, candidate = _two_commit_repo(
        tmp_path,
        {
            "docs/adr/ADR-0081-foo.md": "# ADR 0081\n\nInitial version.\n",
            "docs/adr/ADR-0001-alpha.md": "# ADR 0001\n\nMentions ADR and 0081.\n",
            "docs/adr/ADR-0002-beta.md": "# ADR 0002\n\nAnother ADR record.\n",
        },
        {"docs/adr/ADR-0081-foo.md": "# ADR 0081\n\nUpdated version.\n"},
    )

    package = build_context_package(repo, base, candidate, min_starting_files=1)

    assert package.precedent_cards == []


def test_r4_precedent_card_limits_default_zero_and_tight_token_budget(
    tmp_path: Path,
) -> None:
    base_files: dict[str, str] = {"pkg/base_router.py": "value = 1\n"}
    # Two high-score ADRs (match both `base` and `router`), five lower-score ADRs (`base` only).
    base_files["docs/adr/0006-top-b.md"] = _cyrillic_adr(
        "Топ B", "base router", paragraphs=5
    )
    base_files["docs/adr/0005-top-a.md"] = _cyrillic_adr(
        "Топ A", "base router", paragraphs=5
    )
    for idx in range(1, 6):
        base_files[f"docs/adr/000{idx}-low-{idx}.md"] = _cyrillic_adr(
            f"Низкий {idx}", "base", paragraphs=5
        )
    repo, base, candidate = _two_commit_repo(
        tmp_path, base_files, {"pkg/base_router.py": "value = 2\n"}
    )

    default_pkg = build_context_package(repo, base, candidate, min_starting_files=1)
    assert len(default_pkg.precedent_cards) <= 5
    assert len(default_pkg.precedent_cards) >= 2
    assert [card.id for card in default_pkg.precedent_cards[:2]] == [
        "0005-top-a",
        "0006-top-b",
    ]
    cards_tokens = estimate_tokens(
        json.dumps(
            [
                {"id": c.id, "summary": c.summary, "title": c.title}
                for c in default_pkg.precedent_cards
            ],
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    assert cards_tokens <= 10_000

    zero_count = build_context_package(
        repo, base, candidate, min_starting_files=1, max_precedent_cards=0
    )
    assert zero_count.precedent_cards == []

    zero_tokens = build_context_package(
        repo, base, candidate, min_starting_files=1, precedent_cards_max_tokens=0
    )
    assert zero_tokens.precedent_cards == []

    tight_tokens = build_context_package(
        repo, base, candidate, min_starting_files=1, precedent_cards_max_tokens=10
    )
    assert tight_tokens.precedent_cards == []


def test_r5_tail_trims_precedent_cards_to_fit_max_package_tokens(
    tmp_path: Path,
) -> None:
    large_module = ContextBuilderTests._large_module(functions=40, body_lines=30)
    base_files: dict[str, str] = {"pkg/base_router.py": large_module}
    base_files["docs/adr/0001-top-a.md"] = _cyrillic_adr(
        "Топ A", "base router", paragraphs=5
    )
    base_files["docs/adr/0002-top-b.md"] = _cyrillic_adr(
        "Топ B", "base router", paragraphs=5
    )
    for idx in range(3, 6):
        base_files[f"docs/adr/000{idx}-low-{idx}.md"] = _cyrillic_adr(
            f"Низкий {idx}", "base", paragraphs=5
        )
    repo, base, candidate = _two_commit_repo(
        tmp_path,
        base_files,
        {"pkg/base_router.py": large_module + "\ndef extra():\n    return 1\n"},
    )

    without_cards = build_context_package(
        repo,
        base,
        candidate,
        min_starting_files=1,
        section_index_min_tokens=1_000,
        include_precedent_cards=False,
        max_package_tokens=None,
    )
    with_two_cards = build_context_package(
        repo,
        base,
        candidate,
        min_starting_files=1,
        section_index_min_tokens=1_000,
        max_precedent_cards=2,
        precedent_cards_max_tokens=100_000,
        max_package_tokens=None,
    )
    with_all_cards = build_context_package(
        repo,
        base,
        candidate,
        min_starting_files=1,
        section_index_min_tokens=1_000,
        max_precedent_cards=5,
        precedent_cards_max_tokens=100_000,
        max_package_tokens=None,
    )
    assert len(with_all_cards.precedent_cards) == 5
    assert (
        without_cards.estimated_tokens
        < with_two_cards.estimated_tokens
        < with_all_cards.estimated_tokens
    )

    budget = with_two_cards.estimated_tokens
    trimmed = build_context_package(
        repo,
        base,
        candidate,
        min_starting_files=1,
        section_index_min_tokens=1_000,
        max_precedent_cards=5,
        precedent_cards_max_tokens=100_000,
        max_package_tokens=budget,
    )

    assert trimmed.estimated_tokens <= budget
    assert [card.id for card in trimmed.precedent_cards] == [
        card.id for card in with_two_cards.precedent_cards
    ]
    assert trimmed.starting_files[0].sections


def test_r6_budget_error_reports_section_breakdown_and_selects_fmea(
    tmp_path: Path,
) -> None:
    base_files: dict[str, str] = {"pkg/base.py": "value = 1\n"}
    for idx in range(1, 7):
        base_files[f"docs/adr/000{idx}-base-{idx}.md"] = _cyrillic_adr(
            f"Решение {idx}", "base", paragraphs=5
        )
    repo, base, candidate = _two_commit_repo(
        tmp_path, base_files, {"pkg/base.py": "value = 2\n"}
    )

    without_cards = build_context_package(
        repo,
        base,
        candidate,
        min_starting_files=1,
        include_precedent_cards=False,
        max_package_tokens=None,
    )
    with_cards = build_context_package(
        repo,
        base,
        candidate,
        min_starting_files=1,
        max_precedent_cards=None,
        precedent_cards_max_tokens=None,
        max_package_tokens=None,
    )
    assert with_cards.estimated_tokens > without_cards.estimated_tokens * 2

    with pytest.raises(ContextPackageError) as card_err:
        build_context_package(
            repo,
            base,
            candidate,
            min_starting_files=1,
            max_precedent_cards=None,
            precedent_cards_max_tokens=None,
            trim_precedent_cards=False,
            max_package_tokens=without_cards.estimated_tokens + 50,
        )
    assert card_err.value.fmea is FmeaId.CONTEXT_PACKAGE_PRECEDENT_CARDS_UNBOUNDED
    for marker in (
        "diff=",
        "starting_files=",
        "precedent_cards=",
        "6 cards",
        "memory=",
    ):
        assert marker in card_err.value.message

    with pytest.raises(ContextPackageError) as budget_err:
        build_context_package(
            repo,
            base,
            candidate,
            min_starting_files=1,
            max_package_tokens=1,
        )
    assert budget_err.value.fmea is FmeaId.CONTEXT_PACKAGE_BUDGET_EXCEEDED
    for marker in (
        "diff=",
        "starting_files=",
        "precedent_cards=0 (0 cards)",
        "memory=",
    ):
        assert marker in budget_err.value.message


@pytest.mark.parametrize(
    ("error", "message", "remedy"),
    [
        (
            subprocess.TimeoutExpired(["git"], 60),
            "did not finish within",
            "held Git lock",
        ),
        (
            FileNotFoundError("git"),
            "could not run git",
            "put the directory with the git executable on PATH",
        ),
    ],
)
def test_a_hung_or_unlaunchable_git_is_a_context_package_error(
    tmp_path: Path, error: BaseException, message: str, remedy: str
) -> None:
    repo, base, candidate = _two_commit_repo(
        tmp_path, {"pkg/base.py": "value = 1\n"}, {"pkg/base.py": "value = 2\n"}
    )
    with patch(
        "harness.context_builder.context_builder.subprocess.run", side_effect=error
    ):
        with pytest.raises(ContextPackageError) as raised:
            build_context_package(repo, base, candidate, min_starting_files=1)
    assert message in raised.value.message
    assert remedy in raised.value.remedy


def test_an_unlaunchable_repo_map_is_a_context_package_error(tmp_path: Path) -> None:
    repo, base, candidate = _two_commit_repo(
        tmp_path, {"pkg/base.py": "value = 1\n"}, {"pkg/base.py": "value = 2\n"}
    )
    with patch(
        "harness.context_builder.context_builder.build_repo_map",
        side_effect=PermissionError("repo_map"),
    ):
        with pytest.raises(ContextPackageError) as raised:
            build_context_package(repo, base, candidate, min_starting_files=1)
    assert "Repo Map failed" in raised.value.message
    assert raised.value.remedy


def test_read_files_error_translation_and_policy_redaction_edges(
    tmp_path: Path,
) -> None:
    from harness.context_builder import context_builder as cb
    from harness.repo_map.git_source import RepoMapGitError

    repo, _base, candidate = _two_commit_repo(
        tmp_path, {"pkg/base.py": "value = 1\n"}, {"pkg/base.py": "value = 2\n"}
    )
    assert cb._read_files(repo, candidate, []) == {}
    assert cb._read_file(repo, candidate, "pkg/base.py") == "value = 2\n"

    # RepoMapGitError timeout translates to GIT_TIMEOUT FMEA id.
    with patch(
        "harness.context_builder.context_builder.git_blob_contents",
        side_effect=RepoMapGitError("timeout", fmea=FmeaId.REPO_MAP_GIT_TIMEOUT),
    ):
        with pytest.raises(ContextPackageError) as timeout_err:
            cb._read_files(repo, candidate, ["pkg/base.py"])
    assert timeout_err.value.fmea is FmeaId.GIT_TIMEOUT

    # Missing blob raises clear ContextPackageError.
    with patch(
        "harness.context_builder.context_builder.git_blob_contents",
        return_value={"pkg/base.py": None},
    ):
        with pytest.raises(ContextPackageError, match="could not read blob"):
            cb._read_files(repo, candidate, ["pkg/base.py"])

    # Invalid orchestration.json policy wraps HarnessError cleanly.
    (repo / ".harness").mkdir(parents=True, exist_ok=True)
    (repo / ".harness/orchestration.json").write_text("{broken", encoding="utf-8")
    with pytest.raises(ContextPackageError, match="Repo Map failed"):
        cb._redact_symbol_patterns(repo)

    # _select_starting_files expands via graph and imported_by neighbours to meet min_files.
    selected = cb._select_starting_files(
        [("a.py", "M")],
        {"a.py": {"b.py"}},
        {"a.py": {"c.py"}},
        min_files=3,
        max_files=5,
        required=[],
    )
    assert [item.path for item in selected] == ["a.py", "b.py", "c.py"]


def test_score_starting_file_ranks_source_above_init_and_lock() -> None:
    from harness.context_builder.context_builder import score_starting_file

    core = score_starting_file(
        "harness/standards/rag.py",
        status="modified",
        graph_degree=3,
        file_bytes=4096,
    )
    init = score_starting_file(
        "harness/standards/__init__.py",
        status="modified",
        graph_degree=1,
        file_bytes=120,
    )
    lock = score_starting_file(
        "uv.lock",
        status="modified",
        graph_degree=0,
        file_bytes=50000,
    )
    catalog = score_starting_file(
        "harness/console/frontend/src/i18n/catalog.json",
        status="modified",
        graph_degree=0,
        file_bytes=20000,
    )
    required = score_starting_file(
        "harness/standards/__init__.py",
        status="modified",
        is_required=True,
        file_bytes=10,
    )
    assert 1 <= lock <= 10
    assert 1 <= init <= 10
    assert 1 <= catalog <= 10
    assert 1 <= core <= 10
    assert core >= 8
    assert init <= 3
    assert lock <= 2
    assert catalog < core
    assert required == 10


def test_select_starting_files_prefers_top_utility_over_init_and_alphabet() -> None:
    from harness.context_builder.context_builder import _select_starting_files

    changed = [
        ("pkg/__init__.py", "modified"),
        ("pkg/service.py", "modified"),
        ("uv.lock", "modified"),
    ]
    graph: dict[str, set[str]] = {
        "pkg/service.py": {"pkg/model.py", "pkg/__init__.py"},
    }
    imported_by: dict[str, set[str]] = {
        "pkg/model.py": {"pkg/service.py"},
        "pkg/__init__.py": {"pkg/service.py"},
    }
    sizes = {
        "pkg/__init__.py": 64,
        "pkg/service.py": 3200,
        "pkg/model.py": 2400,
        "uv.lock": 40000,
    }
    top_one = _select_starting_files(
        changed, graph, imported_by, min_files=1, max_files=1, file_sizes=sizes
    )
    assert [item.path for item in top_one] == ["pkg/service.py"]
    assert top_one[0].utility_score is not None
    assert top_one[0].utility_score >= 8

    # Neighbor expansion must prefer substantive module over __init__.py even though '_' < 'm'.
    expanded = _select_starting_files(
        [("pkg/service.py", "modified")],
        graph,
        imported_by,
        min_files=2,
        max_files=2,
        file_sizes=sizes,
    )
    assert [item.path for item in expanded] == ["pkg/service.py", "pkg/model.py"]
    assert all(
        item.utility_score is not None and 1 <= item.utility_score <= 10
        for item in expanded
    )
