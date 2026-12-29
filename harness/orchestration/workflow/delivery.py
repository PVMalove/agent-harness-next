"""Carrying an approved brief: hand-off to a transport, and following it to publication.

`dispatch.py` decides whether a brief may exist and writes it; from here on the brief is fixed.
These commands only move it: they check out the worktree a role will work in, hand the file to the
selected transport, watch the dispatch while it runs, and publish the accepted candidate.  None of
them may widen scope, re-approve a transition or edit the brief.

The reads of a running worker live in `observation.py` and the publish push in `publication.py`;
their commands are re-exported here, where the coordinator and the console import them.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness.orchestration import (
    container_executor,
    operational_hold,
    runtime_access,
    runtime_client,
    runtime_probe,
)
from harness.errors import INTERNAL_INVARIANT_REMEDY
from harness.fmea.ids import FmeaId
from harness.storage import storage_path
from harness.orchestration.core import config as core_config
from harness.orchestration.core import role_compatibility
from harness.adapters import modern_web_guidance
from harness.orchestration.core.developer_skill import developer_skill
from harness.orchestration.core.logging_context import (
    extract_enrich_fields,
    log_context,
    log_guard_event,
)
from harness.orchestration.core import state_view
from harness.orchestration.core import utils
from harness.orchestration.core.config import (
    _attention_policy,
    _context_advisory,
    _execution_policy,
)
from harness.orchestration.core.constants import (
    LIVE_DISPATCH_STATES,
    REVIEW_CONTEXT_PREFIX,
    REVIEW_ROLES,
    ROLE_TRANSPORTS,
    RUNNER_OWNED_ROLES,
    RUNTIME_PATH_PREFIXES,
)
from harness.orchestration.core.git_utils import (
    _changed_files_between,
    _commit_changed_files,
    _git,
)
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _canonical,
    _repo,
    _safe_id,
    _sanitise,
    _silent_seconds,
)
from harness.orchestration.core.workspace import (
    _agent_inbox,
    _prepare_agent_inbox,
)
from harness.orchestration.ledger.ledger_ops import (
    open_state_repository,
    read_state,
    read_state_record,
    LedgerBusyError,
    _ledger_errors,
    _ledger_lock,
    _load_batch,
    _load_context_package,
    _load_dispatch,
    _load_dispatch_status,
    _records_root,
    _replace_record,
    _state_root,
)
from harness.orchestration.ledger.lifecycle import (
    FORCE_RELEASE_COMMAND,
    BatchRecord,
    DispatchRecord,
    DispatchStatusRecord,
    LifecycleLedger,
)
from harness.orchestration.runtime_attestation import ISSUE_WORKTREE_WRITER_ROLES
from harness.orchestration.worker_observation import PROTOCOL
from harness.orchestration.workflow import execution_reaction, flow_execution, preserved_progress
from harness.orchestration.workflow import startup as worker_startup
from harness.orchestration.workflow.attention import _flag_stale_dispatch
from harness.orchestration.workflow.history import (
    _validate_batch_integrity,
    _validate_dispatch,
)
from harness.orchestration.workflow.observation import (
    IN_PROCESS_STREAM_REASON as IN_PROCESS_STREAM_REASON,
)
from harness.orchestration.workflow.observation import (
    observe_dispatch as observe_dispatch,
)
from harness.orchestration.workflow.observation import (
    observed_execution as observed_execution,
)
from harness.orchestration.workflow.observation import (
    respond_native_permission as respond_native_permission,
)
from harness.orchestration.workflow.publication import (
    PUBLISH_PUSH_TIMEOUT_SECONDS as PUBLISH_PUSH_TIMEOUT_SECONDS,
)
from harness.orchestration.workflow.publication import (
    publish_dispatch as publish_dispatch,
)
from harness.orchestration.workflow.recovery import verified_checkout
from harness.orchestration.worktree_session import require_in_process_artifacts
from harness.orchestration.worktree_lifecycle import require_committable_worktree

_logger = logging.getLogger(__name__)
_poll_logger = logging.getLogger("harness.orchestration.poll.dispatch_wait")
_SOURCE_CONTEXT = "harness.orchestration.workflow.delivery"


def _worker_brief_path(repo: Path, root: Path, dispatch: JsonObject) -> Path:
    """Export the validated store record for a worker that needs an ordinary file.

    The store remains authoritative. The copy survives send and is never replaced: a conflicting
    copy is an integrity failure, not permission to change the approved worker contract.
    """
    name = f"{_safe_id(dispatch['dispatch_id'], 'dispatch')}.json"
    if not open_state_repository(root).capabilities.exports_worker_briefs:
        return _records_root(root) / DispatchRecord.directory / name
    _prepare_agent_inbox(repo)
    path = storage_path(repo, "scratch", "briefs", name)
    path.parent.mkdir(parents=True, exist_ok=True)
    expected = _canonical(dispatch).encode("utf-8")
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(expected)
    except FileExistsError:
        if path.is_symlink() or not path.is_file() or path.read_bytes() != expected:
            raise CoordinatorError(
                "the exported worker brief differs from its approved store record",
                remedy="inspect the conflicting brief export before retrying; never edit the approved dispatch",
            ) from None
    path.chmod(0o400)
    return path


def _export_review_context(repo: Path, root: Path, dispatch: JsonObject) -> None:
    """Publish the pinned review package in the container's existing read-only storage."""
    dispatch_id = _safe_id(dispatch["dispatch_id"], "dispatch")
    package = _load_context_package(root, dispatch["context_package_id"])
    content = _canonical(package).encode("utf-8")
    try:
        path = storage_path(repo, "runs", f"{REVIEW_CONTEXT_PREFIX}{dispatch_id}.json")
        if path.parent.resolve() != path.parent or path.is_symlink():
            raise ValueError("review context export path is symlinked")
        if path.exists():
            if path.is_file() and path.read_bytes() == content:
                return
            raise ValueError(
                "the exported review context differs from its pinned package"
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            dir=path.parent, prefix=".review-context-"
        ) as staging:
            staged = Path(staging) / path.name
            staged.write_bytes(content)
            staged.chmod(0o400)
            os.replace(staged, path)
    except (OSError, ValueError) as exc:
        raise CoordinatorError(
            f"cannot export pinned review context: {exc}",
            remedy="inspect the project's runs directory and repeat send for the same dispatch",
        ) from exc


def _validate_checkout(
    checkout: Path, candidate: str, base: str | None, scope: list[str]
) -> None:
    if not checkout.is_dir():
        log_guard_event(
            _logger,
            "delivery.checkout_invalid",
            "review checkout does not exist: %s",
            checkout,
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            reason="missing",
        )
        raise CoordinatorError(
            f"review checkout does not exist: {checkout}",
            remedy=f"pass --checkout pointing at an existing worktree, not {checkout}",
        )
    try:
        actual = _git(checkout, "rev-parse", "--verify", "HEAD^{commit}")
    except CoordinatorError as exc:
        log_guard_event(
            _logger,
            "delivery.checkout_invalid",
            "review checkout is not a git worktree: %s",
            checkout,
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            reason="not_git_worktree",
        )
        raise CoordinatorError(
            "review checkout is not a git worktree",
            remedy="pass --checkout pointing at a real git worktree",
        ) from exc
    if actual != candidate:
        log_guard_event(
            _logger,
            "delivery.checkout_invalid",
            "review checkout HEAD does not match pinned candidate commit",
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            reason="head_mismatch",
        )
        raise CoordinatorError(
            "review checkout HEAD does not match the pinned candidate commit",
            remedy="checkout the pinned candidate commit in the review worktree before sending this dispatch",
        )
    # Ignored virtual environments and tool caches do not alter the pinned candidate.  Treating
    # them as a dirty review checkout sends the coordinator into needless recovery/review loops.
    status = _git(checkout, "status", "--porcelain", "--untracked-files=normal")
    mutable_paths = []
    for line in status.splitlines():
        path = line[3:].split(" -> ", 1)[-1].replace("\\", "/")
        if not path.startswith(RUNTIME_PATH_PREFIXES):
            mutable_paths.append(path)
    if mutable_paths:
        log_guard_event(
            _logger,
            "delivery.checkout_invalid",
            "review checkout is dirty (%s mutable file(s))",
            len(mutable_paths),
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            reason="dirty",
            mutable_count=len(mutable_paths),
        )
        raise CoordinatorError(
            "review checkout must be clean; mutable files are outside the pinned scope: "
            + ", ".join(mutable_paths),
            fmea=FmeaId.REVIEW_CHECKOUT_DIRTY,
        )
    actual_files = (
        _changed_files_between(checkout, base, candidate)
        if base
        else _commit_changed_files(checkout, candidate)
    )
    if actual_files != scope:
        log_guard_event(
            _logger,
            "delivery.checkout_invalid",
            "review checkout changed files do not match immutable review scope",
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            reason="scope_mismatch",
        )
        raise CoordinatorError(
            "review checkout changed files do not match the immutable review scope",
            remedy="the review checkout's changed files must exactly match the immutable review scope; re-checkout the pinned candidate",
        )


class AdapterUnavailable(CoordinatorError):
    """The OS refused to start the adapter; no worker was handed a brief."""


def _run_adapter(command: list[str], *, cwd: Path | None = None) -> JsonObject | None:
    """Hand the brief to a project runtime adapter.

    The adapter contract bounds the call: the adapter returns after it starts the worker. A worker
    session has no fixed duration, so no timeout is set here.
    """
    try:
        # Windows consoles default to a legacy ANSI codepage: without an explicit encoding a
        # UTF-8 adapter message is mojibaked before it ever reaches the coordinator error.
        result = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        raise AdapterUnavailable(
            f"runtime adapter could not be started: {exc}",
            remedy="make the runtime adapter executable (or pass a .py adapter) and send the "
            "dispatch again; nothing was handed off",
        ) from exc
    if result.returncode != 0:
        detail = _sanitise((result.stderr or result.stdout).strip())
        try:
            refused = json.loads(result.stdout)
        except (ValueError, TypeError):
            refused = None
        error_type = (
            AdapterUnavailable
            if (
                isinstance(refused, dict)
                and refused.get("protocol") == PROTOCOL
                and refused.get("worker_started") is False
            )
            else CoordinatorError
        )
        raise error_type(
            f"runtime adapter rejected dispatch: {detail}",
            remedy=f"inspect the runtime adapter's rejection above: {detail}",
        )

    # Legacy adapters may print nothing or plain text. They remain usable, with no invented
    # observation capability. Structured receipts are preserved for the local monitor.
    try:
        receipt = json.loads(result.stdout)
    except (ValueError, TypeError):
        return None
    if not isinstance(receipt, dict):
        return None
    allowed = {
        "protocol",
        "dispatch_id",
        "worker_started",
        "launch_id",
        "runtime_session_id",
        "log_path",
        "terminal_path",
        "visibility",
    }
    safe: JsonObject = {
        key: _sanitise(value)[:4096] if isinstance(value, str) else value
        for key, value in receipt.items()
        if key in allowed and isinstance(value, (str, bool, int))
    }
    if isinstance(receipt.get("process"), dict):
        safe["process"] = {
            key: value
            for key, value in receipt["process"].items()
            if key in {"pid", "host", "boot_id", "start_time", "pid_namespace"}
            and isinstance(value, (str, int))
        }
    if isinstance(receipt.get("preflight"), dict):
        safe["preflight"] = {
            "worker_context": str(
                receipt["preflight"].get("worker_context", "unverified")
            )[:80]
        }
    return safe


class LaunchUnsettled(CoordinatorError):
    """The runtime did not confirm a launch; a repeat of ``dispatch send`` never launches twice."""


def execution_operation_id(dispatch: JsonObject, attempt: int = 1) -> str:
    """The deterministic operation id of an attempt of a supervised brief, the first launch by
    default: ``sha256([dispatch_id, brief_sha256, attempt])`` in the canonical digest form
    (ADR 0021, section 4); a QA rerun is a new attempt with a new id."""
    brief_sha256 = hashlib.sha256(_canonical(dispatch).encode("utf-8")).hexdigest()
    key = _canonical([dispatch["dispatch_id"], brief_sha256, attempt])
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _launch_execution(repo: Path, dispatch: JsonObject) -> JsonObject:
    """Ask the runtime to launch the execution of a supervised dispatch from its stored brief
    and status; the answer is the receipt. A launch the OS refused (``engine_unavailable``) is
    a proven launch failure; any other refusal leaves the dispatch dispatched. Only a repeatable
    refusal advises a repeat of ``dispatch send``; any other carries the remedy of the runtime."""
    try:
        reply = runtime_client.RuntimeClient(repo).call(
            "execution.launch",
            operation_id=execution_operation_id(dispatch),
            payload={"dispatch_id": dispatch["dispatch_id"]},
        )
    except runtime_client.RuntimeClientError as exc:
        if exc.code == "engine_unavailable":
            error_type = (
                AdapterUnavailable if "spawn_error" in exc.facts else CoordinatorError
            )
            raise error_type(
                f"the runtime could not launch the worker: {exc.message}",
                remedy=exc.remedy,
            ) from exc
        if not exc.retryable:
            raise LaunchUnsettled(
                f"the runtime refused the launch [{exc.code}]: {exc.message}",
                remedy=f"{exc.remedy}; the dispatch stays dispatched, and a repeat of dispatch "
                "send gets the same refusal",
            ) from exc
        raise LaunchUnsettled(
            f"the runtime did not confirm the launch [{exc.code}]: {exc.message}",
            remedy="repeat dispatch send; it never launches twice: the runtime answers the "
            "stored receipt, or adopts the process it started",
        ) from exc
    return reply.result


@dataclass(frozen=True)
class _Handoff:
    """A send reserved under the ledger lock: everything its launch needs after the lock."""

    dispatch: JsonObject
    # The status before the send: a provider that proves nothing started restores it.
    status: JsonObject
    transport: str
    launch: JsonObject
    supervised: bool
    command: list[str] | None
    brief_path: Path
    adapter_preflight: JsonObject | None
    access_evidence: JsonObject
    # The installed developer skill a developer worker is told to read (#1161); None otherwise.
    developer_skill: JsonObject | None = None
    modern_web_guidance_cli: JsonObject | None = None
    unenforced_restrictions: tuple[JsonObject, ...] = ()


def send_dispatch(args: argparse.Namespace) -> JsonObject:
    repo = _repo(args)
    root = _state_root(args, repo)
    dispatch_record = _load_dispatch(root, args.dispatch)
    with log_context(**extract_enrich_fields(dispatch_record)):
        transport = _validate_sendable(dispatch_record)
        adapter = _resolve_adapter(args, transport)
        ledger = LifecycleLedger(root)
        with _ledger_lock(ledger):
            handoff = _reserve_handoff(args, repo, root, ledger, transport, adapter)
        # Reserve this handoff before launching. A concurrent send is now refused, and a worker
        # may acquire the ledger lock for its self-report while the adapter is still returning.
        for item in handoff.unenforced_restrictions:
            print(
                f"warning: unenforced role restriction [{item['code']}] "
                f"{item['restriction']} ({item['runtime']}/{item['transport']}): {item['reason']}",
                file=sys.stderr,
                flush=True,
            )
        access_evidence, adapter_receipt, execution_receipt = _launch(
            repo, root, ledger, handoff
        )
        dispatch = handoff.dispatch
    return {
        "dispatch_id": dispatch["dispatch_id"],
        "state": "dispatched",
        "runtime_access": access_evidence,
        "transport": handoff.transport,
        **({"adapter_receipt": adapter_receipt} if adapter_receipt else {}),
        **({"execution": execution_receipt} if execution_receipt else {}),
        **(
            {"unenforced_restrictions": list(handoff.unenforced_restrictions)}
            if handoff.unenforced_restrictions
            else {}
        ),
        "brief": str(handoff.brief_path),
        "expected_model": dispatch["resolved_model"],
        "worker_worktree": handoff.launch["worktree"],
        "worker_snapshot_commit": handoff.launch["head_commit"],
        "report_staging_path": dispatch.get("report_staging_path")
        or str(_agent_inbox(repo) / f"{dispatch['dispatch_id']}.json"),
        "next_role_action": "dispatch self-report",
        **(
            {"developer_skill": handoff.developer_skill}
            if handoff.developer_skill is not None
            else {}
        ),
        **(
            {"modern_web_guidance_cli": handoff.modern_web_guidance_cli}
            if handoff.modern_web_guidance_cli is not None
            else {}
        ),
        **(
            {"adapter_preflight": handoff.adapter_preflight}
            if handoff.adapter_preflight
            else {}
        ),
        "heartbeat": {
            "every_seconds": dispatch.get("liveness", {}).get(
                "heartbeat_every_seconds"
            ),
            "stale_after_seconds": dispatch.get("liveness", {}).get(
                "stale_after_seconds"
            ),
            "instruction": (
                "after self-report, send dispatch heartbeat now and at least once per "
                f"{dispatch.get('liveness', {}).get('heartbeat_every_seconds')} seconds while working"
            ),
        },
    }


def _validate_sendable(dispatch: JsonObject) -> str:
    """The transport of a dispatch a runtime adapter may carry; QA and publish never are."""
    if dispatch.get("role") in RUNNER_OWNED_ROLES:
        raise CoordinatorError(
            "QA dispatches must run through the clean-room QA lane, never a runtime adapter",
            fmea=FmeaId.DISPATCH_WRONG_TRANSPORT,
        )
    if dispatch.get("purpose") == "publish":
        raise CoordinatorError(
            "publish-only dispatches must use the verified coordinator publish boundary",
            fmea=FmeaId.DISPATCH_WRONG_TRANSPORT,
        )
    transport = dispatch.get("resolved_transport")
    if transport not in ROLE_TRANSPORTS:
        raise CoordinatorError(
            "dispatch record has an invalid transport",
            remedy="the dispatch record has an invalid transport -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    return cast(str, transport)


def _resolve_adapter(args: argparse.Namespace, transport: str) -> Path | None:
    """The runtime adapter an external dispatch requires; an in-process one takes none."""
    if transport == "external":
        if not args.adapter:
            raise CoordinatorError(
                "an external dispatch requires an explicit runtime adapter",
                remedy="pass --adapter for an external dispatch",
            )
        adapter = Path(args.adapter).resolve()
        if not adapter.is_file():
            raise CoordinatorError(
                f"runtime adapter does not exist: {adapter}",
                remedy=f"install or configure the runtime adapter at {adapter}",
            )
        return adapter
    if args.adapter or args.adapter_arg:
        raise CoordinatorError(
            "an in-process dispatch runs inside this session and takes no runtime adapter",
            remedy="omit --adapter for an in-process dispatch; it runs inside this session",
        )
    return None


def _reserve_handoff(
    args: argparse.Namespace,
    repo: Path,
    root: Path,
    ledger: LifecycleLedger,
    transport: str,
    adapter: Path | None,
) -> _Handoff:
    """Check the approved dispatch under the ledger lock and record it as dispatched."""
    dispatch, batch = _validated_dispatch(repo, root, args.dispatch)
    launch = _select_checkout(args, repo, dispatch)
    status = _load_dispatch_status(root, dispatch["dispatch_id"])
    # A brief that pins ``execution`` is launched by the runtime supervisor (ADR 0022). Its
    # repeat from ``dispatched`` only asks the runtime again: the runtime never launches twice.
    supervised = bool(dispatch.get("execution"))
    # The runtime launches the container of a supervised docker brief itself: its plan is
    # applied here, but no provider hands it off (ADR 0022).
    plan = dispatch.get("runtime_access")
    container = (
        supervised
        and isinstance(plan, dict)
        and plan.get("runtime_extension") == container_executor.EXTENSION_NAME
    )
    relaunch = (
        supervised
        and status.get("state") == "dispatched"
        and isinstance(status.get("launch"), dict)
    )
    entry = _unsent_entry(batch, dispatch, status, relaunch=relaunch)
    # The worktree may have become unwritable since preflight: refuse before the launch.
    if dispatch.get("access") == "write":
        require_committable_worktree(repo, dispatch["worktree"])
    # A developer is told to read the installed skill: refuse before anything is recorded.
    skill = developer_skill(repo) if dispatch.get("role") == "developer" else None
    mwg_cli: JsonObject | None = None
    if modern_web_guidance.requires_mwg(dispatch):
        try:
            mwg_cli = modern_web_guidance.handoff_metadata(
                modern_web_guidance.verify_cli(repo)
            )
        except modern_web_guidance.ModernWebGuidanceError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
    is_flow = flow_execution.has_flow(batch)
    if is_flow:
        role_manifest = flow_execution.pinned_role_manifest(batch, dispatch["role"])
        role_source = flow_execution.pinned_role_source(batch, dispatch["role"]) or "builtin"
    else:
        role_manifest, role_source = core_config._role_with_source(repo, dispatch["role"])
    if role_manifest is None:
        role_manifest, role_source = core_config._role_with_source(repo, dispatch["role"])
    compat = role_compatibility.evaluate(
        role_name=dispatch["role"],
        role_manifest=role_manifest,
        role_source=role_source,
        runtime=str(dispatch.get("resolved_runtime") or ""),
        transport=transport,
        allowed_tools=cast(list[str], dispatch.get("allowed_tools") or []),
        write_paths=cast(list[str], dispatch.get("write_paths") or []),
        access_mode=str((plan or {}).get("mode", "inherit")) if isinstance(plan, dict) else "inherit",
        profile_resources=role_compatibility.profile_resource_pairs(
            batch, cast(dict[str, object] | None, dispatch.get("flow_stage"))
        ),
    )
    if compat.hard_errors:
        raise CoordinatorError(
            "; ".join(compat.hard_errors),
            remedy="fix the role manifest, stage profile resources, or runtime selection before sending",
        )
    restrictions = tuple(
        cast(
            list[JsonObject],
            dispatch.get("unenforced_restrictions") or list(compat.unenforced_restrictions),
        )
    )
    if is_flow:
        flow_execution.require_single_worktree_dispatch(
            root, Path(launch["worktree"]), dispatch, batch
        )
        flow_execution.apply_stage_profile(repo, Path(launch["worktree"]), dispatch, batch)
    if transport == "in-process":
        require_in_process_artifacts(repo, root, role=dispatch["role"], prepare=True)
    brief_path = _worker_brief_path(repo, root, dispatch)
    command, adapter_preflight = _adapter_command(
        args, repo, adapter, brief_path, launch, container=container
    )
    access_evidence = runtime_access.apply_plan(
        dispatch,
        transport,
        handoff=not container,
        defer_handoff=True,
        command=tuple(command) if command is not None else None,
    )
    if supervised and not container and access_evidence["status"] != "legacy-inherit":
        raise CoordinatorError(
            "a dispatch the runtime supervises takes no runtime_access provider hand-off",
            remedy="create the dispatch without a runtime_access provider, or on the file "
            "ledger; nothing was handed off and the brief is unchanged",
        )
    if container and (dispatch.get("context_package_summary") or {}).get(
        "review_focus"
    ):
        _export_review_context(repo, root, dispatch)
    handoff = _Handoff(
        dispatch=dispatch,
        status=status,
        transport=transport,
        launch=launch,
        supervised=supervised,
        command=command,
        brief_path=brief_path,
        adapter_preflight=adapter_preflight,
        access_evidence=access_evidence,
        developer_skill=skill,
        modern_web_guidance_cli=mwg_cli,
        unenforced_restrictions=restrictions,
    )
    if not relaunch and entry is not None:
        # The guard above proved this is the batch's own entry for the dispatch.
        _mark_dispatched(ledger, batch, entry, handoff)
    return handoff


def _validated_dispatch(
    repo: Path, root: Path, dispatch_id: str
) -> tuple[JsonObject, JsonObject]:
    """The dispatch and its batch, validated against the ledger and any held operation."""
    dispatch = _load_dispatch(root, dispatch_id)
    batch = _load_batch(root, dispatch["batch_id"])
    operational_hold.require_no_hold(root, dispatch["batch_id"])
    _validate_batch_integrity(root, batch)
    config = core_config._config(repo)
    _validate_dispatch(repo, config, root, batch, dispatch)
    progress = dispatch.get("preserved_progress")
    if progress is not None:
        preserved_progress.require_current(repo, root, batch, progress)
    return dispatch, batch


def _mark_dispatched(
    ledger: LifecycleLedger, batch: JsonObject, entry: JsonObject, handoff: _Handoff
) -> None:
    """Record the reserved dispatch and its batch entry as dispatched before the launch."""
    dispatch = handoff.dispatch
    launch = handoff.launch
    command = handoff.command
    entry["state"] = "dispatched"
    sent_at = utils._now()
    if handoff.unenforced_restrictions:
        entry["unenforced_restrictions"] = list(handoff.unenforced_restrictions)
        if flow_execution.has_flow(batch):
            flow_state = cast(JsonObject, batch["flow_state"])
            stage = dispatch.get("flow_stage")
            flow_state.setdefault("history", []).append(
                {
                    "event": "launch_warnings",
                    "dispatch_id": dispatch["dispatch_id"],
                    "stage_id": stage.get("stage_id") if isinstance(stage, dict) else None,
                    "runtime": dispatch.get("resolved_runtime"),
                    "transport": handoff.transport,
                    "unenforced_restrictions": list(handoff.unenforced_restrictions),
                    "at": sent_at,
                }
            )
    _safe_id(dispatch["dispatch_id"], "dispatch")
    _replace_record(
        ledger,
        DispatchStatusRecord.from_dict(
            {
                **handoff.status,
                "dispatch_id": dispatch["dispatch_id"],
                "state": "dispatched",
                "updated_at": sent_at,
                "heartbeat_at": sent_at,
                "sent_at": sent_at,
                "runtime_access": handoff.access_evidence,
                # The launch spec the runtime reads: never a value of the request.
                **(
                    {"launch": {"argv": list(command), "cwd": launch["worktree"]}}
                    if handoff.supervised and command is not None
                    else {}
                ),
                "worker_worktree": launch["worktree"],
                "worker_snapshot_commit": launch["head_commit"],
            }
        ),
    )
    _safe_id(batch["batch_id"], "batch")
    _replace_record(ledger, BatchRecord.from_dict(batch))


def _select_checkout(
    args: argparse.Namespace, repo: Path, dispatch: JsonObject
) -> JsonObject:
    """The verified worker checkout; a code-review checkout is pinned at its candidate."""
    if "flow_stage" in dispatch:
        expected_wt = Path(dispatch["worktree"]).resolve()
        arg_wt = getattr(args, "worktree", None)
        arg_co = getattr(args, "checkout", None)
        if arg_wt and Path(arg_wt).resolve() != expected_wt:
            raise CoordinatorError(
                f"flow stage dispatch must run in the batch worktree '{expected_wt}', "
                f"not '{Path(arg_wt).resolve()}'",
                remedy=f"omit --worktree or pass --worktree {expected_wt}",
            )
        if arg_co and Path(arg_co).resolve() != expected_wt:
            raise CoordinatorError(
                f"flow stage dispatch must use the batch worktree '{expected_wt}' as --checkout, "
                f"not '{Path(arg_co).resolve()}'",
                remedy=f"omit --checkout or pass --checkout {expected_wt}",
            )
        worker_path = str(expected_wt)
        launch = verified_checkout(
            repo,
            {**dispatch, "worker_worktree": str(expected_wt)},
            worker_path,
        )
        if isinstance(dispatch.get("candidate_commit"), str):
            from harness.orchestration.workflow import flow_execution

            flow_execution.verify_clean_worktree(
                repo, expected_wt, expected_commit=dispatch["candidate_commit"]
            )
        if dispatch["role"] in REVIEW_ROLES:
            _validate_checkout(
                expected_wt,
                dispatch["candidate_commit"],
                dispatch["review_base"],
                dispatch["review_scope"],
            )
        return launch
    worker_path = getattr(args, "worktree", None) or (
        args.checkout if dispatch["role"] == "code-review" else dispatch["worktree"]
    )
    if not worker_path:
        raise CoordinatorError(
            "no worker checkout selected",
            remedy="pass --worktree with the worker checkout; code-review also requires --checkout",
        )
    launch = verified_checkout(
        repo,
        {
            **dispatch,
            "worker_worktree": str(Path(dispatch["worktree"]).resolve())
            if dispatch["role"] in ISSUE_WORKTREE_WRITER_ROLES
            else str(Path(worker_path).resolve()),
        },
        worker_path,
    )
    if dispatch["role"] == "code-review":
        checkout = Path(args.checkout).resolve() if args.checkout else None
        if checkout is None:
            raise CoordinatorError(
                "code-review dispatch requires an explicit checkout: pass "
                "--checkout <path-to-a-worktree-pinned-at-candidate_commit> "
                f"(candidate_commit={dispatch['candidate_commit']}); "
                "other roles omit --checkout entirely",
                remedy="pass --checkout <path-to-a-worktree-pinned-at-candidate_commit> for a code-review dispatch; other roles omit --checkout",
            )
        _validate_checkout(
            checkout,
            dispatch["candidate_commit"],
            dispatch["review_base"],
            dispatch["review_scope"],
        )
        if checkout != Path(worker_path).resolve():
            raise CoordinatorError(
                "--checkout and --worktree name different worker checkouts",
                remedy="select one canonical review checkout for both arguments",
            )
    return launch


def _unsent_entry(
    batch: JsonObject, dispatch: JsonObject, status: JsonObject, *, relaunch: bool
) -> JsonObject | None:
    """The batch entry of an approved, unsent dispatch; a supervised relaunch needs none."""
    if status.get("state") != "approved" and not relaunch:
        raise CoordinatorError(
            f"only an approved dispatch may be sent to a runtime adapter: dispatch "
            f"{dispatch['dispatch_id']} is {status.get('state') or 'without a status'}",
            fmea=FmeaId.DISPATCH_NOT_SENDABLE,
        )
    entry: JsonObject | None = next(
        (
            item
            for item in batch.get("dispatches", [])
            if item["dispatch_id"] == dispatch["dispatch_id"]
        ),
        None,
    )
    if not relaunch and (not entry or entry.get("state") != "approved"):
        raise CoordinatorError(
            "dispatch was already sent or is not registered in its batch",
            remedy="the dispatch was already sent or is not registered in its batch -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    return entry


def _adapter_command(
    args: argparse.Namespace,
    repo: Path,
    adapter: Path | None,
    brief_path: Path,
    launch: JsonObject,
    *,
    container: bool,
) -> tuple[list[str] | None, JsonObject | None]:
    """The adapter command line and its argument preflight; no adapter, no command."""
    if adapter is None:
        return None, None
    adapter_preflight: JsonObject | None = None
    # A container runs the adapter with the image's Python: the host interpreter's path
    # does not exist there (#1125).
    command = (
        [str(adapter)]
        if adapter.suffix.lower() != ".py"
        else ["python3" if container else sys.executable, str(adapter)]
    )
    adapter_args = args.adapter_arg or []
    if any(
        argument in {"dispatch", "--repo", "--brief"}
        or argument.startswith(("--repo=", "--brief="))
        for argument in adapter_args
    ):
        raise CoordinatorError(
            "adapter arguments cannot override dispatch, repo or brief",
            remedy="pass adapter arguments that do not collide with --dispatch, --repo or --brief",
        )
    if adapter_args:
        # Only now: a send that fails any check above never runs the adapter (#679).
        adapter_preflight = runtime_probe.probe_adapter(
            command, adapter_args, cwd=Path(launch["worktree"])
        )
        if adapter_preflight["status"] == "unsupported":
            raise CoordinatorError(
                "runtime adapter dispatch does not support "
                + ", ".join(adapter_preflight["unsupported_arguments"]),
                remedy="remove or repair the unsupported --adapter-arg flags and send the "
                "same approved dispatch again; nothing was handed off and the brief is "
                "unchanged",
            )
    command.append("dispatch")
    command.extend(adapter_args)
    command.extend(["--repo", str(repo), "--brief", str(brief_path)])
    return command, adapter_preflight


def _launch(
    repo: Path, root: Path, ledger: LifecycleLedger, handoff: _Handoff
) -> tuple[JsonObject, JsonObject | None, JsonObject | None]:
    """Launch a reserved handoff outside the ledger lock: the access evidence, the adapter
    receipt and the execution receipt. A launch that failed is recorded before it is raised."""
    dispatch = handoff.dispatch
    command = handoff.command
    access_evidence = handoff.access_evidence
    adapter_receipt: JsonObject | None = None
    execution_receipt: JsonObject | None = None
    if command is None and access_evidence["status"] == "legacy-inherit":
        return access_evidence, adapter_receipt, execution_receipt
    try:
        if handoff.supervised:
            execution_receipt = _launch_execution(repo, dispatch)
        elif access_evidence["status"] == "legacy-inherit":
            if command is not None:
                adapter_receipt = _run_adapter(
                    command, cwd=Path(handoff.launch["worktree"])
                )
        else:
            access_evidence = runtime_access.handoff_plan(
                dispatch,
                handoff.transport,
                tuple(command) if command else None,
                access_evidence,
            )
    except runtime_access.LaunchRefused:
        # The provider proved that nothing started: the dispatch is approved again, so the
        # same approval can be sent once more.
        with _ledger_lock(ledger):
            current = _load_dispatch_status(root, dispatch["dispatch_id"])
            current_batch = _load_batch(root, dispatch["batch_id"])
            if current.get("state") == "dispatched":
                for item in current_batch["dispatches"]:
                    if item["dispatch_id"] == dispatch["dispatch_id"]:
                        item["state"] = "approved"
                _replace_record(ledger, DispatchStatusRecord.from_dict(handoff.status))
                _replace_record(ledger, BatchRecord.from_dict(current_batch))
        raise
    except LaunchUnsettled:
        raise
    except (CoordinatorError, runtime_access.AccessError) as exc:
        _block_failed_launch(ledger, root, dispatch, exc)
        raise CoordinatorError(
            exc.message,
            remedy="inspect dispatch status; batch auto-report observes a proven launch failure, "
            "batch auto-decide records its pause, then batch resume-stop requires human approval; "
            "an unknown worker outcome never permits a second launch",
        ) from exc
    if adapter_receipt is not None or access_evidence["status"] != "legacy-inherit":
        with _ledger_lock(ledger):
            current = _load_dispatch_status(root, dispatch["dispatch_id"])
            # Merge into the latest status; never overwrite a worker's self-report/report.
            current["runtime_access"] = access_evidence
            if adapter_receipt is not None:
                current["adapter_receipt"] = adapter_receipt
            _replace_record(ledger, DispatchStatusRecord.from_dict(current))
    return access_evidence, adapter_receipt, execution_receipt


def _block_failed_launch(
    ledger: LifecycleLedger,
    root: Path,
    dispatch: JsonObject,
    exc: CoordinatorError | runtime_access.AccessError,
) -> None:
    """Block a dispatch whose launch failed, and its batch, unless its state already moved."""
    with log_context(**extract_enrich_fields(dispatch)):
        log_guard_event(
            _logger,
            "delivery.launch_failed",
            "dispatch launch failed: %s",
            exc.message,
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
        )
    with _ledger_lock(ledger):
        current = _load_dispatch_status(root, dispatch["dispatch_id"])
        current_batch = _load_batch(root, dispatch["batch_id"])
        if current.get("state") == "dispatched":
            current.update(
                {
                    "state": "blocked",
                    "updated_at": utils._now(),
                    "runtime_failure": {
                        "kind": "runtime-unavailable",
                        "operation": "startup",
                        "worker_started": False
                        if isinstance(exc, AdapterUnavailable)
                        else None,
                        "snapshot_commit": dispatch.get("snapshot_commit"),
                        "error": exc.message,
                    },
                }
            )
            for item in current_batch["dispatches"]:
                if item["dispatch_id"] == dispatch["dispatch_id"]:
                    item["state"] = "blocked"
            current_batch["state"] = "blocked"
            _replace_record(ledger, DispatchStatusRecord.from_dict(current))
            _replace_record(ledger, BatchRecord.from_dict(current_batch))


def wait_dispatch(args: argparse.Namespace) -> JsonObject:
    """Wait locally for a significant event; heartbeat updates never reach the coordinator chat."""
    repo = _repo(args)
    root = _state_root(args, repo)
    config = core_config._config(repo)
    execution = _execution_policy(config)
    timeout = (
        args.timeout
        if args.timeout is not None
        else execution["dispatch_wait_timeout_seconds"]
    )
    interval = (
        args.poll_interval
        if args.poll_interval is not None
        else execution["dispatch_poll_interval_seconds"]
    )
    threshold = (
        args.stale_after
        if args.stale_after is not None
        else _attention_policy(config)["stale_dispatch_seconds"]
    )
    if any(
        isinstance(value, bool) or not isinstance(value, int) or value < 1
        for value in (timeout, interval, threshold)
    ):
        raise CoordinatorError(
            "timeout, poll-interval and stale-after must be positive integers",
            remedy="pass --timeout, --poll-interval and --stale-after as positive integers",
        )
    deadline = time.monotonic() + timeout
    ledger = LifecycleLedger(root)
    with log_context(dispatch_id=args.dispatch):
        while True:
            # The ended execution of a supervised dispatch decides its transition first (ADR 0021,
            # section 6); a busy ledger defers that to the next poll.
            observed: JsonObject | None = None
            with contextlib.suppress(LedgerBusyError):
                observed = execution_reaction.observe(repo, root, args.dispatch)
            # A ledger busy with another coordinator operation is a missed poll, not a failure: the
            # next poll retries it until this wait's own timeout.  Only the lock acquisition is
            # tolerated -- nothing below takes the lock again.
            with contextlib.suppress(LedgerBusyError), _ledger_lock(ledger):
                event = _significant_event(
                    repo, root, ledger, args.dispatch, threshold, observed
                )
                if event is not None:
                    return event
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                log_guard_event(
                    _logger,
                    "delivery.wait_timeout",
                    "wait_dispatch timed out after %ss",
                    timeout,
                    level=logging.WARNING,
                    source_context=_SOURCE_CONTEXT,
                    timeout_seconds=timeout,
                )
                return {"dispatch_id": args.dispatch, "event": "timeout"}
            _poll_logger.debug(
                "wait_dispatch poll tick remaining=%.1fs",
                remaining,
                extra={
                    "source_context": "harness.orchestration.poll.dispatch_wait",
                    "dispatch_id": args.dispatch,
                },
            )
            time.sleep(min(interval, max(1, int(remaining))))


def _significant_event(
    repo: Path,
    root: Path,
    ledger: LifecycleLedger,
    dispatch_id: str,
    threshold: int,
    execution: JsonObject | None = None,
) -> JsonObject | None:
    """The first significant event of one poll under the ledger lock; ``None`` waits on.

    ``execution`` is this poll's runtime observation of a supervised worker: it proves the exit
    that the adapter receipt cannot (#1529).
    """
    dispatch = _load_dispatch(root, dispatch_id)
    status = _load_dispatch_status(root, dispatch["dispatch_id"])
    state = status.get("state")
    startup = worker_startup.assess_startup(
        dispatch, status, repo=repo, execution=execution
    )
    if (
        startup["classification"] == "runtime-crash"
        and startup["worker_state"] == "stopped"
    ):
        _block_crashed_startup(ledger, root, dispatch, status, startup)
        return {
            "dispatch_id": dispatch["dispatch_id"],
            "event": "startup_failed",
            "startup": startup,
        }
    event = _report_event(dispatch, status, startup) or _refusal_event(dispatch, status)
    if event is not None:
        return event
    if state in LIVE_DISPATCH_STATES and startup["deadline_exceeded"]:
        return {
            "dispatch_id": dispatch["dispatch_id"],
            "event": "startup_timeout",
            "startup": startup,
        }
    if state in LIVE_DISPATCH_STATES and _silent_seconds(status) >= threshold:
        _flag_stale_dispatch(
            ledger,
            repo,
            root,
            dispatch,
            _silent_seconds(status),
        )
        return {
            "dispatch_id": dispatch["dispatch_id"],
            "event": "stale",
            "silent_seconds": _silent_seconds(status),
        }
    return None


def _block_crashed_startup(
    ledger: LifecycleLedger,
    root: Path,
    dispatch: JsonObject,
    status: JsonObject,
    startup: JsonObject,
) -> None:
    """Block a live dispatch whose worker exited before its self-report, and its batch."""
    with log_context(**extract_enrich_fields(dispatch)):
        log_guard_event(
            _logger,
            "delivery.startup_crashed",
            "worker exited before self-report",
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
        )
    batch = _load_batch(root, dispatch["batch_id"])
    if status.get("state") in LIVE_DISPATCH_STATES:
        status.update(
            {
                "state": "blocked",
                "updated_at": utils._now(),
                "runtime_failure": {
                    "kind": "runtime-crash",
                    "worker_started": True,
                    "operation": "startup",
                    "error": "worker exited before self-report",
                },
                "runtime_observation": startup["observation"],
            }
        )
        for item in batch["dispatches"]:
            if item["dispatch_id"] == dispatch["dispatch_id"]:
                item["state"] = "blocked"
        batch["state"] = "blocked"
        _replace_record(ledger, DispatchStatusRecord.from_dict(status))
        _replace_record(ledger, BatchRecord.from_dict(batch))


def _report_event(
    dispatch: JsonObject, status: JsonObject, startup: JsonObject
) -> JsonObject | None:
    """A recorded, staged or missing report, or a rate limit of the worker."""
    state = status.get("state")
    if state == "reported":
        return {"dispatch_id": dispatch["dispatch_id"], "event": "reported"}
    staged = status.get("staged_report")
    if state in LIVE_DISPATCH_STATES and isinstance(staged, dict):
        # The attested container worker exited with its report staged: report submit
        # of that file records it (#1014).
        return {
            "dispatch_id": dispatch["dispatch_id"],
            "event": "report_staged",
            "report_staging_path": staged.get("path"),
        }
    if startup["classification"] == "worker-exited-without-report":
        # Read-only: the work may be done and its report not yet delivered, so the
        # ledger keeps the dispatch as it is and the coordinator decides.
        return {
            "dispatch_id": dispatch["dispatch_id"],
            "event": "worker_exited_without_report",
            "startup": startup,
        }
    if state == "rate_limited":
        return {
            "dispatch_id": dispatch["dispatch_id"],
            "event": "rate_limited",
            "retry_not_before": status.get("retry_not_before"),
        }
    return None


def _refusal_event(dispatch: JsonObject, status: JsonObject) -> JsonObject | None:
    """A refused model or worktree attestation, or a dispatch that ended without a report."""
    state = status.get("state")
    # A running supervised worker keeps its state until it exits (ADR 0021): its
    # refused host-side self-report is reported while it runs (#1014).
    if (state == "blocked" or state in LIVE_DISPATCH_STATES) and status.get(
        "model_self_report", {}
    ).get("match") is False:
        return {
            "dispatch_id": dispatch["dispatch_id"],
            "event": "model_mismatch",
        }
    if (state == "blocked" or state in LIVE_DISPATCH_STATES) and status.get(
        "worktree_attestation", {}
    ).get("match") is False:
        return {
            "dispatch_id": dispatch["dispatch_id"],
            "event": "worktree_mismatch",
        }
    if state in {"failed", "abandoned", "cancelled"}:
        return {
            "dispatch_id": dispatch["dispatch_id"],
            "event": "failed",
            "state": state,
        }
    return None


def _status_collections(
    view: state_view.StateView, batch_id: str | None, dispatch_id: str | None
) -> tuple[dict[str, JsonObject], dict[str, JsonObject], dict[str, JsonObject]]:
    """The status, dispatch and batch records that ``dispatch status`` selects from the store.

    An unfiltered read of a whole collection can exceed one runtime frame once the store holds a
    long batch history (#1276). Without a filter the dispatches, which hold every brief, are
    therefore read by the path of each status, from the same snapshot; the statuses are read one
    batch at a time when they outgrow a frame too. The answer does not depend on the size of the
    history."""
    names = ("dispatch-status", "dispatches", "batches")
    try:
        if batch_id is not None or dispatch_id is not None:
            statuses, dispatches, batches = (
                view.collection(name, batch_id=batch_id, dispatch_id=dispatch_id)
                for name in names
            )
            return statuses, dispatches, batches
        batches = view.collection("batches")
        try:
            statuses = view.collection("dispatch-status")
        except state_view.AnswerTooLarge:
            statuses = {}
            for record in batches.values():
                identifier = cast(str, record["batch_id"])
                statuses.update(view.collection("dispatch-status", batch_id=identifier))
        prefix = f"{DispatchStatusRecord.directory}/"
        dispatches = view.records(
            [
                f"{DispatchRecord.directory}/{path.removeprefix(prefix)}"
                for path in sorted(statuses)
            ]
        )
    except state_view.AnswerTooLarge as exc:
        raise CoordinatorError(
            f"dispatch status: {exc}",
            remedy="pass --dispatch <dispatch-id> to read one dispatch",
        ) from exc
    return statuses, dispatches, batches


def _status_records(
    args: argparse.Namespace, root: Path, *, from_store: bool
) -> Iterator[tuple[JsonObject, JsonObject, JsonObject]]:
    """The status, the dispatch and the batch of every entry the flags select.

    In the runtime-store epoch ``--dispatch`` and ``--batch`` are the store-side filter (ADR 0020,
    section 3): the store selects the rows in one read transaction, so a command that names one
    batch neither reads nor validates the records of the other batches, and each matching batch
    record is read and validated once per call. The file epoch keeps the file reads it had: the
    cutover moved no file-ledger code (epic invariant)."""
    if from_store:
        view = state_view.current_view()
        if view is None:
            raise CoordinatorError(
                f"the runtime store of {root} is not bound to this command",
                remedy="read it inside the command's read_state block",
            )
        statuses, dispatches, batches = _status_collections(
            view, args.batch or None, args.dispatch or None
        )
        with _ledger_errors():
            statuses_by_path = {
                path: DispatchStatusRecord.from_dict(dict(record)).to_dict()
                for path, record in statuses.items()
            }
            dispatches_by_id = {
                cast(str, record["dispatch_id"]): record
                for record in (
                    DispatchRecord.from_dict(dict(item)).to_dict()
                    for item in dispatches.values()
                )
            }
            batches_by_id = {
                cast(str, record["batch_id"]): record
                for record in (
                    BatchRecord.from_dict(dict(item)).to_dict()
                    for item in batches.values()
                )
            }
        for relative in sorted(statuses_by_path):
            status = statuses_by_path[relative]
            identifier = cast(str, status.get("dispatch_id"))
            dispatch = dispatches_by_id.get(identifier)
            if dispatch is None:
                raise CoordinatorError(
                    f"the store holds no dispatch record for the status {identifier}",
                    remedy="run 'coordinator.py ledger validate --full' to inspect the store",
                )
            batch = batches_by_id.get(cast(str, dispatch["batch_id"]))
            if batch is None:
                raise CoordinatorError(
                    f"the store holds no batch record for the dispatch {identifier}",
                    remedy="run 'coordinator.py ledger validate --full' to inspect the store",
                )
            yield status, dispatch, batch
        return
    for path in state_view.glob(
        _records_root(root) / DispatchStatusRecord.directory, "dispatch-*.json"
    ):
        status = read_state_record(root, path, "dispatch status")
        if args.dispatch and status.get("dispatch_id") != args.dispatch:
            continue
        dispatch = _load_dispatch(root, cast(str, status.get("dispatch_id")))
        if args.batch and dispatch.get("batch_id") != args.batch:
            continue
        batch = _load_batch(root, cast(str, dispatch["batch_id"]))
        yield status, dispatch, batch


def _by_dispatch(records: list[JsonObject]) -> dict[object, list[JsonObject]]:
    """The records of a batch grouped by their ``dispatch_id``, each group in batch order."""
    grouped: dict[object, list[JsonObject]] = {}
    for record in records:
        grouped.setdefault(record.get("dispatch_id"), []).append(record)
    return grouped


def dispatch_status(args: argparse.Namespace) -> JsonObject:
    """Liveness view the coordinator session polls; a stale entry is a blocker to surface, never a
    reason for the coordinator to change state on its own.

    The worker of a supervised dispatch, a process or a container, is the execution the runtime
    observes; this view never asks a container engine itself (ADR 0022)."""
    repo = _repo(args)
    root = _state_root(args, repo)
    config = core_config._config(repo)
    threshold = (
        args.stale_after
        if args.stale_after is not None
        else _attention_policy(config)["stale_dispatch_seconds"]
    )
    if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 1:
        raise CoordinatorError(
            "stale-after must be a positive number of seconds",
            remedy="pass --stale-after as a positive number of seconds",
        )
    ledger = LifecycleLedger(root)
    entries: list[JsonObject] | None = None
    lane: JsonObject | None = None
    # The runtime store is read, never written, by this view (ADR 0020, section 2).
    from_store = open_state_repository(
        root, ledger=ledger
    ).capabilities.supports_runtime_supervision
    # The execution of the named supervised dispatch is observed, and an ended one decides its
    # transition, before the view is read (ADR 0021, section 6).
    executions: dict[str, JsonObject | None] = {}
    reaction_error: JsonObject | None = None
    if from_store and args.dispatch:
        reaction_error = _react_to_execution(repo, root, args.dispatch, executions)
    # The executions of the listed dispatches are observed over one runtime connection, made at
    # the first observation and closed with the command.
    runtime_session = contextlib.ExitStack()
    runtime: runtime_client.RuntimeClient | None = None

    def execution_of(dispatch_id: str) -> JsonObject | None:
        nonlocal runtime
        if dispatch_id in executions:
            return executions[dispatch_id]
        if runtime is None:
            runtime = runtime_session.enter_context(runtime_client.RuntimeClient(repo))
        return observed_execution(repo, dispatch_id, runtime)

    # A busy ledger answers with a structured retry instead of an error: the caller polls again.
    with (
        runtime_session,
        contextlib.suppress(LedgerBusyError),
        read_state(ledger, repo),
    ):
        # qa_lane imports qa_execution, which imports this module: a module-level import of
        # qa_lane here would close that cycle.
        from harness.orchestration import qa_lane

        lane = qa_lane.lane_summary(ledger)
        entries = []
        _append_status_entries(
            entries,
            args,
            repo,
            root,
            config,
            threshold,
            from_store=from_store,
            execution_of=execution_of,
            reaction_error=reaction_error,
        )
    if entries is None:
        return _ledger_busy_answer(config, ledger, from_store=from_store)
    return {
        "stale_after_seconds": threshold,
        "stale": [entry["dispatch_id"] for entry in entries if entry["stale"]],
        "dispatches": entries,
        # The QA lane: its owner, its fencing token and whether the owner missed its heartbeat
        # (``stale_heartbeat``); ``null`` while the lane is free.
        "qa_lane": lane,
    }


def _append_status_entries(
    entries: list[JsonObject],
    args: argparse.Namespace,
    repo: Path,
    root: Path,
    config: JsonObject,
    threshold: int,
    *,
    from_store: bool,
    execution_of: Callable[[str], JsonObject | None],
    reaction_error: JsonObject | None,
) -> None:
    """Append the entry of every selected dispatch as it is read; a busy ledger met midway
    leaves the entries read before it."""
    # The telemetry and context pressure of each batch, grouped once by dispatch.
    grouped: dict[
        str, tuple[dict[object, list[JsonObject]], dict[object, list[JsonObject]]]
    ] = {}
    for status, dispatch, batch in _status_records(args, root, from_store=from_store):
        if dispatch["batch_id"] not in grouped:
            grouped[dispatch["batch_id"]] = (
                _by_dispatch(batch.get("telemetry", [])),
                _by_dispatch(batch.get("context_pressure", [])),
            )
        by_telemetry, by_pressure = grouped[dispatch["batch_id"]]
        telemetry = by_telemetry.get(dispatch["dispatch_id"], [])
        latest_telemetry = max(
            telemetry, key=lambda record: record["recorded_at"], default=None
        )
        pressure = by_pressure.get(dispatch["dispatch_id"], [])
        execution = (
            execution_of(dispatch["dispatch_id"])
            if from_store and dispatch.get("execution")
            else None
        )
        entries.append(
            _status_entry(
                repo,
                config,
                threshold,
                status,
                dispatch,
                batch,
                execution=execution,
                latest_telemetry=latest_telemetry,
                pressure=pressure,
                reaction_error=reaction_error,
            )
        )


def _ledger_busy_answer(
    config: JsonObject, ledger: LifecycleLedger, *, from_store: bool
) -> JsonObject:
    """The structured retry of a status view that met a busy ledger."""
    return {
        "ledger_busy": True,
        "retry_after_seconds": _execution_policy(config)[
            "dispatch_poll_interval_seconds"
        ],
        "lock": None if from_store else ledger.lock_state(),
        "remedy": "repeat dispatch status: another coordinator operation holds the ledger "
        "lock. 'coordinator.py ledger lock-status' shows its holder, age and when a timeout "
        "release becomes available. If it stays held, run 'coordinator.py ledger "
        "release-lock', which refuses a lock whose owner process is alive; for the lock of a "
        f"stopped sandboxed worker, an operator can run '{FORCE_RELEASE_COMMAND}'",
    }


def _react_to_execution(
    repo: Path,
    root: Path,
    dispatch_id: str,
    executions: dict[str, JsonObject | None],
) -> JsonObject | None:
    """Observe the execution of the named dispatch into ``executions``; the refusal of the
    report that waited for it, if any, is the reaction error the view shows."""
    try:
        executions[dispatch_id] = execution_reaction.observe(repo, root, dispatch_id)
    except LedgerBusyError:
        pass  # a busy ledger defers the reaction to the next view
    except CoordinatorError as exc:
        # A report that waited for the exit and is refused now stays pending: the operator
        # sees why (execution_reaction), and the next view tries again.
        return {"error": exc.message, "remedy": exc.remedy}
    return None


def _status_entry(
    repo: Path,
    config: JsonObject,
    threshold: int,
    status: JsonObject,
    dispatch: JsonObject,
    batch: JsonObject,
    *,
    execution: JsonObject | None,
    latest_telemetry: JsonObject | None,
    pressure: list[JsonObject],
    reaction_error: JsonObject | None,
) -> JsonObject:
    """The liveness entry of one dispatch in the status view."""
    live = status.get("state") in LIVE_DISPATCH_STATES
    silent = _silent_seconds(status) if live else 0
    return {
        "dispatch_id": dispatch["dispatch_id"],
        "batch_id": dispatch["batch_id"],
        # The coordinator session needs to see whose work a leftover dispatch belongs to
        # before it proposes a new batch for the same ticket.
        "ticket": dispatch["ticket"],
        "role": dispatch["role"],
        "state": status.get("state"),
        "transport": dispatch.get("resolved_transport"),
        "resolved_model": dispatch["resolved_model"],
        "model_self_report": status.get("model_self_report"),
        "startup": worker_startup.assess_startup(
            dispatch, status, repo=repo, execution=execution
        ),
        "adapter_receipt": status.get("adapter_receipt"),
        **({"execution": execution} if dispatch.get("execution") else {}),
        # A report that waited for an execution that was lost (execution_reaction).
        **({"held_report": status["held_report"]} if "held_report" in status else {}),
        **({"reaction_error": reaction_error} if reaction_error else {}),
        "runtime_access": status.get("runtime_access"),
        "heartbeat_at": status.get("heartbeat_at") or status.get("updated_at"),
        "silent_seconds": silent,
        "stale": live and silent >= threshold,
        "telemetry": latest_telemetry,
        "context_pressure": pressure[-1] if pressure else None,
        "needs_attention": bool(batch.get("needs_attention", False)),
        "context_advisory": _context_advisory(
            config,
            latest_telemetry["max_context_tokens"] if latest_telemetry else None,
        ),
    }


def probe_dispatch_runtime(args: argparse.Namespace) -> JsonObject:
    """Run the read-only app-server READY probe (#552) against one dispatch's immutable brief.

    The probe changes no ledger record and hands no brief to a worker; its result is evidence for
    a launch or recovery decision and never replaces the worker's model self-report.
    """
    timeout = (
        runtime_probe.APP_SERVER_PROBE_TIMEOUT_SECONDS
        if args.timeout is None
        else args.timeout
    )
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
        raise CoordinatorError(
            "runtime probe timeout must be a positive number of seconds",
            remedy="pass --timeout as a positive number of seconds",
        )
    repo = _repo(args)
    dispatch = _load_dispatch(_state_root(args, repo), args.dispatch)
    worktree = Path(args.worktree or dispatch["worktree"]).resolve()
    return {
        "dispatch_id": dispatch["dispatch_id"],
        **runtime_probe.probe_app_server(
            [args.runtime_command, *(args.runtime_arg or [])],
            dispatch,
            cwd=worktree,
            timeout=timeout,
        ),
    }
