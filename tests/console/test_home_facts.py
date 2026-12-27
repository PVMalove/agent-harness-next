"""Home context facts read from the project without the ledger lock or a runtime call."""

from __future__ import annotations

import json
import os
import shlex
from pathlib import Path

import pytest

from harness.console.backend.infrastructure.home_facts import (
    recent_sessions,
    runtime_reason,
    store_facts,
)
from harness.console.kernel.i18n_strings import EN
from harness.console.kernel.home_snapshot import (
    RecentSession,
    RouteStep,
    RuntimeFacts,
    StoreFacts,
)
from harness.console.kernel.reports import BatchSummary, LedgerView, StageEntry
from harness.orchestration.core.constants import STATE_REL
from harness.orchestration.runtime_client import RUNTIME_ERROR_CODES, RuntimeClientError


def _pointer(repo: Path, payload: object) -> Path:
    state = repo / STATE_REL
    state.mkdir(parents=True)
    (state / "ledger.json").write_text(json.dumps(payload), encoding="utf-8")
    return state


def test_store_without_a_ledger_is_none(tmp_path: Path) -> None:
    assert store_facts(tmp_path) == StoreFacts("none", None, None, None)


def test_file_ledger_reports_schema_generation_and_audit_count(tmp_path: Path) -> None:
    state = _pointer(
        tmp_path,
        {"version": 3, "generation": "generation-ab12", "selected_at": "t"},
    )
    audit = state / "generations" / "generation-ab12" / "audit"
    audit.mkdir(parents=True)
    for index in range(3):
        (audit / f"{index}.json").write_text("{}", encoding="utf-8")
    assert store_facts(tmp_path) == StoreFacts("file-ledger", 3, "generation-ab12", 3)


def test_runtime_store_reads_generation_cutover_and_the_runtime_audit_count(
    tmp_path: Path,
) -> None:
    state = _pointer(
        tmp_path, {"version": 4, "generation": "generation-ff01", "selected_at": "t"}
    )
    (state / "AUTHORITY.json").write_text(
        json.dumps(
            {"cutover_at": "2026-11-05T10:00:00Z", "store_id": "s", "snapshot": "x"}
        ),
        encoding="utf-8",
    )
    calls: list[tuple[str, object]] = []

    def runtime(operation: str, payload: dict[str, object]) -> dict[str, object]:
        calls.append((operation, payload))
        return {"audit_records": 11462, "valid": True}

    facts = store_facts(tmp_path, runtime=runtime)
    assert facts == StoreFacts(
        "runtime-store",
        4,
        "generation-ff01",
        11462,
        cutover_at="2026-11-05T10:00:00Z",
        reason="",
    )
    assert calls == [("state.validate", {"full": False})]


def test_runtime_store_reads_sqlite_wal_user_version_as_db_schema(
    tmp_path: Path,
) -> None:
    import sqlite3

    state = _pointer(tmp_path, {"version": 4, "generation": "generation-ff01"})
    db_path = state / "runtime.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA user_version=9")
        conn.commit()
    finally:
        conn.close()

    facts = store_facts(
        tmp_path, runtime=lambda operation, payload: {"audit_records": 42}
    )
    assert facts.schema == 4
    assert facts.db_schema == 9
    assert facts.audit_records == 42


def test_runtime_store_with_corrupt_or_missing_db_leaves_db_schema_none(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing"
    _pointer(missing, {"version": 4, "generation": "generation-ff01"})
    assert (
        store_facts(missing, runtime=lambda op, p: {"audit_records": 1}).db_schema
        is None
    )

    corrupt = tmp_path / "corrupt"
    state = _pointer(corrupt, {"version": 4, "generation": "generation-ff01"})
    (state / "runtime.db").write_bytes(b"not a sqlite database")
    assert (
        store_facts(corrupt, runtime=lambda op, p: {"audit_records": 1}).db_schema
        is None
    )


def test_file_ledger_ignores_runtime_db_user_version(tmp_path: Path) -> None:
    import sqlite3

    state = _pointer(tmp_path, {"version": 3, "generation": "generation-ab12"})
    conn = sqlite3.connect(state / "runtime.db")
    try:
        conn.execute("PRAGMA user_version=9")
        conn.commit()
    finally:
        conn.close()

    facts = store_facts(tmp_path)
    assert facts.schema == 3
    assert facts.db_schema is None


def test_runtime_db_schema_skips_immutable_fallback_when_wal_or_locked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from harness.console.backend.infrastructure import home_facts

    state = _pointer(tmp_path, {"version": 4, "generation": "generation-ff01"})
    db_path = state / "runtime.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA user_version=8")
        conn.commit()
    finally:
        conn.close()

    real_connect = sqlite3.connect
    calls: list[str] = []

    def fail_ro(
        database: str, *, uri: bool = False, timeout: float = 5.0
    ) -> sqlite3.Connection:
        calls.append(database)
        if database.endswith("?mode=ro"):
            raise sqlite3.OperationalError("unable to open database file")
        return real_connect(database, uri=uri, timeout=timeout)

    monkeypatch.setattr(sqlite3, "connect", fail_ro)

    # Without a WAL sidecar, the read-only FS fallback still reads user_version.
    assert home_facts._runtime_db_schema(state) == 8
    assert len(calls) == 2
    assert calls[1].endswith("?mode=ro&immutable=1")

    # With non-empty WAL frames, immutable=1 must not be tried (could read stale 8).
    calls.clear()
    (state / "runtime.db-wal").write_bytes(b"wal-frame")
    assert home_facts._runtime_db_schema(state) is None
    assert len(calls) == 1
    assert calls[0].endswith("?mode=ro")

    # When locked/busy without WAL frames, immutable=1 must also not be tried.
    (state / "runtime.db-wal").unlink()
    calls.clear()

    def fail_locked(
        database: str, *args: object, **kwargs: object
    ) -> sqlite3.Connection:
        calls.append(database)
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(sqlite3, "connect", fail_locked)
    assert home_facts._runtime_db_schema(state) is None
    assert len(calls) == 1
    assert calls[0].endswith("?mode=ro")


def test_runtime_db_schema_reads_uncheckpointed_wal_from_private_copy_on_readonly_fs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from harness.console.backend.infrastructure import home_facts

    state = _pointer(tmp_path, {"version": 4, "generation": "generation-ff02"})
    db_path = state / "runtime.db"
    writer = sqlite3.connect(db_path)
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA user_version=8")
        writer.commit()
        writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        writer.execute("PRAGMA user_version=9")
        writer.commit()
        # Keep writer open with wal_autocheckpoint=0 so 9 exists only in runtime.db-wal.
        assert (state / "runtime.db-wal").stat().st_size > 0
        real_connect = sqlite3.connect

        def fail_readonly(
            database: str | Path, *, uri: bool = False, timeout: float = 5.0
        ) -> sqlite3.Connection:
            if isinstance(database, str) and database.endswith("?mode=ro"):
                raise sqlite3.OperationalError("attempt to write a readonly database")
            return real_connect(database, uri=uri, timeout=timeout)

        monkeypatch.setattr(sqlite3, "connect", fail_readonly)
        assert home_facts._runtime_db_schema(state) == 9
    finally:
        writer.close()


def test_an_unanswering_runtime_leaves_the_audit_count_unread_with_its_reason(
    tmp_path: Path,
) -> None:
    _pointer(tmp_path, {"version": 4, "generation": "generation-ff01"})

    def runtime(operation: str, payload: dict[str, object]) -> dict[str, object]:
        raise RuntimeClientError(
            "runtime_unavailable", "no runtime", remedy="start it", domain="transport"
        )

    facts = store_facts(tmp_path, runtime=runtime)
    assert facts.audit_records is None
    assert facts.generation == "generation-ff01"
    assert facts.cutover_at is None
    assert "runtime_unavailable" in facts.reason
    assert (
        facts.start_command
        == f"harness-runtime serve --repo {shlex.quote(str(tmp_path.resolve()))}"
    )


@pytest.mark.parametrize("code", ["protocol_unsupported", "store_busy"])
def test_a_runtime_that_answers_with_a_refusal_offers_no_start_command(
    tmp_path: Path, code: str
) -> None:
    _pointer(tmp_path, {"version": 4, "generation": "generation-ff01"})

    def runtime(operation: str, payload: dict[str, object]) -> dict[str, object]:
        raise RuntimeClientError(
            code, "refused", remedy="see the log", domain="transport"
        )

    facts = store_facts(tmp_path, runtime=runtime)
    assert code in facts.reason
    assert facts.start_command == ""


def test_the_start_command_quotes_a_repository_path_with_a_space(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "my repo"
    _pointer(repo, {"version": 4, "generation": "generation-ff01"})

    def runtime(operation: str, payload: dict[str, object]) -> dict[str, object]:
        raise RuntimeClientError(
            "runtime_unavailable", "no runtime", remedy="start it", domain="transport"
        )

    assert store_facts(repo, runtime=runtime).start_command == (
        f"harness-runtime serve --repo '{repo.resolve()}'"
    )


def test_an_answering_runtime_or_a_file_ledger_offers_no_start_command(
    tmp_path: Path,
) -> None:
    store = tmp_path / "store"
    _pointer(store, {"version": 4, "generation": "generation-ff01"})
    answered = store_facts(
        store, runtime=lambda operation, payload: {"audit_records": 1}
    )
    files = tmp_path / "files"
    _pointer(files, {"version": 3, "generation": "generation-ab12"})
    assert answered.start_command == ""
    assert store_facts(files).start_command == ""


def test_collect_home_skips_runtime_probes_when_dashboard_already_found_runtime_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.console.backend.infrastructure import home_facts
    from harness.console.kernel.data import DashboardData
    from harness.console.kernel.home_snapshot import HarnessInstall, ProjectFacts
    from harness.orchestration.runtime_client import RuntimeClient

    _pointer(tmp_path, {"version": 4, "generation": "generation-ff01"})
    monkeypatch.setattr(home_facts, "head_commit", lambda repo: None)
    monkeypatch.setattr(home_facts, "memory_status", lambda repo: None)
    monkeypatch.setattr(
        home_facts,
        "project_facts",
        lambda repo: ProjectFacts("repo", "main", "abc", ""),
    )
    monkeypatch.setattr(
        home_facts,
        "harness_install",
        lambda repo: HarnessInstall(
            True, "2.0.0", 1, 1, 1, ("backend-orchestration",), ()
        ),
    )
    dashboard = DashboardData(
        ok=1,
        warn=0,
        fail=1,
        skipped=0,
        repo_map_tier="minimal",
        harness_version="2.0.0",
        drift_state="clean",
        active_batches=None,
        problems=(("fail", "orchestration.runtime", "runtime не отвечает: no socket"),),
    )

    def must_not_call(self: RuntimeClient, operation: str, **kwargs: object) -> object:
        raise AssertionError(f"unexpected runtime call: {operation}")

    monkeypatch.setattr(RuntimeClient, "call", must_not_call)

    snapshot = home_facts.collect_home(tmp_path, dashboard=lambda repo: dashboard)

    assert snapshot.store is not None
    assert snapshot.store.authority == "runtime-store"
    assert snapshot.store.audit_records is None
    assert "runtime_unavailable" in snapshot.store.reason
    assert snapshot.store.start_command == (
        f"harness-runtime serve --repo {shlex.quote(str(tmp_path.resolve()))}"
    )
    assert snapshot.recent_sessions == ()


def test_the_file_ledger_never_asks_the_runtime(tmp_path: Path) -> None:
    _pointer(tmp_path, {"version": 3, "generation": "generation-ab12"})

    def runtime(operation: str, payload: dict[str, object]) -> dict[str, object]:
        raise AssertionError("the file ledger is read from disk")

    assert store_facts(tmp_path, runtime=runtime).cutover_at is None


def test_harness_install_names_the_capabilities_and_those_outside_the_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.console.backend.infrastructure import home_facts
    from harness.console.kernel.harness_facts import HarnessState

    state = HarnessState(
        installed=True,
        installed_version="2.0.0",
        capabilities=("retired-suite", "backend-orchestration"),
        skills=30,
        managed_files=200,
        updated_at="",
        orchestration=True,
    )
    monkeypatch.setattr(home_facts, "harness_state", lambda repo: state)
    install = home_facts.harness_install(tmp_path)
    assert install.capabilities == 2
    assert install.capability_names == ("retired-suite", "backend-orchestration")
    assert install.uncatalogued == ("retired-suite",)


def test_recent_sessions_list_the_newest_batches_with_their_route() -> None:
    view = LedgerView(
        batches=[
            BatchSummary("b-3", "#3", "active", "2026-11-03", branch="feature/c"),
            BatchSummary("b-2", "#2", "published", "2026-11-02"),
            BatchSummary("b-1", "#1", "published", "2026-11-01"),
            BatchSummary("b-0", "#0", "published", "2026-10-31"),
        ],
        stages=[
            StageEntry("d-2", "b-3", "#3", "developer", "working", "2026-11-03T02"),
            StageEntry("d-1", "b-3", "#3", "architect", "reported", "2026-11-03T01"),
        ],
    )
    sessions = recent_sessions(view)
    assert [session.batch_id for session in sessions] == ["b-3", "b-2", "b-1"]
    assert sessions[0] == RecentSession(
        "b-3",
        "#3",
        "active",
        "feature/c",
        "2026-11-03",
        (RouteStep("architect", "reported"), RouteStep("developer", "working")),
        updated_at="2026-11-03T02",
    )
    assert sessions[1].route == ()
    assert sessions[0].updated_at == "2026-11-03T02"
    assert sessions[1].updated_at == "2026-11-02"


@pytest.mark.parametrize(
    "error",
    [
        *(
            RuntimeClientError(
                code, "refused", remedy="see the log", domain="transport"
            )
            for code in RUNTIME_ERROR_CODES
        ),
        ConnectionResetError("reset"),
        OSError("socket"),
        ValueError("not json"),
    ],
)
def test_every_runtime_reason_has_an_english_catalog_entry(error: Exception) -> None:
    reason = runtime_reason(error)
    assert reason.startswith("runtime не отвечает (")
    assert reason in EN, reason


def test_an_unknown_error_type_is_never_named_raw_in_the_reason() -> None:
    assert runtime_reason(ConnectionResetError("reset")) == runtime_reason(
        OSError("io")
    )
    assert "Error" not in runtime_reason(ValueError("bad"))


def test_a_runtime_without_an_audit_count_has_an_english_reason(tmp_path: Path) -> None:
    _pointer(tmp_path, {"version": 4, "generation": "generation-ff01"})
    facts = store_facts(tmp_path, runtime=lambda operation, payload: {"valid": True})
    assert facts.audit_records is None
    assert facts.reason in EN


def test_recent_sessions_carry_the_ticket_titles_known_so_far() -> None:
    view = LedgerView(
        batches=[
            BatchSummary("b-2", "#2", "active", "2026-11-02"),
            BatchSummary("b-1", "#1", "completed", "2026-11-01"),
        ]
    )
    sessions = recent_sessions(view, {"#2": "Ранний сбой worker"})
    assert [session.title for session in sessions] == ["Ранний сбой worker", ""]


def test_active_workers_count_the_launched_and_running_dispatches() -> None:
    from harness.console.backend.infrastructure.home_facts import active_workers

    view = LedgerView(
        stages=[
            StageEntry("d-1", "b-1", "#1", "developer", "working", "t1"),
            StageEntry("d-2", "b-1", "#1", "qa", "dispatched", "t2"),
            StageEntry("d-3", "b-2", "#2", "architect", "reported", "t3"),
            StageEntry("d-4", "b-2", "#2", "developer", "failed", "t4"),
        ]
    )
    assert active_workers(view) == 2
    assert active_workers(LedgerView()) == 0


def _token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, mtime: float | None
) -> None:
    from harness.console.backend.infrastructure import home_facts
    from harness.orchestration.runtime_client import RuntimePaths

    token = tmp_path / "runtime" / "id.token"
    if mtime is not None:
        token.parent.mkdir()
        token.write_text("secret", encoding="utf-8")
        os.utime(token, (mtime, mtime))
    paths = RuntimePaths("id", token.parent, token.parent / "id.sock", token)
    monkeypatch.setattr(home_facts, "runtime_paths", lambda repo: paths)


STARTED = 1795602911.0  # 2026-11-25T10:35:11Z


def test_runtime_start_is_the_token_time_of_a_runtime_that_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.console.backend.infrastructure.home_facts import runtime_facts
    from harness.console.kernel.home_snapshot import RuntimeFacts

    _token(tmp_path, monkeypatch, mtime=STARTED)
    answered = StoreFacts("runtime-store", 4, "generation-1", 12)

    def must_not_call(operation: str, payload: dict[str, object]) -> dict[str, object]:
        raise AssertionError("the store facts already say the runtime answered")

    facts = runtime_facts(tmp_path, answered, runtime=must_not_call)
    assert facts == RuntimeFacts("2026-11-25T10:35:11+00:00")


def test_runtime_start_is_unknown_when_the_runtime_did_not_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.console.backend.infrastructure.home_facts import runtime_facts
    from harness.console.kernel.home_snapshot import RuntimeFacts

    _token(tmp_path, monkeypatch, mtime=STARTED)
    down = StoreFacts("runtime-store", 4, "g", None, reason="runtime не отвечает (x)")
    assert runtime_facts(tmp_path, down) == RuntimeFacts(None)
    assert runtime_facts(tmp_path, down, runtime_unavailable=True) == RuntimeFacts(None)

    def refused(operation: str, payload: dict[str, object]) -> dict[str, object]:
        raise RuntimeClientError(
            "runtime_unavailable", "no socket", remedy="", domain="x"
        )

    files = StoreFacts("file-ledger", 3, "g", 1)
    assert runtime_facts(tmp_path, files, runtime=refused) == RuntimeFacts(None)


def test_a_file_ledger_asks_the_runtime_status_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.console.backend.infrastructure.home_facts import runtime_facts

    _token(tmp_path, monkeypatch, mtime=STARTED)
    calls: list[str] = []

    def status(operation: str, payload: dict[str, object]) -> dict[str, object]:
        calls.append(operation)
        return {"state": "serving"}

    facts = runtime_facts(
        tmp_path, StoreFacts("file-ledger", 3, "g", 1), runtime=status
    )
    assert calls == ["status"] and facts.started_at == "2026-11-25T10:35:11+00:00"
    _token(tmp_path / "gone", monkeypatch, mtime=None)
    missing = runtime_facts(
        tmp_path, StoreFacts("file-ledger", 3, "g", 1), runtime=status
    )
    assert missing.started_at is None


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_ticket_titles_are_read_once_in_the_background_and_kept() -> None:
    from harness.console.backend.infrastructure.home_facts import (
        TITLE_TTL_SECONDS,
        TicketTitles,
    )

    reads: list[tuple[str, ...]] = []
    jobs: list[object] = []

    def read(repo: Path, refs: tuple[str, ...]) -> dict[str, str]:
        reads.append(refs)
        return {"#1": "Первый"}

    clock = _Clock()
    titles = TicketTitles(read, clock=clock, spawn=jobs.append)
    repo = Path("/work/project")

    titles.request(repo, ("#1", "#2"))
    # Nothing is known before the background read ends, and no second read starts meanwhile.
    assert titles.known(repo, ("#1", "#2")) == {}
    titles.request(repo, ("#1", "#2"))
    assert len(jobs) == 1
    jobs.pop()()  # type: ignore[operator]
    assert reads == [("#1", "#2")]
    assert titles.known(repo, ("#1", "#2")) == {"#1": "Первый"}

    # A fresh title is not read again; the ticket the tracker did not name is asked again later.
    clock.now = 61.0
    titles.request(repo, ("#1", "#2"))
    jobs.pop()()  # type: ignore[operator]
    assert reads[-1] == ("#2",)
    clock.now = TITLE_TTL_SECONDS + 1
    titles.request(repo, ("#1",))
    assert len(jobs) == 1


def test_an_unavailable_tracker_leaves_the_titles_unknown_and_retries_later() -> None:
    from harness.console.backend.application.ports import TrackerUnavailable
    from harness.console.backend.infrastructure.home_facts import TicketTitles

    def read(repo: Path, refs: tuple[str, ...]) -> dict[str, str]:
        raise TrackerUnavailable("timeout", "gh did not answer in time")

    jobs: list[object] = []
    clock = _Clock()
    titles = TicketTitles(read, clock=clock, spawn=jobs.append)
    repo = Path("/work/project")
    titles.request(repo, ("#1",))
    jobs.pop()()  # type: ignore[operator]
    assert titles.known(repo, ("#1",)) == {}
    titles.request(repo, ("#1",))
    assert jobs == []
    clock.now = 61.0
    titles.request(repo, ("#1",))
    assert len(jobs) == 1


def test_collect_context_asks_for_the_session_titles_and_counts_the_workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.console.backend.infrastructure import home_facts

    view = LedgerView(
        batches=[BatchSummary("b-1", "#1", "active", "2026-11-01")],
        stages=[StageEntry("d-1", "b-1", "#1", "developer", "working", "t1")],
    )
    monkeypatch.setattr(home_facts, "load_ledger_view", lambda repo: view)
    monkeypatch.setattr(home_facts, "head_commit", lambda repo: None)
    monkeypatch.setattr(home_facts, "memory_status", lambda repo: None)
    monkeypatch.setattr(home_facts, "project_facts", lambda repo: None)
    monkeypatch.setattr(home_facts, "harness_install", lambda repo: None)
    monkeypatch.setattr(
        home_facts,
        "store_facts",
        lambda repo, **kwargs: StoreFacts("none", None, None, None),
    )
    monkeypatch.setattr(
        home_facts, "runtime_facts", lambda repo, store, **kwargs: RuntimeFacts(None)
    )
    titles = home_facts.TicketTitles(
        lambda repo, refs: {"#1": "Первый"}, spawn=lambda job: job()
    )

    context = home_facts.collect_context(tmp_path, titles=titles)

    assert [session.title for session in context.recent_sessions] == ["Первый"]
    assert context.active_workers == 1
    unreadable = home_facts.collect_context(
        tmp_path, runtime_unavailable=True, titles=titles
    )
    assert unreadable.recent_sessions == () and unreadable.active_workers is None
