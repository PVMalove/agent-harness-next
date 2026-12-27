"""Container QA through harness-runtime (ADR 0022, section 3; ADR 0025).

A QA dispatch whose approved brief pins ``qa_execution`` runs its command groups in containers.
The coordinator prepares the clean checkout on the host, so Git stays outside every container;
``qa.run`` of harness-runtime then runs one foreground container per command, and the coordinator
polls ``execution.observe`` until the run ends. The exit evidence of the runtime comes back as the
gate runner's ``GroupRun`` records: each stream is read from the runtime's file, checked against
its sha256 and sanitised, and a command whose ending the runtime classified keeps its real exit
code beside its failure domain.
"""

from __future__ import annotations

import hashlib
import re
import shlex
import signal
import threading
import time
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from ..gate_runner.gate_runner import (
    CleanRoomPolicy,
    CommandGroup,
    EvidenceContext,
    GateRunnerError,
    GroupContext,
    GroupExecutor,
    GroupRun,
    StageCommand,
    approved_command_text,
    concise_evidence,
    format_command_log,
    junit_failures,
    sanitise,
    stage_ids,
)
from .contract import JsonObject
from .core.constants import STATE_REL, FailureDomain
from .workflow.delivery import execution_operation_id, observed_execution

# Endings that leave no report: the QA is repeated as a new attempt of the same dispatch, with a
# new operation id and without spending the developer's retry budget.
NO_REPORT_DOMAINS = frozenset(
    {
        FailureDomain.INFRASTRUCTURE,
        FailureDomain.ENVIRONMENT_PREPARATION,
        FailureDomain.CANCELLED,
    }
)
TERMINAL_STATES = frozenset({"exited", "lost", "unknown"})
# The coordinator's backstop past the deadline the runtime gave the run, and how long a stopped
# run may take to end beyond its grace.
BACKSTOP_SECONDS = 60
END_WAIT_SECONDS = 30


class QaTerminated(SystemExit):
    """SIGTERM during a container QA run: the run is stopped and recorded, then the command
    exits with 128 + the signal number."""


def _terminate(signum: int, frame: object) -> None:
    raise QaTerminated(128 + signum)


@contextmanager
def _signals_held(main: bool) -> Iterator[None]:
    """Hold SIGINT and SIGTERM until the block ends, then raise the first one that came.

    ``qa.run`` answers with its receipt once the run is launched, and ``qa.stop`` stops only a run
    that has its receipt: a coordinator that left the call earlier would leave the runtime a run
    nobody stops."""
    if not main:
        yield
        return
    held: list[int] = []

    def hold(signum: int, frame: object) -> None:
        held.append(signum)

    previous = {
        signum: signal.signal(signum, hold)
        for signum in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
        if held:
            raise (
                KeyboardInterrupt
                if held[0] == signal.SIGINT
                else QaTerminated(128 + held[0])
            )


def container_brief(dispatch: Mapping[str, object]) -> bool:
    """Whether a QA brief runs its commands in containers: it pins ``qa_execution``."""
    return "qa_execution" in dispatch


def next_attempt(status: Mapping[str, object]) -> int:
    """The attempt a new QA run of a dispatch takes: one after the recorded one."""
    attempt = status.get("attempt")
    return (attempt if isinstance(attempt, int) else 0) + 1


# A bare executable name a gate command starts with; a path (``.venv/bin/pytest``) is left out:
# preparation creates it.
_EXECUTABLE = re.compile(r"[A-Za-z0-9._+-]+")
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def gate_executables(commands: Sequence[str | list[str]]) -> list[tuple[str, str]]:
    """Each bare executable the gate commands start with, once, beside the first command that
    needs it. Leading ``NAME=VALUE`` assignments and ``env`` are skipped; an argv list is taken as
    it is, and a command string that does not split is left out."""
    found: dict[str, str] = {}
    for command in commands:
        text = approved_command_text(command)
        try:
            words = list(command) if isinstance(command, list) else shlex.split(text)
        except ValueError:
            continue
        words = [str(word) for word in words]
        while words and (words[0] == "env" or _ASSIGNMENT.match(words[0])):
            words.pop(0)
        if words and _EXECUTABLE.fullmatch(words[0]):
            found.setdefault(words[0], text)
    return list(found.items())


def executable_check(name: str) -> str:
    """The preparation command that fails (exit 1, not 127: no runtime domain) when ``name`` is no
    executable on the QA environment's ``PATH``."""
    return (
        f'command -v {name} >/dev/null 2>&1 || {{ echo "QA environment has no executable '
        f'{name} on PATH; a gate command needs it" >&2; exit 1; }}'
    )


def executable_checks(commands: Sequence[str | list[str]]) -> list[str]:
    """The ``executable_check`` of each bare executable the gate commands start with."""
    return [executable_check(name) for name, _ in gate_executables(commands)]


def egress_reachability_probe() -> str:
    """Return a portable shell probe checking container egress or proxy reachability."""
    return (
        'proxy="${HTTPS_PROXY:-${HTTP_PROXY:-${https_proxy:-${http_proxy:-}}}}"; '
        'target="https://pypi.org/simple/"; '
        'if [ ! -f uv.lock ] && [ -f Cargo.lock ]; then target="https://index.crates.io/"; '
        'elif [ ! -f uv.lock ] && [ -f package-lock.json ]; then target="https://registry.npmjs.org/"; fi; '
        'if [ -n "$proxy" ]; then echo "checking egress via configured proxy" >&2; fi; '
        'if command -v curl >/dev/null 2>&1; then '
        'curl -fsS --connect-timeout 5 --max-time 10 -o /dev/null "$target"; '
        'else '
        'python3 -c "import sys, urllib.request; '
        "req=urllib.request.Request(sys.argv[1], method='HEAD'); "
        'urllib.request.urlopen(req, timeout=10).close()" "$target"; '
        'fi'
    )


def offline_lockfile_checks() -> str:
    """Return a portable shell check verifying tracked lockfiles offline."""
    return (
        "checked=0; "
        "if [ -f uv.lock ]; then checked=1; uv lock --offline --check || exit $?; fi; "
        "if [ -f Cargo.lock ]; then checked=1; cargo metadata --locked --offline --format-version 1 >/dev/null || exit $?; fi; "
        "if [ -f package-lock.json ] && command -v npm >/dev/null 2>&1; then "
        "checked=1; npm ls --package-lock-only >/dev/null 2>&1 || exit $?; fi; "
        'test "$checked" -eq 1 || { echo "no supported lockfile found for offline check" >&2; exit 1; }'
    )


def with_executable_checks(
    policy: JsonObject, commands: Sequence[str | list[str]]
) -> JsonObject:
    """The infrastructure-retry snapshot of a container QA brief with a check of every bare gate
    executable after the project's own preparation (which may install it) and again as an
    environment probe: an image without it stops QA before any gate command, with that executable
    named. When ``qa_preparation`` is set and both ``qa_environment_probes`` and
    ``qa_project_file_checks`` are empty, portable egress-reachability and offline lockfile checks
    are pinned as defaults. The runtime runs only commands the brief names, so the checks are
    pinned here. Without a declared preparation the snapshot stays as it is."""
    preparation = cast(list[str], policy["qa_preparation"])
    if not preparation:
        return policy
    checks = executable_checks(commands)
    probes = cast(list[str], policy["qa_environment_probes"])
    file_checks = cast(list[str], policy["qa_project_file_checks"])
    if not probes and not file_checks:
        probes = [egress_reachability_probe()]
        file_checks = [offline_lockfile_checks()]
    return {
        **policy,
        "qa_preparation": [*preparation, *checks],
        "qa_environment_probes": [*probes, *checks],
        "qa_project_file_checks": list(file_checks),
    }


class RuntimeQaPolicy:
    """The execution policy of a container QA: the clean-room checkout on the host and the
    command groups in the runtime. ``domain`` is the failure domain of the run once it ended,
    ``None`` when every exit code is a command's own result."""

    def __init__(
        self, repo: Path, dispatch: JsonObject, attempt: int, fencing_token: object
    ) -> None:
        self.repo = repo
        self.dispatch = dispatch
        self.attempt = attempt
        self.fencing_token = str(fencing_token)
        self.settings = cast(JsonObject, dispatch["qa_execution"])
        self.clean_room = CleanRoomPolicy(repo, str(dispatch["candidate_commit"]))
        self.domain: FailureDomain | None = None
        self.interrupted: BaseException | None = None

    @property
    def is_cold(self) -> bool:
        return False

    def checkout(self) -> AbstractContextManager[Path]:
        return self.clean_room.checkout()

    def default_evidence_context(self) -> EvidenceContext | None:
        return None

    def executor(self) -> GroupExecutor:
        return self

    def run_groups(
        self, groups: Sequence[CommandGroup], checkout: Path, run: GroupContext
    ) -> list[GroupRun]:
        tmpdir = checkout.parent / "tmp"
        tmpdir.mkdir(exist_ok=True)
        ids = [stage_ids(group.group, len(group.commands)) for group in groups]
        payload: JsonObject = {
            "dispatch_id": self.dispatch["dispatch_id"],
            "attempt": self.attempt,
            "run_root": str(checkout.parent),
            "workdir": str(checkout),
            "tmpdir": str(tmpdir),
            "groups": [
                {
                    "group": group.group,
                    "run_when": group.run_when,
                    "stop_on_failure": group.stop_on_failure,
                    "commands": [
                        {"stage_id": stage, "command": command}
                        for stage, command in zip(stages, group.commands, strict=True)
                    ],
                }
                for group, stages in zip(groups, ids, strict=True)
            ],
        }
        # The execution id of a QA run is its operation id; a refusal or a sidecar the engine
        # refused raises the runtime's typed error, and the lane records it as an attempt.
        execution_id = execution_operation_id(self.dispatch, self.attempt)
        execution = self._execute(execution_id, payload)
        exit_ = execution.get("exit")
        found = {
            str(item["stage_id"]): item
            for item in _records(
                exit_.get("commands") if isinstance(exit_, dict) else None
            )
        }
        commands_dir = self.repo / STATE_REL / "executions" / execution_id
        runs = [
            self._group_run(
                group, stages, found, commands_dir / "commands", checkout, run
            )
            for group, stages in zip(groups, ids, strict=True)
        ]
        if execution.get("state") != "exited":
            self.domain = FailureDomain.INFRASTRUCTURE
        return runs

    def _execute(self, execution_id: str, payload: JsonObject) -> JsonObject:
        """``qa.run`` and the wait for its end. SIGINT, SIGTERM and the coordinator's backstop
        past the run's deadline stop the run with ``qa.stop``; a signal that comes during
        ``qa.run`` is held until its receipt. The wait for the end keeps the evidence of the
        commands that ran. ``interrupted`` keeps a signal to raise again."""
        from .runtime_client import RuntimeClient

        main = threading.current_thread() is threading.main_thread()
        previous = signal.signal(signal.SIGTERM, _terminate) if main else None
        try:
            try:
                with _signals_held(main):
                    receipt = (
                        RuntimeClient(self.repo)
                        .call(
                            "qa.run",
                            operation_id=execution_id,
                            payload=payload,
                            fencing_token=self.fencing_token,
                        )
                        .result
                    )
                deadline = datetime.fromisoformat(str(receipt["execution_deadline"]))
                left = (deadline - datetime.now(UTC)).total_seconds()
                ended = self._wait(
                    execution_id, left + self._grace() + BACKSTOP_SECONDS
                )
                if ended is not None:
                    return ended
                self.domain = FailureDomain.TIMEOUT
            except (KeyboardInterrupt, QaTerminated) as exc:
                self.interrupted = exc
                self.domain = FailureDomain.CANCELLED
            self._stop()
            return self._wait(execution_id, self._grace() + 2 * END_WAIT_SECONDS) or {
                "state": "unknown"
            }
        finally:
            if main:
                signal.signal(signal.SIGTERM, previous)

    def _grace(self) -> int:
        return int(cast(int, self.settings["stop_grace_seconds"]))

    def _stop(self) -> None:
        """``qa.stop`` of this attempt; a run the runtime never started re-raises the signal."""
        from .runtime_client import RuntimeClient, RuntimeClientError

        try:
            RuntimeClient(self.repo).call(
                "qa.stop",
                operation_id=f"qa.stop-{uuid.uuid4().hex}",
                payload={
                    "dispatch_id": self.dispatch["dispatch_id"],
                    "attempt": self.attempt,
                },
            )
        except RuntimeClientError as exc:
            if exc.code == "not_found" and self.interrupted is not None:
                raise self.interrupted from exc
            raise

    def stop(self) -> None:
        """Stop the live run of this attempt, if there is one, and wait for its end: the run of
        a lane owner whose lease was cleared or reaped."""
        from .runtime_client import RuntimeClientError

        try:
            self._stop()
        except RuntimeClientError as exc:
            if exc.code == "not_found":
                return
            raise
        self._wait(
            execution_operation_id(self.dispatch, self.attempt),
            self._grace() + 2 * END_WAIT_SECONDS,
        )

    def _wait(self, execution_id: str, seconds: float) -> JsonObject | None:
        """Poll the run until the runtime records its end; ``None`` when ``seconds`` pass."""
        interval = int(cast(int, self.settings["poll_interval_seconds"]))
        deadline = time.monotonic() + seconds
        while True:
            execution = observed_execution(self.repo, str(self.dispatch["dispatch_id"]))
            if execution is None or execution.get("execution_id") != execution_id:
                raise GateRunnerError(
                    f"the runtime no longer observes the QA run {execution_id}",
                    remedy="inspect 'runtime status', then run qa run again: a new attempt",
                )
            if execution.get("state") in TERMINAL_STATES:
                return execution
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            time.sleep(min(interval, left))

    def _group_run(
        self,
        group: CommandGroup,
        stages: list[str],
        found: Mapping[str, JsonObject],
        commands_dir: Path,
        checkout: Path,
        run: GroupContext,
    ) -> GroupRun:
        ran: list[StageCommand] = []
        unreached: list[str] = []
        checks: list[dict[str, str]] = []
        for stage, command in zip(stages, group.commands, strict=True):
            text = approved_command_text(command)
            record = found.get(stage, {})
            domain = _domain(record.get("domain"))
            if domain is not None and self.domain is None:
                self.domain = domain
            code = record.get("exit_code")
            if record.get("result") != "ran" or not isinstance(code, int):
                unreached.append(text)
                continue
            stdout, stderr = (
                _stream(record.get(kind), commands_dir) for kind in ("stdout", "stderr")
            )
            combined = sanitise(stdout + ("\n" if stdout and stderr else "") + stderr)
            run.outputs.append(format_command_log(sanitise(text), code, combined))
            raw_duration = record.get("duration_ms")
            duration_ms = (
                raw_duration
                if isinstance(raw_duration, int)
                and not isinstance(raw_duration, bool)
                and raw_duration >= 0
                else 0
            )
            checks.append(
                {
                    "command": text,
                    "result": "pass" if code == 0 else "fail",
                    "evidence": f"exit {code}"
                    + (f"; {domain} ending" if domain else "")
                    + f"; {concise_evidence(combined, failed=code != 0)}",
                }
            )
            junit = record.get("junit")
            ran.append(
                StageCommand(
                    command=text,
                    executed=text,
                    exit_code=code,
                    output=combined,
                    stdout=sanitise(stdout),
                    stderr=sanitise(stderr),
                    duration_ms=duration_ms,
                    failed_nodeids=junit_failures(junit, checkout)
                    if code != 0 and isinstance(junit, str)
                    else (),
                    not_run=domain is not None,
                    domain=None if domain is None else str(domain),
                )
            )
        skipped = not ran and all(
            found.get(stage, {}).get("result") != "ran" for stage in stages
        )
        return GroupRun(group, ran, unreached, checks, skipped)


def _domain(value: object) -> FailureDomain | None:
    try:
        return FailureDomain(value) if isinstance(value, str) else None
    except ValueError:
        return FailureDomain.UNKNOWN


def _stream(reference: object, commands_dir: Path) -> str:
    """The text of one stream file of the runtime, proven by its sha256 and its location."""
    if not isinstance(reference, dict):
        return ""
    path = Path(str(reference.get("path")))
    try:
        inside = path.resolve().is_relative_to(commands_dir.resolve())
        data = path.read_bytes() if inside else b""
    except OSError as exc:
        raise GateRunnerError(
            f"could not read the QA stream file {path}: {sanitise(str(exc))}",
            remedy="restore the runtime's state directory, then run qa run again: a new attempt",
        ) from exc
    if not inside or hashlib.sha256(data).hexdigest() != reference.get("sha256"):
        raise GateRunnerError(
            f"the QA stream file {path} is not the evidence the runtime recorded",
            remedy="the runtime's stream file changed or lies elsewhere; run qa run again",
        )
    return data.decode("utf-8", errors="replace")


def _records(value: object) -> Iterator[JsonObject]:
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict) and isinstance(item.get("stage_id"), str):
            yield item
