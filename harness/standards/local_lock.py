"""Local overlay lock and `verify-local` management for `.harness/standards/local/` (ADR 0052)."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness.health.project_files import (
    JSON_READ_ERRORS,
    STANDARDS_INDEX_REL,
    STANDARDS_LOCAL_LOCK_REL,
    relative_path,
)
from harness.json_types import JsonObject

from .config import StandardsConfig, StandardsError
from .index import IndexGenerationResult, generate_index
from .model import (
    KNOWN_OVERRIDE_MODES,
    LOCAL_CATEGORY,
    ResolvedStandard,
    StandardDocument,
    ValidationIssue,
    ValidationReport,
    parse_document_text,
    sort_issues,
)
from .validate import DEFAULT_STANDARDS_DIR, load_and_validate_catalog

LOCAL_LOCK_SCHEMA_VERSION = 1
LOCAL_LOCK_OVERLAY_ID = "standards-local"
LOCAL_LOCK_SOURCE: dict[str, str] = {"type": "project-local"}

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_INLINE_OVERRIDES_RE = re.compile(r"^overrides\s*:\s*\{.*\}(?:\s*#.*)?\r?\n?$")
_BLOCK_OVERRIDES_RE = re.compile(r"^overrides\s*:\s*(?:#.*)?\r?\n?$")
_INLINE_BASE_SHA_RE = re.compile(r'(\bbase_sha256\s*:\s*)(["\']?)([0-9a-fA-F]{64})\2')
_BLOCK_BASE_SHA_RE = re.compile(
    r'^([ \t]+base_sha256\s*:\s*)(["\']?)([0-9a-fA-F]{64})\2(\s*(?:#.*)?\r?\n?)$'
)

_LOCK_REMEDY = (
    "fix validation errors in `.harness/standards.json` or `.harness/standards/` "
    "and re-run `harness standards lock-local`"
)
_VERIFY_REMEDY = (
    "ensure the target standard id has a valid local override under "
    "`.harness/standards/local/` and retry `harness standards verify-local`"
)


@dataclass(frozen=True)
class LocalLockResult:
    """Result of writing `.harness/overlays/standards-local.lock`."""

    lock_path: Path
    payload: JsonObject
    standard_count: int
    report: ValidationReport


@dataclass(frozen=True)
class VerifyLocalResult:
    """Result of updating a local overlay's `base_sha256`, lock, and index."""

    standard_id: str
    local_path: Path
    base_path: Path
    previous_base_sha256: str
    new_base_sha256: str
    lock_path: Path
    index_path: Path
    changed: bool
    lock_result: LocalLockResult
    index_result: IndexGenerationResult


def _repo_rel_path(repo: Path, doc: StandardDocument) -> str:
    try:
        return doc.path.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return f".harness/standards/{doc.rel_path}"


def _atomic_write_text(target: Path, content: str, *, prefix: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=target.parent,
            prefix=prefix,
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
        os.replace(tmp_path, target)
    except BaseException:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def build_local_lock_payload(
    repo: Path, resolved: Sequence[ResolvedStandard]
) -> JsonObject:
    """Build deterministic JSON payload for `.harness/overlays/standards-local.lock`."""
    entries: list[dict[str, object]] = []
    for item in resolved:
        local_doc = item.local_document
        if local_doc is None:
            continue
        entry: dict[str, object] = {
            "id": local_doc.id,
            "path": _repo_rel_path(repo, local_doc),
            "sha256": local_doc.sha256,
        }
        if local_doc.overrides is not None:
            if item.base_document is None:
                raise StandardsError(
                    f"local override {local_doc.rel_path} has no resolved base document",
                    remedy=_LOCK_REMEDY,
                )
            entry["overrides"] = {
                "id": local_doc.overrides.id,
                "mode": local_doc.overrides.mode,
                "base_path": _repo_rel_path(repo, item.base_document),
                "base_sha256": local_doc.overrides.base_sha256,
            }
        entries.append(entry)

    entries.sort(key=lambda row: str(row["path"]))
    return {
        "schema": LOCAL_LOCK_SCHEMA_VERSION,
        "overlay_id": LOCAL_LOCK_OVERLAY_ID,
        "source": dict(LOCAL_LOCK_SOURCE),
        "standards": entries,
    }


def lock_local_standards(
    repo: Path,
    *,
    standards_root: Path | None = None,
    lock_path: Path | None = None,
    config: StandardsConfig | None = None,
) -> LocalLockResult:
    """Validate the standards catalog and atomically write `.harness/overlays/standards-local.lock`."""
    _, resolved, report = load_and_validate_catalog(
        repo, standards_root=standards_root, config=config
    )
    if not report.ok:
        summary = "; ".join(
            f"{issue.code} ({issue.path or '<config>'}): {issue.message}"
            for issue in report.errors
        )
        raise StandardsError(
            f"Cannot write {STANDARDS_LOCAL_LOCK_REL.as_posix()}: {summary}",
            remedy=_LOCK_REMEDY,
        )

    payload = build_local_lock_payload(repo, resolved)
    target_lock = (
        lock_path if lock_path is not None else repo / STANDARDS_LOCAL_LOCK_REL
    )
    content = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    _atomic_write_text(target_lock, content, prefix=".standards-local.lock.")
    standards_list = cast(list[object], payload["standards"])
    return LocalLockResult(
        lock_path=target_lock,
        payload=payload,
        standard_count=len(standards_list),
        report=report,
    )


def _has_local_markdown_files(standards_root: Path) -> bool:
    local_dir = standards_root / LOCAL_CATEGORY
    if not local_dir.is_dir():
        return False
    return any(
        path.is_file() and path.suffix == ".md" for path in local_dir.rglob("*.md")
    )


def _validate_lock_entry_schema(
    entry: object, *, lock_rel: str, index: int
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if not isinstance(entry, dict):
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_local_lock",
                path=lock_rel,
                message=f"standards[{index}] must be a JSON object",
            )
        )
        return issues

    entry_id = entry.get("id")
    entry_path = entry.get("path")
    entry_sha = entry.get("sha256")
    if not isinstance(entry_id, str) or not entry_id:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_local_lock",
                path=lock_rel,
                message=f"standards[{index}].id must be a non-empty string",
            )
        )
    if not isinstance(entry_path, str) or not entry_path:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_local_lock",
                path=lock_rel,
                message=f"standards[{index}].path must be a non-empty relative path",
            )
        )
    else:
        try:
            relative_path(entry_path, label=f"standards[{index}].path")
        except ValueError as exc:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_local_lock",
                    path=lock_rel,
                    message=str(exc),
                )
            )
    if not isinstance(entry_sha, str) or _SHA256_RE.fullmatch(entry_sha) is None:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_local_lock",
                path=lock_rel,
                message=f"standards[{index}].sha256 must be a 64-char lowercase hex digest",
            )
        )

    if "overrides" in entry:
        ov = entry["overrides"]
        if not isinstance(ov, dict):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_local_lock",
                    path=lock_rel,
                    message=f"standards[{index}].overrides must be a JSON object",
                )
            )
            return issues
        if not isinstance(ov.get("id"), str) or not ov.get("id"):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_local_lock",
                    path=lock_rel,
                    message=f"standards[{index}].overrides.id must be a non-empty string",
                )
            )
        if ov.get("mode") not in KNOWN_OVERRIDE_MODES:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_local_lock",
                    path=lock_rel,
                    message=(
                        f"standards[{index}].overrides.mode must be one of: "
                        + ", ".join(KNOWN_OVERRIDE_MODES)
                    ),
                )
            )
        base_path = ov.get("base_path")
        if not isinstance(base_path, str) or not base_path:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_local_lock",
                    path=lock_rel,
                    message=f"standards[{index}].overrides.base_path must be a non-empty string",
                )
            )
        else:
            try:
                relative_path(
                    base_path, label=f"standards[{index}].overrides.base_path"
                )
            except ValueError as exc:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="invalid_local_lock",
                        path=lock_rel,
                        message=str(exc),
                    )
                )
        base_sha = ov.get("base_sha256")
        if not isinstance(base_sha, str) or _SHA256_RE.fullmatch(base_sha) is None:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_local_lock",
                    path=lock_rel,
                    message=(
                        f"standards[{index}].overrides.base_sha256 must be a "
                        "64-char lowercase hex digest"
                    ),
                )
            )
    return issues


def validate_local_lock(
    repo: Path,
    resolved: Sequence[ResolvedStandard],
    *,
    standards_root: Path | None = None,
    lock_path: Path | None = None,
) -> tuple[ValidationIssue, ...]:
    """Read-only check of `.harness/overlays/standards-local.lock` against resolved local docs."""
    root = (
        standards_root if standards_root is not None else repo / DEFAULT_STANDARDS_DIR
    )
    target_lock = (
        lock_path if lock_path is not None else repo / STANDARDS_LOCAL_LOCK_REL
    )
    lock_rel = STANDARDS_LOCAL_LOCK_REL.as_posix()
    hint = f"harness standards lock-local {repo}"

    expected_payload = build_local_lock_payload(repo, resolved)
    expected_entries = cast(list[dict[str, object]], expected_payload["standards"])
    has_local = bool(expected_entries) or _has_local_markdown_files(root)

    if not target_lock.exists():
        if not has_local:
            return ()
        return (
            ValidationIssue(
                severity="error",
                code="missing_local_lock",
                path=lock_rel,
                hint=hint,
                message=(
                    f"local standards exist under .harness/standards/local/, "
                    f"but {lock_rel} is missing"
                ),
            ),
        )

    if not target_lock.is_file():
        return (
            ValidationIssue(
                severity="error",
                code="invalid_local_lock",
                path=lock_rel,
                hint=hint,
                message=f"{lock_rel} must be a regular file",
            ),
        )

    try:
        raw: object = json.loads(target_lock.read_text(encoding="utf-8"))
    except JSON_READ_ERRORS as exc:
        return (
            ValidationIssue(
                severity="error",
                code="invalid_local_lock",
                path=lock_rel,
                hint=hint,
                message=f"cannot read {lock_rel}: {exc}",
            ),
        )

    if not isinstance(raw, dict):
        return (
            ValidationIssue(
                severity="error",
                code="invalid_local_lock",
                path=lock_rel,
                hint=hint,
                message=f"{lock_rel} must contain a JSON object",
            ),
        )

    issues: list[ValidationIssue] = []
    if raw.get("schema") != LOCAL_LOCK_SCHEMA_VERSION:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_local_lock",
                path=lock_rel,
                hint=hint,
                message=f"{lock_rel} schema must be {LOCAL_LOCK_SCHEMA_VERSION}",
            )
        )
    if raw.get("overlay_id") != LOCAL_LOCK_OVERLAY_ID:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_local_lock",
                path=lock_rel,
                hint=hint,
                message=f"{lock_rel} overlay_id must be {LOCAL_LOCK_OVERLAY_ID!r}",
            )
        )
    if raw.get("source") != LOCAL_LOCK_SOURCE:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_local_lock",
                path=lock_rel,
                hint=hint,
                message=f"{lock_rel} source must be {LOCAL_LOCK_SOURCE!r}",
            )
        )
    standards_raw = raw.get("standards")
    if not isinstance(standards_raw, list):
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_local_lock",
                path=lock_rel,
                hint=hint,
                message=f"{lock_rel} standards must be a list",
            )
        )
        return sort_issues(issues)

    for index, entry in enumerate(standards_raw):
        issues.extend(
            _validate_lock_entry_schema(entry, lock_rel=lock_rel, index=index)
        )

    if issues:
        return sort_issues(issues)

    actual_by_path = {
        str(entry["path"]): entry
        for entry in cast(list[dict[str, object]], standards_raw)
    }
    if len(actual_by_path) != len(standards_raw):
        return (
            ValidationIssue(
                severity="error",
                code="invalid_local_lock",
                path=lock_rel,
                hint=hint,
                message=f"{lock_rel} contains duplicate standard paths",
            ),
        )
    expected_by_path = {str(entry["path"]): entry for entry in expected_entries}

    for path_key in sorted(set(expected_by_path) - set(actual_by_path)):
        issues.append(
            ValidationIssue(
                severity="error",
                code="local_lock_drift",
                path=path_key,
                standard_id=str(expected_by_path[path_key]["id"]),
                hint=hint,
                message=f"local standard {path_key} is not recorded in {lock_rel}",
            )
        )
    for path_key in sorted(set(actual_by_path) - set(expected_by_path)):
        issues.append(
            ValidationIssue(
                severity="error",
                code="local_lock_drift",
                path=path_key,
                standard_id=str(actual_by_path[path_key]["id"]),
                hint=hint,
                message=f"locked local standard {path_key} is missing on disk",
            )
        )
    for path_key in sorted(set(expected_by_path) & set(actual_by_path)):
        if actual_by_path[path_key] != expected_by_path[path_key]:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="local_lock_drift",
                    path=path_key,
                    standard_id=str(expected_by_path[path_key]["id"]),
                    hint=hint,
                    message=f"local standard {path_key} differs from {lock_rel}",
                )
            )
    return sort_issues(issues)


def _replace_frontmatter_base_sha256(raw_text: str, new_sha: str) -> str:
    lines = raw_text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise StandardsError(
            "cannot update base_sha256: local standard does not start with YAML frontmatter",
            remedy=_VERIFY_REMEDY,
        )

    close_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            close_idx = idx
            break
    if close_idx is None:
        raise StandardsError(
            "cannot update base_sha256: YAML frontmatter closing delimiter is missing",
            remedy=_VERIFY_REMEDY,
        )

    replacements = 0
    in_overrides_block = False
    updated = list(lines)

    for idx in range(1, close_idx):
        line = lines[idx]
        if _INLINE_OVERRIDES_RE.match(line):
            new_line, count = _INLINE_BASE_SHA_RE.subn(
                rf"\g<1>\g<2>{new_sha}\g<2>", line
            )
            if count:
                updated[idx] = new_line
                replacements += count
            in_overrides_block = False
            continue
        if _BLOCK_OVERRIDES_RE.match(line):
            in_overrides_block = True
            continue
        if in_overrides_block:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if not line.startswith((" ", "\t")):
                in_overrides_block = False
                continue
            match = _BLOCK_BASE_SHA_RE.match(line)
            if match is not None:
                updated[idx] = (
                    f"{match.group(1)}{match.group(2)}{new_sha}"
                    f"{match.group(2)}{match.group(4)}"
                )
                replacements += 1

    if replacements != 1:
        raise StandardsError(
            f"expected exactly 1 overrides.base_sha256 entry in frontmatter, found {replacements}",
            remedy=_VERIFY_REMEDY,
        )
    return "".join(updated)


def verify_local_standard(
    repo: Path,
    standard_id: str,
    *,
    standards_root: Path | None = None,
    lock_path: Path | None = None,
    index_path: Path | None = None,
    config: StandardsConfig | None = None,
) -> VerifyLocalResult:
    """Update a local overlay's `base_sha256`, rewrite local lock, and regenerate `INDEX.md`."""
    effective_config, resolved, report = load_and_validate_catalog(
        repo, standards_root=standards_root, config=config
    )
    if not report.ok:
        summary = "; ".join(
            f"{issue.code} ({issue.path or '<config>'}): {issue.message}"
            for issue in report.errors
        )
        raise StandardsError(
            f"Cannot verify local standard {standard_id!r}: {summary}",
            remedy=_VERIFY_REMEDY,
        )

    target: ResolvedStandard | None = None
    for item in resolved:
        if item.local_document is None or item.local_document.overrides is None:
            continue
        if item.id == standard_id or item.local_document.id == standard_id:
            target = item
            break

    if (
        target is None
        or target.local_document is None
        or target.local_document.overrides is None
        or target.base_document is None
    ):
        raise StandardsError(
            f"No local override found for standard {standard_id!r}",
            remedy=_VERIFY_REMEDY,
        )

    local_doc = target.local_document
    local_override = local_doc.overrides
    assert local_override is not None
    base_doc = target.base_document
    previous_sha = local_override.base_sha256
    new_sha = base_doc.sha256

    updated_text = _replace_frontmatter_base_sha256(local_doc.raw_text, new_sha)
    parsed_doc, parse_issues = parse_document_text(
        updated_text.encode("utf-8"),
        path=local_doc.path,
        rel_path=local_doc.rel_path,
        category=local_doc.category,
        config=effective_config,
    )
    parse_errors = [issue for issue in parse_issues if issue.severity == "error"]
    if (
        parsed_doc is None
        or parse_errors
        or parsed_doc.overrides is None
        or parsed_doc.overrides.base_sha256 != new_sha
    ):
        raise StandardsError(
            f"Updated frontmatter for {local_doc.rel_path} failed validation",
            remedy=_VERIFY_REMEDY,
        )

    changed = updated_text != local_doc.raw_text
    if changed:
        _atomic_write_text(local_doc.path, updated_text, prefix=".verify-local.")

    lock_result = lock_local_standards(
        repo,
        standards_root=standards_root,
        lock_path=lock_path,
        config=effective_config,
    )
    index_result = generate_index(
        repo,
        standards_root=standards_root,
        index_path=index_path
        if index_path is not None
        else (None if standards_root is not None else repo / STANDARDS_INDEX_REL),
        config=effective_config,
    )
    return VerifyLocalResult(
        standard_id=target.id,
        local_path=local_doc.path,
        base_path=base_doc.path,
        previous_base_sha256=previous_sha,
        new_base_sha256=new_sha,
        lock_path=lock_result.lock_path,
        index_path=index_result.index_path,
        changed=changed,
        lock_result=lock_result,
        index_result=index_result,
    )
