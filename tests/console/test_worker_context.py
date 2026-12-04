"""The «Доступы» tab of the web console: `worker.context` of one dispatch (#1388)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping

from harness.console.backend.api.protocol.workers import replies
from harness.console.backend.api.schemas import WorkerContextReply
from harness.console.backend.application.worker_steps import WorkerNotFound
from harness.console.backend.domain.worker_context import WorkerContext, worker_context

DISPATCH = {
    "dispatch_id": "dispatch-a",
    "role": "developer",
    "resolved_runtime": "claude",
    "resolved_model": "claude-opus-5-5",
    "resolved_effort": "high",
    "runtime_access": {"mode": "container"},
    "snapshot_commit": "0123456789abcdef0123",
    "worktree": "/home/someone/project/.harness/.sandboxes/worktrees/issue-1-x",
}
STATUS = {
    "adapter_receipt": {"dispatch_id": "dispatch-a", "runtime_session_id": "sess-1"},
    "worktree_attestation": {"match": True},
    "model_self_report": {"match": False},
    "runtime_failure": {"kind": "runtime-crash", "error": "boom token=abc123secret"},
}


def test_the_context_carries_the_launch_facts_without_a_path_or_a_secret() -> None:
    context = worker_context(DISPATCH, STATUS).to_wire()

    assert {key: context[key] for key in context if key != "readiness"} == {
        "dispatch_id": "dispatch-a",
        "role": "developer",
        "runtime": "claude",
        "model": "claude-opus-5-5",
        "effort": "high",
        "access_mode": "container",
        "runtime_session_id": "sess-1",
        "snapshot_commit": "0123456789ab",
        "worktree": "issue-1-x",
        "failure_kind": "runtime-crash",
        "failure_error": context["failure_error"],
    }
    assert "abc123secret" not in str(context["failure_error"])
    assert "/home/someone" not in json.dumps(context)
    assert context["readiness"] == [
        {"name": "Checkout", "state": "ok"},
        {"name": "Git metadata", "state": "skipped"},
        {"name": "Ledger / inbox", "state": "skipped"},
        {"name": "Self-report", "state": "fail"},
    ]


def test_a_context_without_a_status_says_nothing_it_did_not_read() -> None:
    foreign = {
        "adapter_receipt": {"dispatch_id": "dispatch-b", "runtime_session_id": "x"}
    }

    bare = worker_context({"dispatch_id": "dispatch-a"}, None)
    other = worker_context({"dispatch_id": "dispatch-a"}, foreign)

    assert (bare.access_mode, bare.worktree, bare.failure_error) == ("inherit", "", "")
    assert {check.state for check in bare.readiness} == {"skipped"}
    assert other.runtime_session_id == ""


class Query:
    def __init__(self, context: WorkerContext | None) -> None:
        self.found = context

    async def context(self, dispatch_id: str) -> WorkerContext:
        if self.found is None:
            raise WorkerNotFound(dispatch_id)
        return self.found


def _answer(request: Mapping[str, object], query: Query) -> list[dict[str, object]]:
    async def collect() -> list[str]:
        return [reply async for reply in replies(json.dumps(request), query)]  # type: ignore[arg-type]

    return [json.loads(reply) for reply in asyncio.run(collect())]


def test_worker_context_answers_one_context_that_the_schema_accepts() -> None:
    request = {"id": "r1", "type": "worker.context", "dispatch_id": "dispatch-a"}

    answer = _answer(request, Query(worker_context(DISPATCH, STATUS)))

    assert len(answer) == 1
    WorkerContextReply.model_validate(answer[0])
    assert answer[0]["context"]["worktree"] == "issue-1-x"  # type: ignore[index]


def test_worker_context_refuses_an_offset_and_names_an_unknown_dispatch() -> None:
    base = {"id": "r1", "type": "worker.context", "dispatch_id": "dispatch-a"}

    offset = _answer({**base, "offset": 0}, Query(None))
    unknown = _answer(base, Query(None))

    assert offset[0]["error"]["code"] == "bad_request"  # type: ignore[index]
    assert unknown[0]["error"]["code"] == "not_found"  # type: ignore[index]
