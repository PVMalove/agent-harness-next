"""Catalog and single-document validator for the normative standards library (ADR 0052)."""

from __future__ import annotations

from pathlib import Path

from harness.health.project_files import STANDARDS_CONFIG_REL

from .config import (
    StandardsConfig,
    default_config,
    load_raw_config,
    parse_config,
)
from .model import (
    BASE_MAX_LINES,
    ResolvedStandard,
    StandardDocument,
    ValidationIssue,
    ValidationReport,
    discover_standard_files,
    parse_document_file,
    sort_issues,
)
from .resolver import resolve_standards, validate_extend_body

DEFAULT_STANDARDS_DIR = Path(".harness/standards")


def _dedupe_and_sort(issues: list[ValidationIssue]) -> tuple[ValidationIssue, ...]:
    unique = list(dict.fromkeys(issues))
    return sort_issues(unique)


def validate_document_file(
    path: Path,
    *,
    config: StandardsConfig | None = None,
    standards_root: Path | None = None,
) -> ValidationReport:
    """Validate a single standard markdown file independently of a full catalog."""
    effective_config = config or default_config()
    doc, issues = parse_document_file(
        path, standards_root=standards_root, config=effective_config
    )
    if doc is not None:
        if doc.overrides is not None and not doc.is_local:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="override_not_local",
                    path=doc.rel_path,
                    standard_id=doc.id,
                    message=(
                        "frontmatter 'overrides' is only allowed for documents "
                        "under .harness/standards/local/"
                    ),
                )
            )
        if doc.overrides is not None and doc.overrides.mode == "extend":
            issues.extend(validate_extend_body(doc))
        elif doc.line_count > BASE_MAX_LINES:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="base_line_limit_exceeded",
                    path=doc.rel_path,
                    standard_id=doc.id,
                    message=(
                        f"standard document has {doc.line_count} lines, exceeding "
                        f"maximum {BASE_MAX_LINES}"
                    ),
                )
            )

        own_ids = {doc.id}
        if doc.overrides is not None:
            own_ids.add(doc.overrides.id)
        for field_name, refs in (
            ("implements", doc.implements),
            ("related", doc.related),
        ):
            for ref in refs:
                if ref in own_ids:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="broken_reference",
                            path=doc.rel_path,
                            standard_id=doc.id,
                            message=f"{field_name} must not self-reference {ref!r}",
                        )
                    )
    return ValidationReport(issues=_dedupe_and_sort(issues))


def load_and_validate_catalog(
    repo: Path,
    *,
    standards_root: Path | None = None,
    config: StandardsConfig | None = None,
) -> tuple[StandardsConfig, tuple[ResolvedStandard, ...], ValidationReport]:
    """Load config, discover and validate all standards, and resolve local overlays."""
    issues: list[ValidationIssue] = []

    if config is not None:
        effective_config = config
    else:
        raw_config, config_problems = load_raw_config(repo)
        if config_problems:
            for problem in config_problems:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="invalid_config",
                        path=STANDARDS_CONFIG_REL.as_posix(),
                        message=problem,
                    )
                )
            return (
                default_config(),
                (),
                ValidationReport(issues=_dedupe_and_sort(issues)),
            )
        effective_config = (
            default_config() if raw_config is None else parse_config(raw_config)
        )

    root = (
        standards_root if standards_root is not None else repo / DEFAULT_STANDARDS_DIR
    )
    files, discovery_issues = discover_standard_files(root)
    issues.extend(discovery_issues)

    parsed_docs: list[StandardDocument] = []
    for file_path in files:
        doc, doc_issues = parse_document_file(
            file_path, standards_root=root, config=effective_config
        )
        issues.extend(doc_issues)
        if doc is None:
            continue
        if (
            doc.overrides is None or doc.overrides.mode != "extend"
        ) and doc.line_count > BASE_MAX_LINES:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="base_line_limit_exceeded",
                    path=doc.rel_path,
                    standard_id=doc.id,
                    message=(
                        f"standard document has {doc.line_count} lines, exceeding "
                        f"maximum {BASE_MAX_LINES}"
                    ),
                )
            )
        parsed_docs.append(doc)

    resolution = resolve_standards(parsed_docs)
    issues.extend(resolution.issues)

    known_ids = {
        doc.id for doc in parsed_docs if not doc.is_local or doc.overrides is None
    }
    for doc in parsed_docs:
        own_ids = {doc.id}
        if doc.overrides is not None:
            own_ids.add(doc.overrides.id)
        for field_name, refs in (
            ("implements", doc.implements),
            ("related", doc.related),
        ):
            for ref in refs:
                if ref in own_ids:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="broken_reference",
                            path=doc.rel_path,
                            standard_id=doc.id,
                            message=f"{field_name} must not self-reference {ref!r}",
                        )
                    )
                elif ref not in known_ids:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="broken_reference",
                            path=doc.rel_path,
                            standard_id=doc.id,
                            message=(
                                f"{field_name} references unknown standard id {ref!r}"
                            ),
                        )
                    )

    return (
        effective_config,
        resolution.resolved,
        ValidationReport(issues=_dedupe_and_sort(issues)),
    )


def validate_standards(
    repo: Path,
    *,
    standards_root: Path | None = None,
    config: StandardsConfig | None = None,
) -> ValidationReport:
    """Validate `.harness/standards.json` and every standard document under `standards_root`."""
    _, _, report = load_and_validate_catalog(
        repo, standards_root=standards_root, config=config
    )
    return report
