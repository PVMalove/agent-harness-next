"""ChangeImpact: ImpactSet по diff `base..candidate` и графу импортов Repo Map (ADR 0023, раздел 1)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from harness.repo_map.backend import ParseOutcome
from harness.repo_map.bundle_worker import FileFacts, ImportFact
from harness.repo_map.change_impact import (
    ChangedPath,
    ImpactSet,
    compute_change_impact,
    path_unknown_code,
    production_paths,
)
from harness.repo_map.git_source import diff_name_status, read_blobs
from harness.repo_map.policy import RepoMapPolicy
from tests._support.git import (
    init_configured_repo,
    run_git,
    write_files,
)

_git = run_git
_write = write_files

_IMPORT = re.compile(r"^import ([\w.]+)$", re.MULTILINE)
_FROM = re.compile(r"^from ([\w.]+) import ([\w, ]+)$", re.MULTILINE)


class RegexBackend:
    """A `ParserBackend` that reads `import x` and `from x import y` lines of the commit."""

    def __init__(self, repo: Path) -> None:
        self._repo = repo

    def identity(self) -> str:
        return "regex"

    def parse(self, commit: str, paths: list[str]) -> ParseOutcome:
        blobs = read_blobs(
            self._repo, commit, paths, max_file_bytes=1_000_000, timeout_seconds=30
        )
        records: dict[str, dict[str, object]] = {
            path: {"path": path, "signatures": [], "parser_status": "ok"}
            for path in paths
        }
        facts: dict[str, FileFacts] = {}
        for path in paths:
            content = blobs[path].content
            if not path.endswith(".py") or content is None:
                continue
            text = content.decode("utf-8")
            imports = [
                ImportFact(module=module, level=0, names=[])
                for module in _IMPORT.findall(text)
            ] + [
                ImportFact(
                    module=module,
                    level=0,
                    names=[name.strip() for name in names.split(",")],
                )
                for module, names in _FROM.findall(text)
            ]
            facts[path] = FileFacts(
                parser_status="ok",
                signatures=[],
                imports=imports,
                definitions=[],
                references=[],
            )
        return ParseOutcome(
            True,
            "regex",
            {},
            records,
            facts,
            [],
            {".py": "python"},
        )


class UnavailableBackend:
    def identity(self) -> str:
        return "unavailable"

    def parse(self, commit: str, paths: list[str]) -> ParseOutcome:
        return ParseOutcome.degraded("parser bundle is not installed", {})


def _init(repo: Path) -> None:
    init_configured_repo(repo, name="Test", email="test@example.invalid")


def _commit(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)
    return _git(repo, "rev-parse", "HEAD")


BASE_FILES = {
    "pkg/__init__.py": "",
    "pkg/core.py": "VALUE = 1\n",
    "pkg/lib.py": "from pkg import core\n",
    "pkg/app.py": "import pkg.lib\n",
    "pkg/standalone.py": "OTHER = 2\n",
    "tests/__init__.py": "",
    "tests/test_app.py": "import pkg.app\n",
    "tests/test_standalone.py": "import pkg.standalone\n",
}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    _init(root)
    _write(root, BASE_FILES)
    _commit(root, "base")
    return root


def _impact(repo: Path, base: str, **kwargs: object) -> ImpactSet:
    candidate = _git(repo, "rev-parse", "HEAD")
    return compute_change_impact(
        repo,
        base,
        candidate,
        backend=RegexBackend(repo),
        **kwargs,  # type: ignore[arg-type]
    )


def _base(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD")


def _codes(impact: ImpactSet) -> set[str]:
    return {reason.code for reason in impact.unknown}


def test_a_modified_module_impacts_its_reverse_import_closure_and_tests(
    repo: Path,
) -> None:
    base = _base(repo)
    _write(repo, {"pkg/core.py": "VALUE = 2\n"})
    _commit(repo, "change core")

    impact = _impact(repo, base)

    assert impact.changed == (ChangedPath("modified", "pkg/core.py", None),)
    assert impact.impacted_modules == ("pkg/app.py", "pkg/core.py", "pkg/lib.py")
    assert impact.related_tests == ("tests/test_app.py",)
    assert impact.unknown == ()


def test_added_deleted_and_renamed_paths_are_all_changed(repo: Path) -> None:
    base = _base(repo)
    _write(repo, {"pkg/extra.py": "EXTRA = 1\n"})
    _git(repo, "rm", "-q", "pkg/standalone.py", "tests/test_standalone.py")
    _git(repo, "mv", "pkg/app.py", "pkg/application.py")
    _commit(repo, "reshape")

    impact = _impact(repo, base)

    assert set(impact.changed) == {
        ChangedPath("added", "pkg/extra.py", None),
        ChangedPath("deleted", "pkg/standalone.py", None),
        ChangedPath("deleted", "tests/test_standalone.py", None),
        ChangedPath("renamed", "pkg/application.py", "pkg/app.py"),
    }
    assert "pkg/extra.py" in impact.impacted_modules
    assert "pkg/application.py" in impact.impacted_modules


def test_related_tests_are_not_cut_off_at_the_first_changed_files(
    tmp_path: Path,
) -> None:
    root = tmp_path / "wide"
    _init(root)
    files = {"pkg/__init__.py": "", "tests/__init__.py": ""}
    for index in range(15):
        files[f"pkg/m{index:02}.py"] = "X = 1\n"
        files[f"tests/test_m{index:02}.py"] = f"import pkg.m{index:02}\n"
    _write(root, files)
    base = _commit(root, "base")
    _write(root, {f"pkg/m{index:02}.py": "X = 2\n" for index in range(15)})
    _commit(root, "change all")

    impact = _impact(root, base)

    assert impact.related_tests == tuple(f"tests/test_m{i:02}.py" for i in range(15))
    assert impact.unknown == ()


@pytest.mark.parametrize(
    "path",
    [
        "conftest.py",
        "tests/conftest.py",
        "tests/nested/conftest.py",
        "pyproject.toml",
        "uv.lock",
        "Makefile",
        ".github/workflows/verify.yml",
        "scripts/verify.py",
        "scripts/verification/stage.py",
        "harness/CAPABILITIES.json",
        "skills/first-party/x/SKILL.md",
    ],
)
def test_build_and_verification_config_changes_set_unknown(
    repo: Path, path: str
) -> None:
    base = _base(repo)
    _write(repo, {path: "changed\n"})
    _commit(repo, "touch config")

    impact = _impact(repo, base)

    assert impact.unknown
    assert {reason.path for reason in impact.unknown} >= {path}


def test_a_non_python_file_sets_unknown(repo: Path) -> None:
    base = _base(repo)
    _write(repo, {"docs/notes.md": "text\n"})
    _commit(repo, "docs")

    assert _codes(_impact(repo, base)) == {"non-python-file"}


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("pyproject.toml", "build-config-changed"),
        ("tests/conftest.py", "build-config-changed"),
        (".github/workflows/ci.yml", "build-config-changed"),
        ("skills/first-party/x/SKILL.md", "capabilities-or-skills-changed"),
        ("docs/notes.md", None),
        ("services/x.py", None),
    ],
)
def test_the_path_code_matches_the_unknown_reason_of_a_diff(
    repo: Path, path: str, code: str | None
) -> None:
    """`path_unknown_code` is the one-path rule of the diff, without `non-python-file`."""
    base = _base(repo)
    _write(repo, {path: "changed\n"})
    _commit(repo, "touch one path")

    reasons = {
        reason.code for reason in _impact(repo, base).unknown if reason.path == path
    }

    assert path_unknown_code(path) == code
    if code is not None:
        assert code in reasons


def test_a_renamed_module_that_others_import_sets_unknown(repo: Path) -> None:
    base = _base(repo)
    _git(repo, "mv", "pkg/core.py", "pkg/kernel.py")
    _commit(repo, "rename core")

    impact = _impact(repo, base)

    assert _codes(impact) == {"removed-module-referenced"}
    assert "pkg/lib.py" in impact.impacted_modules
    assert "tests/test_app.py" in impact.related_tests


def test_a_deleted_module_that_others_import_sets_unknown(repo: Path) -> None:
    base = _base(repo)
    _git(repo, "rm", "-q", "pkg/core.py")
    _commit(repo, "delete core")

    assert _codes(_impact(repo, base)) == {"removed-module-referenced"}


class CountingBackend(RegexBackend):
    """A regex backend that records the paths parsed at each commit."""

    def __init__(self, repo: Path) -> None:
        super().__init__(repo)
        self.parsed: dict[str, list[str]] = {}

    def parse(self, commit: str, paths: list[str]) -> ParseOutcome:
        self.parsed.setdefault(commit, []).extend(paths)
        return super().parse(commit, paths)


def test_a_deleted_module_parses_the_repository_once_and_the_base_only_for_changes(
    repo: Path,
) -> None:
    base = _base(repo)
    _git(repo, "rm", "-q", "pkg/core.py")
    candidate = _commit(repo, "delete core")
    backend = CountingBackend(repo)

    impact = compute_change_impact(repo, base, candidate, backend=backend)

    assert _codes(impact) == {"removed-module-referenced"}
    assert "pkg/lib.py" in impact.impacted_modules
    assert sorted(backend.parsed[candidate]) == sorted(
        path for path in BASE_FILES if path != "pkg/core.py"
    )
    assert backend.parsed[base] == ["pkg/core.py"]


def test_a_renamed_module_nobody_imports_stays_known(repo: Path) -> None:
    base = _base(repo)
    _write(repo, {"pkg/orphan.py": "Z = 1\n"})
    base = _commit(repo, "add orphan")
    _git(repo, "mv", "pkg/orphan.py", "pkg/loner.py")
    _commit(repo, "rename orphan")

    impact = _impact(repo, base)

    assert impact.unknown == ()
    assert impact.changed == (ChangedPath("renamed", "pkg/loner.py", "pkg/orphan.py"),)


def test_related_tests_above_the_threshold_set_unknown(repo: Path) -> None:
    base = _base(repo)
    _write(repo, {"pkg/core.py": "VALUE = 2\n", "pkg/standalone.py": "OTHER = 3\n"})
    _commit(repo, "change two")

    within = _impact(repo, base, max_related_tests=2)
    above = _impact(repo, base, max_related_tests=1)

    assert within.unknown == ()
    assert _codes(above) == {"related-tests-over-threshold"}
    assert above.related_tests == ("tests/test_app.py", "tests/test_standalone.py")


def test_a_dynamic_import_in_a_touched_module_sets_unknown(repo: Path) -> None:
    base = _base(repo)
    _write(repo, {"pkg/standalone.py": "import importlib\nOTHER = 2\n"})
    _commit(repo, "dynamic")

    assert _codes(_impact(repo, base)) == {"dynamic-import"}


class BrokenParseBackend(RegexBackend):
    """A regex backend that reports one file as unparsable: a record without facts."""

    def __init__(self, repo: Path, broken: str) -> None:
        super().__init__(repo)
        self._broken = broken

    def parse(self, commit: str, paths: list[str]) -> ParseOutcome:
        outcome = super().parse(commit, paths)
        outcome.records[self._broken]["parser_status"] = "syntax_error"
        del outcome.facts[self._broken]
        return outcome


def _unseen(impact: ImpactSet) -> list[tuple[str, str]]:
    return [
        (reason.code, reason.path)
        for reason in impact.unknown
        if reason.code == "unseen-importer"
    ]


def test_an_importer_the_policy_hides_from_the_graph_sets_unknown(repo: Path) -> None:
    _write(repo, {"pkg/hidden.py": "from pkg import core\n"})
    base = _commit(repo, "hidden importer")
    _write(repo, {"pkg/core.py": "VALUE = 2\n"})
    _commit(repo, "change core")

    impact = _impact(repo, base, policy=RepoMapPolicy(deny_paths=("pkg/hidden.py",)))

    assert _unseen(impact) == [("unseen-importer", "pkg/hidden.py")]


def test_a_hidden_file_that_never_names_an_impacted_module_keeps_the_impact_known(
    repo: Path,
) -> None:
    _write(repo, {"pkg/hidden.py": "OTHER = 3\n"})
    base = _commit(repo, "hidden file")
    _write(repo, {"pkg/core.py": "VALUE = 2\n"})
    _commit(repo, "change core")

    impact = _impact(repo, base, policy=RepoMapPolicy(deny_paths=("pkg/hidden.py",)))

    assert impact.unknown == ()


def test_an_importer_the_parser_could_not_read_sets_unknown(repo: Path) -> None:
    _write(repo, {"pkg/broken.py": "from pkg import core\n"})
    base = _commit(repo, "importer")
    _write(repo, {"pkg/core.py": "VALUE = 2\n"})
    candidate = _commit(repo, "change core")

    impact = compute_change_impact(
        repo, base, candidate, backend=BrokenParseBackend(repo, "pkg/broken.py")
    )

    assert _unseen(impact) == [("unseen-importer", "pkg/broken.py")]


def test_an_unavailable_parser_sets_graph_degraded(repo: Path) -> None:
    base = _base(repo)
    _write(repo, {"pkg/core.py": "VALUE = 2\n"})
    candidate = _commit(repo, "change core")

    impact = compute_change_impact(repo, base, candidate, backend=UnavailableBackend())

    assert impact.changed == (ChangedPath("modified", "pkg/core.py", None),)
    assert impact.impacted_modules == ()
    assert impact.related_tests == ()
    assert [(reason.code, reason.detail) for reason in impact.unknown] == [
        ("graph-degraded", "parser bundle is not installed")
    ]


def test_an_empty_diff_has_an_empty_known_impact(repo: Path) -> None:
    base = _base(repo)

    impact = _impact(repo, base)

    assert impact == ImpactSet((), (), (), ())


SERVICE_FILES = {
    "svc_a/services/x.py": "def f(): return 1\n",
    "svc_a/tests/unit/test_x.py": "from services.x import f\n",
    "svc_b/services/x.py": "def f(): return 2\n",
    "svc_b/tests/unit/test_x.py": "from services.x import f\n",
}


def _changed_service_module(repo: Path, files: dict[str, str]) -> str:
    """Commit ``files`` as the base, then change ``svc_a/services/x.py``; returns the base."""
    _write(repo, files)
    base = _commit(repo, "services")
    _write(repo, {"svc_a/services/x.py": "def f(): return 3\n"})
    _commit(repo, "change the service module")
    return base


def _reasons(impact: ImpactSet, code: str) -> list[str]:
    return [reason.path for reason in impact.unknown if reason.code == code]


def test_a_source_root_resolves_an_import_from_the_service_directory(
    repo: Path,
) -> None:
    base = _changed_service_module(repo, SERVICE_FILES)

    impact = _impact(
        repo, base, policy=RepoMapPolicy(python_source_roots=("svc_a", "svc_b"))
    )

    # Each service imports its own `services.x`: the other service's test is not related.
    assert impact.related_tests == ("svc_a/tests/unit/test_x.py",)
    assert impact.impacted_modules == ("svc_a/services/x.py",)
    assert impact.unknown == ()


def test_an_unresolved_import_that_may_name_a_changed_module_sets_unknown(
    repo: Path,
) -> None:
    base = _changed_service_module(repo, SERVICE_FILES)

    impact = _impact(repo, base)

    # Without source roots the graph has no edge, so the plan must widen instead of staying
    # focused on an empty selection.
    assert impact.related_tests == ()
    assert _reasons(impact, "unresolved-import") == [
        "svc_a/tests/unit/test_x.py",
        "svc_b/tests/unit/test_x.py",
    ]


def test_a_src_layout_library_is_imported_by_its_package_name(repo: Path) -> None:
    _write(
        repo,
        {
            "libs/tare/src/mes_tare/__init__.py": "RULE = 1\n",
            "libs/tare/tests/test_tare_rules.py": "from mes_tare import RULE\n",
            "svc_a/services/weigh.py": "import mes_tare\n",
            "svc_a/tests/test_weigh.py": "from services.weigh import run\n",
        },
    )
    base = _commit(repo, "library")
    _write(repo, {"libs/tare/src/mes_tare/__init__.py": "RULE = 2\n"})
    _commit(repo, "change the library")

    impact = _impact(
        repo, base, policy=RepoMapPolicy(python_source_roots=("libs/*/src", "svc_a"))
    )

    assert impact.related_tests == (
        "libs/tare/tests/test_tare_rules.py",
        "svc_a/tests/test_weigh.py",
    )
    assert impact.impacted_modules == (
        "libs/tare/src/mes_tare/__init__.py",
        "svc_a/services/weigh.py",
    )
    assert impact.unknown == ()


def test_a_name_in_two_service_roots_is_ambiguous_for_an_outside_importer(
    repo: Path,
) -> None:
    base = _changed_service_module(
        repo, SERVICE_FILES | {"tests/test_contract.py": "from services.x import f\n"}
    )

    impact = _impact(
        repo, base, policy=RepoMapPolicy(python_source_roots=("svc_a", "svc_b"))
    )

    # No edge is guessed for the outside importer: its test is not related, the impact is unknown.
    assert impact.related_tests == ("svc_a/tests/unit/test_x.py",)
    assert [
        (reason.path, reason.detail)
        for reason in impact.unknown
        if reason.code == "ambiguous-import"
    ] == [
        (
            "tests/test_contract.py",
            "import 'services.x' matches svc_a/services/x.py, svc_b/services/x.py",
        )
    ]
    assert _codes(impact) == {"ambiguous-import"}


def test_a_file_under_a_source_root_is_still_imported_by_its_repository_path(
    repo: Path,
) -> None:
    base = _changed_service_module(
        repo, SERVICE_FILES | {"tests/test_full.py": "import svc_a.services.x\n"}
    )

    impact = _impact(
        repo, base, policy=RepoMapPolicy(python_source_roots=("svc_a", "svc_b"))
    )

    assert impact.related_tests == (
        "svc_a/tests/unit/test_x.py",
        "tests/test_full.py",
    )
    assert impact.unknown == ()


def test_an_unresolved_import_of_another_package_keeps_the_impact_known(
    repo: Path,
) -> None:
    _write(
        repo,
        {
            "pkg/models.py": "A = 1\n",
            "pkg/json.py": "B = 1\n",
            # A third-party module with the same last segment, and a standard library module.
            "pkg/views.py": "from django.db import models\nimport json\n",
        },
    )
    base = _commit(repo, "names shared with other packages")
    _write(repo, {"pkg/models.py": "A = 2\n", "pkg/json.py": "B = 2\n"})
    _commit(repo, "change them")

    impact = _impact(repo, base)

    assert impact.unknown == ()


def test_production_paths_keep_only_changed_production_files_with_exclusion_reasons(
    repo: Path,
) -> None:
    _write(repo, {"pkg/old.py": "OLD = 1\n", "pkg/generated_x.py": "G = 1\n"})
    base = _commit(repo, "files to change later")
    _write(
        repo,
        {
            "pkg/core.py": "VALUE = 2\n",
            "pkg/new.py": "NEW = 1\n",
            "tests/test_core.py": "def test_core():\n    pass\n",
            "conftest.py": "",
            "pkg/fixtures/data.py": "DATA = 1\n",
            "pyproject.toml": "[project]\nname = 'x'\n",
            "pkg/generated_x.py": "G = 2\n",
        },
    )
    _git(repo, "rm", "-q", "pkg/old.py")
    candidate = _commit(repo, "mixed change")
    changed = diff_name_status(repo, base, candidate, 30, detect_renames=True)

    scope = production_paths(changed, exclude_paths=("pkg/generated_*",))

    assert scope.files == ("pkg/core.py", "pkg/new.py")
    assert scope.excluded == (
        ("conftest.py", "config"),
        ("pkg/fixtures/data.py", "fixture"),
        ("pkg/generated_x.py", "excluded-path"),
        ("pkg/old.py", "deleted"),
        ("pyproject.toml", "config"),
        ("tests/test_core.py", "test"),
    )
    assert production_paths(changed, exclude_paths=("pkg/generated_*",)) == scope
