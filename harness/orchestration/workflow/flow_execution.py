"""Flow graph execution over the existing Batch / Plan / Dispatch lifecycle (#1168).

A batch created with `.harness/flows.json` (or explicit `--flow`) pins an immutable
`flow_contract` on both `BatchRecord` and `PlanRecord`, and tracks its mutable execution cursor in
`batch["flow_state"]`. Batches without `flow_contract` stay on the built-in pipeline unchanged.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness import builtin_flows, flows, resource_snapshots, worktree_profiles
from harness.adapters import worker_common
from harness.adapters import worktree_profile_lock as profile_lock
from harness.errors import INTERNAL_INVARIANT_REMEDY
from harness.orchestration.contract import (
    ContractError,
    load_role_manifest,
    parse_resource_dependency,
    role_required_resource_specs,
    validate_role_manifest_data,
)
from harness.orchestration.core import config as core_config
from harness.orchestration.core import state_view
from harness.orchestration.core.constants import (
    BLOCK_BYPASS_REASON_CATEGORY,
    CARRIED_ITEM_FIELDS,
    LIVE_DISPATCH_STATES,
    MUTATION_QA_ROLE,
    OPEN_DISPATCH_STATUSES,
    PR_PREPARATION_ROLE,
    REVIEW_AXES,
    REVIEW_ROLES,
    RUNNER_OWNED_ROLES,
    RUNTIME_PATH_PREFIXES,
)
from harness.orchestration.core.git_utils import _git
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _canonical,
    _non_empty,
    _repo,
    _safe_id,
)
from harness.orchestration.ledger.ledger_ops import (
    _ledger_lock,
    _load_batch,
    _load_dispatch_status,
    _records_root,
    _replace_record,
    _state_root,
)
from harness.orchestration.ledger.lifecycle import BatchRecord, LifecycleLedger
from harness.orchestration.ledger.repository import read_state_record
from harness.orchestration.workflow.approval import _approval
from harness.skill_profiles import role_inventory

FLOW_CONTRACT_SCHEMA_VERSION = 1
FLOW_STATE_SCHEMA_VERSION = 1
FLOW_GATE_ACTION = "flow-gate"
FLOW_STATUSES = frozenset({"running", "completed", "halted"})
HALT_REASONS = frozenset(
    {
        "max_visits_exhausted",
        "terminal_halt",
        "unmapped_outcome",
        "blocked_awaiting_resolution",
        "ambiguous_external_outcome",
    }
)
RESUMABLE_HALT_REASONS = frozenset(
    {"blocked_awaiting_resolution", "ambiguous_external_outcome"}
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def has_flow(record: Mapping[str, object]) -> bool:
    """Return True when a batch or plan carries a pinned flow contract."""
    return "flow_contract" in record


def is_builtin_backend_flow(batch: Mapping[str, object]) -> bool:
    """Return True when a batch runs the pinned built-in `builtin-backend` flow."""
    contract = batch.get("flow_contract")
    if not isinstance(contract, dict):
        return False
    return (
        contract.get("flow_source") == "builtin"
        and contract.get("flow_name") == builtin_flows.BUILTIN_BACKEND_FLOW_NAME
    )


def stage_purpose(stage: Mapping[str, object] | None) -> str:
    """Return the dispatch purpose for a flow stage (`publish` or default `work`)."""
    if isinstance(stage, dict) and stage.get("purpose") == "publish":
        return "publish"
    return "work"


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


def has_role_stage(batch: Mapping[str, object], role: str) -> bool:
    """Return True when the pinned flow has a stage of ``role``."""
    contract = cast(Mapping[str, object], batch.get("flow_contract") or {})
    stages = cast(Mapping[str, Mapping[str, object]], contract.get("stages") or {})
    return any(stage.get("role") == role for stage in stages.values())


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
    role_names = sorted(
        {
            str(stage["role"])
            for stage in stages.values()
            if stage.get("kind") == "role" and isinstance(stage.get("role"), str)
        }
    )
    pinned: dict[str, JsonObject] = {}
    for role_name in role_names:
        source, manifest_path = core_config._role_location(repo, role_name)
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
        role_problems = validate_role_manifest_data(
            manifest, role_name, manifest_path.name, source=source
        )
        if role_problems:
            raise CoordinatorError(
                "; ".join(role_problems),
                remedy=f"fix the role manifest '{manifest_path}'",
            )
        pinned[role_name] = {
            "manifest": copy.deepcopy(manifest),
            "manifest_sha256": hashlib.sha256(raw).hexdigest(),
            "source": source,
        }
    return pinned


def _verify_stage_dependencies_in_snapshot(
    repo: Path,
    stages: Mapping[str, JsonObject],
    roles: Mapping[str, JsonObject],
    pinned_profiles: Mapping[str, JsonObject],
) -> None:
    """Verify every role stage's `required_resources` against the prepared snapshot provenance."""
    store = resource_snapshots.store_path(repo)
    for stage_id, stage in sorted(stages.items()):
        if stage.get("kind") != "role":
            continue
        role_name = cast(str, stage["role"])
        manifest = cast(Mapping[str, object], roles[role_name]["manifest"])
        try:
            specs = role_required_resource_specs(manifest)
        except ContractError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
        if not specs:
            continue
        profile_name = stage.get("profile")
        if not isinstance(profile_name, str) or profile_name not in pinned_profiles:
            raise CoordinatorError(
                f"flow stage '{stage_id}' role '{role_name}' requires resources {list(specs)}, "
                "but no profile is pinned for this stage",
                remedy="assign a profile containing the role's required_resources in .harness/flows.json",
            )
        snapshot_id = cast(str, pinned_profiles[profile_name]["snapshot"])
        provenance_path = store / snapshot_id / profile_lock.PROVENANCE_NAME
        try:
            provenance = profile_lock.read(provenance_path)
        except profile_lock.StateError as exc:
            raise CoordinatorError(str(exc), remedy="prepare the resource snapshot again") from exc
        entries = (provenance or {}).get("resources") if isinstance(provenance, dict) else None
        by_id: dict[str, str] = {}
        if isinstance(entries, list):
            for entry in entries:
                if isinstance(entry, dict) and isinstance(entry.get("id"), str) and isinstance(entry.get("kind"), str):
                    by_id[entry["id"]] = entry["kind"]
        for spec in specs:
            req_kind, req_id = parse_resource_dependency(spec)
            if req_id not in by_id:
                raise CoordinatorError(
                    f"flow stage '{stage_id}' role '{role_name}' requires resource '{spec}', "
                    f"which is missing from snapshot {snapshot_id} of profile '{profile_name}'",
                    remedy="add the missing resource to the profile in .harness/flows.json and retry",
                )
            if req_kind is not None and by_id[req_id] != req_kind:
                raise CoordinatorError(
                    f"flow stage '{stage_id}' role '{role_name}' requires resource '{spec}' "
                    f"(kind '{req_kind}'), but snapshot resource '{req_id}' has kind '{by_id[req_id]}'",
                    remedy="fix the resource kind in .harness/flows.json or the role manifest",
                )


def _require_mutation_gate(
    flow_name: str,
    start: str,
    stages: Mapping[str, JsonObject],
    roles: Mapping[str, JsonObject],
) -> None:
    """Refuse a flow whose publish would wait for a mutation phase its graph does not offer.

    The publish gate (``history.require_mutation_qa``) holds for a flow batch too, so without this
    check the batch would stop only after every other stage has run.
    """
    write_roles = {
        name
        for name, entry in roles.items()
        if cast(Mapping[str, object], entry["manifest"]).get("mode") == "write"
    }
    unguarded = flows.unguarded_publish_stages(start, stages, MUTATION_QA_ROLE, write_roles)
    if unguarded:
        raise CoordinatorError(
            f"flow '{flow_name}' reaches publish stage {', '.join(map(repr, unguarded))} without an "
            f"accepted {MUTATION_QA_ROLE}, and the project mutation policy requires that phase",
            remedy=f"in .harness/flows.json put a {MUTATION_QA_ROLE} stage on every path from a "
            "write stage to publish and let only its 'completed' transition lead there, or set "
            "quality_metrics.mutation.mode to off in .harness/project.json",
        )


def pin_flow_contract(
    repo: Path,
    batch_id: str,
    requested_flow: str | None,
    *,
    config: JsonObject,
    project_snapshot: JsonObject,
    allow_default: bool = True,
    writer_role: str = "developer",
    mutation_qa: bool,
) -> tuple[JsonObject, JsonObject] | None:
    """Read, validate, snapshot and pin the selected flow before the first stage.

    ``mutation_qa`` says that the batch freezes a mutation policy: the built-in flow then has the
    ``mutation-qa`` stage, and a project flow must have one on every path to its publish.

    All reads of `.harness/flows.json` and snapshot preparation/pinning happen inside one
    `resource_snapshots.store_lock(repo)` so there is no TOCTOU window with config edits or prune.
    Returns `(flow_contract, flow_state)`, or `None` when running the legacy built-in pipeline.
    """
    repo = repo.resolve()
    if requested_flow is None and not allow_default:
        return None
    flow_source: str | None = None
    with resource_snapshots.store_lock(repo):
        config_data: JsonObject | None = None
        builtin_flow = (
            requested_flow if builtin_flows.is_builtin_flow_name(requested_flow) else None
        )
        if builtin_flow is None:
            config_data, problems = flows.load_config(repo)
            if config_data is None and not problems:
                if requested_flow is None:
                    return None
                raise CoordinatorError(
                    f"flow '{requested_flow}' is requested, but .harness/flows.json does not exist",
                    remedy="create .harness/flows.json with that flow or run without --flow",
                )
            if not problems:
                disk_role_set, role_deps, role_problems = role_inventory(repo)
                problems = [
                    *role_problems,
                    *flows.validate_config(
                        config_data, disk_role_set, role_dependencies=role_deps
                    ),
                ]
            if problems or config_data is None:
                raise CoordinatorError(
                    "invalid .harness/flows.json:\n  - " + "\n  - ".join(problems),
                    remedy=flows.REMEDY,
                )
            # The built-in graph is not described in the file, so it never comes from `flows`.
            if requested_flow is None:
                builtin_flow = flows.builtin_default(config_data)
        if builtin_flow is not None:
            retry_policy = config.get("retry_policy")
            raw_retries = (
                retry_policy.get("max_developer_retries")
                if isinstance(retry_policy, dict)
                else None
            )
            max_dev_retries = (
                raw_retries
                if isinstance(raw_retries, int)
                and not isinstance(raw_retries, bool)
                and raw_retries >= 0
                else builtin_flows.DEFAULT_MAX_DEVELOPER_RETRIES
            )
            selected_flow = builtin_flows.get_builtin_flow(
                builtin_flow,
                writer_role=writer_role,
                max_developer_retries=max_dev_retries,
                mutation_qa=mutation_qa,
            )
            disk_role_set, role_deps, role_problems = role_inventory(repo)
            problems = [
                *role_problems,
                *flows._builtin_flow_problems(
                    builtin_flow, selected_flow, disk_role_set, role_deps
                ),
            ]
            if problems:
                raise CoordinatorError(
                    f"cannot select built-in flow '{builtin_flow}':\n  - "
                    + "\n  - ".join(problems),
                    remedy="install backend-orchestration and the required built-in role manifests",
                )
            flow_name = builtin_flow
            selected_by = "explicit" if requested_flow is not None else "default"
            flow_source = "builtin"
            flows_sha256 = builtin_flows.canonical_builtin_flow_sha256(
                flow_name, selected_flow
            )
            stages = cast(dict[str, JsonObject], copy.deepcopy(selected_flow["stages"]))
            start = str(selected_flow["start"])
            roles = _pin_roles(repo, stages)
            non_builtin = sorted(
                name
                for name, entry in roles.items()
                if entry.get("source") != "builtin"
            )
            if non_builtin:
                raise CoordinatorError(
                    f"built-in flow '{builtin_flow}' requires built-in role manifests "
                    f"(non-builtin: {', '.join(non_builtin)})",
                    remedy="remove overriding project role manifests for built-in roles",
                )
            pinned_profiles: dict[str, JsonObject] = {}
            pinned_resources: dict[str, JsonObject] = {}
        else:
            assert config_data is not None
            flows_sha256 = hashlib.sha256(
                profile_lock.canonical_json(config_data)
            ).hexdigest()
            flow_name, selected_by, selected_flow = _select_from_config(
                config_data, requested_flow
            )
            stages = cast(dict[str, JsonObject], copy.deepcopy(selected_flow["stages"]))
            start = str(selected_flow["start"])
            roles = _pin_roles(repo, stages)
            if mutation_qa:
                _require_mutation_gate(flow_name, start, stages, roles)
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
            _verify_stage_dependencies_in_snapshot(repo, stages, roles, pinned_profiles)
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
    if flow_source is not None:
        contract["flow_source"] = flow_source
    contract["contract_sha256"] = contract_sha256(contract)
    state: JsonObject = {
        "schema_version": FLOW_STATE_SCHEMA_VERSION,
        "status": "running",
        "current_stage": start,
        "visits": {start: 1},
        "stage_retries": {},
        "total_transitions": 0,
        "halt_reason": None,
        "halt_details": None,
        "candidate_commit": None,
        "delivery_evidence": [],
        "superseded_delivery_evidence": [],
        "completed_candidate_commit": None,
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
    flow_source = contract.get("flow_source")
    if flow_source is not None and flow_source not in {"builtin", "file"}:
        raise CoordinatorError(
            "batch flow_contract flow_source must be 'builtin' or 'file'",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if flow_source == "builtin" and (profiles != {} or contract.get("resources") != {}):
        raise CoordinatorError(
            "built-in flow_contract must have empty profiles and resources",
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
    if "stage_retries" in state:
        retries = state.get("stage_retries")
        if not isinstance(retries, dict) or any(
            k not in stages or isinstance(v, bool) or not isinstance(v, int) or v < 0
            for k, v in retries.items()
        ):
            raise CoordinatorError(
                "batch flow_state stage_retries must map stage ids to non-negative integers",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
    pinned_candidate = state.get("candidate_commit")
    if pinned_candidate is not None and not isinstance(pinned_candidate, str):
        raise CoordinatorError(
            "batch flow_state candidate_commit must be a string or null",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    completed_candidate = state.get("completed_candidate_commit")
    if completed_candidate is not None and not isinstance(completed_candidate, str):
        raise CoordinatorError(
            "batch flow_state completed_candidate_commit must be a string or null",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if "delivery_evidence" in state:
        evidence = state.get("delivery_evidence")
        if not isinstance(evidence, list) or any(not isinstance(item, dict) for item in evidence):
            raise CoordinatorError(
                "batch flow_state delivery_evidence must be a list of objects",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
        if isinstance(pinned_candidate, str):
            for item in evidence:
                ev_commit = item.get("candidate_commit")
                if ev_commit != pinned_candidate:
                    raise CoordinatorError(
                        f"batch flow_state delivery_evidence candidate_commit {ev_commit!r} "
                        f"does not match pinned candidate_commit {pinned_candidate!r}",
                        remedy=INTERNAL_INVARIANT_REMEDY,
                    )
    if "superseded_delivery_evidence" in state:
        superseded = state.get("superseded_delivery_evidence")
        if not isinstance(superseded, list) or any(
            not isinstance(item, dict) for item in superseded
        ):
            raise CoordinatorError(
                "batch flow_state superseded_delivery_evidence must be a list of objects",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
    if "review_gate_findings" in state:
        rgf = state.get("review_gate_findings")
        if not isinstance(rgf, list):
            raise CoordinatorError(
                "batch flow_state review_gate_findings must be a list of objects",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
        for item in rgf:
            source = item.get("source") if isinstance(item, dict) else None
            if (
                not isinstance(item, dict)
                or set(item) != CARRIED_ITEM_FIELDS
                or not _non_empty(item.get("item_id"))
                or not isinstance(source, dict)
                or source.get("kind") != "review-finding"
                or source.get("axis") not in REVIEW_AXES
            ):
                raise CoordinatorError(
                    "batch flow_state review_gate_findings contains an invalid review-finding entry",
                    remedy=INTERNAL_INVARIANT_REMEDY,
                )


FLOW_STAGE_FIELDS = frozenset(
    {"flow_name", "stage_id", "visit", "role", "profile", "snapshot", "links"}
)
_SETTLED_ENTRY_STATES = frozenset({"reported", "abandoned", "cancelled"})


def pinned_role_source(batch: Mapping[str, object], role_name: str) -> str | None:
    """Return `'builtin'` or `'project'` for a role in `flow_contract.roles`, or None if legacy/absent."""
    contract = batch.get("flow_contract")
    if not isinstance(contract, dict):
        return None
    roles = contract.get("roles")
    entry = roles.get(role_name) if isinstance(roles, dict) else None
    source = entry.get("source") if isinstance(entry, dict) else None
    if source in ("builtin", "project"):
        return cast(str, source)
    return None


def pinned_role_manifest(
    batch: Mapping[str, object], role_name: str
) -> JsonObject | None:
    """Return the pinned role manifest from `flow_contract.roles`, or None for legacy batches."""
    contract = batch.get("flow_contract")
    if not isinstance(contract, dict):
        return None
    roles = contract.get("roles")
    entry = roles.get(role_name) if isinstance(roles, dict) else None
    manifest = entry.get("manifest") if isinstance(entry, dict) else None
    return copy.deepcopy(cast(JsonObject, manifest)) if isinstance(manifest, dict) else None


def pinned_orchestration_config(
    batch: Mapping[str, object],
) -> tuple[JsonObject | None, JsonObject | None]:
    """Return `(config, project_snapshot)` from `flow_contract.orchestration_snapshot`."""
    contract = batch.get("flow_contract")
    if not isinstance(contract, dict):
        return None, None
    snap = contract.get("orchestration_snapshot")
    if not isinstance(snap, dict):
        return None, None
    cfg = snap.get("config")
    proj = snap.get("project")
    return (
        copy.deepcopy(cast(JsonObject, cfg)) if isinstance(cfg, dict) else None,
        copy.deepcopy(cast(JsonObject, proj)) if isinstance(proj, dict) else None,
    )


def require_dispatch_allowed(
    batch: Mapping[str, object], role_name: str, purpose: str
) -> None:
    """Enforce sequential single-stage dispatch rules for a flow batch."""
    state = batch.get("flow_state")
    if not isinstance(state, dict) or state.get("status") != "running":
        status = state.get("status") if isinstance(state, dict) else None
        reason = state.get("halt_reason") if isinstance(state, dict) else None
        raise CoordinatorError(
            f"flow batch is not running (status={status!r}, halt_reason={reason!r}); "
            "no new dispatch may start",
            remedy="inspect batch status; use batch rewind only if a stage remains within its visit budget",
        )
    open_entries = [
        item
        for item in cast(list[dict[str, object]], batch.get("dispatches", []))
        if isinstance(item, dict) and item.get("state") not in _SETTLED_ENTRY_STATES
    ]
    if open_entries:
        ids = ", ".join(str(item.get("dispatch_id")) for item in open_entries)
        raise CoordinatorError(
            f"flow batch already has an open stage dispatch ({ids}); "
            "at most one stage may run in a worktree at a time",
            remedy="finish or cancel the active stage dispatch before starting another stage",
        )
    stage = current_stage(batch)
    stage_id = current_stage_id(batch)
    if stage is None or stage_id is None:
        raise CoordinatorError(
            "flow batch has no active current_stage",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if stage.get("kind") == "gate":
        gate_name = stage.get("gate")
        if gate_name == "review-gate":
            raise CoordinatorError(
                f"current flow stage '{stage_id}' is a deterministic review-gate, not a role dispatch",
                remedy=f"evaluate it with: coordinator.py batch review-gate --batch {batch.get('batch_id')} "
                "--approved-by <actor> --approved-at <ISO-8601>",
            )
        raise CoordinatorError(
            f"current flow stage '{stage_id}' is a human-approval gate, not a role dispatch",
            remedy=f"resolve it with: coordinator.py batch gate --batch {batch.get('batch_id')} "
            "--outcome approved|rejected --approved-by <human> --approved-at <ISO-8601>",
        )
    expected_role = stage.get("role")
    expected_purpose = stage_purpose(stage)
    if (role_name, purpose) != (expected_role, expected_purpose):
        raise CoordinatorError(
            f"dispatch {role_name}/{purpose} does not match current flow stage "
            f"'{stage_id}' (role={expected_role!r}, purpose={expected_purpose!r})",
            remedy=f"propose dispatch for --role {expected_role} --purpose {expected_purpose}",
        )


def build_flow_stage(batch: Mapping[str, object]) -> JsonObject:
    """Build the immutable `flow_stage` brief section for the active role stage."""
    contract = cast(JsonObject, batch["flow_contract"])
    state = cast(JsonObject, batch["flow_state"])
    stage_id = cast(str, state["current_stage"])
    stage = cast(JsonObject, cast(dict[str, object], contract["stages"])[stage_id])
    visits = cast(dict[str, int], state["visits"])
    profile_name = stage.get("profile")
    if isinstance(profile_name, str):
        profiles = cast(dict[str, JsonObject], contract["profiles"])
        prof = profiles[profile_name]
        snapshot: str | None = cast(str, prof["snapshot"])
        links: dict[str, str] = copy.deepcopy(cast(dict[str, str], prof["links"]))
    else:
        profile_name = None
        snapshot = None
        links = {}
    flow_stage: JsonObject = {
        "flow_name": contract["flow_name"],
        "stage_id": stage_id,
        "visit": visits.get(stage_id, 1),
        "role": stage["role"],
        "profile": profile_name,
        "snapshot": snapshot,
        "links": links,
    }
    retry_count = _stage_retry_count(state, stage_id)
    if retry_count > 0:
        flow_stage["attempt"] = 1 + retry_count
    roles = contract.get("roles")
    role_entry = roles.get(cast(str, stage["role"])) if isinstance(roles, dict) else None
    manifest = role_entry.get("manifest") if isinstance(role_entry, dict) else None
    if isinstance(manifest, dict):
        deps = role_required_resource_specs(manifest)
        if deps:
            flow_stage["required_resources"] = list(deps)
    return flow_stage


def validate_flow_stage(batch: Mapping[str, object], dispatch: Mapping[str, object]) -> None:
    """Verify `dispatch['flow_stage']` matches `batch['flow_contract']`."""
    in_dispatch = "flow_stage" in dispatch
    in_batch = has_flow(batch)
    if in_dispatch != in_batch:
        raise CoordinatorError(
            "dispatch flow_stage presence does not match batch flow_contract",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if not in_dispatch:
        return
    contract = cast(Mapping[str, object], batch["flow_contract"])
    flow_stage = dispatch.get("flow_stage")
    if not isinstance(flow_stage, dict):
        raise CoordinatorError(
            "dispatch flow_stage is malformed",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    keys = set(flow_stage)
    allowed_optional = {"attempt", "required_resources"}
    if not FLOW_STAGE_FIELDS <= keys <= (FLOW_STAGE_FIELDS | allowed_optional):
        raise CoordinatorError(
            "dispatch flow_stage is malformed",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if "required_resources" in flow_stage:
        raw_deps = flow_stage["required_resources"]
        if not isinstance(raw_deps, list) or not all(isinstance(item, str) for item in raw_deps):
            raise CoordinatorError(
                "dispatch flow_stage required_resources must be a list of strings",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
        role_name = flow_stage["role"]
        pinned_manifest = (
            pinned_role_manifest(batch, role_name) if isinstance(role_name, str) else None
        )
        expected_deps = (
            list(role_required_resource_specs(pinned_manifest))
            if isinstance(pinned_manifest, dict)
            else []
        )
        if raw_deps != expected_deps:
            raise CoordinatorError(
                "dispatch flow_stage required_resources does not match the pinned role manifest",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
    if "attempt" in flow_stage:
        attempt = flow_stage["attempt"]
        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 2:
            raise CoordinatorError(
                "dispatch flow_stage attempt must be an integer >= 2",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
    stages = cast(Mapping[str, object], contract["stages"])
    stage_id = flow_stage["stage_id"]
    stage = stages.get(stage_id) if isinstance(stage_id, str) else None
    if not isinstance(stage, dict) or stage.get("kind") != "role":
        raise CoordinatorError(
            f"dispatch flow_stage names unknown or non-role stage {stage_id!r}",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if (
        flow_stage["flow_name"] != contract["flow_name"]
        or flow_stage["role"] != stage.get("role")
        or flow_stage["role"] != dispatch.get("role")
        or isinstance(flow_stage["visit"], bool)
        or not isinstance(flow_stage["visit"], int)
        or flow_stage["visit"] < 1
    ):
        raise CoordinatorError(
            "dispatch flow_stage does not match flow_contract",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    expected_profile = stage.get("profile")
    if flow_stage["profile"] != expected_profile:
        raise CoordinatorError(
            "dispatch flow_stage profile does not match flow_contract",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if expected_profile is None:
        if flow_stage["snapshot"] is not None or flow_stage["links"] != {}:
            raise CoordinatorError(
                "dispatch flow_stage without profile must carry null snapshot and empty links",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
    else:
        profiles = cast(Mapping[str, JsonObject], contract["profiles"])
        prof = profiles.get(cast(str, expected_profile))
        if (
            not isinstance(prof, dict)
            or flow_stage["snapshot"] != prof.get("snapshot")
            or flow_stage["links"] != prof.get("links")
        ):
            raise CoordinatorError(
                "dispatch flow_stage snapshot or links do not match flow_contract",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )


def require_single_worktree_dispatch(
    root: Path,
    worktree: Path,
    dispatch: Mapping[str, object],
    batch: Mapping[str, object],
) -> None:
    """Refuse launching a flow stage if the worktree already has a live/open dispatch or busy switch."""
    resolved = worktree.resolve()
    git_dir = profile_lock.git_dir(resolved)
    if git_dir is not None and profile_lock.busy(git_dir):
        raise CoordinatorError(
            f"a worktree profile switch is currently running in '{resolved}'",
            remedy="wait until the profile switch finishes, then send the dispatch again",
        )
    current_id = dispatch.get("dispatch_id")
    for path in state_view.glob(_records_root(root) / "batches", "batch-*.json"):
        other = read_state_record(root, path, "batch record")
        other_wt = other.get("worktree")
        if not isinstance(other_wt, str) or Path(other_wt).resolve() != resolved:
            continue
        for item in cast(list[dict[str, object]], other.get("dispatches", [])):
            did = item.get("dispatch_id")
            if not isinstance(did, str) or did == current_id:
                continue
            if item.get("state") in _SETTLED_ENTRY_STATES:
                continue
            status = _load_dispatch_status(root, did)
            if status.get("state") in OPEN_DISPATCH_STATUSES:
                raise CoordinatorError(
                    f"worktree '{resolved}' already has open dispatch {did} "
                    f"(state={status.get('state')!r}); only one stage may run in a worktree at a time",
                    remedy="finish or cancel the active dispatch before sending another stage",
                )


def apply_stage_profile(
    repo: Path,
    worktree: Path,
    dispatch: Mapping[str, object],
    batch: Mapping[str, object],
) -> JsonObject | None:
    """Apply the stage's pinned profile (or reset any previous profile) before worker launch."""
    flow_stage = dispatch.get("flow_stage")
    if not isinstance(flow_stage, dict):
        return None
    profile_name = flow_stage.get("profile")
    try:
        if isinstance(profile_name, str):
            flows_sha256 = str(cast(Mapping[str, object], batch["flow_contract"])["flows_sha256"])
            snapshot_id = str(flow_stage["snapshot"])
            result = worktree_profiles.apply_pinned_profile(
                repo,
                worktree,
                profile=profile_name,
                snapshot=snapshot_id,
                links=cast(Mapping[str, str], flow_stage["links"]),
                flows_sha256=flows_sha256,
            )
            for rel in worker_common.unslop_skill_links(flow_stage.get("links")):
                skill_file = worktree / rel / "SKILL.md"
                try:
                    content = skill_file.read_text(encoding="utf-8")
                except OSError as exc:
                    raise CoordinatorError(
                        f"flow stage '{flow_stage.get('stage_id', 'stage')}' requires "
                        f"skill:unslop, but '{rel}/SKILL.md' is missing or unreadable: {exc}",
                        remedy="restore the pinned unslop skill snapshot before launching this stage",
                    ) from exc
                if not content.strip():
                    raise CoordinatorError(
                        f"flow stage '{flow_stage.get('stage_id', 'stage')}' requires "
                        f"skill:unslop, but '{rel}/SKILL.md' is empty",
                        remedy="restore the pinned unslop skill snapshot before launching this stage",
                    )
            deps = flow_stage.get("required_resources")
            if isinstance(deps, list) and deps:
                _verify_stage_dependencies_in_snapshot(
                    repo,
                    {str(flow_stage.get("stage_id", "stage")): {"kind": "role", "role": flow_stage["role"], "profile": profile_name}},
                    {str(flow_stage["role"]): {"manifest": {"name": flow_stage["role"], "required_resources": list(deps)}}},
                    {profile_name: {"snapshot": snapshot_id}},
                )
            return result
        deps = flow_stage.get("required_resources")
        if isinstance(deps, list) and deps:
            raise CoordinatorError(
                f"flow stage requires resources {deps}, but no profile is assigned",
                remedy="assign a profile containing the required resources in .harness/flows.json",
            )
        git_dir = profile_lock.git_dir(worktree)
        if git_dir is not None and (git_dir / profile_lock.MANIFEST_NAME).exists():
            return worktree_profiles.reset_profile(repo, worktree)
        return None
    except (worktree_profiles.WorktreeProfileError, resource_snapshots.ResourceSnapshotError) as exc:
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc


_DECISION_OUTCOME_MAP: Mapping[str, str] = {
    "accept": "completed",
    "override-warning": "completed",
    "accept-conditional": "completed",
    "retry": "changes_requested",
    "block": "blocked",
    "fail": "failed",
}


def effective_limit(stage: Mapping[str, object]) -> int:
    """Return the finite visit limit of one flow stage (default 1)."""
    raw = stage.get("max_visits", 1)
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1 else 1


def visit_limit(
    contract: Mapping[str, object], state: Mapping[str, object], stage_id: str
) -> int:
    """How many visits the transitions of the graph may give one stage.

    `max_visits` keeps the cycles of the graph finite. A stage outside every cycle is entered again
    only after a `batch rewind`, which a human approves and which spends a visit of its target, so
    one more visit of such a stage always fits.
    """
    stages = cast(Mapping[str, Mapping[str, object]], contract["stages"])
    limit = effective_limit(stages[stage_id])
    if flows.is_on_cycle(stage_id, stages):
        return limit
    return max(limit, _stage_visit(state, stage_id) + 1)


def total_transition_budget(contract: Mapping[str, object], state: Mapping[str, object]) -> int:
    """Return the finite upper bound on transitions across all stages in a flow."""
    stages = cast(Mapping[str, object], contract["stages"])
    return sum(visit_limit(contract, state, stage_id) for stage_id in stages)


def _identity_kind(name: str, explicit: str | None = None) -> str:
    if explicit in {"human", "policy"}:
        return explicit
    return "policy" if name.startswith("policy:") else "human"


def _stage_visit(state: Mapping[str, object], stage_id: str | None) -> int:
    if stage_id is None:
        return 0
    visits = state.get("visits")
    if not isinstance(visits, dict):
        return 0
    raw = visits.get(stage_id, 0)
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else 0


def _stage_retry_count(state: Mapping[str, object], stage_id: str | None) -> int:
    if stage_id is None:
        return 0
    retries = state.get("stage_retries")
    if not isinstance(retries, dict):
        return 0
    raw = retries.get(stage_id, 0)
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else 0


def build_decision_context(
    batch: Mapping[str, object],
    *,
    decision: str,
    gate_kind: str,
    gate_name: str,
    stage_id: str | None,
    visit: int,
    outcome: str,
    timestamp: str,
    identity_kind: str,
    identity_name: str,
    dispatch_id: str | None = None,
    to_stage: str | None = None,
    stage_retry: int = 0,
    candidate_commit: str | None = None,
    reason: str | None = None,
    note: str | None = None,
) -> JsonObject:
    """Build the canonical audit context recorded for flow gate, report, and recovery decisions."""
    contract = cast(Mapping[str, object], batch.get("flow_contract") or {})
    state = cast(Mapping[str, object], batch.get("flow_state") or {})
    resolved_candidate = (
        candidate_commit
        if candidate_commit is not None
        else cast(str | None, state.get("candidate_commit"))
    )
    return {
        "decision": decision,
        "gate": {
            "kind": gate_kind,
            "name": gate_name,
            "stage_id": stage_id,
            "visit": visit,
        },
        "outcome": outcome,
        "timestamp": timestamp,
        "identity": {
            "kind": _identity_kind(identity_name, identity_kind),
            "name": identity_name,
            "dispatch_id": dispatch_id,
        },
        "run_context": {
            "batch_id": batch.get("batch_id"),
            "ticket": batch.get("ticket"),
            "branch": batch.get("branch"),
            "flow_name": contract.get("flow_name"),
            "contract_sha256": contract.get("contract_sha256"),
            "from_stage": stage_id,
            "to_stage": to_stage,
            "visit": visit,
            "stage_retry": stage_retry,
            "candidate_commit": resolved_candidate,
        },
        "reason": reason,
        "note": note,
    }


def last_decision_context(batch: Mapping[str, object]) -> JsonObject | None:
    """Extract the structured decision context from the latest `flow_state.history` entry."""
    state = batch.get("flow_state")
    if not isinstance(state, dict):
        return None
    history = state.get("history")
    if not isinstance(history, list) or not history:
        return None
    entry = history[-1]
    if not isinstance(entry, dict) or "gate" not in entry or "run_context" not in entry:
        return None
    return {
        "decision": entry.get("decision"),
        "gate": copy.deepcopy(entry.get("gate")),
        "outcome": entry.get("outcome"),
        "timestamp": entry.get("timestamp", entry.get("at")),
        "identity": copy.deepcopy(entry.get("identity")),
        "run_context": copy.deepcopy(entry.get("run_context")),
        "reason": entry.get("reason"),
        "note": entry.get("note"),
    }


def extract_blocker_reason(
    report: Mapping[str, object] | None,
    *,
    note: str | None = None,
    fallback: str = "unspecified blocker",
) -> str:
    """Extract a non-empty blocker reason from a structured report or coordinator note."""
    if isinstance(report, Mapping):
        blockers = report.get("blockers")
        if isinstance(blockers, Mapping):
            details = blockers.get("details")
            if isinstance(details, str) and details.strip():
                return details.strip()
    if isinstance(note, str) and note.strip() and note.strip().lower() != "none":
        return note.strip()
    return fallback


def decision_to_outcome(decision: str) -> str | None:
    """Map a coordinator `batch decide` decision to a fixed flow role outcome."""
    return _DECISION_OUTCOME_MAP.get(decision)


def _is_bypassed_qa(role: object, reason_category: str | None) -> bool:
    """Whether the approver marked a QA report `block-bypass`: whatever its outcome, it is no evidence."""
    return role == "qa" and reason_category == BLOCK_BYPASS_REASON_CATEGORY


def _returns_red_report(
    stage: object, role: object, report: Mapping[str, object] | None
) -> bool:
    """Whether a `retry` sends a `failed` QA or mutation report along the `changes_requested` edge."""
    transitions = stage.get("on") if isinstance(stage, Mapping) else None
    return (
        role in {"qa", MUTATION_QA_ROLE}
        and isinstance(report, Mapping)
        and report.get("outcome") == "failed"
        and isinstance(transitions, Mapping)
        and "changes_requested" in transitions
    )


def resolve_role_report_outcome(
    batch: Mapping[str, object],
    dispatch: Mapping[str, object] | None,
    report: Mapping[str, object] | None,
    decision: str,
    *,
    reason_category: str | None = None,
) -> str | None:
    """Resolve the flow transition outcome from a structured role report and coordinator decision.

    A `retry` of a `blocked` or `failed` report repeats the stage, except for a red QA or a red
    mutation phase (`_returns_red_report`). A `retry` of a `block-bypass` QA report always repeats
    the stage.
    """
    if decision in {"accept", "override-warning", "accept-conditional"}:
        return "completed"
    if decision == "block":
        return "blocked"
    if decision == "fail":
        return "failed"
    if decision == "retry":
        report_outcome = report.get("outcome") if isinstance(report, Mapping) else None
        role = dispatch.get("role") if dispatch is not None else None
        if _is_bypassed_qa(role, reason_category):
            return "stage_retry"
        if _returns_red_report(current_stage(batch), role, report):
            return "changes_requested"
        if report_outcome in {"blocked", "failed"}:
            return "stage_retry"
        return "changes_requested"
    return _DECISION_OUTCOME_MAP.get(decision)


def _halt_batch(
    batch: JsonObject,
    state: JsonObject,
    reason: str,
    details: JsonObject,
) -> None:
    state["status"] = "halted"
    state["halt_reason"] = reason
    state["halt_details"] = details
    batch["state"] = "blocked"
    batch.pop("next_action", None)
    batch.pop("required_next_role", None)


def bind_candidate(
    batch: JsonObject,
    commit_sha: str,
    *,
    superseded_at: str | None = None,
    reason: str = "candidate-changed",
) -> list[str]:
    """Bind `commit_sha` as the active flow candidate, superseding stale delivery evidence."""
    state = cast(JsonObject, batch["flow_state"])
    previous = state.get("candidate_commit")
    superseded_ids: list[str] = []
    if previous != commit_sha:
        superseded_ids = supersede_delivery_evidence(
            batch, reason=reason, superseded_at=superseded_at
        )
        state["candidate_commit"] = commit_sha
        if "review_gate_findings" in state:
            state["review_gate_findings"] = []
    return superseded_ids


def record_delivery_evidence(
    batch: JsonObject,
    *,
    stage_id: str,
    visit: int,
    kind: str,
    role_or_gate: str,
    candidate_commit: str,
    dispatch_id: str | None,
    report_sha256: str | None,
    outcome: str,
    approved_by: str,
    approved_at: str,
) -> JsonObject:
    """Append delivery/gate evidence bound strictly to the active clean `candidate_commit`."""
    state = cast(JsonObject, batch["flow_state"])
    pinned = state.get("candidate_commit")
    if isinstance(pinned, str) and pinned != candidate_commit:
        raise CoordinatorError(
            f"cannot record delivery evidence for candidate_commit {candidate_commit}: "
            f"flow is pinned to {pinned}",
            remedy="re-run the delivery stage on the current candidate commit",
        )
    if pinned is None:
        state["candidate_commit"] = candidate_commit
    record: JsonObject = {
        "stage_id": stage_id,
        "visit": visit,
        "kind": kind,
        "role_or_gate": role_or_gate,
        "candidate_commit": candidate_commit,
        "dispatch_id": dispatch_id,
        "report_sha256": report_sha256,
        "outcome": outcome,
        "approved_by": approved_by,
        "approved_at": approved_at,
    }
    cast(list[JsonObject], state.setdefault("delivery_evidence", [])).append(record)
    return record


def _visits_before(state: Mapping[str, object], stage_id: str) -> set[tuple[object, object]]:
    """The stage visits that were decided before the flow last entered ``stage_id``."""
    history = cast(list[JsonObject], state.get("history") or [])
    entered = max(
        (
            index
            for index, entry in enumerate(history)
            if entry.get("target") == stage_id and entry.get("outcome") != "stage_retry"
        ),
        default=-1,
    )
    return {
        (entry.get("from_stage"), entry["gate"].get("visit"))
        for entry in history[: entered + 1]
        if entry.get("outcome") not in {"stage_retry", "rewind"}
        and isinstance(entry.get("gate"), dict)
    }


def supersede_delivery_evidence(
    batch: JsonObject,
    *,
    reason: str,
    superseded_at: str | None = None,
    target_stage: str | None = None,
) -> list[str]:
    """Move active `delivery_evidence` into the append-only superseded archive.

    ``target_stage`` is the stage a rewind returns to. The evidence of the stages that led to it stays
    active, because they checked the same candidate and the target needs their result.
    """
    state = cast(JsonObject, batch["flow_state"])
    recorded = cast(list[JsonObject], state.get("delivery_evidence") or [])
    before = _visits_before(state, target_stage) if target_stage is not None else set()
    kept = [item for item in recorded if (item.get("stage_id"), item.get("visit")) in before]
    active = [item for item in recorded if item not in kept]
    if not active:
        state["delivery_evidence"] = kept
        return []
    archive = cast(list[JsonObject], state.setdefault("superseded_delivery_evidence", []))
    dispatches: list[str] = []
    for item in active:
        archived = copy.deepcopy(item)
        archived["superseded_reason"] = reason
        if superseded_at is not None:
            archived["superseded_at"] = superseded_at
        archive.append(archived)
        did = item.get("dispatch_id")
        if isinstance(did, str) and did and did not in dispatches:
            dispatches.append(did)
    state["delivery_evidence"] = kept
    return dispatches


def resolve_clean_candidate(
    repo: Path,
    root: Path,
    batch: Mapping[str, object],
    *,
    requested_candidate: str | None = None,
) -> str:
    """Resolve and verify a clean worktree candidate matching the flow's pinned commit."""
    del root
    state = cast(Mapping[str, object], batch.get("flow_state") or {})
    pinned = state.get("candidate_commit")
    if requested_candidate is not None and isinstance(pinned, str) and requested_candidate != pinned:
        raise CoordinatorError(
            f"requested candidate_commit {requested_candidate} does not match pinned flow "
            f"candidate_commit {pinned}",
            remedy="pass the current pinned candidate_commit or re-accept the updated write stage",
        )
    expected = pinned if isinstance(pinned, str) else requested_candidate
    head = verify_clean_worktree(repo, cast(str, batch["worktree"]), expected_commit=expected)
    if requested_candidate is not None and requested_candidate != head:
        raise CoordinatorError(
            f"requested candidate_commit {requested_candidate} does not match clean worktree HEAD {head}",
            remedy="align the worktree to the candidate commit before dispatching a delivery stage",
        )
    return head


def require_clean_delivery_state(repo: Path, batch: Mapping[str, object]) -> str:
    """Verify the worktree is clean, matches `candidate_commit`, and all active evidence agrees."""
    state = cast(Mapping[str, object], batch.get("flow_state") or {})
    pinned = state.get("candidate_commit")
    head = verify_clean_worktree(
        repo,
        cast(str, batch["worktree"]),
        expected_commit=pinned if isinstance(pinned, str) else None,
    )
    for item in cast(list[object], state.get("delivery_evidence") or []):
        if isinstance(item, Mapping) and item.get("candidate_commit") != head:
            raise CoordinatorError(
                f"active delivery evidence commit {item.get('candidate_commit')!r} does not match "
                f"clean worktree HEAD {head}",
                remedy="re-run delivery stages on the current clean candidate commit",
            )
    return head


def advance(
    batch: JsonObject,
    *,
    outcome: str,
    dispatch_id: str | None = None,
    moment: str,
    approver: str | None = None,
    reason: str | None = None,
    note: str | None = None,
    gate: JsonObject | None = None,
    decision: str | None = None,
    candidate_commit: str | None = None,
    identity_kind: str | None = None,
    report_sha256: str | None = None,
    failure_domain: str | None = None,
    repo: Path | None = None,
    unenforced_restrictions: list[JsonObject] | None = None,
) -> JsonObject:
    """Advance `batch['flow_state']` along `stage['on'][outcome]` respecting finite limits."""
    contract = cast(JsonObject, batch["flow_contract"])
    state = cast(JsonObject, batch["flow_state"])
    stages = cast(dict[str, JsonObject], contract["stages"])
    stage_id = cast(str, state["current_stage"])
    stage = stages[stage_id]
    transitions = cast(dict[str, object], stage.get("on", {}))
    target = transitions.get(outcome)
    visit = _stage_visit(state, stage_id)
    stage_retry = _stage_retry_count(state, stage_id)
    default_kind = "human-approval" if stage.get("kind") == "gate" else "role-report"
    default_name = str(
        stage.get("gate") if stage.get("kind") == "gate" else stage.get("role", stage_id)
    )
    resolved_gate = gate if isinstance(gate, dict) else {"kind": default_kind, "name": default_name}
    actor_name = approver if approver is not None else "policy:flow"
    ctx = build_decision_context(
        batch,
        decision=decision or (FLOW_GATE_ACTION if stage.get("kind") == "gate" else outcome),
        gate_kind=str(resolved_gate.get("kind", default_kind)),
        gate_name=str(resolved_gate.get("name", default_name)),
        stage_id=stage_id,
        visit=visit,
        outcome=outcome,
        timestamp=moment,
        identity_kind=_identity_kind(actor_name, identity_kind),
        identity_name=actor_name,
        dispatch_id=dispatch_id,
        to_stage=target if isinstance(target, str) else None,
        stage_retry=stage_retry,
        candidate_commit=candidate_commit,
        reason=reason,
        note=note,
    )
    history = cast(list[JsonObject], state.setdefault("history", []))
    entry: JsonObject = {
        "from_stage": stage_id,
        "outcome": outcome,
        "target": target,
        "dispatch_id": dispatch_id,
        "at": moment,
        **ctx,
    }
    if approver is not None:
        entry["approved_by"] = approver
    if unenforced_restrictions:
        entry["unenforced_restrictions"] = copy.deepcopy(unenforced_restrictions)
    history.append(entry)

    if not isinstance(target, str):
        if outcome == "blocked":
            blocker_reason = (
                reason.strip()
                if isinstance(reason, str) and reason.strip()
                else note.strip()
                if isinstance(note, str) and note.strip() and note.strip().lower() != "none"
                else "unspecified blocker"
            )
            _halt_batch(
                batch,
                state,
                "blocked_awaiting_resolution",
                {
                    "stage_id": stage_id,
                    "visit": visit,
                    "role": stage.get("role"),
                    "outcome": "blocked",
                    "reason": blocker_reason,
                    "dispatch_id": dispatch_id,
                    "report_sha256": report_sha256,
                    "failure_domain": failure_domain,
                    "recorded_at": moment,
                },
            )
        else:
            _halt_batch(batch, state, "unmapped_outcome", {"stage_id": stage_id, "outcome": outcome})
    elif target == "halt":
        _halt_batch(batch, state, "terminal_halt", {"stage_id": stage_id, "outcome": outcome})
    elif target == "end":
        completed_commit = cast(str | None, state.get("candidate_commit"))
        if repo is not None and isinstance(batch.get("worktree"), str):
            completed_commit = require_clean_delivery_state(repo, batch)
        elif isinstance(completed_commit, str):
            for item in cast(list[object], state.get("delivery_evidence") or []):
                if isinstance(item, Mapping) and item.get("candidate_commit") != completed_commit:
                    raise CoordinatorError(
                        "delivery evidence does not match pinned candidate_commit on flow completion",
                        remedy="re-run delivery stages on the current candidate commit",
                    )
        state["status"] = "completed"
        state["current_stage"] = None
        state["halt_reason"] = None
        state["halt_details"] = None
        state["completed_candidate_commit"] = completed_commit
        batch["state"] = "completed"
        batch.pop("next_action", None)
        batch.pop("required_next_role", None)
    elif target not in stages:
        _halt_batch(
            batch,
            state,
            "unmapped_outcome",
            {"stage_id": stage_id, "outcome": outcome, "target": target},
        )
    else:
        visits = cast(dict[str, int], state["visits"])
        current_visits = visits.get(target, 0)
        limit = visit_limit(contract, state, target)
        current_total = cast(int, state["total_transitions"])
        budget = total_transition_budget(contract, state)
        if current_visits + 1 > limit or current_total + 1 > budget:
            _halt_batch(
                batch,
                state,
                "max_visits_exhausted",
                {
                    "stage_id": target,
                    "visits": current_visits,
                    "max_visits": limit,
                    "total_transitions": current_total,
                    "total_budget": budget,
                    "from_stage": stage_id,
                    "outcome": outcome,
                },
            )
        else:
            state["current_stage"] = target
            visits[target] = current_visits + 1
            state["total_transitions"] = current_total + 1
            state["halt_reason"] = None
            state["halt_details"] = None
            batch["state"] = "awaiting-approval"
            batch["next_action"] = stage_next_action(batch)
            batch.pop("required_next_role", None)
    return {
        "status": state["status"],
        "current_stage": state["current_stage"],
        "target": target,
        "halt_reason": state["halt_reason"],
        "halt_details": state["halt_details"],
        "next_action": batch.get("next_action"),
        "flow_decision": ctx,
    }


def auto_stop_for_flow(
    batch: Mapping[str, object],
) -> tuple[str, str, JsonObject] | None:
    """Return `(category, reason, evidence)` when `approval_policy: auto` must pause a flow batch."""
    if not has_flow(batch):
        return None
    state = batch.get("flow_state")
    if not isinstance(state, dict):
        return None
    if state.get("status") == "halted":
        details = state.get("halt_details")
        evidence: JsonObject = dict(details) if isinstance(details, dict) else {}
        halt_reason = state.get("halt_reason")
        if halt_reason == "max_visits_exhausted":
            return ("budget-exhausted", "flow.max_visits", evidence)
        if halt_reason == "blocked_awaiting_resolution":
            evidence["halt_reason"] = halt_reason
            return ("no-automatic-route", "flow.blocked", evidence)
        if halt_reason == "ambiguous_external_outcome":
            evidence["halt_reason"] = halt_reason
            return ("no-automatic-route", "flow.retry-unsafe", evidence)
        evidence["halt_reason"] = halt_reason
        return ("no-automatic-route", "flow.halted", evidence)
    if state.get("status") == "running":
        stage = current_stage(batch)
        if stage is not None and stage.get("kind") == "gate":
            if stage.get("gate") == "review-gate":
                return None
            return (
                "no-automatic-route",
                "flow.human-approval",
                {"stage_id": state.get("current_stage"), "gate": stage.get("gate")},
            )
    return None


def gate_decision_packet(
    batch: Mapping[str, object], *, root: Path | None = None
) -> JsonObject | None:
    """Return a structured decision packet when a flow batch waits at a gate or resolution halt."""
    if not has_flow(batch):
        return None
    contract = cast(Mapping[str, object], batch.get("flow_contract") or {})
    state = cast(Mapping[str, object], batch.get("flow_state") or {})
    stage_id = current_stage_id(batch)
    stage = current_stage(batch)
    status = state.get("status")
    candidate = state.get("candidate_commit")
    batch_id = batch.get("batch_id")
    visit = _stage_visit(state, stage_id)
    stage_retry = _stage_retry_count(state, stage_id)
    run_context: JsonObject = {
        "batch_id": batch_id,
        "ticket": batch.get("ticket"),
        "branch": batch.get("branch"),
        "flow_name": contract.get("flow_name"),
        "contract_sha256": contract.get("contract_sha256"),
        "from_stage": stage_id,
        "to_stage": None,
        "visit": visit,
        "stage_retry": stage_retry,
        "candidate_commit": candidate,
    }
    if status == "running" and stage is not None and stage.get("kind") == "gate":
        gate_name = str(stage.get("gate", "human-approval"))
        if gate_name == "review-gate":
            return {
                "batch_id": batch_id,
                "ticket": batch.get("ticket"),
                "action": FLOW_GATE_ACTION,
                "flow_name": contract.get("flow_name"),
                "stage_id": stage_id,
                "visit": visit,
                "gate": {
                    "kind": "review-gate",
                    "name": gate_name,
                    "stage_id": stage_id,
                    "visit": visit,
                },
                "branch": batch.get("branch"),
                "worktree": batch.get("worktree"),
                "base_sha": batch.get("base_commit"),
                "snapshot_sha": candidate or batch.get("base_commit"),
                "candidate_sha": candidate,
                "changed_files": [],
                "checks": [],
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
                "run_context": run_context,
                "needs_attention": bool(batch.get("needs_attention", False)),
                "approval_reason": f"deterministic review-gate '{stage_id}' awaits evaluation",
                "next_command": (
                    f"coordinator.py batch review-gate --batch {batch_id} "
                    "--approved-by <actor> --approved-at <ISO-8601>"
                ),
                "options": list(flows.REVIEW_GATE_OUTCOMES),
            }
        packet: JsonObject = {
            "batch_id": batch_id,
            "ticket": batch.get("ticket"),
            "action": FLOW_GATE_ACTION,
            "flow_name": contract.get("flow_name"),
            "stage_id": stage_id,
            "visit": visit,
            "gate": {
                "kind": "human-approval",
                "name": gate_name,
                "stage_id": stage_id,
                "visit": visit,
            },
            "branch": batch.get("branch"),
            "worktree": batch.get("worktree"),
            "base_sha": batch.get("base_commit"),
            "snapshot_sha": candidate or batch.get("base_commit"),
            "candidate_sha": candidate,
            "changed_files": [],
            "checks": [],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
            "run_context": run_context,
            "needs_attention": bool(batch.get("needs_attention", False)),
            "approval_reason": f"human-approval flow gate '{stage_id}' requires a human decision",
            "next_command": (
                f"coordinator.py batch gate --batch {batch_id} "
                "--outcome approved|rejected --approved-by <human> --approved-at <ISO-8601>"
            ),
            "options": list(flows.GATE_OUTCOMES),
        }
        from harness.orchestration.workflow import pr_preparation

        if isinstance(stage_id, str) and pr_preparation.is_pr_confirmation_gate(batch, stage_id):
            packet.update(
                pr_preparation.decision_packet_fields(batch, stage_id, root=root)
            )
            packet["approval_reason"] = (
                f"human-approval PR confirmation gate '{stage_id}' requires revision-bound developer confirmation"
            )
        return packet
    if status == "halted" and state.get("halt_reason") in RESUMABLE_HALT_REASONS:
        halt_details = state.get("halt_details")
        details_dict = halt_details if isinstance(halt_details, dict) else {}
        blocked_reason = details_dict.get("reason")
        return {
            "batch_id": batch_id,
            "ticket": batch.get("ticket"),
            "action": "resume-stop",
            "flow_name": contract.get("flow_name"),
            "stage_id": stage_id,
            "visit": visit,
            "gate": {
                "kind": "recovery",
                "name": "resume-stop",
                "stage_id": stage_id,
                "visit": visit,
            },
            "halt_reason": state.get("halt_reason"),
            "halt_details": copy.deepcopy(details_dict),
            "blocked_reason": blocked_reason,
            "branch": batch.get("branch"),
            "worktree": batch.get("worktree"),
            "base_sha": batch.get("base_commit"),
            "snapshot_sha": candidate or batch.get("base_commit"),
            "candidate_sha": candidate,
            "changed_files": [],
            "checks": [],
            "risks": {"status": "none", "details": ""},
            "blockers": {
                "status": "present" if isinstance(blocked_reason, str) and blocked_reason else "none",
                "details": blocked_reason if isinstance(blocked_reason, str) else "",
            },
            "run_context": run_context,
            "needs_attention": bool(batch.get("needs_attention", False)),
            "approval_reason": (
                f"flow stage '{stage_id}' is halted ({state.get('halt_reason')}) and awaits resolution"
            ),
            "next_command": (
                f"coordinator.py batch resume-stop --batch {batch_id} "
                "--approved-by <human> --approved-at <ISO-8601> --note <resolution>"
            ),
            "options": ["resume-stop", "rewind", "abandon"],
        }
    return None


def decide_flow_gate(args: argparse.Namespace) -> JsonObject:
    """Resolve a `human-approval` gate stage of a flow batch; never approved by policy."""
    approval = _approval(args)
    if approval["approved_by"].startswith("policy:"):
        raise CoordinatorError(
            "a human-approval flow gate cannot be approved by a policy actor",
            remedy="pass --approved-by naming a human approver",
        )
    outcome = getattr(args, "outcome", None)
    if outcome not in flows.GATE_OUTCOMES:
        raise CoordinatorError(
            f"invalid flow gate outcome {outcome!r}",
            remedy=f"choose --outcome from {', '.join(flows.GATE_OUTCOMES)}",
        )
    note = args.note.strip() if _non_empty(getattr(args, "note", None)) else "none"
    repo = _repo(args)
    root = _state_root(args, repo)
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        batch = _load_batch(root, args.batch)
        if not has_flow(batch):
            raise CoordinatorError(
                f"batch {args.batch} is not a flow-graph batch",
                remedy="use batch gate only on batches created with .harness/flows.json or --flow",
            )
        from harness.orchestration.workflow.history import _validate_batch_integrity

        _validate_batch_integrity(root, batch)
        state = cast(JsonObject, batch["flow_state"])
        if state.get("status") != "running":
            raise CoordinatorError(
                f"flow batch is not running (status={state.get('status')!r})",
                remedy="inspect batch status before resolving a gate",
            )
        stage = current_stage(batch)
        stage_id = current_stage_id(batch)
        if stage is None or stage_id is None or stage.get("kind") != "gate":
            raise CoordinatorError(
                f"current flow stage {stage_id!r} is not a human-approval gate",
                remedy="dispatch and decide the active role stage before calling batch gate",
            )
        if stage.get("gate") == "review-gate":
            raise CoordinatorError(
                f"current flow stage {stage_id!r} is a deterministic review-gate, not a human-approval gate",
                remedy=f"evaluate it with: coordinator.py batch review-gate --batch {batch.get('batch_id')} "
                "--approved-by <actor> --approved-at <ISO-8601>",
            )
        open_entries = [
            item
            for item in cast(list[dict[str, object]], batch.get("dispatches", []))
            if isinstance(item, dict) and item.get("state") not in _SETTLED_ENTRY_STATES
        ]
        if open_entries:
            raise CoordinatorError(
                "cannot resolve flow gate while a stage dispatch is still open",
                remedy="finish or cancel the active dispatch first",
            )
        if batch.get("state") not in {"awaiting-approval", "paused"}:
            raise CoordinatorError(
                f"batch state {batch.get('state')!r} cannot resolve a flow gate",
                remedy="move the batch to awaiting-approval or paused before resolving the gate",
            )
        gate_name = str(stage.get("gate", "human-approval"))
        gate_candidate: str | None = None
        if outcome == "approved" and isinstance(batch.get("worktree"), str):
            from harness.orchestration.workflow import pr_preparation

            gate_candidate = require_clean_delivery_state(repo, batch)
            if pr_preparation.is_pr_confirmation_gate(batch, stage_id):
                pr_preparation.confirm_pr_gate(
                    repo,
                    root,
                    batch,
                    stage_id=stage_id,
                    visit=_stage_visit(state, stage_id),
                    requested_candidate=getattr(args, "candidate_commit", None),
                    head=gate_candidate,
                    approved_by=approval["approved_by"],
                    approved_at=approval["approved_at"],
                )
            elif isinstance(state.get("candidate_commit"), str):
                record_delivery_evidence(
                    batch,
                    stage_id=stage_id,
                    visit=_stage_visit(state, stage_id),
                    kind="gate",
                    role_or_gate=gate_name,
                    candidate_commit=gate_candidate,
                    dispatch_id=None,
                    report_sha256=None,
                    outcome="approved",
                    approved_by=approval["approved_by"],
                    approved_at=approval["approved_at"],
                )
        adv = advance(
            batch,
            outcome=str(outcome),
            moment=approval["approved_at"],
            approver=approval["approved_by"],
            decision=FLOW_GATE_ACTION,
            gate={"kind": "human-approval", "name": gate_name},
            note=note,
            candidate_commit=gate_candidate,
            identity_kind="human",
            repo=repo,
        )
        ctx = cast(JsonObject, adv["flow_decision"])
        batch.setdefault("coordinator_decisions", []).append(
            {
                "decision": FLOW_GATE_ACTION,
                "stage_id": stage_id,
                "outcome": outcome,
                "approved_by": approval["approved_by"],
                "approved_at": approval["approved_at"],
                "note": note,
                "gate": ctx["gate"],
                "timestamp": ctx["timestamp"],
                "identity": ctx["identity"],
                "run_context": ctx["run_context"],
                "reason": ctx["reason"],
            }
        )
        _safe_id(batch["batch_id"], "batch")
        _replace_record(
            ledger,
            BatchRecord.from_dict(batch),
            decision={
                "decision": FLOW_GATE_ACTION,
                "stage_id": stage_id,
                "outcome": outcome,
                "approver": {"kind": "human", "name": approval["approved_by"]},
                "approved_at": approval["approved_at"],
                "gate": ctx["gate"],
                "timestamp": ctx["timestamp"],
                "identity": ctx["identity"],
                "run_context": ctx["run_context"],
                "reason": ctx["reason"],
                "note": note,
            },
        )
        if batch.get("state") == "completed":
            release_flow_pins(repo, batch)
    return batch


def flow_progress(batch: Mapping[str, object]) -> JsonObject:
    """Build `{'segments': [...]}` for `batch list` from `flow_contract` and `flow_state`."""
    contract = cast(Mapping[str, object], batch["flow_contract"])
    state = cast(Mapping[str, object], batch["flow_state"])
    stages = cast(Mapping[str, Mapping[str, object]], contract["stages"])
    visits = cast(Mapping[str, int], state.get("visits", {}))
    current = state.get("current_stage")
    flow_status = state.get("status")
    segments: list[JsonObject] = []
    for stage_id, stage in stages.items():
        attempts = int(visits.get(stage_id, 0))
        if stage_id == current and flow_status == "running":
            status = "awaiting-decision" if stage.get("kind") == "gate" else "running"
        elif flow_status == "halted" and stage_id == current:
            status = "blocked"
        elif attempts > 0:
            status = "done"
        else:
            status = "waiting"
        if stage.get("kind") == "role":
            label = (
                "publish"
                if stage_purpose(stage) == "publish"
                else str(stage.get("role"))
            )
        else:
            label = str(stage.get("gate", stage_id))
        segments.append({"role": label, "status": status, "attempts": attempts})
    return {"segments": segments}


def verify_recovery_snapshots(repo: Path, batch: Mapping[str, object]) -> None:
    """Verify every resource snapshot pinned in `flow_contract.profiles`; fail-closed."""
    if not has_flow(batch):
        return
    contract = cast(Mapping[str, object], batch["flow_contract"])
    profiles = cast(Mapping[str, Mapping[str, object]], contract.get("profiles", {}))
    if not profiles:
        return
    with resource_snapshots.store_lock(repo.resolve()) as store:
        for prof_name, prof in sorted(profiles.items()):
            snapshot_id = prof.get("snapshot")
            if not isinstance(snapshot_id, str):
                raise CoordinatorError(
                    f"flow_contract profile '{prof_name}' has no snapshot id",
                    remedy="restore the immutable flow_contract before recovery",
                )
            problems = profile_lock.verify_snapshot(store, snapshot_id)
            if problems:
                raise CoordinatorError(
                    f"pinned snapshot {snapshot_id} for profile '{prof_name}' is not intact: "
                    f"{problems[0]}",
                    remedy="restore the original pinned snapshot; recovery never re-reads "
                    ".harness/flows.json",
                )


def check_resume_allowed(batch: Mapping[str, object]) -> None:
    """Refuse `batch resume-stop` when a flow batch halted on a limit or terminal halt."""
    if not has_flow(batch):
        return
    state = batch.get("flow_state")
    if isinstance(state, dict) and state.get("status") == "halted":
        reason = state.get("halt_reason")
        if reason in RESUMABLE_HALT_REASONS:
            return
        raise CoordinatorError(
            f"cannot resume a halted flow batch (halt_reason={reason!r}); "
            "limits and terminal halts cannot be bypassed by resume-stop",
            remedy="inspect flow_state.halt_details; use batch rewind only to an already-reached "
            "stage with remaining visit budget, or abandon the batch",
        )


_AMBIGUOUS_EXECUTION_STATES = frozenset(
    {"launching", "running", "stopping", "unknown", "lost"}
)
_AMBIGUOUS_RUNTIME_FAILURE_KINDS = frozenset({"timeout", "worker-exited-without-report"})
_AMBIGUOUS_FAILURE_DOMAINS = frozenset({"timeout", "unknown", "cancelled"})
_READ_ONLY_FLOW_ROLES = frozenset(
    {
        "architect",
        *REVIEW_ROLES,
        *RUNNER_OWNED_ROLES,
        "verification",
        PR_PREPARATION_ROLE,
    }
)
_NETWORK_COMMAND_RE = re.compile(
    r"\b(?:git\s+push|curl|wget|gh\s+(?:pr|release|issue)|npm\s+publish|cargo\s+publish|twine\s+upload)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RetrySafetyVerdict:
    """Fail-closed safety assessment for retrying a flow stage automatically."""

    safe: bool
    ambiguous_external_action: bool
    reason: str
    details: str
    evidence: JsonObject

    def to_dict(self) -> JsonObject:
        return {
            "safe": self.safe,
            "ambiguous_external_action": self.ambiguous_external_action,
            "reason": self.reason,
            "details": self.details,
            "evidence": copy.deepcopy(self.evidence),
        }


def verify_clean_worktree(
    repo: Path, worktree: Path | str, expected_commit: str | None = None
) -> str:
    """Verify `worktree` is a clean Git checkout (ignoring runtime paths) at `expected_commit`."""
    del repo
    checkout = Path(worktree).resolve()
    if not checkout.is_dir():
        raise CoordinatorError(
            f"flow worktree does not exist: {checkout}",
            remedy="restore the batch worktree before continuing",
        )
    try:
        actual = _git(checkout, "rev-parse", "--verify", "HEAD^{commit}")
    except CoordinatorError as exc:
        raise CoordinatorError(
            f"flow worktree is not a valid git checkout: {checkout}",
            remedy="use a real git worktree on the batch branch",
        ) from exc
    status = _git(checkout, "status", "--porcelain", "--untracked-files=normal")
    mutable_paths: list[str] = []
    for line in status.splitlines():
        path = line[3:].split(" -> ", 1)[-1].replace("\\", "/")
        if not path.startswith(RUNTIME_PATH_PREFIXES):
            mutable_paths.append(path)
    if mutable_paths:
        raise CoordinatorError(
            "flow worktree is dirty; mutable files outside runtime paths: "
            + ", ".join(mutable_paths),
            remedy="commit or resolve the dirty files before continuing this flow stage",
        )
    if expected_commit is not None and actual != expected_commit:
        raise CoordinatorError(
            f"flow worktree HEAD {actual} does not match expected commit {expected_commit}",
            remedy="align the worktree to the pinned candidate commit or re-run previous gates",
        )
    return actual


def _role_mode(batch: Mapping[str, object], role_name: str) -> str:
    manifest = pinned_role_manifest(batch, role_name)
    if isinstance(manifest, dict) and isinstance(manifest.get("mode"), str):
        return str(manifest["mode"])
    return "read-only" if role_name in _READ_ONLY_FLOW_ROLES else "write"


def _is_local_tooling_blocker(report: Mapping[str, object] | None) -> bool:
    if not isinstance(report, Mapping):
        return False
    tb = report.get("tooling_blocker")
    if not isinstance(tb, Mapping):
        return False
    tool = tb.get("tool")
    command = tb.get("command")
    message = tb.get("message")
    if not (
        isinstance(tool, str)
        and tool.strip()
        and isinstance(command, str)
        and command.strip()
        and isinstance(message, str)
        and message.strip()
    ):
        return False
    return _NETWORK_COMMAND_RE.search(command) is None


def _has_failed_check(report: Mapping[str, object] | None) -> bool:
    checks = report.get("checks_run") if isinstance(report, Mapping) else None
    return isinstance(checks, list) and any(
        isinstance(check, Mapping) and check.get("result") == "fail" for check in checks
    )


def assess_retry_safety(
    repo: Path,
    root: Path,
    batch: Mapping[str, object],
    dispatch: Mapping[str, object],
    *,
    status: Mapping[str, object] | None = None,
    report: Mapping[str, object] | None = None,
    target_stage: str | None = None,
    config: Mapping[str, object] | None = None,
    reason_category: str | None = None,
) -> RetrySafetyVerdict:
    """Fail-closed evaluation of whether retrying a flow stage automatically is safe."""
    del root
    from harness.orchestration import operational_guards

    def deny(reason: str, details: str, *, ambiguous: bool = True, **ev: object) -> RetrySafetyVerdict:
        return RetrySafetyVerdict(
            safe=False,
            ambiguous_external_action=ambiguous,
            reason=reason,
            details=details,
            evidence=dict(ev),
        )

    st: Mapping[str, object] = status if isinstance(status, Mapping) else {}
    raw_rf = st.get("runtime_failure")
    rf: Mapping[str, object] = raw_rf if isinstance(raw_rf, Mapping) else {}
    raw_exec = st.get("execution")
    exec_obj: Mapping[str, object] = raw_exec if isinstance(raw_exec, Mapping) else {}

    # 1. Live/unknown worker or unfinished/lost execution.
    if st.get("state") in LIVE_DISPATCH_STATES:
        return deny(
            "live-worker",
            f"dispatch status state is {st.get('state')!r}; worker may still be running",
            status_state=st.get("state"),
        )
    if st.get("worker_state") in {"live", "unknown"}:
        return deny(
            "unknown-worker-state",
            f"worker_state is {st.get('worker_state')!r}",
            worker_state=st.get("worker_state"),
        )
    exec_state = st.get("execution_state") or exec_obj.get("state")
    if exec_state in _AMBIGUOUS_EXECUTION_STATES:
        return deny(
            "ambiguous-execution-state",
            f"execution_state is {exec_state!r}",
            execution_state=exec_state,
        )

    # 2. Ambiguous runtime failure.
    rf_kind = rf.get("kind")
    if rf_kind in _AMBIGUOUS_RUNTIME_FAILURE_KINDS:
        return deny(
            f"runtime-failure-{rf_kind}",
            f"runtime_failure.kind is {rf_kind!r}; external side effects cannot be ruled out",
            runtime_failure_kind=rf_kind,
        )
    if rf_kind == "runtime-unavailable" and rf.get("worker_started") is not False:
        return deny(
            "runtime-unavailable-unproven-start",
            "runtime-unavailable without worker_started=False cannot prove the worker did not start",
            worker_started=rf.get("worker_started"),
        )

    # 3. Publish purpose.
    if dispatch.get("purpose") == "publish" and not (
        rf.get("worker_started") is False or rf.get("pre_push") is True
    ):
        return deny(
            "publish-ambiguous-external-action",
            "publish dispatch failure without proven pre-push refusal requires human involvement",
            purpose="publish",
        )

    # 4. QA stages / failure domain ambiguity.
    rep = report if isinstance(report, Mapping) else None
    raw_qa = rep.get("qa_stages") if rep is not None else None
    qa_stages: Mapping[str, object] = raw_qa if isinstance(raw_qa, Mapping) else {}
    raw_diag = qa_stages.get("diagnosis")
    diagnosis: Mapping[str, object] = raw_diag if isinstance(raw_diag, Mapping) else {}
    diag_category = diagnosis.get("category") or qa_stages.get("diagnosis_category")
    if qa_stages.get("code_checks_started") == "unknown":
        return deny(
            "qa-checks-unknown",
            "qa_stages.code_checks_started is 'unknown'",
            code_checks_started="unknown",
        )
    if diag_category == "unknown":
        return deny(
            "qa-diagnosis-unknown",
            "qa_stages diagnosis category is 'unknown'",
            diagnosis_category="unknown",
        )
    raw_rep_failure = rep.get("failure") if rep is not None else None
    rep_failure: Mapping[str, object] = (
        raw_rep_failure if isinstance(raw_rep_failure, Mapping) else {}
    )
    failure_domain = rep_failure.get("domain") or st.get("failure_domain")
    if failure_domain in _AMBIGUOUS_FAILURE_DOMAINS:
        return deny(
            f"failure-domain-{failure_domain}",
            f"failure_domain is {failure_domain!r}",
            failure_domain=failure_domain,
        )

    # 5. Write role blocked/failed without confirmed local tooling blocker or worker_started=False.
    role_name = str(dispatch.get("role") or "")
    mode = _role_mode(batch, role_name)
    report_outcome = rep.get("outcome") if rep is not None else None
    worker_not_started = rf.get("worker_started") is False
    has_tooling = _is_local_tooling_blocker(rep)
    if (
        mode == "write"
        and report_outcome in {"blocked", "failed"}
        and not has_tooling
        and not worker_not_started
    ):
        return deny(
            "write-role-blocked-unproven",
            f"write role '{role_name}' ended {report_outcome!r} without proven non-start or local tooling blocker",
            role=role_name,
            outcome=report_outcome,
        )

    # 6. Open attention.
    if batch.get("needs_attention") is True:
        return deny(
            "needs-attention",
            f"batch has open needs_attention ({batch.get('attention_reason')})",
            ambiguous=False,
            attention_reason=batch.get("attention_reason"),
        )

    # 7. Dirty worktree check.
    worktree = batch.get("worktree")
    actual_head: str | None = None
    if isinstance(worktree, str) and worktree.strip():
        try:
            actual_head = verify_clean_worktree(repo, worktree)
        except CoordinatorError as exc:
            return deny("dirty-worktree", exc.message, ambiguous=True)

    # 8. Budget limits.
    raw_contract = batch.get("flow_contract")
    contract: Mapping[str, object] = raw_contract if isinstance(raw_contract, Mapping) else {}
    raw_state = batch.get("flow_state")
    state: Mapping[str, object] = raw_state if isinstance(raw_state, Mapping) else {}
    raw_stages = contract.get("stages")
    stages: Mapping[str, object] = raw_stages if isinstance(raw_stages, Mapping) else {}
    stage_id = target_stage or current_stage_id(batch)
    max_infra = (
        core_config._attention_policy(cast(JsonObject, config))["max_infrastructure_retries"]
        if isinstance(config, Mapping)
        else 2
    )
    stage = stages.get(stage_id) if isinstance(stage_id, str) else None
    # A QA report that does not prove a code defect waits for a human whatever the budget is.
    if _is_bypassed_qa(role_name, reason_category):
        return deny(
            "qa-block-bypass",
            "QA worked around a block, so its report is no evidence; a human decides the rerun",
            ambiguous=False,
            reason_category=reason_category,
        )
    returns_red = _returns_red_report(stage, role_name, rep)
    if role_name == "qa" and returns_red and not _has_failed_check(rep):
        return deny(
            "qa-without-failed-check",
            "QA failed, but no code check did; a human decides who fixes the cause",
            ambiguous=False,
            failed_stage=qa_stages.get("failed_stage"),
            diagnosis_category=diag_category,
        )
    follows_edge = report_outcome == "completed" or returns_red
    if _stage_retry_count(state, stage_id) >= max_infra and not (
        follows_edge and isinstance(stage_id, str)
    ):
        return deny(
            "max-infrastructure-retries",
            f"stage '{stage_id}' reached max_infrastructure_retries ({max_infra})",
            ambiguous=False,
            stage_id=stage_id,
            max_infrastructure_retries=max_infra,
        )
    recorded = cast(list[JsonObject], batch.get("coordinator_decisions", []))
    tooling_streak = operational_guards.tooling_retry_streak(recorded)
    if has_tooling and tooling_streak >= operational_guards.MAX_CONSECUTIVE_TOOLING_RETRIES:
        return deny(
            "tooling-retry-limit",
            f"consecutive tooling retries exhausted ({tooling_streak})",
            ambiguous=False,
            tooling_streak=tooling_streak,
        )

    # --- Confirmed safe cases ---

    # Safe 1: Proven non-start on clean worktree at snapshot_commit.
    if worker_not_started:
        snap = dispatch.get("snapshot_commit")
        if isinstance(snap, str) and actual_head is not None and actual_head != snap:
            return deny(
                "snapshot-head-mismatch",
                f"worktree HEAD {actual_head} does not match snapshot_commit {snap}",
                ambiguous=True,
            )
        return RetrySafetyVerdict(
            safe=True,
            ambiguous_external_action=False,
            reason="worker-not-started",
            details="runtime confirmed worker never started on a clean worktree",
            evidence={"snapshot_commit": snap, "head": actual_head},
        )

    # Safe 2: Explicit graph transition on['changes_requested'] on a clean completed report, a red QA
    # or a red mutation-qa.
    if follows_edge and isinstance(stage_id, str) and stage_id in stages:
        raw_on = stage.get("on") if isinstance(stage, Mapping) else None
        on_map: Mapping[str, object] = raw_on if isinstance(raw_on, Mapping) else {}
        next_target = on_map.get("changes_requested")
        if isinstance(next_target, str) and next_target in stages:
            raw_visits = state.get("visits")
            visits: Mapping[str, object] = raw_visits if isinstance(raw_visits, Mapping) else {}
            raw_used = visits.get(next_target, 0)
            used = raw_used if isinstance(raw_used, int) and not isinstance(raw_used, bool) else 0
            limit = visit_limit(contract, state, next_target)
            raw_total = state.get("total_transitions", 0)
            total = (
                raw_total if isinstance(raw_total, int) and not isinstance(raw_total, bool) else 0
            )
            budget = total_transition_budget(contract, state)
            if used + 1 <= limit and total + 1 <= budget:
                return RetrySafetyVerdict(
                    safe=True,
                    ambiguous_external_action=False,
                    reason="explicit-changes-requested",
                    details=f"explicit graph edge {stage_id}.on.changes_requested -> {next_target}",
                    evidence={"from_stage": stage_id, "to_stage": next_target, "head": actual_head},
                )
            return deny(
                "max-visits-exhausted",
                f"transition {stage_id} -> {next_target} would exceed visit or transition budget",
                ambiguous=False,
                target=next_target,
                visits=used,
                max_visits=limit,
            )

    # Safe 3: Read-only role with confirmed idempotent operational reason.
    if mode == "read-only":
        if (
            qa_stages.get("failed_stage") == "preparation"
            and qa_stages.get("code_checks_started") == "not_started"
            and diag_category == "infrastructure"
        ):
            return RetrySafetyVerdict(
                safe=True,
                ambiguous_external_action=False,
                reason="read-only-preparation-infrastructure",
                details="read-only role failed in infrastructure preparation before checks started",
                evidence={"role": role_name, "failed_stage": "preparation"},
            )
        dispatch_id = dispatch.get("dispatch_id")
        pressure = any(
            isinstance(item, Mapping)
            and item.get("dispatch_id") == dispatch_id
            and item.get("level") == "critical"
            for item in cast(list[object], batch.get("context_pressure", []))
        )
        if pressure:
            return RetrySafetyVerdict(
                safe=True,
                ambiguous_external_action=False,
                reason="read-only-context-pressure",
                details="read-only role stopped under recorded critical context pressure",
                evidence={"role": role_name, "dispatch_id": dispatch_id},
            )
        if has_tooling:
            return RetrySafetyVerdict(
                safe=True,
                ambiguous_external_action=False,
                reason="read-only-tooling-blocker",
                details="read-only role reported a structured local tooling blocker",
                evidence={"role": role_name},
            )

    # Safe 4: Write role with structured local non-network tooling blocker on clean commit.
    if mode == "write" and has_tooling:
        rep_commit = rep.get("commit_sha") if rep is not None else None
        if isinstance(rep_commit, str) and actual_head is not None and actual_head != rep_commit:
            return deny(
                "report-commit-mismatch",
                f"worktree HEAD {actual_head} does not match report commit {rep_commit}",
                ambiguous=True,
            )
        return RetrySafetyVerdict(
            safe=True,
            ambiguous_external_action=False,
            reason="write-local-tooling-blocker",
            details="write role reported a structured local non-network tooling blocker on clean commit",
            evidence={"role": role_name, "head": actual_head},
        )

    return deny(
        "unproven-retry-safety",
        "retry safety could not be confirmed from recorded facts",
        ambiguous=True,
        role=role_name,
        outcome=report_outcome,
    )


def prepare_stage_retry(
    batch: JsonObject,
    *,
    moment: str,
    approver: str,
    note: str | None = None,
    reason: str | None = None,
    max_retries: int | None = None,
    dispatch_id: str | None = None,
    gate_kind: str = "recovery",
    gate_name: str = "resume-stop",
    decision: str = "resume-stop",
    candidate_commit: str | None = None,
    identity_kind: str | None = None,
) -> JsonObject:
    """Re-open the current flow stage for retry without altering monotonic `visits`."""
    contract = cast(JsonObject, batch["flow_contract"])
    state = cast(JsonObject, batch["flow_state"])
    stages = cast(dict[str, JsonObject], contract["stages"])
    stage_id = cast(str | None, state.get("current_stage"))
    if not isinstance(stage_id, str) or stage_id not in stages:
        raise CoordinatorError(
            "flow batch has no active current_stage to retry",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    retries = cast(dict[str, int], state.setdefault("stage_retries", {}))
    current_retries = _stage_retry_count(state, stage_id)
    limit = flows.MAX_VISITS if max_retries is None else max_retries
    if current_retries + 1 > limit:
        raise CoordinatorError(
            f"cannot retry flow stage {stage_id!r}: stage retry budget exhausted "
            f"({current_retries}/{limit})",
            remedy="resolve the underlying failure or abandon the batch",
        )
    new_count = current_retries + 1
    retries[stage_id] = new_count
    prev_details = state.get("halt_details")
    resolved_reason = reason
    if not resolved_reason and isinstance(prev_details, dict):
        raw_reason = prev_details.get("reason")
        if isinstance(raw_reason, str) and raw_reason.strip():
            resolved_reason = raw_reason.strip()
    state["status"] = "running"
    state["halt_reason"] = None
    state["halt_details"] = None
    batch["state"] = "awaiting-approval"
    batch["next_action"] = stage_next_action(batch)
    batch.pop("required_next_role", None)
    visit = _stage_visit(state, stage_id)
    ctx = build_decision_context(
        batch,
        decision=decision,
        gate_kind=gate_kind,
        gate_name=gate_name,
        stage_id=stage_id,
        visit=visit,
        outcome="stage_retry",
        timestamp=moment,
        identity_kind=_identity_kind(approver, identity_kind),
        identity_name=approver,
        dispatch_id=dispatch_id,
        to_stage=stage_id,
        stage_retry=new_count,
        candidate_commit=candidate_commit,
        reason=resolved_reason,
        note=note,
    )
    entry: JsonObject = {
        "from_stage": stage_id,
        "outcome": "stage_retry",
        "target": stage_id,
        "dispatch_id": dispatch_id,
        "at": moment,
        "approved_by": approver,
        **ctx,
    }
    cast(list[JsonObject], state.setdefault("history", [])).append(entry)
    return {
        "status": state["status"],
        "current_stage": stage_id,
        "stage_retry": new_count,
        "next_action": batch.get("next_action"),
        "flow_decision": ctx,
    }


def prepare_rewind(
    batch: JsonObject,
    target: str,
    *,
    moment: str,
    approver: str | None = None,
    note: str | None = None,
    reason: str | None = None,
    candidate_commit: str | None = None,
) -> str:
    """Rewind a flow batch to an already-reached stage without resetting monotonic visit counts."""
    contract = cast(JsonObject, batch["flow_contract"])
    state = cast(JsonObject, batch["flow_state"])
    stages = cast(dict[str, JsonObject], contract["stages"])
    if target not in stages:
        known = ", ".join(sorted(stages))
        raise CoordinatorError(
            f"unknown flow rewind stage {target!r} (defined: {known})",
            remedy=f"choose --to from the pinned flow stages: {known}",
        )
    visits = cast(dict[str, int], state["visits"])
    used = int(visits.get(target, 0))
    if used < 1:
        raise CoordinatorError(
            f"cannot rewind to unreached flow stage {target!r}",
            remedy="choose a stage this flow run has already visited",
        )
    limit = effective_limit(stages[target])
    if used >= limit:
        raise CoordinatorError(
            f"cannot rewind to flow stage {target!r}: visit budget exhausted ({used}/{limit})",
            remedy="visits are strictly monotonic and rewind cannot bypass max_visits; "
            "choose another reached stage with remaining budget or abandon the batch",
        )
    current_total = cast(int, state["total_transitions"])
    budget = total_transition_budget(contract, state)
    if current_total + 1 > budget:
        raise CoordinatorError(
            f"cannot rewind flow batch: total transition budget exhausted ({current_total}/{budget})",
            remedy="abandon the batch and plan a new run",
        )
    prev_stage = cast(str | None, state.get("current_stage"))
    state["status"] = "running"
    state["current_stage"] = target
    visits[target] = used + 1
    state["total_transitions"] = current_total + 1
    state["halt_reason"] = None
    state["halt_details"] = None
    actor_name = approver if approver is not None else "policy:flow"
    ctx = build_decision_context(
        batch,
        decision="rewind",
        gate_kind="recovery",
        gate_name="rewind",
        stage_id=prev_stage,
        visit=used + 1,
        outcome="rewind",
        timestamp=moment,
        identity_kind=_identity_kind(actor_name),
        identity_name=actor_name,
        dispatch_id=None,
        to_stage=target,
        stage_retry=_stage_retry_count(state, target),
        candidate_commit=candidate_commit,
        reason=reason,
        note=note,
    )
    entry: JsonObject = {
        "from_stage": prev_stage,
        "outcome": "rewind",
        "target": target,
        "dispatch_id": None,
        "at": moment,
        **ctx,
    }
    if approver is not None:
        entry["approved_by"] = approver
    cast(list[JsonObject], state.setdefault("history", [])).append(entry)
    next_action = stage_next_action(batch)
    if next_action is None:
        raise CoordinatorError(
            f"rewound flow stage {target!r} produced no next_action",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    return next_action


def lifecycle_summary(batch: Mapping[str, object]) -> JsonObject | None:
    """Return a compact flow summary for `lifecycle_view`, or None for legacy batches."""
    if not has_flow(batch):
        return None
    contract = cast(Mapping[str, object], batch["flow_contract"])
    state = cast(Mapping[str, object], batch.get("flow_state") or {})
    halt_details = state.get("halt_details")
    blocked_reason = (
        halt_details.get("reason")
        if isinstance(halt_details, dict) and isinstance(halt_details.get("reason"), str)
        else None
    )
    stage_retries = state.get("stage_retries")
    return {
        "flow_name": contract.get("flow_name"),
        "status": state.get("status"),
        "current_stage": state.get("current_stage"),
        "halt_reason": state.get("halt_reason"),
        "blocked_reason": blocked_reason,
        "candidate_commit": state.get("candidate_commit"),
        "stage_retries": dict(stage_retries) if isinstance(stage_retries, dict) else {},
        "total_transitions": state.get("total_transitions"),
    }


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
