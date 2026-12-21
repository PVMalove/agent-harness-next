"""Tests for stdlib standard document model and replace/extend overrides (R3)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from harness.standards.config import default_config
from harness.standards.model import (
    ALLOWED_EXTEND_SECTIONS,
    LOCAL_PRIORITY_MARKER,
    StandardDocument,
    parse_document_file,
    parse_h2_sections,
)
from harness.standards.resolver import resolve_standards


def _write_doc(root: Path, rel_path: str, content: str) -> Path:
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _base_doc_text(
    *,
    doc_id: str = "P01-async",
    title: str = "Async IO Rules",
    audience: str = "[developer, code-review]",
    languages: str = "[python]",
    technologies: str = "[]",
    tier: str = "core",
    maturity: str = "theory-only",
    implements: str | None = None,
    extra_body_lines: int = 0,
) -> str:
    header = [
        "---",
        f"id: {doc_id}",
        f"title: {title}",
        f"audience: {audience}",
        f"languages: {languages}",
        f"technologies: {technologies}",
        f"tier: {tier}",
        f"maturity: {maturity}",
        "evidence: []",
    ]
    if implements is not None:
        header.append(f"implements: {implements}")
    header.extend(
        [
            "---",
            f"# {title}",
            "",
            "## Scope",
            "",
            "Base normative rule.",
        ]
    )
    if extra_body_lines > 0:
        header.extend(f"Base line {idx}." for idx in range(extra_body_lines))
    return "\n".join(header) + "\n"


def _parse_ok(root: Path, rel_path: str) -> StandardDocument:
    doc, issues = parse_document_file(
        root / rel_path,
        standards_root=root,
        config=default_config(),
    )
    assert issues == []
    assert doc is not None
    return doc


def test_parse_h2_sections_ignores_fenced_code_blocks() -> None:
    body = "\n".join(
        [
            "# Local Extension",
            "",
            "## Additional Rules",
            "",
            "Use bounded retries.",
            "```markdown",
            "## Not A Real Section",
            "```",
            "~~~markdown",
            "## Also Not A Section",
            "~~~",
            "",
            "## Project Examples",
            "",
            "Example body.",
        ]
    )
    parsed = parse_h2_sections(body)
    assert [section.heading for section in parsed.sections] == [
        "Additional Rules",
        "Project Examples",
    ]
    assert parsed.stray_lines == ()


def test_parse_document_rejects_duplicate_yaml_keys(tmp_path: Path) -> None:
    path = _write_doc(
        tmp_path,
        "common/C01-dup.md",
        "\n".join(
            [
                "---",
                "id: C01-dup",
                "id: C01-other",
                "title: Duplicate Key",
                "audience: [developer]",
                "languages: [any]",
                "technologies: []",
                "tier: core",
                "maturity: theory-only",
                "evidence: []",
                "---",
                "Body",
            ]
        )
        + "\n",
    )
    doc, issues = parse_document_file(
        path, standards_root=tmp_path, config=default_config()
    )
    assert doc is None
    assert any(issue.code == "invalid_frontmatter" for issue in issues)


def test_parse_document_rejects_missing_base_sha256_and_block_scalars(
    tmp_path: Path,
) -> None:
    no_sha = _write_doc(
        tmp_path,
        "local/P01-no-sha.md",
        "\n".join(
            [
                "---",
                "id: P01-no-sha",
                "overrides:",
                "  id: P01-async",
                "  mode: extend",
                "---",
                "## Additional Rules",
                "",
                "Rule.",
            ]
        )
        + "\n",
    )
    _, issues = parse_document_file(
        no_sha, standards_root=tmp_path, config=default_config()
    )
    assert any(issue.code == "invalid_override" for issue in issues)

    block_scalar = _write_doc(
        tmp_path,
        "common/C02-block.md",
        "\n".join(
            [
                "---",
                "id: C02-block",
                "title: |",
                "  Multiline title",
                "---",
                "Body",
            ]
        )
        + "\n",
    )
    doc, block_issues = parse_document_file(
        block_scalar, standards_root=tmp_path, config=default_config()
    )
    assert doc is None
    assert any(issue.code == "invalid_frontmatter" for issue in block_issues)


def test_extend_rejects_empty_body_without_typed_sections(tmp_path: Path) -> None:
    base_text = _base_doc_text(doc_id="P01-async")
    _write_doc(tmp_path, "python/P01-async.md", base_text)
    base_doc = _parse_ok(tmp_path, "python/P01-async.md")

    empty_ext = (
        "\n".join(
            [
                "---",
                "id: P01-empty",
                "overrides:",
                "  id: P01-async",
                "  mode: extend",
                f"  base_sha256: {_sha256(base_text)}",
                "---",
                "# Only Title",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/P01-empty.md", empty_ext)
    res = resolve_standards([base_doc, _parse_ok(tmp_path, "local/P01-empty.md")])
    assert any(err.code == "extend_missing_sections" for err in res.errors)


def test_a_crlf_checkout_of_the_base_keeps_the_overlay_current(tmp_path: Path) -> None:
    """A Windows checkout writes CRLF; the digest of the base stays the one of its LF text."""
    base_text = _base_doc_text(doc_id="P01-async", title="Base Async")
    path = tmp_path / "python/P01-async.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(base_text.replace("\n", "\r\n").encode("utf-8"))

    assert _parse_ok(tmp_path, "python/P01-async.md").sha256 == _sha256(base_text)


def test_replace_overlay_with_matching_base_sha256_preserves_marker(
    tmp_path: Path,
) -> None:
    base_text = _base_doc_text(doc_id="P01-async", title="Base Async")
    _write_doc(tmp_path, "python/P01-async.md", base_text)

    replace_text = (
        "\n".join(
            [
                "---",
                "id: P01-async",
                "title: Local Async Replacement",
                "audience: [developer]",
                "languages: [python]",
                "technologies: []",
                "tier: production",
                "maturity: theory-only",
                "evidence: []",
                "overrides:",
                "  id: P01-async",
                "  mode: replace",
                f"  base_sha256: {_sha256(base_text)}",
                "---",
                "# Local Async Replacement",
                "",
                "Replaced body.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/P01-async.md", replace_text)

    base_doc = _parse_ok(tmp_path, "python/P01-async.md")
    local_doc = _parse_ok(tmp_path, "local/P01-async.md")

    result = resolve_standards([base_doc, local_doc])
    assert result.errors == ()
    assert result.warnings == ()
    assert len(result.resolved) == 1

    resolved = result.resolved[0]
    assert resolved.id == "P01-async"
    assert resolved.title == "Local Async Replacement"
    assert resolved.tier == "production"
    assert resolved.source_kind == "local-replace"
    assert resolved.stale is False
    assert LOCAL_PRIORITY_MARKER in resolved.effective_markdown
    assert "Replaced body." in resolved.effective_markdown
    assert "Base normative rule." not in resolved.effective_markdown
    assert resolved.effective_sha256 == _sha256(resolved.effective_markdown)


def test_replace_overlay_with_mismatched_base_sha256_warns_and_keeps_override(
    tmp_path: Path,
) -> None:
    base_text = _base_doc_text(doc_id="P01-async")
    _write_doc(tmp_path, "python/P01-async.md", base_text)

    stale_sha = "0" * 64
    replace_text = (
        "\n".join(
            [
                "---",
                "id: P01-async",
                "title: Stale Replacement",
                "audience: [developer]",
                "languages: [python]",
                "technologies: []",
                "tier: core",
                "maturity: theory-only",
                "evidence: []",
                "overrides:",
                "  id: P01-async",
                "  mode: replace",
                f"  base_sha256: {stale_sha}",
                "---",
                "# Stale Replacement",
                "",
                "Local wins despite drift.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/P01-async.md", replace_text)

    result = resolve_standards(
        [
            _parse_ok(tmp_path, "python/P01-async.md"),
            _parse_ok(tmp_path, "local/P01-async.md"),
        ]
    )
    assert result.errors == ()
    assert len(result.warnings) == 1
    warning = result.warnings[0]
    assert warning.code == "stale_extension"
    assert warning.hint == "harness standards verify-local P01-async"

    resolved = result.resolved[0]
    assert resolved.stale is True
    assert LOCAL_PRIORITY_MARKER in resolved.effective_markdown
    assert "Local wins despite drift." in resolved.effective_markdown


def test_extend_overlay_merges_typed_sections_and_inherits_metadata(
    tmp_path: Path,
) -> None:
    base_text = _base_doc_text(
        doc_id="P01-async",
        title="Base Async",
        audience="[developer, code-review]",
        languages="[python]",
        tier="production",
    )
    _write_doc(tmp_path, "python/P01-async.md", base_text)

    extend_text = (
        "\n".join(
            [
                "---",
                "id: P01-async-local",
                "overrides:",
                "  id: P01-async",
                "  mode: extend",
                f"  base_sha256: {_sha256(base_text)}",
                "---",
                "# Project Async Extension",
                "",
                "## Additional Rules",
                "",
                "Always set explicit timeouts.",
                "",
                "## Exceptions",
                "",
                "Legacy worker skips cancellation per ADR-0042.",
                "",
                "## Project Examples",
                "",
                "```python",
                "## comment inside code",
                "timeout = 5.0",
                "```",
                "",
                "## Project Anti-Patterns",
                "",
                "Never call blocking IO in the event loop.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/P01-async-ext.md", extend_text)

    assert ALLOWED_EXTEND_SECTIONS == (
        "Additional Rules",
        "Exceptions",
        "Project Examples",
        "Project Anti-Patterns",
    )

    result = resolve_standards(
        [
            _parse_ok(tmp_path, "python/P01-async.md"),
            _parse_ok(tmp_path, "local/P01-async-ext.md"),
        ]
    )
    assert result.errors == ()
    assert result.warnings == ()
    assert len(result.resolved) == 1

    resolved = result.resolved[0]
    assert resolved.id == "P01-async"
    assert resolved.title == "Base Async"
    assert resolved.audience == ("developer", "code-review")
    assert resolved.languages == ("python",)
    assert resolved.tier == "production"
    assert resolved.source_kind == "local-extend"
    assert resolved.stale is False
    assert LOCAL_PRIORITY_MARKER in resolved.effective_markdown
    assert "Base normative rule." in resolved.effective_markdown
    assert "Always set explicit timeouts." in resolved.effective_markdown
    assert resolved.effective_sha256 == _sha256(resolved.effective_markdown)


def test_extend_overlay_stale_sha_warns_and_preserves_merged_content(
    tmp_path: Path,
) -> None:
    base_text = _base_doc_text(doc_id="P01-async")
    _write_doc(tmp_path, "python/P01-async.md", base_text)

    extend_text = (
        "\n".join(
            [
                "---",
                "id: P01-async-local",
                "overrides:",
                "  id: P01-async",
                "  mode: extend",
                f"  base_sha256: {'a' * 64}",
                "---",
                "## Additional Rules",
                "",
                "Extra local rule.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/P01-async-ext.md", extend_text)

    result = resolve_standards(
        [
            _parse_ok(tmp_path, "python/P01-async.md"),
            _parse_ok(tmp_path, "local/P01-async-ext.md"),
        ]
    )
    assert result.errors == ()
    assert [w.code for w in result.warnings] == ["stale_extension"]
    resolved = result.resolved[0]
    assert resolved.stale is True
    assert LOCAL_PRIORITY_MARKER in resolved.effective_markdown
    assert "Extra local rule." in resolved.effective_markdown


def test_extend_rejects_disallowed_duplicate_and_stray_sections(
    tmp_path: Path,
) -> None:
    base_text = _base_doc_text(doc_id="P01-async")
    _write_doc(tmp_path, "python/P01-async.md", base_text)
    base_doc = _parse_ok(tmp_path, "python/P01-async.md")
    base_sha = _sha256(base_text)

    disallowed_text = (
        "\n".join(
            [
                "---",
                "id: P01-bad-section",
                "overrides:",
                "  id: P01-async",
                "  mode: extend",
                f"  base_sha256: {base_sha}",
                "---",
                "## Random Section",
                "",
                "Not allowed.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/P01-bad-section.md", disallowed_text)
    res_disallowed = resolve_standards(
        [base_doc, _parse_ok(tmp_path, "local/P01-bad-section.md")]
    )
    assert any(err.code == "disallowed_extend_section" for err in res_disallowed.errors)

    duplicate_text = (
        "\n".join(
            [
                "---",
                "id: P01-dup-section",
                "overrides:",
                "  id: P01-async",
                "  mode: extend",
                f"  base_sha256: {base_sha}",
                "---",
                "## Additional Rules",
                "",
                "Rule 1.",
                "",
                "## Additional Rules",
                "",
                "Rule 2.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/P01-dup-section.md", duplicate_text)
    res_dup = resolve_standards(
        [base_doc, _parse_ok(tmp_path, "local/P01-dup-section.md")]
    )
    assert any(err.code == "duplicate_extend_section" for err in res_dup.errors)

    stray_text = (
        "\n".join(
            [
                "---",
                "id: P01-stray",
                "overrides:",
                "  id: P01-async",
                "  mode: extend",
                f"  base_sha256: {base_sha}",
                "---",
                "# Heading",
                "",
                "Stray paragraph before typed section.",
                "",
                "## Additional Rules",
                "",
                "Rule 1.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/P01-stray.md", stray_text)
    res_stray = resolve_standards([base_doc, _parse_ok(tmp_path, "local/P01-stray.md")])
    assert any(err.code == "extend_stray_text" for err in res_stray.errors)


def test_extend_exceptions_requires_adr_reference(tmp_path: Path) -> None:
    base_text = _base_doc_text(doc_id="P01-async")
    _write_doc(tmp_path, "python/P01-async.md", base_text)
    base_doc = _parse_ok(tmp_path, "python/P01-async.md")
    base_sha = _sha256(base_text)

    missing_adr_text = (
        "\n".join(
            [
                "---",
                "id: P01-no-adr",
                "overrides:",
                "  id: P01-async",
                "  mode: extend",
                f"  base_sha256: {base_sha}",
                "---",
                "## Exceptions",
                "",
                "We skip this rule because we want to.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/P01-no-adr.md", missing_adr_text)
    res_missing = resolve_standards(
        [base_doc, _parse_ok(tmp_path, "local/P01-no-adr.md")]
    )
    assert any(err.code == "exception_missing_adr" for err in res_missing.errors)

    with_path_adr_text = (
        "\n".join(
            [
                "---",
                "id: P01-path-adr",
                "overrides:",
                "  id: P01-async",
                "  mode: extend",
                f"  base_sha256: {base_sha}",
                "---",
                "## Exceptions",
                "",
                "Approved in docs/adr/0052-standards-library.md for batch workers.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/P01-path-adr.md", with_path_adr_text)
    res_ok = resolve_standards([base_doc, _parse_ok(tmp_path, "local/P01-path-adr.md")])
    assert res_ok.errors == ()


def test_extend_enforces_180_line_ceiling_without_charging_marker(
    tmp_path: Path,
) -> None:
    base_probe = _base_doc_text(doc_id="P01-async")
    base_padding = 120 - len(base_probe.splitlines())
    base_text = _base_doc_text(doc_id="P01-async", extra_body_lines=base_padding)
    assert len(base_text.splitlines()) == 120
    _write_doc(tmp_path, "python/P01-async.md", base_text)
    base_doc = _parse_ok(tmp_path, "python/P01-async.md")
    base_sha = _sha256(base_text)

    def _make_extend(body_lines: int) -> str:
        body = ["## Additional Rules", *(f"Rule {i}." for i in range(body_lines - 1))]
        assert len(body) == body_lines
        return (
            "\n".join(
                [
                    "---",
                    "id: P01-async-ext",
                    "overrides:",
                    "  id: P01-async",
                    "  mode: extend",
                    f"  base_sha256: {base_sha}",
                    "---",
                    *body,
                ]
            )
            + "\n"
        )

    _write_doc(tmp_path, "local/P01-180.md", _make_extend(60))
    ok_res = resolve_standards([base_doc, _parse_ok(tmp_path, "local/P01-180.md")])
    assert ok_res.errors == ()
    assert ok_res.resolved[0].effective_line_count == 180
    assert LOCAL_PRIORITY_MARKER in ok_res.resolved[0].effective_markdown

    _write_doc(tmp_path, "local/P01-181.md", _make_extend(61))
    bad_res = resolve_standards([base_doc, _parse_ok(tmp_path, "local/P01-181.md")])
    assert any(err.code == "extend_line_limit_exceeded" for err in bad_res.errors)


def test_non_local_override_and_orphan_override_and_duplicate_target(
    tmp_path: Path,
) -> None:
    base_text = _base_doc_text(doc_id="P01-async")
    _write_doc(tmp_path, "python/P01-async.md", base_text)
    base_sha = _sha256(base_text)

    non_local_override = (
        "\n".join(
            [
                "---",
                "id: P02-bad",
                "title: Non-local Override",
                "audience: [developer]",
                "languages: [python]",
                "technologies: []",
                "tier: core",
                "maturity: theory-only",
                "evidence: []",
                "overrides:",
                "  id: P01-async",
                "  mode: replace",
                f"  base_sha256: {base_sha}",
                "---",
                "Body",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "python/P02-bad.md", non_local_override)

    orphan_override = (
        "\n".join(
            [
                "---",
                "id: L01-orphan",
                "overrides:",
                "  id: P99-missing",
                "  mode: extend",
                f"  base_sha256: {base_sha}",
                "---",
                "## Additional Rules",
                "Rule.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/L01-orphan.md", orphan_override)

    dup_a = (
        "\n".join(
            [
                "---",
                "id: L02-a",
                "overrides:",
                "  id: P01-async",
                "  mode: extend",
                f"  base_sha256: {base_sha}",
                "---",
                "## Additional Rules",
                "Rule A.",
            ]
        )
        + "\n"
    )
    dup_b = (
        "\n".join(
            [
                "---",
                "id: L02-b",
                "overrides:",
                "  id: P01-async",
                "  mode: extend",
                f"  base_sha256: {base_sha}",
                "---",
                "## Additional Rules",
                "Rule B.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/L02-a.md", dup_a)
    _write_doc(tmp_path, "local/L02-b.md", dup_b)

    result = resolve_standards(
        [
            _parse_ok(tmp_path, "python/P01-async.md"),
            _parse_ok(tmp_path, "python/P02-bad.md"),
            _parse_ok(tmp_path, "local/L01-orphan.md"),
            _parse_ok(tmp_path, "local/L02-a.md"),
            _parse_ok(tmp_path, "local/L02-b.md"),
        ]
    )
    codes = {err.code for err in result.errors}
    assert "override_not_local" in codes
    assert "orphan_override" in codes
    assert "duplicate_id" in codes


def test_warning_when_overriding_theory_under_supplied_implementation(
    tmp_path: Path,
) -> None:
    arch_text = _base_doc_text(
        doc_id="A01-boundaries",
        title="Service Boundaries",
        audience="[architect]",
        languages="[any]",
    )
    impl_text = _base_doc_text(
        doc_id="P01-boundaries",
        title="Python Service Boundaries",
        implements="[A01-boundaries]",
    )
    _write_doc(tmp_path, "architecture/A01-boundaries.md", arch_text)
    _write_doc(tmp_path, "python/P01-boundaries.md", impl_text)

    arch_override = (
        "\n".join(
            [
                "---",
                "id: A01-boundaries-ext",
                "overrides:",
                "  id: A01-boundaries",
                "  mode: extend",
                f"  base_sha256: {_sha256(arch_text)}",
                "---",
                "## Additional Rules",
                "",
                "Custom boundary rule.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/A01-boundaries-ext.md", arch_override)

    res_warn = resolve_standards(
        [
            _parse_ok(tmp_path, "architecture/A01-boundaries.md"),
            _parse_ok(tmp_path, "python/P01-boundaries.md"),
            _parse_ok(tmp_path, "local/A01-boundaries-ext.md"),
        ]
    )
    assert res_warn.errors == ()
    assert [w.code for w in res_warn.warnings] == [
        "override_theory_under_supplied_impl"
    ]

    impl_override = (
        "\n".join(
            [
                "---",
                "id: P01-boundaries-ext",
                "overrides:",
                "  id: P01-boundaries",
                "  mode: extend",
                f"  base_sha256: {_sha256(impl_text)}",
                "---",
                "## Additional Rules",
                "",
                "Aligned implementation rule.",
            ]
        )
        + "\n"
    )
    _write_doc(tmp_path, "local/P01-boundaries-ext.md", impl_override)

    res_clean = resolve_standards(
        [
            _parse_ok(tmp_path, "architecture/A01-boundaries.md"),
            _parse_ok(tmp_path, "python/P01-boundaries.md"),
            _parse_ok(tmp_path, "local/A01-boundaries-ext.md"),
            _parse_ok(tmp_path, "local/P01-boundaries-ext.md"),
        ]
    )
    assert res_clean.errors == ()
    assert res_clean.warnings == ()
