"""Read-only snapshot of `.harness/standards.json` (ADR 0052) for Settings in Web and TUI."""

from __future__ import annotations

from pathlib import Path

from harness.configuration import inside_project
from harness.health.project_files import STANDARDS_CONFIG_REL, STANDARDS_INDEX_REL
from harness.standards.config import (
    CUSTOM_TECHNOLOGY_PATTERN,
    KNOWN_ARCHITECTURES,
    KNOWN_LANGUAGES,
    KNOWN_SCALE_PROFILES,
    KNOWN_TECHNOLOGIES,
    default_config,
    load_raw_config,
)

from .configuration_snapshot import config_digest


def default_standards_document() -> dict[str, object]:
    """Safe default `.harness/standards.json` document matching `default_config()`."""
    cfg = default_config()
    return {
        "scale_profile": cfg.scale_profile,
        "languages": list(cfg.languages),
        "technologies": list(cfg.technologies),
        "custom_technologies": list(cfg.custom_technologies),
        "context_package": {"max_tokens": cfg.context_package.max_tokens},
        "rag": {
            "enabled": cfg.rag.enabled,
            "vector": cfg.rag.vector,
            "top_k": cfg.rag.top_k,
            "min_similarity": cfg.rag.min_similarity,
            "max_tokens": cfg.rag.max_tokens,
        },
    }


def standards_schema_info() -> dict[str, object]:
    """Closed enums and patterns accepted by `.harness/standards.json`."""
    return {
        "languages": list(KNOWN_LANGUAGES),
        "technologies": list(KNOWN_TECHNOLOGIES),
        "scale_profiles": list(KNOWN_SCALE_PROFILES),
        "architectures": list(KNOWN_ARCHITECTURES),
        "custom_technology_pattern": CUSTOM_TECHNOLOGY_PATTERN,
    }


def collect_standards(repo: Path) -> dict[str, object]:
    """Read `.harness/standards.json` without modifying files or following symlinks."""
    root = repo.expanduser().resolve()
    rel = STANDARDS_CONFIG_REL.as_posix()
    path = root / STANDARDS_CONFIG_REL
    schema = standards_schema_info()
    index_exists = (root / STANDARDS_INDEX_REL).is_file()

    try:
        inside_project(root, path)
    except ValueError as exc:
        return {
            "path": rel,
            "exists": False,
            "sha256": "",
            "document": default_standards_document(),
            "problems": [str(exc)],
            "index_exists": index_exists,
            "schema": schema,
        }

    if path.is_symlink():
        return {
            "path": rel,
            "exists": True,
            "sha256": "",
            "document": default_standards_document(),
            "problems": [f"{rel} — ссылка: чтение и запись отклонены"],
            "index_exists": index_exists,
            "schema": schema,
        }

    if not path.exists():
        return {
            "path": rel,
            "exists": False,
            "sha256": "",
            "document": default_standards_document(),
            "problems": [],
            "index_exists": index_exists,
            "schema": schema,
        }

    if not path.is_file():
        return {
            "path": rel,
            "exists": True,
            "sha256": "",
            "document": default_standards_document(),
            "problems": [f"{rel} must be a regular file"],
            "index_exists": index_exists,
            "schema": schema,
        }

    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        return {
            "path": rel,
            "exists": True,
            "sha256": "",
            "document": default_standards_document(),
            "problems": [f"cannot read {rel}: {exc}"],
            "index_exists": index_exists,
            "schema": schema,
        }

    digest = config_digest(raw_bytes)
    document, problems = load_raw_config(root)
    return {
        "path": rel,
        "exists": True,
        "sha256": digest,
        "document": document
        if isinstance(document, dict)
        else default_standards_document(),
        "problems": list(problems),
        "index_exists": index_exists,
        "schema": schema,
    }
