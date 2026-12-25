"""Tests for opt-in standards capability delivery via package_snapshot."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from harness.package_snapshot import (
    PACKAGE,
    ROOT,
    capabilities,
    package_files,
)
from harness.standards import BASE_MAX_LINES, generate_index, validate_standards


def test_existing_capabilities_do_not_include_standards_without_opt_in() -> None:
    for cap in (
        "project-foundation",
        "mattpocock-suite",
        "engineering-suite",
        "backend-orchestration",
    ):
        files = package_files([cap])
        if cap == "backend-orchestration":
            # `context_builder` imports `harness.standards.config`, so Python helpers are
            # shipped, but no normative markdown corpus or schema without opt-in.
            assert not any(
                path.startswith(".harness/standards/") and path.endswith(".md")
                for path in files
            ), cap
        else:
            assert not any(
                path.startswith(".harness/standards/") for path in files
            ), cap
        assert ".harness/standards.schema.json" not in files, cap
        assert not any(path.startswith("docs/") for path in files), cap


def test_standards_core_and_csharp_deliver_selected_slice_only() -> None:
    files = package_files(["engineering-suite", "standards-core", "standards-csharp"])

    assert ".harness/standards.schema.json" in files
    assert (
        files[".harness/standards.schema.json"]
        == (PACKAGE / "project" / "standards.schema.json").read_bytes()
    )
    assert ".harness/standards/architecture/A01-bounded-contexts.md" in files
    assert ".harness/standards/common/C01-folder-structure-checklist.md" in files
    assert ".harness/standards/_templates/architect-doc.md" in files
    assert ".harness/standards/_templates/developer-doc.md" in files
    assert ".harness/standards/csharp/S18-redis-stackexchange.md" in files

    assert not any(path.startswith(".harness/standards/python/") for path in files)
    assert ".harness/standards/INDEX.md" not in files
    assert not any(
        path.startswith(".harness/standards/") and path.endswith(".py")
        for path in files
    )
    assert not any(path.startswith("docs/") for path in files)


def test_standards_language_capability_extends_core_and_deduplicates() -> None:
    catalog = capabilities()
    assert catalog["standards-python"]["extends"] == "standards-core"
    assert catalog["standards-csharp"]["extends"] == "standards-core"

    assert package_files(["standards-csharp"]) == package_files(
        ["standards-core", "standards-csharp"]
    )
    assert package_files(["standards-python"]) == package_files(
        ["standards-core", "standards-python"]
    )

    py_files = package_files(["standards-python"])
    assert ".harness/standards/python/P01-project-layout.md" in py_files
    assert ".harness/standards/python/references/P01.py.txt" in py_files
    assert not any(path.startswith(".harness/standards/csharp/") for path in py_files)


@pytest.mark.parametrize(
    "selected",
    [
        ["standards-core"],
        ["standards-python"],
        ["standards-csharp"],
        ["standards-python", "standards-csharp"],
    ],
)
def test_shipped_standards_and_reading_maps_validate_for_each_slice(
    tmp_path: Path, selected: list[str]
) -> None:
    files = package_files(selected)
    for rel, content in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    report = validate_standards(tmp_path)
    assert report.ok, report.errors
    assert report.warnings == ()

    root = tmp_path / ".harness/standards"
    documents = {p for p in root.rglob("*.md") if "_templates" not in p.parts}
    maps = {
        p.stem.split("-", 1)[0]: p for p in documents if p.parent.name == "navigation"
    }
    expected = {"N01", "N02", "N05"}
    if "standards-python" in selected:
        expected.add("N03")
    if "standards-csharp" in selected:
        expected.add("N04")
    assert set(maps) == expected
    expected_count = 217
    if "standards-python" in selected:
        expected_count += 45
    if "standards-csharp" in selected:
        expected_count += 59
    assert len(documents) == expected_count
    references: set[Path] = set()
    destinations: set[Path] = set()
    for path in documents:
        body = path.read_text(encoding="utf-8")
        assert len(body.splitlines()) <= BASE_MAX_LINES, path
        links = {
            (path.parent / target).resolve()
            for target in re.findall(r"\]\(([^)]+)\)", body)
            if not target.startswith("https://")
        }
        for link in links:
            assert link.is_relative_to(root) and link.is_file(), (path, link)
        references.update(link for link in links if link.suffix == ".txt")
        if path.parent.name == "navigation":
            destinations.update(links)
        else:
            assert links.intersection(maps.values()), path
    assert references == set(root.rglob("references/*.txt"))
    assert documents - set(maps.values()) <= destinations


@pytest.mark.parametrize(
    ("category", "prefix", "count"),
    [
        ("architecture", "A", 73),
        ("architecture/technologies", "T", 12),
        ("architecture/databases", "DB", 10),
        ("architecture/databases/sql/postgresql", "PG", 13),
        ("architecture/databases/sql/mysql", "MY", 7),
        ("architecture/databases/sql/sql-server", "MS", 6),
        ("architecture/databases/sql/sqlite", "SL", 4),
        ("architecture/databases/nosql/mongodb", "MG", 5),
        ("architecture/databases/vector/pgvector", "VX", 2),
        ("architecture/brokers/rabbitmq", "MQ", 4),
        ("architecture/brokers/kafka", "KF", 6),
        ("architecture/cache/redis", "RC", 6),
        ("architecture/devops/kubernetes", "KO", 5),
        ("architecture/observability/prometheus", "MT", 5),
        ("architecture/brokers", "BR", 3),
        ("architecture/cache", "CA", 3),
        ("architecture/system-design", "SD", 5),
        ("architecture/devops", "DO", 6),
        ("architecture/observability", "OB", 4),
        ("architecture/databases/nosql/cassandra", "CS", 2),
        ("architecture/databases/columnar/clickhouse", "CH", 1),
        ("architecture/databases/search/opensearch", "OS", 2),
        ("architecture/brokers/nats", "JS", 1),
        ("architecture/technologies/flink", "FL", 1),
        ("architecture/technologies/s3", "OBJ", 1),
        ("architecture/technologies/websocket", "WS", 1),
        ("architecture/technologies/keycloak", "KC", 1),
        ("architecture/technologies/envoy", "EV", 1),
        ("architecture/devops/helm", "HM", 1),
        ("architecture/devops/argocd", "AR", 1),
        ("architecture/observability/opentelemetry", "OT", 2),
        ("architecture/observability/loki", "LG", 1),
        ("architecture/technologies/grpc", "GR", 1),
        ("common", "C", 18),
        ("python", "P", 44),
        ("csharp", "S", 58),
    ],
)
def test_supplied_standards_are_complete_and_bounded(
    category: str, prefix: str, count: int
) -> None:
    folder = ROOT / "standards/first-party" / category
    pattern = "**/DB*.md" if category == "architecture/databases" else "*.md"
    paths = sorted(folder.glob(pattern), key=lambda path: path.name)
    assert [path.stem.split("-", 1)[0] for path in paths] == [
        f"{prefix}{number:02d}" for number in range(1, count + 1)
    ]
    for path in paths:
        lines = path.read_text(encoding="utf-8").splitlines()
        assert f"id: {path.stem.split('-', 1)[0]}" in lines
        assert len(lines) <= BASE_MAX_LINES, f"{path} has {len(lines)} lines"


def test_core_index_filters_engine_guides_by_builtin_technology(tmp_path: Path) -> None:
    for rel, content in package_files(["standards-core"]).items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    config = tmp_path / ".harness/standards.json"
    for technology, visible, hidden in (
        ("clickhouse", ("CH01", "T04"), ("MY01", "T03")),
        ("mysql", ("DB01", "MY01"), ("CH01", "T04")),
        ("pgvector", ("DB07", "VX01"), ("PG01", "MY01")),
        ("postgresql", ("PG01", "VX01"), ("T04", "SL01")),
    ):
        config.write_text(
            json.dumps({"technologies": [technology], "scale_profile": "highload"}),
            encoding="utf-8",
        )
        content_text = generate_index(tmp_path).content
        assert all(f"| {doc_id}:" in content_text for doc_id in visible), technology
        assert all(f"| {doc_id}:" not in content_text for doc_id in hidden), technology
