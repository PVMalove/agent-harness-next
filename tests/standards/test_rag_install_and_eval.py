"""Tests for deterministic fts5_fallback, atomic rag-install rollback, CLI, and eval gate (ADR 0052)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from harness.standards import StandardsError
from harness.standards.eval import evaluate_standards_rag, load_golden_dataset
from harness.standards.rag import (
    ModelArtifact,
    check_rag_model,
    install_rag_model,
    rebuild_rag_cache,
    resolve_rag_paths,
    search_standards,
)

_HARNESS_CLI = Path("harness/bin/harness.py").resolve()


def _run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(_HARNESS_CLI), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def _write_config(
    repo: Path,
    *,
    languages: list[str] | None = None,
    technologies: list[str] | None = None,
    scale_profile: str = "production",
    vector: bool = False,
) -> None:
    cfg = repo / ".harness/standards.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(
        json.dumps(
            {
                "$schema": "./standards.schema.json",
                "languages": languages or ["any"],
                "technologies": technologies or [],
                "scale_profile": scale_profile,
                "rag": {
                    "enabled": True,
                    "vector": vector,
                    "top_k": 5,
                    "min_similarity": 0.0,
                    "max_tokens": 4000,
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _write_standard(
    repo: Path,
    rel_path: str,
    *,
    std_id: str,
    title: str,
    languages: list[str] | None = None,
    technologies: list[str] | None = None,
    body: str,
) -> None:
    path = repo / ".harness/standards" / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    langs = languages or ["any"]
    techs = technologies or []
    lines = [
        "---",
        f"id: {std_id}",
        f"title: {title}",
        "audience:",
        "  - developer",
        "languages:",
        *[f"  - {item}" for item in langs],
        "technologies: []" if not techs else "technologies:",
        *([f"  - {item}" for item in techs] if techs else []),
        "tier: core",
        "maturity: theory-only",
        "evidence: []",
        "---",
        body.strip(),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _seed_eval_repo(repo: Path) -> None:
    _write_config(repo, languages=["any"], technologies=["postgresql", "redis"])
    _write_standard(
        repo,
        "architecture/A09-uow.md",
        std_id="A09",
        title="Unit of Work",
        body=(
            "## Scope\n"
            "Transactional boundary for write operations.\n\n"
            "## Normative Rules\n"
            "- Commit all aggregate mutations inside one transaction.\n\n"
            "## Anti-Patterns\n"
            "- Calling commit per repository method.\n"
        ),
    )
    _write_standard(
        repo,
        "architecture/A10-outbox.md",
        std_id="A10",
        title="Transactional Outbox",
        body=(
            "## Scope\n"
            "Reliable event publishing using outbox and inbox idempotency.\n\n"
            "## Normative Rules\n"
            "- Write domain changes and outbox events atomically.\n\n"
            "## Anti-Patterns\n"
            "- Publishing directly to broker before database commit.\n"
        ),
    )
    _write_standard(
        repo,
        "csharp/S18-redis.md",
        std_id="S18",
        title="C# Redis Streams",
        languages=["csharp"],
        technologies=["redis"],
        body=(
            "## Scope\n"
            "Caching and streams with StackExchange.Redis.\n\n"
            "## Normative Rules\n"
            "- Configure key TTL and consumer group acks.\n\n"
            "## Anti-Patterns\n"
            "- Unbounded cache entries without expiration.\n"
        ),
    )
    _write_standard(
        repo,
        "python/P17-postgres.md",
        std_id="P17",
        title="Python PostgreSQL with asyncpg",
        languages=["python"],
        technologies=["postgresql"],
        body=(
            "## Scope\n"
            "Async PostgreSQL access with connection pooling.\n\n"
            "## Normative Rules\n"
            "- Use parameterized queries and pool limits.\n\n"
            "## Anti-Patterns\n"
            "- String interpolation inside SQL queries.\n"
        ),
    )


def _write_fake_lock(tmp_path: Path, payloads: dict[str, bytes]) -> Path:
    artifacts = []
    for rel_path, content in payloads.items():
        artifacts.append(
            {
                "path": rel_path,
                "url": f"https://example.invalid/model/{rel_path}",
                "sha256": hashlib.sha256(content).hexdigest(),
                "size": len(content),
            }
        )
    lock_path = tmp_path / "rag_lock.json"
    lock_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "default_model": "fake/e5-tiny",
                "models": [
                    {
                        "id": "fake/e5-tiny",
                        "revision": "rev1",
                        "license": "MIT",
                        "dimension": 4,
                        "pooling": "mean",
                        "max_tokens": 128,
                        "query_prefix": "query: ",
                        "document_prefix": "passage: ",
                        "provider": "CPUExecutionProvider",
                        "artifacts": artifacts,
                    }
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return lock_path


class _ConstantEmbedder:
    @property
    def model_id(self) -> str:
        return "fake/e5-tiny"

    @property
    def dimension(self) -> int:
        return 4

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        return [(1.0, 0.0, 0.0, 0.0) for _ in texts]

    def embed_query(self, query: str) -> tuple[float, ...]:
        return (1.0, 0.0, 0.0, 0.0)


def test_deterministic_fts5_fallback_via_api_and_cli(tmp_path: Path) -> None:
    _seed_eval_repo(tmp_path)

    # Rebuild cache via CLI without any ONNX model installed.
    rebuild_proc = _run_cli("standards", "index", str(tmp_path), "--rebuild-cache")
    assert rebuild_proc.returncode == 0, rebuild_proc.stderr
    assert "fts5" in rebuild_proc.stdout.lower()

    # Search via API returns deterministic fts5_fallback.
    api_res = search_standards(tmp_path, "outbox idempotency")
    assert api_res.status == "ok"
    assert api_res.engine == "fts5_fallback"
    assert api_res.hits[0].standard_id == "A10"

    # Search via CLI returns exit 0 and valid JSON payload.
    search_proc = _run_cli(
        "standards", "search", str(tmp_path), "outbox idempotency", "--json"
    )
    assert search_proc.returncode == 0, search_proc.stderr
    payload = json.loads(search_proc.stdout)
    assert payload["status"] == "ok"
    assert payload["engine"] == "fts5_fallback"
    assert payload["hits"][0]["id"] == "A10"

    # Empty/punctuation-only query returns exit 2.
    empty_proc = _run_cli("standards", "search", str(tmp_path), "!!!", "--json")
    assert empty_proc.returncode == 2
    assert json.loads(empty_proc.stdout)["status"] == "empty_query"

    # Corrupt index returns exit 2 via CLI.
    paths = resolve_rag_paths(tmp_path)
    paths.index_path.write_bytes(b"corrupt")
    corrupt_proc = _run_cli("standards", "search", str(tmp_path), "outbox", "--json")
    assert corrupt_proc.returncode == 2
    assert json.loads(corrupt_proc.stdout)["status"] == "index_corrupt"


def test_rag_install_atomic_rollback_on_sha256_mismatch_and_interrupted_download(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    good_payloads = {
        "onnx/model.onnx": b"MODEL_V1_BYTES",
        "onnx/tokenizer.json": b'{"tok": 1}',
    }
    lock_v1 = _write_fake_lock(tmp_path, good_payloads)

    # Initial failed install: SHA-256 mismatch leaves no target dir and no staging remnants.
    def _bad_sha_fetcher(artifact: ModelArtifact, dest: Path) -> None:
        if artifact.path == "onnx/model.onnx":
            dest.write_bytes(b"TAMPERED_BYTES")
        else:
            dest.write_bytes(good_payloads[artifact.path])

    with pytest.raises(StandardsError, match="SHA-256 mismatch"):
        install_rag_model(repo, lock_path=lock_v1, fetcher=_bad_sha_fetcher)

    paths = resolve_rag_paths(repo)
    assert not paths.models_dir.exists() or not any(
        paths.models_dir.rglob("manifest.json")
    )
    assert not any(p.name.startswith(".staging-") for p in paths.models_dir.rglob("*"))

    def _good_fetcher(artifact: ModelArtifact, dest: Path) -> None:
        dest.write_bytes(good_payloads[artifact.path])

    # Initial successful install via CLI/API.
    install_res = install_rag_model(repo, lock_path=lock_v1, fetcher=_good_fetcher)
    assert install_res.artifacts_verified == 2
    assert (install_res.model_dir / "onnx/model.onnx").read_bytes() == b"MODEL_V1_BYTES"
    status = check_rag_model(repo, lock_path=lock_v1)
    assert status.state in {"ok", "runtime_missing"}

    # Interrupted download during re-install preserves the existing valid installation.
    def _interrupting_fetcher(artifact: ModelArtifact, dest: Path) -> None:
        if artifact.path == "onnx/tokenizer.json":
            raise OSError("connection reset by peer")
        dest.write_bytes(good_payloads[artifact.path])

    with pytest.raises(StandardsError, match="connection reset"):
        install_rag_model(repo, lock_path=lock_v1, fetcher=_interrupting_fetcher)

    assert (install_res.model_dir / "onnx/model.onnx").read_bytes() == b"MODEL_V1_BYTES"
    assert (install_res.model_dir / "onnx/tokenizer.json").read_bytes() == b'{"tok": 1}'
    assert not any(p.name.startswith(".staging-") for p in paths.models_dir.rglob("*"))
    assert not any(p.name.startswith(".backup-") for p in paths.models_dir.rglob("*"))

    # Tampering an existing installed file is detected as corrupt by check_rag_model.
    (install_res.model_dir / "onnx/model.onnx").write_bytes(b"CORRUPTED_DATA")
    tampered_status = check_rag_model(repo, lock_path=lock_v1)
    assert tampered_status.state == "corrupt"


def test_eval_gate_exit_codes_0_1_2_and_require_vector(tmp_path: Path) -> None:
    _seed_eval_repo(tmp_path)
    rebuild_rag_cache(tmp_path)

    dataset_pass = tmp_path / "golden_pass.json"
    dataset_pass.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "queries": [
                    {
                        "id": "q1",
                        "query": "outbox broker atomic commit",
                        "category": "normative_en",
                        "expected_ids": ["A10"],
                        "forbidden_ids": ["P17"],
                    },
                    {
                        "id": "q2",
                        "query": "string interpolation sql queries",
                        "category": "anti_pattern",
                        "expected_ids": ["P17"],
                    },
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # Gate PASS (exit 0) on FTS5 fallback when --require-vector is not set.
    report = evaluate_standards_rag(
        tmp_path, dataset_path=dataset_pass, min_recall_at_5=0.75, max_noise_ratio=0.90
    )
    assert report.gate_passed is True
    assert report.exit_code == 0
    assert report.mean_recall[5] == 1.0

    cli_pass = _run_cli(
        "standards",
        "eval",
        str(tmp_path),
        "--dataset",
        str(dataset_pass),
        "--min-recall",
        "0.75",
        "--max-noise",
        "0.90",
        "--json",
    )
    assert cli_pass.returncode == 0, cli_pass.stderr
    assert json.loads(cli_pass.stdout)["gate_passed"] is True

    # Gate FAIL (exit 1) when noise threshold is exceeded.
    cli_fail_noise = _run_cli(
        "standards",
        "eval",
        str(tmp_path),
        "--dataset",
        str(dataset_pass),
        "--min-recall",
        "0.75",
        "--max-noise",
        "0.0",
        "--json",
    )
    assert cli_fail_noise.returncode == 1
    assert json.loads(cli_fail_noise.stdout)["gate_passed"] is False

    # Gate FAIL (exit 1) when --require-vector is set on fallback.
    cli_fail_vec = _run_cli(
        "standards",
        "eval",
        str(tmp_path),
        "--dataset",
        str(dataset_pass),
        "--min-recall",
        "0.75",
        "--max-noise",
        "0.90",
        "--require-vector",
        "--json",
    )
    assert cli_fail_vec.returncode == 1
    assert json.loads(cli_fail_vec.stdout)["engines_used"].get("fts5_fallback") == 2

    # Gate FAIL (exit 1) on forbidden_id hit.
    dataset_forbidden = tmp_path / "golden_forbidden.json"
    dataset_forbidden.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "queries": [
                    {
                        "id": "qf",
                        "query": "outbox broker",
                        "category": "normative_en",
                        "expected_ids": ["A10"],
                        "forbidden_ids": ["A09"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    # Use a query matching both A10 and A09 so forbidden_ids triggers.
    dataset_forbidden.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "queries": [
                    {
                        "id": "qf",
                        "query": "commit atomic transaction outbox",
                        "category": "normative_en",
                        "expected_ids": ["A10"],
                        "forbidden_ids": ["A09"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rep_forbidden = evaluate_standards_rag(
        tmp_path,
        dataset_path=dataset_forbidden,
        min_recall_at_5=0.5,
        max_noise_ratio=1.0,
    )
    assert rep_forbidden.forbidden_violations >= 1
    assert rep_forbidden.gate_passed is False
    assert rep_forbidden.exit_code == 1

    # Exit 2 on invalid thresholds.
    cli_bad_threshold = _run_cli(
        "standards",
        "eval",
        str(tmp_path),
        "--dataset",
        str(dataset_pass),
        "--min-recall",
        "1.5",
    )
    assert cli_bad_threshold.returncode == 2

    # Exit 2 on invalid dataset JSON.
    bad_dataset = tmp_path / "bad.json"
    bad_dataset.write_text('{"schema_version": 99, "queries": []}', encoding="utf-8")
    cli_bad_ds = _run_cli(
        "standards", "eval", str(tmp_path), "--dataset", str(bad_dataset)
    )
    assert cli_bad_ds.returncode == 2
    with pytest.raises(StandardsError):
        load_golden_dataset(bad_dataset)

    # Exit 2 when index is missing or corrupt.
    paths = resolve_rag_paths(tmp_path)
    paths.index_path.write_bytes(b"broken")
    cli_corrupt = _run_cli(
        "standards", "eval", str(tmp_path), "--dataset", str(dataset_pass)
    )
    assert cli_corrupt.returncode == 2


def test_golden_standards_dataset_matches_delivered_corpus_and_all_sections_chunk() -> (
    None
):
    import sqlite3
    import tempfile

    from harness.standards.model import parse_document_file

    golden_path = Path("tests/standards/golden_standards.json")
    queries = load_golden_dataset(golden_path)
    assert 25 <= len(queries) <= 35

    categories = {q.category for q in queries}
    assert {"ru_to_en", "anti_pattern", "normative_en"}.issubset(categories)

    corpus_root = Path("standards/first-party")
    docs_by_id: dict[str, str] = {}
    for md_path in sorted(corpus_root.rglob("*.md")):
        if "_templates" in md_path.parts:
            continue
        doc, issues = parse_document_file(md_path, standards_root=corpus_root)
        assert doc is not None and not issues, (md_path, issues)
        docs_by_id[doc.id] = doc.category

    covered_sections: set[str] = set()
    for q in queries:
        for expected_id in q.expected_ids:
            assert expected_id in docs_by_id, (q.query_id, expected_id)
            covered_sections.add(docs_by_id[expected_id])
        for forbidden_id in q.forbidden_ids:
            assert forbidden_id in docs_by_id, (q.query_id, forbidden_id)
    assert covered_sections == {"architecture", "common", "python", "csharp"}

    # Rebuild full delivered corpus into a temp dir and confirm every document yields 2 chunks
    # (core + antipatterns_examples) including Anti-Pattern (singular) in common/python/csharp.
    with tempfile.TemporaryDirectory() as raw_tmp:
        temp_repo = Path(raw_tmp)
        rebuild = rebuild_rag_cache(temp_repo, standards_root=corpus_root)
        assert rebuild.doc_count == len(docs_by_id)
        assert rebuild.chunk_count == len(docs_by_id) * 2
        paths = resolve_rag_paths(temp_repo)
        conn = sqlite3.connect(paths.index_path)
        try:
            ap_rows = conn.execute(
                "SELECT count(*) FROM standards_chunks WHERE chunk_kind = 'antipatterns_examples'"
            ).fetchone()
            assert ap_rows == (len(docs_by_id),)
        finally:
            conn.close()
