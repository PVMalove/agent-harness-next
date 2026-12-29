"""The screen snapshots of Reports, Orchestration, Recovery, Container route, Diagnostics, Harness,
Repo Map, «Открыть проект», «Справка», «Обновить Harness» and «Настройка»: collect them off the
event loop, keep the ledger, the batch history, the health reports, the Harness, the Repo Map, the
«Открыть проект», the «Обновить Harness» and the «Настройка» facts in a short single-flight cache and hand out every snapshot as the
first page of its JSON text, kept for `snapshot.page`."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, TypeVar

from ...kernel.batch_history import History
from ...kernel.dispatch_brief import dispatch_brief
from ...kernel.dispatch_containers import container_payload
from ...kernel.help_text import help_sections
from ...kernel.pipeline_kpi import (
    evidence_payload,
    pipeline_analytics,
    pipeline_kpi,
    reports_kpi,
)
from ...kernel.pipeline_stats import pipeline_usage
from ...kernel.publish_view import GitFacts, LocalGit, publish_payload
from ...kernel.reports import LedgerView, ledger_payload, timeline_payload
from ...kernel.screen_views import recovery_view_payload, route_view_payload
from ...kernel.update_harness_snapshot import diff_paths
from ..domain.review_benchmark import compare_runs
from ..domain.snapshots import HOME_TTL_SECONDS, TextPages
from ....json_types import JsonObject
from .executors import BlockingPool, run_blocking
from .ports import (
    BatchCommitsReader,
    BugfixReader,
    Clock,
    ConfigurationCollector,
    ConfigurationVersionCollector,
    ContextMapReader,
    FeaturesCollector,
    FmeaCollector,
    HarnessCollector,
    HealthCollector,
    LedgerCollector,
    LockReader,
    MaintenanceCollector,
    OpenProjectCollector,
    PrTimingsReader,
    RecoveryReader,
    RepoMapCollector,
    ReviewBenchmarkReader,
    RouteReader,
    SkillProfilesCollector,
    UpdateDiffReader,
    UpdateHarnessCollector,
)
from .task_board import TaskBoardService

T = TypeVar("T")


class NotFound(LookupError):
    """The ledger has no report or batch with the requested id."""


@dataclass(frozen=True)
class Paged:
    """The first page of a snapshot's JSON text, the id its other pages are read under and, for
    a cached source, whether it came from the cache and how old it is."""

    snapshot_id: int
    text: str
    next: int
    done: bool
    cached: bool = False
    age_seconds: float = 0.0


@dataclass(frozen=True)
class _Ledger:
    view: LedgerView
    payload: dict[str, object]


class _Source(Generic[T]):
    """One cached value: fresh for the TTL, rebuilt one collect at a time off the loop. The value
    is released when its TTL expires and before every rebuild, so at most one is ever held. A
    failed collect raises and leaves the cache empty; a cancelled waiter never cancels a collect."""

    def __init__(
        self,
        ttl: float,
        clock: Clock,
        *,
        executor: BlockingPool | None = None,
    ) -> None:
        self._ttl = ttl
        self._clock = clock
        self._executor = executor
        self._value: T | None = None
        self._stamp = 0.0
        self._generation = 0
        # Bumped by drop(): a rebuild that started before it never stores its value.
        self._epoch = 0
        self._building: asyncio.Task[tuple[T, bool, float]] | None = None

    def _fresh(self) -> tuple[T, bool, float] | None:
        if self._value is None:
            return None
        age = self._clock() - self._stamp
        if age < self._ttl:
            return self._value, True, age
        self._value = None
        return None

    def _release(self, generation: int) -> None:
        if self._generation == generation:
            self._value = None

    def drop(self) -> None:
        """Forget the value now, whatever its age, and the one a running rebuild will produce."""
        self._epoch += 1
        self._value = None

    async def _rebuild(self, collect: Callable[[], T]) -> tuple[T, bool, float]:
        self._value = None
        epoch = self._epoch
        try:
            value = await run_blocking(self._executor, collect)
            if epoch != self._epoch:
                return value, False, 0.0
            self._value, self._stamp = value, self._clock()
            self._generation += 1
            asyncio.get_running_loop().call_later(
                self._ttl, self._release, self._generation
            )
            return value, False, 0.0
        finally:
            self._building = None

    async def get(
        self, collect: Callable[[], T], *, force: bool = False
    ) -> tuple[T, bool, float]:
        """The value with whether it was cached and its age."""
        while True:
            if not force and (fresh := self._fresh()) is not None:
                return fresh
            if self._building is None:
                break
            await asyncio.wait({self._building})
        task = self._building = asyncio.create_task(self._rebuild(collect))
        task.add_done_callback(lambda done: done.cancelled() or done.exception())
        await asyncio.wait({task})
        return task.result()


def snapshot_text(payload: object) -> str:
    """The canonical JSON text of a snapshot payload, as the pages carry it."""
    return json.dumps(
        payload, separators=(",", ":"), ensure_ascii=False, sort_keys=True
    )


def _ledger(view: LedgerView, git: GitFacts) -> _Ledger:
    """The view with its payload: the ledger without report bodies, the Reports KPIs, which the
    server reads from the whole bodies, the read-only publication view and the evidence matrix."""
    payload = {
        **ledger_payload(view),
        "reports_kpi": reports_kpi(view).to_payload(),
        "publish": publish_payload(view, git),
        "evidence": evidence_payload(view),
    }
    return _Ledger(view, payload)


def _with_pr_timings(payload: JsonObject, view: LedgerView) -> JsonObject:
    """The ledger payload with each batch's PR state, URL and creation date from `view`, so the
    PR stage of «Ход работы» shows the PR the tracker confirms."""
    found = {
        batch.batch_id: {
            "pr_state": batch.pr_state,
            "pr_url": batch.pr_url,
            "pr_created_at": batch.pr_created_at,
        }
        for batch in view.batches
    }
    batches = payload.get("batches")
    if not isinstance(batches, list):
        return payload
    return {
        **payload,
        "batches": [
            {**item, **found.get(str(item.get("batch_id")), {})}
            if isinstance(item, dict)
            else item
            for item in batches
        ],
    }


class ScreenService:
    """Serves the screen snapshots of one project."""

    def __init__(
        self,
        repo: Path,
        *,
        ttl: float = HOME_TTL_SECONDS,
        clock: Clock,
        ledger: LedgerCollector,
        ledger_online: LedgerCollector,
        lock: LockReader,
        recovery: RecoveryReader,
        route: RouteReader,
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
        publish_git: GitFacts | None = None,
        fmea: FmeaCollector | None = None,
        skill_profiles: SkillProfilesCollector | None = None,
        batch_commits: BatchCommitsReader | None = None,
        context_map: ContextMapReader | None = None,
        bugfix: BugfixReader | None = None,
        pr_timings: PrTimingsReader | None = None,
        review_benchmark: ReviewBenchmarkReader | None = None,
        slow_executor: BlockingPool | None = None,
    ) -> None:
        self._repo = repo
        self._slow_executor = slow_executor
        self._git: GitFacts = publish_git or LocalGit(repo)
        self._collect_ledger = ledger
        self._collect_online = ledger_online
        self._read_lock = lock
        self._recovery = recovery
        self._route = route
        self._collect_health = health
        self._collect_harness = harness
        self._collect_maintenance = maintenance
        self._collect_repo_map = repo_map
        self._collect_open_project = open_project
        self._collect_update_harness = update_harness
        self._read_update_diff = update_diff
        self._collect_configuration = configuration
        self._collect_version = configuration_version
        self._collect_features = features
        self._collect_fmea = fmea
        self._collect_skill_profiles = skill_profiles
        self._read_batch_commits = batch_commits
        self._read_context_map = context_map
        self._read_bugfix = bugfix
        self._read_pr_timings = pr_timings
        self._review_benchmark = review_benchmark
        self._board = board
        self._ledger: _Source[_Ledger] = _Source(ttl, clock)
        # The tracker is asked at most once a minute, whatever the screen TTL.
        self._pr_view: _Source[LedgerView] = _Source(max(ttl, 60.0), clock)
        self._history: _Source[History] = _Source(ttl, clock)
        self._bugfix: _Source[JsonObject] = _Source(ttl, clock)
        # The offline and the online report are separate checks; one never answers for the other.
        self._health: dict[bool, _Source[JsonObject]] = {
            False: _Source(ttl, clock),
            True: _Source(ttl, clock, executor=slow_executor),
        }
        self._harness: _Source[dict[str, object]] = _Source(ttl, clock)
        self._maintenance: _Source[dict[str, object]] = _Source(ttl, clock)
        self._repo_map: _Source[dict[str, object]] = _Source(ttl, clock)
        self._open_project: _Source[dict[str, object]] = _Source(ttl, clock)
        self._update_harness: _Source[dict[str, object]] = _Source(ttl, clock)
        self._configuration: _Source[dict[str, object]] = _Source(ttl, clock)
        self._features: _Source[dict[str, object]] = _Source(ttl, clock)
        self._fmea: _Source[dict[str, object]] = _Source(ttl, clock)
        self._skill_profiles: _Source[dict[str, object]] = _Source(ttl, clock)
        self._benchmark_runs: _Source[JsonObject] = _Source(ttl, clock)
        self._pages = TextPages()

    def orchestration_changed(self) -> None:
        """Drop orchestration-backed caches when the event poller records transitions."""
        self._ledger.drop()
        self._pr_view.drop()
        self._history.drop()
        self._bugfix.drop()
        self._fmea.drop()

    def _collect_bugfix(self) -> JsonObject:
        if self._read_bugfix is None:
            return {"batches": [], "unavailable": ""}
        return self._read_bugfix(self._repo)

    async def _paged(
        self, payload: object, cached: bool = False, age: float = 0.0
    ) -> Paged:
        text = await asyncio.to_thread(snapshot_text, payload)
        snapshot_id = self._pages.keep(text)
        page, next_offset, done = self._pages.page(snapshot_id, 0)
        return Paged(snapshot_id, page, next_offset, done, cached, round(age, 3))

    async def _cached_ledger(self, force: bool) -> tuple[_Ledger, bool, float]:
        return await self._ledger.get(
            lambda: _ledger(self._collect_ledger(self._repo), self._git), force=force
        )

    async def reports(self, *, force: bool = False, online: bool = False) -> Paged:
        """The ledger without report bodies; `online` adds the PR timings, always rebuilt and
        never cached."""
        if online:
            found = await run_blocking(
                self._slow_executor,
                lambda: _ledger(self._collect_online(self._repo), self._git),
            )
            return await self._paged(found.payload)
        ledger, cached, age = await self._cached_ledger(force)
        return await self._paged(ledger.payload, cached, age)

    async def report(self, dispatch_id: str) -> Paged:
        """The whole body of one completion report; `NotFound` when the ledger has none."""
        ledger, cached, _ = await self._cached_ledger(False)
        for entry in ledger.view.reports:
            if entry.dispatch_id == dispatch_id:
                return await self._paged(entry.report)
        if cached and any(
            stage.dispatch_id == dispatch_id for stage in ledger.view.stages
        ):
            ledger, _, _ = await self._cached_ledger(True)
            for entry in ledger.view.reports:
                if entry.dispatch_id == dispatch_id:
                    return await self._paged(entry.report)
        raise NotFound(dispatch_id)

    async def brief(self, dispatch_id: str) -> Paged:
        """The allowlisted brief of one dispatch record; `NotFound` when the ledger has none."""
        ledger, _, _ = await self._cached_ledger(False)
        brief = dispatch_brief(ledger.view, dispatch_id)
        if brief is None:
            raise NotFound(dispatch_id)
        return await self._paged(brief)

    async def timeline(self, batch_id: str) -> Paged:
        """The chronology of one batch; `NotFound` when the ledger has no such batch."""
        ledger, _, _ = await self._cached_ledger(False)
        timeline = await asyncio.to_thread(ledger.view.timeline, batch_id)
        if timeline is None:
            raise NotFound(batch_id)
        return await self._paged(timeline_payload(timeline))

    async def lock(self) -> dict[str, object]:
        """The ledger lock state, or the text of why it cannot be read."""
        try:
            state = await asyncio.to_thread(self._read_lock, self._repo)
        except Exception as exc:  # shown to the operator, never hidden
            return {"lock": None, "error": str(exc) or type(exc).__name__}
        return {"lock": state, "error": None}

    async def orchestration(self, *, force: bool = False) -> Paged:
        """The ledger of the Orchestration screen with the ledger lock state, the pipeline
        KPIs and the dispatch containers computed from that ledger, plus the batch history with
        the coordinator's role progress from the same cache as `recovery`."""
        ledger, cached, age = await self._cached_ledger(force)
        history, _, _ = await self._history.get(
            lambda: self._recovery.history(self._repo), force=force
        )
        bugfix, _, _ = await self._bugfix.get(self._collect_bugfix, force=force)
        lock = await self.lock()
        kpi_view = ledger.view
        read_pr_timings = self._read_pr_timings
        if read_pr_timings is not None:
            try:
                kpi_view, _, _ = await self._pr_view.get(
                    lambda: read_pr_timings(self._repo, ledger.view), force=force
                )
            except Exception:
                kpi_view = ledger.view

        def build_derived() -> dict[str, object]:
            return {
                "ledger": _with_pr_timings(ledger.payload, kpi_view),
                "lock": lock,
                "kpi": pipeline_kpi(kpi_view).to_payload(),
                "analytics": pipeline_analytics(kpi_view).to_payload(),
                "containers": container_payload(ledger.view),
                "history": history.to_payload(),
                "bugfix": bugfix,
            }

        payload = await asyncio.to_thread(build_derived)
        return await self._paged(payload, cached, age)

    async def recovery(
        self, batch: str = "", skip: Sequence[str] = (), *, force: bool = False
    ) -> Paged:
        """The batch history and, for a selected batch, its `recovery status`."""
        history, cached, age = await self._history.get(
            lambda: self._recovery.history(self._repo), force=force
        )
        status = (
            await asyncio.to_thread(self._recovery.status, self._repo, batch, skip)
            if batch
            else None
        )
        return await self._paged(
            {
                "history": history.to_payload(),
                "status": status.to_payload() if status is not None else None,
            },
            cached,
            age,
        )

    async def recovery_view(
        self, batch: str = "", skip: Sequence[str] = (), *, force: bool = False
    ) -> Paged:
        """The Recovery screen as the kernel view-models draw it: the history with its labels,
        the recovery gate, the view and the resume plan of the selected batch, from the same
        history cache and `recovery status` reader as `recovery`."""
        history, cached, age = await self._history.get(
            lambda: self._recovery.history(self._repo), force=force
        )

        def build_payload() -> dict[str, object]:
            status = self._recovery.status(self._repo, batch, skip) if batch else None
            return recovery_view_payload(history, status, batch, skip)

        payload = await asyncio.to_thread(build_payload)
        return await self._paged(payload, cached, age)

    async def container_route_view(
        self, batch: str = "", role: str = "developer", runtime: str = ""
    ) -> Paged:
        """The Container route as the kernel view-models draw it: the selection, the executor
        context, the six stage tabs and every stage view, from the same readers as
        `container_route`; never cached."""

        def build_payload() -> dict[str, object]:
            authored = self._route.authored(self._repo)
            preflight = (
                self._route.preflight(self._repo, batch, role, runtime)
                if batch
                else None
            )
            return route_view_payload(authored, preflight, batch, role, runtime)

        payload = await asyncio.to_thread(build_payload)
        return await self._paged(payload)

    async def container_route(
        self, batch: str = "", role: str = "developer", runtime: str = ""
    ) -> Paged:
        """The authored configuration and, for a selected batch, its `dispatch preflight`."""

        def build_payload() -> dict[str, object]:
            authored = self._route.authored(self._repo)
            preflight = (
                self._route.preflight(self._repo, batch, role, runtime)
                if batch
                else None
            )
            return {
                "authored": authored.to_payload(),
                "preflight": preflight.to_payload() if preflight is not None else None,
            }

        payload = await asyncio.to_thread(build_payload)
        return await self._paged(payload)

    async def diagnostics(self, *, online: bool = False, force: bool = False) -> Paged:
        """The `harness health --json` report, offline or `online`, each cached on its own;
        `NotFound` without a health collector."""
        collect = self._collect_health
        if collect is None:
            raise NotFound("diagnostics")
        report, cached, age = await self._health[online].get(
            lambda: collect(self._repo, online), force=force
        )
        return await self._paged(report, cached, age)

    async def harness(self, *, force: bool = False) -> Paged:
        """The installed harness, the package version and the drift state, with the ledger of
        the pipeline usage from the same cache as Reports and Orchestration; `NotFound`
        without a Harness collector."""
        collect = self._collect_harness
        if collect is None:
            raise NotFound("harness")
        facts, cached, age = await self._harness.get(
            lambda: collect(self._repo), force=force
        )
        ledger, _, _ = await self._cached_ledger(force)
        snapshot = {key: facts[key] for key in ("state", "package_version", "drift")}
        return await self._paged({**snapshot, "ledger": ledger.payload}, cached, age)

    async def harness_overview(self, *, force: bool = False) -> dict[str, object]:
        """The installed harness, the package version, the drift state, the container engine
        inventory and the pipeline usage counts, from the same Harness and ledger caches as `harness`; `NotFound` without a
        Harness collector."""
        collect = self._collect_harness
        if collect is None:
            raise NotFound("harness")
        facts, cached, age = await self._harness.get(
            lambda: collect(self._repo), force=force
        )
        ledger, _, _ = await self._cached_ledger(force)
        return {
            "state": facts["state"],
            "package_version": facts["package_version"],
            "drift": facts["drift"],
            "drift_files": facts.get("drift_files"),
            "store": facts.get("store"),
            "adapters": facts.get("adapters"),
            "integrations": facts.get("integrations"),
            "runtime": facts.get("runtime"),
            "containers": facts.get("containers"),
            "usage": pipeline_usage(ledger.view),
            "cached": cached,
            "age_seconds": round(age, 3),
        }

    def job_finished(self, command_id: str) -> None:
        """Drop the sources that a finished job made stale: Settings and Diagnostics both serve
        the configuration digests a write is checked against, and health fixes change reports."""
        if command_id.startswith("configuration-"):
            self._configuration.drop()
            self._features.drop()
        elif command_id.startswith("diagnostics-"):
            self._health[False].drop()
            self._health[True].drop()
        elif command_id == "repo-map-build":
            self._repo_map.drop()
        elif command_id == "review-benchmark-adjudicate":
            self._benchmark_runs.drop()

    async def features(self, *, force: bool = False) -> dict[str, object]:
        """The Harness feature registry of Diagnostics with the configuration digests a toggle
        writes against and whether a configuration write is pending; `NotFound` without its
        collector."""
        collect = self._collect_features
        if collect is None:
            raise NotFound("features")
        facts, cached, age = await self._features.get(
            lambda: collect(self._repo), force=force
        )
        return {**facts, "cached": cached, "age_seconds": round(age, 3)}

    async def maintenance(self, *, force: bool = False) -> Paged:
        """The cleanup plans with their sizes and the worktree facts of the Harness screen;
        `NotFound` without a maintenance collector."""
        collect = self._collect_maintenance
        if collect is None:
            raise NotFound("maintenance")
        facts, cached, age = await self._maintenance.get(
            lambda: collect(self._repo), force=force
        )
        return await self._paged(facts, cached, age)

    async def repo_map(self, *, force: bool = False) -> Paged:
        """HEAD, the map cached for it, the tier, the parser bundle, the project languages and
        the memory status of the Repo Map screen; `NotFound` without a Repo Map collector."""
        collect = self._collect_repo_map
        if collect is None:
            raise NotFound("repo_map")
        facts, cached, age = await self._repo_map.get(
            lambda: collect(self._repo), force=force
        )
        return await self._paged(facts, cached, age)

    async def open_project(self, *, force: bool = False) -> Paged:
        """The installation state of the served project and the candidate projects of «Открыть
        проект»; `NotFound` without its collector."""
        collect = self._collect_open_project
        if collect is None:
            raise NotFound("open_project")
        facts, cached, age = await self._open_project.get(
            lambda: collect(self._repo), force=force
        )
        return await self._paged(facts, cached, age)

    async def help(self, language: str) -> Paged:
        """The console guide of «Справка» in `language`, split into its sections."""
        return await self._paged(help_sections(language).to_payload())

    async def _update_facts(self, force: bool) -> tuple[dict[str, object], bool, float]:
        collect = self._collect_update_harness
        if collect is None:
            raise NotFound("update_harness")
        return await self._update_harness.get(lambda: collect(self._repo), force=force)

    async def update_harness(self, *, force: bool = False) -> Paged:
        """The installed harness, the package version and the drift report of «Обновить
        Harness»; `NotFound` without its collector."""
        facts, cached, age = await self._update_facts(force)
        return await self._paged(facts, cached, age)

    async def update_diff(self, path: str, *, force: bool = False) -> Paged:
        """The diff of `path` against what `harness update` writes there. Only a file the
        drift report of the same cache lists is read; any other path is `NotFound`, so no
        request reads an arbitrary file."""
        reader = self._read_update_diff
        if reader is None:
            raise NotFound("update_harness.diff")
        facts, _, _ = await self._update_facts(force)
        drift = facts.get("drift")
        listed = diff_paths(drift if isinstance(drift, dict) else None)
        if path not in listed:
            raise NotFound(path)
        text = await asyncio.to_thread(reader, self._repo, path)
        return await self._paged({"path": path, "text": text})

    async def configuration(
        self, *, force: bool = False, version: str | None = None
    ) -> Paged:
        """The masked configuration files with their digests, a pending transaction and the
        runtime adapter preview of «Настройка»; `NotFound` without its collector. A selected
        `version` is read on every request and merged over the cached facts as `version`."""
        collect = self._collect_configuration
        if collect is None:
            raise NotFound("configuration")
        facts, cached, age = await self._configuration.get(
            lambda: collect(self._repo), force=force
        )
        if version is not None:
            read = self._collect_version
            if read is None:
                raise NotFound("configuration")
            selected = await asyncio.to_thread(read, self._repo, version)
            facts = {**facts, "version": selected}
        return await self._paged(facts, cached, age)

    async def fmea(self, *, force: bool = False) -> Paged:
        """The failure modes of the shipped FMEA catalog with their domains and commands, the
        integrity of the catalog artifacts and the hook reason codes; `NotFound` without its
        collector."""
        collect = self._collect_fmea
        if collect is None:
            raise NotFound("fmea")
        facts, cached, age = await self._fmea.get(
            lambda: collect(self._repo), force=force
        )
        return await self._paged(facts, cached, age)

    async def skill_profiles(self, *, force: bool = False) -> Paged:
        """«Профили скиллов» of «Настройка»: the profile file, its lock sync state, the installed
        skills with their resolver dependencies and the start-context estimate; `NotFound`
        without its collector."""
        collect = self._collect_skill_profiles
        if collect is None:
            raise NotFound("skill_profiles")
        facts, cached, age = await self._skill_profiles.get(
            lambda: collect(self._repo), force=force
        )
        return await self._paged(facts, cached, age)

    async def _cached_benchmark(self, force: bool) -> tuple[JsonObject, bool, float]:
        reader = self._review_benchmark
        if reader is None:
            raise NotFound("review_benchmark")
        return await self._benchmark_runs.get(lambda: reader.runs(self._repo), force=force)

    async def review_benchmark(self, *, force: bool = False) -> Paged:
        """The newest Review benchmark runs with their reports; `NotFound` without its reader."""
        facts, cached, age = await self._cached_benchmark(force)
        return await self._paged(facts, cached, age)

    async def review_benchmark_findings(self, run_id: str) -> Paged:
        """The unique findings of one run, read on every request, so a decision is checked
        against the current file; `NotFound` for an unknown run."""
        reader = self._review_benchmark
        if reader is None:
            raise NotFound("review_benchmark")
        found = await asyncio.to_thread(reader.findings, self._repo, run_id)
        if found is None:
            raise NotFound(run_id)
        return await self._paged(found)

    async def review_benchmark_compare(self, baseline: str, variant: str) -> Paged:
        """The variant against the baseline from the cached run list, or the refusal with its
        reasons and no number; `NotFound` for a run the list does not carry."""
        facts, _, _ = await self._cached_benchmark(False)
        runs = {run["run_id"]: run for run in facts["runs"]}
        for run_id in (baseline, variant):
            if run_id not in runs:
                raise NotFound(run_id)
        found = compare_runs(runs[baseline], runs[variant])
        return await self._paged({"baseline": baseline, "variant": variant, **found})

    async def batch_commits(self, batch_id: str) -> Paged:
        """The commits of one batch over its integration base, its uncommitted files and its
        publication state, read on every request; `NotFound` for an unknown batch."""
        reader = self._read_batch_commits
        if reader is None:
            raise NotFound("batch.commits")
        found = await asyncio.to_thread(reader, self._repo, batch_id)
        if found is None:
            raise NotFound(batch_id)
        return await self._paged(found)

    async def context_map(self, batch_id: str, dispatch_id: str = "") -> Paged:
        """The repo map the Context Package of `dispatch_id` (empty: the newest of the batch)
        recorded, read on every request; `NotFound` for an unknown batch, dispatch or package."""
        reader = self._read_context_map
        if reader is None:
            raise NotFound("context_package.map")
        found = await asyncio.to_thread(reader, self._repo, batch_id, dispatch_id)
        if found is None:
            raise NotFound(dispatch_id or batch_id)
        return await self._paged(found)

    async def task_board_specs(self, *, force: bool = False) -> Paged:
        """The open specs of the task board; `NotFound` without a configured board."""
        if self._board is None:
            raise NotFound("task_board")
        served = await self._board.specs(force)
        return await self._paged(
            served.payload, served.cached, served.age_seconds or 0.0
        )

    async def task_board(self, spec: str, *, force: bool = False) -> Paged:
        """The task board of one spec; `SpecNotFound` when the tracker has no such spec."""
        if self._board is None:
            raise NotFound("task_board")
        served = await self._board.board(spec, force)
        return await self._paged(
            served.payload, served.cached, served.age_seconds or 0.0
        )

    def page(self, snapshot_id: int, offset: int) -> tuple[str, int, bool]:
        """A further page of a kept snapshot; `LookupError` when it is no longer kept,
        `ValueError` for an offset beyond its text."""
        return self._pages.page(snapshot_id, offset)
