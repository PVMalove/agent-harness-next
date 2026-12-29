"""The Review benchmark reads of the console server (ADR 0055): the runs with their reports, the
unique findings of one run and the comparison of two runs, which the server refuses unless both
runs measured the same corpus."""

from __future__ import annotations

import ast
import asyncio
import json
import sys
from pathlib import Path
from typing import cast

import pytest

from harness.console.backend.api.protocol.screens import respond
from harness.console.backend.application.screens import ScreenService
from harness.console.backend.domain.review_benchmark import compare_reports, compare_runs
from harness.console.backend.infrastructure.review_benchmark import (
    MAX_RUNS,
    ReviewBenchmarkFacts,
    collect_runs,
    read_findings,
)
from harness.json_types import JsonObject

from . import _review_benchmark as fixture
from ._review_benchmark import BASELINE, VARIANT, record, store

ROOT = Path(__file__).resolve().parents[2]
CONSOLE = ROOT / "harness" / "console"
ADAPTER = CONSOLE / "backend" / "infrastructure" / "review_benchmark.py"


def _runs(repo: Path) -> list[JsonObject]:
    return cast(list[JsonObject], collect_runs(repo)["runs"])


def _report(repo: Path, run_id: str) -> JsonObject:
    return cast(
        JsonObject, next(run["report"] for run in _runs(repo) if run["run_id"] == run_id)
    )


# -- the comparison ---------------------------------------------------------------------------


@pytest.mark.real_process
def test_two_runs_of_one_corpus_are_compared_by_their_medians(tmp_path: Path) -> None:
    proven = fixture.FINDINGS[("faulty", 1)][:1]
    store(tmp_path, record(findings={("faulty", 1): proven}))
    store(
        tmp_path,
        record(VARIANT, {("faulty", n): proven for n in (1, 2, 3)}, label="variant"),
    )

    found = compare_reports(_report(tmp_path, BASELINE), _report(tmp_path, VARIANT))

    assert (found["state"], found["reasons"], found["provisional"]) == ("comparable", [], False)
    # Two faulty cases per repeat: 1/2, 0/2, 0/2 against 1/2 in every repeat.
    assert found["metrics"]["recall"] == {
        "baseline": {"median": 0.0, "min": 0.0, "max": 0.5},
        "variant": {"median": 0.5, "min": 0.5, "max": 0.5},
        "delta": 0.5,
    }
    assert found["categories"]["boundary-condition"]["recall"]["delta"] == 1.0
    # No precision without a confirmed finding: no number, never a zero.
    assert found["categories"]["state-invariant"]["precision"]["delta"] is None
    assert found["macro_average"]["recall"] == {
        "baseline": {"value": 0.0, "categories": 2},
        "variant": {"value": 0.5, "categories": 2},
        "delta": 0.5,
    }
    assert found["usage"]["tokens"] == {"baseline": 14400, "variant": 14400, "delta": 0}


@pytest.mark.real_process
def test_another_corpus_version_is_refused_without_any_number(tmp_path: Path) -> None:
    store(tmp_path, record())
    store(tmp_path, record(VARIANT, corpus_version="1.1.0"))

    found = compare_reports(_report(tmp_path, BASELINE), _report(tmp_path, VARIANT))

    assert found["state"] == "refused"
    assert found["reasons"] == [
        {"field": "corpus_version", "baseline": "1.0.0", "variant": "1.1.0"}
    ]
    assert [found[key] for key in ("metrics", "categories", "macro_average", "usage")] == [
        None, None, None, None,
    ]


@pytest.mark.real_process
def test_an_open_dispute_or_an_incomplete_run_makes_the_comparison_provisional(
    tmp_path: Path,
) -> None:
    store(tmp_path, record(findings={}))
    store(tmp_path, record(VARIANT, {}, incomplete=[("faulty", 2)]))
    complete, incomplete = _report(tmp_path, BASELINE), _report(tmp_path, VARIANT)
    pending = {**complete, "adjudication": {**complete["adjudication"], "status": "pending"}}

    assert compare_reports(complete, complete)["provisional"] is False
    assert compare_reports(complete, incomplete)["provisional"] is True
    assert compare_reports(pending, complete)["provisional"] is True


@pytest.mark.real_process
def test_a_different_fingerprint_without_a_known_field_is_still_refused(tmp_path: Path) -> None:
    store(tmp_path, record())
    report = _report(tmp_path, BASELINE)

    found = compare_reports(report, {**report, "comparison_fingerprint": "f" * 64})

    assert found["state"] == "refused"
    assert [reason["field"] for reason in found["reasons"]] == ["comparison_fingerprint"]


@pytest.mark.real_process
def test_only_two_different_sound_runs_are_compared(tmp_path: Path) -> None:
    store(tmp_path, record())
    store(tmp_path, record(VARIANT))
    runs = {run["run_id"]: run for run in _runs(tmp_path)}
    baseline, variant = runs[BASELINE], runs[VARIANT]

    def fields(left: JsonObject, right: JsonObject) -> list[str]:
        found = compare_runs(left, right)
        assert found["state"] == "refused" and found["metrics"] is None
        return [reason["field"] for reason in found["reasons"]]

    assert compare_runs(baseline, variant)["state"] == "comparable"
    assert fields(baseline, baseline) == ["run_id"]
    assert fields(baseline, {**variant, "state": "stale"}) == ["run_state"]
    assert fields({**baseline, "state": "invalid", "report": None}, variant) == ["run_state"]


# -- the runs ---------------------------------------------------------------------------------


@pytest.mark.real_process
def test_the_runs_are_listed_newest_first_with_their_reports(tmp_path: Path) -> None:
    first = store(tmp_path, record())
    store(tmp_path, record(VARIANT))
    (first.parent / "notes").mkdir()

    found = collect_runs(tmp_path)

    assert (found["state"], found["reason"], found["hidden"]) == ("ready", "", 0)
    assert found["directory"] == str(first.parent)
    assert [(run["run_id"], run["state"], run["problem"]) for run in _runs(tmp_path)] == [
        (VARIANT, "ok", ""),
        (BASELINE, "ok", ""),
    ]
    stored = json.loads((first / "report.json").read_text(encoding="utf-8"))
    assert _report(tmp_path, BASELINE) == stored


@pytest.mark.real_process
def test_a_project_without_runs_is_ready_and_empty(tmp_path: Path) -> None:
    found = collect_runs(tmp_path)

    assert (found["state"], found["runs"], found["hidden"]) == ("ready", [], 0)


@pytest.mark.real_process
def test_only_the_newest_runs_are_served(tmp_path: Path) -> None:
    for number in range(MAX_RUNS + 2):
        store(tmp_path, record(f"20261228T090000Z-{number:08x}", {}))

    found = collect_runs(tmp_path)

    assert found["hidden"] == 2
    assert len(_runs(tmp_path)) == MAX_RUNS
    assert _runs(tmp_path)[0]["run_id"] == f"20261228T090000Z-{MAX_RUNS + 1:08x}"


@pytest.mark.real_process
def test_an_edited_report_makes_the_run_stale(tmp_path: Path) -> None:
    report = store(tmp_path, record(findings={})) / "report.json"
    text = report.read_text(encoding="utf-8")
    report.write_text(
        text.replace('"duration_ms": 18000', '"duration_ms": 1'), encoding="utf-8"
    )

    [run] = _runs(tmp_path)

    assert (run["state"], run["problem"]) == ("stale", "report-outdated")
    assert run["report"]["usage"]["duration_ms"] == 1


@pytest.mark.real_process
def test_decisions_of_another_run_and_a_renamed_directory_are_stale(tmp_path: Path) -> None:
    foreign = store(tmp_path, record())
    other = store(tmp_path, record(VARIANT))
    (other / "adjudications.json").write_bytes((foreign / "adjudications.json").read_bytes())
    foreign.rename(foreign.parent / "20261227T101500Z-ffffffff")

    by_id = {run["run_id"]: run for run in _runs(tmp_path)}

    assert by_id[VARIANT]["state"] == "stale"
    assert "another run" in by_id[VARIANT]["problem"]
    renamed = by_id["20261227T101500Z-ffffffff"]
    assert (renamed["state"], renamed["problem"]) == ("stale", "run-id-mismatch")


@pytest.mark.real_process
@pytest.mark.parametrize("name", ["run.json", "adjudications.json", "report.json"])
def test_one_broken_file_spoils_only_its_own_run(tmp_path: Path, name: str) -> None:
    store(tmp_path, record())
    broken = store(tmp_path, record(VARIANT))
    (broken / name).write_text("{", encoding="utf-8")

    by_id = {run["run_id"]: run for run in _runs(tmp_path)}

    assert (by_id[VARIANT]["state"], by_id[VARIANT]["report"]) == ("invalid", None)
    assert by_id[VARIANT]["problem"]
    assert by_id[BASELINE]["state"] == "ok"


@pytest.mark.real_process
def test_a_missing_file_makes_the_run_invalid(tmp_path: Path) -> None:
    (store(tmp_path, record()) / "report.json").unlink()

    [run] = _runs(tmp_path)

    assert (run["state"], run["report"]) == ("invalid", None)


def test_a_console_without_the_benchmark_package_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The release archive ships the console without `benchmarks/`."""
    for name in [name for name in sys.modules if name.split(".")[0] == "benchmarks"]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "benchmarks.review_benchmark", None)

    found = collect_runs(tmp_path)

    assert (found["state"], found["reason"]) == ("unavailable", "package-missing")
    assert (found["runs"], found["hidden"]) == ([], 0)


# -- the findings -----------------------------------------------------------------------------


@pytest.mark.real_process
def test_the_findings_of_a_run_are_unique_and_carry_what_a_human_needs(tmp_path: Path) -> None:
    directory = store(tmp_path, record())

    found = read_findings(tmp_path, BASELINE)

    assert found is not None
    stored = json.loads((directory / "report.json").read_text(encoding="utf-8"))
    assert found["adjudications_sha256"] == stored["adjudication"]["sha256"]
    assert (found["run_id"], found["corpus_version"], found["split"]) == (
        BASELINE, "1.0.0", "calibration",
    )
    by_id = {item["finding_id"]: item for item in found["findings"]}
    assert set(by_id) == {"f-proven", "f-disputed", "f-side"}
    assert (by_id["f-proven"]["machine_verdict"], by_id["f-proven"]["reason"]) == (
        "confirmed-TP", None,
    )
    assert by_id["f-proven"]["repro_results"]["faulty"]["outcome"] == "violated"
    assert by_id["f-disputed"] == {
        "finding_id": "f-disputed", "case_id": "py-001", "category": "boundary-condition",
        "language": "python", "version": "faulty", "repeat": 2, "file": "pagination.py",
        "symbol": "page_count", "line_start": 12, "line_end": 12,
        "invariant_id": fixture.INVARIANT, "summary": "Лишняя страница", "repro": None,
        "repro_results": None,
        "label": {
            "invariant_id": fixture.INVARIANT, "file": "pagination.py",
            "symbol": "page_count", "lines": [12, 12],
        },
        "reason": "repro-missing", "machine_verdict": None,
        "advice": {"verdict": "confirmed-TP", "rationale": "Дефект виден в коде"},
        "decision": None,
    }
    assert by_id["f-side"]["reason"] == "correct-version"


@pytest.mark.real_process
def test_an_unknown_run_has_no_findings(tmp_path: Path) -> None:
    assert read_findings(tmp_path, BASELINE) is None


# -- the protocol -----------------------------------------------------------------------------


class Reader:
    """Counts the reads of the runs."""

    def __init__(self) -> None:
        self.facts, self.reads = ReviewBenchmarkFacts(), 0

    def runs(self, repo: Path) -> JsonObject:
        self.reads += 1
        return self.facts.runs(repo)

    def findings(self, repo: Path, run_id: str) -> JsonObject | None:
        return self.facts.findings(repo, run_id)


def _screens(repo: Path, reader: Reader | None) -> ScreenService:
    return ScreenService(
        repo,
        ttl=60.0,
        clock=lambda: 0.0,
        ledger=lambda _r: None,  # type: ignore[arg-type]
        ledger_online=lambda _r: None,  # type: ignore[arg-type]
        lock=lambda _r: None,  # type: ignore[arg-type]
        recovery=None,  # type: ignore[arg-type]
        route=None,  # type: ignore[arg-type]
        review_benchmark=reader,
    )


async def _ask(screens: ScreenService, kind: str, **fields: object) -> JsonObject:
    reply = await respond(json.dumps({"id": 1, "type": kind, **fields}), screens)
    return cast(JsonObject, json.loads(reply))


async def _payload(screens: ScreenService, kind: str, **fields: object) -> JsonObject:
    """The whole paged JSON text of a reply."""
    reply = await _ask(screens, kind, **fields)
    assert reply["ok"] is True, reply
    text, done, offset = reply["text"], reply["done"], reply["next"]
    while not done:
        page = await _ask(
            screens, "snapshot.page", snapshot_id=reply["snapshot_id"], offset=offset
        )
        text, done, offset = text + page["text"], page["done"], page["next"]
    return cast(JsonObject, json.loads(text))


@pytest.mark.real_process
def test_the_three_requests_serve_the_runs_the_findings_and_the_comparison(
    tmp_path: Path,
) -> None:
    store(tmp_path, record())
    store(tmp_path, record(VARIANT, corpus_version="2.0.0"))
    reader = Reader()

    async def scenario() -> None:
        screens = _screens(tmp_path, reader)
        first = await _ask(screens, "review_benchmark.snapshot")
        assert (first["ok"], first["cached"]) == (True, False)
        runs = await _payload(screens, "review_benchmark.snapshot")
        assert [run["run_id"] for run in runs["runs"]] == [VARIANT, BASELINE]
        assert reader.reads == 1
        await _ask(screens, "review_benchmark.snapshot", force=True)
        assert reader.reads == 2

        findings = await _payload(screens, "review_benchmark.findings", run=BASELINE)
        assert len(findings["findings"]) == 3

        found = await _payload(
            screens, "review_benchmark.compare", baseline=BASELINE, variant=VARIANT
        )
        assert (found["state"], found["baseline"], found["variant"]) == (
            "refused", BASELINE, VARIANT,
        )
        assert reader.reads == 2

        # A decision changes a report: the next read sees the files again.
        screens.job_finished("review-benchmark-adjudicate")
        await _ask(screens, "review_benchmark.snapshot")
        assert reader.reads == 3

    asyncio.run(scenario())


@pytest.mark.real_process
def test_malformed_and_unknown_runs_are_refused(tmp_path: Path) -> None:
    store(tmp_path, record())
    screens = _screens(tmp_path, Reader())
    findings, compare = "review_benchmark.findings", "review_benchmark.compare"

    async def code(kind: str, **fields: object) -> object:
        reply = await _ask(screens, kind, **fields)
        assert reply["ok"] is False
        return reply["error"]["code"]

    async def scenario() -> None:
        for run in ("", "../qa-artifacts", "20261227T101500Z-0A1B2C3D", BASELINE + "\n", 7):
            assert await code(findings, run=run) == "bad_request"
            assert await code(compare, baseline=BASELINE, variant=run) == "bad_request"
        assert await code(findings) == "bad_request"
        assert await code(findings, run=BASELINE, path="/etc") == "bad_request"
        assert await code("review_benchmark.snapshot", run=BASELINE) == "bad_request"
        assert await code(findings, run=VARIANT) == "not_found"
        assert await code(compare, baseline=BASELINE, variant=VARIANT) == "not_found"

    asyncio.run(scenario())


def test_a_service_without_the_reader_has_no_benchmark(tmp_path: Path) -> None:
    reply = asyncio.run(_ask(_screens(tmp_path, None), "review_benchmark.snapshot"))

    assert reply["error"]["code"] == "not_found"


# -- the borders ------------------------------------------------------------------------------


def _benchmark_imports(tree: ast.AST) -> bool:
    return any(
        (isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "benchmarks")
        or (
            isinstance(node, ast.Import)
            and any(alias.name.split(".")[0] == "benchmarks" for alias in node.names)
        )
        for node in ast.walk(tree)
    )


def test_only_the_adapter_imports_the_benchmark_and_only_inside_functions() -> None:
    importers = [
        path
        for path in CONSOLE.rglob("*.py")
        if "node_modules" not in path.parts
        and _benchmark_imports(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert importers == [ADAPTER]
    module = ast.parse(ADAPTER.read_text(encoding="utf-8"))
    at_import = [
        node
        for node in module.body
        if not isinstance(node, ast.FunctionDef | ast.ClassDef)
        # A `TYPE_CHECKING` block never runs.
        and not (isinstance(node, ast.If) and ast.unparse(node.test) == "TYPE_CHECKING")
    ]
    assert not any(_benchmark_imports(node) for node in at_import)


def test_the_benchmark_modules_do_not_touch_the_release_evidence() -> None:
    sources = [
        path
        for path in CONSOLE.rglob("*")
        if path.suffix in {".py", ".ts", ".tsx"}
        and "node_modules" not in path.parts
        and "dist" not in path.parts
        and ("review_benchmark" in path.name or "eviewBenchmark" in str(path))
    ]
    assert len(sources) >= 2
    for path in sources:
        text = path.read_text(encoding="utf-8")
        assert "qa-artifacts" not in text and "stage-evidence" not in text, path
