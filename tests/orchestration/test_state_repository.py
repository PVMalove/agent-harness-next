"""Unit and architectural boundary tests for StateRepository, UnitOfWork, and _read_object."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.orchestration.core import state_view
from harness.orchestration.core.utils import (
    CoordinatorError,
    RecordCorruptError,
    RecordNotFoundError,
    _read_object,
)
from harness.orchestration.ledger import (
    BatchRecord,
    BatchStateMachine,
    FileStateRepository,
    LedgerLock,
    LedgerMigrator,
    LedgerStorage,
    RuntimeStateRepository,
    open_state_repository,
    read_state_record,
)
from harness.orchestration.ledger.ledger_ops import (
    load_batch_record,
    load_dispatch_record,
    load_dispatch_status_record,
    load_plan_record,
)
from tests.orchestration.legacy_state import seed_file_ledger

HARNESS_ROOT = Path(__file__).resolve().parents[2] / "harness"


def test_open_state_repository_selects_backend_by_pointer_version(
    tmp_path: Path,
) -> None:
    state = tmp_path / "state"
    state.mkdir()
    assert isinstance(open_state_repository(state), FileStateRepository)
    assert not open_state_repository(state).is_runtime_store

    (state / "ledger.json").write_text(json.dumps({"version": 4}), encoding="utf-8")
    repo = open_state_repository(state)
    assert isinstance(repo, RuntimeStateRepository)
    assert repo.is_runtime_store
    assert repo.capabilities.supports_holds
    assert not repo.capabilities.supports_file_ledger_admin


def test_read_object_is_pure_disk_reader_and_raises_typed_domain_errors(
    tmp_path: Path,
) -> None:
    state = tmp_path / "state"
    state.mkdir()
    (state / "ledger.json").write_text(json.dumps({"version": 4}), encoding="utf-8")
    # Create a regular file named runtime.db so any disk read below it fails cleanly.
    (state / "runtime.db").write_bytes(b"sqlite")

    def _fetch(
        _collections: object,
        paths: object,
        _revision: object = None,
        _filter: object = None,
    ) -> tuple[dict[str, dict[str, object]], int | None, dict[str, int]]:
        all_records: dict[str, dict[str, object]] = {
            "batches/batch-1.json": {"batch_id": "batch-1", "state": "planned"}
        }
        requested = list(paths) if isinstance(paths, (list, tuple)) else []
        records = {
            k: v for k, v in all_records.items() if not requested or k in requested
        }
        return (records, 1, {k: 1 for k in records})

    view = state_view.StateView(state, _fetch)
    virtual_batch = view.virtual_root / "batches" / "batch-1.json"

    with state_view.bind(view):
        # _read_object must NOT intercept virtual paths through ContextVar.
        with pytest.raises(RecordNotFoundError):
            _read_object(virtual_batch, "batch record")
        # StateRepository reads the virtual path explicitly.
        record = read_state_record(state, virtual_batch, "batch record")
        assert record["batch_id"] == "batch-1"
        # Missing record raises typed RecordNotFoundError (subclass of CoordinatorError).
        with pytest.raises(RecordNotFoundError):
            open_state_repository(state).read_record("batches/missing.json", "batch")

    missing_file = tmp_path / "missing.json"
    with pytest.raises(RecordNotFoundError):
        _read_object(missing_file, "missing file")

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    with pytest.raises(RecordCorruptError):
        _read_object(bad_json, "bad json")

    non_object = tmp_path / "list.json"
    non_object.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(RecordCorruptError):
        _read_object(non_object, "list json")


def test_file_and_runtime_repository_capability_guards(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    file_repo = FileStateRepository(state)
    assert (
        file_repo.observe_execution(tmp_path, "dispatch-1", timeout_seconds=1.0) is None
    )
    assert file_repo.remove_worktree(tmp_path, tmp_path / "wt") is False
    with pytest.raises(CoordinatorError, match="runtime only"):
        file_repo.require_runtime("runtime only", remedy="migrate")

    runtime_repo = RuntimeStateRepository(state)
    with pytest.raises(CoordinatorError, match="ledger migrate"):
        runtime_repo.refuse_in_runtime("migrate", remedy="use runtime")


def test_lifecycle_ledger_exposes_decomposed_collaborators_and_typed_loaders(
    tmp_path: Path,
) -> None:
    state = tmp_path / "state"
    ledger = seed_file_ledger(state)
    assert isinstance(ledger.lock_manager, LedgerLock)
    assert isinstance(ledger.storage, LedgerStorage)
    assert isinstance(ledger.migrator, LedgerMigrator)
    assert isinstance(ledger.state_machine, BatchStateMachine)

    batch_id = "batch-00000000-0000-4000-8000-000000000001"
    dispatch_id = "dispatch-00000000-0000-4000-8000-000000000001"
    with ledger.lock():
        from harness.orchestration.core.constants import BatchState, DispatchState
        from harness.orchestration.ledger import (
            DispatchRecord,
            DispatchStatusRecord,
            PlanRecord,
        )

        ledger.write_record(PlanRecord(batch_id=batch_id, extra={"ticket": "#1491"}))
        ledger.write_record(
            BatchRecord(
                batch_id=batch_id,
                state=BatchState.PLANNED,
                dispatches=[],
                coordinator_approval=None,
                extra={"ticket": "#1491"},
            )
        )
        ledger.write_record(
            DispatchRecord(
                dispatch_id=dispatch_id,
                batch_id=batch_id,
                state=DispatchState.APPROVED,
                coordinator_approval={
                    "approved_by": "dev",
                    "approved_at": "2026-12-15T00:00:00Z",
                },
            )
        )
        ledger.write_record(
            DispatchStatusRecord(dispatch_id=dispatch_id, state=DispatchState.APPROVED)
        )

    assert load_batch_record(state, batch_id).batch_id == batch_id
    assert load_plan_record(state, batch_id).batch_id == batch_id
    assert load_dispatch_record(state, dispatch_id).dispatch_id == dispatch_id
    assert load_dispatch_status_record(state, dispatch_id).dispatch_id == dispatch_id


def test_no_scattered_store_is_authority_outside_ledger_package() -> None:
    """Enforce Section 1 invariant: only harness/orchestration/ledger/ may inspect store_is_authority."""
    allowed_dir = (HARNESS_ROOT / "orchestration" / "ledger").resolve()
    offenders: list[str] = []
    for path in HARNESS_ROOT.rglob("*.py"):
        if path.resolve().is_relative_to(allowed_dir):
            continue
        text = path.read_text(encoding="utf-8")
        if "store_is_authority(" in text:
            offenders.append(path.relative_to(HARNESS_ROOT).as_posix())
    assert offenders == []


def test_runtime_state_repository_boundaries_and_error_translation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from collections.abc import Iterator
    from contextlib import contextmanager
    from types import SimpleNamespace
    from harness.orchestration.ledger import repository as repo_mod
    from harness.orchestration.ledger.lifecycle import (
        LedgerError,
        LedgerLockBusy,
        LedgerSandboxDenied,
    )
    from harness.orchestration.ledger.runtime_unit import (
        LedgerBusyError,
        SandboxDeniedError,
    )
    from harness.orchestration.runtime_client import RuntimeClientError

    repo = tmp_path / "repo"
    state = repo / ".harness/orchestration/state"
    state.mkdir(parents=True)
    rt = repo_mod.RuntimeStateRepository(state)

    # Reading outside an active runtime scope raises RecordNotFoundError / CoordinatorError.
    with pytest.raises(RecordNotFoundError):
        rt.read_record("batches/b1.json")
    with pytest.raises(CoordinatorError, match="read only from the runtime store"):
        rt.read_store_record("batches/b1.json")

    # Mismatched --state-dir raises CoordinatorError in read_scope.
    other_repo = tmp_path / "other"
    other_repo.mkdir()
    with pytest.raises(CoordinatorError, match="serves only the state directory"):
        with rt.read_scope(other_repo):
            pass

    # unit_of_work translates ledger lock/sandbox/base errors cleanly.
    for raised, expected in (
        (LedgerLockBusy("busy", remedy="retry"), LedgerBusyError),
        (LedgerSandboxDenied("denied", remedy="outside"), SandboxDeniedError),
        (LedgerError("corrupt", remedy="repair"), CoordinatorError),
    ):

        @contextmanager
        def _boom(_ledger: object, err: Exception = raised) -> Iterator[None]:
            raise err
            yield

        monkeypatch.setattr(repo_mod, "_store_unit", _boom)
        with pytest.raises(expected):
            with rt.unit_of_work():
                pass

    # read_named_records returns mapping on success and raises RuntimeError on client error.
    class _FakeClient:
        def __init__(self, _repo: Path) -> None:
            pass

        def call(self, op: str, **_kwargs: object) -> object:
            if op == "execution.observe":
                return SimpleNamespace(result={"execution": {"state": "running"}})
            if op == "worktree.remove":
                return SimpleNamespace(result={})
            raise AssertionError(op)

    def _ok_reader(_client: object, _req: object, **_kw: object) -> object:
        return SimpleNamespace(records={"a.json": {"x": 1}, "bad.json": "ignored"})

    assert rt.read_named_records(
        repo,
        ["a.json"],
        operation_prefix="test",
        unavailable_error="down",
        timeout_seconds=1.0,
        client_factory=_FakeClient,  # type: ignore[arg-type]
        state_reader=_ok_reader,  # type: ignore[arg-type]
    ) == {"a.json": {"x": 1}}

    def _fail_reader(_client: object, _req: object, **_kw: object) -> object:
        raise RuntimeClientError(
            "runtime_unavailable", "down", remedy="start", domain="infrastructure"
        )

    with pytest.raises(RuntimeError, match="down"):
        rt.read_named_records(
            repo,
            ["a.json"],
            operation_prefix="test",
            unavailable_error="down",
            timeout_seconds=1.0,
            client_factory=_FakeClient,  # type: ignore[arg-type]
            state_reader=_fail_reader,  # type: ignore[arg-type]
        )

    import harness.orchestration.runtime_client as rc_mod

    monkeypatch.setattr(rc_mod, "RuntimeClient", _FakeClient)
    assert rt.observe_execution(repo, "d1", timeout_seconds=1.0) == {"state": "running"}
    assert rt.remove_worktree(repo, tmp_path / "wt") is True

    class _ErrClient:
        def __init__(self, code: str) -> None:
            self.code = code

        def __call__(self, _repo: Path) -> _ErrClient:
            return self

        def call(self, _op: str, **_kwargs: object) -> object:
            raise RuntimeClientError(
                self.code, "err", remedy="fix", domain="infrastructure"
            )

    monkeypatch.setattr(rc_mod, "RuntimeClient", _ErrClient("unknown_operation"))
    assert rt.observe_execution(repo, "d1", timeout_seconds=1.0) is None
    assert rt.remove_worktree(repo, tmp_path / "wt") is False

    monkeypatch.setattr(rc_mod, "RuntimeClient", _ErrClient("runtime_unavailable"))
    with pytest.raises(RuntimeClientError):
        rt.remove_worktree(repo, tmp_path / "wt")
