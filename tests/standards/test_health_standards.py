"""Tests for read-only `standards.*` health checks and `--fix` index rebuild."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from harness.health import registry
from harness.package_snapshot import package_files
from harness.standards import (
    generate_index,
    install_rag_model,
    lock_local_standards,
    rebuild_rag_cache,
    resolve_rag_paths,
)
from harness.standards import rag
from harness.standards.rag import ModelArtifact, RagModelStatus


def _install_standards_fixture(
    repo: Path, *, with_config: bool = True, capabilities: list[str] | None = None
) -> None:
    caps = capabilities or ["engineering-suite", "standards-core", "standards-csharp"]
    files = package_files(caps)
    lock_files: dict[str, str] = {}
    for rel, data in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        lock_files[rel] = hashlib.sha256(data).hexdigest()

    lock_path = repo / ".harness/harness.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(
        json.dumps(
            {
                "schema": 1,
                "package_version": "2.0.0",
                "capabilities": caps,
                "files": lock_files,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    if with_config:
        (repo / ".harness/standards.json").write_text(
            json.dumps(
                {
                    "$schema": "./standards.schema.json",
                    "languages": ["csharp"],
                    "technologies": ["postgresql", "redis"],
                    "scale_profile": "core",
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


def _check_map(report: object) -> dict[str, object]:
    checks = getattr(report, "checks")
    return {item.id: item for item in checks}


def test_standards_checks_are_skipped_when_not_opted_in(tmp_path: Path) -> None:
    _install_standards_fixture(
        tmp_path, with_config=False, capabilities=["engineering-suite"]
    )

    report = registry.run(tmp_path)
    by_id = _check_map(report)

    assert by_id["standards.config"].status == "skipped"  # type: ignore[attr-defined]
    assert by_id["standards.catalog"].status == "skipped"  # type: ignore[attr-defined]
    assert by_id["standards.index"].status == "skipped"  # type: ignore[attr-defined]
    assert by_id["standards.rag"].status == "skipped"  # type: ignore[attr-defined]
    assert by_id["standards.rag_model"].status == "skipped"  # type: ignore[attr-defined]
    assert not (tmp_path / ".harness/standards").exists()
    assert not (tmp_path / ".harness/standards.json").exists()


def test_health_warns_without_writing_when_standards_json_is_absent(
    tmp_path: Path,
) -> None:
    _install_standards_fixture(tmp_path, with_config=False)
    generate_index(tmp_path)

    report = registry.run(tmp_path)
    by_id = _check_map(report)

    assert by_id["standards.config"].status == "warn"  # type: ignore[attr-defined]
    assert by_id["standards.catalog"].status == "ok"  # type: ignore[attr-defined]
    assert by_id["standards.index"].status == "ok"  # type: ignore[attr-defined]
    assert not (tmp_path / ".harness/standards.json").exists()


def test_health_reports_stale_index_read_only_and_fix_rebuilds_deterministically(
    tmp_path: Path,
) -> None:
    _install_standards_fixture(tmp_path, with_config=True)
    index_path = tmp_path / ".harness/standards/INDEX.md"
    index_path.write_text("# stale index\n", encoding="utf-8")

    read_only = registry.run(tmp_path)
    ro_by_id = _check_map(read_only)
    assert ro_by_id["standards.config"].status == "ok"  # type: ignore[attr-defined]
    assert ro_by_id["standards.catalog"].status == "ok"  # type: ignore[attr-defined]
    assert ro_by_id["standards.index"].status == "fail"  # type: ignore[attr-defined]
    fix_obj = ro_by_id["standards.index"].fix  # type: ignore[attr-defined]
    assert fix_obj is not None and fix_obj.command is not None
    assert "standards index" in fix_obj.command
    # Read-only health must not modify INDEX.md.
    assert index_path.read_text(encoding="utf-8") == "# stale index\n"

    fixed = registry.run(tmp_path, fix=True)
    fixed_by_id = _check_map(fixed)
    assert fixed_by_id["standards.index"].status == "ok"  # type: ignore[attr-defined]
    assert "пересобран .harness/standards/INDEX.md" in fixed.fixes_applied
    first_bytes = index_path.read_bytes()
    assert b"S18-redis-stackexchange.md" in first_bytes

    # Second run with --fix is deterministic and idempotent.
    second = registry.run(tmp_path, fix=True)
    assert "пересобран .harness/standards/INDEX.md" not in second.fixes_applied
    assert index_path.read_bytes() == first_bytes


def test_health_fix_does_not_write_index_when_catalog_or_config_is_invalid(
    tmp_path: Path,
) -> None:
    _install_standards_fixture(tmp_path, with_config=True)
    (tmp_path / ".harness/standards.json").write_text(
        json.dumps({"languages": ["go"]}), encoding="utf-8"
    )
    index_path = tmp_path / ".harness/standards/INDEX.md"
    index_path.write_text("# untouched\n", encoding="utf-8")

    report = registry.run(tmp_path, fix=True)
    by_id = _check_map(report)

    assert by_id["standards.config"].status == "fail"  # type: ignore[attr-defined]
    assert by_id["standards.catalog"].status == "fail"  # type: ignore[attr-defined]
    assert by_id["standards.index"].status == "fail"  # type: ignore[attr-defined]
    assert "пересобран .harness/standards/INDEX.md" not in report.fixes_applied
    assert index_path.read_text(encoding="utf-8") == "# untouched\n"


def test_health_detects_missing_local_lock_and_stale_extension_read_only(
    tmp_path: Path,
) -> None:
    _install_standards_fixture(tmp_path, with_config=True)
    base_file = tmp_path / ".harness/standards/csharp/S18-redis-stackexchange.md"
    base_sha = hashlib.sha256(base_file.read_bytes()).hexdigest()
    local_file = tmp_path / ".harness/standards/local/S18.md"
    local_file.parent.mkdir(parents=True, exist_ok=True)
    local_file.write_text(
        "---\n"
        "id: S18\n"
        "title: C# Redis Streams\n"
        "audience:\n"
        "  - developer\n"
        "languages:\n"
        "  - csharp\n"
        "technologies:\n"
        "  - redis\n"
        "tier: core\n"
        "maturity: theory-only\n"
        "evidence: []\n"
        "overrides:\n"
        "  id: S18\n"
        "  mode: extend\n"
        f"  base_sha256: {base_sha}\n"
        "---\n"
        "## Additional Rules\n\n"
        "- Stream keys must include service version.\n",
        encoding="utf-8",
    )
    generate_index(tmp_path)

    # Without standards-local.lock, standards.catalog must fail.
    no_lock = _check_map(registry.run(tmp_path))["standards.catalog"]
    assert no_lock.status == "fail"  # type: ignore[attr-defined]
    fix = no_lock.fix  # type: ignore[attr-defined]
    assert fix is not None and "standards lock-local" in (fix.command or "")

    # Lock local overlay -> catalog is ok.
    lock_local_standards(tmp_path)
    generate_index(tmp_path)
    locked = _check_map(registry.run(tmp_path))["standards.catalog"]
    assert locked.status == "ok"  # type: ignore[attr-defined]

    lock_path = tmp_path / ".harness/overlays/standards-local.lock"
    original = lock_path.read_text(encoding="utf-8")
    payload = json.loads(original)
    entries = payload["standards"]
    entries.insert(0, {**entries[0], "sha256": "0" * 64})
    lock_path.write_text(json.dumps(payload), encoding="utf-8")
    duplicate = _check_map(registry.run(tmp_path))["standards.catalog"]
    assert duplicate.status == "fail"  # type: ignore[attr-defined]
    assert "invalid_local_lock" in duplicate.message  # type: ignore[attr-defined]
    lock_path.write_text(original, encoding="utf-8")

    # Mutate base file -> standards.catalog warns with stale_extension and verify-local command.
    base_file.write_text(
        base_file.read_text(encoding="utf-8") + "\n<!-- base drift -->\n",
        encoding="utf-8",
    )
    drifted = _check_map(registry.run(tmp_path))["standards.catalog"]
    assert drifted.status == "warn"  # type: ignore[attr-defined]
    assert "stale_extension" in drifted.message  # type: ignore[attr-defined]
    assert "S18" in drifted.message  # type: ignore[attr-defined]
    assert drifted.fix is not None and drifted.fix.command is not None  # type: ignore[attr-defined]
    assert "standards verify-local" in drifted.fix.command  # type: ignore[attr-defined]
    assert "S18" in drifted.fix.command  # type: ignore[attr-defined]


def test_health_standards_rag_and_model_checks_are_non_blocking_read_only(
    tmp_path: Path,
) -> None:
    _install_standards_fixture(tmp_path, with_config=True)
    generate_index(tmp_path)

    # Defaults: rag.enabled=False, rag.vector=False -> skipped, never fail.
    initial = _check_map(registry.run(tmp_path, fix=True))
    assert initial["standards.rag"].status == "skipped"  # type: ignore[attr-defined]
    assert initial["standards.rag_model"].status == "skipped"  # type: ignore[attr-defined]
    assert "fts5_fallback" in initial["standards.rag_model"].message  # type: ignore[attr-defined]
    assert not (tmp_path / ".harness/.sandboxes/cache/standards").exists()

    # Enable rag + vector without building cache or installing model -> warn, never fail.
    cfg_path = tmp_path / ".harness/standards.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["rag"] = {"enabled": True, "vector": True}
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    missing = _check_map(registry.run(tmp_path, fix=True))
    assert missing["standards.rag"].status == "warn"  # type: ignore[attr-defined]
    assert missing["standards.rag_model"].status == "warn"  # type: ignore[attr-defined]
    assert missing["standards.rag"].fix is not None  # type: ignore[attr-defined]
    assert "--rebuild-cache" in (missing["standards.rag"].fix.command or "")  # type: ignore[attr-defined]
    assert missing["standards.rag_model"].fix is not None  # type: ignore[attr-defined]
    assert "rag-install" in (missing["standards.rag_model"].fix.command or "")  # type: ignore[attr-defined]
    # Read-only health with --fix must not create cache or download model.
    assert not (tmp_path / ".harness/.sandboxes/cache/standards").exists()

    # Rebuild cache -> standards.rag becomes ok.
    rebuild_rag_cache(tmp_path)
    built = _check_map(registry.run(tmp_path))
    assert built["standards.rag"].status == "ok"  # type: ignore[attr-defined]
    assert "FTS5" in built["standards.rag"].message  # type: ignore[attr-defined]

    # Corrupt cache -> warn (never fail), fix still points to --rebuild-cache.
    paths = resolve_rag_paths(tmp_path)
    paths.index_path.write_bytes(b"corrupt")
    corrupt = _check_map(registry.run(tmp_path))
    assert corrupt["standards.rag"].status == "warn"  # type: ignore[attr-defined]
    assert "повреждён" in corrupt["standards.rag"].message  # type: ignore[attr-defined]

    # Rebuild cache and mutate catalog -> stale warn.
    rebuild_rag_cache(tmp_path)
    s18_file = tmp_path / ".harness/standards/csharp/S18-redis-stackexchange.md"
    s18_file.write_text(
        s18_file.read_text(encoding="utf-8") + "\n<!-- drift -->\n", encoding="utf-8"
    )
    stale = _check_map(registry.run(tmp_path))
    assert stale["standards.rag"].status == "warn"  # type: ignore[attr-defined]
    assert "устарел" in stale["standards.rag"].message  # type: ignore[attr-defined]

    # Corrupted installed model file -> warn (not fail).
    payload = b"ok-bytes"
    fake_lock = tmp_path / "lock.json"
    fake_lock.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "default_model": "intfloat/multilingual-e5-small",
                "models": [
                    {
                        "id": "intfloat/multilingual-e5-small",
                        "revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
                        "license": "MIT",
                        "dimension": 384,
                        "pooling": "mean",
                        "max_tokens": 512,
                        "query_prefix": "query: ",
                        "document_prefix": "passage: ",
                        "provider": "CPUExecutionProvider",
                        "artifacts": [
                            {
                                "path": "onnx/model.onnx",
                                "url": "https://example.invalid/model.onnx",
                                "sha256": hashlib.sha256(payload).hexdigest(),
                                "size": len(payload),
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    def _writer(_artifact: ModelArtifact, dest: Path) -> None:
        dest.write_bytes(payload)

    install_rag_model(tmp_path, lock_path=fake_lock, fetcher=_writer)
    # Real default lock expects full 5 artifacts -> health reports corrupt/warn without failing.
    bad_model = _check_map(registry.run(tmp_path))
    assert bad_model["standards.rag_model"].status == "warn"  # type: ignore[attr-defined]
    assert "не прошла проверку целостности" in bad_model["standards.rag_model"].message  # type: ignore[attr-defined]


def test_health_rag_runtime_missing_names_the_package_install_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_standards_fixture(tmp_path, with_config=True)
    generate_index(tmp_path)
    runtime_missing = RagModelStatus(
        state="runtime_missing",
        model_id="intfloat/multilingual-e5-small",
        revision="0" * 40,
        model_dir=tmp_path,
        diagnostic="optional runtime packages are missing: onnxruntime",
    )
    monkeypatch.setattr(
        rag, "check_rag_model", lambda *_args, **_kwargs: runtime_missing
    )

    check = _check_map(registry.run(tmp_path))["standards.rag_model"]

    assert check.status == "warn"  # type: ignore[attr-defined]
    assert check.fix is not None  # type: ignore[attr-defined]
    command = check.fix.command or ""  # type: ignore[attr-defined]
    assert "standards rag-runtime-install" in command
    assert "standards rag-install" not in command
