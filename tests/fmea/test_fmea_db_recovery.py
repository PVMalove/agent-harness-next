"""FMEA fmea-db-not-built: detection in find_entry and recovery after a rebuild (ADR 0041)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from harness.fmea import catalog
from harness.fmea.db import FmeaDbError, build_db, find_entry
from harness.fmea.ids import FmeaId


def _missing(db: Path) -> None:
    db.unlink(missing_ok=True)


def _corrupted(db: Path) -> None:
    db.write_bytes(b"this is not an SQLite database file, only plain bytes" * 4)


@pytest.mark.fmea
@pytest.mark.parametrize(
    "break_db", [_missing, _corrupted], ids=["missing", "corrupted"]
)
def test_fmea_db_recovers_after_a_rebuild(
    tmp_path: Path, break_db: Callable[[Path], None]
) -> None:
    db = tmp_path / "fmea.db"
    break_db(db)

    with pytest.raises(FmeaDbError) as caught:
        find_entry("git-timeout", db)

    entry = catalog.find_entry(FmeaId.FMEA_DB_NOT_BUILT)
    assert entry is not None
    assert caught.value.fmea is FmeaId.FMEA_DB_NOT_BUILT
    assert caught.value.remedy == entry.recovery

    build_db(catalog.load_catalog(), db)

    assert find_entry("git-timeout", db).id == FmeaId.GIT_TIMEOUT.value
