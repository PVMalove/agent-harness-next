"""Сквозные тесты CLI команды harness health."""

from __future__ import annotations

import json
import runpy
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.health import registry as health_registry
from harness.health.context import HealthContext
from harness.health.model import CheckResult

CLI = runpy.run_path(
    str(Path(__file__).resolve().parents[2] / "harness" / "bin" / "harness.py")
)


def _init_repo(path: Path) -> None:
    """Инициализировать пустой git-репозиторий по указанному пути."""
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)


def test_cmd_health_exits_1_when_a_check_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Проверить, что CLI возвращает код 1 при наличии упавшей проверки."""
    _init_repo(tmp_path)

    exit_code = CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=False))

    assert exit_code == 1
    out = capsys.readouterr().out
    assert "отсутствует .harness/harness.lock" in out
    assert "Итого:" in out


def test_cmd_health_runs_every_check_without_early_exit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Проверить, что CLI запускает все проверки без преждевременного выхода."""
    _init_repo(tmp_path)

    CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=True))

    data = json.loads(capsys.readouterr().out)
    ids = {check["id"] for check in data["checks"]}
    # Every registered group ran, not just the first failing one.
    assert {"files.lock", "files.agents_md", "repo_map.tier"} <= ids


def test_cmd_health_json_matches_schema_version_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Проверить, что вывод health --json соответствует версии схемы 1."""
    _init_repo(tmp_path)

    exit_code = CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=True))

    data = json.loads(capsys.readouterr().out)
    assert data["schema_version"] == 1
    assert data["repo"] == str(tmp_path.resolve())
    assert data["online"] is False
    assert set(data["summary"]) == {"ok", "warn", "fail", "skipped"}
    assert data["fixes_applied"] == []
    assert exit_code == (1 if data["summary"]["fail"] else 0)


def test_cmd_health_exits_0_when_nothing_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Проверить, что CLI возвращает код 0, если нет упавших проверок."""
    _init_repo(tmp_path)

    def _all_ok(_context: HealthContext) -> CheckResult:
        """Вернуть результат проверки со статусом warn."""
        return CheckResult(
            id="test.probe", group="test", status="warn", message="not a failure"
        )

    monkeypatch.setattr(health_registry, "REGISTRY", [("test.probe", _all_ok)])

    exit_code = CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=True))

    data = json.loads(capsys.readouterr().out)
    assert data["summary"] == {"ok": 0, "warn": 1, "fail": 0, "skipped": 0}
    assert exit_code == 0


def test_health_reports_disabled_memory_without_creating_cache(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unconfigured project gets an explicit optional-memory section without writes."""
    _init_repo(tmp_path)
    CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=True))
    data = json.loads(capsys.readouterr().out)
    memory = {c["id"]: c for c in data["checks"] if c["group"] == "memory"}
    assert memory["memory.index"]["status"] == "skipped"
    assert "выключена" in memory["memory.index"]["message"]
    assert not (tmp_path / ".harness").exists()
    CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=False))
    assert "== Память проекта ==" in capsys.readouterr().out
    assert not (tmp_path / ".harness").exists()


def _enable_memory(repo: Path) -> None:
    """Select a known corpus through the public project policy."""
    (repo / ".harness").mkdir(exist_ok=True)
    (repo / ".harness/project.json").write_text(
        json.dumps(
            {
                "memory": {"enabled": True},
                "memory_policy": {
                    "source_types": ["glossary"],
                    "allow_paths": ["CONTEXT.md"],
                    "redact_rules": [],
                    "min_similarity": 0,
                    "top_k": 5,
                    "max_tokens": 1000,
                },
            }
        ),
        encoding="utf-8",
    )


def test_health_missing_memory_index_recommends_rebuild_without_writes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Inspection of an enabled but unbuilt cache only supplies a manual remedy."""
    _init_repo(tmp_path)
    _enable_memory(tmp_path)
    config = tmp_path / ".harness/project.json"
    before = config.read_bytes(), config.stat().st_mtime_ns
    CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=True))
    checks = {c["id"]: c for c in json.loads(capsys.readouterr().out)["checks"]}
    index = checks["memory.index"]
    assert index["status"] == "warn"
    assert "индекс отсутствует" in index["message"]
    assert "memory rebuild" in index["fix"]["command"]
    assert str(tmp_path) in index["fix"]["command"]
    assert (config.read_bytes(), config.stat().st_mtime_ns) == before
    assert sorted(p.name for p in config.parent.iterdir()) == ["project.json"]


def _build_memory(repo: Path) -> Path:
    """Build the fixture cache through the same public CLI as a project owner."""
    _enable_memory(repo)
    (repo / "CONTEXT.md").write_text("# Glossary\nA known source.\n", encoding="utf-8")
    assert (
        CLI["cmd_memory"](SimpleNamespace(repo=str(repo), memory_operation="rebuild"))
        == 0
    )
    return repo / ".harness/.sandboxes/cache/memory/index.sqlite3"


def _cache_snapshot(repo: Path) -> dict[str, tuple[bytes, int]]:
    """Observe cache bytes, timestamps and sidecar names as read-only evidence."""
    cache = repo / ".harness/.sandboxes/cache/memory"
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in cache.iterdir()}


def test_health_valid_memory_reports_size_and_source_count_read_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A built FTS5 cache has usable statistics and remains untouched by inspection."""
    _init_repo(tmp_path)
    path = _build_memory(tmp_path)
    capsys.readouterr()
    before = _cache_snapshot(tmp_path)
    CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=True))
    checks = {c["id"]: c for c in json.loads(capsys.readouterr().out)["checks"]}
    index = checks["memory.index"]
    assert index["status"] == "ok"
    assert "индекс валиден" in index["message"]
    assert f"{path.stat().st_size} байт" in index["message"]
    assert "источников: 1" in index["message"]
    assert index["fix"] is None
    assert _cache_snapshot(tmp_path) == before
    CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=False))
    text = capsys.readouterr().out
    assert "== Память проекта ==" in text
    assert f"{path.stat().st_size} байт; источников: 1" in text
    assert _cache_snapshot(tmp_path) == before


@pytest.mark.parametrize(
    "damage",
    [
        "corrupt",
        "missing-fts",
        "wrong-fts-table",
        "wrong-rowids",
        "changed-policy",
        "changed-schema",
    ],
)
def test_health_unusable_memory_warns_with_manual_rebuild_even_with_fix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], damage: str
) -> None:
    """Damaged or incompatible caches are diagnosed and never repaired by health --fix."""
    _init_repo(tmp_path)
    path = _build_memory(tmp_path)
    if damage == "corrupt":
        path.write_bytes(b"not a sqlite cache")
    elif damage == "changed-policy":
        config = tmp_path / ".harness/project.json"
        data = json.loads(config.read_text(encoding="utf-8"))
        data["memory_policy"]["top_k"] = 7
        config.write_text(json.dumps(data), encoding="utf-8")
    else:
        with sqlite3.connect(path) as connection:
            if damage == "missing-fts":
                connection.execute("DROP TABLE search_text")
            elif damage == "wrong-fts-table":
                connection.execute("DROP TABLE search_text")
                connection.execute("CREATE TABLE search_text(title TEXT, body TEXT)")
                connection.execute(
                    "INSERT INTO search_text VALUES ('Glossary', 'A known source.')"
                )
            elif damage == "wrong-rowids":
                connection.execute("UPDATE search_text SET rowid=rowid+100")
            else:
                connection.execute(
                    "UPDATE manifest SET value='unknown' WHERE key='schema_version'"
                )
    capsys.readouterr()
    before = _cache_snapshot(tmp_path)
    CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=True, fix=True))
    data = json.loads(capsys.readouterr().out)
    index = next(c for c in data["checks"] if c["id"] == "memory.index")
    assert index["status"] == "warn"
    assert "memory rebuild" in index["fix"]["command"]
    assert not any("memory" in fix for fix in data["fixes_applied"])
    assert _cache_snapshot(tmp_path) == before


def test_health_missing_model_does_not_invalidate_fts_memory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Slice one explicitly reports the absent optional model beside a valid FTS5 index."""
    _init_repo(tmp_path)
    _build_memory(tmp_path)
    capsys.readouterr()
    before = _cache_snapshot(tmp_path)
    CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=True))
    checks = {c["id"]: c for c in json.loads(capsys.readouterr().out)["checks"]}
    assert checks["memory.model"]["status"] == "skipped"
    assert "модель не скачана" in checks["memory.model"]["message"]
    assert "FTS5 работает без модели" in checks["memory.model"]["message"]
    assert checks["memory.index"]["status"] == "ok"
    assert _cache_snapshot(tmp_path) == before


def test_health_worktree_inspects_main_memory_and_recommends_main_rebuild(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Worktree configuration cannot replace the shared main-checkout memory policy."""
    main = tmp_path / "main checkout"
    _init_repo(main)
    path = _build_memory(main)
    subprocess.run(["git", "-C", str(main), "add", "CONTEXT.md"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(main),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "fixture",
        ],
        check=True,
    )
    linked = tmp_path / "linked"
    subprocess.run(
        ["git", "-C", str(main), "worktree", "add", "-qb", "linked", str(linked)],
        check=True,
    )
    (linked / ".harness").mkdir()
    (linked / ".harness/project.json").write_text(
        '{"memory":{"enabled":false}}', encoding="utf-8"
    )
    capsys.readouterr()
    before = _cache_snapshot(main)
    CLI["cmd_health"](SimpleNamespace(repo=str(linked), json=True))
    index = next(
        c
        for c in json.loads(capsys.readouterr().out)["checks"]
        if c["id"] == "memory.index"
    )
    assert index["status"] == "ok"
    assert "источников: 1" in index["message"]
    assert _cache_snapshot(main) == before
    path.unlink()
    CLI["cmd_health"](SimpleNamespace(repo=str(linked), json=True))
    index = next(
        c
        for c in json.loads(capsys.readouterr().out)["checks"]
        if c["id"] == "memory.index"
    )
    assert index["status"] == "warn"
    assert str(main) in index["fix"]["command"]
    assert str(linked) not in index["fix"]["command"]
    assert not (linked / ".harness/.sandboxes").exists()


def _memory_reading_the_ledger(repo: Path, selector_version: int) -> None:
    """A project whose memory policy selects orchestration records, with a ledger selector."""
    _init_repo(repo)
    _enable_memory(repo)
    config = repo / ".harness/project.json"
    value = json.loads(config.read_text(encoding="utf-8"))
    value["memory_policy"]["source_types"] = ["glossary", "qa_finding", "ledger"]
    config.write_text(json.dumps(value), encoding="utf-8")
    state = repo / ".harness/orchestration/state"
    state.mkdir(parents=True)
    selector = {
        "generation": "generation-0a1b2c3d",
        "selected_at": "2026-11-20T10:00:00Z",
        "version": selector_version,
    }
    (state / "ledger.json").write_text(json.dumps(selector), encoding="utf-8")
    (repo / "CONTEXT.md").write_text("# Glossary\nA known source.\n", encoding="utf-8")


def test_health_names_the_reason_when_the_memory_index_cannot_be_built(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unsupported ledger selector is the stated reason, not a bare missing index."""
    _memory_reading_the_ledger(tmp_path, selector_version=5)
    CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=True))
    checks = {c["id"]: c for c in json.loads(capsys.readouterr().out)["checks"]}
    index = checks["memory.index"]
    assert index["status"] == "warn"
    assert "индекс нельзя построить" in index["message"]
    assert "memory ledger selector is invalid or unsupported" in index["message"]


def test_health_names_the_sources_the_runtime_store_keeps_out_of_the_index(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With a version 4 selector the index is valid and the skipped sources are listed."""
    _memory_reading_the_ledger(tmp_path, selector_version=4)
    assert (
        CLI["cmd_memory"](
            SimpleNamespace(repo=str(tmp_path), memory_operation="rebuild")
        )
        == 0
    )
    captured = capsys.readouterr()
    assert json.loads(captured.out)["skipped_source_types"] == ["ledger", "qa_finding"]
    assert "ledger, qa_finding" in captured.err
    assert "runtime store" in captured.err
    CLI["cmd_health"](SimpleNamespace(repo=str(tmp_path), json=True))
    checks = {c["id"]: c for c in json.loads(capsys.readouterr().out)["checks"]}
    index = checks["memory.index"]
    assert index["status"] == "ok"
    assert "ledger, qa_finding" in index["message"]
    assert "runtime store" in index["message"]


def test_cmd_health_check_requires_fix_and_rejects_manual_or_unknown_checks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--check validates against --fix, --hook, --online, and FIXERS whitelist."""
    _init_repo(tmp_path)
    parser = CLI["parser"]()

    parsed = parser.parse_args(
        ["health", str(tmp_path), "--fix", "--check", "files.skill_registry", "--json"]
    )
    assert parsed.checks == ["files.skill_registry"]

    assert (
        CLI["cmd_health"](
            SimpleNamespace(
                repo=str(tmp_path),
                json=True,
                fix=False,
                online=False,
                checks=["files.skill_registry"],
            )
        )
        == 2
    )
    assert "--fix" in capsys.readouterr().err

    assert (
        CLI["cmd_health"](
            SimpleNamespace(
                repo=str(tmp_path),
                json=True,
                fix=True,
                online=False,
                checks=["hooks.policy"],
            )
        )
        == 2
    )
    assert "hooks.policy" in capsys.readouterr().err

    assert (
        CLI["cmd_health"](
            SimpleNamespace(
                repo=str(tmp_path),
                json=True,
                fix=True,
                online=False,
                checks=["tracker.labels"],
            )
        )
        == 2
    )
    assert "--online" in capsys.readouterr().err

    assert (
        CLI["cmd_health"](
            SimpleNamespace(
                repo=str(tmp_path),
                json=True,
                fix=True,
                online=False,
                hook="hooks.policy",
                checks=["files.skill_registry"],
            )
        )
        == 2
    )
    assert "--hook" in capsys.readouterr().err
