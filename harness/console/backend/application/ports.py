"""What the console use cases need from the outside world; `backend/composition.py` supplies the
infrastructure that implements each port."""

from __future__ import annotations

import threading
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from ....json_types import JsonObject
from ...kernel.batch_history import History
from ...kernel.container_route import Authored
from ...kernel.coordinator_api import ApiResult
from ...kernel.home_activity import HomeActivity
from ...kernel.home_snapshot import HomeSnapshot
from ...kernel.reports import LedgerView
from ...kernel.protocol import _clip
from ..domain.events import Event, Observation, View
from ..domain.jobs import CommandDescription
from ..domain.logs import LogEvent
from ..domain.task_board import REASON_BYTES, SpecList, SpecTickets, TrackerSpec
from ..domain.live_steps import ExecutionSummary
from ..domain.worker_steps import WorkerFacts


class Clock(Protocol):
    """Monotonic seconds."""

    def __call__(self) -> float: ...


class HomeCollector(Protocol):
    """Collect the Home snapshot of a project; blocks until the checks are done."""

    def __call__(self, repo: Path, /) -> HomeSnapshot: ...


class LedgerCollector(Protocol):
    """Read the orchestration ledger of a project for the Reports and Orchestration screens;
    blocks until it is read."""

    def __call__(self, repo: Path, /) -> LedgerView: ...


class LockReader(Protocol):
    """The read-only state of the project's ledger lock; raises when it cannot be read."""

    def __call__(self, repo: Path, /) -> dict[str, object]: ...


class RecoveryReader(Protocol):
    """The batch history and the recovery status of one batch, through read-only coordinator
    commands; blocks until the command ends."""

    def history(self, repo: Path) -> History: ...

    def status(self, repo: Path, batch: str, skip: Sequence[str]) -> ApiResult: ...


class BugfixReader(Protocol):
    """The console view of the project's bugfix batches, ``{"batches", "unavailable"}``; reads
    the ledger only and blocks until the read ends."""

    def __call__(self, repo: Path, /) -> JsonObject: ...


class RouteReader(Protocol):
    """The authored orchestration configuration and the read-only `dispatch preflight` of the
    container route; blocks until it is read."""

    def authored(self, repo: Path) -> Authored: ...

    def preflight(
        self, repo: Path, batch: str, role: str, runtime: str
    ) -> ApiResult: ...


class HealthCollector(Protocol):
    """The `harness health --json` report of a project, offline or `online`, for the Diagnostics
    screen; blocks until every check ran and never applies a fix."""

    def __call__(self, repo: Path, online: bool, /) -> JsonObject: ...


class HarnessCollector(Protocol):
    """What the harness installed in a project (`state`), the package version and the drift
    state of the managed files, for the Harness screen; blocks until read and never writes."""

    def __call__(self, repo: Path, /) -> dict[str, object]: ...


class MaintenanceCollector(Protocol):
    """The cleanup plans with their sizes and the worktree facts (`maintenance`, or null with the
    `error` text) for the Harness screen; blocks until read and never deletes."""

    def __call__(self, repo: Path, /) -> dict[str, object]: ...


class RepoMapCollector(Protocol):
    """The Repo Map screen's facts (`RepoMapFacts.to_payload`): HEAD, the map cached for it, the
    tier, the parser bundle, the project languages and the memory status; blocks until read and
    never builds a map or runs the Repo Map CLI."""

    def __call__(self, repo: Path, /) -> dict[str, object]: ...


class OpenProjectCollector(Protocol):
    """The «Открыть проект» facts (`OpenProjectFacts.to_payload`) of the served project: its
    installation state and the candidate projects; blocks until read and never installs."""

    def __call__(self, repo: Path, /) -> dict[str, object]: ...


class UpdateHarnessCollector(Protocol):
    """The «Обновить Harness» facts (`UpdateHarnessFacts.to_payload`): the installed harness, the
    package version and the drift report; blocks until read and never updates."""

    def __call__(self, repo: Path, /) -> dict[str, object]: ...


class UpdateDiffReader(Protocol):
    """The unified diff of one project file against what `harness update` writes there; the
    caller has already checked that the drift report lists the file."""

    def __call__(self, repo: Path, relative: str, /) -> str: ...


class ConfigurationCollector(Protocol):
    """The «Настройка» facts (`ConfigurationFacts.to_payload`): the masked configuration files
    with their digests, a pending transaction and the runtime adapter preview; blocks until read,
    never writes, never creates the version store and never recovers a transaction."""

    def __call__(self, repo: Path, /) -> dict[str, object]: ...


class ConfigurationVersionCollector(Protocol):
    """One saved configuration version of «Настройка» (`read_version`): its masked files, or
    `files` empty with the reason in `error`; blocks until read and never writes."""

    def __call__(self, repo: Path, identifier: str, /) -> dict[str, object]: ...


class FeaturesCollector(Protocol):
    """The Diagnostics features (`kernel.features.collect_features`): the feature registry, the
    configuration digests it was read from and a pending configuration transaction; blocks until
    read and never writes."""

    def __call__(self, repo: Path, /) -> dict[str, object]: ...


class FmeaCollector(Protocol):
    """The FMEA screen (`kernel.fmea_snapshot.collect_fmea`): the failure modes of the shipped
    catalog, the integrity of its artifacts and the hook reason codes; never writes."""

    def __call__(self, repo: Path, /) -> dict[str, object]: ...


class SkillProfilesCollector(Protocol):
    """«Профили скиллов» (`kernel.skill_profiles_snapshot.collect_skill_profiles`): the profile
    file, its lock sync state, the installed skills and the start-context estimate; never writes."""

    def __call__(self, repo: Path, /) -> dict[str, object]: ...


class ReviewBenchmarkReader(Protocol):
    """The Review benchmark runs of a project (`infrastructure.review_benchmark`): the run list
    with every report checked against its raw facts, and the unique findings of one run, None for
    an unknown run. Reads the files of the runs only; never writes."""

    def runs(self, repo: Path) -> JsonObject: ...

    def findings(self, repo: Path, run_id: str) -> JsonObject | None: ...


class BatchCommitsReader(Protocol):
    """«Коммиты» of one batch (`infrastructure.batch_git.read_batch_commits`): its commits over
    the integration base, its uncommitted files and its publication state; None for an unknown
    batch. Runs bounded local Git reads only; never writes or fetches."""

    def __call__(self, repo: Path, batch_id: str, /) -> dict[str, object] | None: ...


class PrTimingsReader(Protocol):
    """PR creation dates for the batch branches of a loaded ledger
    (`kernel.pr_timings.enrich_pr_timings`): the same view with the dates the tracker confirms.
    Runs one bounded tracker query; never writes."""

    def __call__(self, repo: Path, view: LedgerView, /) -> LedgerView: ...


class ContextMapReader(Protocol):
    """The repo map of a batch's Context Package (`infrastructure.batch_git.read_context_map`):
    the package of `dispatch_id`, or the newest one of the batch for an empty id; None when the
    batch, the dispatch or its package is unknown. Reads ledger records only."""

    def __call__(
        self, repo: Path, batch_id: str, dispatch_id: str, /
    ) -> dict[str, object] | None: ...


class JobExecutor(Protocol):
    """Emit on the event loop, and finish all output callbacks before returning an exit code.

    A set ``cancel_event`` asks to stop the command and its descendants. The executor raises
    ``CommandCancelled`` only when it stopped a command that was still running; a command that
    already ended returns its own exit code."""

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        on_output: Callable[[str, str], None],
        cancel_event: threading.Event,
    ) -> Awaitable[int]: ...


class CommandSpec(CommandDescription, Protocol):
    """A command a job can run: what `JobService` reads of a catalog entry."""

    def available(self, repo: Path) -> bool: ...

    def accepts(self, values: Mapping[str, str]) -> bool: ...

    def cli_argv(
        self, repo: Path, values: Mapping[str, str] | None = None
    ) -> list[str]: ...


class CommandJournal(Protocol):
    """Append one finished job's record to the project's command journal; raises `OSError`,
    `ValueError` or `subprocess.SubprocessError` when it cannot."""

    def __call__(self, repo: Path, record: Mapping[str, object]) -> None: ...


class IdSource(Protocol):
    """A new unique job id."""

    def __call__(self) -> str: ...


class WallClock(Protocol):
    """The current UTC time as an ISO 8601 string."""

    def __call__(self) -> str: ...


class SourceUnavailable(Exception):
    """The orchestration source cannot be read as a whole: ``reason`` is ``missing``,
    ``unreadable`` or ``runtime_unavailable``."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason, self.message = reason, message


class OrchestrationReader(Protocol):
    """Runs in a thread and raises ``SourceUnavailable``."""

    def read(self) -> Observation: ...


class JournalUnavailable(Exception):
    """The event journal cannot be read or written."""


class ActivitySource(Protocol):
    """The Home contour activity of this moment; None when the events cannot be read."""

    def __call__(self) -> HomeActivity | None: ...


class EventJournal(Protocol):
    """The durable journal of orchestration events. ``load``, ``write`` and ``rewrite`` do file
    work, run in a thread and raise ``JournalUnavailable``; the rest runs on the event loop."""

    @property
    def journal_id(self) -> str: ...

    @property
    def head(self) -> int: ...

    @property
    def floor(self) -> int: ...

    @property
    def view(self) -> View | None: ...

    def load(self) -> None: ...

    def events_after(self, seq: int, limit: int) -> list[Event]: ...

    def record(self, events: list[Event], view: View) -> bytes | None: ...

    def write(self, line: bytes) -> None: ...

    def accept(self, events: list[Event], view: View) -> None: ...

    def needs_compaction(self) -> bool: ...

    def checkpoint(self) -> dict[str, object]: ...

    def rewrite(self, header: dict[str, object]) -> None: ...

    def compacted(self) -> None: ...

    def close(self) -> None: ...


class OpenJournal(Protocol):
    """The project's event journal, not loaded yet; runs in a thread."""

    def __call__(self) -> EventJournal: ...


TRACKER_FAILURES = frozenset(
    {
        "not_configured",
        "tool_missing",
        "timeout",
        "auth",
        "failed",
        "bad_output",
        "not_found",
    }
)


class TrackerUnavailable(Exception):
    """The tracker cannot be read now: ``reason`` is one of `TRACKER_FAILURES`, ``message``
    is clipped for the wire."""

    def __init__(self, reason: str, message: str) -> None:
        if reason not in TRACKER_FAILURES:
            raise ValueError(reason)
        clipped = _clip(message, REASON_BYTES)
        super().__init__(clipped)
        self.reason, self.message = reason, clipped


class SpecNotFound(LookupError):
    """The tracker has no open spec with the requested id."""


class TaskBoardReader(Protocol):
    """Read-only tracker facts of the task board; blocks until read and raises
    ``TrackerUnavailable`` or ``SpecNotFound``. Never changes the tracker or local state.
    ``specs`` returns a plain tuple when the source has no listing limit to report."""

    def tracker_type(self, repo: Path) -> str: ...

    def specs(self, repo: Path) -> SpecList | tuple[TrackerSpec, ...]: ...

    def board(self, repo: Path, spec_ref: str) -> SpecTickets: ...


class WorkerLedgerUnavailable(Exception):
    """The ledger cannot be read now: the runtime store did not answer. The dispatch may exist."""


class WorkerFactsReader(Protocol):
    """The dispatch record and its status record, read without the ledger lock; ``None`` when
    the ledger has no such dispatch. Blocks until read and never writes; raises
    ``WorkerLedgerUnavailable`` when the ledger cannot be read."""

    def __call__(self, repo: Path, dispatch_id: str, /) -> WorkerFacts | None: ...


class CheckpointsReader(Protocol):
    """The checkpoints the dispatch of ``facts`` recorded, oldest first, each with
    ``checkpoint_id``, ``commit_sha`` and ``created_at``; read without the ledger lock, a missing or
    malformed record is skipped. Blocks until read and never writes; raises
    ``WorkerLedgerUnavailable`` when the ledger cannot be read."""

    def __call__(
        self, repo: Path, facts: WorkerFacts, /
    ) -> Sequence[Mapping[str, object]]: ...


class ExecutionReader(Protocol):
    """What the runtime observes of the execution of the dispatch of ``facts``; ``None`` when it
    has none or the runtime does not answer. Asks the runtime only, never writes the ledger."""

    def __call__(
        self, repo: Path, facts: WorkerFacts, /
    ) -> ExecutionSummary | None: ...


class StepsLogReader(Protocol):
    """One page of the worker log of ``source`` (``structured``, ``plain`` or ``stages``) from a byte
    offset, whose steps take at most ``budget`` bytes as JSON. Opens the log for reading and stats it
    only; an unusable log is a page with ``state`` ``unavailable`` and a typed ``reason``."""

    def __call__(
        self,
        repo: Path,
        facts: WorkerFacts,
        source: str,
        offset: int,
        budget: int,
        /,
    ) -> Mapping[str, object]: ...


class AdviceNotFound(LookupError):
    """The configuration has no wizard parameter at the requested file and path."""


class AdvisorPort(Protocol):
    """AI advice through the user's own CLI login; both calls block and stop soon after `cancel`
    is set. `check` runs only the presence, version and login checks and returns the `CliStatus`
    fields; it never invokes a model. `ask` reads the saved configuration on the server, sends
    only the allowlisted facts of that one parameter and returns `{"outcome": "advice",
    "advice": {...}}` or `{"outcome": "fallback", "cause": "refused" | "invalid", "reason"}`;
    it raises `AdviceNotFound` for an unknown parameter and never writes."""

    def check(self, provider: str, cancel: threading.Event) -> Mapping[str, object]: ...

    def ask(
        self,
        provider: str,
        file: str,
        path: tuple[str, ...],
        cancel: threading.Event,
    ) -> Mapping[str, object]: ...


class LogStreamSink(Protocol):
    """Receives already-redacted ``LogEvent`` instances from the unified Python logger."""

    def publish(self, event: LogEvent) -> None: ...


class LoggingHandle(Protocol):
    """Owns the installed unified logging handler and restores loggers on close."""

    def close(self) -> None: ...


class LoggingConfigurator(Protocol):
    """Install the unified Serilog-style logging pipeline for one console server."""

    def __call__(
        self,
        repo: Path,
        *,
        sink: LogStreamSink | None = None,
        secret_supplier: Callable[[], Sequence[str]] | None = None,
        config: Mapping[str, object] | None = None,
    ) -> LoggingHandle: ...


@dataclass(frozen=True)
class RuntimeTelemetryBatch:
    """One incremental read from the ``harness-runtime`` telemetry source."""

    status: Literal["available", "unavailable"]
    reason: str | None
    events: tuple[LogEvent, ...]
    cursor: str | None


class RuntimeTelemetrySource(Protocol):
    """Read-only incremental source for ``harness-runtime`` telemetry (never ``audit``)."""

    def read_new(
        self, cursor: str | None = None, *, limit: int = 512
    ) -> RuntimeTelemetryBatch:
        """Return the newest ``limit`` events of each sink that were written after ``cursor``."""
        ...

    def close(self) -> None: ...
