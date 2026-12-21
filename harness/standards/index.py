"""Deterministic 8-column atomic generator for `.harness/standards/INDEX.md` (ADR 0052)."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from harness.health.project_files import STANDARDS_INDEX_REL

from .config import StandardsConfig, StandardsError, active_technologies
from .model import (
    INDEX_FILENAME,
    TIER_ORDER,
    ResolvedStandard,
    ValidationReport,
)
from .validate import load_and_validate_catalog

INDEX_COLUMNS: tuple[str, ...] = (
    "Тема",
    "Роль",
    "Язык",
    "Технологии",
    "Профиль",
    "Зрелость",
    "Документ",
    "Источник",
)

_INDEX_REMEDY = (
    "fix validation errors in `.harness/standards.json` or `.harness/standards/` "
    "and regenerate `.harness/standards/INDEX.md`"
)


@dataclass(frozen=True)
class IndexGenerationResult:
    """Result of generating and atomically writing `.harness/standards/INDEX.md`."""

    index_path: Path
    content: str
    row_count: int
    report: ValidationReport


def _escape_cell(value: str) -> str:
    return value.replace("\r\n", " ").replace("\n", " ").replace("|", r"\|")


def _matches_config(item: ResolvedStandard, config: StandardsConfig) -> bool:
    item_tier = TIER_ORDER.get(item.tier)
    max_tier = TIER_ORDER.get(config.scale_profile)
    if item_tier is None or max_tier is None or item_tier > max_tier:
        return False

    if "any" not in item.languages and not (
        set(item.languages) & set(config.languages)
    ):
        return False

    if item.technologies and not (set(item.technologies) & active_technologies(config)):
        return False

    return True


def _sort_path(item: ResolvedStandard) -> str:
    if item.base_document is not None:
        return item.base_document.rel_path
    if item.local_document is not None:
        return item.local_document.rel_path
    return ""


def _document_cell(item: ResolvedStandard) -> str:
    if item.source_kind == "local-extend":
        assert item.base_document is not None and item.local_document is not None
        return f"`{item.base_document.rel_path}` + `{item.local_document.rel_path}`"
    if item.source_kind in {"local", "local-replace"}:
        assert item.local_document is not None
        return f"`{item.local_document.rel_path}`"
    assert item.base_document is not None
    return f"`{item.base_document.rel_path}`"


def _source_cell(item: ResolvedStandard) -> str:
    if item.source_kind == "first-party":
        return "first-party"
    if item.source_kind == "local":
        return "local"
    base_label = (
        "local (replace)" if item.source_kind == "local-replace" else "local (extend)"
    )
    return f"{base_label}, stale_extension" if item.stale else base_label


def render_index(resolved: Sequence[ResolvedStandard], config: StandardsConfig) -> str:
    """Render the deterministic 8-column Markdown index filtered by `config`."""
    filtered = [item for item in resolved if _matches_config(item, config)]
    ordered = sorted(filtered, key=lambda item: (item.id, _sort_path(item)))

    lines = [
        "# Standards Index",
        "",
        "Generated deterministically from `.harness/standards/` and `.harness/standards.json`.",
        "",
        "| " + " | ".join(INDEX_COLUMNS) + " |",
        "| " + " | ".join("---" for _ in INDEX_COLUMNS) + " |",
    ]
    for item in ordered:
        topic = _escape_cell(f"{item.id}: {item.title}")
        audience = _escape_cell(", ".join(item.audience))
        languages = _escape_cell(", ".join(item.languages))
        technologies = (
            _escape_cell(", ".join(item.technologies)) if item.technologies else "-"
        )
        tier = _escape_cell(item.tier)
        maturity = _escape_cell(item.maturity)
        document = _escape_cell(_document_cell(item))
        source = _escape_cell(_source_cell(item))
        lines.append(
            f"| {topic} | {audience} | {languages} | {technologies} "
            f"| {tier} | {maturity} | {document} | {source} |"
        )
    return "\n".join(lines) + "\n"


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=target.parent,
            prefix=".INDEX.",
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


def generate_index(
    repo: Path,
    *,
    standards_root: Path | None = None,
    index_path: Path | None = None,
    config: StandardsConfig | None = None,
) -> IndexGenerationResult:
    """Validate standards and atomically write `.harness/standards/INDEX.md`."""
    effective_config, resolved, report = load_and_validate_catalog(
        repo, standards_root=standards_root, config=config
    )
    if not report.ok:
        summary = "; ".join(
            f"{issue.code} ({issue.path or '<config>'}): {issue.message}"
            for issue in report.errors
        )
        raise StandardsError(
            f"Cannot generate .harness/standards/INDEX.md: {summary}",
            remedy=_INDEX_REMEDY,
        )

    if index_path is not None:
        target_path = index_path
    elif standards_root is not None:
        target_path = standards_root / INDEX_FILENAME
    else:
        target_path = repo / STANDARDS_INDEX_REL

    content = render_index(resolved, effective_config)
    _atomic_write_text(target_path, content)
    row_count = sum(1 for item in resolved if _matches_config(item, effective_config))
    return IndexGenerationResult(
        index_path=target_path,
        content=content,
        row_count=row_count,
        report=report,
    )
