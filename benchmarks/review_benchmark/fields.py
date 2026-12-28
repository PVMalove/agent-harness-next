"""Strict readers of JSON values shared by every document of the Review benchmark."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import cast

from harness.errors import HarnessError

_SHA256 = re.compile(r"[0-9a-f]{64}")


class FieldError(HarnessError):
    """A JSON document of the Review benchmark breaks its schema."""


def refuse(where: str, problem: str) -> FieldError:
    """The error for the value at `where`."""
    return FieldError(f"{where}: {problem}", remedy="write the document as ADR 0055 describes it")


def render(document: Mapping[str, object]) -> str:
    """The canonical text of a document: sorted keys, two-space indent, final newline."""
    return json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def sha256_text(value: str) -> str:
    """Hex sha256 of the UTF-8 text."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    """Hex sha256 of the file bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_json(value: str, where: str) -> object:
    """The JSON value of a text; every string in it can be written again as UTF-8."""
    try:
        document = cast(object, json.loads(value))
        # An escape such as "\ud800" is valid JSON, but half of a surrogate pair is no text.
        json.dumps(document, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError) as exc:
        raise refuse(where, f"is not JSON: {exc}") from exc
    return document


def read_json(path: Path, where: str) -> object:
    """The JSON value of a file."""
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        raise refuse(where, f"cannot be read: {exc}") from exc
    return parse_json(content, where)


def obj(
    value: object, where: str, keys: frozenset[str], optional: frozenset[str] = frozenset()
) -> Mapping[str, object]:
    """An object with exactly `keys`, plus any of `optional`."""
    if not isinstance(value, dict):
        raise refuse(where, "must be an object")
    missing = sorted(keys - set(value))
    unknown = sorted(set(value) - keys - optional)
    if missing or unknown:
        raise refuse(where, f"missing keys: {missing}; unknown keys: {unknown}")
    return cast(Mapping[str, object], value)


def items(value: object, where: str) -> list[object]:
    """A list."""
    if not isinstance(value, list):
        raise refuse(where, "must be a list")
    return cast(list[object], value)


def text(value: object, where: str) -> str:
    """A non-empty string."""
    if not isinstance(value, str) or not value.strip():
        raise refuse(where, "must be a non-empty string")
    return value


def optional_text(value: object, where: str) -> str | None:
    """Null or a non-empty string."""
    return None if value is None else text(value, where)


def texts(value: object, where: str) -> tuple[str, ...]:
    """A list of non-empty strings."""
    return tuple(text(item, f"{where}[]") for item in items(value, where))


def member(value: object, where: str, allowed: tuple[str, ...]) -> str:
    """One word of a closed vocabulary."""
    if not isinstance(value, str) or value not in allowed:
        raise refuse(where, f"must be one of: {', '.join(allowed)}")
    return value


def digest(value: object, where: str) -> str:
    """A lower-case sha256 hex digest."""
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise refuse(where, "must be a lower-case sha256 hex digest")
    return value


def integer(value: object, where: str, minimum: int = 0) -> int:
    """An integer not below `minimum`."""
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise refuse(where, f"must be an integer not below {minimum}")
    return value


def number(value: object, where: str) -> float:
    """A finite non-negative number."""
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not 0 <= value <= sys.float_info.max
    ):
        raise refuse(where, "must be a non-negative number")
    return float(value)


def day(value: object, where: str) -> str:
    """An ISO date."""
    content = text(value, where)
    try:
        return date.fromisoformat(content).isoformat()
    except ValueError as exc:
        raise refuse(where, "must be an ISO date YYYY-MM-DD") from exc
