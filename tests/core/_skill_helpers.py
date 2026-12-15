"""Shared text helper for skill contract tests."""

from __future__ import annotations

from pathlib import Path


def collapsed_text(path: Path) -> str:
    """Read UTF-8 text from `path` with runs of whitespace collapsed to single spaces."""
    return " ".join(path.read_text(encoding="utf-8").split())
