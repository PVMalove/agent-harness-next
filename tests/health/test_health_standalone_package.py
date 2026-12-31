"""Тесты автономного запуска пакета health без корневого пакета harness."""

from __future__ import annotations

import importlib
import importlib.util
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
# Mirrors exactly what CAPABILITIES.json's engineering-suite capability copies into an installed
# project's .harness/ for health and its runtime dependencies (file and directory entries).
_FILE_RESOURCES = (
    "errors.py",
    "json_types.py",
    "storage.py",
    "token_estimator.py",
    "configuration.py",
    "dependency_groups.py",
    "configuration_schema.py",
    "skill_profiles.py",
    "flows.py",
    "builtin_flows.py",
    "context_budget.py",
)
_DIR_RESOURCES = ("repo_map", "health", "memory", "release", "gate_runner", "fmea")


def _install_shipped_only_tree(tmp_path: Path) -> Path:
    """Скопировать в изолированный каталог только поставляемые ресурсы пакета health."""
    installed = tmp_path / "installed" / ".harness"
    installed.mkdir(parents=True)
    for name in _FILE_RESOURCES:
        shutil.copy(_REPO_ROOT / "harness" / name, installed / name)
    for name in _DIR_RESOURCES:
        shutil.copytree(_REPO_ROOT / "harness" / name, installed / name)
    assert not (
        installed.parent / "harness"
    ).exists()  # no canonical harness/ next to it
    return installed


def _take_harness_modules() -> dict[str, ModuleType]:
    """Выгрузить модули harness из процесса и вернуть их."""
    names = [n for n in sys.modules if n == "harness" or n.startswith("harness.")]
    return {name: sys.modules.pop(name) for name in names}


@pytest.fixture
def no_harness() -> Iterator[None]:
    """Тест загружает свою копию harness, а после него в процессе снова только прежние модули."""
    before = _take_harness_modules()
    yield
    _take_harness_modules()
    sys.modules.update(before)


def _load_standalone_health(installed: Path) -> ModuleType:
    """Загрузить .harness/health/__init__.py напрямую по пути под именем harness.health."""
    health_dir = installed / "health"
    spec = importlib.util.spec_from_file_location(
        "harness.health",
        health_dir / "__init__.py",
        submodule_search_locations=[str(health_dir)],
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["harness.health"] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.usefixtures("no_harness")
def test_registry_runs_from_a_copied_health_only_tree_with_no_bin_harness(
    tmp_path: Path,
) -> None:
    """Проверить, что реестр проверок запускается из изолированной копии без harness.py."""
    installed = _install_shipped_only_tree(tmp_path)

    _load_standalone_health(installed)
    registry = importlib.import_module("harness.health.registry")

    target_repo = tmp_path / "target"
    target_repo.mkdir()
    report = registry.run(target_repo)

    assert {check.group for check in report.checks} == {
        "files",
        "directories",
        "repo_map",
        "memory",
        "standards",
        "environment",
        "hooks",
        "tracker",
        "orchestration",
    }
    assert {check.status for check in report.checks} <= {
        "ok",
        "warn",
        "fail",
        "skipped",
    }
    # The one detection function that cannot ship (snapshot_diff needs harness/bin/harness.py's own
    # CAPABILITIES.json/source tree) degrades to 'skipped' instead of raising FileNotFoundError.
    snapshot = next(
        check for check in report.checks if check.id == "files.skill_snapshot"
    )
    assert snapshot.status == "skipped"


@pytest.mark.usefixtures("no_harness")
def test_the_copied_health_reads_the_hooks_of_its_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Проверить, что изолированная копия берёт правила и описания ИИ из `.claude/hooks`."""
    installed = _install_shipped_only_tree(tmp_path)
    hooks = installed.parent / ".claude/hooks"
    ignored = shutil.ignore_patterns("__pycache__")
    shutil.copytree(_REPO_ROOT / "harness/project/hooks", hooks, ignore=ignored)
    monkeypatch.setattr(sys, "path", [p for p in sys.path if Path(p) != _REPO_ROOT])

    _load_standalone_health(installed)
    catalog = importlib.import_module("harness.health.hook_catalog")

    assert {item.runtime for item in catalog.runtimes()} >= {"claude", "codex"}
    guard = catalog.rule("test-author-guard")
    assert sys.modules[type(guard).__module__].__file__ == str(hooks / "guard_rules.py")
    assert not list(hooks.rglob("__pycache__"))


@pytest.mark.usefixtures("no_harness")
def test_registry_runs_without_crashing_even_with_a_lock_file_present(
    tmp_path: Path,
) -> None:
    """Проверить, что реестр проверок выполняется без ошибок при наличии файла harness.lock."""
    import json

    installed = _install_shipped_only_tree(tmp_path)

    _load_standalone_health(installed)
    registry = importlib.import_module("harness.health.registry")

    target_repo = tmp_path / "target"
    (target_repo / ".harness").mkdir(parents=True)
    (target_repo / ".harness" / "harness.lock").write_text(
        json.dumps({"schema": 1, "capabilities": ["project-foundation"], "files": {}}),
        encoding="utf-8",
    )

    report = registry.run(target_repo)

    ids = {check.id for check in report.checks}
    assert ids == {
        "files.lock",
        "files.seed_baseline",
        "files.agents_md",
        "files.discovery_links",
        "files.worktree_profile",
        "files.project_json",
        "files.sandboxes",
        "files.orchestration_config",
        "files.skill_snapshot",
        "files.skill_registry",
        "files.skill_profiles",
        "files.context_budget",
        "files.flows",
        "files.overlay_locks",
        "files.integrations",
        "files.verification_routing",
        "directories.harness",
        "directories.sandboxes",
        "directories.cache",
        "directories.logs",
        "directories.scratch",
        "directories.pr_body",
        "directories.runs",
        "directories.reports",
        "directories.worktrees",
        "directories.orchestration_state",
        "repo_map.tier",
        "memory.index",
        "memory.model",
        "standards.config",
        "standards.catalog",
        "standards.index",
        "standards.rag",
        "standards.rag_model",
        "environment.os",
        "environment.git",
        "environment.git_identity",
        "environment.git_config",
        "environment.gitattributes",
        "environment.line_endings",
        "environment.python",
        "environment.uv",
        "environment.glab",
        "environment.dev_env",
        "environment.qa_executables",
        "environment.c_linker",
        "environment.runtime_socket_path",
        "environment.output_encoding",
        "environment.codex_sandbox",
        "environment.claude_sandbox",
        "environment.gemini_sandbox",
        "environment.antigravity_sandbox",
        "environment.codex_uv_cache",
        "environment.claude_uv_cache",
        "environment.gemini_uv_cache",
        "environment.antigravity_uv_cache",
        "environment.long_paths",
        "environment.path_length",
        "environment.pytest_temp",
        "environment.symlinks",
        "environment.hook_bash",
        "hooks.policy",
        "hooks.activity",
        "hooks.test_author",
        "hooks.test_author_config",
        "hooks.test_author_root",
        "hooks.test_author_trust",
        "hooks.test_author_guard",
        "hooks.test_author_runner",
        "hooks.test_author_probe",
        "tracker.project",
        "tracker.auth",
        "tracker.reachability",
        "tracker.permissions",
        "tracker.labels",
        "tracker.git_base",
        "orchestration.runtime",
        "orchestration.runtime_build",
        "orchestration.ledger_summary",
        "orchestration.unfinished_batches",
        "orchestration.blocked_batches",
        "orchestration.stale_dispatches",
        "orchestration.orphaned_worktrees",
        "orchestration.disposable_data",
        "orchestration.adapters",
        "orchestration.worker_binaries",
        "orchestration.rebaser_route",
    }
    # The project tracker resolver ships inside .harness/health/ and runs from the copied tree.
    project = next(check for check in report.checks if check.id == "tracker.project")
    assert project.status == "ok", project.message


def test_backend_orchestration_shipped_modules_have_no_missing_harness_imports() -> (
    None
):
    """Every Python module shipped by CAPABILITIES.json's backend-orchestration capability
    (including engineering-suite) must resolve all `harness.*` imports within shipped resources."""
    import ast
    import json

    capabilities = json.loads(
        (_REPO_ROOT / "harness" / "CAPABILITIES.json").read_text(encoding="utf-8")
    )

    def resolve_resources(name: str) -> list[str]:
        entry = capabilities[name]
        resources = resolve_resources(entry["extends"]) if "extends" in entry else []
        resources.extend(entry.get("resources", []))
        return resources

    provided_top: set[str] = set()
    shipped_py: list[Path] = []
    for rel in resolve_resources("backend-orchestration"):
        target = _REPO_ROOT / "harness" / rel
        assert target.exists(), f"missing capability resource: harness/{rel}"
        if target.is_file():
            if target.suffix == ".py":
                shipped_py.append(target)
                provided_top.add(target.stem)
        elif target.is_dir():
            provided_top.add(rel.split("/")[0])
            shipped_py.extend(sorted(target.rglob("*.py")))
    # `harness.project.hooks` устанавливается в `.claude/hooks`: его открывает `hook_catalog.py`.
    provided_top.add("project")

    missing: list[str] = []
    for path in sorted(shipped_py):
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for node in ast.walk(tree):
            tops: list[tuple[str, int]] = []
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("harness."):
                        tops.append((alias.name.split(".")[1], node.lineno))
            elif (
                isinstance(node, ast.ImportFrom)
                and node.module
                and node.module.startswith("harness.")
            ):
                tops.append((node.module.split(".")[1], node.lineno))
            for top, lineno in tops:
                if top not in provided_top:
                    missing.append(
                        f"{path.relative_to(_REPO_ROOT)}:{lineno} -> harness.{top}"
                    )

    assert missing == [], f"unshipped harness imports in CAPABILITIES.json: {missing}"


@pytest.mark.usefixtures("no_harness")
def test_standalone_health_validates_release_and_warns_on_ambiguous_version_files(
    tmp_path: Path,
) -> None:
    """Проверить, что автономный health проверяет release и предупреждает о неоднозначности."""
    import json

    installed = _install_shipped_only_tree(tmp_path)

    _load_standalone_health(installed)
    checks = importlib.import_module("harness.health.checks.files")
    context_module = importlib.import_module("harness.health.context")

    target_repo = tmp_path / "target"
    (target_repo / ".harness").mkdir(parents=True)
    project = {
        "language": "ru",
        "base_branch": "main",
        "branch_pattern": "^feature/.+",
        "qa_gate_commands": ["make lint"],
    }
    project_path = target_repo / ".harness" / "project.json"
    project_path.write_text(json.dumps(project), encoding="utf-8")
    (target_repo / "pyproject.toml").write_text(
        '[project]\nversion = "1.0.0"\n', encoding="utf-8"
    )
    (target_repo / "package.json").write_text('{"version": "1.0.0"}', encoding="utf-8")
    context = context_module.HealthContext(repo=target_repo, lock=None, online=False)

    warning = checks.check_project_json(context)
    project_path.write_text(
        json.dumps({**project, "release": {"version_files": "VERSION"}}),
        encoding="utf-8",
    )
    failure = checks.check_project_json(context)

    assert warning.status == "warn"
    assert "package.json, pyproject.toml" in warning.message
    assert failure.status == "fail"
    assert "release.version_files" in failure.message
