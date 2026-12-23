"""Flow graph execution over the existing Batch / Plan / Dispatch lifecycle (#1168).

A batch created with `.harness/flows.json` (or explicit `--flow`) pins an immutable
`flow_contract` on both `BatchRecord` and `PlanRecord`, and tracks its mutable execution cursor in
`batch["flow_state"]`. Batches without `flow_contract` stay on the built-in pipeline unchanged.
"""

from __future__ import annotations

import copy
import hashlib
import re
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from harness import flows, resource_snapshots
from harness.adapters import worktree_profile_lock as profile_lock
from harness.errors import INTERNAL_INVARIANT_REMEDY
from harness.orchestration.contract import ContractError, load_role_manifest
from harness.orchestration.core import config as core_config
from harness.orchestration.core.utils import CoordinatorError, JsonObject, _canonical
from harness.skill_profiles import disk_roles

FLOW_CONTRACT_SCHEMA_VERSION = 1
FLOW_STATE_SCHEMA_VERSION = 1
FLOW_GATE_ACTION = "flow-gate"
FLOW_STATUSES = frozenset({"running", "completed", "halted"})
HALT_REASONS = frozenset({"max_visits_exhausted", "terminal_halt", "unmapped_outcome"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def has_flow(record: Mapping[str, object]) -> bool:
    """Return True when a batch or plan carries a pinned flow contract."""
    return "flow_contract" in record


def contract_sha256(contract: Mapping[str, object]) -> str:
    """Compute SHA-256 of the canonical `flow_contract` body without `contract_sha256`."""
    body = {k: v for k, v in contract.items() if k != "contract_sha256"}
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def current_stage_id(batch: Mapping[str, object]) -> str | None:
    """Return the active stage id of a flow batch, or None if not running."""
    state = batch.get("flow_state")
    if not isinstance(state, dict):
        return None
    stage_id = state.get("current_stage")
    return stage_id if isinstance(stage_id, str) else None


def current_stage(batch: Mapping[str, object]) -> JsonObject | None:
    """Return the pinned definition of the current stage, or None."""
    contract = batch.get("flow_contract")
    stage_id = current_stage_id(batch)
    if not isinstance(contract, dict) or stage_id is None:
        return None
    stages = contract.get("stages")
    if not isinstance(stages, dict):
        return None
    stage = stages.get(stage_id)
    return cast(JsonObject, stage) if isinstance(stage, dict) else None


def stage_next_action(batch: Mapping[str, object]) -> str | None:
    """Return the lifecycle `next_action` for the current stage of a running flow batch."""
    state = batch.get("flow_state")
    if not isinstance(state, dict) or state.get("status") != "running":
        return None
    stage = current_stage(batch)
    if stage is None:
        return None
    if stage.get("kind") == "gate":
        return FLOW_GATE_ACTION
    role = stage.get("role")
    return role if isinstance(role, str) else None


def _select_from_config(
    config_data: JsonObject, requested: str | None
) -> tuple[str, str, JsonObject]:
    flow_map = cast(dict[str, JsonObject], config_data["flows"])
    if requested is None:
        name = str(config_data["default_flow"])
        return name, "default", flow_map[name]
    if requested not in flow_map:
        known = ", ".join(sorted(flow_map))
        raise CoordinatorError(
            f"unknown flow '{requested}' (defined: {known})",
            remedy="pass a flow defined in .harness/flows.json",
        )
    return requested, "explicit", flow_map[requested]


def _pin_roles(repo: Path, stages: Mapping[str, JsonObject]) -> dict[str, JsonObject]:
    roles_dir = core_config._roles_dir(repo)
    role_names = sorted(
        {
            str(stage["role"])
            for stage in stages.values()
            if stage.get("kind") == "role" and isinstance(stage.get("role"), str)
        }
    )
    pinned: dict[str, JsonObject] = {}
    for role_name in role_names:
        manifest_path = roles_dir / f"{role_name}.md"
        try:
            raw = manifest_path.read_bytes()
            manifest = load_role_manifest(manifest_path)
        except OSError as exc:
            raise CoordinatorError(
                f"flow references role '{role_name}', but '{manifest_path}' cannot be read: {exc}",
                remedy="install the role manifest or fix the role name in .harness/flows.json",
            ) from exc
        except ContractError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
        pinned[role_name] = {
            "manifest": copy.deepcopy(manifest),
            "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        }
    return pinned


def pin_flow_contract(
    repo: Path,
    batch_id: str,
    requested_flow: str | None,
    *,
    config: JsonObject,
    project_snapshot: JsonObject,
    allow_default: bool = True,
) -> tuple[JsonObject, JsonObject] | None:
    """Read, validate, snapshot and pin the selected flow before the first stage.

    All reads of `.harness/flows.json` and snapshot preparation/pinning happen inside one
    `resource_snapshots.store_lock(repo)` so there is no TOCTOU window with config edits or prune.
    Returns `(flow_contract, flow_state)`, or `None` when running the legacy built-in pipeline.
    """
    repo = repo.resolve()
    if requested_flow is None and not allow_default:
        return None
    with resource_snapshots.store_lock(repo):
        config_data, problems = flows.load_config(repo)
        if config_data is None and not problems:
            if requested_flow is None:
                return None
            raise CoordinatorError(
                f"flow '{requested_flow}' is requested, but .harness/flows.json does not exist",
                remedy="create .harness/flows.json with that flow or run without --flow",
            )
        problems = problems or flows.validate_config(config_data, disk_roles(repo))
        if problems or config_data is None:
            raise CoordinatorError(
                "invalid .harness/flows.json:\n  - " + "\n  - ".join(problems),
                remedy=flows.REMEDY,
            )
        flows_sha256 = hashlib.sha256(
            profile_lock.canonical_json(config_data)
        ).hexdigest()
        flow_name, selected_by, selected_flow = _select_from_config(
            config_data, requested_flow
        )
        stages = cast(dict[str, JsonObject], copy.deepcopy(selected_flow["stages"]))
        start = str(selected_flow["start"])
        roles = _pin_roles(repo, stages)
        profile_names = sorted(
            {
                str(stage["profile"])
                for stage in stages.values()
                if stage.get("kind") == "role" and isinstance(stage.get("profile"), str)
            }
        )
        try:
            pinned_profiles = resource_snapshots.prepare_and_pin_profiles_locked(
                repo,
                profile_names,
                holder=batch_id,
                config=config_data,
                flows_sha256=flows_sha256,
            )
        except resource_snapshots.ResourceSnapshotError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
    catalog = cast(dict[str, JsonObject], config_data.get("resources", {}))
    resource_ids = sorted(
        {
            str(rid)
            for prof in pinned_profiles.values()
            for rid in cast(list[object], prof.get("resources", []))
        }
    )
    pinned_resources = {
        rid: copy.deepcopy(catalog[rid]) for rid in resource_ids if rid in catalog
    }
    config_copy = copy.deepcopy(dict(config))
    project_copy = copy.deepcopy(dict(project_snapshot))
    source_sha = getattr(config, "source_sha256", None)
    if not isinstance(source_sha, str) or not _SHA256_RE.fullmatch(source_sha):
        source_sha = hashlib.sha256(
            _canonical({"config": config_copy, "project": project_copy}).encode("utf-8")
        ).hexdigest()
    contract: JsonObject = {
        "schema_version": FLOW_CONTRACT_SCHEMA_VERSION,
        "flow_name": flow_name,
        "selected_by": selected_by,
        "flows_sha256": flows_sha256,
        "start": start,
        "stages": stages,
        "roles": roles,
        "profiles": pinned_profiles,
        "resources": pinned_resources,
        "orchestration_snapshot": {
            "config": config_copy,
            "project": project_copy,
            "source_sha256": source_sha,
        },
    }
    contract["contract_sha256"] = contract_sha256(contract)
    state: JsonObject = {
        "schema_version": FLOW_STATE_SCHEMA_VERSION,
        "status": "running",
        "current_stage": start,
        "visits": {start: 1},
        "total_transitions": 0,
        "halt_reason": None,
        "halt_details": None,
        "history": [],
    }
    return contract, state


def release_flow_pins(repo: Path, batch: Mapping[str, object]) -> None:
    """Release the resource snapshot pin held by a flow batch; no-op for legacy batches."""
    if not has_flow(batch):
        return
    batch_id = batch.get("batch_id")
    if isinstance(batch_id, str) and resource_snapshots.HOLDER_PATTERN.fullmatch(batch_id):
        resource_snapshots.release(repo.resolve(), batch_id)


def _validate_flow_contract(contract: object) -> None:
    if not isinstance(contract, dict):
        raise CoordinatorError(
            "batch flow_contract must be an object",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if contract.get("schema_version") != FLOW_CONTRACT_SCHEMA_VERSION:
        raise CoordinatorError(
            "batch flow_contract has unsupported schema_version",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    recorded = contract.get("contract_sha256")
    if (
        not isinstance(recorded, str)
        or not _SHA256_RE.fullmatch(recorded)
        or recorded != contract_sha256(contract)
    ):
        raise CoordinatorError(
            "batch flow_contract failed contract_sha256 integrity check",
            remedy="the flow_contract diverged from its pinned digest -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    stages = contract.get("stages")
    start = contract.get("start")
    if not isinstance(stages, dict) or not isinstance(start, str) or start not in stages:
        raise CoordinatorError(
            "batch flow_contract has an invalid start stage or stages map",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    profiles = contract.get("profiles")
    if not isinstance(profiles, dict):
        raise CoordinatorError(
            "batch flow_contract profiles must be an object",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    for prof_name, prof in profiles.items():
        links = prof.get("links") if isinstance(prof, dict) else None
        if not isinstance(links, dict):
            raise CoordinatorError(
                f"batch flow_contract profile '{prof_name}' links must be an object",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
        for wt_rel, snap_rel in links.items():
            if not isinstance(wt_rel, str) or not isinstance(snap_rel, str) or Path(snap_rel).is_absolute():
                raise CoordinatorError(
                    f"batch flow_contract profile '{prof_name}' must store snapshot-relative links",
                    remedy=INTERNAL_INVARIANT_REMEDY,
                )


def _validate_flow_state(state: object, contract: Mapping[str, object]) -> None:
    if not isinstance(state, dict):
        raise CoordinatorError(
            "batch flow_state must be an object",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if state.get("schema_version") != FLOW_STATE_SCHEMA_VERSION:
        raise CoordinatorError(
            "batch flow_state has unsupported schema_version",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    status = state.get("status")
    if status not in FLOW_STATUSES:
        raise CoordinatorError(
            f"batch flow_state has invalid status {status!r}",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    stages = cast(dict[str, object], contract["stages"])
    stage_id = state.get("current_stage")
    if status == "running":
        if not isinstance(stage_id, str) or stage_id not in stages:
            raise CoordinatorError(
                "running flow_state must name a valid current_stage",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
    elif stage_id is not None and (not isinstance(stage_id, str) or stage_id not in stages):
        raise CoordinatorError(
            "batch flow_state current_stage is not in flow_contract.stages",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    visits = state.get("visits")
    if not isinstance(visits, dict) or any(
        k not in stages or isinstance(v, bool) or not isinstance(v, int) or v < 1
        for k, v in visits.items()
    ):
        raise CoordinatorError(
            "batch flow_state visits must map stage ids to positive integers",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    total = state.get("total_transitions")
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        raise CoordinatorError(
            "batch flow_state total_transitions must be a non-negative integer",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    halt_reason = state.get("halt_reason")
    if halt_reason is not None and halt_reason not in HALT_REASONS:
        raise CoordinatorError(
            f"batch flow_state has invalid halt_reason {halt_reason!r}",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if not isinstance(state.get("history"), list):
        raise CoordinatorError(
            "batch flow_state history must be a list",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )


def validate_flow_batch(
    batch: Mapping[str, object], plan: Mapping[str, object]
) -> None:
    """Verify paired immutable `flow_contract` and valid `flow_state` invariants."""
    in_batch = "flow_contract" in batch
    in_plan = "flow_contract" in plan
    if in_batch != in_plan:
        raise CoordinatorError(
            "batch flow_contract does not match its immutable plan",
            remedy="the flow_contract must be present on both batch and plan or on neither -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    if not in_batch:
        if "flow_state" in batch:
            raise CoordinatorError(
                "batch carries flow_state without an immutable flow_contract",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
        return
    if batch["flow_contract"] != plan["flow_contract"]:
        raise CoordinatorError(
            "batch flow_contract does not match its immutable plan",
            remedy="the batch flow_contract diverged from its immutable plan -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    _validate_flow_contract(batch["flow_contract"])
    _validate_flow_state(batch.get("flow_state"), cast(Mapping[str, object], batch["flow_contract"]))
