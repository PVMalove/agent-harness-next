"""Tests for isolated normative hybrid RAG over the standards library (ADR 0052)."""

from __future__ import annotations

import ast
import hashlib
import json
import sqlite3
import struct
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from harness.context_builder.context_builder import build_standards
from harness.standards import StandardsError, lock_local_standards
from harness.standards.rag import (
    load_rag_lock,
    rebuild_rag_cache,
    resolve_rag_paths,
    search_standards,
)


class _FakeEmbedder:
    """Deterministic in-memory embedder returning 4-dim vectors keyed on text markers."""

    def __init__(
        self, *, model_id: str = "fake/test-embedder", dimension: int = 4
    ) -> None:
        self._model_id = model_id
        self._dimension = dimension

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def dimension(self) -> int:
        return self._dimension

    def _encode(self, text: str) -> tuple[float, ...]:
        lowered = text.lower()
        if "antipattern-only" in lowered or "антипаттерн" in lowered:
            return (0.0, 0.0, 0.0, 1.0)
        if "local-override-vec" in lowered:
            return (0.0, 0.0, 1.0, 0.0)
        if "python-secret" in lowered or "asyncio" in lowered or "pycross" in lowered:
            return (1.0, 0.0, 0.0, 0.0)
        if (
            "stackexchange" in lowered
            or "кэшир" in lowered
            or "redis" in lowered
            or "cache-stampede" in lowered
        ):
            return (0.0, 1.0, 0.0, 0.0)
        return (0.25, 0.25, 0.25, 0.25)

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        return [self._encode(item) for item in texts]

    def embed_query(self, query: str) -> tuple[float, ...]:
        return self._encode(query)


def _write_standard(
    repo: Path,
    rel_path: str,
    *,
    std_id: str,
    title: str,
    languages: list[str],
    technologies: list[str] | None = None,
    audience: list[str] | None = None,
    tier: str = "core",
    body: str = "",
    overrides: dict[str, str] | None = None,
) -> Path:
    path = repo / ".harness/standards" / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    aud = audience or ["developer"]
    techs = technologies or []
    lines = [
        "---",
        f"id: {std_id}",
        f"title: {title}",
        "audience:",
        *[f"  - {item}" for item in aud],
        "languages:",
        *[f"  - {item}" for item in languages],
        "technologies: []" if not techs else "technologies:",
        *([f"  - {item}" for item in techs] if techs else []),
        f"tier: {tier}",
        "maturity: theory-only",
        "evidence: []",
    ]
    if overrides is not None:
        lines.extend(
            [
                "overrides:",
                f"  id: {overrides['id']}",
                f"  mode: {overrides['mode']}",
                f"  base_sha256: {overrides['base_sha256']}",
            ]
        )
    lines.append("---")
    content = "\n".join(lines) + "\n" + body.lstrip("\n")
    if not content.endswith("\n"):
        content += "\n"
    path.write_text(content, encoding="utf-8")
    return path


def _write_config(
    repo: Path,
    *,
    languages: list[str],
    technologies: list[str] | None = None,
    scale_profile: str = "production",
    vector: bool = True,
    max_tokens: int = 4000,
) -> None:
    cfg_path = repo / ".harness/standards.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(
        json.dumps(
            {
                "$schema": "./standards.schema.json",
                "languages": languages,
                "technologies": technologies or [],
                "scale_profile": scale_profile,
                "rag": {
                    "enabled": True,
                    "vector": vector,
                    "top_k": 5,
                    "min_similarity": 0.0,
                    "max_tokens": max_tokens,
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _seed_sample_repo(
    repo: Path, *, languages: list[str] | None = None
) -> dict[str, Path]:
    _write_config(
        repo,
        languages=languages or ["csharp"],
        technologies=["redis", "postgresql"],
        scale_profile="production",
    )
    py_doc = _write_standard(
        repo,
        "python/P01-asyncio.md",
        std_id="P01",
        title="Python Asyncio Guidelines",
        languages=["python"],
        body=(
            "## Scope\n"
            "Rules for python-secret asyncio event loop safety and pycross matching.\n\n"
            "## Normative Rules\n"
            "- Never block the asyncio loop with sync IO. python-secret redis cache-stampede.\n\n"
            "## Anti-Patterns\n"
            "- Calling time.sleep inside async def.\n"
        ),
    )
    cs_doc = _write_standard(
        repo,
        "csharp/S18-redis.md",
        std_id="S18",
        title="C# Redis Caching",
        languages=["csharp"],
        technologies=["redis"],
        audience=["developer", "architect"],
        body=(
            "## Scope\n"
            "Distributed caching patterns with StackExchange.Redis.\n\n"
            "## Normative Rules\n"
            "- Use explicit TTL and cache-stampede protection.\n\n"
            "## Anti-Patterns\n"
            "- Unbounded keys without expiration (antipattern-only).\n"
        ),
    )
    arch_doc = _write_standard(
        repo,
        "architecture/A01-boundaries.md",
        std_id="A01",
        title="Service Boundaries",
        languages=["any"],
        audience=["architect"],
        tier="core",
        body=(
            "## Scope\n"
            "Define explicit ownership boundaries between services.\n\n"
            "## Normative Rules\n"
            "- Do not share relational tables across services.\n"
        ),
    )
    highload_doc = _write_standard(
        repo,
        "architecture/A99-highload.md",
        std_id="A99",
        title="Highload Sharding",
        languages=["any"],
        audience=["architect"],
        tier="highload",
        body=(
            "## Scope\n"
            "Highload redis sharding strategy.\n\n"
            "## Normative Rules\n"
            "- Partition hot keys across shards.\n"
        ),
    )
    return {
        "P01": py_doc,
        "S18": cs_doc,
        "A01": arch_doc,
        "A99": highload_doc,
    }


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def _init_git_repo(repo: Path) -> None:
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")


def test_rag_lock_pins_verified_e5_onnx_without_sqlite_vec() -> None:
    lock = load_rag_lock()
    assert lock.schema_version == 1
    assert lock.default_model == "intfloat/multilingual-e5-small"
    spec = lock.get_model()
    assert spec.revision == "614241f622f53c4eeff9890bdc4f31cfecc418b3"
    assert spec.dimension == 384
    assert spec.max_tokens == 512
    assert spec.query_prefix == "query: "
    assert spec.document_prefix == "passage: "
    assert spec.provider == "CPUExecutionProvider"
    paths = [item.path for item in spec.artifacts]
    assert paths == [
        "onnx/model.onnx",
        "onnx/tokenizer.json",
        "onnx/config.json",
        "onnx/tokenizer_config.json",
        "onnx/special_tokens_map.json",
    ]
    for artifact in spec.artifacts:
        assert artifact.url.startswith("https://")
        assert "sqlite" not in artifact.path.lower()
        assert len(artifact.sha256) == 64
        assert artifact.size > 0


def test_prefilter_excludes_python_hits_under_csharp_profile_even_with_cosine_one(
    tmp_path: Path,
) -> None:
    _seed_sample_repo(tmp_path, languages=["csharp"])
    embedder = _FakeEmbedder()

    rebuild = rebuild_rag_cache(tmp_path, embedder=embedder)
    assert rebuild.doc_count == 4
    assert rebuild.vector_ready is True
    # P01 and S18 have Anti-Patterns chunks; A01 and A99 have core only -> 6 chunks total.
    assert rebuild.chunk_count == 6

    result = search_standards(
        tmp_path,
        "python-secret asyncio pycross redis cache-stampede",
        languages=["csharp"],
        embedder=embedder,
    )
    assert result.status == "ok"
    assert result.engine == "hybrid"
    ids = [hit.standard_id for hit in result.hits]
    assert "P01" not in ids
    assert not any(hit.rel_path.startswith("python/") for hit in result.hits)
    assert "A99" not in ids  # highload excluded under production scale_profile
    assert "S18" in ids

    # Audience filter excludes S18? No, S18 has architect; developer excludes A01.
    dev_only = search_standards(
        tmp_path,
        "boundaries services redis",
        languages=["csharp"],
        audience=["developer"],
        embedder=embedder,
    )
    assert dev_only.status == "ok"
    assert "A01" not in [hit.standard_id for hit in dev_only.hits]
    assert "S18" in [hit.standard_id for hit in dev_only.hits]

    # Technology filter: empty technologies excludes S18 (requires redis).
    no_tech = search_standards(
        tmp_path,
        "boundaries redis",
        languages=["csharp"],
        technologies=[],
        embedder=embedder,
    )
    assert no_tech.status == "ok"
    assert "S18" not in [hit.standard_id for hit in no_tech.hits]
    assert "A01" in [hit.standard_id for hit in no_tech.hits]


def test_overrides_replace_and_extend_semantics_in_index_and_search(
    tmp_path: Path,
) -> None:
    docs = _seed_sample_repo(tmp_path, languages=["csharp"])
    base_s18_sha = hashlib.sha256(docs["S18"].read_bytes()).hexdigest()
    base_a01_sha = hashlib.sha256(docs["A01"].read_bytes()).hexdigest()

    # Local replacement omits "StackExchange" and uses an orthogonal vector marker.
    _write_standard(
        tmp_path,
        "local/S18-replace.md",
        std_id="S18",
        title="Local Valkey Replacement",
        languages=["csharp"],
        technologies=["redis"],
        audience=["developer"],
        overrides={"id": "S18", "mode": "replace", "base_sha256": base_s18_sha},
        body=(
            "## Scope\n"
            "Strictly local replacement local-override-vec for caching.\n\n"
            "## Normative Rules\n"
            "- Only use Valkey cluster with mandatory TLS.\n"
        ),
    )
    _write_standard(
        tmp_path,
        "local/A01-extend.md",
        std_id="A01",
        title="Service Boundaries",
        languages=["any"],
        audience=["architect"],
        overrides={"id": "A01", "mode": "extend", "base_sha256": base_a01_sha},
        body=(
            "## Additional Rules\n"
            "- Every cross-domain event must include correlation_token_xyz.\n\n"
            "## Project Anti-Patterns\n"
            "- Direct synchronous billing lookup inside order handler.\n"
        ),
    )
    lock_local_standards(tmp_path)

    embedder = _FakeEmbedder()
    rebuild = rebuild_rag_cache(tmp_path, embedder=embedder)
    assert rebuild.vector_ready is True

    # Verify physically in SQLite that the replaced base S18 text does NOT exist.
    paths = resolve_rag_paths(tmp_path)
    conn = sqlite3.connect(paths.index_path)
    try:
        rows = conn.execute(
            "SELECT source_kind, title, rel_path FROM standards_docs WHERE standard_id = 'S18'"
        ).fetchall()
        assert rows == [
            ("local-replace", "Local Valkey Replacement", "local/S18-replace.md")
        ]
        base_hits = conn.execute(
            "SELECT count(*) FROM standards_fts WHERE standards_fts MATCH '\"StackExchange\"'"
        ).fetchone()
        assert base_hits == (0,)
    finally:
        conn.close()

    # Replaced base keyword returns 0 hits for S18 (both hybrid with threshold and FTS5).
    replaced_search = search_standards(
        tmp_path,
        "StackExchange",
        languages=["csharp"],
        min_similarity=0.5,
        embedder=embedder,
    )
    assert replaced_search.status == "ok"
    assert "S18" not in [hit.standard_id for hit in replaced_search.hits]
    replaced_fts = search_standards(
        tmp_path, "StackExchange", languages=["csharp"], use_vector=False
    )
    assert replaced_fts.status == "ok"
    assert replaced_fts.engine == "fts5_fallback"
    assert "S18" not in [hit.standard_id for hit in replaced_fts.hits]

    # Local replacement matches by both lexical and vector query.
    local_search = search_standards(
        tmp_path, "local-override-vec valkey", languages=["csharp"], embedder=embedder
    )
    assert local_search.status == "ok"
    assert local_search.hits[0].standard_id == "S18"
    assert local_search.hits[0].source_kind == "local-replace"

    # Extended rule from Additional Rules and Project Anti-Patterns is indexed and searchable.
    ext_search = search_standards(
        tmp_path, "correlation_token_xyz", languages=["csharp"], embedder=embedder
    )
    assert ext_search.status == "ok"
    assert ext_search.hits[0].standard_id == "A01"
    assert ext_search.hits[0].source_kind == "local-extend"

    ext_ap = search_standards(
        tmp_path,
        "billing lookup order handler",
        languages=["csharp"],
        embedder=embedder,
    )
    assert ext_ap.status == "ok"
    assert "A01" in [hit.standard_id for hit in ext_ap.hits]


def test_exact_float32_blob_cosine_without_sqlite_vec_and_min_similarity(
    tmp_path: Path,
) -> None:
    _seed_sample_repo(tmp_path, languages=["csharp"])
    embedder = _FakeEmbedder()
    rebuild_rag_cache(tmp_path, embedder=embedder)

    paths = resolve_rag_paths(tmp_path)
    # Must be strictly isolated from memory cache.
    assert "cache/standards" in paths.index_path.as_posix()
    assert "cache/memory" not in paths.index_path.as_posix()
    assert not (tmp_path / ".harness/.sandboxes/cache/memory").exists()

    # Check AST and code contain no sqlite_vec, load_extension, or harness.memory imports.
    rag_source = Path("harness/standards/rag.py").read_text(encoding="utf-8")
    tree = ast.parse(rag_source)
    imported_modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_modules.append(node.module)
    for mod in imported_modules:
        assert "sqlite_vec" not in mod
        assert not mod.startswith("harness.memory")
        assert mod not in {"onnxruntime", "tokenizers", "numpy"}
    assert "load_extension" not in rag_source

    # Verify embeddings are stored as IEEE-754 float32 BLOB of length dim * 4.
    conn = sqlite3.connect(paths.index_path)
    try:
        blobs = conn.execute(
            "SELECT chunk_kind, embedding FROM standards_chunks WHERE embedding IS NOT NULL"
        ).fetchall()
        assert len(blobs) == 6
        for _kind, blob in blobs:
            assert isinstance(blob, bytes)
            assert len(blob) == embedder.dimension * 4
            vals = struct.unpack(f"<{embedder.dimension}f", blob)
            norm_sq = sum(v * v for v in vals)
            assert abs(norm_sq - 1.0) < 1e-5
    finally:
        conn.close()

    # Cross-lingual query ("кэширование" matches S18 only via cosine=1.0, not lexical FTS5).
    result = search_standards(
        tmp_path,
        "кэширование",
        languages=["csharp"],
        min_similarity=0.9,
        embedder=embedder,
    )
    assert result.status == "ok"
    assert result.engine == "hybrid"
    assert [hit.standard_id for hit in result.hits] == ["S18"]
    assert result.hits[0].cosine_similarity is not None
    assert result.hits[0].cosine_similarity > 0.99
    assert result.hits[0].lexical_rank is None
    assert result.hits[0].vector_rank == 1

    # Anti-pattern chunk matches even if core chunk does not carry the marker.
    ap_result = search_standards(
        tmp_path,
        "антипаттерн",
        languages=["csharp"],
        min_similarity=0.9,
        embedder=embedder,
    )
    assert ap_result.status == "ok"
    assert [hit.standard_id for hit in ap_result.hits] == ["S18"]


def test_linked_worktree_search_is_read_only_and_rebuild_is_rejected(
    tmp_path: Path,
) -> None:
    main_repo = tmp_path / "main"
    main_repo.mkdir()
    _seed_sample_repo(main_repo, languages=["csharp"])
    _init_git_repo(main_repo)

    embedder = _FakeEmbedder()
    rebuild_rag_cache(main_repo, embedder=embedder)

    paths = resolve_rag_paths(main_repo)
    before_files = sorted(
        (
            p.relative_to(paths.cache_dir).as_posix(),
            p.stat().st_mtime_ns,
            p.stat().st_size,
        )
        for p in paths.cache_dir.rglob("*")
        if p.is_file()
    )

    wt_path = tmp_path / "linked-wt"
    _git(main_repo, "worktree", "add", "-b", "feature/test-wt", str(wt_path))

    # Search from linked worktree reads shared main cache without writing any file.
    wt_result = search_standards(
        wt_path, "redis", languages=["csharp"], embedder=embedder
    )
    assert wt_result.status == "ok"
    assert wt_result.engine == "hybrid"
    assert "S18" in [hit.standard_id for hit in wt_result.hits]

    after_files = sorted(
        (
            p.relative_to(paths.cache_dir).as_posix(),
            p.stat().st_mtime_ns,
            p.stat().st_size,
        )
        for p in paths.cache_dir.rglob("*")
        if p.is_file()
    )
    assert after_files == before_files
    assert not (wt_path / ".harness/.sandboxes/cache/standards").exists()

    # Rebuild from linked worktree must be rejected with StandardsError naming main checkout.
    with pytest.raises(StandardsError) as exc_info:
        rebuild_rag_cache(wt_path, embedder=embedder)
    assert str(main_repo.resolve()) in exc_info.value.message


def test_index_corrupt_returns_structured_status_and_isolates_context_package(
    tmp_path: Path,
) -> None:
    _seed_sample_repo(tmp_path, languages=["csharp"])
    embedder = _FakeEmbedder()
    rebuild_rag_cache(tmp_path, embedder=embedder)
    paths = resolve_rag_paths(tmp_path)

    # Case 1: garbage bytes in index.sqlite3.
    paths.index_path.write_bytes(b"not a valid sqlite database file")
    corrupt = search_standards(tmp_path, "redis", embedder=embedder)
    assert corrupt.status == "index_corrupt"
    assert corrupt.hits == ()
    assert corrupt.diagnostic is not None
    assert "standards index" in corrupt.diagnostic
    assert "--rebuild-cache" in corrupt.diagnostic

    # ContextPackage build_standards must remain completely unaffected.
    slot = build_standards(tmp_path)
    assert "S18" in slot["documents"]
    assert "A01" in slot["documents"]

    # Case 2: valid SQLite, corrupted BLOB length in standards_chunks.
    rebuild_rag_cache(tmp_path, embedder=embedder)
    conn = sqlite3.connect(paths.index_path)
    try:
        conn.execute(
            "UPDATE standards_chunks SET embedding = ? WHERE id = (SELECT min(id) FROM standards_chunks)",
            (b"\x00\x01\x02",),
        )
        conn.commit()
    finally:
        conn.close()

    bad_blob = search_standards(tmp_path, "redis", embedder=embedder)
    assert bad_blob.status == "index_corrupt"
    assert bad_blob.hits == ()

    # Still isolated from ContextPackage.
    slot_after = build_standards(tmp_path)
    assert "S18" in slot_after["documents"]
