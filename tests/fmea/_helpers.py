"""Shared helpers for FMEA recovery tests."""

from __future__ import annotations

from harness.errors import HarnessError
from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from tests._support.git import commit_file, run_git


def assert_fmea(error: HarnessError, fmea: FmeaId) -> None:
    """Assert that `error` carries the catalogued `fmea` id and its exact recovery remedy."""
    entry = find_entry(fmea)
    assert entry is not None
    assert error.fmea is fmea
    assert error.remedy == entry.recovery


__all__ = ["assert_fmea", "commit_file", "run_git"]
