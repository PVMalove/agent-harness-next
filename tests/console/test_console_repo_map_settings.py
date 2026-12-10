"""Unit tests of console logic; no application startup or external processes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.configuration_store import ConfigurationStore
from harness.console.kernel.repo_map_settings import (
    DEFAULT_MEMORY_POLICY,
    apply_tier,
    enable_memory,
    tier_setting,
)
from harness.repo_map.bundle_fetch import ParserStatus
from tests.console._configuration_fixture import (
    _orchestration_project,
    installed_project,
)


def test_the_tier_cannot_be_changed_without_orchestration(tmp_path: Path) -> None:
    installed_project(tmp_path)
    setting = tier_setting(tmp_path)
    assert (setting.tier, setting.editable) == ("full", False)
    assert "backend-orchestration" in setting.reason


def test_the_tier_is_written_to_the_policy_and_the_previous_files_are_kept(
    tmp_path: Path,
) -> None:
    _orchestration_project(tmp_path)
    assert tier_setting(tmp_path).tier == "full"
    backup = apply_tier(tmp_path, "minimal")
    written = json.loads((tmp_path / ".harness/orchestration.json").read_bytes())
    assert written["repo_map_policy"]["tier"] == "minimal"
    assert tier_setting(tmp_path).tier == "minimal"
    assert backup in {version.id for version in ConfigurationStore(tmp_path).versions()}
    apply_tier(tmp_path, "full")
    assert tier_setting(tmp_path).tier == "full"
    with pytest.raises(ValueError):
        apply_tier(tmp_path, "huge")


def test_an_existing_memory_policy_is_kept(tmp_path: Path) -> None:
    installed_project(tmp_path)
    path = tmp_path / ".harness/project.json"
    document = json.loads(path.read_bytes())
    own = {**DEFAULT_MEMORY_POLICY, "top_k": 9}
    document["memory_policy"] = own
    path.write_text(json.dumps(document))
    enable_memory(tmp_path)
    assert json.loads(path.read_bytes())["memory_policy"] == own


def _status(*, ready: bool, languages: tuple[str, ...] = ()) -> ParserStatus:
    return ParserStatus(
        Path("/registry"),
        "cp314-linux_x86_64" if ready else None,
        "local-cache" if ready else None,
        tuple(languages),
        None if ready else "offline parser bundle unavailable",
    )


def _checks(**given: object) -> list[tuple[str, str]]:
    from harness.console.kernel.repo_map_settings import (
        MemoryStatus,
        TierSetting,
        repo_map_checks,
    )

    base: dict[str, object] = {
        "head": "a" * 40,
        "tier": TierSetting("full", True),
        "parsers": _status(ready=False),
        "files": {"python": 3, "go": 2},
        "memory": MemoryStatus(False, False, (), None),
        "view": None,
    }
    result = repo_map_checks(**{**base, **given})  # type: ignore[arg-type]
    return [(check.level, check.text) for check in result]


def test_the_checks_name_what_blocks_the_full_map_and_how_to_fix_it() -> None:
    lines = _checks()
    assert lines[0] == ("ok", "HEAD aaaaaaaaaaaa")
    text = "\n".join(f"{level}: {line}" for level, line in lines)
    assert "fail: Bundle парсеров не готов: offline parser bundle unavailable" in text
    assert "«Установить выбранные»" in text
    assert "skipped: Карта для HEAD не построена" in text
    assert "skipped: Память проекта выключена" in text


def test_the_checks_compare_project_languages_with_installed_parsers() -> None:
    lines = _checks(parsers=_status(ready=True, languages=("python",)))
    text = "\n".join(f"{level}: {line}" for level, line in lines)
    assert "ok: Python: парсер установлен, файлов: 3" in text
    assert "warn: Go: парсер не установлен" in text
    assert "ok: Bundle парсеров готов: cp314-linux_x86_64" in text


def test_minimal_mode_and_a_missing_head_are_reported() -> None:
    from harness.console.kernel.repo_map_settings import TierSetting

    lines = _checks(head=None, tier=TierSetting("minimal", True))
    text = "\n".join(f"{level}: {line}" for level, line in lines)
    assert "fail: HEAD не найден" in text
    assert "skipped: Режим minimal: парсер не нужен" in text
    assert "Bundle" not in text


def test_enabling_memory_without_any_documents_says_so(tmp_path: Path) -> None:
    from harness.console.kernel.repo_map_settings import plan_memory_enable

    installed_project(tmp_path)
    path = tmp_path / ".harness/project.json"
    document = json.loads(path.read_bytes())
    document["memory"] = {"enabled": True}
    document["memory_policy"] = {**DEFAULT_MEMORY_POLICY, "allow_paths": []}
    path.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="нет документов для памяти"):
        plan_memory_enable(tmp_path)


def test_memory_status_lists_the_indexed_documents_and_counts_them_by_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from harness.console.kernel import repo_map_settings
    from harness.console.kernel.repo_map_settings import (
        MEMORY_DOCUMENTS_LIMIT,
        MemoryDocument,
        memory_status,
    )
    from harness.memory.index import initialize
    from harness.memory.policy import parse_policy

    policy = parse_policy(
        {"memory": {"enabled": True}, "memory_policy": DEFAULT_MEMORY_POLICY}
    )
    index = tmp_path / "index.sqlite3"
    monkeypatch.setattr(
        repo_map_settings, "memory_context", lambda repo: (repo, index, policy)
    )
    connection = sqlite3.connect(index)
    initialize(connection)
    rows = [
        ("glossary", "Глоссарий", "active", "CONTEXT.md", "b" * 64),
        ("adr", "ADR 0008 · Repo Map", "accepted", "docs/adr/0008.md", "a" * 64),
    ] + [
        ("adr", f"ADR {n}", "accepted", f"docs/adr/{n:04d}.md", "c" * 64)
        for n in range(100, 100 + MEMORY_DOCUMENTS_LIMIT)
    ]
    connection.executemany(
        "INSERT INTO documents (source_type, title, status, date, superseded_by, path, source_hash) VALUES (?, ?, ?, '', '', ?, ?)",
        rows,
    )
    connection.commit()
    connection.close()

    status = memory_status(tmp_path)

    assert status.indexed == MEMORY_DOCUMENTS_LIMIT + 2
    # Every document is counted; the list keeps the first ones by source type and path.
    assert status.by_source == (("adr", MEMORY_DOCUMENTS_LIMIT + 1), ("glossary", 1))
    assert len(status.documents) == MEMORY_DOCUMENTS_LIMIT
    assert status.documents[0] == MemoryDocument(
        "adr", "ADR 0008 · Repo Map", "accepted", "docs/adr/0008.md", "a" * 64
    )
    assert all(item.source_type == "adr" for item in status.documents)
