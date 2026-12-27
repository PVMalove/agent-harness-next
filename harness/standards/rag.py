"""Isolated normative hybrid local RAG for the standards library (ADR 0052).

Provides:
- SQLite FTS5 + exact little-endian float32 BLOB cosine fusion without `sqlite-vec`.
- Mandatory metadata pre-filter (`tier`, `languages`, `technologies`, `audience`) before ranking.
- Semantic 1-2 chunk splitting (`core`, `antipatterns_examples`) over resolved overlays.
- Strictly read-only search in linked Git worktrees (`?mode=ro` + `PRAGMA query_only=ON`).
- Explicit SHA-256 verified atomic ONNX model installer with rollback on failure.
- Deterministic `fts5_fallback` when no verified ONNX model or optional runtime is available.

This module intentionally does NOT import `harness.memory.*` and has NO top-level imports of
optional ML packages (`onnxruntime`, `tokenizers`, `numpy`).
"""

from __future__ import annotations

import array
import hashlib
import importlib
import importlib.util
import json
import math
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, cast
from urllib.parse import urlsplit

from harness.storage import storage_path, storage_root
from harness.token_estimator import estimate_tokens

from .config import (
    StandardsConfig,
    StandardsError,
    active_technologies,
)
from .model import (
    LOCAL_PRIORITY_MARKER,
    TIER_ORDER,
    ResolvedStandard,
    parse_frontmatter,
    parse_h2_sections,
)
from .validate import load_and_validate_catalog

RAG_SCHEMA_VERSION = "1"
RAG_LOCK_SCHEMA_VERSION = 1
RAG_LOCK_FILENAME = "rag_lock.json"
RAG_DEFAULT_LOCK_PATH = Path(__file__).resolve().parent / RAG_LOCK_FILENAME
RAG_INDEX_FILENAME = "index.sqlite3"
RAG_WRITER_LOCK_FILENAME = "writer.sqlite3"
RAG_MODELS_DIRNAME = "models"
RAG_MANIFEST_FILENAME = "manifest.json"
RAG_RRF_K = 60
RAG_EXCERPT_MAX_CHARS = 400
RAG_LOCK_TIMEOUT_SECONDS = 30.0
RAG_DOWNLOAD_CHUNK_BYTES = 1024 * 1024
RAG_DOWNLOAD_TIMEOUT_SECONDS = 120.0
RAG_MAX_QUERY_TOKENS = 64

_CORE_HEADINGS = frozenset(
    {
        "Scope",
        "Normative Rules",
        "Implementation Rules",
        "Boundary Constraints",
        "Trade-offs",
        "Additional Rules",
        "Exceptions",
    }
)
_ANTIPATTERN_EXAMPLE_HEADINGS = frozenset(
    {
        "Anti-Pattern",
        "Anti-Patterns",
        "Project Anti-Patterns",
        "Verification",
        "Verification Signals",
        "Example",
        "Examples",
        "Good Example",
        "Project Examples",
    }
)
_ANTIPATTERN_FTS_HEADINGS = frozenset(
    {"Anti-Pattern", "Anti-Patterns", "Project Anti-Patterns"}
)
_WORD_RE = re.compile(r"\w+", flags=re.UNICODE)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_SLUG_BAD_RE = re.compile(r"[^A-Za-z0-9._-]+")
# Optional packages of the vector path; without them search runs in `fts5_fallback`.
RAG_RUNTIME_MODULES = ("onnxruntime", "tokenizers", "numpy")
# Dependency group of pyproject.toml with the pinned `RAG_RUNTIME_MODULES` packages (#1598).
RAG_RUNTIME_GROUP = "standards-rag"
_REQUIRED_TABLES = frozenset(
    {
        "manifest",
        "standards_docs",
        "doc_audiences",
        "doc_languages",
        "doc_technologies",
        "standards_chunks",
        "standards_fts",
    }
)
_FTS5_TABLE_RE = re.compile(
    r"CREATE\s+VIRTUAL\s+TABLE\s+.+?\s+USING\s+fts5\s*\(",
    flags=re.IGNORECASE | re.DOTALL,
)

RagSearchStatus = Literal[
    "ok", "index_missing", "index_corrupt", "empty_query", "invalid_config"
]
RagEngine = Literal["hybrid", "fts5_fallback", "none"]
RagModelState = Literal["ok", "missing", "corrupt", "runtime_missing"]
ArtifactFetcher = Callable[["ModelArtifact", Path], None]


@dataclass(frozen=True)
class ModelArtifact:
    """One pinned downloadable file of an embedding model."""

    path: str
    url: str
    sha256: str
    size: int


@dataclass(frozen=True)
class ModelSpec:
    """Pinned ONNX embedding model specification from `rag_lock.json`."""

    id: str
    revision: str
    license: str
    dimension: int
    pooling: str
    max_tokens: int
    query_prefix: str
    document_prefix: str
    provider: str
    artifacts: tuple[ModelArtifact, ...]


@dataclass(frozen=True)
class ModelLock:
    """Parsed contents of `harness/standards/rag_lock.json`."""

    schema_version: int
    default_model: str
    models: tuple[ModelSpec, ...]

    def get_model(self, model_id: str | None = None) -> ModelSpec:
        """Return the requested model specification or the default pinned model."""
        target = model_id or self.default_model
        for spec in self.models:
            if spec.id == target:
                return spec
        raise StandardsError(
            f"Unknown standards RAG model {target!r} in lock file",
            remedy=f"choose one of: {', '.join(spec.id for spec in self.models)}",
        )


@dataclass(frozen=True)
class RagCachePaths:
    """Canonical cache paths isolated under `.harness/.sandboxes/cache/standards/`."""

    canonical_repo: Path
    is_linked_worktree: bool
    cache_dir: Path
    index_path: Path
    writer_lock_path: Path
    models_dir: Path


class StandardsEmbedder(Protocol):
    """Protocol for pluggable or lazy ONNX text embedders."""

    @property
    def model_id(self) -> str:
        """Return the stable model identifier written into the index manifest."""

    @property
    def dimension(self) -> int:
        """Return the fixed embedding vector dimensionality."""

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        """Embed a batch of document chunks."""

    def embed_query(self, query: str) -> tuple[float, ...]:
        """Embed a single search query."""


@dataclass(frozen=True)
class RagSearchHit:
    """One ranked standard document returned by `search_standards`."""

    standard_id: str
    title: str
    rel_path: str
    source_kind: str
    tier: str
    maturity: str
    effective_sha256: str
    stale: bool
    audience: tuple[str, ...]
    languages: tuple[str, ...]
    technologies: tuple[str, ...]
    excerpt: str
    score: float
    lexical_rank: int | None
    vector_rank: int | None
    cosine_similarity: float | None
    estimated_tokens: int

    def to_dict(self) -> dict[str, object]:
        """Serialize this hit to a JSON-compatible dictionary."""
        return {
            "id": self.standard_id,
            "title": self.title,
            "rel_path": self.rel_path,
            "source_kind": self.source_kind,
            "tier": self.tier,
            "maturity": self.maturity,
            "effective_sha256": self.effective_sha256,
            "stale": self.stale,
            "audience": list(self.audience),
            "languages": list(self.languages),
            "technologies": list(self.technologies),
            "excerpt": self.excerpt,
            "score": round(self.score, 8),
            "lexical_rank": self.lexical_rank,
            "vector_rank": self.vector_rank,
            "cosine_similarity": (
                round(self.cosine_similarity, 6)
                if self.cosine_similarity is not None
                else None
            ),
            "estimated_tokens": self.estimated_tokens,
        }


@dataclass(frozen=True)
class RagSearchResult:
    """Structured result of searching the isolated standards RAG cache."""

    status: RagSearchStatus
    engine: RagEngine
    query: str
    hits: tuple[RagSearchHit, ...]
    total_candidates: int
    budget_tokens: int
    used_tokens: int
    model_id: str | None = None
    fallback_reason: str | None = None
    diagnostic: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Serialize the search result to a JSON-compatible dictionary."""
        return {
            "status": self.status,
            "engine": self.engine,
            "query": self.query,
            "hits": [hit.to_dict() for hit in self.hits],
            "total_candidates": self.total_candidates,
            "budget_tokens": self.budget_tokens,
            "used_tokens": self.used_tokens,
            "model_id": self.model_id,
            "fallback_reason": self.fallback_reason,
            "diagnostic": self.diagnostic,
        }


@dataclass(frozen=True)
class RagRebuildResult:
    """Summary returned after atomically rebuilding `index.sqlite3`."""

    index_path: Path
    doc_count: int
    chunk_count: int
    vector_ready: bool
    model_id: str | None
    embedding_dim: int | None
    catalog_fingerprint: str
    fallback_reason: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Serialize rebuild summary to a JSON-compatible dictionary."""
        return {
            "index_path": str(self.index_path),
            "doc_count": self.doc_count,
            "chunk_count": self.chunk_count,
            "vector_ready": self.vector_ready,
            "model_id": self.model_id,
            "embedding_dim": self.embedding_dim,
            "catalog_fingerprint": self.catalog_fingerprint,
            "fallback_reason": self.fallback_reason,
        }


@dataclass(frozen=True)
class RagInstallResult:
    """Summary returned after verifying and atomically installing an ONNX model."""

    model_id: str
    revision: str
    model_dir: Path
    artifacts_verified: int
    total_bytes: int
    manifest_path: Path

    def to_dict(self) -> dict[str, object]:
        """Serialize install summary to a JSON-compatible dictionary."""
        return {
            "model_id": self.model_id,
            "revision": self.revision,
            "model_dir": str(self.model_dir),
            "artifacts_verified": self.artifacts_verified,
            "total_bytes": self.total_bytes,
            "manifest_path": str(self.manifest_path),
        }


@dataclass(frozen=True)
class RagRuntimeInstall:
    """Summary returned after `install_rag_runtime` installed and imported the runtime packages."""

    python: str
    group: str
    modules: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize the install summary to a JSON-compatible dictionary."""
        return {
            "python": self.python,
            "group": self.group,
            "modules": list(self.modules),
        }


@dataclass(frozen=True)
class RagModelStatus:
    """Read-only integrity and optional-runtime status for a pinned ONNX model."""

    state: RagModelState
    model_id: str
    revision: str
    model_dir: Path
    diagnostic: str | None = None


@dataclass(frozen=True)
class _PreparedDoc:
    doc: ResolvedStandard
    rel_path: str
    excerpt: str
    anti_patterns_text: str
    full_body_text: str
    chunks: tuple[tuple[str, str], ...]


class _TokenizerEncoding(Protocol):
    @property
    def ids(self) -> Sequence[int]: ...

    @property
    def attention_mask(self) -> Sequence[int]: ...

    @property
    def type_ids(self) -> Sequence[int]: ...


class _TokenizerInstance(Protocol):
    def enable_truncation(self, max_length: int) -> None: ...

    def enable_padding(self, pad_id: int = 0, pad_token: str = "[PAD]") -> None: ...

    def encode_batch(self, inputs: list[str]) -> list[_TokenizerEncoding]: ...


class _OnnxInputInfo(Protocol):
    @property
    def name(self) -> str: ...


class _OnnxSession(Protocol):
    def get_inputs(self) -> Sequence[_OnnxInputInfo]: ...

    def run(
        self, output_names: list[str] | None, input_feed: dict[str, object]
    ) -> Sequence[object]: ...


def _is_safe_rel_path(raw: str) -> bool:
    if not raw or raw.startswith("/") or "\\" in raw or _DRIVE_RE.match(raw):
        return False
    parts = raw.split("/")
    return all(part not in {"", ".", ".."} for part in parts)


def _model_slug(model_id: str) -> str:
    slug = _SLUG_BAD_RE.sub("--", model_id).strip(".-")
    if not slug or ".." in slug:
        raise StandardsError(
            f"Invalid model identifier {model_id!r}",
            remedy="specify a valid model id present in harness/standards/rag_lock.json",
        )
    return slug


def _require_non_empty_str(mapping: dict[str, object], key: str, ctx: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise StandardsError(
            f"Invalid {ctx}: field {key!r} must be a non-empty string",
            remedy="fix harness/standards/rag_lock.json",
        )
    return value


def _require_str(mapping: dict[str, object], key: str, ctx: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str):
        raise StandardsError(
            f"Invalid {ctx}: field {key!r} must be a string",
            remedy="fix harness/standards/rag_lock.json",
        )
    return value


def _require_pos_int(mapping: dict[str, object], key: str, ctx: str) -> int:
    value = mapping.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise StandardsError(
            f"Invalid {ctx}: field {key!r} must be a positive integer",
            remedy="fix harness/standards/rag_lock.json",
        )
    return value


def load_rag_lock(lock_path: Path | None = None) -> ModelLock:
    """Load and validate `harness/standards/rag_lock.json`."""
    path = lock_path if lock_path is not None else RAG_DEFAULT_LOCK_PATH
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise StandardsError(
            f"Cannot read standards RAG lock file {path}: {exc}",
            remedy="restore harness/standards/rag_lock.json or pass a valid --lock path",
        ) from exc
    if not isinstance(parsed, dict):
        raise StandardsError(
            f"Invalid standards RAG lock file {path}: expected a JSON object",
            remedy="restore harness/standards/rag_lock.json",
        )
    schema_version = _require_pos_int(parsed, "schema_version", str(path))
    if schema_version != RAG_LOCK_SCHEMA_VERSION:
        raise StandardsError(
            f"Unsupported standards RAG lock schema_version={schema_version}",
            remedy=f"expected schema_version={RAG_LOCK_SCHEMA_VERSION}",
        )
    default_model = _require_non_empty_str(parsed, "default_model", str(path))
    raw_models = parsed.get("models")
    if not isinstance(raw_models, list) or not raw_models:
        raise StandardsError(
            f"Invalid standards RAG lock file {path}: 'models' must be a non-empty list",
            remedy="restore harness/standards/rag_lock.json",
        )

    models: list[ModelSpec] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw_models):
        ctx = f"{path} models[{idx}]"
        if not isinstance(entry, dict):
            raise StandardsError(
                f"Invalid {ctx}: expected a JSON object",
                remedy="fix harness/standards/rag_lock.json",
            )
        model_id = _require_non_empty_str(entry, "id", ctx)
        if model_id in seen_ids:
            raise StandardsError(
                f"Invalid {ctx}: duplicate model id {model_id!r}",
                remedy="remove duplicate entries from rag_lock.json",
            )
        seen_ids.add(model_id)
        revision = _require_non_empty_str(entry, "revision", ctx)
        if not _is_safe_rel_path(revision) or "/" in revision:
            raise StandardsError(
                f"Invalid {ctx}: unsafe revision {revision!r}",
                remedy="use a single safe revision token in rag_lock.json",
            )
        raw_artifacts = entry.get("artifacts")
        if not isinstance(raw_artifacts, list) or not raw_artifacts:
            raise StandardsError(
                f"Invalid {ctx}: 'artifacts' must be a non-empty list",
                remedy="fix harness/standards/rag_lock.json",
            )
        artifacts: list[ModelArtifact] = []
        seen_paths: set[str] = set()
        for a_idx, raw_artifact in enumerate(raw_artifacts):
            a_ctx = f"{ctx}.artifacts[{a_idx}]"
            if not isinstance(raw_artifact, dict):
                raise StandardsError(
                    f"Invalid {a_ctx}: expected a JSON object",
                    remedy="fix harness/standards/rag_lock.json",
                )
            rel = _require_non_empty_str(raw_artifact, "path", a_ctx)
            if not _is_safe_rel_path(rel):
                raise StandardsError(
                    f"Invalid {a_ctx}: unsafe artifact path {rel!r}",
                    remedy="use relative POSIX paths without '..' in rag_lock.json",
                )
            if rel in seen_paths:
                raise StandardsError(
                    f"Invalid {a_ctx}: duplicate artifact path {rel!r}",
                    remedy="remove duplicate artifact entries from rag_lock.json",
                )
            seen_paths.add(rel)
            url = _require_non_empty_str(raw_artifact, "url", a_ctx)
            sha256 = _require_non_empty_str(raw_artifact, "sha256", a_ctx).lower()
            if _SHA256_RE.fullmatch(sha256) is None:
                raise StandardsError(
                    f"Invalid {a_ctx}: sha256 must be 64 lowercase hex characters",
                    remedy="fix artifact sha256 in rag_lock.json",
                )
            size = _require_pos_int(raw_artifact, "size", a_ctx)
            artifacts.append(ModelArtifact(path=rel, url=url, sha256=sha256, size=size))
        models.append(
            ModelSpec(
                id=model_id,
                revision=revision,
                license=_require_non_empty_str(entry, "license", ctx),
                dimension=_require_pos_int(entry, "dimension", ctx),
                pooling=_require_non_empty_str(entry, "pooling", ctx),
                max_tokens=_require_pos_int(entry, "max_tokens", ctx),
                query_prefix=_require_str(entry, "query_prefix", ctx),
                document_prefix=_require_str(entry, "document_prefix", ctx),
                provider=_require_non_empty_str(entry, "provider", ctx),
                artifacts=tuple(artifacts),
            )
        )

    lock = ModelLock(
        schema_version=schema_version,
        default_model=default_model,
        models=tuple(models),
    )
    lock.get_model(default_model)
    return lock


def resolve_rag_paths(repo: Path) -> RagCachePaths:
    """Resolve canonical `.harness/.sandboxes/cache/standards/` paths without creating directories."""
    checkout = repo.expanduser().resolve()
    try:
        canonical = storage_root(checkout, require_main_checkout=True).parent.resolve()
        cache_dir = storage_path(canonical, "cache", "standards")
    except ValueError as exc:
        raise StandardsError(
            f"Cannot resolve shared standards cache for {checkout}: {exc}",
            remedy="run from a valid repository checkout without symlinked .harness/.sandboxes",
        ) from exc
    return RagCachePaths(
        canonical_repo=canonical,
        is_linked_worktree=canonical != checkout,
        cache_dir=cache_dir,
        index_path=cache_dir / RAG_INDEX_FILENAME,
        writer_lock_path=cache_dir / RAG_WRITER_LOCK_FILENAME,
        models_dir=cache_dir / RAG_MODELS_DIRNAME,
    )


def _model_dir(paths: RagCachePaths, spec: ModelSpec) -> Path:
    return paths.models_dir / _model_slug(spec.id) / spec.revision


def _require_main_checkout(paths: RagCachePaths, action: str) -> None:
    if paths.is_linked_worktree:
        raise StandardsError(
            f"Cannot {action} from linked worktree; run from main checkout {paths.canonical_repo}",
            remedy=f"re-run this command in {paths.canonical_repo}",
        )


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as handle:
        while chunk := handle.read(RAG_DOWNLOAD_CHUNK_BYTES):
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest(), total


def _missing_runtime_modules() -> list[str]:
    return [
        name for name in RAG_RUNTIME_MODULES if importlib.util.find_spec(name) is None
    ]


def check_rag_model(
    repo: Path,
    *,
    model_id: str | None = None,
    lock_path: Path | None = None,
) -> RagModelStatus:
    """Verify the installed pinned ONNX model without modifying the filesystem or network."""
    paths = resolve_rag_paths(repo)
    lock = load_rag_lock(lock_path)
    spec = lock.get_model(model_id)
    target_dir = _model_dir(paths, spec)
    if not target_dir.exists():
        return RagModelStatus(
            state="missing",
            model_id=spec.id,
            revision=spec.revision,
            model_dir=target_dir,
            diagnostic=f"model {spec.id}@{spec.revision[:12]} is not installed",
        )
    if not target_dir.is_dir() or target_dir.is_symlink():
        return RagModelStatus(
            state="corrupt",
            model_id=spec.id,
            revision=spec.revision,
            model_dir=target_dir,
            diagnostic="model directory is missing or is a symlink",
        )

    manifest_path = target_dir / RAG_MANIFEST_FILENAME
    if not manifest_path.is_file() or manifest_path.is_symlink():
        return RagModelStatus(
            state="corrupt",
            model_id=spec.id,
            revision=spec.revision,
            model_dir=target_dir,
            diagnostic="model manifest.json is missing",
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        return RagModelStatus(
            state="corrupt",
            model_id=spec.id,
            revision=spec.revision,
            model_dir=target_dir,
            diagnostic=f"model manifest.json is unreadable: {exc}",
        )
    if (
        not isinstance(manifest, dict)
        or manifest.get("model_id") != spec.id
        or manifest.get("revision") != spec.revision
        or manifest.get("dimension") != spec.dimension
    ):
        return RagModelStatus(
            state="corrupt",
            model_id=spec.id,
            revision=spec.revision,
            model_dir=target_dir,
            diagnostic="model manifest.json does not match rag_lock.json",
        )

    for artifact in spec.artifacts:
        file_path = target_dir / artifact.path
        if not file_path.is_file() or file_path.is_symlink():
            return RagModelStatus(
                state="corrupt",
                model_id=spec.id,
                revision=spec.revision,
                model_dir=target_dir,
                diagnostic=f"missing or unsafe artifact: {artifact.path}",
            )
        try:
            actual_size = file_path.stat().st_size
            if actual_size != artifact.size:
                return RagModelStatus(
                    state="corrupt",
                    model_id=spec.id,
                    revision=spec.revision,
                    model_dir=target_dir,
                    diagnostic=(
                        f"artifact size mismatch for {artifact.path}: "
                        f"expected {artifact.size}, got {actual_size}"
                    ),
                )
            actual_sha, _ = _sha256_file(file_path)
        except OSError as exc:
            return RagModelStatus(
                state="corrupt",
                model_id=spec.id,
                revision=spec.revision,
                model_dir=target_dir,
                diagnostic=f"cannot read artifact {artifact.path}: {exc}",
            )
        if actual_sha != artifact.sha256:
            return RagModelStatus(
                state="corrupt",
                model_id=spec.id,
                revision=spec.revision,
                model_dir=target_dir,
                diagnostic=f"SHA-256 mismatch for {artifact.path}",
            )

    missing_deps = _missing_runtime_modules()
    if missing_deps:
        return RagModelStatus(
            state="runtime_missing",
            model_id=spec.id,
            revision=spec.revision,
            model_dir=target_dir,
            diagnostic=(
                "verified model is present, but optional runtime packages are missing: "
                + ", ".join(missing_deps)
            ),
        )
    return RagModelStatus(
        state="ok",
        model_id=spec.id,
        revision=spec.revision,
        model_dir=target_dir,
    )


def _https_fetch(artifact: ModelArtifact, dest_path: Path) -> None:
    parsed = urlsplit(artifact.url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise StandardsError(
            f"Refusing non-HTTPS model artifact URL: {artifact.url!r}",
            remedy="use HTTPS URLs in harness/standards/rag_lock.json",
        )
    request = urllib.request.Request(
        artifact.url, headers={"User-Agent": "agent-harness-standards-rag/1"}
    )
    downloaded = 0
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(
            request, timeout=RAG_DOWNLOAD_TIMEOUT_SECONDS
        ) as response:
            with dest_path.open("wb") as out:
                while chunk := response.read(RAG_DOWNLOAD_CHUNK_BYTES):
                    downloaded += len(chunk)
                    if downloaded > artifact.size:
                        raise StandardsError(
                            f"Download for {artifact.path} exceeded locked size "
                            f"{artifact.size} bytes",
                            remedy="verify rag_lock.json matches the pinned model revision",
                        )
                    digest.update(chunk)
                    out.write(chunk)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise StandardsError(
            f"Failed to download {artifact.path}: {exc}",
            remedy="check network access and retry `harness standards rag-install`",
        ) from exc
    if downloaded != artifact.size:
        raise StandardsError(
            f"Truncated download for {artifact.path}: expected {artifact.size} bytes, "
            f"got {downloaded}",
            remedy="retry `harness standards rag-install`",
        )
    if digest.hexdigest() != artifact.sha256:
        raise StandardsError(
            f"SHA-256 mismatch for {artifact.path}: expected {artifact.sha256}, "
            f"got {digest.hexdigest()}",
            remedy="do not use unverified weights; retry `harness standards rag-install`",
        )


def install_rag_runtime(
    source_root: Path, python: str | None = None
) -> RagRuntimeInstall:
    """Install the `standards-rag` group of `source_root/uv.lock` into the Python that runs harness.

    `check_rag_model` finds the packages on the running interpreter's `sys.path`, so the install
    targets that interpreter (`python`, by default `sys.executable`), not a venv chosen by path.
    `uv export` writes the group's locked versions with their hashes, and `uv pip install
    --require-hashes` adds exactly those, leaving other packages of the environment untouched. An
    import of every module in the target interpreter confirms the result (#1598).
    """
    target = python or sys.executable
    uv = shutil.which("uv")
    if uv is None:
        raise StandardsError(
            "uv is not available on PATH",
            remedy="install uv and retry `harness standards rag-runtime-install`",
        )
    if (
        not (source_root / "pyproject.toml").is_file()
        or not (source_root / "uv.lock").is_file()
    ):
        raise StandardsError(
            f"{source_root} has no pyproject.toml and uv.lock of the harness source checkout",
            remedy="reinstall harness from its source checkout and retry",
        )
    with tempfile.TemporaryDirectory(prefix="harness-rag-runtime-") as workdir:
        requirements = Path(workdir) / "requirements.txt"
        _run_uv(
            [
                uv, "export", "--locked", "--only-group", RAG_RUNTIME_GROUP,
                "--no-emit-project", "--format", "requirements-txt",
                "--output-file", str(requirements),
            ],
            source_root,
            failure=f"uv export of the {RAG_RUNTIME_GROUP} group from uv.lock failed",
            remedy="run `uv lock` in the harness source checkout if uv.lock is out of date",
        )  # fmt: skip
        _run_uv(
            [
                uv, "pip", "install", "--python", target, "--require-hashes",
                "--requirement", str(requirements),
            ],
            source_root,
            failure=f"uv pip install of the {RAG_RUNTIME_GROUP} group into {target} failed",
            remedy=(
                "check network access to PyPI; for an externally managed system Python, "
                "run harness from a virtual environment"
            ),
        )  # fmt: skip
    probe = subprocess.run(
        [target, "-c", f"import {', '.join(RAG_RUNTIME_MODULES)}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        detail = probe.stderr.strip().splitlines()[-1:] or [
            f"exit code {probe.returncode}"
        ]
        raise StandardsError(
            f"{target} cannot import {', '.join(RAG_RUNTIME_MODULES)} after the install: {detail[0]}",
            remedy="check that the uv wheels of uv.lock support this Python version and platform",
        )
    importlib.invalidate_caches()
    return RagRuntimeInstall(
        python=target, group=RAG_RUNTIME_GROUP, modules=RAG_RUNTIME_MODULES
    )


def _run_uv(argv: list[str], cwd: Path, *, failure: str, remedy: str) -> None:
    """Run one `uv` step of `install_rag_runtime`; its output goes to the terminal."""
    result = subprocess.run(argv, cwd=cwd, check=False)
    if result.returncode != 0:
        raise StandardsError(
            f"{failure} (exit code {result.returncode})", remedy=remedy
        )


def install_rag_model(
    repo: Path,
    *,
    model_id: str | None = None,
    lock_path: Path | None = None,
    fetcher: ArtifactFetcher | None = None,
) -> RagInstallResult:
    """Explicitly download, SHA-256 verify, and atomically install a pinned ONNX model."""
    paths = resolve_rag_paths(repo)
    _require_main_checkout(paths, "install standards RAG model")
    lock = load_rag_lock(lock_path)
    spec = lock.get_model(model_id)
    slug = _model_slug(spec.id)
    slug_dir = paths.models_dir / slug
    target_dir = slug_dir / spec.revision
    slug_dir.mkdir(parents=True, exist_ok=True)

    staging_dir = slug_dir / f".staging-{slug}-{os.getpid()}-{uuid.uuid4().hex}"
    backup_dir: Path | None = None
    active_fetcher = fetcher if fetcher is not None else _https_fetch
    total_bytes = 0
    manifest_artifacts: dict[str, dict[str, object]] = {}

    try:
        staging_dir.mkdir(parents=True, exist_ok=False)
        for artifact in spec.artifacts:
            dest_path = staging_dir / artifact.path
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            resolved_dest = dest_path.resolve()
            if not resolved_dest.is_relative_to(staging_dir.resolve()):
                raise StandardsError(
                    f"Artifact path escaped staging directory: {artifact.path!r}",
                    remedy="fix artifact paths in rag_lock.json",
                )
            try:
                active_fetcher(artifact, dest_path)
            except StandardsError:
                raise
            except OSError as exc:
                raise StandardsError(
                    f"Failed to fetch artifact {artifact.path}: {exc}",
                    remedy="check network/disk access and retry `harness standards rag-install`",
                ) from exc
            if not dest_path.is_file() or dest_path.is_symlink():
                raise StandardsError(
                    f"Fetched artifact {artifact.path} is missing or not a regular file",
                    remedy="retry `harness standards rag-install`",
                )
            actual_sha, actual_size = _sha256_file(dest_path)
            if actual_size != artifact.size:
                raise StandardsError(
                    f"Size mismatch for {artifact.path}: expected {artifact.size}, got {actual_size}",
                    remedy="verify rag_lock.json matches the pinned model revision",
                )
            if actual_sha != artifact.sha256:
                raise StandardsError(
                    f"SHA-256 mismatch for {artifact.path}: expected {artifact.sha256}, got {actual_sha}",
                    remedy="verify rag_lock.json matches the pinned model revision",
                )
            total_bytes += actual_size
            manifest_artifacts[artifact.path] = {
                "sha256": actual_sha,
                "size": actual_size,
            }

        manifest_payload: dict[str, object] = {
            "schema_version": RAG_LOCK_SCHEMA_VERSION,
            "model_id": spec.id,
            "revision": spec.revision,
            "license": spec.license,
            "dimension": spec.dimension,
            "max_tokens": spec.max_tokens,
            "query_prefix": spec.query_prefix,
            "document_prefix": spec.document_prefix,
            "provider": spec.provider,
            "artifacts": manifest_artifacts,
        }
        (staging_dir / RAG_MANIFEST_FILENAME).write_text(
            json.dumps(manifest_payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

        if target_dir.exists():
            backup_dir = slug_dir / f".backup-{slug}-{os.getpid()}-{uuid.uuid4().hex}"
            os.replace(target_dir, backup_dir)
            try:
                os.replace(staging_dir, target_dir)
            except BaseException:
                if backup_dir.exists() and not target_dir.exists():
                    os.replace(backup_dir, target_dir)
                raise
            shutil.rmtree(backup_dir, ignore_errors=True)
            backup_dir = None
        else:
            os.replace(staging_dir, target_dir)
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        if backup_dir is not None and backup_dir.exists() and not target_dir.exists():
            os.replace(backup_dir, target_dir)

    return RagInstallResult(
        model_id=spec.id,
        revision=spec.revision,
        model_dir=target_dir,
        artifacts_verified=len(spec.artifacts),
        total_bytes=total_bytes,
        manifest_path=target_dir / RAG_MANIFEST_FILENAME,
    )


class _OnnxStandardsEmbedder:
    """Lazy ONNX Runtime + HuggingFace tokenizers embedder using mean pooling + L2 norm."""

    def __init__(self, spec: ModelSpec, model_dir: Path) -> None:
        self._spec = spec
        ort = importlib.import_module("onnxruntime")
        tok_mod = importlib.import_module("tokenizers")
        np_mod = importlib.import_module("numpy")
        self._np = np_mod

        tokenizer_cls = getattr(tok_mod, "Tokenizer")
        tokenizer = cast(
            _TokenizerInstance,
            tokenizer_cls.from_file(str(model_dir / "onnx" / "tokenizer.json")),
        )
        tokenizer.enable_truncation(max_length=spec.max_tokens)
        tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        self._tokenizer = tokenizer

        session_cls = getattr(ort, "InferenceSession")
        self._session = cast(
            _OnnxSession,
            session_cls(
                str(model_dir / "onnx" / "model.onnx"),
                providers=[spec.provider],
            ),
        )
        self._input_names = frozenset(item.name for item in self._session.get_inputs())

    @property
    def model_id(self) -> str:
        return self._spec.id

    @property
    def dimension(self) -> int:
        return self._spec.dimension

    def _encode_batch(
        self, texts: Sequence[str], *, prefix: str
    ) -> list[tuple[float, ...]]:
        if not texts:
            return []
        np = self._np
        prefixed = [f"{prefix}{text}" for text in texts]
        encodings = self._tokenizer.encode_batch(prefixed)
        input_ids = np.asarray([enc.ids for enc in encodings], dtype=np.int64)
        attention_mask = np.asarray(
            [enc.attention_mask for enc in encodings], dtype=np.int64
        )
        feeds: dict[str, object] = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        if "token_type_ids" in self._input_names:
            feeds["token_type_ids"] = np.asarray(
                [enc.type_ids for enc in encodings], dtype=np.int64
            )
        outputs = self._session.run(None, feeds)
        hidden = np.asarray(outputs[0], dtype=np.float32)
        mask_expanded = np.expand_dims(attention_mask.astype(np.float32), axis=-1)
        summed = (hidden * mask_expanded).sum(axis=1)
        counts = np.clip(mask_expanded.sum(axis=1), a_min=1e-9, a_max=None)
        pooled = summed / counts
        results: list[tuple[float, ...]] = []
        for row in pooled.tolist():
            vec = normalize_vector([float(val) for val in row])
            if len(vec) != self._spec.dimension:
                raise StandardsError(
                    f"ONNX output dimension mismatch: expected {self._spec.dimension}, got {len(vec)}",
                    remedy="verify rag_lock.json matches the installed model",
                )
            results.append(vec)
        return results

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        # Batch moderately to keep peak memory bounded on large catalogs.
        vectors: list[tuple[float, ...]] = []
        batch_size = 16
        for start in range(0, len(texts), batch_size):
            vectors.extend(
                self._encode_batch(
                    texts[start : start + batch_size],
                    prefix=self._spec.document_prefix,
                )
            )
        return vectors

    def embed_query(self, query: str) -> tuple[float, ...]:
        return self._encode_batch([query], prefix=self._spec.query_prefix)[0]


def _try_load_onnx_embedder(
    repo: Path,
    *,
    model_id: str | None = None,
    lock_path: Path | None = None,
) -> tuple[StandardsEmbedder | None, str | None]:
    status = check_rag_model(repo, model_id=model_id, lock_path=lock_path)
    if status.state != "ok":
        return None, status.state if status.state != "missing" else "model_missing"
    lock = load_rag_lock(lock_path)
    spec = lock.get_model(model_id)
    try:
        return _OnnxStandardsEmbedder(spec, status.model_dir), None
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        return None, f"runtime_error: {exc}"


def normalize_vector(values: Sequence[float]) -> tuple[float, ...]:
    """L2-normalize a finite float sequence for exact cosine via dot product."""
    if not values:
        raise ValueError("embedding vector must not be empty")
    floats = [float(item) for item in values]
    if not all(math.isfinite(item) for item in floats):
        raise ValueError("embedding vector contains non-finite values")
    norm_sq = math.sumprod(floats, floats)
    if norm_sq <= 0.0:
        raise ValueError("embedding vector must have non-zero L2 norm")
    inv_norm = 1.0 / math.sqrt(norm_sq)
    return tuple(item * inv_norm for item in floats)


def pack_float32(values: Sequence[float]) -> bytes:
    """L2-normalize and encode a vector as little-endian IEEE-754 float32 bytes."""
    norm = normalize_vector(values)
    return struct.pack(f"<{len(norm)}f", *norm)


def _unpack_float32(blob: bytes, expected_dim: int) -> array.array[float]:
    if len(blob) != expected_dim * 4:
        raise ValueError(
            f"corrupt embedding blob length: expected {expected_dim * 4}, got {len(blob)}"
        )
    vec: array.array[float] = array.array("f")
    vec.frombytes(blob)
    if sys.byteorder == "big":
        vec.byteswap()
    return vec


def _cosine_from_blob(
    query_vec: array.array[float], blob: bytes, expected_dim: int
) -> float:
    doc_vec = _unpack_float32(blob, expected_dim)
    dot = math.sumprod(query_vec, doc_vec)
    if not math.isfinite(dot):
        raise ValueError("non-finite cosine similarity")
    doc_norm_sq = math.sumprod(doc_vec, doc_vec)
    if doc_norm_sq <= 0.0:
        return 0.0
    if abs(doc_norm_sq - 1.0) > 1e-3:
        dot /= math.sqrt(doc_norm_sq)
    return max(-1.0, min(1.0, float(dot)))


def catalog_fingerprint(resolved: Sequence[ResolvedStandard]) -> str:
    """Compute a deterministic SHA-256 fingerprint over resolved effective standards."""
    rows = sorted(
        (item.id, item.effective_sha256, item.source_kind) for item in resolved
    )
    payload = json.dumps(rows, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _item_rel_path(item: ResolvedStandard) -> str:
    if (
        item.source_kind in {"local", "local-replace"}
        and item.local_document is not None
    ):
        return item.local_document.rel_path
    if item.base_document is not None:
        return item.base_document.rel_path
    if item.local_document is not None:
        return item.local_document.rel_path
    return item.id


def _strip_priority_marker(text: str) -> str:
    lines = [
        line for line in text.splitlines() if line.strip() != LOCAL_PRIORITY_MARKER
    ]
    return "\n".join(lines)


def _extract_sections(item: ResolvedStandard) -> tuple[list[tuple[str, str]], str]:
    if (
        item.source_kind == "local-extend"
        and item.base_document is not None
        and item.local_document is not None
    ):
        base_parsed = parse_h2_sections(item.base_document.body)
        local_parsed = parse_h2_sections(item.local_document.body)
        sections = [
            (sec.heading, sec.body.strip())
            for sec in (*base_parsed.sections, *local_parsed.sections)
            if sec.body.strip()
        ]
        full_body = (
            f"{item.base_document.body.strip()}\n\n{item.local_document.body.strip()}"
        )
        return sections, full_body

    cleaned = _strip_priority_marker(item.effective_markdown)
    try:
        _fm, body, _lines = parse_frontmatter(cleaned)
    except ValueError:
        body = cleaned
    parsed = parse_h2_sections(body)
    sections = [
        (sec.heading, sec.body.strip()) for sec in parsed.sections if sec.body.strip()
    ]
    return sections, body.strip()


def _build_excerpt(
    item: ResolvedStandard, sections: Sequence[tuple[str, str]], body: str
) -> str:
    text = ""
    for heading, sec_body in sections:
        if heading == "Scope" and sec_body.strip():
            text = sec_body.strip()
            break
    if not text:
        text = body.strip()
    if not text:
        text = item.title
    collapsed = " ".join(text.split())
    if len(collapsed) <= RAG_EXCERPT_MAX_CHARS:
        return collapsed
    return collapsed[: RAG_EXCERPT_MAX_CHARS - 3].rstrip() + "..."


def _prepare_document(item: ResolvedStandard) -> _PreparedDoc:
    sections, full_body = _extract_sections(item)
    header = f"{item.id} {item.title}"
    core_parts = [
        f"## {heading}\n{body}"
        for heading, body in sections
        if heading in _CORE_HEADINGS
    ]
    ap_parts = [
        f"## {heading}\n{body}"
        for heading, body in sections
        if heading in _ANTIPATTERN_EXAMPLE_HEADINGS
    ]
    ap_fts_parts = [
        body for heading, body in sections if heading in _ANTIPATTERN_FTS_HEADINGS
    ]

    if core_parts:
        core_text = f"{header}\n" + "\n\n".join(core_parts)
    else:
        fallback_body = full_body if full_body else item.title
        core_text = f"{header}\n{fallback_body}"

    chunks: list[tuple[str, str]] = [("core", core_text)]
    if ap_parts:
        chunks.append(("antipatterns_examples", f"{header}\n" + "\n\n".join(ap_parts)))

    return _PreparedDoc(
        doc=item,
        rel_path=_item_rel_path(item),
        excerpt=_build_excerpt(item, sections, full_body),
        anti_patterns_text="\n\n".join(ap_fts_parts),
        full_body_text=f"{header}\n{full_body}",
        chunks=tuple(chunks),
    )


@contextmanager
def _writer_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(
        lock_path, timeout=RAG_LOCK_TIMEOUT_SECONDS, isolation_level=None
    )
    try:
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("BEGIN IMMEDIATE")
        yield
    finally:
        try:
            connection.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        connection.close()


def _init_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE manifest (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE standards_docs (
            id INTEGER PRIMARY KEY,
            standard_id TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            rel_path TEXT NOT NULL,
            source_kind TEXT NOT NULL,
            tier TEXT NOT NULL,
            tier_rank INTEGER NOT NULL,
            maturity TEXT NOT NULL,
            effective_sha256 TEXT NOT NULL,
            stale INTEGER NOT NULL,
            audience_json TEXT NOT NULL,
            languages_json TEXT NOT NULL,
            technologies_json TEXT NOT NULL,
            excerpt TEXT NOT NULL
        );
        CREATE TABLE doc_audiences (
            doc_id INTEGER NOT NULL,
            audience TEXT NOT NULL,
            PRIMARY KEY (doc_id, audience)
        );
        CREATE INDEX idx_doc_audiences_val ON doc_audiences(audience, doc_id);
        CREATE TABLE doc_languages (
            doc_id INTEGER NOT NULL,
            language TEXT NOT NULL,
            PRIMARY KEY (doc_id, language)
        );
        CREATE INDEX idx_doc_languages_val ON doc_languages(language, doc_id);
        CREATE TABLE doc_technologies (
            doc_id INTEGER NOT NULL,
            technology TEXT NOT NULL,
            PRIMARY KEY (doc_id, technology)
        );
        CREATE INDEX idx_doc_technologies_val ON doc_technologies(technology, doc_id);
        CREATE TABLE standards_chunks (
            id INTEGER PRIMARY KEY,
            doc_id INTEGER NOT NULL,
            chunk_kind TEXT NOT NULL,
            chunk_text TEXT NOT NULL,
            embedding BLOB
        );
        CREATE INDEX idx_standards_chunks_doc ON standards_chunks(doc_id);
        CREATE VIRTUAL TABLE standards_fts USING fts5(
            standard_id,
            title,
            anti_patterns,
            body
        );
        """
    )


def rebuild_rag_cache(
    repo: Path,
    *,
    embedder: StandardsEmbedder | None = None,
    model_id: str | None = None,
    lock_path: Path | None = None,
    standards_root: Path | None = None,
    config: StandardsConfig | None = None,
) -> RagRebuildResult:
    """Validate the standards catalog and atomically rebuild `.harness/.sandboxes/cache/standards/index.sqlite3`."""
    paths = resolve_rag_paths(repo)
    _require_main_checkout(paths, "rebuild standards RAG cache")

    effective_config, resolved, report = load_and_validate_catalog(
        paths.canonical_repo, standards_root=standards_root, config=config
    )
    if not report.ok:
        summary = "; ".join(
            f"{issue.code} ({issue.path or '<config>'}): {issue.message}"
            for issue in report.errors
        )
        raise StandardsError(
            f"Cannot rebuild standards RAG cache: {summary}",
            remedy="fix validation errors with `harness standards validate` and retry",
        )

    fallback_reason: str | None = None
    active_embedder = embedder
    if active_embedder is None:
        requested_model = model_id or effective_config.rag.model
        active_embedder, fallback_reason = _try_load_onnx_embedder(
            paths.canonical_repo, model_id=requested_model, lock_path=lock_path
        )

    prepared = [
        _prepare_document(item)
        for item in sorted(
            resolved, key=lambda entry: (entry.id, _item_rel_path(entry))
        )
    ]
    all_chunk_texts = [
        chunk_text for doc in prepared for _kind, chunk_text in doc.chunks
    ]
    chunk_blobs: list[bytes | None]
    if active_embedder is not None and all_chunk_texts:
        raw_vectors = active_embedder.embed_documents(all_chunk_texts)
        if len(raw_vectors) != len(all_chunk_texts):
            raise StandardsError(
                "Embedder returned unexpected vector count during standards RAG rebuild",
                remedy="check the embedding model implementation",
            )
        chunk_blobs = []
        for vec in raw_vectors:
            if len(vec) != active_embedder.dimension:
                raise StandardsError(
                    f"Embedder vector dimension mismatch: expected {active_embedder.dimension}, got {len(vec)}",
                    remedy="check the embedding model configuration",
                )
            chunk_blobs.append(pack_float32(vec))
        vector_ready = True
    elif active_embedder is not None:
        chunk_blobs = []
        vector_ready = True
    else:
        chunk_blobs = [None] * len(all_chunk_texts)
        vector_ready = False

    fingerprint = catalog_fingerprint(resolved)
    paths.cache_dir.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None

    with _writer_lock(paths.writer_lock_path):
        try:
            fd, raw_tmp = tempfile.mkstemp(
                prefix=".index-", suffix=".sqlite3", dir=paths.cache_dir
            )
            os.close(fd)
            tmp_path = Path(raw_tmp)

            conn = sqlite3.connect(tmp_path)
            try:
                _init_schema(conn)
                chunk_cursor = 0
                for doc_id, prep in enumerate(prepared, start=1):
                    item = prep.doc
                    conn.execute(
                        """
                        INSERT INTO standards_docs (
                            id, standard_id, title, rel_path, source_kind,
                            tier, tier_rank, maturity, effective_sha256, stale,
                            audience_json, languages_json, technologies_json, excerpt
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            doc_id,
                            item.id,
                            item.title,
                            prep.rel_path,
                            item.source_kind,
                            item.tier,
                            TIER_ORDER[item.tier],
                            item.maturity,
                            item.effective_sha256,
                            1 if item.stale else 0,
                            json.dumps(list(item.audience)),
                            json.dumps(list(item.languages)),
                            json.dumps(list(item.technologies)),
                            prep.excerpt,
                        ),
                    )
                    conn.executemany(
                        "INSERT INTO doc_audiences (doc_id, audience) VALUES (?, ?)",
                        [(doc_id, aud) for aud in item.audience],
                    )
                    conn.executemany(
                        "INSERT INTO doc_languages (doc_id, language) VALUES (?, ?)",
                        [(doc_id, lang) for lang in item.languages],
                    )
                    conn.executemany(
                        "INSERT INTO doc_technologies (doc_id, technology) VALUES (?, ?)",
                        [(doc_id, tech) for tech in item.technologies],
                    )
                    for chunk_kind, chunk_text in prep.chunks:
                        conn.execute(
                            """
                            INSERT INTO standards_chunks (doc_id, chunk_kind, chunk_text, embedding)
                            VALUES (?, ?, ?, ?)
                            """,
                            (doc_id, chunk_kind, chunk_text, chunk_blobs[chunk_cursor]),
                        )
                        chunk_cursor += 1
                    conn.execute(
                        """
                        INSERT INTO standards_fts (rowid, standard_id, title, anti_patterns, body)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            doc_id,
                            item.id,
                            item.title,
                            prep.anti_patterns_text,
                            prep.full_body_text,
                        ),
                    )

                manifest_entries = [
                    ("schema_version", RAG_SCHEMA_VERSION),
                    ("catalog_fingerprint", fingerprint),
                    (
                        "embedding_model",
                        active_embedder.model_id if active_embedder is not None else "",
                    ),
                    (
                        "embedding_dim",
                        str(active_embedder.dimension)
                        if active_embedder is not None
                        else "0",
                    ),
                    ("vector_ready", "1" if vector_ready else "0"),
                ]
                conn.executemany(
                    "INSERT INTO manifest (key, value) VALUES (?, ?)", manifest_entries
                )
                conn.commit()
                conn.execute(
                    "INSERT INTO standards_fts(standards_fts) VALUES ('integrity-check')"
                )
                integrity = conn.execute("PRAGMA integrity_check").fetchall()
                if integrity != [("ok",)]:
                    raise StandardsError(
                        f"Newly built standards RAG index failed integrity_check: {integrity}",
                        remedy="retry `harness standards index --rebuild-cache`",
                    )
            finally:
                conn.close()

            os.replace(tmp_path, paths.index_path)
            tmp_path = None
        finally:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    return RagRebuildResult(
        index_path=paths.index_path,
        doc_count=len(prepared),
        chunk_count=len(all_chunk_texts),
        vector_ready=vector_ready,
        model_id=active_embedder.model_id if active_embedder is not None else None,
        embedding_dim=active_embedder.dimension
        if active_embedder is not None
        else None,
        catalog_fingerprint=fingerprint,
        fallback_reason=fallback_reason,
    )


def _tokenize_fts_query(query: str) -> str:
    tokens: list[str] = []
    seen: set[str] = set()
    for match in _WORD_RE.finditer(query):
        tok = match.group(0)
        key = tok.casefold()
        if key in seen:
            continue
        seen.add(key)
        tokens.append(f'"{tok}"')
        if len(tokens) >= RAG_MAX_QUERY_TOKENS:
            break
    return " OR ".join(tokens)


def _open_readonly(index_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(
        index_path.as_uri() + "?mode=ro",
        uri=True,
        timeout=RAG_LOCK_TIMEOUT_SECONDS,
    )
    conn.execute("PRAGMA query_only=ON")
    return conn


def _verify_index_structure(conn: sqlite3.Connection) -> dict[str, str]:
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        ).fetchall()
    }
    if not _REQUIRED_TABLES.issubset(tables):
        missing = sorted(_REQUIRED_TABLES - tables)
        raise ValueError(f"missing required tables: {', '.join(missing)}")
    fts_row = conn.execute(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name='standards_fts'"
    ).fetchone()
    if (
        fts_row is None
        or not isinstance(fts_row[0], str)
        or _FTS5_TABLE_RE.match(fts_row[0]) is None
    ):
        raise ValueError("standards_fts is not an FTS5 virtual table")
    quick = conn.execute("PRAGMA quick_check").fetchall()
    if quick != [("ok",)]:
        raise ValueError(f"PRAGMA quick_check failed: {quick}")
    manifest = {
        str(k): str(v)
        for k, v in conn.execute("SELECT key, value FROM manifest").fetchall()
    }
    if manifest.get("schema_version") != RAG_SCHEMA_VERSION:
        raise ValueError(
            f"unsupported schema_version={manifest.get('schema_version')!r}"
        )
    if "catalog_fingerprint" not in manifest:
        raise ValueError("manifest missing catalog_fingerprint")
    return manifest


def _build_eligible_cte(
    *,
    tier_rank: int,
    languages: Sequence[str],
    technologies: Sequence[str],
    audience: Sequence[str] | None,
) -> tuple[str, list[object]]:
    clauses: list[str] = ["d.tier_rank <= ?"]
    params: list[object] = [tier_rank]

    if "any" not in languages:
        allowed_langs = sorted({"any", *languages})
        placeholders = ", ".join("?" for _ in allowed_langs)
        clauses.append(
            f"EXISTS (SELECT 1 FROM doc_languages dl WHERE dl.doc_id = d.id AND dl.language IN ({placeholders}))"
        )
        params.extend(allowed_langs)

    if technologies:
        tech_list = sorted(set(technologies))
        placeholders = ", ".join("?" for _ in tech_list)
        clauses.append(
            "(NOT EXISTS (SELECT 1 FROM doc_technologies dt WHERE dt.doc_id = d.id) "
            f"OR EXISTS (SELECT 1 FROM doc_technologies dt WHERE dt.doc_id = d.id AND dt.technology IN ({placeholders})))"
        )
        params.extend(tech_list)
    else:
        clauses.append(
            "NOT EXISTS (SELECT 1 FROM doc_technologies dt WHERE dt.doc_id = d.id)"
        )

    if audience:
        aud_list = sorted(set(audience))
        placeholders = ", ".join("?" for _ in aud_list)
        clauses.append(
            f"EXISTS (SELECT 1 FROM doc_audiences da WHERE da.doc_id = d.id AND da.audience IN ({placeholders}))"
        )
        params.extend(aud_list)

    cte_sql = (
        "WITH eligible AS ("
        "SELECT d.id FROM standards_docs d WHERE " + " AND ".join(clauses) + ")"
    )
    return cte_sql, params


def _corrupt_result(paths: RagCachePaths, query: str, detail: str) -> RagSearchResult:
    return RagSearchResult(
        status="index_corrupt",
        engine="none",
        query=query,
        hits=(),
        total_candidates=0,
        budget_tokens=0,
        used_tokens=0,
        diagnostic=(
            f"Standards RAG index is corrupt ({detail}); run: "
            f"harness standards index {paths.canonical_repo} --rebuild-cache"
        ),
    )


def search_standards(
    repo: Path,
    query: str,
    *,
    audience: Sequence[str] | None = None,
    languages: Sequence[str] | None = None,
    technologies: Sequence[str] | None = None,
    scale_profile: str | None = None,
    top_k: int | None = None,
    min_similarity: float | None = None,
    embedder: StandardsEmbedder | None = None,
    lock_path: Path | None = None,
    config: StandardsConfig | None = None,
    use_vector: bool | None = None,
) -> RagSearchResult:
    """Execute read-only pre-filtered hybrid (or deterministic FTS5 fallback) search."""
    paths = resolve_rag_paths(repo)
    try:
        effective_config = (
            config
            if config is not None
            else _load_config_or_raise(paths.canonical_repo, repo)
        )
    except StandardsError as exc:
        return RagSearchResult(
            status="invalid_config",
            engine="none",
            query=query,
            hits=(),
            total_candidates=0,
            budget_tokens=0,
            used_tokens=0,
            diagnostic=exc.message,
        )

    effective_scale = (
        scale_profile if scale_profile is not None else effective_config.scale_profile
    )
    if effective_scale not in TIER_ORDER:
        return RagSearchResult(
            status="invalid_config",
            engine="none",
            query=query,
            hits=(),
            total_candidates=0,
            budget_tokens=0,
            used_tokens=0,
            diagnostic=f"invalid scale_profile {effective_scale!r}",
        )
    effective_top_k = top_k if top_k is not None else effective_config.rag.top_k
    if effective_top_k < 1:
        return RagSearchResult(
            status="invalid_config",
            engine="none",
            query=query,
            hits=(),
            total_candidates=0,
            budget_tokens=0,
            used_tokens=0,
            diagnostic="top_k must be >= 1",
        )
    effective_min_sim = (
        min_similarity
        if min_similarity is not None
        else effective_config.rag.min_similarity
    )
    if not math.isfinite(effective_min_sim) or not (0.0 <= effective_min_sim <= 1.0):
        return RagSearchResult(
            status="invalid_config",
            engine="none",
            query=query,
            hits=(),
            total_candidates=0,
            budget_tokens=0,
            used_tokens=0,
            diagnostic="min_similarity must be between 0.0 and 1.0",
        )

    fts_query = _tokenize_fts_query(query)
    if not fts_query:
        return RagSearchResult(
            status="empty_query",
            engine="none",
            query=query,
            hits=(),
            total_candidates=0,
            budget_tokens=effective_config.rag.max_tokens,
            used_tokens=0,
            diagnostic="query contains no searchable terms",
        )

    if not paths.index_path.is_file():
        return RagSearchResult(
            status="index_missing",
            engine="none",
            query=query,
            hits=(),
            total_candidates=0,
            budget_tokens=effective_config.rag.max_tokens,
            used_tokens=0,
            diagnostic=(
                f"Standards RAG index not found at {paths.index_path}; run: "
                f"harness standards index {paths.canonical_repo} --rebuild-cache"
            ),
        )

    effective_languages = (
        tuple(languages) if languages is not None else effective_config.languages
    )
    if technologies is not None:
        effective_technologies = tuple(technologies)
    else:
        effective_technologies = tuple(sorted(active_technologies(effective_config)))
    effective_audience = tuple(audience) if audience else None

    cte_sql, cte_params = _build_eligible_cte(
        tier_rank=TIER_ORDER[effective_scale],
        languages=effective_languages,
        technologies=effective_technologies,
        audience=effective_audience,
    )

    try:
        conn = _open_readonly(paths.index_path)
    except sqlite3.Error as exc:
        return _corrupt_result(paths, query, str(exc))

    try:
        try:
            manifest = _verify_index_structure(conn)
            lexical_rows = conn.execute(
                f"""
                {cte_sql}
                SELECT d.id, d.standard_id, bm25(standards_fts, 4.0, 3.0, 2.5, 1.0) AS bm25_score
                FROM eligible e
                JOIN standards_docs d ON d.id = e.id
                JOIN standards_fts ON standards_fts.rowid = d.id
                WHERE standards_fts MATCH ?
                ORDER BY bm25_score ASC, d.standard_id ASC
                """,
                [*cte_params, fts_query],
            ).fetchall()
        except (sqlite3.Error, ValueError) as exc:
            return _corrupt_result(paths, query, str(exc))

        lexical_ranks: dict[int, int] = {}
        std_id_by_doc: dict[int, str] = {}
        for rank, (doc_id, standard_id, _bm25_score) in enumerate(
            lexical_rows, start=1
        ):
            d_id = int(doc_id)
            lexical_ranks[d_id] = rank
            std_id_by_doc[d_id] = str(standard_id)

        vector_ranks: dict[int, int] = {}
        cosine_by_doc: dict[int, float] = {}
        engine: RagEngine = "fts5_fallback"
        used_model_id: str | None = None
        fallback_reason: str | None = None

        index_vector_ready = manifest.get("vector_ready") == "1"
        index_model = manifest.get("embedding_model", "")
        try:
            index_dim = int(manifest.get("embedding_dim", "0"))
        except ValueError:
            return _corrupt_result(paths, query, "invalid embedding_dim in manifest")

        active_embedder: StandardsEmbedder | None = None
        if use_vector is False:
            fallback_reason = "vector_disabled"
        elif embedder is not None:
            if not index_vector_ready:
                fallback_reason = "index_has_no_vectors"
            elif index_dim != embedder.dimension or (
                index_model and index_model != embedder.model_id
            ):
                fallback_reason = "model_mismatch"
            else:
                active_embedder = embedder
        elif not index_vector_ready:
            fallback_reason = "index_has_no_vectors"
        else:
            loaded, load_reason = _try_load_onnx_embedder(
                paths.canonical_repo,
                model_id=index_model or effective_config.rag.model,
                lock_path=lock_path,
            )
            if loaded is None:
                fallback_reason = load_reason or "model_missing"
            elif loaded.dimension != index_dim or (
                index_model and loaded.model_id != index_model
            ):
                fallback_reason = "model_mismatch"
            else:
                active_embedder = loaded

        if active_embedder is not None:
            try:
                norm_query = normalize_vector(active_embedder.embed_query(query))
                if len(norm_query) != index_dim:
                    return _corrupt_result(
                        paths, query, "query embedding dimension mismatch"
                    )
                query_arr: array.array[float] = array.array("f", norm_query)
                chunk_rows = conn.execute(
                    f"""
                    {cte_sql}
                    SELECT c.doc_id, d.standard_id, c.embedding
                    FROM eligible e
                    JOIN standards_docs d ON d.id = e.id
                    JOIN standards_chunks c ON c.doc_id = d.id
                    WHERE c.embedding IS NOT NULL
                    """,
                    cte_params,
                ).fetchall()
                max_cosine: dict[int, float] = {}
                for doc_id, standard_id, blob in chunk_rows:
                    if not isinstance(blob, (bytes, bytearray, memoryview)):
                        raise ValueError("embedding column is not a BLOB")
                    d_id = int(doc_id)
                    sim = _cosine_from_blob(query_arr, bytes(blob), index_dim)
                    std_id_by_doc[d_id] = str(standard_id)
                    prev = max_cosine.get(d_id)
                    if prev is None or sim > prev:
                        max_cosine[d_id] = sim
                eligible_vec = [
                    (sim, std_id_by_doc[d_id], d_id)
                    for d_id, sim in max_cosine.items()
                    if sim >= effective_min_sim
                ]
                eligible_vec.sort(key=lambda entry: (-entry[0], entry[1]))
                for rank, (sim, _sid, d_id) in enumerate(eligible_vec, start=1):
                    vector_ranks[d_id] = rank
                    cosine_by_doc[d_id] = sim
                engine = "hybrid"
                used_model_id = active_embedder.model_id
            except (sqlite3.Error, ValueError) as exc:
                return _corrupt_result(paths, query, str(exc))

        candidate_ids = set(lexical_ranks) | set(vector_ranks)
        scored: list[tuple[float, str, int]] = []
        for d_id in candidate_ids:
            rrf = 0.0
            l_rank = lexical_ranks.get(d_id)
            v_rank = vector_ranks.get(d_id)
            if l_rank is not None:
                rrf += 1.0 / (RAG_RRF_K + l_rank)
            if v_rank is not None:
                rrf += 1.0 / (RAG_RRF_K + v_rank)
            scored.append((rrf, std_id_by_doc[d_id], d_id))
        scored.sort(key=lambda entry: (-entry[0], entry[1]))

        budget = effective_config.rag.max_tokens
        hits: list[RagSearchHit] = []
        used_tokens = 0
        for score, _sid, d_id in scored[:effective_top_k]:
            try:
                row = conn.execute(
                    """
                    SELECT standard_id, title, rel_path, source_kind, tier, maturity,
                           effective_sha256, stale, audience_json, languages_json,
                           technologies_json, excerpt
                    FROM standards_docs WHERE id = ?
                    """,
                    (d_id,),
                ).fetchone()
            except sqlite3.Error as exc:
                return _corrupt_result(paths, query, str(exc))
            if row is None:
                return _corrupt_result(paths, query, f"dangling doc_id={d_id}")
            excerpt = str(row[11])
            hit_tokens = estimate_tokens(f"{row[0]} {row[1]}\n{excerpt}")
            if hits and used_tokens + hit_tokens > budget:
                break
            used_tokens += hit_tokens
            hits.append(
                RagSearchHit(
                    standard_id=str(row[0]),
                    title=str(row[1]),
                    rel_path=str(row[2]),
                    source_kind=str(row[3]),
                    tier=str(row[4]),
                    maturity=str(row[5]),
                    effective_sha256=str(row[6]),
                    stale=bool(row[7]),
                    audience=tuple(str(x) for x in json.loads(str(row[8]))),
                    languages=tuple(str(x) for x in json.loads(str(row[9]))),
                    technologies=tuple(str(x) for x in json.loads(str(row[10]))),
                    excerpt=excerpt,
                    score=score,
                    lexical_rank=lexical_ranks.get(d_id),
                    vector_rank=vector_ranks.get(d_id),
                    cosine_similarity=cosine_by_doc.get(d_id),
                    estimated_tokens=hit_tokens,
                )
            )
    finally:
        conn.close()

    return RagSearchResult(
        status="ok",
        engine=engine,
        query=query,
        hits=tuple(hits),
        total_candidates=len(candidate_ids),
        budget_tokens=budget,
        used_tokens=used_tokens,
        model_id=used_model_id,
        fallback_reason=fallback_reason,
    )


def _load_config_or_raise(canonical_repo: Path, request_repo: Path) -> StandardsConfig:
    from .config import load_config

    target = (
        request_repo
        if (request_repo / ".harness/standards.json").is_file()
        else canonical_repo
    )
    return load_config(target)


@dataclass(frozen=True)
class RagIndexStatus:
    """Read-only status snapshot of `index.sqlite3` for `harness health`."""

    state: Literal["ok", "missing", "stale", "corrupt"]
    index_path: Path
    size_bytes: int = 0
    doc_count: int = 0
    chunk_count: int = 0
    vector_ready: bool = False
    model_id: str | None = None
    diagnostic: str | None = None


def inspect_rag_index(
    repo: Path,
    *,
    expected_fingerprint: str | None = None,
) -> RagIndexStatus:
    """Inspect `.harness/.sandboxes/cache/standards/index.sqlite3` strictly read-only."""
    paths = resolve_rag_paths(repo)
    if not paths.index_path.is_file():
        return RagIndexStatus(
            state="missing",
            index_path=paths.index_path,
            diagnostic="standards RAG cache index.sqlite3 does not exist",
        )
    try:
        size_bytes = paths.index_path.stat().st_size
        conn = _open_readonly(paths.index_path)
    except (OSError, sqlite3.Error) as exc:
        return RagIndexStatus(
            state="corrupt",
            index_path=paths.index_path,
            diagnostic=str(exc),
        )
    try:
        manifest = _verify_index_structure(conn)
        doc_count = int(
            conn.execute("SELECT count(*) FROM standards_docs").fetchone()[0]
        )
        chunk_count = int(
            conn.execute("SELECT count(*) FROM standards_chunks").fetchone()[0]
        )
        fts_count = int(
            conn.execute("SELECT count(*) FROM standards_fts").fetchone()[0]
        )
        matched = int(
            conn.execute(
                "SELECT count(*) FROM standards_docs d JOIN standards_fts ON d.id = standards_fts.rowid"
            ).fetchone()[0]
        )
        if fts_count != doc_count or matched != doc_count:
            return RagIndexStatus(
                state="corrupt",
                index_path=paths.index_path,
                size_bytes=size_bytes,
                diagnostic="standards_fts row count does not match standards_docs",
            )
        vector_ready = manifest.get("vector_ready") == "1"
        model_id = manifest.get("embedding_model") or None
        if (
            expected_fingerprint is not None
            and manifest.get("catalog_fingerprint") != expected_fingerprint
        ):
            return RagIndexStatus(
                state="stale",
                index_path=paths.index_path,
                size_bytes=size_bytes,
                doc_count=doc_count,
                chunk_count=chunk_count,
                vector_ready=vector_ready,
                model_id=model_id,
                diagnostic="catalog fingerprint changed; rebuild cache",
            )
        return RagIndexStatus(
            state="ok",
            index_path=paths.index_path,
            size_bytes=size_bytes,
            doc_count=doc_count,
            chunk_count=chunk_count,
            vector_ready=vector_ready,
            model_id=model_id,
        )
    except (sqlite3.Error, ValueError) as exc:
        return RagIndexStatus(
            state="corrupt",
            index_path=paths.index_path,
            diagnostic=str(exc),
        )
    finally:
        conn.close()
