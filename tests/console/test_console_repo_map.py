"""Unit tests of console logic; no application startup or external processes."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from harness.console.kernel import repo_map as console_repo_map
from harness.console.kernel.export import export_text, render_markdown
from harness.console.kernel.repo_map import RepoMapView
from tests.console._console_repo_map_fixture import (
    HUB,
    map_payload,
)


def _view(commit: str = "f" * 40) -> RepoMapView:
    view = console_repo_map.parse_map(map_payload(commit), origin="кэш")
    assert not isinstance(view, str)
    return view


def test_parse_map_rejects_a_payload_outside_schema_v1() -> None:
    payload = map_payload("f" * 40)
    payload["extra_field_outside_v1"] = True
    files = payload["files"]
    assert isinstance(files, list)
    files[0]["owner"] = "not in schema"

    problem = console_repo_map.parse_map(payload, origin="построена")

    assert isinstance(problem, str)
    assert "схеме v1" in problem


def test_read_build_returns_the_map_the_cli_printed() -> None:
    commit = "f" * 40

    view = console_repo_map.read_build(0, json.dumps(map_payload(commit)), "")

    assert not isinstance(view, str)
    assert view.origin == "построена" and view.commit == commit


def test_read_build_reports_cli_failure_invalid_json_and_contract_drift() -> None:
    failed = console_repo_map.read_build(2, "", "error: bad commit\nremedy: pass HEAD")
    assert isinstance(failed, str)
    assert "кодом 2" in failed and "remedy: pass HEAD" in failed

    not_json = console_repo_map.read_build(0, "{", "")
    assert isinstance(not_json, str) and "не JSON" in not_json

    drift = console_repo_map.read_build(0, json.dumps({"schema_version": 2}), "")
    assert isinstance(drift, str) and "схеме v1" in drift


def test_summary_has_tier_reason_commit_counts_and_provenance() -> None:
    view = _view()
    summary = console_repo_map.summary_lines(view)
    assert "tier: full (parser: bundle)" in summary
    assert "причина деградации: parser bundle applied" in summary
    assert f"commit: {'f' * 40}" in summary
    assert "файлов: 4" in summary
    assert "рёбер: 4" in summary
    assert "токенов (оценка): 512" in summary

    provenance = console_repo_map.provenance_lines(view)
    assert "bundle_source: local-cache" in provenance
    assert f"grammar: python@0.23.6 abi=14 sha256={'12' * 32}" in provenance


def test_symbol_search_matches_signatures_case_insensitively() -> None:
    view = _view()
    assert [
        item.path for item in console_repo_map.search_files(view, "LOAD_config")
    ] == [HUB]
    assert [item.path for item in console_repo_map.search_files(view, "main")] == [
        "pkg/cli.py"
    ]
    assert console_repo_map.search_files(view, "absent") == []
    assert len(console_repo_map.search_files(view, "  ")) == 4


def test_relations_group_by_direction_kind_and_confidence() -> None:
    view = _view()
    groups = [
        (group.direction, group.kind, group.confidence, group.paths)
        for group in console_repo_map.relations(view, HUB)
    ]
    assert groups == [
        ("исходящие", "unique-name-ref", "medium", ("pkg/cli.py",)),
        ("входящие", "import", "high", ("pkg/cli.py",)),
        ("входящие", "unique-name-ref", "medium", ("pkg/cli.py",)),
        ("входящие", "ambiguous-name-ref", "low", ("pkg/broken.py",)),
    ]
    assert console_repo_map.relations_text(view, "README.md") == "README.md\nсвязей нет"


def test_hubs_rank_by_distinct_incoming_neighbours() -> None:
    view = _view()
    assert console_repo_map.hubs(view) == [(HUB, 2), ("pkg/cli.py", 1)]
    assert console_repo_map.hubs(view, limit=1) == [(HUB, 2)]


def test_diagnostics_and_file_labels() -> None:
    view = _view()
    assert console_repo_map.diagnostics_text(view) == "syntax_error: pkg/broken.py"
    assert console_repo_map.file_label(view.files[2]) == "broken.py [syntax_error]"
    minimal = console_repo_map.parse_map(
        map_payload("f" * 40, tier="minimal"), origin="кэш"
    )
    assert not isinstance(minimal, str)
    assert console_repo_map.file_label(minimal.files[0]) == "core.py"
    assert console_repo_map.diagnostics_text(minimal) == "диагностик нет"
    assert console_repo_map.hubs_text(minimal) == "рёбер нет — хабов нет"


def test_markdown_document_and_json_export(tmp_path: Path) -> None:
    view = _view()
    text = render_markdown(console_repo_map.map_document(view))
    assert text.startswith(f"# Repo Map {'f' * 12}\n")
    assert "- **Tier:** full (bundle)" in text
    assert "## Хабы (входящая степень)" in text
    assert "    def load_config(path)" in text
    assert "pkg/cli.py -> pkg/core.py (import, high)" in text

    path = export_text(
        tmp_path,
        console_repo_map.map_json(view),
        slug=console_repo_map.export_slug(view),
        suffix=".json",
        now=datetime(2026, 9, 27, 18, 5, 9, tzinfo=UTC),
    )
    assert path == (
        tmp_path
        / "docs"
        / "tasks"
        / "console-exports"
        / f"2026-09-27-180509-repo-map-{'f' * 12}.json"
    )
    assert json.loads(path.read_text("utf-8")) == map_payload("f" * 40)


def test_summary_fields_carry_the_mockup_labels_and_the_real_values() -> None:
    view = _view()
    fields = console_repo_map.summary_fields(view)
    assert [label for label, _ in fields] == [
        "Уровень",
        "Деградация",
        "Commit",
        "Файлов",
        "Рёбер",
        "Токенов (оценка)",
        "Источник",
    ]
    values = dict(fields)
    assert values["Уровень"] == "full · парсер bundle"
    assert values["Деградация"] == "parser bundle applied"
    assert values["Commit"] == "f" * 40
    assert (values["Файлов"], values["Рёбер"], values["Токенов (оценка)"]) == (
        "4",
        "4",
        "512",
    )
    assert values["Источник"] == "кэш"


def _shown(item: console_repo_map.MapFile) -> str | None:
    status = console_repo_map.file_status(item)
    return status.render("ru") if status else None


def test_file_status_is_a_symbol_and_the_parser_word_and_absent_without_a_parser() -> (
    None
):
    view = _view()
    ok, _, broken, _ = view.files
    assert _shown(ok) == "✔ разобран"
    assert _shown(broken) == "✖ ошибка синтаксиса"
    assert _shown(replace(ok, parser_status="too_large")) == "⚠ слишком большой"
    assert _shown(replace(ok, parser_status="odd")) == "⚠ odd"
    assert _shown(replace(ok, parser_status=None)) is None


def test_relation_counts_add_up_the_paths_of_each_direction() -> None:
    view = _view()
    assert console_repo_map.relation_counts(view, HUB) == (2, 1)
    assert console_repo_map.relation_counts(view, "README.md") == (0, 0)


def test_diagnostic_rows_pair_each_code_with_a_warning_status() -> None:
    view = _view()
    [(status, code, path)] = console_repo_map.diagnostic_rows(view)
    assert status.render("ru") == "⚠ syntax_error"
    assert (code, path) == ("syntax_error", "pkg/broken.py")


def _cache(
    repo: Path, key: str, commit: str, *, max_tokens: int = 4000, mtime: float
) -> None:
    import os

    from harness.repo_map.cache import write_cache

    payload = map_payload(commit)
    provenance = dict(payload["parser_provenance"])  # type: ignore[call-overload]
    provenance["max_tokens"] = max_tokens
    payload["parser_provenance"] = provenance
    directory = repo / "cache"
    write_cache(directory, key, json.dumps(payload))
    os.utime(directory / f"{key}.json", (mtime, mtime))


def test_cached_map_prefers_the_widest_token_budget_of_the_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        console_repo_map, "cache_directory", lambda repo: repo / "cache"
    )
    _cache(tmp_path, "small", "a" * 40, max_tokens=4000, mtime=200)
    _cache(tmp_path, "wide", "a" * 40, max_tokens=16000, mtime=100)
    view = console_repo_map.cached_map(tmp_path, "a" * 40)
    assert view is not None and view.provenance["max_tokens"] == 16000


def test_latest_cached_map_is_the_newest_commit_other_than_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        console_repo_map, "cache_directory", lambda repo: repo / "cache"
    )
    _cache(tmp_path, "old", "a" * 40, mtime=100)
    _cache(tmp_path, "new", "b" * 40, mtime=200)
    stale = console_repo_map.latest_cached_map(tmp_path, exclude="c" * 40)
    assert stale is not None and stale.commit == "b" * 40
    older = console_repo_map.latest_cached_map(tmp_path, exclude="b" * 40)
    assert older is not None and older.commit == "a" * 40


def _cache_invalid(
    repo: Path, key: str, commit: str, *, mtime: float, breach: str = "tier"
) -> None:
    """A sealed cache entry (correct key and sha256) whose map breaks schema v1: the widest budget
    and the newest mtime, so only validation keeps it out of the choice."""
    import os

    from harness.repo_map.cache import write_cache

    payload = map_payload(commit)
    provenance = dict(payload["parser_provenance"])  # type: ignore[call-overload]
    provenance["max_tokens"] = 99999
    payload["parser_provenance"] = provenance
    if breach == "tier":
        payload["parser"] = (
            "path-only"  # a full tier with the path-only parser breaks the contract
        )
    else:
        files = payload["files"]
        assert isinstance(files, list)
        files[0]["owner"] = "not in schema"
    directory = repo / "cache"
    write_cache(directory, key, json.dumps(payload))
    os.utime(directory / f"{key}.json", (mtime, mtime))


def test_cached_maps_skip_a_sealed_entry_outside_schema_v1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        console_repo_map, "cache_directory", lambda repo: repo / "cache"
    )
    _cache(tmp_path, "valid-a", "a" * 40, mtime=100)
    _cache(tmp_path, "valid-b", "b" * 40, mtime=200)
    _cache_invalid(tmp_path, "broken-a", "a" * 40, mtime=900)
    _cache_invalid(tmp_path, "broken-c", "c" * 40, mtime=900, breach="field")
    _cache_invalid(tmp_path, "broken-a2", "a" * 40, mtime=950, breach="field")

    current = console_repo_map.cached_map(tmp_path, "a" * 40)
    assert current is not None and current.provenance["max_tokens"] == 4000
    assert current.parser == "bundle"
    stale = console_repo_map.latest_cached_map(tmp_path, exclude="a" * 40)
    assert stale is not None and stale.commit == "b" * 40
    assert console_repo_map.cached_map(tmp_path, "c" * 40) is None


def test_head_maps_is_the_cached_map_or_else_the_latest_stale_map(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One pass over the cache gives what `cached_map` and, without a map for HEAD,
    `latest_cached_map` would give."""
    monkeypatch.setattr(
        console_repo_map, "cache_directory", lambda repo: repo / "cache"
    )
    _cache(tmp_path, "small", "a" * 40, max_tokens=4000, mtime=200)
    _cache(tmp_path, "wide", "a" * 40, max_tokens=16000, mtime=100)
    _cache(tmp_path, "newer", "b" * 40, mtime=300)
    _cache_invalid(tmp_path, "broken", "d" * 40, mtime=900)

    for head in ("a" * 40, "b" * 40, "c" * 40, "d" * 40):
        current, stale = console_repo_map.head_maps(tmp_path, head)
        expected = console_repo_map.cached_map(tmp_path, head)
        assert current == expected
        assert stale == (
            console_repo_map.latest_cached_map(tmp_path, exclude=head)
            if expected is None
            else None
        )
    current, stale = console_repo_map.head_maps(tmp_path, "a" * 40)
    assert current is not None and current.provenance["max_tokens"] == 16000
    assert stale is None
    current, stale = console_repo_map.head_maps(tmp_path, "c" * 40)
    assert current is None and stale is not None and stale.commit == "b" * 40
    assert console_repo_map.head_maps(tmp_path / "missing", "a" * 40) == (None, None)


@pytest.mark.real_process
def test_the_console_reads_only_the_general_cache_never_a_task_map(
    tmp_path: Path,
) -> None:
    """A map built with seeds lands in `results/`; the console's map for HEAD comes only from
    `general/`, where Repo Map writes maps built without seeds."""
    from harness.repo_map.cache import write_cache
    from harness.storage import storage_path

    head = "a" * 40
    task = map_payload(head)
    write_cache(
        storage_path(tmp_path, "cache", "repo_map", "results"), "task", json.dumps(task)
    )

    assert console_repo_map.cached_map(tmp_path, head) is None
    assert console_repo_map.head_maps(tmp_path, head) == (None, None)

    write_cache(
        storage_path(tmp_path, "cache", "repo_map", "general"),
        "general",
        json.dumps(task),
    )
    current = console_repo_map.cached_map(tmp_path, head)
    assert current is not None and current.built_at is not None
