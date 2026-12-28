"""The waiver lifecycle: a reviewed survivor counts as `equivalent` while its symbol is unchanged.

A waiver binds to `mutant_fingerprint` and to `symbol_body_sha256`, the hash of the enclosing
symbol's current source. Once the body changes, the waiver is stale and the mutant counts as
`survived` again (ADR 0054, section 4). A broken waiver file fails closed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

from .model import MutationError
from .report import MutantRecord, WaiverMark

SCHEMA = "mutation-waivers.v1"
WAIVER_KEYS = frozenset(
    {"mutant_fingerprint", "symbol_body_sha256", "rationale", "approved_by", "approved_at"}
)
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Waiver:
    """One reviewed survivor and the symbol body it was reviewed against."""

    mutant_fingerprint: str
    symbol_body_sha256: str
    rationale: str
    approved_by: str
    approved_at: str


@dataclass(frozen=True)
class WaiverOutcome:
    """Records after the waivers and the fingerprints of applied and stale waivers."""

    records: tuple[MutantRecord, ...]
    applied: tuple[str, ...]
    stale: tuple[str, ...]


def _refuse(path: Path, problem: str) -> MutationError:
    return MutationError(
        f"mutation waivers {path}: {problem}",
        remedy=f"fix the file to the {SCHEMA} format or remove the broken waiver",
    )


def _waiver(value: object, path: Path) -> Waiver:
    if not isinstance(value, dict) or set(value) != WAIVER_KEYS:
        raise _refuse(path, "a waiver must have exactly the keys " + ", ".join(sorted(WAIVER_KEYS)))
    data = cast(Mapping[str, object], value)
    texts = {key: data[key] for key in WAIVER_KEYS}
    if not all(isinstance(item, str) and item for item in texts.values()):
        raise _refuse(path, "every waiver value must be a non-empty string")
    for key in ("mutant_fingerprint", "symbol_body_sha256"):
        if _SHA256.fullmatch(str(texts[key])) is None:
            raise _refuse(path, f"{key} must be a lower-case sha256 hex digest")
    return Waiver(
        str(texts["mutant_fingerprint"]),
        str(texts["symbol_body_sha256"]),
        str(texts["rationale"]),
        str(texts["approved_by"]),
        str(texts["approved_at"]),
    )


def load_waivers(path: Path) -> tuple[Waiver, ...]:
    """The waivers of `path`; a missing file is empty, a broken one raises `MutationError`."""
    if not path.exists():
        return ()
    try:
        value: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _refuse(path, f"is not readable JSON: {exc}") from exc
    if not isinstance(value, dict) or set(value) != {"schema", "waivers"}:
        raise _refuse(path, "must have exactly the keys schema and waivers")
    document = cast(Mapping[str, object], value)
    if document["schema"] != SCHEMA:
        raise _refuse(path, f"schema must be {SCHEMA}")
    entries = document["waivers"]
    if not isinstance(entries, list):
        raise _refuse(path, "waivers must be a list")
    waivers = tuple(_waiver(item, path) for item in cast(list[object], entries))
    fingerprints = [item.mutant_fingerprint for item in waivers]
    if len(set(fingerprints)) != len(fingerprints):
        raise _refuse(path, "a mutant_fingerprint is waived twice")
    return waivers


def apply_waivers(
    records: Sequence[MutantRecord],
    waivers: Sequence[Waiver],
    body_sha256: Callable[[str, str], str | None],
) -> WaiverOutcome:
    """Turn waived survivors into `equivalent` while their symbol body hash still matches.

    `body_sha256(path, symbol)` gives the current hash. Only `survived` mutants are waived; a
    waiver that matches no mutant is ignored.
    """
    by_fingerprint = {item.mutant_fingerprint: item for item in waivers}
    applied: list[str] = []
    stale: list[str] = []
    result: list[MutantRecord] = []
    for record in records:
        waiver = by_fingerprint.get(record.mutant_fingerprint)
        if waiver is None or record.outcome != "survived":
            result.append(record)
        elif body_sha256(record.file, record.symbol) == waiver.symbol_body_sha256:
            applied.append(record.mutant_fingerprint)
            result.append(
                replace(
                    record,
                    outcome="equivalent",
                    original_outcome="survived",
                    waiver=WaiverMark(waiver.approved_by, waiver.approved_at),
                )
            )
        else:
            stale.append(record.mutant_fingerprint)
            result.append(record)
    return WaiverOutcome(tuple(result), tuple(applied), tuple(stale))
