"""The TUI side of the console server (ADR 0028): one WebSocket connection to the project's server,
found through its discovery record and authenticated with its token.

The client is synchronous: requests go one at a time over one connection, and the websockets
background thread answers pings in between, so an open connection also keeps the server from its
idle exit. Every failure is a `ConsoleClientError`; its text is the reason the fallback line shows
and never contains the token. `websockets` is imported inside `connect` only, so the module imports
without the transport dependencies."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol, cast

from harness.orchestration.ledger.lifecycle import JsonObject

from ...health.model import Report
from ..kernel.batch_history import History
from ..kernel.configuration_snapshot import ConfigurationFacts
from ..kernel.container_route import Authored
from ..kernel.coordinator_api import ApiResult
from ..kernel.discovery import ServerEndpoint
from ..kernel.harness_facts import HarnessState
from ..kernel.health_report import report_from_payload
from ..kernel.home_snapshot import HomeSnapshot, Problem, problems_from_text
from ..kernel.json_shape import json_object
from ..kernel.maintenance import MaintenanceView
from ..kernel.protocol import (
    CONFIGURATION_REQUEST,
    DIAGNOSTICS_REQUEST,
    HARNESS_REQUEST,
    HOME_PROBLEMS_REQUEST,
    HOME_REQUEST,
    LOCK_REQUEST,
    LOGS_PAUSE_REQUEST,
    LOGS_RESUME_REQUEST,
    LOGS_SUBSCRIBE_REQUEST,
    MAX_REQUEST_BYTES,
    MAINTENANCE_REQUEST,
    MESSAGE_LIMIT,
    ORCHESTRATION_REQUEST,
    HELP_REQUEST,
    OPEN_PROJECT_REQUEST,
    PAGE_REQUEST,
    PROTOCOL_VERSION,
    RECOVERY_REQUEST,
    REPO_MAP_REQUEST,
    REPORT_REQUEST,
    REPORTS_REQUEST,
    ROUTE_REQUEST,
    TASK_BOARD_REQUEST,
    TASK_BOARD_SPECS_REQUEST,
    CONTEXT_MAP_REQUEST,
    TIMELINE_REQUEST,
    UPDATE_DIFF_REQUEST,
    UPDATE_HARNESS_REQUEST,
    WORKER_STEPS_REQUEST,
)
from ..kernel.help_text import HelpSections
from ..kernel.open_project_snapshot import OpenProjectFacts
from ..kernel.repo_map_snapshot import RepoMapFacts
from ..kernel.pipeline_kpi import (
    PipelineAnalytics,
    PipelineKpi,
    pipeline_analytics_from_payload,
    pipeline_kpi_from_payload,
)
from ..kernel.update_harness_snapshot import UpdateHarnessFacts
from ..kernel.reports import (
    BatchTimeline,
    LedgerView,
    ledger_from_payload,
    timeline_from_payload,
)
from ..kernel.task_board import (
    BoardSnapshot,
    BoardSpecs,
    board_from_payload,
    specs_from_payload,
)

if TYPE_CHECKING:
    from websockets.sync.client import ClientConnection

OPEN_TIMEOUT = 5.0
# The online checks wait for the network; a reply may take minutes.
REPLY_TIMEOUT = 300.0
CLOSE_TIMEOUT = 1.0
# A running job is polled with `job.get`, never waited on under the connection lock.
JOB_POLL_SECONDS = 0.5
# The keys of a `configuration.snapshot` reply that only the Web console reads.
_WEB_ONLY = frozenset(
    {"wizard", "versions", "version", "hook_policy", "standards", "adapter_cli"}
)


class ConsoleClientError(Exception):
    """Any failure to get an answer from the console server."""


class ServerUnavailable(ConsoleClientError):
    """No server to talk to: no discovery record, a closed port, a timeout or a refused handshake."""


class TokenRejected(ConsoleClientError):
    """The server refused the discovery token (HTTP 401 on the handshake)."""


class ConnectionLost(ConsoleClientError):
    """The connection closed, or the server did not answer in time."""


class MalformedReply(ConsoleClientError):
    """A reply outside the protocol: not JSON, a binary frame, another version, id or type."""


class ServerError(ConsoleClientError):
    """The server answered the request with an error reply."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"сервер консоли ответил ошибкой {code}: {message}")
        self.code, self.message = code, message


class LockUnavailable(ConsoleClientError):
    """The server could not read the ledger lock; the text is its reason."""


class HomeClient(Protocol):
    """What the Home screen needs from the console server."""

    def home(self, *, force: bool = False, online: bool = False) -> HomeSnapshot: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class OrchestrationView:
    """The Orchestration screen's ledger with the ledger lock state or why it is unknown."""

    ledger: LedgerView
    lock: JsonObject | None
    lock_error: str | None
    kpi: PipelineKpi = PipelineKpi()
    analytics: PipelineAnalytics = PipelineAnalytics({}, {}, {}, {})
    # Every batch from `batch list` with the coordinator's role progress, on both epochs.
    history: History = History()


@dataclass(frozen=True)
class RecoveryFacts:
    """The batch history and, for a selected batch, its `recovery status`."""

    history: History
    status: ApiResult | None


@dataclass(frozen=True)
class RouteFacts:
    """The authored configuration and, for a selected batch, its `dispatch preflight`."""

    authored: Authored
    preflight: ApiResult | None


@dataclass(frozen=True)
class HarnessFacts:
    """The Harness screen's installed state, package version, drift state and the ledger of its
    pipeline usage."""

    state: HarnessState
    package_version: str
    drift: str
    ledger: LedgerView


@dataclass(frozen=True)
class JobResult:
    """A finished server job: its phase, exit code, output by channel and error text."""

    phase: str
    returncode: int | None
    stdout: str
    stderr: str
    truncated: bool
    error: str | None


_STEP_PAGE_FIELDS = frozenset(
    {
        "dispatch_id",
        "source",
        "structure",
        "state",
        "reason",
        "message",
        "offset",
        "reset",
        "more",
        "last_step_age_seconds",
        "steps",
    }
)
_STEP_REASONS = frozenset(
    {
        "no_log",
        "log_missing",
        "log_unreadable",
        "log_outside_storage",
        "log_unrecognised",
        "qa_on_host",
    }
)


@dataclass(frozen=True)
class WorkerSteps:
    """One page of worker steps from the console server; `offset` is where the next page
    starts. `structure` is `unavailable` for a plain log tail; a `state` of `unavailable` comes
    with its `reason`. Each step is its kind and visible text only."""

    source: str
    structure: str
    state: str
    reason: str | None
    message: str
    offset: int
    reset: bool
    more: bool
    last_step_age_seconds: int | None
    steps: tuple[tuple[str, str], ...]


def _int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _worker_steps(value: object) -> WorkerSteps:
    """The page of a `worker.steps` reply; anything outside the protocol is malformed."""
    malformed = MalformedReply("шаги worker сервера консоли не по схеме")
    page = _object(value, "шаги worker")
    if set(page) != _STEP_PAGE_FIELDS:
        raise malformed
    steps, reason, offset, age = (
        page["steps"],
        page["reason"],
        page["offset"],
        page["last_step_age_seconds"],
    )
    if (
        page["source"] not in {"structured", "plain", "stages", "none"}
        or page["structure"] not in {"available", "unavailable"}
        or page["state"] not in {"connected", "waiting", "unavailable"}
        or not (reason is None or reason in _STEP_REASONS)
        or not isinstance(page["message"], str)
        or not _int(offset)
        or cast(int, offset) < 0
        or not isinstance(page["reset"], bool)
        or not isinstance(page["more"], bool)
        or not (age is None or _int(age))
        or not isinstance(steps, list)
    ):
        raise malformed
    found: list[tuple[str, str]] = []
    for step in steps:
        if (
            not isinstance(step, dict)
            or set(step) != {"kind", "text"}
            or not isinstance(step["kind"], str)
            or not isinstance(step["text"], str)
        ):
            raise malformed
        found.append((step["kind"], step["text"]))
    return WorkerSteps(
        source=page["source"],
        structure=page["structure"],
        state=page["state"],
        reason=reason,
        message=page["message"],
        offset=cast(int, offset),
        reset=page["reset"],
        more=page["more"],
        last_step_age_seconds=cast(int | None, age),
        steps=tuple(found),
    )


class ScreenClient(HomeClient, Protocol):
    """What the Reports, Orchestration, Recovery, Container route, Diagnostics and Harness
    screens need from the console server."""

    def reports(self, *, force: bool = False, online: bool = False) -> LedgerView: ...

    def report(self, dispatch_id: str) -> JsonObject | None: ...

    def timeline(self, batch_id: str) -> BatchTimeline | None: ...

    def orchestration(self, *, force: bool = False) -> OrchestrationView: ...

    def ledger_lock(self) -> JsonObject: ...

    def recovery(
        self, batch: str = "", skip: Sequence[str] = (), *, force: bool = False
    ) -> RecoveryFacts: ...

    def container_route(
        self, batch: str = "", role: str = "developer", runtime: str = ""
    ) -> RouteFacts: ...

    def diagnostics(self, *, online: bool = False, force: bool = False) -> Report: ...

    def harness(self, *, force: bool = False) -> HarnessFacts: ...

    def harness_maintenance(
        self, *, force: bool = False
    ) -> tuple[MaintenanceView | None, str]: ...

    def repo_map(self, *, force: bool = False) -> RepoMapFacts: ...

    def context_map(
        self, batch_id: str, dispatch_id: str = ""
    ) -> JsonObject | None: ...

    def open_project(self, *, force: bool = False) -> OpenProjectFacts: ...

    def help(self, language: str) -> HelpSections: ...

    def task_board_specs(self, *, force: bool = False) -> BoardSpecs: ...

    def task_board(self, spec: str, *, force: bool = False) -> BoardSnapshot: ...
    def update_harness(self, *, force: bool = False) -> UpdateHarnessFacts: ...

    def update_diff(self, path: str, *, force: bool = False) -> str | None: ...

    def configuration(self, *, force: bool = False) -> ConfigurationFacts: ...

    def standards_configuration(self, *, force: bool = False) -> JsonObject | None: ...

    def run_job(
        self,
        command_id: str,
        values: Mapping[str, str],
        *,
        confirmed: bool = False,
        confirmation: str | None = None,
        plan_digest: str | None = None,
        on_output: Callable[[str, str], None] | None = None,
    ) -> JobResult: ...


# The widest request id a client sends, so a measured frame is never below the sent one.
_WIDEST_ID = 10**12


def job_start_fits(
    command_id: str, values: Mapping[str, str], *, confirmed: bool = True
) -> bool:
    """Whether the `job.start` of `command_id` with `values` fits the server's request limit,
    encoded as `run_job` sends it; a frame above it would be refused unread."""
    frame = {
        "id": _WIDEST_ID,
        "type": "job.start",
        "command_id": command_id,
        "values": dict(values),
        "confirmed": confirmed,
        "client": "tui",
    }
    return len(json.dumps(frame).encode("utf-8")) <= MAX_REQUEST_BYTES


def _object(value: object, what: str) -> dict[str, object]:
    return json_object(
        value, f"{what} сервера консоли не по схеме", error=MalformedReply
    )


def _lock_of(value: object) -> tuple[JsonObject | None, str | None]:
    found = _object(value, "состояние lock")
    lock, error = found.get("lock"), found.get("error")
    if set(found) != {"lock", "error"} or not (
        (lock is None or isinstance(lock, dict))
        and (error is None or isinstance(error, str))
    ):
        raise MalformedReply("состояние lock сервера консоли не по схеме")
    return cast(JsonObject | None, lock), error


class ConsoleClient:
    """One open connection to a console server."""

    def __init__(
        self,
        connection: ClientConnection,
        *,
        endpoint: ServerEndpoint | None = None,
    ) -> None:
        self._connection = connection
        self._endpoint = endpoint
        self._lock = threading.Lock()
        self._next_id = 0

    @classmethod
    def connect(
        cls, endpoint: ServerEndpoint, *, open_timeout: float = OPEN_TIMEOUT
    ) -> ConsoleClient:
        """Open the connection to the server at `endpoint`; raises `ServerUnavailable` or
        `TokenRejected`."""
        from websockets.exceptions import InvalidStatus
        from websockets.sync.client import connect

        try:
            connection = connect(
                f"ws://127.0.0.1:{endpoint.port}/ws",
                proxy=None,
                compression=None,
                origin=None,
                max_size=MESSAGE_LIMIT,
                additional_headers={"Authorization": "Bearer " + endpoint.token},
                open_timeout=open_timeout,
                close_timeout=CLOSE_TIMEOUT,
                legacy=True,
            )
        except InvalidStatus as refused:
            status = refused.response.status_code
            if status == 401:
                raise TokenRejected("сервер консоли не принял токен") from None
            raise ServerUnavailable(
                f"сервер консоли отклонил подключение (HTTP {status})"
            ) from None
        except (OSError, TimeoutError) as exc:
            raise ServerUnavailable(
                f"сервер консоли недоступен ({type(exc).__name__})"
            ) from None
        except Exception as exc:
            # Any other handshake failure (InvalidHandshake and its kin) is no server to talk to.
            raise ServerUnavailable(
                f"сервер консоли не завершил подключение ({type(exc).__name__})"
            ) from None
        return cls(connection, endpoint=endpoint)

    def subscribe_orchestration(
        self,
        on_events: Callable[[list[dict[str, object]]], None],
    ) -> Callable[[], None]:
        """Follow ``orchestration.subscribe`` on a dedicated background WebSocket connection.

        Running on its own connection avoids blocking request/reply calls that hold ``self._lock``.
        Returns a stop callable that closes the background connection cleanly.
        """
        endpoint = self._endpoint
        if endpoint is None:
            return lambda: None
        stopped = threading.Event()
        active_conn: list[ClientConnection | None] = [None]
        conn_lock = threading.Lock()

        def loop() -> None:
            from websockets.sync.client import connect

            cursor: str | None = None
            while not stopped.is_set():
                conn: ClientConnection | None = None
                try:
                    conn = connect(
                        f"ws://127.0.0.1:{endpoint.port}/ws",
                        proxy=None,
                        compression=None,
                        origin=None,
                        max_size=MESSAGE_LIMIT,
                        additional_headers={
                            "Authorization": "Bearer " + endpoint.token
                        },
                        open_timeout=OPEN_TIMEOUT,
                        close_timeout=CLOSE_TIMEOUT,
                        legacy=True,
                    )
                    with conn_lock:
                        active_conn[0] = conn
                    if stopped.is_set():
                        break
                    req: dict[str, object] = {
                        "id": "tui-orch-sub",
                        "type": "orchestration.subscribe",
                    }
                    if cursor is not None:
                        req["cursor"] = cursor
                    conn.send(json.dumps(req))
                    while not stopped.is_set():
                        try:
                            raw = conn.recv(timeout=1.0)
                        except TimeoutError:
                            continue
                        if not isinstance(raw, str):
                            continue
                        try:
                            reply = json.loads(raw)
                        except ValueError:
                            continue
                        if (
                            not isinstance(reply, dict)
                            or reply.get("type") != "orchestration.subscribe"
                        ):
                            continue
                        if reply.get("ok") is not True:
                            err = reply.get("error")
                            if (
                                isinstance(err, dict)
                                and err.get("code") == "cursor_expired"
                            ):
                                cursor = None
                                break
                            break
                        next_cursor = reply.get("cursor")
                        if isinstance(next_cursor, str):
                            cursor = next_cursor
                        if reply.get("kind") == "events":
                            items = reply.get("events")
                            if isinstance(items, list) and items:
                                on_events([e for e in items if isinstance(e, dict)])
                except Exception:
                    pass
                finally:
                    with conn_lock:
                        if active_conn[0] is conn:
                            active_conn[0] = None
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            pass
                if not stopped.is_set():
                    stopped.wait(1.0)

        thread = threading.Thread(
            target=loop,
            name="tui-orchestration-events",
            daemon=True,
        )
        thread.start()

        def stop() -> None:
            stopped.set()
            with conn_lock:
                conn = active_conn[0]
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

        return stop

    def home(self, *, force: bool = False, online: bool = False) -> HomeSnapshot:
        """The Home snapshot with every problem whole; `force` rebuilds the cached one, `online`
        runs the online checks. Problems one reply does not list are read with `home.problems`."""
        with self._lock:
            reply = self._request(
                {"type": HOME_REQUEST, "force": force, "online": online}
            )
            try:
                snapshot = HomeSnapshot.from_payload(reply.get("snapshot"))
            except ValueError:
                raise MalformedReply("snapshot сервера консоли не по схеме") from None
            if "problems_snapshot_id" not in reply:
                return snapshot
            snapshot_id = reply["problems_snapshot_id"]
            if isinstance(snapshot_id, bool) or not isinstance(snapshot_id, int):
                raise MalformedReply("ответ сервера консоли без id списка проблем")
            problems = self._problems(snapshot_id)
        if len(problems) != snapshot.problems_total:
            raise MalformedReply("список проблем сервера консоли неполон")
        return replace(snapshot, problems=problems)

    def reports(self, *, force: bool = False, online: bool = False) -> LedgerView:
        """The ledger of the Reports screen without report bodies; `online` adds the PR
        timings."""
        payload = self._paged(
            {"type": REPORTS_REQUEST, "force": force, "online": online}
        )
        return self._decoded(ledger_from_payload, payload, "ledger")

    def report(self, dispatch_id: str) -> JsonObject | None:
        """The whole body of one completion report; None when the ledger has none."""
        try:
            body = self._paged({"type": REPORT_REQUEST, "dispatch_id": dispatch_id})
        except ServerError as error:
            if error.code == "not_found":
                return None
            raise
        return cast(JsonObject, _object(body, "отчёт"))

    def timeline(self, batch_id: str) -> BatchTimeline | None:
        """The chronology of one batch; None when the ledger has no such batch."""
        try:
            payload = self._paged({"type": TIMELINE_REQUEST, "batch_id": batch_id})
        except ServerError as error:
            if error.code == "not_found":
                return None
            raise
        return self._decoded(timeline_from_payload, payload, "хронология")

    def context_map(self, batch_id: str, dispatch_id: str = "") -> JsonObject | None:
        """The `context_package.map` payload for `batch_id` (and optional `dispatch_id`); None
        when the server has no matching package."""
        try:
            body = self._paged(
                {
                    "type": CONTEXT_MAP_REQUEST,
                    "batch_id": batch_id,
                    "dispatch_id": dispatch_id,
                }
            )
        except ServerError as error:
            if error.code == "not_found":
                return None
            raise
        return cast(JsonObject, _object(body, "context_package.map"))

    def task_board_specs(self, *, force: bool = False) -> BoardSpecs:
        """The open specs of the task board."""
        payload = self._paged({"type": TASK_BOARD_SPECS_REQUEST, "force": force})
        return self._decoded(specs_from_payload, payload, "спеки доски")

    def task_board(self, spec: str, *, force: bool = False) -> BoardSnapshot:
        """One spec board with its cards and columns."""
        payload = self._paged(
            {"type": TASK_BOARD_REQUEST, "spec": spec, "force": force}
        )
        return self._decoded(board_from_payload, payload, "доска")

    def worker_steps(self, dispatch_id: str, offset: int) -> WorkerSteps | None:
        """One page of the worker steps of `dispatch_id` from the log byte `offset`; None when
        the ledger has no such dispatch. A short request, like `job.get`."""
        try:
            with self._lock:
                reply = self._request(
                    {
                        "type": WORKER_STEPS_REQUEST,
                        "dispatch_id": dispatch_id,
                        "offset": offset,
                    }
                )
        except ServerError as error:
            if error.code == "not_found":
                return None
            raise
        return _worker_steps(reply.get("page"))

    def orchestration(self, *, force: bool = False) -> OrchestrationView:
        """The ledger of the Orchestration screen with the ledger lock state."""
        found = _object(
            self._paged({"type": ORCHESTRATION_REQUEST, "force": force}), "снимок"
        )
        if set(found) != {"ledger", "lock", "kpi", "analytics", "history"}:
            raise MalformedReply("снимок оркестрации сервера консоли не по схеме")
        lock, error = _lock_of(found["lock"])
        ledger = self._decoded(ledger_from_payload, found["ledger"], "ledger")
        kpi = self._decoded(pipeline_kpi_from_payload, found["kpi"], "KPI")
        analytics = self._decoded(
            pipeline_analytics_from_payload, found["analytics"], "аналитика"
        )
        history = self._decoded(History.from_payload, found["history"], "история batch")
        return OrchestrationView(ledger, lock, error, kpi, analytics, history)

    def ledger_lock(self) -> JsonObject:
        """The ledger lock state; `LockUnavailable` carries why the server could not read it."""
        with self._lock:
            reply = self._request({"type": LOCK_REQUEST})
        lock, error = _lock_of({"lock": reply.get("lock"), "error": reply.get("error")})
        if lock is None:
            raise LockUnavailable(error or "состояние не сообщается")
        return lock

    def recovery(
        self, batch: str = "", skip: Sequence[str] = (), *, force: bool = False
    ) -> RecoveryFacts:
        """The batch history and, for `batch`, its `recovery status` skipping `skip`."""
        found = _object(
            self._paged(
                {
                    "type": RECOVERY_REQUEST,
                    "batch": batch,
                    "skip": list(skip),
                    "force": force,
                }
            ),
            "снимок восстановления",
        )
        if set(found) != {"history", "status"}:
            raise MalformedReply("снимок восстановления сервера консоли не по схеме")
        history = self._decoded(History.from_payload, found["history"], "история")
        status = found["status"]
        return RecoveryFacts(
            history,
            None
            if status is None
            else self._decoded(ApiResult.from_payload, status, "статус"),
        )

    def container_route(
        self, batch: str = "", role: str = "developer", runtime: str = ""
    ) -> RouteFacts:
        """The authored configuration and, for `batch`, its `dispatch preflight`."""
        found = _object(
            self._paged(
                {
                    "type": ROUTE_REQUEST,
                    "batch": batch,
                    "role": role,
                    "runtime": runtime,
                }
            ),
            "снимок маршрута",
        )
        if set(found) != {"authored", "preflight"}:
            raise MalformedReply("снимок маршрута сервера консоли не по схеме")
        authored = self._decoded(
            Authored.from_payload, found["authored"], "конфигурация"
        )
        preflight = found["preflight"]
        return RouteFacts(
            authored,
            None
            if preflight is None
            else self._decoded(ApiResult.from_payload, preflight, "preflight"),
        )

    def diagnostics(self, *, online: bool = False, force: bool = False) -> Report:
        """The `harness health` report of Diagnostics, offline or `online`."""
        found = self._paged(
            {"type": DIAGNOSTICS_REQUEST, "online": online, "force": force}
        )
        return self._decoded(report_from_payload, found, "отчёт health")

    def harness(self, *, force: bool = False) -> HarnessFacts:
        """The installed harness, the package version, the drift state and the ledger."""
        found = _object(
            self._paged({"type": HARNESS_REQUEST, "force": force}), "снимок Harness"
        )
        if set(found) != {"state", "package_version", "drift", "ledger"}:
            raise MalformedReply("снимок Harness сервера консоли не по схеме")
        version, drift = found["package_version"], found["drift"]
        if not isinstance(version, str) or not isinstance(drift, str):
            raise MalformedReply("снимок Harness сервера консоли не по схеме")
        return HarnessFacts(
            self._decoded(HarnessState.from_payload, found["state"], "состояние"),
            version,
            drift,
            self._decoded(ledger_from_payload, found["ledger"], "ledger"),
        )

    def harness_maintenance(
        self, *, force: bool = False
    ) -> tuple[MaintenanceView | None, str]:
        """The maintenance facts of Harness, or none with the text of why they are unknown."""
        found = _object(
            self._paged({"type": MAINTENANCE_REQUEST, "force": force}),
            "снимок обслуживания",
        )
        if set(found) != {"maintenance", "error"} or not isinstance(
            found["error"], str
        ):
            raise MalformedReply("снимок обслуживания сервера консоли не по схеме")
        view = found["maintenance"]
        return (
            None
            if view is None
            else self._decoded(MaintenanceView.from_payload, view, "обслуживание"),
            found["error"],
        )

    def repo_map(self, *, force: bool = False) -> RepoMapFacts:
        """HEAD, the map cached for it, the tier, the parser bundle, the project languages and
        the memory status of Repo Map; a map off schema v1 is `MalformedReply`."""
        found = self._paged({"type": REPO_MAP_REQUEST, "force": force})
        return self._decoded(RepoMapFacts.from_payload, found, "снимок Repo Map")

    def open_project(self, *, force: bool = False) -> OpenProjectFacts:
        """The installation state of the served project and the candidate projects of «Открыть
        проект»; a reply off the schema is `MalformedReply`."""
        found = self._paged({"type": OPEN_PROJECT_REQUEST, "force": force})
        return self._decoded(
            OpenProjectFacts.from_payload, found, "снимок «Открыть проект»"
        )

    def help(self, language: str) -> HelpSections:
        """The console guide in `language`, split into its sections; a reply off the schema is
        `MalformedReply`."""
        found = self._paged({"type": HELP_REQUEST, "language": language})
        return self._decoded(HelpSections.from_payload, found, "снимок «Справка»")

    def update_harness(self, *, force: bool = False) -> UpdateHarnessFacts:
        """The installed harness, the package version and the drift report of «Обновить
        Harness»; a reply off the schema is `MalformedReply`."""
        found = self._paged({"type": UPDATE_HARNESS_REQUEST, "force": force})
        return self._decoded(
            UpdateHarnessFacts.from_payload, found, "снимок «Обновить Harness»"
        )

    def update_diff(self, path: str, *, force: bool = False) -> str | None:
        """The diff of `path` against what `harness update` writes there; None when the drift
        report does not list the file."""
        try:
            found = self._paged(
                {"type": UPDATE_DIFF_REQUEST, "path": path, "force": force}
            )
        except ServerError as error:
            if error.code == "not_found":
                return None
            raise
        body = _object(found, "diff обновления")
        text = body.get("text")
        if body.get("path") != path or not isinstance(text, str) or len(body) != 2:
            raise MalformedReply("diff обновления сервера консоли не по схеме")
        return text

    def configuration(self, *, force: bool = False) -> ConfigurationFacts:
        """The masked configuration files with their digests of «Настройка»; a reply off the
        schema is `MalformedReply`."""
        found = self._paged({"type": CONFIGURATION_REQUEST, "force": force})
        if isinstance(found, dict):
            # The web Settings wizard catalog, the version list and a selected version ride
            # along with the facts; the TUI reads its versions through its own screen.
            found = {key: value for key, value in found.items() if key not in _WEB_ONLY}
        return self._decoded(
            ConfigurationFacts.from_payload, found, "снимок «Настройка»"
        )

    def standards_configuration(self, *, force: bool = False) -> JsonObject | None:
        """The `standards` section of `configuration.snapshot`, if present."""
        found = self._paged({"type": CONFIGURATION_REQUEST, "force": force})
        if not isinstance(found, dict):
            return None
        raw = found.get("standards")
        return cast(JsonObject, raw) if isinstance(raw, dict) else None

    def run_job(
        self,
        command_id: str,
        values: Mapping[str, str],
        *,
        confirmed: bool = False,
        confirmation: str | None = None,
        plan_digest: str | None = None,
        on_output: Callable[[str, str], None] | None = None,
    ) -> JobResult:
        """Start the catalog command `command_id` as a server job and follow it to its end. A
        refused start (for example `confirmation_required`) is a `ServerError` with its code.
        `confirmation` is the typed word and `plan_digest` the cleanup plan the operator saw;
        `on_output` gets every output fragment as it is read.
        The running job is polled with `job.get` every `JOB_POLL_SECONDS`, one short request at
        a time, so other requests go in between and a quiet job never hits `REPLY_TIMEOUT`."""
        start: dict[str, object] = {
            "type": "job.start",
            "command_id": command_id,
            "values": dict(values),
            "confirmed": confirmed,
        }
        if confirmation is not None:
            start["confirmation"] = confirmation
        if plan_digest is not None:
            start["plan_digest"] = plan_digest
        start["client"] = "tui"
        with self._lock:
            job = self._job(self._request(start))
        outputs = [job]
        self._stream(job, on_output)
        while not outputs[-1]["done"]:
            time.sleep(JOB_POLL_SECONDS)
            with self._lock:
                outputs.append(
                    self._job(
                        self._request(
                            {
                                "type": "job.get",
                                "job_id": job["id"],
                                "cursor": outputs[-1]["cursor"],
                            }
                        )
                    )
                )
            self._stream(outputs[-1], on_output)
        return self._job_result(outputs)

    @staticmethod
    def _stream(
        batch: dict[str, object], on_output: Callable[[str, str], None] | None
    ) -> None:
        if on_output is None:
            return
        for fragment in cast(list[object], batch["output"]):
            item = _object(fragment, "вывод задачи")
            channel, text = item.get("channel"), item.get("text")
            if channel in ("stdout", "stderr") and isinstance(text, str):
                on_output(channel, text)

    @staticmethod
    def _job(reply: dict[str, object]) -> dict[str, object]:
        job = _object(reply.get("job"), "задача")
        if (
            not isinstance(job.get("id"), str)
            or not isinstance(job.get("done"), bool)
            or not isinstance(job.get("output"), list)
            or isinstance(job.get("cursor"), bool)
            or not isinstance(job.get("cursor"), int)
        ):
            raise MalformedReply("задача сервера консоли не по схеме")
        return job

    @staticmethod
    def _job_result(batches: list[dict[str, object]]) -> JobResult:
        streams: dict[str, list[str]] = {"stdout": [], "stderr": []}
        for batch in batches:
            for fragment in cast(list[object], batch["output"]):
                item = _object(fragment, "вывод задачи")
                channel, text = item.get("channel"), item.get("text")
                if not isinstance(channel, str) or channel not in streams:
                    raise MalformedReply("вывод задачи сервера консоли не по схеме")
                if not isinstance(text, str):
                    raise MalformedReply("вывод задачи сервера консоли не по схеме")
                streams[channel].append(text)
        last = batches[-1]
        phase, code, error = (
            last.get("phase"),
            last.get("returncode"),
            last.get("error"),
        )
        if (
            not isinstance(phase, str)
            or not (
                code is None or (isinstance(code, int) and not isinstance(code, bool))
            )
            or not (error is None or isinstance(error, str))
        ):
            raise MalformedReply("итог задачи сервера консоли не по схеме")
        return JobResult(
            phase,
            code,
            "".join(streams["stdout"]),
            "".join(streams["stderr"]),
            any(batch.get("truncated") is True for batch in batches),
            error,
        )

    @staticmethod
    def _decoded[T](decode: Callable[[object], T], payload: object, what: str) -> T:
        try:
            return decode(payload)
        except ValueError:
            raise MalformedReply(f"{what} сервера консоли не по схеме") from None

    def _paged(self, body: dict[str, object]) -> object:
        """The JSON value of a paged snapshot: the first reply, then every `snapshot.page`."""
        with self._lock:
            reply = self._request(body)
            snapshot_id = reply.get("snapshot_id")
            if isinstance(snapshot_id, bool) or not isinstance(snapshot_id, int):
                raise MalformedReply("ответ сервера консоли без id снимка")
            parts: list[str] = []
            offset = 0
            while True:
                text, next_offset, done = _page_of(reply, offset)
                parts.append(text)
                if done:
                    break
                offset = next_offset
                reply = self._request(
                    {"type": PAGE_REQUEST, "snapshot_id": snapshot_id, "offset": offset}
                )
        try:
            return json.loads("".join(parts))
        except (ValueError, RecursionError):
            raise MalformedReply("снимок сервера консоли — не JSON") from None

    def _problems(self, snapshot_id: int) -> tuple[Problem, ...]:
        """Every problem of the served snapshot `snapshot_id`, page by page."""
        parts: list[str] = []
        offset = 0
        while True:
            reply = self._request(
                {
                    "type": HOME_PROBLEMS_REQUEST,
                    "snapshot_id": snapshot_id,
                    "offset": offset,
                }
            )
            text, next_offset, done = (
                reply.get("text"),
                reply.get("next"),
                reply.get("done"),
            )
            if (
                not isinstance(text, str)
                or not isinstance(done, bool)
                or isinstance(next_offset, bool)
                or not isinstance(next_offset, int)
            ):
                raise MalformedReply("страница проблем сервера консоли не по схеме")
            # A page that does not move on would be asked for again forever.
            if not done and next_offset <= offset:
                raise MalformedReply("страница проблем сервера консоли пуста")
            parts.append(text)
            if done:
                break
            offset = next_offset
        try:
            return problems_from_text("".join(parts))
        except ValueError:
            raise MalformedReply("список проблем сервера консоли не по схеме") from None

    def _request(self, body: dict[str, object]) -> dict[str, object]:
        """The successful reply to one request; the caller holds the lock."""
        request_id = self._send(body)
        return self._checked(self._receive(), request_id, str(body["type"]))

    def _send(self, body: dict[str, object]) -> int:
        """Send one request under a new id; the caller holds the lock."""
        from websockets.exceptions import ConnectionClosed

        self._next_id += 1
        try:
            self._connection.send(json.dumps({"id": self._next_id, **body}))
        except ConnectionClosed:
            raise ConnectionLost("соединение с сервером консоли потеряно") from None
        return self._next_id

    @staticmethod
    def _checked(
        reply: dict[str, object], request_id: int, kind: str
    ) -> dict[str, object]:
        """`reply` when it is the successful answer to request `request_id` of type `kind`."""
        if reply.get("v") != PROTOCOL_VERSION:
            raise MalformedReply("ответ сервера консоли другой версии протокола")
        if reply.get("id") != request_id or reply.get("type") != kind:
            raise MalformedReply("ответ сервера консоли не на этот запрос")
        ok = reply.get("ok")
        if ok is False:
            error = reply.get("error")
            if not isinstance(error, dict):
                raise MalformedReply("ошибка сервера консоли без описания")
            code, message = error.get("code"), error.get("message")
            if not isinstance(code, str) or not isinstance(message, str):
                raise MalformedReply("ошибка сервера консоли без описания")
            raise ServerError(code, message)
        if ok is not True:
            raise MalformedReply("ответ сервера консоли без признака ok")
        return reply

    def _receive(self) -> dict[str, object]:
        """The next reply object; the caller holds the lock."""
        from websockets.exceptions import ConnectionClosed

        try:
            raw = self._connection.recv(timeout=REPLY_TIMEOUT)
        except ConnectionClosed:
            raise ConnectionLost("соединение с сервером консоли потеряно") from None
        except TimeoutError:
            # A late reply would answer the next request: the connection cannot be reused.
            self.close()
            raise ConnectionLost("сервер консоли не ответил вовремя") from None
        if not isinstance(raw, str):
            raise MalformedReply("сервер консоли прислал двоичный кадр")
        try:
            reply = json.loads(raw)
        except ValueError:
            raise MalformedReply("ответ сервера консоли — не JSON") from None
        if not isinstance(reply, dict):
            raise MalformedReply("ответ сервера консоли — не объект")
        return reply

    def close(self) -> None:
        """Close the connection; closing twice is harmless."""
        self._connection.close()

    def subscribe_logs(
        self,
        *,
        on_state: Callable[[int, bool, str, str | None], None] | None = None,
        on_entries: Callable[[int, int, list[dict[str, object]]], None] | None = None,
        on_error: Callable[[str, str], None] | None = None,
        backlog: int = 500,
        cursor: int | None = None,
    ) -> LogSubscription:
        """Open a dedicated background WebSocket for ``logs.subscribe``.

        The stream does not contend for ``self._lock`` and closing ``LogSubscription``
        via ``.stop()`` closes its socket so the server frees the subscription slot.
        """
        if self._endpoint is None:
            raise ServerUnavailable("нет адреса сервера консоли для подписки на логи")
        subscription = LogSubscription(
            self._endpoint,
            on_state=on_state,
            on_entries=on_entries,
            on_error=on_error,
            backlog=backlog,
            cursor=cursor,
        )
        subscription.start()
        return subscription


class LogSubscription:
    """Dedicated background WebSocket stream for ``logs.subscribe`` with pause/resume/stop."""

    _SUBSCRIBE_ID = 1

    def __init__(
        self,
        endpoint: ServerEndpoint,
        *,
        on_state: Callable[[int, bool, str, str | None], None] | None = None,
        on_entries: Callable[[int, int, list[dict[str, object]]], None] | None = None,
        on_error: Callable[[str, str], None] | None = None,
        backlog: int = 500,
        cursor: int | None = None,
    ) -> None:
        self._endpoint = endpoint
        self._on_state = on_state
        self._on_entries = on_entries
        self._on_error = on_error
        self._backlog = backlog
        self._cursor = cursor
        self._runtime_source = "unavailable"
        self._runtime_reason: str | None = None
        self._stopped = threading.Event()
        self._send_lock = threading.Lock()
        self._connection: ClientConnection | None = None
        self._next_id = self._SUBSCRIBE_ID
        self._thread = threading.Thread(
            target=self._run, name="console-logs-sub", daemon=True
        )

    def start(self) -> None:
        if not self._thread.is_alive() and not self._stopped.is_set():
            self._thread.start()

    def pause(self) -> bool:
        return self._send_control(LOGS_PAUSE_REQUEST)

    def resume(self) -> bool:
        return self._send_control(LOGS_RESUME_REQUEST)

    def stop(self, *, timeout: float = 2.0) -> None:
        self._stopped.set()
        with self._send_lock:
            conn = self._connection
            self._connection = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=timeout)

    def _send_control(self, request_type: str) -> bool:
        with self._send_lock:
            conn = self._connection
            if conn is None or self._stopped.is_set():
                return False
            self._next_id += 1
            frame = {
                "id": self._next_id,
                "type": request_type,
                "request_id": self._SUBSCRIBE_ID,
            }
            try:
                conn.send(json.dumps(frame))
            except Exception:
                return False
        return True

    def _report_error(self, code: str, message: str) -> None:
        if self._on_error is not None and not self._stopped.is_set():
            self._on_error(code, message)

    def _run(self) -> None:
        from websockets.exceptions import ConnectionClosed, InvalidStatus
        from websockets.sync.client import connect

        try:
            conn = connect(
                f"ws://127.0.0.1:{self._endpoint.port}/ws",
                proxy=None,
                compression=None,
                origin=None,
                max_size=MESSAGE_LIMIT,
                additional_headers={"Authorization": "Bearer " + self._endpoint.token},
                open_timeout=OPEN_TIMEOUT,
                close_timeout=CLOSE_TIMEOUT,
                legacy=True,
            )
        except InvalidStatus as refused:
            status = refused.response.status_code
            code = "token_rejected" if status == 401 else "unavailable"
            self._report_error(code, f"HTTP {status}")
            return
        except (OSError, TimeoutError) as exc:
            self._report_error("unavailable", str(exc) or type(exc).__name__)
            return

        send_error: Exception | None = None
        with self._send_lock:
            if self._stopped.is_set():
                try:
                    conn.close()
                except Exception:
                    pass
                return
            self._connection = conn
            req: dict[str, object] = {
                "id": self._SUBSCRIBE_ID,
                "type": LOGS_SUBSCRIBE_REQUEST,
                "backlog": self._backlog,
            }
            if self._cursor is not None:
                req["cursor"] = self._cursor
            try:
                conn.send(json.dumps(req))
            except Exception as exc:
                self._connection = None
                send_error = exc
        if send_error is not None:
            try:
                conn.close()
            except Exception:
                pass
            self._report_error(
                "connection_lost", str(send_error) or type(send_error).__name__
            )
            return

        try:
            while not self._stopped.is_set():
                try:
                    raw = conn.recv(timeout=1.0)
                except TimeoutError:
                    continue
                except ConnectionClosed:
                    if not self._stopped.is_set():
                        self._report_error("connection_lost", "closed")
                    break
                if not isinstance(raw, str):
                    continue
                try:
                    reply = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(reply, dict):
                    continue
                self._dispatch(reply)
        finally:
            with self._send_lock:
                self._connection = None
            try:
                conn.close()
            except Exception:
                pass

    def _dispatch(self, reply: dict[str, object]) -> None:
        if reply.get("ok") is False:
            error = reply.get("error")
            if isinstance(error, dict):
                self._report_error(
                    str(error.get("code") or "error"),
                    str(error.get("message") or ""),
                )
            return
        msg_type = reply.get("type")
        if msg_type in {LOGS_PAUSE_REQUEST, LOGS_RESUME_REQUEST}:
            paused = reply.get("paused")
            if isinstance(paused, bool) and self._on_state is not None:
                self._on_state(
                    self._cursor or 0,
                    paused,
                    self._runtime_source,
                    self._runtime_reason,
                )
            return
        if msg_type != LOGS_SUBSCRIBE_REQUEST:
            return
        kind = reply.get("kind")
        if kind == "state":
            cursor = reply.get("cursor")
            paused = reply.get("paused")
            runtime_source = reply.get("runtime_source")
            runtime_reason = reply.get("runtime_reason")
            if isinstance(cursor, int) and isinstance(paused, bool):
                self._cursor = cursor
                source = str(runtime_source or "unavailable")
                reason = runtime_reason if isinstance(runtime_reason, str) else None
                self._runtime_source = source
                self._runtime_reason = reason
                if self._on_state is not None:
                    self._on_state(cursor, paused, source, reason)
        elif kind == "entries":
            cursor = reply.get("cursor")
            dropped = reply.get("dropped")
            entries = reply.get("entries")
            if isinstance(cursor, int) and isinstance(entries, list):
                self._cursor = cursor
                clean = [e for e in entries if isinstance(e, dict)]
                if self._on_entries is not None:
                    self._on_entries(
                        cursor,
                        dropped if isinstance(dropped, int) else 0,
                        clean,
                    )


def _page_of(reply: dict[str, object], offset: int) -> tuple[str, int, bool]:
    """The text, next offset and last-page flag of one page that starts at `offset`."""
    text, next_offset, done = reply.get("text"), reply.get("next"), reply.get("done")
    if (
        not isinstance(text, str)
        or not isinstance(done, bool)
        or isinstance(next_offset, bool)
        or not isinstance(next_offset, int)
    ):
        raise MalformedReply("страница снимка сервера консоли не по схеме")
    # A page that does not move on would be asked for again forever.
    if not done and next_offset <= offset:
        raise MalformedReply("страница снимка сервера консоли пуста")
    return text, next_offset, done
