"""Leaf reader for integration records and their PR-refresh candidate/target pair chains.

Extracted from ``integration.py`` and ``pr_refresh.py`` to eliminate their mutual import cycle.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from harness.errors import INTERNAL_INVARIANT_REMEDY
from harness.fmea.ids import FmeaId
from harness.orchestration.core import state_view
from harness.orchestration.core.utils import CoordinatorError, JsonObject, _canonical
from harness.orchestration.ledger.ledger_ops import _records_root, read_state_record
from harness.orchestration.ledger.lifecycle import (
    IntegrationRecord,
    IntegrationRefreshRecord,
)


def _sha256(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def integration_record_path(root: Path, record_id: str) -> Path:
    if re.fullmatch(r"integration-[0-9a-f]{32}", record_id) is None:
        raise CoordinatorError(
            "integration record id is not valid",
            remedy="pass the integration_record_id returned by 'integration prepare'",
        )
    return _records_root(root) / IntegrationRecord.directory / f"{record_id}.json"


def load_integration_record(root: Path, record_id: str) -> JsonObject:
    path = integration_record_path(root, record_id)
    if not state_view.is_file(path):
        raise CoordinatorError(
            f"no integration record {record_id}",
            fmea=FmeaId.INTEGRATION_RECORD_MISSING,
        )
    record = read_state_record(root, path, "integration record")
    if (
        record.get("integration_record_id") != record_id
        or record_id != (IntegrationRecord.derive_id(record.get("identity") or {}))
        or record.get("source_sha256") != _sha256(record.get("source") or {})
    ):
        raise CoordinatorError(
            "the integration record failed its integrity check",
            remedy="the record was modified after it was written -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    return record


def refresh_records(root: Path, record_id: str) -> list[JsonObject]:
    """The refresh records of an integration record in chain order."""
    directory = _records_root(root) / IntegrationRefreshRecord.directory
    found = [
        read_state_record(root, path, "integration refresh record")
        for path in state_view.glob(directory, "*.json")
    ]
    found = [item for item in found if item.get("integration_record_id") == record_id]
    identity = load_integration_record(root, record_id)["identity"]
    pair = (identity["candidate_sha"], identity["target_sha"])
    chain: list[JsonObject] = []
    seen = {pair}
    while True:
        step = next(
            (
                item
                for item in found
                if (item["previous_candidate_sha"], item["previous_target_sha"]) == pair
            ),
            None,
        )
        if step is None:
            return chain
        chain.append(step)
        pair = (step["new_candidate_sha"], step["target_sha"])
        if pair in seen:
            return chain
        seen.add(pair)


def current_pair(root: Path, record: JsonObject) -> JsonObject:
    """The candidate/target pair the branch is at after every recorded refresh."""
    chain = refresh_records(root, record["integration_record_id"])
    if chain:
        return {
            "candidate_sha": chain[-1]["new_candidate_sha"],
            "target_sha": chain[-1]["target_sha"],
        }
    identity = record["identity"]
    return {
        "candidate_sha": identity["candidate_sha"],
        "target_sha": identity["target_sha"],
    }
