"""Deterministic resolver for replace and sectional-extend standard overlays (ADR 0052)."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

from .model import (
    ADR_REF_RE,
    ALLOWED_EXTEND_SECTIONS,
    BASE_MAX_LINES,
    EXTEND_COMBINED_MAX_LINES,
    LOCAL_PRIORITY_MARKER,
    ResolvedStandard,
    StandardDocument,
    ValidationIssue,
    parse_h2_sections,
    sort_issues,
)


@dataclass(frozen=True)
class ResolutionResult:
    """Output of resolving supplied standards together with local overrides."""

    resolved: tuple[ResolvedStandard, ...]
    issues: tuple[ValidationIssue, ...]

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        """Return all error-severity issues collected during resolution."""
        return tuple(issue for issue in self.issues if issue.severity == "error")

    @property
    def warnings(self) -> tuple[ValidationIssue, ...]:
        """Return all warning-severity issues collected during resolution."""
        return tuple(issue for issue in self.issues if issue.severity == "warning")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_extend_body(doc: StandardDocument) -> list[ValidationIssue]:
    """Validate typed H2 sections and ADR references for an `extend` overlay body."""
    issues: list[ValidationIssue] = []
    parsed = parse_h2_sections(doc.body)

    if parsed.stray_lines:
        first_line_no, _ = parsed.stray_lines[0]
        issues.append(
            ValidationIssue(
                severity="error",
                code="extend_stray_text",
                path=doc.rel_path,
                standard_id=doc.id,
                message=(
                    f"extend body contains text outside allowed H2 sections "
                    f"(line {first_line_no})"
                ),
            )
        )

    if not parsed.sections:
        issues.append(
            ValidationIssue(
                severity="error",
                code="extend_missing_sections",
                path=doc.rel_path,
                standard_id=doc.id,
                message=(
                    "extend overlay must contain at least one typed H2 section from: "
                    + ", ".join(ALLOWED_EXTEND_SECTIONS)
                ),
            )
        )
        return issues

    allowed = frozenset(ALLOWED_EXTEND_SECTIONS)
    seen_headings: set[str] = set()
    for section in parsed.sections:
        if section.heading not in allowed:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="disallowed_extend_section",
                    path=doc.rel_path,
                    standard_id=doc.id,
                    message=(
                        f"H2 section {section.heading!r} is not allowed in extend mode; "
                        f"expected one of: {', '.join(ALLOWED_EXTEND_SECTIONS)}"
                    ),
                )
            )
            continue
        if section.heading in seen_headings:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="duplicate_extend_section",
                    path=doc.rel_path,
                    standard_id=doc.id,
                    message=f"duplicate H2 section {section.heading!r} in extend overlay",
                )
            )
            continue
        seen_headings.add(section.heading)
        if not section.body.strip():
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="extend_empty_section",
                    path=doc.rel_path,
                    standard_id=doc.id,
                    message=f"H2 section {section.heading!r} in extend overlay must not be empty",
                )
            )
            continue
        if section.heading == "Exceptions" and ADR_REF_RE.search(section.body) is None:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="exception_missing_adr",
                    path=doc.rel_path,
                    standard_id=doc.id,
                    message=(
                        "H2 section 'Exceptions' must reference a project ADR "
                        "(e.g. ADR-0001 or docs/adr/0001-...md)"
                    ),
                )
            )
    return issues


def _build_replace_markdown(local: StandardDocument) -> str:
    content = local.raw_text
    if content and not content.endswith("\n"):
        content += "\n"
    return f"{LOCAL_PRIORITY_MARKER}\n{content}"


def _build_extend_markdown(base: StandardDocument, local: StandardDocument) -> str:
    base_part = base.raw_text.rstrip("\n")
    local_body = local.body.lstrip("\n").rstrip("\n")
    return f"{base_part}\n\n{LOCAL_PRIORITY_MARKER}\n{local_body}\n"


def _resolve_single_overlay(
    base: StandardDocument, local: StandardDocument
) -> tuple[ResolvedStandard | None, list[ValidationIssue]]:
    assert local.overrides is not None
    issues: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []

    stale = local.overrides.base_sha256 != base.sha256
    if stale:
        warning = ValidationIssue(
            severity="warning",
            code="stale_extension",
            path=local.rel_path,
            standard_id=base.id,
            hint=f"harness standards verify-local {base.id}",
            message=(
                f"local {local.overrides.mode} overlay for {base.id!r} targets "
                f"base_sha256 {local.overrides.base_sha256[:12]}, but supplied base "
                f"is {base.sha256[:12]}"
            ),
        )
        warnings.append(warning)
        issues.append(warning)

    if local.overrides.mode == "replace":
        if local.line_count > BASE_MAX_LINES:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="base_line_limit_exceeded",
                    path=local.rel_path,
                    standard_id=base.id,
                    message=(
                        f"replace overlay has {local.line_count} lines, exceeding "
                        f"maximum {BASE_MAX_LINES}"
                    ),
                )
            )
            return None, issues

        effective_markdown = _build_replace_markdown(local)
        return (
            ResolvedStandard(
                id=base.id,
                title=local.title,
                audience=local.audience,
                languages=local.languages,
                technologies=local.technologies,
                tier=local.tier,
                maturity=local.maturity,
                evidence=local.evidence,
                implements=local.implements,
                related=local.related,
                source_kind="local-replace",
                base_document=base,
                local_document=local,
                stale=stale,
                effective_markdown=effective_markdown,
                effective_sha256=_sha256_text(effective_markdown),
                effective_line_count=local.line_count,
                warnings=tuple(warnings),
            ),
            issues,
        )

    # mode == "extend"
    body_errors = validate_extend_body(local)
    issues.extend(body_errors)

    combined_lines = base.line_count + local.body_line_count
    if combined_lines > EXTEND_COMBINED_MAX_LINES:
        issues.append(
            ValidationIssue(
                severity="error",
                code="extend_line_limit_exceeded",
                path=local.rel_path,
                standard_id=base.id,
                message=(
                    f"combined base ({base.line_count}) + extend body "
                    f"({local.body_line_count}) = {combined_lines} lines, exceeding "
                    f"maximum {EXTEND_COMBINED_MAX_LINES}"
                ),
            )
        )

    explicit = local.explicit_fields
    title = local.title if "title" in explicit else base.title
    audience = local.audience if "audience" in explicit else base.audience
    languages = local.languages if "languages" in explicit else base.languages
    technologies = (
        local.technologies if "technologies" in explicit else base.technologies
    )
    tier = local.tier if "tier" in explicit else base.tier
    maturity = local.maturity if "maturity" in explicit else base.maturity
    evidence = local.evidence if "evidence" in explicit else base.evidence
    implements = local.implements if "implements" in explicit else base.implements
    related = local.related if "related" in explicit else base.related

    if maturity in {"reference", "example"} and not evidence:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_evidence",
                path=local.rel_path,
                standard_id=base.id,
                message=(
                    f"effective maturity {maturity!r} after extend requires at least "
                    "one valid evidence entry"
                ),
            )
        )

    if any(item.severity == "error" for item in issues):
        return None, issues

    effective_markdown = _build_extend_markdown(base, local)
    return (
        ResolvedStandard(
            id=base.id,
            title=title,
            audience=audience,
            languages=languages,
            technologies=technologies,
            tier=tier,
            maturity=maturity,
            evidence=evidence,
            implements=implements,
            related=related,
            source_kind="local-extend",
            base_document=base,
            local_document=local,
            stale=stale,
            effective_markdown=effective_markdown,
            effective_sha256=_sha256_text(effective_markdown),
            effective_line_count=combined_lines,
            warnings=tuple(warnings),
        ),
        issues,
    )


def resolve_standards(documents: Sequence[StandardDocument]) -> ResolutionResult:
    """Resolve supplied and local standard documents into effective standards."""
    issues: list[ValidationIssue] = []

    supplied_by_id: dict[str, StandardDocument] = {}
    local_docs: list[StandardDocument] = []
    seen_local_ids: dict[str, StandardDocument] = {}

    for doc in sorted(documents, key=lambda item: (item.rel_path, item.id)):
        if not doc.is_local:
            if doc.overrides is not None:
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
            if doc.id in supplied_by_id:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="duplicate_id",
                        path=doc.rel_path,
                        standard_id=doc.id,
                        message=(
                            f"duplicate standard id {doc.id!r} (already defined in "
                            f"{supplied_by_id[doc.id].rel_path})"
                        ),
                    )
                )
            else:
                supplied_by_id[doc.id] = doc
        else:
            if doc.id in seen_local_ids:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="duplicate_id",
                        path=doc.rel_path,
                        standard_id=doc.id,
                        message=(
                            f"duplicate local standard id {doc.id!r} (already defined in "
                            f"{seen_local_ids[doc.id].rel_path})"
                        ),
                    )
                )
            else:
                seen_local_ids[doc.id] = doc
                local_docs.append(doc)

    overrides_by_target: dict[str, StandardDocument] = {}
    standalone_locals: list[StandardDocument] = []

    for doc in local_docs:
        if doc.overrides is None:
            if doc.id in supplied_by_id:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="duplicate_id",
                        path=doc.rel_path,
                        standard_id=doc.id,
                        message=(
                            f"local standard id {doc.id!r} collides with supplied standard "
                            f"{supplied_by_id[doc.id].rel_path}; declare 'overrides' to "
                            "replace or extend it"
                        ),
                    )
                )
                continue
            standalone_locals.append(doc)
            continue

        target_id = doc.overrides.id
        if doc.id != target_id and doc.id in supplied_by_id:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="duplicate_id",
                    path=doc.rel_path,
                    standard_id=doc.id,
                    message=(
                        f"local overlay id {doc.id!r} collides with supplied standard "
                        f"{supplied_by_id[doc.id].rel_path}"
                    ),
                )
            )
            continue
        if target_id not in supplied_by_id:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="orphan_override",
                    path=doc.rel_path,
                    standard_id=doc.id,
                    message=(
                        f"local override targets unknown supplied standard {target_id!r}"
                    ),
                )
            )
            continue
        if target_id in overrides_by_target:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="duplicate_id",
                    path=doc.rel_path,
                    standard_id=target_id,
                    message=(
                        f"multiple local overrides target standard {target_id!r} "
                        f"(already overridden by {overrides_by_target[target_id].rel_path})"
                    ),
                )
            )
            continue
        overrides_by_target[target_id] = doc

    resolved_list: list[ResolvedStandard] = []

    for base_id in sorted(supplied_by_id):
        base_doc = supplied_by_id[base_id]
        local_override = overrides_by_target.get(base_id)
        if local_override is None:
            resolved_list.append(
                ResolvedStandard(
                    id=base_doc.id,
                    title=base_doc.title,
                    audience=base_doc.audience,
                    languages=base_doc.languages,
                    technologies=base_doc.technologies,
                    tier=base_doc.tier,
                    maturity=base_doc.maturity,
                    evidence=base_doc.evidence,
                    implements=base_doc.implements,
                    related=base_doc.related,
                    source_kind="first-party",
                    base_document=base_doc,
                    local_document=None,
                    stale=False,
                    effective_markdown=base_doc.raw_text,
                    effective_sha256=base_doc.sha256,
                    effective_line_count=base_doc.line_count,
                )
            )
            continue

        resolved_overlay, overlay_issues = _resolve_single_overlay(
            base_doc, local_override
        )
        issues.extend(overlay_issues)
        if resolved_overlay is not None:
            resolved_list.append(resolved_overlay)

    for local_doc in sorted(
        standalone_locals, key=lambda item: (item.id, item.rel_path)
    ):
        resolved_list.append(
            ResolvedStandard(
                id=local_doc.id,
                title=local_doc.title,
                audience=local_doc.audience,
                languages=local_doc.languages,
                technologies=local_doc.technologies,
                tier=local_doc.tier,
                maturity=local_doc.maturity,
                evidence=local_doc.evidence,
                implements=local_doc.implements,
                related=local_doc.related,
                source_kind="local",
                base_document=None,
                local_document=local_doc,
                stale=False,
                effective_markdown=local_doc.raw_text,
                effective_sha256=local_doc.sha256,
                effective_line_count=local_doc.line_count,
            )
        )

    overridden_ids = frozenset(overrides_by_target)
    for impl_doc in sorted(supplied_by_id.values(), key=lambda item: item.rel_path):
        if impl_doc.id in overridden_ids:
            continue
        for target_id in impl_doc.implements:
            if target_id in overridden_ids:
                override_doc = overrides_by_target[target_id]
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="override_theory_under_supplied_impl",
                        path=override_doc.rel_path,
                        standard_id=target_id,
                        message=(
                            f"local override for {target_id!r} modifies a standard "
                            f"implemented by supplied document {impl_doc.id!r} "
                            f"({impl_doc.rel_path}) without a matching local override"
                        ),
                    )
                )

    resolved_sorted = tuple(
        sorted(
            resolved_list,
            key=lambda item: (
                item.id,
                item.base_document.rel_path
                if item.base_document is not None
                else (item.local_document.rel_path if item.local_document else ""),
            ),
        )
    )
    return ResolutionResult(resolved=resolved_sorted, issues=sort_issues(issues))
