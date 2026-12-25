"""Tests for standards validation and deterministic atomic INDEX.md generation (R4)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from harness.health.project_files import STANDARDS_CONFIG_REL, STANDARDS_INDEX_REL
from harness.standards import StandardsError
from harness.standards.index import INDEX_COLUMNS, generate_index
from harness.standards.model import (
    BASE_MAX_LINES,
    parse_document_file,
    parse_h2_sections,
)
from harness.standards.validate import validate_document_file, validate_standards

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "standards/first-party/_templates"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_file(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _write_config(repo: Path, payload: dict[str, object]) -> None:
    _write_file(repo / STANDARDS_CONFIG_REL, json.dumps(payload, indent=2) + "\n")


def _standard_doc(
    *,
    doc_id: str,
    title: str,
    audience: str = "[developer]",
    languages: str | None = "[any]",
    technologies: str = "[]",
    tier: str = "core",
    maturity: str = "theory-only",
    evidence: str = "[]",
    implements: str | None = None,
    related: str | None = None,
    extra_body_lines: int = 0,
) -> str:
    lines = [
        "---",
        f"id: {doc_id}",
        f"title: {title}",
        f"audience: {audience}",
    ]
    if languages is not None:
        lines.append(f"languages: {languages}")
    lines.extend(
        [
            f"technologies: {technologies}",
            f"tier: {tier}",
            f"maturity: {maturity}",
            f"evidence: {evidence}",
        ]
    )
    if implements is not None:
        lines.append(f"implements: {implements}")
    if related is not None:
        lines.append(f"related: {related}")
    lines.extend(["---", f"# {title}", "", "## Scope", "", "Normative statement."])
    if extra_body_lines > 0:
        lines.extend(f"Extra line {i}." for i in range(extra_body_lines))
    return "\n".join(lines) + "\n"


def _setup_valid_catalog(repo: Path) -> None:
    root = repo / ".harness/standards"
    arch = _standard_doc(
        doc_id="A01-boundaries",
        title="Service Boundaries | Core",
        audience="[architect, code-review]",
        languages="[any]",
        tier="core",
    )
    py_pg = _standard_doc(
        doc_id="P01-postgres",
        title="PostgreSQL Transactions",
        audience="[developer, code-review]",
        languages="[python]",
        technologies="[postgresql]",
        tier="production",
        maturity="example",
        evidence="\n  - repo: sample\n    path: src/db.py\n    kind: code",
        implements="[A01-boundaries]",
    )
    cs_high = _standard_doc(
        doc_id="C01-highload",
        title="CSharp Highload Cache",
        audience="[developer]",
        languages="[csharp]",
        technologies="[redis]",
        tier="highload",
    )
    py_kafka = _standard_doc(
        doc_id="P02-kafka",
        title="Kafka Consumers",
        audience="[developer]",
        languages="[python]",
        technologies="[kafka]",
        tier="core",
    )
    local_custom = _standard_doc(
        doc_id="L01-custom",
        title="Internal Bus Contract",
        audience="[developer]",
        languages="[python]",
        technologies="[acme-bus]",
        tier="core",
        related="[A01-boundaries]",
    )
    _write_file(root / "architecture/A01-boundaries.md", arch)
    _write_file(root / "python/P01-postgres.md", py_pg)
    _write_file(root / "csharp/C01-highload.md", cs_high)
    _write_file(root / "python/P02-kafka.md", py_kafka)
    _write_file(root / "local/L01-custom.md", local_custom)

    # Local extend with stale base_sha256 on P01-postgres
    stale_extend = (
        "\n".join(
            [
                "---",
                "id: P01-postgres-ext",
                "overrides:",
                "  id: P01-postgres",
                "  mode: extend",
                f"  base_sha256: {'0' * 64}",
                "---",
                "## Additional Rules",
                "",
                "Always use explicit read-committed isolation.",
            ]
        )
        + "\n"
    )
    _write_file(root / "local/P01-postgres-ext.md", stale_extend)

    # _templates must be ignored by catalog discovery (not orphan)
    _write_file(
        root / "_templates/draft.md",
        "# Template draft ignored by catalog discovery\n",
    )


def test_generate_index_deterministic_filtered_and_exact_8_columns(
    tmp_path: Path,
) -> None:
    _write_config(
        tmp_path,
        {
            "languages": ["python"],
            "technologies": ["postgresql"],
            "custom_technologies": ["acme-bus"],
            "scale_profile": "production",
        },
    )
    _setup_valid_catalog(tmp_path)

    first = generate_index(tmp_path)
    second = generate_index(tmp_path)

    assert first.index_path == tmp_path / STANDARDS_INDEX_REL
    assert first.content == second.content
    assert first.index_path.read_text(encoding="utf-8") == first.content

    table_lines = [line for line in first.content.splitlines() if line.startswith("|")]
    assert len(table_lines) >= 2
    header_cells = [cell.strip() for cell in table_lines[0].strip("|").split("|")]
    assert tuple(header_cells) == INDEX_COLUMNS
    assert len(header_cells) == 8

    data_rows = table_lines[2:]
    assert first.row_count == 3
    assert len(data_rows) == 3

    # Pipe in title is escaped; split unescaped pipes must still yield 8 columns
    for row in data_rows:
        unescaped = row.replace(r"\|", "PIPE")
        cells = [cell.strip() for cell in unescaped.strip("|").split("|")]
        assert len(cells) == 8

    # Included: A01-boundaries (any/core), L01-custom (python/acme-bus/core), P01-postgres (python/postgresql/production)
    assert "A01-boundaries: Service Boundaries \\| Core" in data_rows[0]
    assert "| first-party |" in data_rows[0]
    assert "L01-custom: Internal Bus Contract" in data_rows[1]
    assert "| local |" in data_rows[1]
    assert "P01-postgres: PostgreSQL Transactions" in data_rows[2]
    assert "`python/P01-postgres.md` + `local/P01-postgres-ext.md`" in data_rows[2]
    assert "local (extend), stale_extension" in data_rows[2]

    # Excluded by language (csharp/highload) and inactive technology (kafka)
    assert "C01-highload" not in first.content
    assert "P02-kafka" not in first.content


def test_validator_catches_invalid_fixtures_and_warns_on_theory_override(
    tmp_path: Path,
) -> None:
    root = tmp_path / ".harness/standards"

    # 1. Missing language on language-specific doc (and 'any' under csharp/)
    _write_file(
        root / "python/P01-nolang.md",
        _standard_doc(doc_id="P01-nolang", title="Missing Lang", languages=None),
    )
    _write_file(
        root / "csharp/C01-anylang.md",
        _standard_doc(doc_id="C01-anylang", title="Any Lang", languages="[any]"),
    )

    # 2. Orphan markdown files (root and unknown subdir)
    _write_file(root / "stray.md", "# Stray root doc\n")
    _write_file(root / "misc/M01-orphan.md", "# Stray subdir doc\n")

    # 3. Duplicate ID
    _write_file(
        root / "common/D01-a.md",
        _standard_doc(doc_id="D01-dup", title="Dup A"),
    )
    _write_file(
        root / "common/D01-b.md",
        _standard_doc(doc_id="D01-dup", title="Dup B"),
    )

    # 4. Broken implements and related references + self-reference
    _write_file(
        root / "common/R01-broken.md",
        _standard_doc(
            doc_id="R01-broken",
            title="Broken Refs",
            implements="[NO-SUCH-ARCH]",
            related="[R01-broken, NO-SUCH-REL]",
        ),
    )

    # 5. Base doc > 120 lines
    probe = _standard_doc(doc_id="L01-long", title="Too Long")
    pad = 121 - len(probe.splitlines())
    _write_file(
        root / "common/L01-long.md",
        _standard_doc(doc_id="L01-long", title="Too Long", extra_body_lines=pad),
    )

    # 6. Invalid maturity and invalid evidence (reference with empty evidence, bad path)
    _write_file(
        root / "common/M01-badmat.md",
        _standard_doc(doc_id="M01-badmat", title="Bad Maturity", maturity="draft"),
    )
    _write_file(
        root / "common/E01-empty.md",
        _standard_doc(
            doc_id="E01-empty",
            title="Missing Evidence",
            maturity="reference",
            evidence="[]",
        ),
    )
    _write_file(
        root / "common/E02-badpath.md",
        _standard_doc(
            doc_id="E02-badpath",
            title="Escaping Evidence",
            maturity="example",
            evidence="\n  - repo: sample\n    path: ../secret.py\n    kind: code",
        ),
    )

    # 7. Warning: overriding theory under supplied implementation
    theory = _standard_doc(
        doc_id="A09-theory",
        title="Theory Standard",
        audience="[architect]",
        languages="[any]",
    )
    impl = _standard_doc(
        doc_id="P09-impl",
        title="Supplied Implementation",
        languages="[python]",
        implements="[A09-theory]",
    )
    _write_file(root / "architecture/A09-theory.md", theory)
    _write_file(root / "python/P09-impl.md", impl)
    _write_file(
        root / "local/A09-override.md",
        "\n".join(
            [
                "---",
                "id: A09-override",
                "overrides:",
                "  id: A09-theory",
                "  mode: extend",
                f"  base_sha256: {_sha256(theory)}",
                "---",
                "## Additional Rules",
                "",
                "Extra local rule.",
            ]
        )
        + "\n",
    )

    report = validate_standards(tmp_path)
    assert report.ok is False

    error_codes = {issue.code for issue in report.errors}
    warning_codes = {issue.code for issue in report.warnings}

    assert "missing_language" in error_codes
    assert "invalid_language" in error_codes
    assert "orphan_file" in error_codes
    assert "duplicate_id" in error_codes
    assert "broken_reference" in error_codes
    assert "base_line_limit_exceeded" in error_codes
    assert "invalid_maturity" in error_codes
    assert "invalid_evidence" in error_codes
    assert "override_theory_under_supplied_impl" in warning_codes


def test_generate_index_does_not_corrupt_existing_index_on_error(
    tmp_path: Path,
) -> None:
    index_path = tmp_path / STANDARDS_INDEX_REL
    sentinel = "# Previous valid INDEX.md\n"
    _write_file(index_path, sentinel)

    # Introduce an invalid document
    _write_file(
        tmp_path / ".harness/standards/python/P01-bad.md",
        _standard_doc(
            doc_id="P01-bad",
            title="Bad Tech",
            languages="[python]",
            technologies="[unknown-store]",
        ),
    )

    with pytest.raises(StandardsError) as exc_info:
        generate_index(tmp_path)

    assert ".harness/standards" in exc_info.value.remedy
    assert "harness/project/" not in exc_info.value.remedy
    assert index_path.read_text(encoding="utf-8") == sentinel
    leftover_tmps = list(index_path.parent.glob(".INDEX.*.tmp"))
    assert leftover_tmps == []


def test_generate_index_missing_config_uses_core_any_fallback_and_replace_source(
    tmp_path: Path,
) -> None:
    root = tmp_path / ".harness/standards"
    arch_core = _standard_doc(
        doc_id="A01-core",
        title="Core Arch",
        audience="[architect]",
        languages="[any]",
        tier="core",
    )
    arch_prod = _standard_doc(
        doc_id="A02-prod",
        title="Prod Arch",
        audience="[architect]",
        languages="[any]",
        tier="production",
    )
    py_core = _standard_doc(
        doc_id="P01-core",
        title="Python Core",
        languages="[python]",
        tier="core",
    )
    _write_file(root / "architecture/A01-core.md", arch_core)
    _write_file(root / "architecture/A02-prod.md", arch_prod)
    _write_file(root / "python/P01-core.md", py_core)
    _write_file(
        root / "local/A01-core.md",
        "\n".join(
            [
                "---",
                "id: A01-core",
                "title: Replaced Core Arch",
                "audience: [architect]",
                "languages: [any]",
                "technologies: []",
                "tier: core",
                "maturity: theory-only",
                "evidence: []",
                "overrides:",
                "  id: A01-core",
                "  mode: replace",
                f"  base_sha256: {_sha256(arch_core)}",
                "---",
                "# Replaced Core Arch",
                "",
                "Replaced.",
            ]
        )
        + "\n",
    )

    result = generate_index(tmp_path)
    assert result.row_count == 1
    assert "A01-core: Replaced Core Arch" in result.content
    assert "`local/A01-core.md`" in result.content
    assert "| local (replace) |" in result.content
    assert "A02-prod" not in result.content
    assert "P01-core" not in result.content


def test_invalid_config_reported_by_validator_and_preserves_index(
    tmp_path: Path,
) -> None:
    index_path = tmp_path / STANDARDS_INDEX_REL
    sentinel = "# Keep me intact\n"
    _write_file(index_path, sentinel)
    _write_config(tmp_path, {"unknown_key": 123})

    report = validate_standards(tmp_path)
    assert not report.ok
    assert any(issue.code == "invalid_config" for issue in report.errors)

    with pytest.raises(StandardsError):
        generate_index(tmp_path)
    assert index_path.read_text(encoding="utf-8") == sentinel


def test_validate_document_file_checks_single_file(tmp_path: Path) -> None:
    valid_path = _write_file(
        tmp_path / "common/C01-ok.md",
        _standard_doc(doc_id="C01-ok", title="Valid Single Doc"),
    )
    ok_report = validate_document_file(valid_path, standards_root=tmp_path)
    assert ok_report.ok
    assert ok_report.warnings == ()

    bad_path = _write_file(
        tmp_path / "common/C02-self.md",
        _standard_doc(doc_id="C02-self", title="Self Ref", related="[C02-self]"),
    )
    bad_report = validate_document_file(bad_path, standards_root=tmp_path)
    assert not bad_report.ok
    assert any(issue.code == "broken_reference" for issue in bad_report.errors)


def test_ste100_templates_pass_validator() -> None:
    architect_path = TEMPLATES_DIR / "architect-doc.md"
    developer_path = TEMPLATES_DIR / "developer-doc.md"

    assert architect_path.is_file()
    assert developer_path.is_file()

    arch_report = validate_document_file(architect_path)
    dev_report = validate_document_file(developer_path)
    assert arch_report.ok, arch_report.errors
    assert arch_report.warnings == ()
    assert dev_report.ok, dev_report.errors
    assert dev_report.warnings == ()

    arch_doc, arch_issues = parse_document_file(architect_path)
    dev_doc, dev_issues = parse_document_file(developer_path)
    assert arch_issues == [] and arch_doc is not None
    assert dev_issues == [] and dev_doc is not None

    assert arch_doc.id == "A00-template"
    assert arch_doc.audience == ("architect", "code-review")
    assert arch_doc.languages == ("any",)
    assert arch_doc.tier == "core"
    assert arch_doc.maturity == "theory-only"
    assert arch_doc.evidence == ()
    assert arch_doc.line_count <= BASE_MAX_LINES
    arch_headings = [s.heading for s in parse_h2_sections(arch_doc.body).sections]
    assert arch_headings == [
        "Scope",
        "Normative Rules",
        "Boundary Constraints",
        "Trade-offs",
        "Verification Signals",
        "Anti-Patterns",
    ]

    assert dev_doc.id == "P00-template"
    assert dev_doc.audience == ("developer", "code-review")
    assert dev_doc.languages == ("python",)
    assert dev_doc.tier == "core"
    assert dev_doc.maturity == "example"
    assert len(dev_doc.evidence) >= 1
    assert dev_doc.line_count <= BASE_MAX_LINES
    dev_headings = [s.heading for s in parse_h2_sections(dev_doc.body).sections]
    assert dev_headings == [
        "Scope",
        "Implementation Rules",
        "Good Example",
        "Anti-Pattern",
        "Verification",
    ]
