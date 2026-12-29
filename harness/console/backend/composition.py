# Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
# SPDX-License-Identifier: BUSL-1.1
# Licensed under the Business Source License 1.1 (BSL-1.1).
# Commercial use, sale, or use in commercial application development is strictly
# prohibited without prior written permission from the copyright holder.
# Removing or altering this header is prohibited and voids all license rights.

"""The composition root of the console server: the one place that wires the infrastructure
adapters into the use cases."""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass
from pathlib import Path

from ..kernel.catalog import (
    BOARD_COMMANDS,
    CONFIGURATION_COMMANDS,
    DIAGNOSTICS_COMMANDS,
    HARNESS_COMMANDS,
    HARNESS_MENU_HIDDEN,
    MEMORY_COMMANDS,
    REPO_MAP_COMMANDS,
    REVIEW_BENCHMARK_COMMANDS,
    SETUP_COMMANDS,
    UPDATE_SEED_SELECTED,
)
from ..kernel.coordinator_catalog import COORDINATOR_COMMANDS
from ..kernel.fmea_snapshot import collect_fmea
from ..kernel.pr_timings import enrich_pr_timings
from ..kernel.skill_profiles_snapshot import collect_skill_profiles
from harness.orchestration.core.constants import LIVE_DISPATCH_STATES
from ...json_types import JsonObject
from .api.request_router import RequestRouter
from .application.advisor import AdvisorService
from .application.batch_logs import BatchLogsQuery
from .application.decisions import DecisionService
from .application.events import POLL_INTERVAL_SECONDS, OrchestrationEvents
from .application.executors import BlockingPool
from .application.jobs import JobService
from .application.live_steps import POLL_SECONDS as STEPS_POLL_SECONDS
from .application.live_steps import LiveSteps
from .application.logs import LogStreamService
from .application.ports import (
    BatchCommitsReader,
    BugfixReader,
    Clock,
    ConfigurationCollector,
    ConfigurationVersionCollector,
    CommandSpec,
    ContextMapReader,
    FeaturesCollector,
    FmeaCollector,
    HarnessCollector,
    HealthCollector,
    HomeCollector,
    JobExecutor,
    LedgerCollector,
    LockReader,
    LoggingConfigurator,
    MaintenanceCollector,
    OpenProjectCollector,
    OrchestrationReader,
    PrTimingsReader,
    RecoveryReader,
    RepoMapCollector,
    ReviewBenchmarkReader,
    RouteReader,
    SkillProfilesCollector,
    UpdateDiffReader,
    UpdateHarnessCollector,
    WorkerLedgerUnavailable,
)
from .application.screens import ScreenService
from .application.task_board import TaskBoardService
from .application.home_activity import HomeActivityQuery
from .application.snapshots import SnapshotService
from .application.worker_steps import POLL_SECONDS, WorkerStepsQuery
from .domain.approvals import DecisionsSnapshot
from .domain.snapshots import HOME_TTL_SECONDS
from .infrastructure import command_journal
from .infrastructure.advisor import CliAdvisor
from .infrastructure.batch_logs import build_batch_log_archive
from .infrastructure.batch_git import (
    LedgerUnavailable,
    RangeCache,
    read_batch_commits,
    read_context_map,
    read_dispatch_commits,
    run_git,
)
from .infrastructure.clock import monotonic, utc_now_iso
from .infrastructure.discovery import Discovery
from .infrastructure.event_journal import opener
from .infrastructure.home_facts import collect_home
from .infrastructure.ids import new_id
from .infrastructure.ledger import collect_decisions
from .infrastructure.logging_setup import configure_logging
from .infrastructure.native_permission import NATIVE_PERMISSION_COMMANDS
from .infrastructure.orchestration_reader import ProjectReader
from .infrastructure.processes import run_command
from .infrastructure.review_benchmark import ReviewBenchmarkFacts
from .infrastructure.runtime_telemetry import FileAndSqliteRuntimeTelemetrySource
from .infrastructure.screen_facts import (
    CoordinatorFacts,
    HealthFacts,
    collect_ledger,
    collect_ledger_online,
    configuration_facts,
    configuration_version_facts,
    features_facts,
    harness_facts,
    maintenance_facts,
    open_project_facts,
    read_lock,
    repo_map_facts,
    update_diff as read_update_diff,
    update_harness_facts,
)
from .infrastructure.task_board_tracker import TrackerBoardReader
from .infrastructure.worker_steps import (
    read_execution_summary,
    read_worker_checkpoints,
    read_worker_facts,
    read_worker_log,
)


def snapshot_service(
    repo: Path,
    *,
    ttl: float = HOME_TTL_SECONDS,
    clock: Clock | None = None,
    collect: HomeCollector | None = None,
    collect_online: HomeCollector | None = None,
    slow_executor: BlockingPool | None = None,
) -> SnapshotService:
    """The Home snapshot service; a port left out gets its infrastructure adapter."""
    return SnapshotService(
        repo,
        ttl=ttl,
        clock=monotonic if clock is None else clock,
        collect=collect_home if collect is None else collect,
        collect_online=(
            functools.partial(collect_home, online=True)
            if collect_online is None
            else collect_online
        ),
        slow_executor=slow_executor,
    )


def screen_service(
    repo: Path,
    *,
    ttl: float = HOME_TTL_SECONDS,
    clock: Clock | None = None,
    ledger: LedgerCollector | None = None,
    ledger_online: LedgerCollector | None = None,
    lock: LockReader | None = None,
    recovery: RecoveryReader | None = None,
    route: RouteReader | None = None,
    health: HealthCollector | None = None,
    harness: HarnessCollector | None = None,
    maintenance: MaintenanceCollector | None = None,
    repo_map: RepoMapCollector | None = None,
    open_project: OpenProjectCollector | None = None,
    update_harness: UpdateHarnessCollector | None = None,
    update_diff: UpdateDiffReader | None = None,
    configuration: ConfigurationCollector | None = None,
    configuration_version: ConfigurationVersionCollector | None = None,
    features: FeaturesCollector | None = None,
    board: TaskBoardService | None = None,
    fmea: FmeaCollector | None = None,
    skill_profiles: SkillProfilesCollector | None = None,
    batch_commits: BatchCommitsReader | None = None,
    context_map: ContextMapReader | None = None,
    bugfix: BugfixReader | None = None,
    pr_timings: PrTimingsReader | None = None,
    review_benchmark: ReviewBenchmarkReader | None = None,
    slow_executor: BlockingPool | None = None,
) -> ScreenService:
    """The screen snapshot service; a port left out gets its infrastructure adapter."""
    facts = CoordinatorFacts()
    clock = monotonic if clock is None else clock
    ledger = collect_ledger if ledger is None else ledger
    if bugfix is None:
        # One reader per service, so its record cache serves every poll.
        bugfix_reader = ProjectReader(repo)

        def bugfix(_repo: Path, /) -> JsonObject:
            return bugfix_reader.bugfix()

    return ScreenService(
        repo,
        ttl=ttl,
        clock=clock,
        ledger=ledger,
        ledger_online=collect_ledger_online if ledger_online is None else ledger_online,
        lock=read_lock if lock is None else lock,
        recovery=facts if recovery is None else recovery,
        route=facts if route is None else route,
        health=HealthFacts() if health is None else health,
        harness=harness_facts if harness is None else harness,
        maintenance=maintenance_facts if maintenance is None else maintenance,
        repo_map=repo_map_facts if repo_map is None else repo_map,
        open_project=open_project_facts if open_project is None else open_project,
        update_harness=(
            update_harness_facts if update_harness is None else update_harness
        ),
        update_diff=read_update_diff if update_diff is None else update_diff,
        configuration=configuration_facts if configuration is None else configuration,
        configuration_version=(
            configuration_version_facts
            if configuration_version is None
            else configuration_version
        ),
        features=features_facts if features is None else features,
        fmea=collect_fmea if fmea is None else fmea,
        skill_profiles=(
            collect_skill_profiles if skill_profiles is None else skill_profiles
        ),
        batch_commits=read_batch_commits if batch_commits is None else batch_commits,
        context_map=read_context_map if context_map is None else context_map,
        bugfix=bugfix,
        pr_timings=enrich_pr_timings if pr_timings is None else pr_timings,
        review_benchmark=(
            ReviewBenchmarkFacts() if review_benchmark is None else review_benchmark
        ),
        slow_executor=slow_executor,
        board=(
            TaskBoardService(
                repo,
                clock=clock,
                reader=TrackerBoardReader(),
                ledger=ledger,
                executor=slow_executor,
            )
            if board is None
            else board
        ),
    )


RECOVERY_COMMANDS = frozenset(
    {
        "recovery-reload",
        "recovery-fix",
        "recovery-fix-apply",
        "recovery-resume",
        "recovery-abort",
    }
)

UPDATE_COMMANDS = ("update", "update-force-managed")


def job_service(repo: Path, *, executor: JobExecutor | None = None) -> JobService:
    """The job service over the harness, the selected seed update, Diagnostics, Repo Map,
    installation, configuration, memory, coordinator, native permission, task-board and Review benchmark commands; without
    `executor` the commands run as subprocesses."""
    entries: tuple[CommandSpec, ...] = (
        *HARNESS_COMMANDS,
        UPDATE_SEED_SELECTED,
        *DIAGNOSTICS_COMMANDS,
        *REPO_MAP_COMMANDS,
        *SETUP_COMMANDS,
        *CONFIGURATION_COMMANDS,
        *MEMORY_COMMANDS,
        *COORDINATOR_COMMANDS,
        *NATIVE_PERMISSION_COMMANDS,
        # The task board starts its status change itself; no section lists it.
        *BOARD_COMMANDS,
        # So does the adjudication of the Review benchmark.
        *REVIEW_BENCHMARK_COMMANDS,
    )
    listed: dict[str, tuple[CommandSpec, ...]] = {
        "harness": tuple(
            entry for entry in HARNESS_COMMANDS if entry.key not in HARNESS_MENU_HIDDEN
        ),
        "diagnostics": DIAGNOSTICS_COMMANDS,
        "repo-map": REPO_MAP_COMMANDS,
        "setup": SETUP_COMMANDS,
        "configuration": CONFIGURATION_COMMANDS,
        "memory": MEMORY_COMMANDS,
        "decisions": tuple(
            entry
            for entry in COORDINATOR_COMMANDS
            if entry.key
            in {
                "batch-approve",
                "batch-decide",
                "batch-attention-resolve",
                "dispatch-propose",
                "dispatch-create",
            }
        )
        + NATIVE_PERMISSION_COMMANDS,
        # The Recovery page runs these behind a confirmation; `recovery-status` is its screen read.
        "recovery": tuple(
            entry for entry in COORDINATOR_COMMANDS if entry.key in RECOVERY_COMMANDS
        ),
        # «Ход работы» marks a closed batch for deletion from its batch header, behind the
        # server's confirmation.
        "agent-activity": tuple(
            entry for entry in COORDINATOR_COMMANDS if entry.key == "batch-mark-delete"
        ),
        # The Update Harness page runs these behind a confirmation.
        "update": (
            *(entry for entry in HARNESS_COMMANDS if entry.key in UPDATE_COMMANDS),
            UPDATE_SEED_SELECTED,
        ),
    }
    return JobService(
        repo,
        catalog={entry.key: entry for entry in entries},
        sections={
            entry.key: section for section, group in listed.items() for entry in group
        },
        executor=run_command if executor is None else executor,
        journal=command_journal.append,
        new_id=new_id,
        now=utc_now_iso,
    )


def decision_service(
    repo: Path, *, collect: Callable[[Path], DecisionsSnapshot] | None = None
) -> DecisionService:
    """The pending decisions service; without `collect` it reads the project's ledger."""
    return DecisionService(
        repo, collect=collect_decisions if collect is None else collect
    )


def orchestration_events(
    repo: Path,
    *,
    reader: OrchestrationReader | None = None,
    interval: float = POLL_INTERVAL_SECONDS,
    journal_path: Path | None = None,
) -> OrchestrationEvents:
    """The orchestration events of the project; without `reader` it reads the project's ledger
    or runtime store, and without `journal_path` the journal lies beside the discovery record."""
    root = repo.resolve()
    return OrchestrationEvents(
        root,
        reader=ProjectReader(root) if reader is None else reader,
        open_journal=opener(root, journal_path),
        now=utc_now_iso,
        interval=interval,
    )


def worker_steps_query(
    repo: Path, *, poll_seconds: float = POLL_SECONDS
) -> WorkerStepsQuery:
    """Worker steps read from the project's ledger records and worker logs, without the lock."""
    return WorkerStepsQuery(
        repo,
        facts=read_worker_facts,
        log=read_worker_log,
        checkpoints=read_worker_checkpoints,
        execution=read_execution_summary,
        poll_seconds=poll_seconds,
    )


# The `base..head` commit lists the roster counts keep in memory: one per batch head, so a
# ledger of a few hundred batches is listed once per server.
COMMIT_RANGES = 512


def roster_commits(
    repo: Path,
) -> Callable[[str], Coroutine[object, object, Mapping[str, int] | None]]:
    """The commits each dispatch of a batch authored, read off the event loop with one shared
    cache of commit ranges; a store read without an answer is an unavailable ledger."""
    cache = RangeCache(COMMIT_RANGES)

    async def count(batch_id: str) -> Mapping[str, int] | None:
        try:
            return await asyncio.to_thread(
                read_dispatch_commits, repo, batch_id, run_git, cache
            )
        except LedgerUnavailable as exc:
            raise WorkerLedgerUnavailable(str(exc)) from None

    return count


def live_steps(
    events: OrchestrationEvents,
    workers: WorkerStepsQuery,
    *,
    poll_seconds: float = STEPS_POLL_SECONDS,
) -> LiveSteps:
    """The live step feed over the server's event journal and worker logs; it follows the
    dispatches in the coordinator's live states."""
    return LiveSteps(
        events,
        workers,
        now=utc_now_iso,
        live_states={state.value for state in LIVE_DISPATCH_STATES},
        poll_seconds=poll_seconds,
        timing=workers.timing,
        observation=workers.observation,
        execution=workers.execution,
        settled=workers.settled,
        commits=roster_commits(workers.repo),
    )


@dataclass(frozen=True)
class Composition:
    """Everything one console server is built from. `discovery` makes the project's discovery
    owner when the server starts."""

    snapshots: SnapshotService
    jobs: JobService
    decisions: DecisionService
    events: OrchestrationEvents
    screens: ScreenService
    workers: WorkerStepsQuery
    steps: LiveSteps
    router: RequestRouter
    discovery: Callable[[Path], Discovery]
    slow_pool: BlockingPool | None = None
    configure_logging: LoggingConfigurator = configure_logging
    logs: LogStreamService | None = None


def compose(
    repo: Path,
    *,
    snapshots: SnapshotService | None = None,
    jobs: JobService | None = None,
    decisions: DecisionService | None = None,
    events: OrchestrationEvents | None = None,
    screens: ScreenService | None = None,
    workers: WorkerStepsQuery | None = None,
    steps: LiveSteps | None = None,
    logs: LogStreamService | None = None,
) -> Composition:
    """The services of one console server, with the given ones kept, and its request router."""
    slow_pool = BlockingPool()
    snapshots = snapshots or snapshot_service(repo, slow_executor=slow_pool)
    jobs = jobs or job_service(repo)
    decisions = decisions or decision_service(repo)
    events = events or orchestration_events(repo)
    screens = screens or screen_service(repo, slow_executor=slow_pool)
    workers = workers or worker_steps_query(repo)
    steps = steps or live_steps(events, workers)
    logs = logs or LogStreamService(
        runtime_source=FileAndSqliteRuntimeTelemetrySource(repo)
    )
    # A finished configuration write makes the cached configuration digests stale. Tests may
    # hand in stand-ins for the services.
    if isinstance(jobs, JobService) and isinstance(screens, ScreenService):
        jobs.on_finished(screens.job_finished)
    if isinstance(events, OrchestrationEvents):
        if isinstance(screens, ScreenService):
            events.on_events(screens.orchestration_changed)
        if isinstance(snapshots, SnapshotService):
            events.on_events(snapshots.invalidate)
    return Composition(
        snapshots,
        jobs,
        decisions,
        events,
        screens,
        workers,
        steps,
        RequestRouter(
            snapshots,
            jobs,
            decisions,
            events,
            screens,
            workers,
            steps,
            HomeActivityQuery(events, now=utc_now_iso),
            advisor=AdvisorService(CliAdvisor(repo), executor=slow_pool),
            batch_logs=BatchLogsQuery(repo, build_batch_log_archive),
            logs=logs,
        ),
        Discovery,
        slow_pool,
        configure_logging,
        logs,
    )
