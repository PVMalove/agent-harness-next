"""Shared helpers of the runtime-store seam tests: a 1.x state written by the real Python ledger,
and the real ``harness-runtime`` binary."""

from __future__ import annotations

import atexit
import collections
import contextlib
import hashlib
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from unittest import mock

import pytest

from harness.health.hook_catalog import runtimes, settings_bytes
from harness.json_types import JsonObject as Document
from harness.orchestration.core.constants import BatchState, DispatchState
from harness.orchestration.ledger.lifecycle import (
    BatchRecord,
    CheckpointRecord,
    DispatchRecord,
    DispatchStatusRecord,
    JsonObject,
    JsonValue,
    RECORD_DIRECTORIES,
    LifecycleLedger,
    PlanRecord,
    _canonical,
)

from harness.storage import ORCHESTRATION_STATE_REL
from tests.core.hooks.support import install_hooks

from .fake_clock import SITE, FakeClock
from .legacy_state import seed_file_ledger

STATE_REL = ORCHESTRATION_STATE_REL
ROOT = Path(__file__).resolve().parents[2]
BATCH_ID = "batch-aaaaaaaa-0000-4000-8000-000000000001"
SNAPSHOT_COMMIT = "4" * 40
DISPATCH_IDS = (
    "dispatch-11111111-0000-4000-8000-000000000001",
    "dispatch-22222222-0000-4000-8000-000000000002",
)


def runtime_binary() -> Path:
    configured = os.environ.get("HARNESS_RUNTIME_BIN")
    name = "harness-runtime.exe" if sys.platform == "win32" else "harness-runtime"
    binary = (
        Path(configured)
        if configured
        else ROOT / "native/harness-runtime/target/debug" / name
    )
    if binary.is_file():
        return binary
    message = (
        f"build harness-runtime first (cargo build in native/harness-runtime): {binary}"
    )
    if os.environ.get("HARNESS_REQUIRE_RUNTIME") == "1":
        pytest.fail(message)
    pytest.skip(message)


def plan_fields(batch_id: str = BATCH_ID) -> JsonObject:
    """The fields a batch and its immutable plan share, as the coordinator writes them: a state
    that lacks one is a batch ``ledger validate`` rejects."""
    return {
        "batch_id": batch_id,
        "created_at": "2026-10-01T00:00:00+00:00",
        "base_commit": "1" * 40,
        "integration_ref": "integration/example",
        "branch_start_commit": "2" * 40,
        "ticket": "#1",
        "branch": "feature/issue-1-example",
        "worktree": "/var/projects/example/.harness/.sandboxes/worktrees/issue-1-example",
        "zone": None,
        "allowed_paths": ["a/**"],
        "definition_of_done": ["The example is done."],
        "prohibited_changes": [],
        "developer_verification_commands": ["make test"],
        "verification_commands": ["make test"],
        "required_gates": ["review", "qa"],
        "dependencies": [],
        "approval_policy": "manual",
        "communication_policy": {
            "agent_to_agent_language": "en",
            "coordinator_report_language": "ru",
        },
        "scope_preflight": {"status": "clean", "outside_allowed_paths": []},
        "harness_runtime_sha256": "3" * 64,
        "write_paths": ["a/**"],
    }


def _digest(value: JsonObject) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def build_state(
    repo: Path,
    *,
    second_status: DispatchState = DispatchState.APPROVED,
    owes_reassessment_without_candidate: bool = False,
) -> LifecycleLedger:
    """A repository whose state directory a 1.x installation wrote: one batch of two dispatches,
    the first reported."""
    ledger = seed_file_ledger(repo / STATE_REL)
    generation = ledger.records_root()
    first, second = DISPATCH_IDS
    dispatches = [
        DispatchRecord(
            dispatch_id,
            BATCH_ID,
            DispatchState.APPROVED,
            {"approved_at": "2026-10-01T00:00:00+00:00"},
            {
                "role": role,
                "purpose": "work",
                "note": "café \U0001f600",
                "ratio": 1e-05,
                "snapshot_commit": SNAPSHOT_COMMIT,
                "definition_of_done": ["The example is done."],
                "dependencies": [],
                "write_paths": ["a/**"],
                "prohibited_changes": [],
            },
        )
        for dispatch_id, role in ((first, "developer"), (second, "qa"))
    ]
    report: JsonObject = {
        "dispatch_id": first,
        "outcome": "completed",
        "output": "done",
    }
    ledger.write_immutable(
        generation / "reports" / f"{first}.json", report, artifact=True
    )
    entries: list[JsonValue] = [
        {
            "dispatch_id": first,
            "state": "reported",
            "brief_sha256": _digest(dispatches[0].to_dict()),
            "report": f"reports/{first}.json",
            "report_sha256": _digest(report),
        },
        {
            "dispatch_id": second,
            "state": "approved",
            "brief_sha256": _digest(dispatches[1].to_dict()),
        },
    ]
    batch_fields = plan_fields()
    reassessment: JsonObject = (
        {"risk_reassessment_required": True}
        if owes_reassessment_without_candidate
        else {
            "risk_reassessment_required": True,
            "risk_reassessment_candidate": "a" * 40,
            "risk_reassessment_triggers": ["transactions"],
        }
    )
    ledger.write_record(PlanRecord(BATCH_ID, dict(batch_fields)))
    ledger.write_record(
        BatchRecord(
            BATCH_ID, BatchState.ACTIVE, entries, None, {**batch_fields, **reassessment}
        )
    )
    for record in dispatches:
        ledger.write_record(record)
    ledger.write_record(DispatchStatusRecord(first, DispatchState.REPORTED, {}))
    ledger.write_record(DispatchStatusRecord(second, second_status, {}))
    ledger.write_record(CheckpointRecord("checkpoint-0001", {"dispatch_id": first}))
    return ledger


# The human approval of a cutover, as ``harness-runtime migrate`` takes it.
MIGRATE_APPROVAL = (
    "--approved-by",
    "Malove",
    "--approved-at",
    "2026-09-17T00:00:00+00:00",
    "--reason",
    "cut the scratch state over to the runtime store",
)


def migrate(
    repo: Path,
    *,
    env: dict[str, str] | None = None,
    approval: tuple[str, ...] = MIGRATE_APPROVAL,
) -> subprocess.CompletedProcess[str]:
    """``harness-runtime migrate --repo <repo>`` with ``approval`` as its own process."""
    return subprocess.run(
        [str(runtime_binary()), "migrate", "--repo", str(repo), *approval],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **(env or {})},
    )


def tree(root: Path, *, skip: tuple[str, ...] = ()) -> dict[str, bytes]:
    """Every file below ``root`` and its bytes, keyed by ``/`` path."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.relative_to(root).as_posix().startswith(skip)
    }


def coordinator(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """The 1.x coordinator CLI against ``repo``."""
    return subprocess.run(
        [
            sys.executable,
            str(ROOT / "harness/orchestration/coordinator.py"),
            "--repo",
            str(repo),
            *args,
        ],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )


def load(path: Path) -> JsonObject:
    loaded: JsonObject = json.loads(path.read_text(encoding="utf-8"))
    return loaded


class PausedMigrate:
    """A debug-build ``harness-runtime migrate`` that waits at one step boundary.

    ``HARNESS_RUNTIME_TEST_PAUSE_AT`` makes the process print ``PAUSED:<step>`` and wait for a line
    on stdin; a test kills it there, or changes the state first and then resumes it."""

    def __init__(
        self, repo: Path, step: str, *, env: dict[str, str] | None = None
    ) -> None:
        self.step = step
        self.process = subprocess.Popen(
            [str(runtime_binary()), "migrate", "--repo", str(repo), *MIGRATE_APPROVAL],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={**os.environ, "HARNESS_RUNTIME_TEST_PAUSE_AT": step, **(env or {})},
        )
        self._lines: list[str] = []
        self._paused = threading.Event()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self) -> None:
        stderr = self.process.stderr
        assert stderr is not None
        for line in stderr:
            self._lines.append(line)
            if line.strip() == f"PAUSED:{self.step}":
                self._paused.set()

    def wait_paused(self, timeout: float = 60.0) -> None:
        if not self._paused.wait(timeout):
            self.process.kill()
            pytest.fail(
                f"migrate did not pause at {self.step!r}: {''.join(self._lines)!r}"
            )

    def kill(self) -> None:
        """SIGKILL: the process cannot clean up anything."""
        self.process.kill()
        self.process.wait(timeout=30)
        self._reader.join(timeout=30)

    def resume(self) -> tuple[int, str, str]:
        """Let the process go on and return its exit code, stdout and stderr."""
        stdin = self.process.stdin
        assert stdin is not None
        stdin.write("\n")
        stdin.flush()
        stdin.close()
        stdout = self.process.stdout
        assert stdout is not None
        text = stdout.read()
        code = self.process.wait(timeout=60)
        self._reader.join(timeout=30)
        return code, text, "".join(self._lines)


def authorities(repo: Path) -> dict[str, bool]:
    """Which store is the authority of the state directory: the pointer decides."""
    state = repo / STATE_REL
    pointer = load(state / "ledger.json")
    marker = state / "AUTHORITY.json"
    return {
        "file-ledger": pointer["version"] == 3,
        "runtime-store": pointer["version"] == 4
        and marker.is_file()
        and load(marker)["authority"] == "runtime-store"
        and (state / "runtime.db").is_file(),
    }


# -- a repository whose state the real coordinator wrote ---------------------------------------------

ORCHESTRATION_ROOT = ROOT / "harness" / "orchestration"
APPROVAL = {"approved_by": "Malove", "approved_at": "2026-09-17T00:00:00+00:00"}
# The architect dispatch of the seam batches, as ``dispatch create`` takes it.
ARCHITECT_DISPATCH = {
    "role": "architect",
    "runtime": "claude",
    "purpose": "work",
    "model": "sonnet",
    "effort": "high",
}


def _git(repo: Path, *arguments: str) -> str:
    result = subprocess.run(
        ["git", *arguments], cwd=repo, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def coordinator_repository(tmp: Path) -> Path:
    """A git repository with an origin, a project config and the architect role manifest: what
    ``create_batch`` and ``create_dispatch`` touch for real."""
    origin = tmp / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", str(origin)], check=True, capture_output=True
    )
    repo = tmp / "work"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    (repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    (repo / "README.md").write_text("# Readme\n", encoding="utf-8")
    (repo / ".harness").mkdir()
    (repo / ".harness" / "project.json").write_text(
        json.dumps({"qa_gate_commands": ["true"]}), encoding="utf-8"
    )
    roles = repo / ".harness" / "orchestration" / "roles"
    roles.mkdir(parents=True)
    for name in ("architect", "developer"):
        (roles / f"{name}.md").write_text(
            (ORCHESTRATION_ROOT / "roles" / f"{name}.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    (repo / ".gitignore").write_text(
        ".harness/orchestration/state/\n.harness/orchestration/state-snapshots/\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "seed")
    _git(repo, "branch", "-M", "master")
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "origin", "master")
    return repo


def write_coordinator_state(
    tmp: Path,
    *,
    report: bool = True,
    ticket: str = "#797",
    state_from: Path | None = None,
    allowed_paths: tuple[str, ...] = ("**",),
) -> tuple[Path, dict[str, str]]:
    """The state of a real batch: planned, approved, one architect dispatch created and, unless
    ``report`` is false, sent, self-reported and reported (with ``report`` false it stays approved,
    which the cutover accepts). Returns the repository and the ids.

    ``state_from`` is a state directory the batch is added to, such as a copy of the state of a
    real repository: the measurement runs on a ledger of that size."""
    import argparse

    from harness.orchestration import coordinator

    repo = coordinator_repository(tmp)
    if state_from is not None:
        shutil.copytree(state_from, repo / STATE_REL)
        # The copied ledger holds the batch that is open there; a new batch needs room beside it.
        (repo / ".harness" / "orchestration.json").write_text(
            json.dumps(
                {
                    "provider_profiles": {},
                    "assignment_plans": {},
                    "concurrency_budget": 99,
                    "verification_commands": [],
                }
            ),
            encoding="utf-8",
        )
    ids, brief = add_coordinator_batch(
        repo, tmp / "worktree", ticket=ticket, allowed_paths=allowed_paths
    )
    dispatch_id = ids["dispatch_id"]

    def args(**values: object) -> argparse.Namespace:
        return argparse.Namespace(repo=str(repo), state_dir=None, **values)

    if not report:
        # An approved dispatch is no live worker: the cutover accepts this state.
        return repo, ids
    launched = coordinator.send_dispatch(
        args(dispatch=dispatch_id, adapter=None, adapter_arg=None, checkout=None)
    )
    coordinator.self_report_dispatch(
        args(dispatch=dispatch_id, model="sonnet", worktree=launched["worker_worktree"])
    )
    path = architect_report_file(repo, dispatch_id, brief)
    coordinator.submit_report(args(file=str(path)))
    return repo, ids


def legacy_closed_batch_with_live_status(tmp_path: Path) -> tuple[Path, str, str]:
    """A cut-over store from the file ledger an older coordinator left: the batch closed beside
    an ``approved`` status. Returns the repository, the batch id and the dispatch id.

    The store refuses both audited ways there (closing a batch with a live dispatch, and giving a
    dispatch of a closed batch a live status again, #1370), so the inconsistency is written into
    the file ledger, with its audit record, before the cutover imports it."""
    repo, ids = write_coordinator_state(tmp_path, report=False)
    ledger = LifecycleLedger(repo / STATE_REL)
    path = ledger.records_root() / f"batches/{ids['batch_id']}.json"
    before = json.loads(path.read_text(encoding="utf-8"))
    closed: JsonObject = {
        **before,
        "state": "abandoned",
        "abandoned": {
            "approved_by": "operator",
            "approved_at": "2026-11-13T09:00:00Z",
            "reason": "the worker died",
        },
    }
    generation, relative = ledger._selected_path(path)
    before_sha = hashlib.sha256(path.read_bytes()).hexdigest()
    ledger._atomic_write(path, closed)
    ledger._append_audit(
        generation,
        "transition",
        {
            "path": relative,
            "before_sha256": before_sha,
            "from": before["state"],
            "to": "abandoned",
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        },
    )
    migrated = migrate(repo)
    assert migrated.returncode == 0, migrated.stderr
    return repo, ids["batch_id"], ids["dispatch_id"]


def add_coordinator_batch(
    repo: Path,
    worktree: Path,
    *,
    ticket: str,
    dispatch: bool = True,
    allowed_paths: tuple[str, ...] = ("**",),
    seed: bool = True,
) -> tuple[dict[str, str], JsonObject]:
    """A planned and approved batch of the file ledger of ``repo`` with one approved architect
    dispatch, in its own issue branch and ``worktree``: the ids and the brief. Without
    ``dispatch`` the batch stays planned, and the ids and the brief name no dispatch. A repository
    without state gets an empty file ledger first, unless ``seed`` is false."""
    import argparse

    from harness.orchestration import coordinator

    branch = f"feature/issue-{ticket.removeprefix('#')}-seam"
    _git(repo, "worktree", "add", "-b", branch, str(worktree), "master")
    if seed and LifecycleLedger(repo / STATE_REL).is_new_project():
        # The file ledger of installation 1.x, the source of a migration (ADR 0036).
        seed_file_ledger(repo / STATE_REL)

    def args(**values: object) -> argparse.Namespace:
        return argparse.Namespace(repo=str(repo), state_dir=None, **values)

    batch = coordinator.create_batch(
        args(
            ticket=ticket,
            goal=None,
            branch=branch,
            worktree=str(worktree),
            allowed_path=list(allowed_paths),
            integration_ref="master",
            definition_of_done=["read from the store"],
            prohibited_change=["secrets"],
            required_gate=None,
            dependency=None,
            expected_file=["services/x.py"],
            expected_service=["core"],
            expected_changed_lines=10,
            expected_context_tokens=None,
        )
    )
    batch_id = str(batch["batch_id"])
    coordinator.approve_batch(args(batch=batch_id, **APPROVAL))
    if not dispatch:
        return {"batch_id": batch_id}, {}
    fields = {
        "batch": batch_id,
        **ARCHITECT_DISPATCH,
        "candidate_commit": None,
        "delta_review_of": None,
    }
    proposal = coordinator.create_dispatch(args(propose=True, **fields))
    created = coordinator.create_dispatch(
        args(transition_digest=proposal["transition_digest"], **fields, **APPROVAL)
    )
    brief = created["brief"]
    assert isinstance(brief, dict)
    return {"batch_id": batch_id, "dispatch_id": str(brief["dispatch_id"])}, brief


def architect_report_file(repo: Path, dispatch_id: str, brief: JsonObject) -> Path:
    """The completion report of an architect dispatch, staged in the agent inbox."""
    from harness.orchestration.core import workspace

    commands = brief["verification_commands"]
    assert isinstance(commands, list)
    report = {
        "dispatch_id": dispatch_id,
        "ticket": brief["ticket"],
        "role": "architect",
        "outcome": "completed",
        "output": "done — café",
        "commit_sha": "not applicable — read-only role",
        "changed_files": [],
        "checks_run": [
            {"command": command, "result": "pass", "evidence": "n/a"}
            for command in commands
        ],
        "risks": {"status": "none", "details": ""},
        "blockers": {"status": "none", "details": ""},
        "next_coordinator_action": "decide",
        "report_language": "ru",
    }
    path = workspace._prepare_agent_inbox(repo) / f"{dispatch_id}.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


AUDITING = """
import json, os, runpy, sys
FORBIDDEN = (".coordinator.lock", "runtime.db", "/generations/")
CALLS = {"open", "os.scandir", "os.listdir", "os.mkdir", "os.rmdir", "os.remove", "os.rename", "os.replace", "os.stat"}
seen = []

def hook(event, arguments):
    if event not in CALLS:
        return
    text = " ".join(str(a) for a in arguments if isinstance(a, (str, bytes, os.PathLike)))
    if any(marker in text for marker in FORBIDDEN):
        seen.append([event, text])

sys.addaudithook(hook)
script = sys.argv[1]
sys.argv = [script] + sys.argv[2:]
code = 0
try:
    runpy.run_path(script, run_name="__main__")
except SystemExit as exit_:
    code = exit_.code or 0
finally:
    with open(os.environ["AUDIT_LOG"], "w", encoding="utf-8") as out:
        json.dump(seen, out)
sys.exit(code)
"""


def audited(
    repo: Path, runtime: ServingRuntime | None, command: list[str], log: Path
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    """Run one coordinator command with an audit hook that logs every use of the file ledger."""
    environ = {"XDG_RUNTIME_DIR": str(runtime.xdg)} if runtime else {}
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            AUDITING,
            str(ROOT / "harness/orchestration/coordinator.py"),
            "--repo",
            str(repo),
            *command,
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT),
            "AUDIT_LOG": str(log),
            **environ,
        },
    )
    events: list[list[str]] = json.loads(log.read_text(encoding="utf-8"))
    return result, events


# -- a real runtime process serving one repository ----------------------------------------------------

SHORT_TMP = (
    "/tmp"
    if sys.platform != "win32" and os.access("/tmp", os.W_OK | os.X_OK)
    else tempfile.gettempdir()
)


class ServingRuntime:
    """``harness-runtime serve --repo <repo>``, with a runtime directory short enough for a socket."""

    def __init__(
        self,
        repo: Path,
        *,
        env: dict[str, str] | None = None,
        xdg: Path | None = None,
        host_runtime_dir: Path | None = None,
        clock: FakeClock | None = None,
    ) -> None:
        """``env`` sets debug hooks; ``xdg`` takes over an earlier fixture-owned directory.

        ``clock`` moves the time of the runtime and of every CLI process started with
        ``environ``; the runtime then prints the ``TRACE:`` events ``wait_trace`` counts.

        ``host_runtime_dir`` borrows the real engine's directory without removing it on stop.
        Rootless Podman needs the same XDG_RUNTIME_DIR as its existing network namespace.
        """
        if host_runtime_dir is not None and xdg is not None:
            raise ValueError(
                "choose a host runtime directory or a fixture-owned directory"
            )
        self.host_runtime_dir = host_runtime_dir
        self.xdg = (
            host_runtime_dir.resolve()
            if host_runtime_dir is not None
            else xdg or Path(tempfile.mkdtemp(prefix="hr", dir=SHORT_TMP)).resolve()
        )
        self.clock = clock
        self.environ = {
            "XDG_RUNTIME_DIR": str(self.xdg),
            **(clock.env if clock else {}),
        }
        traced = {"HARNESS_RUNTIME_TEST_TRACE": "1"} if clock else {}
        self.process = subprocess.Popen(
            [str(runtime_binary()), "serve", "--repo", str(repo)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={**os.environ, **self.environ, **traced, **(env or {})},
        )
        stdout = self.process.stdout
        assert stdout is not None
        lines: queue.Queue[str] = queue.Queue()
        threading.Thread(
            target=lambda: lines.put(stdout.readline()), daemon=True
        ).start()
        self._paused: queue.Queue[str] = queue.Queue()
        self._injected: queue.Queue[str] = queue.Queue()
        self._traced: collections.Counter[str] = collections.Counter()
        self._trace_changed = threading.Condition()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        try:
            text = lines.get(timeout=30)
        except queue.Empty:
            self.stop()
            pytest.fail("harness-runtime printed no readiness line within 30 seconds")
        assert json.loads(text)["status"] == "ready"

    def _read_stderr(self) -> None:
        stderr = self.process.stderr
        assert stderr is not None
        for line in stderr:
            if line.startswith("PAUSED:"):
                self._paused.put(line.strip().removeprefix("PAUSED:"))
            elif line.startswith("INJECTED:"):
                self._injected.put(line.strip().removeprefix("INJECTED:"))
            elif line.startswith("TRACE:"):
                with self._trace_changed:
                    self._traced[line.strip().removeprefix("TRACE:")] += 1
                    self._trace_changed.notify_all()

    def traced(self, event: str) -> int:
        """How many times the runtime printed ``TRACE:<event>`` so far (a ``clock`` runtime)."""
        with self._trace_changed:
            return self._traced[event]

    def wait_trace(self, event: str, count: int, timeout: float = 30.0) -> None:
        """Wait until the runtime printed ``TRACE:<event>`` ``count`` times in all: the event a
        test waits for instead of sleeping; ``timeout`` only bounds a runtime that never gets
        there."""
        with self._trace_changed:
            if not self._trace_changed.wait_for(
                lambda: self._traced[event] >= count, timeout=timeout
            ):
                pytest.fail(
                    f"the runtime traced {event!r} {self._traced[event]} of {count} times"
                    f" within {timeout} seconds"
                )

    def wait_injected(self, step: str, timeout: float = 30.0) -> None:
        """Wait until the runtime reports that the debug failure ``step`` fired
        (``HARNESS_RUNTIME_TEST_FAIL_AT``): a hook that never fires fails the test."""
        try:
            reached = self._injected.get(timeout=timeout)
        except queue.Empty:
            pytest.fail(f"the runtime did not inject {step!r} within {timeout} seconds")
        assert reached == step

    def wait_paused(self, step: str, timeout: float = 30.0) -> None:
        """Wait until the runtime stops at the debug hook ``step`` (``HARNESS_RUNTIME_TEST_PAUSE_AT``)."""
        try:
            reached = self._paused.get(timeout=timeout)
        except queue.Empty:
            self.stop()
            pytest.fail(
                f"the runtime did not pause at {step!r} within {timeout} seconds"
            )
        assert reached == step

    def resume(self) -> None:
        """Let the paused request go on."""
        stdin = self.process.stdin
        assert stdin is not None
        stdin.write("\n")
        stdin.flush()

    def kill(self) -> None:
        """SIGKILL: the runtime cannot clean up anything; its directory stays for a successor."""
        self.process.kill()
        self.process.wait(timeout=30)

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=30)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream:
                try:
                    stream.close()
                except OSError:
                    pass
        if self.host_runtime_dir is None:
            shutil.rmtree(self.xdg, ignore_errors=True)


# -- the runtime store of a new project (ADR 0036) ----------------------------------------------------

_STORE_TEMPLATE: list[Path] = []


def store_template() -> Path:
    """The state directory of an empty runtime store, made once per test process by
    ``harness-runtime init``: a test copies it instead of paying for the init."""
    if not _STORE_TEMPLATE:
        base = Path(tempfile.mkdtemp(prefix="store-template-"))
        atexit.register(shutil.rmtree, base, True)
        result = subprocess.run(
            [str(runtime_binary()), "init", "--repo", str(base), *MIGRATE_APPROVAL],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        _STORE_TEMPLATE.append(base / STATE_REL)
    return _STORE_TEMPLATE[0]


def new_project_store(repo: Path) -> Path:
    """Give ``repo``, a repository without orchestration state, the runtime store
    ``harness-runtime init`` would create: a copy of ``store_template``. Returns the state
    directory."""
    state = repo / STATE_REL
    state.mkdir(parents=True, exist_ok=True)
    # A project ignores its state directory; `info/exclude` keeps the committed tree unchanged.
    exclude = Path(_git(repo, "rev-parse", "--git-path", "info/exclude"))
    exclude = exclude if exclude.is_absolute() else repo / exclude
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("a", encoding="utf-8") as handle:
        handle.write(f"/{STATE_REL.as_posix()}/\n")
    for name in ("runtime.db", "AUTHORITY.json", "ledger.json"):
        shutil.copyfile(store_template() / name, state / name)
    return state


def serve_new_project(repo: Path) -> ServingRuntime:
    """``new_project_store`` and a runtime serving it; the caller stops it."""
    new_project_store(repo)
    return ServingRuntime(repo)


def serve_new_project_for(
    case: unittest.TestCase,
    repo: Path,
    *,
    register: Callable[[Callable[[], object]], object] | None = None,
) -> ServingRuntime:
    """``serve_new_project`` for a ``unittest`` case: the runtime stops at its cleanup, and the
    in-process coordinator of the case reaches it through ``XDG_RUNTIME_DIR``. ``register`` takes
    the cleanups instead of ``case.addCleanup``."""
    cleanup = register or case.addCleanup
    runtime = serve_new_project(repo)
    cleanup(runtime.stop)
    patch = mock.patch.dict(os.environ, runtime.environ)
    patch.start()
    cleanup(patch.stop)
    return runtime


def bind_store_view_for(
    case: unittest.TestCase,
    repo: Path,
    *,
    register: Callable[[Callable[[], object]], object] | None = None,
) -> StoreRecords:
    """Bind one read view of the store of ``repo`` for the whole ``unittest`` case, as the view of
    one command (``command_state``) is bound: every coordinator block refreshes it, and the record
    readers of the coordinator answer from it. Returns the ``StoreRecords`` of the case.
    ``register`` takes the cleanups instead of ``case.addCleanup``."""
    cleanup = register or case.addCleanup
    from harness.orchestration.core import state_view
    from harness.orchestration.ledger import ledger_ops

    view = state_view.StateView(
        (repo / STATE_REL).resolve(), ledger_ops._runtime_fetch(repo)
    )
    bound = state_view.bind(view)
    bound.__enter__()
    cleanup(lambda: bound.__exit__(None, None, None))
    records = StoreRecords(repo, view)
    cleanup(lambda: shutil.rmtree(records.snapshot, True))
    return records


class StoreRecords:
    """The store counterpart of ``LifecycleLedger.records_root()`` for a test.

    Calling it reads every record collection of the store in one ``state.read`` and the text
    artifacts from ``runtime.db`` read-only, and writes them into a real directory in the layout of
    the file ledger, so a test reads them with ``pathlib``. The copy is a snapshot: a test that
    writes into it does not change the store."""

    def __init__(self, repo: Path, view: object) -> None:
        self.repo = repo
        self.view = view
        self.snapshot = Path(tempfile.mkdtemp(prefix="store-records-"))
        self.virtual_root = (repo / STATE_REL).resolve() / "runtime.db"

    def __call__(self) -> Path:
        import sqlite3

        from harness.orchestration.ledger import ledger_ops

        refresh = getattr(self.view, "refresh", None)
        if refresh is not None:
            refresh()
        fetched, _, _ = ledger_ops._runtime_fetch(self.repo)(
            STORE_RECORD_COLLECTIONS, [], None
        )
        shutil.rmtree(self.snapshot, ignore_errors=True)
        for name in STORE_RECORD_COLLECTIONS:
            (self.snapshot / name).mkdir(parents=True)
        for relative, record in fetched.items():
            path = self.snapshot / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
        database = self.repo / STATE_REL / "runtime.db"
        with contextlib.closing(
            sqlite3.connect(f"file:{database}?mode=ro", uri=True)
        ) as connection:
            for relative, data in connection.execute(
                "SELECT path, bytes FROM artifact"
            ):
                path = self.snapshot / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(
                    data if isinstance(data, bytes) else str(data).encode("utf-8")
                )
        return self.snapshot

    def stored(self, path: Path | str) -> Path:
        """The snapshot copy of ``path``, a virtual store path a coordinator answer names (such as
        the ``report`` of ``report complete``); a real path stays as it is."""
        try:
            relative = Path(path).relative_to(self.virtual_root)
        except ValueError:
            return Path(path)
        return self() / relative


# The record collections of the store a test snapshot holds: the record directories of the file
# ledger, which the runtime serves as collections (``audit`` is the chain and the imported audit).
STORE_RECORD_COLLECTIONS = RECORD_DIRECTORIES


class RuntimeHandle(Protocol):
    """What a client of a test needs from a serving runtime: its environment and its clock."""

    environ: dict[str, str]
    clock: FakeClock | None

    def stop(self) -> None: ...


def install_project_hooks(project: Path) -> Path:
    """The project hooks and the Claude Code settings of the template in ``project``: the files
    ``harness init`` installs into ``.claude/``, and ``.harness/health/runtime_build.py`` that the
    ``runtime-autostart`` hook loads; the settings document."""
    install_hooks(project)
    health = project / ".harness" / "health"
    health.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(
        ROOT / "harness" / "health" / "runtime_build.py", health / "runtime_build.py"
    )
    settings = project / ".claude" / "settings.local.json"
    [claude] = [item for item in runtimes() if item.runtime == "claude"]
    settings.write_bytes(settings_bytes(claude, project))
    return settings


def hook_handlers(settings: Path, event: str, tool: str = "") -> list[str]:
    """The commands of the handlers that Claude Code runs for ``event`` and ``tool``."""
    document = json.loads(settings.read_text(encoding="utf-8"))
    commands: list[str] = []
    for group in document["hooks"].get(event, []):
        matcher = str(group.get("matcher", ""))
        if matcher in ("", "*") or (tool and re.fullmatch(matcher, tool)):
            commands.extend(str(handler["command"]) for handler in group["hooks"])
    return commands


def run_handler(
    command: str, project: Path, payload: JsonObject, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """One hook handler as Claude Code runs it: ``/bin/sh -c`` in a new session, the payload on
    stdin, ``CLAUDE_PROJECT_DIR`` and ``CLAUDE_PID`` set."""
    environ = {
        key: value for key, value in os.environ.items() if key != "SANDBOX_RUNTIME"
    }
    environ.update(
        {"CLAUDE_PROJECT_DIR": str(project), "CLAUDE_PID": str(os.getpid()), **env}
    )
    return subprocess.run(
        ["/bin/sh", "-c", command],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=environ,
        cwd=project,
        start_new_session=True,
        check=False,
        timeout=120,
    )


def autostart_message(done: subprocess.CompletedProcess[str]) -> str:
    """The ``systemMessage`` of the ``runtime-autostart`` handler, or an empty string."""
    text = done.stdout.strip()
    return str(json.loads(text).get("systemMessage", "")) if text else ""


class HookStartedRuntime:
    """``harness-runtime serve`` that the installed ``runtime-autostart`` hook started before a
    coordinator command of ``repo`` (ADR 0031): the binary is ``harness-runtime`` on the ``PATH``
    of the hook, ``env`` reaches the runtime through the hook. ``stop`` runs the ``Stop`` handler
    and waits until the runtime stopped itself."""

    def __init__(self, repo: Path, project: Path, env: dict[str, str]) -> None:
        self.repo = repo
        self.project = project
        self.settings = install_project_hooks(project)
        self.clock: FakeClock | None = None
        self.xdg = Path(tempfile.mkdtemp(prefix="hr", dir=SHORT_TMP)).resolve()
        self.environ = {"XDG_RUNTIME_DIR": str(self.xdg)}
        binaries = project / "bin"
        binaries.mkdir()
        (binaries / "harness-runtime").symlink_to(runtime_binary())
        path = os.pathsep.join(
            part
            for part in (env.get("PATH", ""), str(binaries), os.environ.get("PATH", ""))
            if part
        )
        # The session project is ``repo``: the hook runs only its main checkout's binary. The
        # handlers name the hooks installed in ``project`` by their path.
        self.hook_env = {
            **env,
            "PATH": path,
            "CLAUDE_PROJECT_DIR": str(repo),
            **self.environ,
        }
        [command] = self.handlers("PreToolUse", "Bash")
        self.command = command
        done = self.pre_tool(f"--repo {repo} dispatch status")
        message = autostart_message(done)
        found = _PID.search(message)
        assert done.returncode == 0 and found, (done.stdout, done.stderr)
        self.pid = int(found.group(1))
        self.message = message

    def handlers(self, event: str, tool: str = "") -> list[str]:
        """The ``runtime-autostart`` handlers of ``event`` with the installed hook path."""
        return [
            handler.replace("${CLAUDE_PROJECT_DIR}", str(self.project))
            for handler in hook_handlers(self.settings, event, tool)
            if "guard.sh" in handler
        ]

    def pre_tool(self, arguments: str) -> subprocess.CompletedProcess[str]:
        """The autostart handler before ``coordinator.py <arguments>`` of this repository."""
        coordinator = self.repo / ".harness" / "orchestration" / "coordinator.py"
        payload: JsonObject = {
            "session_id": "hook-runtime",
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": f'python3 "{coordinator}" {arguments}'},
            "cwd": str(self.repo),
        }
        return run_handler(self.command, self.project, payload, self.hook_env)

    def socket_exists(self) -> bool:
        return any(self.xdg.rglob("*.sock"))

    def stop(self) -> None:
        payload: JsonObject = {
            "session_id": "hook-runtime",
            "hook_event_name": "Stop",
            "stop_hook_active": False,
            "cwd": str(self.repo),
        }
        for command in self.handlers("Stop"):
            run_handler(command, self.project, payload, self.hook_env)
        deadline = time.monotonic() + 15
        while self.socket_exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        if sys.platform != "win32":  # signal.SIGKILL is POSIX-only
            with contextlib.suppress(ProcessLookupError):
                os.kill(self.pid, signal.SIGKILL)
        shutil.rmtree(self.xdg, ignore_errors=True)


_PID = re.compile(r"pid (\d+)")


def store_call(
    repo: Path,
    runtime: RuntimeHandle,
    operation: str,
    payload: JsonObject | None = None,
    *,
    operation_id: str | None = None,
    batch_id: str | None = None,
    expected_revision: int | None = None,
) -> JsonObject:
    """One request of a test to the runtime of ``repo``; the answer is the result of the call.

    A refusal is raised as ``RuntimeClientError``."""
    import uuid

    from harness.orchestration.runtime_client import RuntimeClient

    clock = runtime.clock
    reply = RuntimeClient(
        repo, environ=runtime.environ, clock=clock.time if clock else time.time
    ).call(
        operation,
        operation_id=operation_id or f"{operation}-{uuid.uuid4().hex}",
        payload=payload,
        batch_id=batch_id,
        expected_revision=expected_revision,
        timeout_seconds=30.0,
    )
    return {**reply.result, "_revision": reply.revision}


def store_records(
    repo: Path, runtime: RuntimeHandle, *paths: str
) -> dict[str, JsonObject]:
    """The records of the runtime store at ``paths``."""
    answer = store_call(repo, runtime, "state.read", {"paths": list(paths)})
    records = answer["records"]
    assert isinstance(records, dict)
    return {
        path: record for path, record in records.items() if isinstance(record, dict)
    }


def store_revisions(repo: Path, runtime: ServingRuntime, *paths: str) -> dict[str, int]:
    answer = store_call(repo, runtime, "state.read", {"paths": list(paths)})
    revisions = answer["revisions"]
    assert isinstance(revisions, dict)
    found: dict[str, int] = {}
    for path, revision in revisions.items():
        assert isinstance(revision, int)
        found[path] = revision
    return found


class Store:
    """A cut-over repository with a working dispatch and the runtime that serves it."""

    def __init__(
        self,
        tmp: Path,
        *,
        allowed_paths: tuple[str, ...] = ("**",),
        clock: FakeClock | None = None,
    ) -> None:
        self.repo, ids = write_coordinator_state(
            tmp, report=False, allowed_paths=allowed_paths
        )
        self.batch = ids["batch_id"]
        self.dispatch = ids["dispatch_id"]
        result = migrate(self.repo)
        assert result.returncode == 0, result.stderr
        self.runtime = ServingRuntime(self.repo, clock=clock)
        # Both commands write through the runtime: the dispatch becomes dispatched, then working.
        sent = self.run("dispatch", "send", "--dispatch", self.dispatch)
        assert sent.returncode == 0, sent.stderr
        worktree = json.loads(sent.stdout)["worker_worktree"]
        reported = self.run(
            "dispatch",
            "self-report",
            "--dispatch",
            self.dispatch,
            "--model",
            "sonnet",
            "--worktree",
            worktree,
        )
        assert reported.returncode == 0, reported.stderr

    @property
    def batch_path(self) -> str:
        return f"batches/{self.batch}.json"

    @property
    def status_path(self) -> str:
        return f"dispatch-status/{self.dispatch}.json"

    @property
    def database(self) -> Path:
        return self.repo / STATE_REL / "runtime.db"

    def run(self, *command: str) -> subprocess.CompletedProcess[str]:
        return coordinator_with(self.repo, self.runtime, *command)

    def heartbeat(self) -> subprocess.CompletedProcess[str]:
        return self.run("dispatch", "heartbeat", "--dispatch", self.dispatch)

    def revisions(self, *paths: str) -> dict[str, int]:
        return store_revisions(self.repo, self.runtime, *paths)

    def audit_records(self) -> int:
        """The revision of the store: the sequence number of the last audit record."""
        revision = store_call(self.repo, self.runtime, "state.read")["_revision"]
        assert isinstance(revision, int)
        return revision

    def validate(self, *, full: bool = True) -> JsonObject:
        return store_call(self.repo, self.runtime, "state.validate", {"full": full})

    def report_file(self) -> Path:
        path = f"dispatches/{self.dispatch}.json"
        brief = store_records(self.repo, self.runtime, path)[path]
        return architect_report_file(self.repo, self.dispatch, brief)

    def submit_report(self) -> subprocess.CompletedProcess[str]:
        return self.run("report", "submit", "--file", str(self.report_file()))

    def stop_runtime(self) -> None:
        """Stop the runtime and remove its directory."""
        self.runtime.stop()

    def restart_runtime(self, env: dict[str, str] | None = None) -> None:
        """Kill the runtime and start another in the same runtime directory, with debug hooks
        ``env``: the hooks fire once for each process, so a setup that wrote already is past them."""
        xdg = self.runtime.xdg
        self.runtime.kill()
        self.runtime = ServingRuntime(
            self.repo, env=env, xdg=xdg, clock=self.runtime.clock
        )

    def start(self, *command: str) -> subprocess.Popen[str]:
        """A coordinator command that runs while the test goes on."""
        return coordinator_popen(self.repo, self.runtime, *command)


def coordinator_popen(
    repo: Path, runtime: RuntimeHandle, *args: str
) -> subprocess.Popen[str]:
    """The coordinator CLI against ``repo`` as a process that the test waits for later."""
    return subprocess.Popen(
        [
            sys.executable,
            str(ROOT / "harness/orchestration/coordinator.py"),
            "--repo",
            str(repo),
            *args,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=cli_environ(runtime),
    )


def cli_environ(runtime: RuntimeHandle | None) -> dict[str, str]:
    """The environment of a coordinator CLI process that reaches ``runtime`` and shares its clock."""
    environ = {**os.environ, **(runtime.environ if runtime else {})}
    site = [str(SITE)] if runtime is not None and runtime.clock is not None else []
    environ["PYTHONPATH"] = os.pathsep.join([*site, str(ROOT)])
    return environ


def coordinator_with(
    repo: Path, runtime: RuntimeHandle | None, *args: str, python: str | None = None
) -> subprocess.CompletedProcess[str]:
    """The coordinator CLI against ``repo``, reaching the runtime of ``runtime``."""
    command = (
        [sys.executable, "-c", python]
        if python
        else [sys.executable, str(ROOT / "harness/orchestration/coordinator.py")]
    )
    return subprocess.run(
        [*command, "--repo", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
        env=cli_environ(runtime),
    )


# -- an external dispatch the runtime supervises ------------------------------------------------------

# The fake adapter of the supervised seam: it logs its launch, ignores SIGTERM when asked (or counts
# it in ``terms.log``), starts a member of its group that waits for ``member_release`` when asked,
# waits in the foreground for ``release`` and exits with the code in ``exit_code``.
FAKE_ADAPTER = """
import json, os, signal, subprocess, sys, time
from pathlib import Path
control = Path({control!r})
if (control / "ignore_term").exists():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
def count_term(*_):
    with open(control / "terms.log", "a", encoding="utf-8") as log:
        log.write("TERM\\n")
if (control / "count_term").exists():
    signal.signal(signal.SIGTERM, count_term)
if (control / "member").exists():
    wait = "while [ ! -e member_release ]; do sleep 0.05; done"
    member = subprocess.Popen(["sh", "-c", wait], cwd=control, stdin=subprocess.DEVNULL)
    (control / "member.pid").write_text(str(member.pid), encoding="utf-8")
with open(control / "launches.log", "a", encoding="utf-8") as log:
    log.write(json.dumps({{"pid": os.getpid(), "ppid": os.getppid(), "pgid": os.getpgid(0),
                          "operation_id": os.environ.get("HARNESS_OPERATION_ID"),
                          "dispatch_id": os.environ.get("HARNESS_DISPATCH_ID"),
                          "argv": sys.argv[1:]}}) + "\\n")
while not (control / "release").exists():
    time.sleep(0.05)
code = control / "exit_code"
sys.exit(int(code.read_text()) if code.exists() else 0)
"""

# The worker part of a fake `claude` or `codex app-server` behind a real adapter; it lives in the
# control directory and follows ``worker.json`` there: ``hang`` sleeps until it is killed;
# otherwise it waits ``delay`` seconds, writes each ``writes`` path (absolute path -> text) as its
# native filesystem policy ``may_write`` allows, with ``report`` runs the lifecycle the prompt asks
# for (self-report from its Git top-level, heartbeat, report submit) and returns ``exit_code``.
# ``worker.log`` holds one JSON line per event and per coordinator answer.
FAKE_WORKER = """
import json, os, subprocess, sys, time
from pathlib import Path
control = Path(__file__).resolve().parent
plan = json.loads((control / "worker.json").read_text(encoding="utf-8"))

def record(**fields):
    with open(control / "worker.log", "a", encoding="utf-8") as log:
        log.write(json.dumps(fields) + "\\n")

def may_write(path):
    return True

def lifecycle():
    record(event="started", pid=os.getpid(), pgid=os.getpgid(0))
    while plan.get("hang"):
        time.sleep(0.05)
    time.sleep(plan.get("delay", 0))
    for target, text in plan.get("writes", {}).items():
        if may_write(target):
            Path(target).write_text(text, encoding="utf-8")
        record(event="write", path=target, written=may_write(target))
    if plan.get("report"):
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True,
                             text=True, check=True).stdout.strip()
        cli = [sys.executable, plan["coordinator"], "--repo", plan["repo"]]
        path = os.pathsep.join(p for p in (os.environ.get("PYTHONPATH"), plan["root"]) if p)
        for step in (
            ["dispatch", "self-report", "--dispatch", plan["dispatch"], "--model",
             plan["model"], "--worktree", top],
            ["dispatch", "heartbeat", "--dispatch", plan["dispatch"]],
            ["report", "submit", "--file", plan["report"]],
        ):
            done = subprocess.run(cli + step, capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONPATH": path})
            record(event=" ".join(step[:2]), code=done.returncode, stderr=done.stderr[-2000:])
    if plan.get("stderr"):
        sys.stderr.write(plan["stderr"])
        sys.stderr.flush()
    return plan.get("exit_code", 0)
"""

FAKE_CLAUDE = """
import shlex

def emit(event):
    print(json.dumps(event), flush=True)

command = json.loads(sys.stdin.readline())["message"]["content"].splitlines()[-1]
emit({"type": "system", "subtype": "init"})
emit({"type": "assistant", "message": {"content": [
    {"type": "tool_use", "id": "probe", "name": "Bash", "input": {"command": command}},
]}})
probe = subprocess.run(shlex.split(command), capture_output=True, text=True, check=False)
emit({"type": "user", "message": {"content": [
    {"type": "tool_result", "tool_use_id": "probe", "is_error": probe.returncode != 0,
     "content": probe.stderr if probe.returncode else probe.stdout},
]}})
emit({"type": "result", "subtype": "success", "is_error": probe.returncode != 0})
if probe.returncode:
    sys.exit(probe.returncode)
prompt = json.loads(sys.stdin.readline())["message"]["content"]
record(event="claude", argv=sys.argv[1:], prompt=prompt)
sys.exit(lifecycle())
"""

# A fake `codex app-server`: it answers the adapter's requests with the identity it was asked
# for and, after turn/start, runs the worker and ends the turn (or exits with its code). The worker
# writes only where the adapter's ``--config`` permission profile grants ``write`` to the most
# specific path entry, the way the native profile resolves a path.
FAKE_CODEX = """
import tomllib
if sys.argv[1:2] != ["app-server"]:
    sys.exit(9)
config = {}
for flag, value in zip(sys.argv, sys.argv[1:]):
    if flag == "--config":
        config.update(tomllib.loads(value))
filesystem = config["permissions"][config["default_permissions"]]["filesystem"]

def may_write(path):
    target = os.path.realpath(path)
    matched, access = "", filesystem.get(":root", "none")
    for root, mode in filesystem.items():
        root = os.path.realpath(root) if not root.startswith(":") else ""
        if root and len(root) > len(matched) and (
            target == root or target.startswith(root + os.sep)
        ):
            matched, access = root, mode
    return access == "write"
for line in sys.stdin:
    request = json.loads(line)
    method, params = request.get("method"), request.get("params", {})
    if method == "initialize":
        result = {}
    elif method == "hooks/list":
        # The hooks of the session flags run only when the thread trusts their hash.
        status = "trusted" if "threadId" in params and trusted else "untrusted"
        hook = {"key": "flags:0", "source": "sessionFlags", "eventName": "preToolUse",
                "currentHash": "sha256:1", "trustStatus": status, "enabled": True}
        result = {"data": [{"cwd": os.getcwd(), "hooks": [hook]}]}
    elif method == "thread/start":
        trusted = params["config"]["hooks.state"] == {"flags:0": {"trusted_hash": "sha256:1"}}
        result = {"thread": {"id": "thread-supervised"}, "model": params["model"],
                  "cwd": params["cwd"],
                  "reasoningEffort": params.get("config", {}).get("model_reasoning_effort"),
                  "activePermissionProfile": {"id": params["permissions"]}}
    elif method == "command/exec":
        command = params["command"]
        assert params["permissionProfile"] == config["default_permissions"]
        assert all(may_write(path) for path in command[2:]), command[2:]
        probe = subprocess.run(command, cwd=params["cwd"], capture_output=True,
                               text=True, check=False)
        result = {"exitCode": probe.returncode, "stdout": probe.stdout, "stderr": probe.stderr}
    elif method == "turn/start":
        result = {"turn": {"id": "turn-supervised", "status": "inProgress"}}
    else:
        continue
    print(json.dumps({"id": request["id"], "result": result}), flush=True)
    if method == "turn/start":
        code = lifecycle()
        if code:
            sys.exit(code)
        print(json.dumps({"method": "turn/completed",
                          "params": {"turn": {"status": "completed"}}}), flush=True)
"""


def _supervised_config(execution_policy: JsonObject) -> JsonObject:
    runtime: JsonObject = {
        "claude": {"profiles": ["p"], "model": "sonnet", "effort": "high"}
    }
    return {
        "provider_profiles": {
            "p": {
                "capabilities": [
                    "architecture-analysis",
                    "backend-development",
                    "code-review",
                ],
                "fallback": [],
                "known_limitations": ["none"],
            }
        },
        "assignment_plans": {
            "architect": {
                "zone": "repository",
                "runtimes": runtime,
                "transport": "external",
            },
            "developer": {"zone": "repository", "runtimes": runtime},
            "code-review": {"zone": "repository", "runtimes": runtime},
        },
        "backend_zones": {"repository": {"paths": ["**"]}},
        "concurrency_budget": 1,
        "verification_commands": ["true"],
        "execution_policy": execution_policy,
    }


def labelled_groups(dispatch_id: str) -> set[int]:
    """The process groups whose leader carries the label of ``dispatch_id``."""
    groups: set[int] = set()
    if sys.platform == "win32":
        return groups  # /proc and process groups are POSIX-only
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            environ = (entry / "environ").read_bytes().split(b"\0")
            if f"HARNESS_DISPATCH_ID={dispatch_id}".encode() in environ:
                groups.add(os.getpgid(int(entry.name)))
        except OSError:
            continue
    return groups


@dataclass(frozen=True)
class Launch:
    """One start of the fake adapter, as it logged itself."""

    pid: int
    ppid: int
    pgid: int
    operation_id: str | None
    dispatch_id: str | None = None


class Supervised:
    """A cut-over repository whose external architect dispatch was created after the cutover, so
    its approved brief pins ``execution``; the runtime that serves it, and a fake foreground
    adapter driven through ``control``. ``close`` kills every process group the dispatch left.

    ``access_policy`` selects the built-in docker executor with that policy, so the runtime
    launches the worker in a container of the engine on its ``PATH``; ``create=False`` leaves the
    dispatch to ``create``."""

    def __init__(
        self,
        tmp: Path,
        *,
        timeout: int = 600,
        grace: int = 1,
        env: dict[str, str] | None = None,
        access_policy: JsonObject | None = None,
        create: bool = True,
        host_runtime_dir: Path | None = None,
        clock: FakeClock | None = None,
    ) -> None:
        repo = coordinator_repository(tmp)
        role = repo / ".harness" / "orchestration" / "roles" / "code-review.md"
        role.write_text(
            (ORCHESTRATION_ROOT / "roles" / "code-review.md").read_text(
                encoding="utf-8"
            ),
            encoding="utf-8",
        )
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", "the review role")
        config = _supervised_config(
            {
                "worker_execution_timeout_seconds": timeout,
                "stop_grace_seconds": grace,
                "dispatch_poll_interval_seconds": 1,
            }
        )
        if access_policy is not None:
            config["access_policy"] = access_policy
            config["extensions"] = {"runtime_access": "docker"}
            # The artifacts root every container plan mounts, as `harness install` creates it.
            (repo / ".harness" / ".sandboxes" / "scratch").mkdir(parents=True)
        (repo / ".harness" / "orchestration.json").write_text(
            json.dumps(config), encoding="utf-8"
        )
        ids, _ = add_coordinator_batch(
            repo, tmp / "worktree", ticket="#805", dispatch=False
        )
        self.repo = repo
        self.batch = ids["batch_id"]
        assert migrate(repo).returncode == 0
        self.control = tmp / "control"
        self.control.mkdir()
        self.adapter = tmp / "adapter.py"
        self.adapter.write_text(
            FAKE_ADAPTER.format(control=str(self.control)), encoding="utf-8"
        )
        self.adapter_args: list[str] = []
        self.runtime = ServingRuntime(
            repo, env=env, host_runtime_dir=host_runtime_dir, clock=clock
        )
        self.dispatch = ""
        self.brief: JsonObject = {}
        if create:
            self.dispatch = self.create()

    def propose(self) -> subprocess.CompletedProcess[str]:
        """``dispatch propose`` of the architect dispatch."""
        return self.run(
            "dispatch",
            "propose",
            "--batch",
            self.batch,
            "--role",
            "architect",
            "--purpose",
            "work",
        )

    def create(self) -> str:
        """Propose and create the architect dispatch; its brief is ``self.brief``."""
        fields = ["--batch", self.batch, "--role", "architect", "--purpose", "work"]
        proposal = self.propose()
        assert proposal.returncode == 0, proposal.stderr
        digest = json.loads(proposal.stdout)["transition_digest"]
        created = self.run(
            "dispatch",
            "create",
            *fields,
            "--transition-digest",
            digest,
            "--approved-by",
            APPROVAL["approved_by"],
            "--approved-at",
            APPROVAL["approved_at"],
        )
        assert created.returncode == 0, created.stderr
        brief = json.loads(created.stdout)["brief"]
        assert brief["execution"]["supervisor"] == "harness-runtime", brief
        self.brief = brief
        self.dispatch = str(brief["dispatch_id"])
        return self.dispatch

    def run(self, *command: str) -> subprocess.CompletedProcess[str]:
        return coordinator_with(self.repo, self.runtime, *command)

    def send_command(self) -> list[str]:
        return [
            "dispatch",
            "send",
            "--dispatch",
            self.dispatch,
            "--adapter",
            str(self.adapter),
            *(f"--adapter-arg={argument}" for argument in self.adapter_args),
        ]

    def use_adapter(self, runtime: str, **plan: object) -> None:
        """Send through the real ``harness/adapters/<runtime>_worker.py`` (claude or codex)
        with a fake binary that follows ``plan`` (``FAKE_WORKER``). The adapter starts no worker
        without the hooks of the project."""
        install_hooks(self.repo)
        binary = self.control / f"fake-{runtime}"
        script = FAKE_CLAUDE if runtime == "claude" else FAKE_CODEX
        binary.write_text(
            f"#!{sys.executable}\n{FAKE_WORKER}{script}", encoding="utf-8"
        )
        binary.chmod(0o755)
        defaults = {
            "repo": str(self.repo),
            "root": str(ROOT),
            "coordinator": str(ROOT / "harness/orchestration/coordinator.py"),
            "dispatch": self.dispatch,
            "model": self.brief["resolved_model"],
        }
        (self.control / "worker.json").write_text(
            json.dumps({**defaults, **plan}), encoding="utf-8"
        )
        self.adapter = ROOT / "harness" / "adapters" / f"{runtime}_worker.py"
        self.adapter_args = [f"--{runtime}-bin={binary}"]

    def worker_log(self) -> list[JsonObject]:
        """The events the fake binary of ``use_adapter`` logged."""
        log = self.control / "worker.log"
        if not log.exists():
            return []
        lines = log.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]

    def send(self) -> subprocess.CompletedProcess[str]:
        return self.run(*self.send_command())

    def start_send(self) -> subprocess.Popen[str]:
        return coordinator_popen(self.repo, self.runtime, *self.send_command())

    @property
    def database(self) -> Path:
        return self.repo / STATE_REL / "runtime.db"

    def launches(self) -> list[Launch]:
        log = self.control / "launches.log"
        if not log.exists():
            return []
        found = []
        for line in log.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            found.append(
                Launch(
                    entry["pid"],
                    entry["ppid"],
                    entry["pgid"],
                    entry["operation_id"],
                    entry.get("dispatch_id"),
                )
            )
        return found

    def wait_launches(self, count: int, timeout: float = 30.0) -> list[Launch]:
        deadline = time.monotonic() + timeout
        while len(self.launches()) < count and time.monotonic() < deadline:
            time.sleep(0.05)
        return self.launches()

    def release(self, code: int = 0) -> None:
        (self.control / "exit_code").write_text(str(code), encoding="utf-8")
        (self.control / "release").write_text("", encoding="utf-8")

    def ignore_term(self) -> None:
        (self.control / "ignore_term").write_text("", encoding="utf-8")

    def count_term(self) -> None:
        """The adapter survives SIGTERM and logs each one it receives."""
        (self.control / "count_term").write_text("", encoding="utf-8")

    def terms(self) -> int:
        log = self.control / "terms.log"
        return len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0

    def wait_terms(self, count: int, timeout: float = 30.0) -> int:
        deadline = time.monotonic() + timeout
        while self.terms() < count and time.monotonic() < deadline:
            time.sleep(0.05)
        return self.terms()

    def add_member(self) -> None:
        """The adapter starts a member of its group that outlives it until ``release_member``."""
        (self.control / "member").write_text("", encoding="utf-8")

    def member(self, timeout: float = 30.0) -> int:
        path = self.control / "member.pid"
        deadline = time.monotonic() + timeout
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        return int(path.read_text(encoding="utf-8"))

    def release_member(self) -> None:
        (self.control / "member_release").write_text("", encoding="utf-8")

    def execution(self) -> JsonObject | None:
        answer = store_call(
            self.repo, self.runtime, "execution.observe", {"dispatch_id": self.dispatch}
        )
        execution = answer["execution"]
        return execution if isinstance(execution, dict) else None

    def wait_execution(self, state: str, timeout: float = 30.0) -> JsonObject:
        deadline = time.monotonic() + timeout
        while True:
            execution = self.execution()
            if (
                execution and execution["state"] == state
            ) or time.monotonic() > deadline:
                assert execution and execution["state"] == state, execution
                return execution
            time.sleep(0.05)

    def status(self) -> JsonObject:
        path = f"dispatch-status/{self.dispatch}.json"
        return store_records(self.repo, self.runtime, path)[path]

    def rows(self, sql: str, *params: object) -> list[tuple[object, ...]]:
        """Rows of the store, read directly: a test inspects what the runtime committed."""
        import sqlite3

        with contextlib.closing(
            sqlite3.connect(f"file:{self.database}?mode=ro", uri=True)
        ) as db:
            return list(db.execute(sql, params))

    def execution_actions(self) -> list[str]:
        return [
            str(action)
            for (action,) in self.rows(
                "SELECT action FROM audit WHERE action LIKE 'execution-%' ORDER BY seq"
            )
        ]

    def restart_runtime(self, env: dict[str, str] | None = None) -> None:
        """SIGKILL the runtime and start another in its directory with the hooks ``env``."""
        xdg = self.runtime.xdg
        host_runtime_dir = self.runtime.host_runtime_dir
        self.runtime.kill()
        self.runtime = ServingRuntime(
            self.repo,
            env=env,
            xdg=xdg if host_runtime_dir is None else None,
            host_runtime_dir=host_runtime_dir,
            clock=self.runtime.clock,
        )

    def close(self) -> None:
        self.release()
        self.release_member()
        if sys.platform != "win32":  # os.killpg and signal.SIGKILL are POSIX-only
            for group in labelled_groups(self.dispatch) if self.dispatch else set():
                with contextlib.suppress(OSError):
                    os.killpg(group, signal.SIGKILL)
        self.runtime.stop()


# -- recovery of a batch the store holds ------------------------------------------------------------


def headless(
    repo: Path, runtime: ServingRuntime, *args: str, python: str | None = None
) -> subprocess.CompletedProcess[str]:
    """The coordinator CLI as a console runs it: a new session with no terminal and stdin
    closed. ``python`` is a prelude that runs in the coordinator process before ``main``."""
    prelude = (python or "") + (
        "\nimport sys\nfrom harness.orchestration import coordinator\n"
        "sys.argv = ['coordinator', *sys.argv[1:]]\n"
        "raise SystemExit(coordinator.main())\n"
    )
    return subprocess.run(
        [sys.executable, "-c", prelude, "--repo", str(repo), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        start_new_session=True,
        env={**os.environ, "PYTHONPATH": str(ROOT), **runtime.environ},
    )


def planned_batch(tmp: Path) -> tuple[Path, dict[str, str]]:
    """A planned and approved batch that names no dispatch yet, written by the real coordinator."""
    repo = coordinator_repository(tmp)
    ids, _ = add_coordinator_batch(
        repo, tmp / "worktree", ticket="#797", dispatch=False
    )
    return repo, ids


# The project configuration of a batch the automatic policy approves, with worker attestation.
AUTO_CONFIG: JsonObject = {
    "provider_profiles": {
        "p": {
            "capabilities": [
                "architecture-analysis",
                "backend-development",
                "code-review",
            ],
            "fallback": [],
            "known_limitations": ["none"],
        }
    },
    "assignment_plans": {
        role: {
            "zone": "repository",
            "runtimes": {
                "claude": {"profiles": ["p"], "model": "sonnet", "effort": "high"}
            },
        }
        for role in ("architect", "developer", "code-review")
    },
    "backend_zones": {"repository": {"paths": ["**"]}},
    "concurrency_budget": 1,
    "verification_commands": ["true"],
    "approval_policy": "auto",
    "worker_attestation_required": True,
}


def failed_launch(tmp: Path) -> tuple[Path, dict[str, str]]:
    """A batch planned under ``approval_policy`` auto whose architect started in the wrong
    checkout: the real coordinator blocks the dispatch at its self-report (worktree-mismatch)."""
    import argparse

    from harness.orchestration import coordinator

    repo = coordinator_repository(tmp)
    role = repo / ".harness" / "orchestration" / "roles" / "code-review.md"
    role.write_text(
        (ORCHESTRATION_ROOT / "roles" / "code-review.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "the review role")
    (repo / ".harness" / "orchestration.json").write_text(
        json.dumps(AUTO_CONFIG), encoding="utf-8"
    )
    ids, _ = add_coordinator_batch(repo, tmp / "worktree", ticket="#797")

    def args(**values: object) -> argparse.Namespace:
        return argparse.Namespace(repo=str(repo), state_dir=None, **values)

    coordinator.send_dispatch(
        args(dispatch=ids["dispatch_id"], adapter=None, adapter_arg=None, checkout=None)
    )
    with pytest.raises(coordinator.CoordinatorError, match="worktree"):
        coordinator.self_report_dispatch(
            args(dispatch=ids["dispatch_id"], model="sonnet", worktree=str(repo))
        )
    return repo, ids


def hold_record(
    batch_id: str, reason: str = "unknown-value", message: str = "a fixture hold"
) -> Document:
    """A hold record of ``batch_id`` as the coordinator writes it."""
    return {
        "contract": "operationalHold.v1",
        "batch_id": batch_id,
        "state": "held",
        "failure": {
            "code": "integrity-failure",
            "step": f"hold:{reason}",
            "message": message,
        },
        "updated_at": "2026-10-29T00:00:00+00:00",
    }


def write_hold(
    repo: Path, runtime: ServingRuntime, batch_id: str, record: Document
) -> JsonObject:
    """Create the hold record of ``batch_id`` straight through ``state.write``."""
    return store_call(
        repo,
        runtime,
        "state.write",
        {
            "mutations": [
                {
                    "op": "create",
                    "path": f"recovery/hold/{batch_id}.json",
                    "content": _canonical(record),
                }
            ]
        },
        batch_id=batch_id,
    )


class Recovery:
    """A cut-over batch with one architect dispatch, the runtime that serves it, and the recovery
    commands as the console runs them: a coordinator process without a terminal or stdin.

    ``build`` writes another file-epoch state instead (``planned_batch``, ``failed_launch``): the
    repository and the ids of its batch and, when it has one, its dispatch."""

    def __init__(
        self,
        tmp: Path,
        *,
        report: bool = False,
        build: Callable[[Path], tuple[Path, dict[str, str]]] | None = None,
    ) -> None:
        self.repo, ids = (
            build(tmp) if build else write_coordinator_state(tmp, report=report)
        )
        self.batch = ids["batch_id"]
        self.dispatch = ids.get("dispatch_id", "")
        result = migrate(self.repo)
        assert result.returncode == 0, result.stderr
        self.runtime = ServingRuntime(self.repo)

    @property
    def batch_path(self) -> str:
        return f"batches/{self.batch}.json"

    @property
    def hold_path(self) -> str:
        return f"recovery/hold/{self.batch}.json"

    @property
    def intent_path(self) -> str:
        return f"recovery/intent/{self.batch}.json"

    def cli(
        self, *args: str, python: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        return headless(self.repo, self.runtime, *args, python=python)

    def recovery(
        self, action: str, *extra: str, python: str | None = None
    ) -> tuple[subprocess.CompletedProcess[str], Document | None]:
        """``recovery <action> --batch <batch>``: the process and the document it printed."""
        result = self.cli(
            "recovery", action, "--batch", self.batch, *extra, python=python
        )
        document = json.loads(result.stdout) if result.stdout.strip() else None
        return result, document

    def records(self, *paths: str) -> dict[str, Document]:
        return store_records(self.repo, self.runtime, *paths)

    def revisions(self, *paths: str) -> dict[str, int]:
        return store_revisions(self.repo, self.runtime, *paths)

    def audit_records(self) -> int:
        revision = store_call(self.repo, self.runtime, "state.read")["_revision"]
        assert isinstance(revision, int)
        return revision

    def write(self, *mutations: JsonObject, batch_id: str | None = None) -> JsonObject:
        """Data the coordinator never writes, straight through ``state.write``."""
        return store_call(
            self.repo,
            self.runtime,
            "state.write",
            {"mutations": list(mutations)},
            batch_id=batch_id or self.batch,
        )

    def replace(self, path: str, record: Document) -> JsonObject:
        revision = self.revisions(path)[path]
        return self.write(
            {
                "op": "replace",
                "path": path,
                "content": _canonical(record),
                "expected_revision": revision,
            }
        )

    def hold(
        self, reason: str = "unknown-value", message: str = "a fixture hold"
    ) -> None:
        """A hold record of the batch as the coordinator writes it."""
        write_hold(
            self.repo,
            self.runtime,
            self.batch,
            hold_record(self.batch, reason, message),
        )

    def stop(self) -> None:
        self.runtime.stop()
