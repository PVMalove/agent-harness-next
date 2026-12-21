"""Shared helpers for console label and web-fixture contract tests."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "web" / "fixtures"
FRONTEND = ROOT / "harness" / "console" / "frontend" / "src"
CYRILLIC = re.compile(r"[А-Яа-яЁё]")


async def idle_executor(
    argv: Sequence[str], *, cwd: Path, on_output: object, cancel_event: object
) -> int:
    """No-op async job executor for read-only label/catalog tests."""
    _ = (argv, cwd, on_output, cancel_event)
    return 0


def load_fixture(name: str) -> object:
    """Read and parse one JSON web fixture by filename."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def format_fixture_json(value: object) -> str:
    """Render canonical indented UTF-8 JSON matching stored web fixtures."""
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def extract_page_labels(
    route_sources: Iterable[str], constant_labels: Iterable[str] = ()
) -> set[str]:
    """Extract all Cyrillic `t("...")` labels from the given frontend source files."""
    labels = set(constant_labels)
    for relative in route_sources:
        source = (FRONTEND / relative).read_text(encoding="utf-8")
        labels.update(re.findall(r'\bt\("((?:[^"\\]|\\.)+)"', source))
    return {label for label in labels if CYRILLIC.search(label)}
