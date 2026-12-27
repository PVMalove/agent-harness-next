"""The console reader shows a bugfix batch: its kind, stage, red test on base and on candidate,
target, the pair selection and the release gate of a hotfix (#1543, ADR 0052). The console only
reads the ledger."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from harness.console.backend.infrastructure.orchestration_reader import ProjectReader
from harness.orchestration.core.constants import STATE_REL
from harness.orchestration.ledger.lifecycle import STORE_LEDGER_VERSION, JsonObject
from harness.orchestration.workflow.release_gate import pair_id

BASE = "a" * 40
CANDIDATE = "c" * 40
TREE = "e" * 40
TEST_ID = "tests/test_parser.py::test_empty_line"


def _bugfix_batch(
    batch_id: str = "batch-hotfix",
    *,
    target: str = "release/1.4",
    stage: str = "release-gate",
    qa_state: str = "reported",
    rewound: bool = False,
) -> dict[str, object]:
    dispatches: list[dict[str, object]] = [
        {
            "dispatch_id": f"{batch_id}-diag",
            "role": "diagnostician",
            "state": "reported",
            "decision": {"decision": "accept"},
        },
        {
            "dispatch_id": f"{batch_id}-dev",
            "role": "developer",
            "state": "reported",
            "decision": {"decision": "accept"},
        },
        {
            "dispatch_id": f"{batch_id}-qa",
            "role": "qa",
            "state": qa_state,
            **({"decision": {"decision": "accept"}} if qa_state == "reported" else {}),
        },
    ]
    events: list[dict[str, object]] = []
    if rewound:
        dispatches.append(
            {
                "dispatch_id": f"{batch_id}-diag2",
                "role": "diagnostician",
                "state": "working",
            }
        )
        events.append(
            {
                "evidence": {
                    "superseded_dispatches": [
                        f"{batch_id}-diag",
                        f"{batch_id}-dev",
                        f"{batch_id}-qa",
                    ]
                }
            }
        )
    return {
        "batch_id": batch_id,
        "ticket": "#77",
        "state": "active",
        "created_at": "2026-12-20T10:00:00+00:00",
        "branch": "feature/issue-77-x",
        "base_commit": BASE,
        "kind": "bugfix",
        "bugfix": {"qa_scope": "ticket-impact", "target": target},
        "bugfix_stage": stage,
        "dispatches": dispatches,
        "recovery_events": events,
        "red_test_checks": [
            {
                "dispatch_id": f"{batch_id}-diag",
                "report_sha256": "f" * 64,
                "commit_sha": "b" * 40,
                "base_commit": BASE,
                "test_id": TEST_ID,
                "result": "red",
                "exit_code": 1,
                "checked_at": "2026-12-20T10:05:00+00:00",
                "evidence": "1 failed",
            }
        ],
    }


def _ordinary_batch() -> dict[str, object]:
    return {
        "batch_id": "batch-plain",
        "ticket": "#78",
        "state": "active",
        "created_at": "2026-12-20T09:00:00+00:00",
        "branch": "feature/issue-78-y",
        "base_commit": BASE,
        "dispatches": [],
    }


class Store:
    """``state.read`` over records by path and collection."""

    def __init__(
        self,
        *batches: dict[str, object],
        qa_report: bool = True,
        nodeids: Sequence[str] = ("tests/test_parser.py", "tests/test_other.py"),
    ) -> None:
        self.records: dict[str, object] = {}
        for batch in batches:
            batch_id = str(batch["batch_id"])
            self.records[f"batches/{batch_id}.json"] = batch
            self.records[f"plans/{batch_id}.json"] = {"batch_id": batch_id}
            self.records[f"dispatches/{batch_id}-qa.json"] = {
                "dispatch_id": f"{batch_id}-qa",
                "state": "reported",
                "candidate_commit": CANDIDATE,
                "verification_plan": {
                    "stages": [
                        {"kind": "lint", "selection": "full", "nodeids": []},
                        {
                            "kind": "pytest",
                            "selection": "ticket-impact",
                            "nodeids": list(nodeids),
                        },
                    ]
                },
            }
            if qa_report:
                self.records[f"reports/{batch_id}-qa.json"] = {"outcome": "completed"}
        pair = pair_id(CANDIDATE, BASE)
        self.records[f"reports/integration-pair/{pair}.json"] = {
            "pair_id": pair,
            "contract": 2,
            "candidate_sha": CANDIDATE,
            "target_sha": BASE,
            "candidate_tree_sha": TREE,
            "selection": "ticket-impact",
        }
        self.calls: list[tuple[list[str], list[str]]] = []

    def __call__(
        self, collections: Sequence[str], paths: Sequence[str]
    ) -> tuple[Mapping[str, object], int | None]:
        self.calls.append((list(collections), list(paths)))
        found = {
            path: record
            for path, record in self.records.items()
            if path in paths or path.split("/", 1)[0] in collections
        }
        return found, 3


def _store_epoch(repo: Path) -> None:
    state = repo / STATE_REL
    state.mkdir(parents=True)
    (state / "ledger.json").write_text(
        json.dumps({"version": STORE_LEDGER_VERSION}), encoding="utf-8"
    )


def _batches(found: JsonObject) -> list[JsonObject]:
    batches = found["batches"]
    assert isinstance(batches, list)
    return [batch for batch in batches if isinstance(batch, dict)]


def _bugfix(repo: Path, store: Store) -> JsonObject:
    _store_epoch(repo)
    return ProjectReader(repo, store_fetch=store).bugfix()


def _one(repo: Path, store: Store) -> JsonObject:
    [batch] = _batches(_bugfix(repo, store))
    return batch


def _at(value: object, *keys: str) -> object:
    for key in keys:
        assert isinstance(value, dict)
        value = value[key]
    return value


def test_bugfix_reader_returns_kind_stage_red_test_target_and_pair(
    tmp_path: Path,
) -> None:
    found = _bugfix(tmp_path, Store(_bugfix_batch()))

    assert found["unavailable"] == ""
    [batch] = _batches(found)
    assert batch == {
        "batch_id": "batch-hotfix",
        "stage": "release-gate",
        "stages": [
            "diagnose",
            "confirm-cause",
            "developer",
            "code-review",
            "changelog",
            "qa",
            "publish",
            "release-gate",
        ],
        "target": "release/1.4",
        "hotfix": True,
        "qa_scope": "ticket-impact",
        "red_test": {
            "test_id": TEST_ID,
            "base": {
                "result": "red",
                "commit": "b" * 40,
                "base_commit": BASE,
                "checked_at": "2026-12-20T10:05:00+00:00",
            },
            "candidate": {
                "result": "green",
                "commit": CANDIDATE,
                "qa_dispatch_id": "batch-hotfix-qa",
            },
        },
        "pair": {
            "required": "ticket-impact",
            "recorded": {
                "candidate_sha": CANDIDATE,
                "target_sha": BASE,
                "selection": "ticket-impact",
            },
        },
        "release_gate": "pair-recorded",
    }


def test_bugfix_reader_skips_an_ordinary_batch(tmp_path: Path) -> None:
    found = _bugfix(tmp_path, Store(_ordinary_batch(), _bugfix_batch()))

    assert [batch["batch_id"] for batch in _batches(found)] == ["batch-hotfix"]


def test_bugfix_bug_target_has_no_release_gate(tmp_path: Path) -> None:
    batch = _bugfix_batch(target="integration/core", stage="publish")

    found = _one(tmp_path, Store(batch))

    assert found["hotfix"] is False
    stages = found["stages"]
    assert isinstance(stages, list) and stages[-1] == "publish"
    assert found["release_gate"] == "not-applicable"


def test_bugfix_hotfix_before_release_gate_is_waiting(tmp_path: Path) -> None:
    found = _one(tmp_path, Store(_bugfix_batch(stage="qa")))

    assert found["release_gate"] == "waiting"


def test_bugfix_qa_without_report_is_pending(tmp_path: Path) -> None:
    store = Store(_bugfix_batch(stage="qa", qa_state="working"), qa_report=False)

    found = _one(tmp_path, store)

    assert _at(found, "red_test", "candidate", "result") == "pending"
    assert _at(found, "pair", "recorded") is None


def test_bugfix_rewind_to_diagnose_hides_the_old_red_test(tmp_path: Path) -> None:
    found = _one(tmp_path, Store(_bugfix_batch(stage="diagnose", rewound=True)))

    assert _at(found, "red_test", "base") is None
    assert _at(found, "red_test", "candidate") is None


def test_bugfix_qa_that_did_not_select_the_red_test(tmp_path: Path) -> None:
    store = Store(_bugfix_batch(), nodeids=["tests/test_other.py"])

    found = _one(tmp_path, store)

    assert _at(found, "red_test", "candidate", "result") == "not-selected"


def test_bugfix_failed_qa_that_selected_the_red_test(tmp_path: Path) -> None:
    store = Store(_bugfix_batch())
    store.records["reports/batch-hotfix-qa.json"] = {"outcome": "failed"}

    found = _one(tmp_path, store)

    assert _at(found, "red_test", "candidate", "result") == "failed"


def test_bugfix_hotfix_without_pair_awaits_it(tmp_path: Path) -> None:
    store = Store(_bugfix_batch())
    store.records = {
        path: record
        for path, record in store.records.items()
        if not path.startswith("reports/integration-pair/")
    }

    found = _one(tmp_path, store)

    assert _at(found, "pair", "recorded") is None
    assert found["release_gate"] == "awaiting-pair"


def test_bugfix_malformed_pair_record_is_not_shown(tmp_path: Path) -> None:
    store = Store(_bugfix_batch())
    path = f"reports/integration-pair/{pair_id(CANDIDATE, BASE)}.json"
    store.records[path] = {"contract": 2, "selection": "ticket-impact"}

    found = _one(tmp_path, store)

    assert _at(found, "pair", "recorded") is None
    assert found["release_gate"] == "awaiting-pair"


def test_bugfix_reader_reads_the_file_ledger(tmp_path: Path) -> None:
    from tests.orchestration.legacy_state import seed_file_ledger

    state = tmp_path / STATE_REL
    state.mkdir(parents=True)
    root = seed_file_ledger(state).records_root()
    store = Store(_bugfix_batch())
    for path, record in store.records.items():
        if path.startswith("plans/"):
            continue
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(record), encoding="utf-8")

    [batch] = _batches(ProjectReader(tmp_path).bugfix())

    assert batch["release_gate"] == "pair-recorded"
    assert _at(batch, "red_test", "candidate", "result") == "green"


def test_bugfix_reader_reports_an_unavailable_store(tmp_path: Path) -> None:
    from harness.console.backend.application.ports import SourceUnavailable

    def refuse(
        _collections: Sequence[str], _paths: Sequence[str]
    ) -> tuple[Mapping[str, object], int | None]:
        raise SourceUnavailable("runtime_unavailable", "no runtime")

    _store_epoch(tmp_path)
    found = ProjectReader(tmp_path, store_fetch=refuse).bugfix()

    assert found["batches"] == []
    assert found["unavailable"]


def test_bugfix_view_is_cached_and_dropped_on_orchestration_change() -> None:
    import asyncio

    from ._screen_facts import Facts, service

    facts = Facts()
    screens = service(facts)

    async def scenario() -> None:
        await screens.orchestration()
        await screens.orchestration()
        assert facts.calls["bugfix"] == 1
        screens.orchestration_changed()
        await screens.orchestration()
        assert facts.calls["bugfix"] == 2

    asyncio.run(scenario())
