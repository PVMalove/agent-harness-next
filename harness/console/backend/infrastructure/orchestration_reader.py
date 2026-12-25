"""The orchestration source of the console events: the project's file ledger, or the runtime
store in the runtime-store epoch. The console only reads it."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from harness.orchestration.core.constants import STATE_REL
from harness.orchestration.core.state_view import read_with_batches
from harness.orchestration.ledger.lifecycle import (
    POINTER_NAME,
    JsonObject,
    LifecycleLedger,
)
from harness.orchestration.ledger.repository import open_state_repository
from harness.orchestration.workflow import release_gate

from ...kernel.json_fields import text
from ..application.ports import SourceUnavailable
from ..domain.events import BatchFacts, Observation
from . import bugfix_facts

STORE_READ_TIMEOUT_SECONDS = 2
# Read whole beside every batch; the batches themselves are read by path through their plans, since
# the whole collection of a long-lived project outgrows one runtime frame.
_STORE_COLLECTIONS = ("dispatch-status", "qa-lane")

# ``state.read`` of the runtime store: the records by path and the store revision.
type StoreFetch = Callable[
    [Sequence[str], Sequence[str]], tuple[Mapping[str, object], int | None]
]


def _list_records(directory: Path) -> list[Path]:
    try:
        return sorted(
            entry for entry in directory.iterdir() if entry.name.endswith(".json")
        )
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise SourceUnavailable(
            "unreadable", f"{directory.name}: {type(exc).__name__}"
        ) from exc


def _observation(
    store: str,
    batches: Mapping[str, JsonObject],
    statuses: Mapping[str, JsonObject],
    attempts: Mapping[str, JsonObject],
    outcome: Callable[[str], str | None],
) -> Observation:
    """The observation of one poll from the batch, dispatch-status and qa-lane attempt records;
    ``outcome`` reads the outcome of a reported QA dispatch."""
    facts: dict[str, BatchFacts] = {}
    for record in batches.values():
        batch_id = record.get("batch_id")
        if not isinstance(batch_id, str) or not batch_id:
            continue
        entries = record.get("dispatches")
        decisions = record.get("coordinator_decisions")
        auto = record.get("auto_decisions")
        stop = record.get("auto_stop")
        dispatch_decisions: dict[str, str] = {}
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            dispatch_id = text(entry.get("dispatch_id"))
            if not dispatch_id:
                continue
            raw_decision = entry.get("decision")
            value = (
                text(raw_decision.get("decision"))
                if isinstance(raw_decision, dict)
                else text(raw_decision)
            )
            if value:
                dispatch_decisions[dispatch_id] = value
        facts[batch_id] = BatchFacts(
            ticket=text(record.get("ticket")),
            state=text(record.get("state")),
            branch=text(record.get("branch")),
            created_at=text(record.get("created_at")),
            dispatches=tuple(
                (
                    text(entry.get("dispatch_id")),
                    text(entry.get("role")),
                    text(entry.get("state")),
                )
                for entry in (entries if isinstance(entries, list) else [])
                if isinstance(entry, dict) and text(entry.get("dispatch_id"))
            ),
            decisions=tuple(
                entry
                for entry in (decisions if isinstance(decisions, list) else [])
                if isinstance(entry, dict)
            ),
            auto_decisions=tuple(
                entry
                for entry in (auto if isinstance(auto, list) else [])
                if isinstance(entry, dict)
            ),
            auto_stop=stop if isinstance(stop, dict) else None,
            dispatch_decisions=dispatch_decisions,
        )
    dispatch_states = {
        text(record.get("dispatch_id")): text(record.get("state"))
        for record in statuses.values()
        if text(record.get("dispatch_id"))
    }
    qa_outcomes: dict[str, str] = {}
    for batch in facts.values():
        for dispatch_id, role, entry_state in batch.dispatches:
            state = dispatch_states.get(dispatch_id) or entry_state
            if role == "qa" and state == "reported":
                found = outcome(dispatch_id)
                if found is not None:
                    qa_outcomes[dispatch_id] = found
    return Observation(store, facts, dispatch_states, qa_outcomes, dict(attempts))


class ProjectReader:
    """Reads the project's orchestration state. Unchanged files are not read again: a record is
    cached by its file signature, and a record that cannot be read keeps its last value."""

    def __init__(self, repo: Path, *, store_fetch: StoreFetch | None = None) -> None:
        self.repo = repo
        self._store_fetch = store_fetch or self._runtime_fetch
        self._records: dict[Path, tuple[tuple[int, int, int], JsonObject]] = {}
        self._outcomes: dict[str, str] = {}
        self._store_revision: int | None = None
        self._store_view: Observation | None = None

    def _runtime_fetch(
        self, collections: Sequence[str], paths: Sequence[str]
    ) -> tuple[Mapping[str, object], int | None]:
        """``state.read`` of the runtime; the console never starts the runtime itself."""
        from harness.orchestration.runtime_client import (
            RuntimeClient,
            RuntimeClientError,
            read_state,
        )

        try:
            read = read_state(
                RuntimeClient(self.repo),
                {"collections": list(collections), "paths": list(paths)},
                operation_id=f"console.events-{uuid.uuid4().hex}",
                timeout_seconds=STORE_READ_TIMEOUT_SECONDS,
            )
        except RuntimeClientError as exc:
            reason = (
                "runtime_unavailable"
                if exc.code == "runtime_unavailable"
                else "unreadable"
            )
            raise SourceUnavailable(
                reason, f"The runtime store did not answer state.read ({exc.code})."
            ) from exc
        return read.records, read.revision

    def _read_store(self) -> Observation:
        """One probe of the store revision; the collections are read only when it moved."""
        _, revision = self._store_fetch([], [])
        if (
            self._store_view is not None
            and revision is not None
            and revision == self._store_revision
        ):
            return self._store_view
        revisions: list[int | None] = []

        def read(
            collections: Sequence[str], paths: Sequence[str]
        ) -> Mapping[str, object]:
            found, at = self._store_fetch(collections, paths)
            revisions.append(at)
            return found

        records = read_with_batches(read, _STORE_COLLECTIONS)
        # The revision of the first read: a batch that changed after it moves the store on, and
        # the next probe reads again.
        read_revision = revisions[0]

        def section(prefix: str) -> dict[str, JsonObject]:
            return {
                path: record
                for path, record in records.items()
                if path.startswith(prefix) and isinstance(record, dict)
            }

        def outcome(dispatch_id: str) -> str | None:
            if dispatch_id not in self._outcomes:
                path = f"reports/{dispatch_id}.json"
                report = self._store_fetch([], [path])[0].get(path)
                if not isinstance(report, dict):
                    return None
                self._outcomes[dispatch_id] = text(report.get("outcome"), "unknown")
            return self._outcomes[dispatch_id]

        observation = _observation(
            "runtime-store",
            section("batches/"),
            section("dispatch-status/"),
            section("qa-lane/attempts/"),
            outcome,
        )
        self._store_revision = read_revision if read_revision is not None else revision
        self._store_view = observation
        return observation

    def _directory(self, directory: Path) -> dict[str, JsonObject]:
        found: dict[str, JsonObject] = {}
        for path in _list_records(directory):
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            signature = (info.st_ino, info.st_mtime_ns, info.st_size)
            cached = self._records.get(path)
            if cached is not None and cached[0] == signature:
                found[path.name] = cached[1]
                continue
            record = LifecycleLedger.read_record_lenient(path)
            if record is not None:
                self._records[path] = (signature, record)
                found[path.name] = record
            elif cached is not None:
                # A record that is being rewritten keeps its last readable value.
                found[path.name] = cached[1]
        return found

    def _outcome(self, root: Path, dispatch_id: str) -> str | None:
        if dispatch_id not in self._outcomes:
            report = LifecycleLedger.read_record_lenient(
                root / "reports" / f"{dispatch_id}.json"
            )
            if report is None:
                return None
            # A report is immutable, so its outcome is read once.
            self._outcomes[dispatch_id] = text(report.get("outcome"), "unknown")
        return self._outcomes[dispatch_id]

    def _records_root(self) -> Path | None:
        """The file-ledger records root, or ``None`` in the runtime-store epoch."""
        state = self.repo / STATE_REL
        if not state.is_dir():
            raise SourceUnavailable(
                "missing", "The project has no orchestration ledger."
            )
        if open_state_repository(state).is_runtime_store:
            return None
        root = LifecycleLedger(state).records_root_lenient()
        if root is None:
            if not (state / POINTER_NAME).exists():
                raise SourceUnavailable(
                    "missing", "The project has no orchestration ledger."
                )
            raise SourceUnavailable(
                "unreadable", "The ledger pointer or its generation is not readable."
            )
        return root

    def bugfix(self) -> JsonObject:
        """The console view of every bugfix batch, newest first: ``{"batches", "unavailable"}``.
        An ordinary batch is left out; an unreadable source gives no batches and its reason."""
        try:
            root = self._records_root()
            if root is None:
                batches = [
                    record
                    for path, record in read_with_batches(
                        lambda collections, paths: self._store_fetch(
                            collections, paths
                        )[0]
                    ).items()
                    if path.startswith("batches/") and isinstance(record, dict)
                ]

                def fetch(paths: Sequence[str]) -> dict[str, JsonObject]:
                    if not paths:
                        return {}
                    found = self._store_fetch([], list(paths))[0]
                    return {
                        path: record
                        for path, record in found.items()
                        if isinstance(record, dict)
                    }
            else:
                batches = list(self._directory(root / "batches").values())

                def fetch(paths: Sequence[str]) -> dict[str, JsonObject]:
                    found: dict[str, JsonObject] = {}
                    for path in paths:
                        record = LifecycleLedger.read_record_lenient(root / path)
                        if record is not None:
                            found[path] = record
                    return found

            bugfixes = sorted(
                (batch for batch in batches if bugfix_facts.is_bugfix(batch)),
                key=lambda batch: text(batch.get("created_at")),
                reverse=True,
            )
            records = fetch(
                [path for batch in bugfixes for path in bugfix_facts.paths_for(batch)]
            )
            records.update(
                fetch(
                    [
                        path
                        for batch in bugfixes
                        if (path := bugfix_facts.pair_path(batch, records)) is not None
                    ]
                )
            )
        except SourceUnavailable as exc:
            return {"batches": [], "unavailable": exc.message}
        views = [
            bugfix_facts.bugfix_batch(
                batch, records, release_gate.required_selection(self.repo, batch)
            )
            for batch in bugfixes
        ]
        return {
            "batches": [view for view in views if view is not None],
            "unavailable": "",
        }

    def read(self) -> Observation:
        root = self._records_root()
        if root is None:
            return self._read_store()
        return _observation(
            "ledger",
            self._directory(root / "batches"),
            self._directory(root / "dispatch-status"),
            {
                f"qa-lane/attempts/{name}": record
                for name, record in self._directory(
                    root / "qa-lane" / "attempts"
                ).items()
            },
            lambda dispatch_id: self._outcome(root, dispatch_id),
        )
