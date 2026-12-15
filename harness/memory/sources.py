"""Bounded local ingestion after explicit type and path authorization."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
from collections.abc import Collection
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .adapters import (
    STATE,
    classify,
    project_json,
    sanitized,
    selected_generation,
    selected_ledger,
)
from .policy import Policy

MAX_SOURCE_BYTES = 1024 * 1024
MAX_SOURCES = 1000
MAX_ENTRIES = 10000
SNAPSHOT = ".harness/.sandboxes/memory/snapshot"
EXCLUDED = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "vendor",
    "dist",
    "build",
    "logs",
    "qa-artifacts",
    "cache",
}
STATE_SOURCE_TYPES = {"ledger", "qa_finding", "completion_report"}
# Records of these types have no file form once the runtime store is the authority.
RUNTIME_STORE_SOURCE_TYPES = {"ledger", "qa_finding"}


@dataclass(frozen=True)
class Source:
    """Sanitized cache document with original-byte provenance."""

    source_type: str
    title: str
    status: str
    date: str
    superseded_by: str
    path: str
    source_hash: str
    body: str


def source_type(path: str) -> str:
    """Classify reserved namespaces before generic Markdown."""
    return classify(path)


def snapshot_manifest(repo: Path) -> bytes:
    """Read one bounded selector; absence denotes an unsynchronized corpus."""
    try:
        return raw_bytes(repo, SNAPSHOT + "/manifest.json")
    except FileNotFoundError:
        return b""


def snapshot_enabled(policy: Policy) -> bool:
    """Do not open the reserved snapshot without both type and path grants."""
    return policy.active and any(
        source in policy.source_types and snapshot_kind_allowed(kind, policy)
        for kind, source in (
            ("ticket", "task_archive"),
            ("pull_request", "task_archive"),
            ("completion_report", "completion_report"),
        )
    )


def snapshot_kind_allowed(kind: str, policy: Policy) -> bool:
    """Permit broad globs or constrained identities; final record paths are rechecked."""
    if matches(f"{SNAPSHOT}/records/{kind}-1-{'a' * 64}.json", policy.allow_paths):
        return True
    for pattern in policy.allow_paths:
        directory, _, filename = pattern.rpartition("/")
        if matches(SNAPSHOT + "/records", (directory,)) and re.fullmatch(
            rf"{kind}-[0-9*?\[\]!-]+-[a-f0-9*?\[\]!-]+\.json", filename
        ):
            return True
    return False


def snapshot_paths(repo: Path) -> list[str]:
    """Only explicitly selected immutable records belong to the snapshot corpus."""
    raw = snapshot_manifest(repo)
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise ValueError("memory snapshot manifest is invalid") from None
    if (
        not isinstance(value, dict)
        or set(value) != {"version", "records"}
        or type(value["version"]) is not int
        or value["version"] != 1
        or not isinstance(value["records"], list)
        or len(value["records"]) > MAX_SOURCES
        or any(
            not isinstance(path, str)
            or not classify(path)
            or not path.startswith(SNAPSHOT + "/records/")
            for path in value["records"]
        )
    ):
        raise ValueError("memory snapshot manifest is invalid")
    for path in value["records"]:
        safe_source(repo, path)
    return sorted(set(value["records"]))


def safe_source(repo: Path, relative: str) -> Path:
    """Reject traversal and symlink components before touching contents."""
    if Path(relative).is_absolute() or any(
        p in {".", ".."} for p in relative.split("/")
    ):
        raise ValueError("memory source escaped project")
    path = repo
    for part in Path(relative).parts:
        path = path / part
        if path.is_symlink():
            raise ValueError("memory source must not be a symlink")
    if not path.resolve().is_relative_to(repo.resolve()):
        raise ValueError("memory source escaped project")
    return path


def raw_bytes(repo: Path, relative: str) -> bytes:
    """Read bounded original bytes for parsing and content-hash provenance."""
    with safe_source(repo, relative).open("rb") as stream:
        raw = stream.read(MAX_SOURCE_BYTES + 1)
    if len(raw) > MAX_SOURCE_BYTES:
        raise ValueError("memory source exceeds 1 MiB")
    return raw


def metadata(text: str, names: str, default: str) -> str:
    """Explicit line fields take priority over named sections; never infer prose."""
    match = re.search(
        rf"(?im)^\s*(?:\*\*)?(?:{names})(?:\*\*)?\s*:\s*([^\n]+?)\s*$", text
    )
    if not match:
        match = re.search(rf"(?im)^##\s+(?:{names})\s*\n\s*([^\n]+)", text)
    return match.group(1).strip().strip("*\"'") if match else default


def read_source(
    repo: Path,
    relative: str,
    policy: Policy,
    *,
    raw: bytes | None = None,
    known_snapshot_paths: Collection[str] | None = None,
) -> Source | None:
    """Project and sanitize an authorized source before retaining any text."""
    kind = classify(relative)
    remote = relative.startswith(SNAPSHOT + "/records/")
    completion = kind == "qa_finding" and "completion_report" in policy.source_types
    if (kind not in policy.source_types and not completion) or not matches(
        relative, policy.allow_paths
    ):
        return None
    if not safe_source(repo, relative).is_file():
        return None
    raw = raw_bytes(repo, relative) if raw is None else raw
    if remote:
        allowed_snapshot = (
            known_snapshot_paths
            if known_snapshot_paths is not None
            else snapshot_paths(repo)
        )
        if relative not in allowed_snapshot:
            return None
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise ValueError("memory snapshot record is invalid") from None
        if (
            not isinstance(value, dict)
            or set(value) != {"record_kind", "title", "status", "date", "body"}
            or not all(isinstance(item, str) for item in value.values())
            or value["record_kind"]
            not in {"ticket", "pull_request", "completion_report"}
            or (kind == "completion_report")
            != (value["record_kind"] == "completion_report")
        ):
            raise ValueError("memory snapshot record is invalid")
        title, status, date, text = (
            value[key] for key in ("title", "status", "date", "body")
        )
        superseded = ""
    elif kind in STATE_SOURCE_TYPES:
        projection = None
        if completion:
            projection = project_json(
                raw, "completion_report", include_qa="qa_finding" in policy.source_types
            )
            if projection is not None:
                kind = "completion_report"
        if projection is None and kind in policy.source_types:
            projection = project_json(raw, kind)
        if projection is None:
            return None
        title, status, date, superseded, text = projection
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("memory source must be UTF-8") from None
        status = metadata(text, "status|статус", "unknown")
        date = metadata(text, "date|дата", "unknown")
        superseded = metadata(text, "superseded[-_]by|заменён на|заменен на", "")
        match = re.search(r"(?m)^#\s+(.+?)\s*$", text)
        title = match.group(1) if match else "untitled"
    if status.lower() in {"superseded", "заменён", "заменен"} or re.match(
        r"superseded\s+by\s+\S+", status, flags=re.IGNORECASE
    ):
        return None

    def sanitize(value: str) -> str:
        return sanitized(
            value, policy, apply_baseline=kind in STATE_SOURCE_TYPES or remote
        )

    # Identity must remain a usable pointer; deny a path that sanitization would alter.
    if sanitized(relative, policy) != relative:
        raise ValueError("memory source path cannot be safely retained")
    return Source(
        kind,
        sanitize(title),
        sanitize(status).lower().replace("[redacted]", "[REDACTED]"),
        sanitize(date),
        sanitize(superseded),
        relative,
        hashlib.sha256(raw).hexdigest(),
        sanitize(text),
    )


@lru_cache(maxsize=4096)
def matches(relative: str, patterns: tuple[str, ...]) -> bool:
    """Match POSIX glob components, allowing ** to consume zero or more directories."""
    parts = tuple(relative.split("/"))
    parts_len = len(parts)

    def match_pattern(pattern_parts: tuple[str, ...]) -> bool:
        pattern_len = len(pattern_parts)
        memo: dict[tuple[int, int], bool] = {}

        def step(item_idx: int, pat_idx: int) -> bool:
            key = (item_idx, pat_idx)
            cached = memo.get(key)
            if cached is not None:
                return cached
            if pat_idx == pattern_len:
                result = item_idx == parts_len
            elif pattern_parts[pat_idx] == "**":
                result = step(item_idx, pat_idx + 1) or (
                    item_idx < parts_len and step(item_idx + 1, pat_idx)
                )
            else:
                result = (
                    item_idx < parts_len
                    and fnmatch.fnmatchcase(parts[item_idx], pattern_parts[pat_idx])
                    and step(item_idx + 1, pat_idx + 1)
                )
            memo[key] = result
            return result

        return step(0, 0)

    return any(match_pattern(tuple(pattern.split("/"))) for pattern in patterns)


def skipped_source_types(repo: Path, policy: Policy) -> list[str]:
    """Selected source types that the runtime store keeps in runtime.db, out of the corpus.

    Validates the selector exactly when a build of this policy would read it.
    """
    if not (policy.active and STATE_SOURCE_TYPES & set(policy.source_types)):
        return []
    if not selected_ledger(repo)[1]:
        return []
    return sorted(RUNTIME_STORE_SOURCE_TYPES & set(policy.source_types))


def allowed_paths(repo: Path, policy: Policy) -> list[str]:
    """Bound discovery before parsing, restricted to selected authorized namespaces."""
    if not policy.active:
        return []
    generation = (
        selected_generation(repo)
        if policy.active and STATE_SOURCE_TYPES & set(policy.source_types)
        else ""
    )
    paths: set[str] = {
        path
        for path in (snapshot_paths(repo) if snapshot_enabled(policy) else [])
        if classify(path) in policy.source_types and matches(path, policy.allow_paths)
    }
    visited: set[str] = set()

    def walk(path: Path) -> None:
        relative = path.relative_to(repo).as_posix()
        if relative in visited:
            return
        visited.add(relative)
        if len(visited) > MAX_ENTRIES:
            raise ValueError("memory traversal exceeds 10000 entries")
        if path.is_symlink():
            raise ValueError("memory source must not be a symlink")
        if path.is_dir():
            # The repository root itself is walked for a pattern without a literal prefix.
            if path != repo and path.name in EXCLUDED:
                return
            if relative == ".harness" or relative.startswith(".harness/"):
                if relative.startswith(SNAPSHOT):
                    return
                if not generation or not (
                    generation.startswith(relative + "/")
                    or relative == generation
                    or relative.startswith(generation + "/")
                ):
                    return
                if relative.startswith(generation + "/") and path.name not in {
                    "reports",
                    "batches",
                    "dispatches",
                    "dispatch-status",
                }:
                    return
            for child in sorted(path.iterdir()):
                walk(child)
        elif matches(relative, policy.allow_paths) and (
            classify(relative) in policy.source_types
            or classify(relative) == "qa_finding"
            and "completion_report" in policy.source_types
        ):
            if relative.startswith(STATE + "/") and not relative.startswith(
                generation + "/"
            ):
                return
            if sanitized(relative, policy) != relative:
                raise ValueError("memory source path cannot be safely retained")
            paths.add(relative)
            if len(paths) > MAX_SOURCES:
                raise ValueError("memory source count exceeds 1000")

    for pattern in policy.allow_paths:
        prefix = []
        for part in pattern.split("/"):
            if any(c in part for c in "*?["):
                break
            prefix.append(part)
        start = repo.joinpath(*prefix)
        if prefix:
            # A pattern such as `*.md` or `**/*.md` starts at the root, which needs no check.
            safe_source(repo, "/".join(prefix))
        if start.exists():
            walk(start)
    if generation and selected_generation(repo) != generation:
        raise ValueError("memory ledger generation changed during discovery; retry")
    return sorted(paths)


def collect_sources(repo: Path, policy: Policy) -> list[Source]:
    """Read only the bounded, explicitly authorized corpus."""
    documents = []
    snapshot = snapshot_manifest(repo) if snapshot_enabled(policy) else b""
    known_snapshot: frozenset[str] = (
        frozenset(snapshot_paths(repo)) if snapshot else frozenset()
    )
    generation = (
        selected_generation(repo)
        if policy.active and STATE_SOURCE_TYPES & set(policy.source_types)
        else ""
    )
    for relative in allowed_paths(repo, policy):
        document = read_source(
            repo, relative, policy, known_snapshot_paths=known_snapshot
        )
        if document is not None:
            documents.append(document)
    if generation and selected_generation(repo) != generation:
        raise ValueError("memory ledger generation changed during ingestion; retry")
    if snapshot_enabled(policy) and snapshot_manifest(repo) != snapshot:
        raise ValueError("memory snapshot changed during ingestion; retry")
    return documents
