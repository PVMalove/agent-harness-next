"""Tests for read-only `standards.*` health checks and `--fix` index rebuild."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from harness.health import registry
from harness.package_snapshot import package_files
from harness.standards import generate_index, lock_local_standards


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
    assert b"CS01-redis-caching" in first_bytes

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
    base_file = tmp_path / ".harness/standards/csharp/CS01-redis-caching.md"
    base_sha = hashlib.sha256(base_file.read_bytes()).hexdigest()
    local_file = tmp_path / ".harness/standards/local/CS01-redis-caching.md"
    local_file.parent.mkdir(parents=True, exist_ok=True)
    local_file.write_text(
        "---\n"
        "id: CS01-redis-caching\n"
        "title: C# Redis Caching\n"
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
        "  id: CS01-redis-caching\n"
        "  mode: extend\n"
        f"  base_sha256: {base_sha}\n"
        "---\n"
        "## Additional Rules\n\n"
        "- Cache keys must include service version.\n",
        encoding="utf-8",
    )
    generate_index(tmp_path)

    # Without standards-local.lock, standards.catalog must fail.
    no_lock = _check_map(registry.run(tmp_path))["standards.catalog"]
    assert no_lock.status == "fail"  # type: ignore[attr-defined]
    assert no_lock.fix is not None and "standards lock-local" in (no_lock.fix.command or "")  # type: ignore[attr-defined]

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
    assert "CS01-redis-caching" in drifted.message  # type: ignore[attr-defined]
    assert drifted.fix is not None and drifted.fix.command is not None  # type: ignore[attr-defined]
    assert "standards verify-local" in drifted.fix.command  # type: ignore[attr-defined]
    assert "CS01-redis-caching" in drifted.fix.command  # type: ignore[attr-defined]
