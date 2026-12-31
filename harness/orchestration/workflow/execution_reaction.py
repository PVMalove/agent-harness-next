"""The coordinator's reaction to the observed execution of a supervised dispatch (ADR 0021,
section 6).

The runtime writes the execution and never a ``DispatchState``; Python chooses the transition from
what the runtime observed:

- ``launching``, ``running``, ``stopping``, ``unknown``: no transition. A report submitted now is
  recorded on the status (``pending_report``) and waits for the exit, because the store refuses a
  terminal dispatch state while the execution may still run. A ``running`` container worker gets
  its host-side self-report and heartbeat (``container_attestation``, #1014); an exited one is
  proven from its saved stream before the reaction (#1125).
- ``exited`` with a recorded report: ``reported``, through the transition code of ``report
  submit``. A refusal of that code keeps the report pending, and ``dispatch status --dispatch``
  shows it as ``reaction_error``.
- ``exited`` without a report: ``blocked``, domain ``timeout`` when the runtime stopped the
  worker at its deadline, otherwise the classification ``worker-exited-without-report``; its
  ``cause`` is ``background-tasks-stopped`` when the execution stderr carries the adapter's line
  for background tasks Claude Code stopped after the last turn (#1283). A
  host-attested container worker that staged its report keeps the dispatch live with
  ``staged_report`` until ``report submit`` records that file (#1014).
- ``lost``: ``blocked``, domain ``infrastructure``; the developer retry budget is untouched. A
  report that waited for the exit is never dropped: it stays on the status as ``held_report``,
  and ``dispatch status`` shows it to the operator.

``dispatch status --dispatch``, ``dispatch wait`` and ``report submit`` call it.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

from harness.orchestration import operational_hold
from harness.orchestration.core import utils
from harness.orchestration.core.constants import LIVE_DISPATCH_STATES
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.ledger.ledger_ops import (
    _ledger_lock,
    _load_batch,
    _load_dispatch,
    _load_dispatch_status,
    _replace_record,
    open_state_repository,
)
from harness.orchestration.ledger.lifecycle import (
    BatchRecord,
    DispatchStatusRecord,
    LifecycleLedger,
)

# The execution states after which the process may still run: no dispatch transition.
UNSETTLED_EXECUTION_STATES = frozenset({"launching", "running", "stopping", "unknown"})
# The execution states in which the store refuses a terminal dispatch state: a stop that already
# began (``stopping``) lets a command close the dispatch.
OPEN_EXECUTION_STATES = UNSETTLED_EXECUTION_STATES - {"stopping"}
# The stderr line of harness/adapters/claude_worker.py for background tasks Claude Code stopped
# after the last turn. The adapter is stdlib-only and installed outside this package, so this
# repeats its literal; a parity test keeps both equal (#1283).
BACKGROUND_TASKS_STOPPED = (
    "claude worker: Claude Code stopped background tasks after the last turn"
)
# The adapter prints that line last, so a bounded tail of a long stderr still holds it.
STDERR_TAIL_BYTES = 64 * 1024


def supervised(root: Path, dispatch: JsonObject) -> bool:
    """Whether the runtime supervises the execution of ``dispatch``."""
    return (
        bool(dispatch.get("execution"))
        and open_state_repository(root).capabilities.supports_runtime_supervision
    )


def observe(repo: Path, root: Path, dispatch_id: str) -> JsonObject | None:
    """Observe the execution of a supervised dispatch and apply the reaction; ``None`` for a
    dispatch the runtime does not supervise or never launched."""
    from harness.orchestration.workflow.delivery import observed_execution

    dispatch = _load_dispatch(root, dispatch_id)
    if not supervised(root, dispatch):
        return None
    execution = observed_execution(repo, dispatch_id)
    if execution is None:
        return None
    from harness.orchestration import container_attestation

    # A container worker cannot reach the ledger: the host records its self-report and the
    # heartbeat of a running one (#1014, ADR 0025), and proves an exited one from its saved
    # stream before the reaction (#1125).
    container_attestation.attest(repo, root, dispatch, execution)
    if execution.get("state") not in UNSETTLED_EXECUTION_STATES:
        react(repo, root, dispatch, execution)
    return execution


def awaits_exit(repo: Path, root: Path, dispatch: JsonObject) -> bool:
    """Whether a report of ``dispatch`` must wait for its execution to end."""
    from harness.orchestration.workflow.delivery import observed_execution

    if not supervised(root, dispatch):
        return False
    execution = observed_execution(repo, dispatch["dispatch_id"])
    return (
        execution is not None and execution.get("state") in UNSETTLED_EXECUTION_STATES
    )


def require_closable(repo: Path, root: Path, dispatch_id: str) -> None:
    """Refuse to close a dispatch whose worker may still run, before anything is written.

    The store refuses that write too, but only as a broken invariant with the text of its CHECK."""
    from harness.orchestration.workflow.delivery import observed_execution

    # A file ledger supervises no worker; there abandon also closes a batch that lost a brief.
    if not open_state_repository(root).capabilities.supports_runtime_supervision:
        return
    if not supervised(root, _load_dispatch(root, dispatch_id)):
        return
    execution = observed_execution(repo, dispatch_id)
    state = execution.get("state") if execution is not None else None
    if state in OPEN_EXECUTION_STATES:
        raise CoordinatorError(
            f"the worker of {dispatch_id} may still be running: its execution is {state}",
            remedy="nothing was written; wait until `dispatch status --dispatch "
            f"{dispatch_id}` shows the execution as exited or lost, or stop the worker through "
            "its runtime, then repeat the command",
        )


def hold_report(
    ledger: LifecycleLedger,
    status: JsonObject,
    report: JsonObject,
    report_relay: JsonObject | None,
) -> None:
    """Record a validated report on the status of a running execution; the state stays."""
    held = status.get("pending_report")
    pending: JsonObject = {"report": report, "report_relay": report_relay}
    if isinstance(held, dict) and held.get("report") != report:
        raise CoordinatorError(
            "a different report of this dispatch already waits for the execution to end",
            remedy="inspect dispatch status; a recorded report is never replaced",
        )
    status.update({"pending_report": pending, "updated_at": utils._now()})
    _replace_record(ledger, DispatchStatusRecord.from_dict(status))


def _stderr_tail(root: Path, execution: JsonObject) -> str:
    """The end of the execution's stderr log, only inside the store's executions; "" otherwise."""
    from harness.orchestration import container_attestation

    launch = execution.get("launch")
    logs = launch.get("logs") if isinstance(launch, dict) else None
    stderr = logs.get("stderr") if isinstance(logs, dict) else None
    if not isinstance(stderr, str):
        return ""
    path = Path(stderr).resolve()
    if not path.is_relative_to(container_attestation.stream_root(root).resolve()):
        return ""
    try:
        with path.open("rb") as stream:
            size = stream.seek(0, 2)
            stream.seek(max(0, size - STDERR_TAIL_BYTES))
            return stream.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _failure(root: Path, execution: JsonObject) -> JsonObject:
    """The ``runtime_failure`` of an execution that ended without a report."""
    exit_ = execution.get("exit")
    stopped_by = (
        cast(JsonObject, exit_).get("stopped_by") if isinstance(exit_, dict) else None
    )
    if execution.get("state") == "lost":
        return {
            "kind": "runtime-unavailable",
            "operation": "execution",
            "worker_started": None,
            "execution_state": "lost",
            "error": "the runtime cannot prove how the execution ended: it is lost",
        }
    if stopped_by == "deadline":
        return {
            "kind": "timeout",
            "operation": "execution",
            "worker_started": True,
            "execution_state": "exited",
            "error": "the runtime stopped the worker at its execution deadline without a report",
        }
    exit_code = (
        cast(JsonObject, exit_).get("exit_code") if isinstance(exit_, dict) else None
    )
    stopped = BACKGROUND_TASKS_STOPPED in _stderr_tail(root, execution)
    return {
        "kind": "worker-exited-without-report",
        **({"cause": "background-tasks-stopped"} if stopped else {}),
        "operation": "execution",
        "worker_started": True,
        "execution_state": "exited",
        "error": "the worker ended its last turn while background tasks still ran; Claude Code "
        "stopped them, and no completion report was written"
        if stopped
        else "the worker exited without a completion report",
        # The supervised adapter exits with its worker's code (#1124).
        **({"exit_code": exit_code} if isinstance(exit_code, int) else {}),
    }


def react(repo: Path, root: Path, dispatch: JsonObject, execution: JsonObject) -> None:
    """Choose the dispatch transition of an execution that ended."""
    from harness.orchestration import container_attestation
    from harness.orchestration.pinned_configuration import read_snapshot
    from harness.orchestration.workflow.reports import _record_report

    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        status = _load_dispatch_status(root, dispatch["dispatch_id"])
        if status.get("state") not in LIVE_DISPATCH_STATES:
            return
        batch = _load_batch(root, dispatch["batch_id"])
        # A held batch takes no reaction until recovery resume releases the hold (ADR 0026): the
        # report stays pending, and dispatch status shows the refusal as reaction_error.
        operational_hold.require_no_hold(root, dispatch["batch_id"])
        pending = status.pop("pending_report", None)
        if execution.get("state") == "exited" and isinstance(pending, dict):
            _replace_record(ledger, DispatchStatusRecord.from_dict(status))
            pinned = read_snapshot(dispatch)
            relay = pending.get("report_relay")
            _record_report(
                repo,
                ledger,
                root,
                batch,
                dispatch,
                cast(JsonObject, pending["report"]),
                pinned["role"],
                pinned["config"],
                cast(JsonObject, relay) if isinstance(relay, dict) else None,
            )
            return
        staged = (
            container_attestation.staged_report(dispatch, status)
            if execution.get("state") == "exited" and pending is None
            else None
        )
        if staged is not None:
            # The attested container worker staged its report and exited: the dispatch waits
            # for report submit of that file instead of blocking (#1014).
            moment = utils._now()
            status["staged_report"] = {"path": str(staged), "noticed_at": moment}
            status["updated_at"] = moment
            _replace_record(ledger, DispatchStatusRecord.from_dict(status))
            return
        status.update(
            {
                "state": "blocked",
                "updated_at": utils._now(),
                "runtime_failure": _failure(root, execution),
                **({"held_report": pending} if isinstance(pending, dict) else {}),
            }
        )
        for item in batch["dispatches"]:
            if item["dispatch_id"] == dispatch["dispatch_id"]:
                item["state"] = "blocked"
        batch["state"] = "blocked"
        _replace_record(ledger, DispatchStatusRecord.from_dict(status))
        _replace_record(ledger, BatchRecord.from_dict(batch))
