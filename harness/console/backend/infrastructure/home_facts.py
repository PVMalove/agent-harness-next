"""Home facts read from the project: the dashboard checks and the context cards."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
import uuid
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol, cast

from harness.health.project_tracker import resolve_project_tracker
from harness.orchestration.core.constants import LIVE_DISPATCH_STATES, STATE_REL
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.runtime_client import (
    RuntimeClient,
    RuntimeClientError,
    runtime_paths,
    serve_command,
)
from harness.orchestration.ledger.lifecycle import (
    POINTER_NAME,
    STORE_LEDGER_VERSION,
    LifecycleLedger,
)

from ...kernel.brand import current_branch, project_commit
from ...kernel.data import DashboardData, collect_dashboard
from ...kernel.harness_facts import harness_state
from ...kernel.project_target import capability_options
from ...kernel.home_snapshot import (
    RECENT_SESSIONS_LIMIT,
    HarnessInstall,
    HomeContext,
    HomeSnapshot,
    ProjectFacts,
    RecentSession,
    RouteStep,
    RuntimeFacts,
    StoreFacts,
    build_home_snapshot,
)
from ...kernel.reports import LedgerView, load_ledger_view
from ...kernel.repo_map import head_commit, head_maps
from ...kernel.repo_map_settings import memory_status
from ..application.ports import SpecNotFound, TrackerUnavailable
from .clock import monotonic
from .task_board_tracker import TrackerBoardReader


def project_facts(repo: Path) -> ProjectFacts:
    """The repository name, branch, short HEAD and resolved tracker type; reads no network."""
    try:
        tracker: str = resolve_project_tracker(repo).effective.type
    except Exception:  # an unreadable tracker is shown as unknown, never guessed
        tracker = ""
    return ProjectFacts(
        name=repo.resolve().name,
        branch=current_branch(repo),
        commit=project_commit(repo),
        tracker=tracker,
    )


def harness_install(repo: Path) -> HarnessInstall:
    state = harness_state(repo)
    catalog = {name for name, _ in capability_options()}
    return HarnessInstall(
        installed=state.installed,
        installed_version=state.installed_version,
        capabilities=len(state.capabilities),
        skills=state.skills,
        managed_files=state.managed_files,
        capability_names=tuple(state.capabilities),
        uncatalogued=tuple(name for name in state.capabilities if name not in catalog),
    )


# The authority record the runtime writes beside `ledger.json` at the cutover
# (native/harness-runtime/crates/state/src/authority.rs, AUTHORITY_NAME).
AUTHORITY_NAME = "AUTHORITY.json"
RuntimeCall = Callable[[str, dict[str, object]], dict[str, object]]
RUNTIME_TIMEOUT_SECONDS = 2.0
# Why the runtime gave no fact: one text per runtime error code, and one per local failure class,
# so every reason has an English entry in kernel/i18n_strings.py (an exception's own type name is
# never shown).
RUNTIME_DOWN = "runtime не отвечает ({cause})"
NO_AUDIT_COUNT = "runtime не сообщил число записей аудита"


def runtime_reason(error: Exception) -> str:
    """The reason text for a runtime probe that failed with `error`."""
    if isinstance(error, RuntimeClientError):
        cause = error.code
    elif isinstance(error, OSError):
        cause = "ошибка ввода-вывода"
    else:
        cause = "неразборчивый ответ"
    return RUNTIME_DOWN.format(cause=cause)


def _runtime_call(repo: Path) -> RuntimeCall:
    """One bounded request to the project's running runtime; the runtime is never started."""

    def call(operation: str, payload: dict[str, object]) -> dict[str, object]:
        reply = RuntimeClient(repo).call(
            operation,
            operation_id=f"console-{operation}-{uuid.uuid4().hex}",
            payload=cast(JsonObject, payload),
            timeout_seconds=RUNTIME_TIMEOUT_SECONDS,
        )
        return cast(dict[str, object], reply.result)

    return call


def _cutover_at(root: Path) -> str | None:
    """`cutover_at` of `AUTHORITY.json`, written by the runtime at the cutover; None before it."""
    try:
        authority = json.loads((root / AUTHORITY_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = authority.get("cutover_at") if isinstance(authority, dict) else None
    return value if isinstance(value, str) and value else None


def _has_wal_frames(root: Path) -> bool:
    """True when a non-empty `runtime.db-wal` exists or cannot be inspected safely."""
    wal_path = root / "runtime.db-wal"
    try:
        return wal_path.is_file() and wal_path.stat().st_size > 0
    except OSError:
        return True


def _is_busy_or_locked(exc: sqlite3.OperationalError) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    if isinstance(code, int) and (code & 0xFF) in (
        sqlite3.SQLITE_BUSY,
        sqlite3.SQLITE_LOCKED,
    ):
        return True
    message = str(exc).lower()
    return "locked" in message or "busy" in message


_MAX_WAL_COPY_BYTES = 64 * 1024 * 1024


def _read_wal_copy_schema(root: Path) -> int | None:
    """Read `PRAGMA user_version` from a private temp copy of `runtime.db` + `-wal` when the
    live directory is read-only. Never touches the live store and never ignores WAL frames."""
    import shutil
    import tempfile

    db_path = root / "runtime.db"
    wal_path = root / "runtime.db-wal"
    shm_path = root / "runtime.db-shm"
    try:
        total = db_path.stat().st_size + wal_path.stat().st_size
        if shm_path.is_file():
            total += shm_path.stat().st_size
        if total > _MAX_WAL_COPY_BYTES:
            return None
        with tempfile.TemporaryDirectory(prefix="harness-wal-ro-") as tmp:
            dst = Path(tmp) / "runtime.db"
            shutil.copyfile(db_path, dst)
            shutil.copyfile(wal_path, Path(tmp) / "runtime.db-wal")
            if shm_path.is_file():
                shutil.copyfile(shm_path, Path(tmp) / "runtime.db-shm")
            with contextlib.closing(sqlite3.connect(dst, timeout=0.5)) as conn:
                row = conn.execute("PRAGMA user_version").fetchone()
    except (sqlite3.Error, OSError, ValueError):
        return None
    if row and isinstance(row[0], int) and not isinstance(row[0], bool) and row[0] > 0:
        return row[0]
    return None


def _runtime_db_schema(root: Path) -> int | None:
    """Read SQLite `PRAGMA user_version` from `runtime.db` strictly read-only (ADR 0020 §1)."""
    db_path = root / "runtime.db"
    if not db_path.is_file():
        return None
    uri = db_path.resolve().as_uri()
    for suffix in ("?mode=ro", "?mode=ro&immutable=1"):
        try:
            with contextlib.closing(
                sqlite3.connect(f"{uri}{suffix}", uri=True, timeout=0.5)
            ) as conn:
                row = conn.execute("PRAGMA user_version").fetchone()
        except sqlite3.OperationalError as exc:
            # Skip immutable=1 when the DB is busy/locked or has WAL frames: immutable ignores -wal
            # and could return a stale checkpointed user_version. On a read-only FS with a WAL,
            # replay from a bounded private temp copy instead.
            if suffix == "?mode=ro":
                if _is_busy_or_locked(exc):
                    return None
                if _has_wal_frames(root):
                    if "readonly" in str(exc).lower():
                        return _read_wal_copy_schema(root)
                    return None
            continue
        except (sqlite3.Error, OSError, ValueError):
            return None
        if (
            row
            and isinstance(row[0], int)
            and not isinstance(row[0], bool)
            and row[0] > 0
        ):
            return row[0]
        return None
    return None


def store_facts(
    repo: Path,
    *,
    runtime: RuntimeCall | None = None,
    runtime_unavailable: bool = False,
) -> StoreFacts:
    """The state authority read from `ledger.json` and the selected generation without the ledger
    lock. In the runtime-store epoch the audit count comes from the incremental `state.validate`
    of the running runtime (2 s, `runtime` replaces the client in tests) and the cutover time from
    `AUTHORITY.json`; a runtime that does not answer leaves the count None with its reason."""
    root = repo / STATE_REL
    try:
        pointer = json.loads((root / POINTER_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return StoreFacts("none", None, None, None)
    if not isinstance(pointer, dict):
        return StoreFacts("none", None, None, None)
    version = pointer.get("version")
    schema = (
        version if isinstance(version, int) and not isinstance(version, bool) else None
    )
    generation = pointer.get("generation")
    if schema == STORE_LEDGER_VERSION:
        audit_records: int | None = None
        reason = ""
        start_command = ""
        if runtime_unavailable and runtime is None:
            reason = RUNTIME_DOWN.format(cause="runtime_unavailable")
            start_command = serve_command(repo)
        else:
            try:
                result = (runtime or _runtime_call(repo))(
                    "state.validate", {"full": False}
                )
                count = result.get("audit_records")
                if (
                    isinstance(count, int)
                    and not isinstance(count, bool)
                    and count >= 0
                ):
                    audit_records = count
                else:
                    reason = NO_AUDIT_COUNT
            except (RuntimeClientError, OSError, ValueError) as error:
                reason = runtime_reason(error)
                # Only a runtime that did not answer at all is started; a refusal has its own remedy.
                if (
                    isinstance(error, RuntimeClientError)
                    and error.code == "runtime_unavailable"
                ):
                    start_command = serve_command(repo)
        return StoreFacts(
            "runtime-store",
            schema,
            generation if isinstance(generation, str) else None,
            audit_records,
            cutover_at=_cutover_at(root),
            reason=reason,
            start_command=start_command,
            db_schema=_runtime_db_schema(root),
        )
    records = LifecycleLedger(root).records_root_lenient()
    audit = records / "audit" if records is not None else None
    return StoreFacts(
        authority="file-ledger",
        schema=schema,
        generation=generation if isinstance(generation, str) else None,
        audit_records=(
            sum(1 for _ in audit.glob("*.json"))
            if audit is not None and audit.is_dir()
            else None
        ),
    )


def runtime_facts(
    repo: Path,
    store: StoreFacts,
    *,
    runtime: RuntimeCall | None = None,
    runtime_unavailable: bool = False,
) -> RuntimeFacts:
    """When the project's running runtime started: the time of its token file, which the runtime
    writes anew at every start and removes at its stop. Only a runtime that answered in this
    snapshot has a start: the runtime-store facts tell whether it answered `state.validate`;
    otherwise one bounded `status` request asks. The runtime is never started."""
    if runtime_unavailable:
        return RuntimeFacts(None)
    if store.authority == "runtime-store":
        answered = store.audit_records is not None or store.reason == NO_AUDIT_COUNT
    else:
        try:
            (runtime or _runtime_call(repo))("status", {})
            answered = True
        except (RuntimeClientError, OSError, ValueError):
            answered = False
    if not answered:
        return RuntimeFacts(None)
    try:
        written = runtime_paths(repo).token.stat().st_mtime
    except (RuntimeClientError, OSError):
        return RuntimeFacts(None)
    started = datetime.fromtimestamp(written, timezone.utc)
    return RuntimeFacts(started.isoformat(timespec="seconds"))


def active_workers(view: LedgerView) -> int:
    """The dispatches of the ledger whose worker is launched or running (dispatched, working)."""
    return sum(1 for stage in view.stages if stage.state in LIVE_DISPATCH_STATES)


type TitleRead = Callable[[Path, tuple[str, ...]], Mapping[str, str]]
type Spawn = Callable[[Callable[[], None]], None]
# A title read from the tracker is kept this long; a failed read is tried again after the shorter
# time, so an offline tracker costs one attempt a minute, not one per Home refresh.
TITLE_TTL_SECONDS = 600.0
TITLE_RETRY_SECONDS = 60.0
TITLE_DEADLINE_SECONDS = 5.0


def _thread(job: Callable[[], None]) -> None:
    threading.Thread(target=job, name="home-ticket-titles", daemon=True).start()


class TicketTitles:
    """The tracker titles of the Home tickets, kept in memory. `request` starts one background
    read of the titles that are missing or old; `known` gives the titles read so far. A cold
    Home never waits for the tracker: a title read later is shown by the next snapshot."""

    def __init__(
        self,
        read: TitleRead | None = None,
        *,
        clock: Callable[[], float] = monotonic,
        spawn: Spawn = _thread,
    ) -> None:
        self._read = read or TrackerBoardReader(deadline=TITLE_DEADLINE_SECONDS).titles
        self._clock, self._spawn = clock, spawn
        self._lock = threading.Lock()
        # (repo, ref) -> (the time until which the entry is fresh, the title or "").
        self._kept: dict[tuple[str, str], tuple[float, str]] = {}
        self._reading: set[str] = set()

    def _stale(self, repo: str, refs: Iterable[str]) -> tuple[str, ...]:
        now = self._clock()
        fresh = {
            ref
            for (key, ref), (until, _) in self._kept.items()
            if key == repo and until > now
        }
        return tuple(sorted({ref for ref in refs if ref and ref not in fresh}))

    def request(self, repo: Path, refs: Iterable[str]) -> None:
        key = str(repo)
        with self._lock:
            missing = self._stale(key, refs)
            if not missing or key in self._reading:
                return
            self._reading.add(key)

        def job() -> None:
            try:
                found: Mapping[str, str] = self._read(repo, missing)
                keep = TITLE_TTL_SECONDS
            except (TrackerUnavailable, SpecNotFound, OSError, ValueError):
                found, keep = {}, TITLE_RETRY_SECONDS
            with self._lock:
                now = self._clock()
                for ref in missing:
                    title = found.get(ref, "")
                    # A ticket the tracker did not name is asked again sooner.
                    until = now + (keep if title else TITLE_RETRY_SECONDS)
                    self._kept[(key, ref)] = (until, title)
                self._reading.discard(key)

        self._spawn(job)

    def known(self, repo: Path, refs: Iterable[str]) -> dict[str, str]:
        key = str(repo)
        with self._lock:
            return {
                ref: kept[1]
                for ref in refs
                if (kept := self._kept.get((key, ref))) is not None and kept[1]
            }


TITLES = TicketTitles()


def recent_sessions(
    view: LedgerView, titles: Mapping[str, str] | None = None
) -> tuple[RecentSession, ...]:
    """The newest batches with the roles and states of their dispatches in dispatch order and
    the ticket titles of `titles` (by ticket)."""
    titles = titles or {}
    sessions: list[RecentSession] = []
    for batch in view.batches[:RECENT_SESSIONS_LIMIT]:
        stages = sorted(
            (stage for stage in view.stages if stage.batch_id == batch.batch_id),
            key=lambda stage: stage.at,
        )
        sessions.append(
            RecentSession(
                batch_id=batch.batch_id,
                ticket=batch.ticket,
                state=batch.state,
                branch=batch.branch,
                created_at=batch.created_at,
                route=tuple(RouteStep(stage.role, stage.state) for stage in stages),
                updated_at=stages[-1].at if stages else batch.created_at,
                title=titles.get(batch.ticket, ""),
            )
        )
    return tuple(sessions)


def collect_context(
    repo: Path, *, runtime_unavailable: bool = False, titles: TicketTitles | None = None
) -> HomeContext:
    """Read the Repo Map cached for the project's HEAD (else the latest cached map of another
    commit, shown as stale), the memory status, the project, harness, store and runtime facts,
    the recent ledger sessions with the ticket titles read so far and the live workers; builds
    and writes nothing. The titles of the sessions are asked for first, in the background."""
    titles = TITLES if titles is None else titles
    head = head_commit(repo)
    view: LedgerView | None = None
    if not runtime_unavailable:
        try:
            view = load_ledger_view(repo)
        except Exception:  # an unreadable ledger shows no sessions, never stale ones
            view = None
    batches = view.batches if view is not None else []
    tickets = tuple(batch.ticket for batch in batches[:RECENT_SESSIONS_LIMIT])
    if tickets:
        titles.request(repo, tickets)
    repo_map, stale_map = head_maps(repo, head) if head else (None, None)
    store = store_facts(repo, runtime_unavailable=runtime_unavailable)
    readable = view is not None and view.unavailable is None
    return HomeContext(
        repo_map=repo_map,
        stale_map=stale_map,
        memory=memory_status(repo),
        project=project_facts(repo),
        harness=harness_install(repo),
        store=store,
        recent_sessions=(
            recent_sessions(view, titles.known(repo, tickets))
            if view is not None
            else ()
        ),
        active_workers=active_workers(view) if view is not None and readable else None,
        runtime=runtime_facts(repo, store, runtime_unavailable=runtime_unavailable),
    )


def _runtime_down(data: DashboardData) -> bool:
    """Whether `data` already carries an `orchestration.runtime` unavailability failure."""
    return any(
        status == "fail"
        and check_id == "orchestration.runtime"
        and "runtime не отвечает" in message
        for status, check_id, message in data.problems
    )


class _CollectDashboard(Protocol):
    def __call__(self, repo: Path, /) -> DashboardData: ...


class _CollectOnlineDashboard(Protocol):
    def __call__(self, repo: Path, /, *, online: bool) -> DashboardData: ...


def collect_home(
    repo: Path,
    *,
    online: bool = False,
    dashboard: _CollectDashboard | _CollectOnlineDashboard = collect_dashboard,
    context: Callable[[Path], HomeContext] = collect_context,
) -> HomeSnapshot:
    """Run the offline checks (with `online`, the online ones too) and read the context cards;
    blocks until both are done. `dashboard` gets `online=True` only for an online collect."""
    # An offline seam takes the repository only; the online flag goes to an online collect alone.
    data = (
        cast(_CollectOnlineDashboard, dashboard)(repo, online=True)
        if online
        else cast(_CollectDashboard, dashboard)(repo)
    )
    home_context = (
        collect_context(repo, runtime_unavailable=_runtime_down(data))
        if context is collect_context
        else context(repo)
    )
    return build_home_snapshot(data, home_context)
