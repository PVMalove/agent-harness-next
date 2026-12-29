"""The human decision on a Review benchmark finding (ADR 0055): the command writes
`adjudications.json`, scores the run again and refuses a decision made on an older file, on an
unknown finding or against the protocol, without touching either file."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest

from benchmarks.review_benchmark.adjudications import parse_adjudications
from harness.console.backend import composition
from harness.console.backend.domain.jobs import JobRejected
from harness.console.backend.infrastructure import review_benchmark_command
from harness.console.backend.infrastructure.review_benchmark import (
    adjudicate,
    collect_runs,
    read_findings,
)
from harness.console.kernel.catalog import (
    REVIEW_BENCHMARK_COMMANDS,
    Reversibility,
    process_argv,
)
from harness.console.kernel.protocol import MAX_REQUEST_BYTES
from harness.json_types import JsonObject

from ._review_benchmark import BASELINE, VARIANT, record, store

NOW = datetime(2026, 12, 28, 23, 30, tzinfo=UTC)
[ENTRY] = REVIEW_BENCHMARK_COMMANDS


def _expected(repo: Path) -> str:
    found = read_findings(repo, BASELINE)
    assert found is not None
    return str(found["adjudications_sha256"])


def _decide(
    repo: Path,
    finding: str = "f-disputed",
    verdict: str = "confirmed-TP",
    *,
    run: str = BASELINE,
    rationale: str = "Проверено вручную",
    expected: str | None = None,
) -> JsonObject:
    return adjudicate(
        repo,
        run=run,
        finding=finding,
        verdict=verdict,
        by="lotsmanova",
        rationale=rationale,
        expected=_expected(repo) if expected is None else expected,
        now=NOW,
    )


def _files(directory: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in directory.iterdir()}


def _run(repo: Path) -> JsonObject:
    [run] = collect_runs(repo)["runs"]
    return cast(JsonObject, run)


@pytest.mark.real_process
def test_a_decision_is_stored_and_the_report_is_scored_again(tmp_path: Path) -> None:
    directory = store(tmp_path, record())
    raw = (directory / "run.json").read_bytes()

    found = _decide(tmp_path)

    assert found == {
        "run_id": BASELINE, "finding_id": "f-disputed", "result": "changed", "reason": None,
        "message": "", "replaced": False, "adjudications_sha256": _expected(tmp_path),
    }
    [decision] = parse_adjudications(
        (directory / "adjudications.json").read_text(encoding="utf-8")
    ).decisions
    assert vars(decision) == {
        "finding_id": "f-disputed", "verdict": "confirmed-TP", "adjudicated_by": "lotsmanova",
        "adjudicated_at": "2026-12-28", "rationale": "Проверено вручную",
    }
    run = _run(tmp_path)
    assert run["state"] == "ok"
    assert run["report"]["generated_at"] == "2026-12-28T23:30:00+00:00"
    assert [item["finding_id"] for item in run["report"]["adjudication"]["open"]] == ["f-side"]
    assert run["report"]["findings"]["confirmed_tp"] == 2
    assert (directory / "run.json").read_bytes() == raw
    assert set(_files(directory)) == {"run.json", "adjudications.json", "report.json"}


@pytest.mark.real_process
def test_a_new_decision_replaces_the_old_one_and_the_machine_verdict(tmp_path: Path) -> None:
    store(tmp_path, record())
    _decide(tmp_path, "f-proven", "confirmed-FP")
    _decide(tmp_path, "f-side", "other-valid-finding")

    found = _decide(tmp_path, "f-proven", "other-valid-finding")

    assert (found["result"], found["replaced"]) == ("changed", True)
    served = read_findings(tmp_path, BASELINE)
    assert served is not None
    decisions = {
        item["finding_id"]: item["decision"] and item["decision"]["verdict"]
        for item in served["findings"]
    }
    assert decisions == {
        "f-proven": "other-valid-finding", "f-disputed": None, "f-side": "other-valid-finding",
    }
    assert _run(tmp_path)["report"]["findings"]["confirmed_tp"] == 0


@pytest.mark.real_process
def test_a_decision_made_on_an_older_file_is_refused(tmp_path: Path) -> None:
    directory = store(tmp_path, record())
    seen = _expected(tmp_path)
    _decide(tmp_path, "f-side", "confirmed-FP")
    before = _files(directory)

    found = _decide(tmp_path, expected=seen)

    assert (found["result"], found["reason"]) == ("refused", "stale")
    assert found["adjudications_sha256"] == _expected(tmp_path)
    assert _files(directory) == before


@pytest.mark.real_process
@pytest.mark.parametrize(
    ("finding", "verdict", "rationale"),
    [
        ("f-side", "confirmed-TP", "x"),
        ("f-unknown", "confirmed-FP", "x"),
        ("f-duplicate", "confirmed-FP", "x"),
        ("f-disputed", "maybe", "x"),
        ("f-disputed", "confirmed-FP", " "),
        ("f-disputed", "confirmed-FP", "half \ud800"),
    ],
    ids=["tp-on-correct", "unknown", "duplicate", "verdict", "no-rationale", "surrogate"],
)
def test_a_decision_against_the_protocol_changes_no_file(
    tmp_path: Path, finding: str, verdict: str, rationale: str
) -> None:
    directory = store(tmp_path, record())
    before = _files(directory)

    found = _decide(tmp_path, finding, verdict, rationale=rationale)

    assert (found["result"], found["reason"]) == ("refused", "invalid")
    assert found["message"]
    assert _files(directory) == before


@pytest.mark.real_process
def test_an_unknown_run_and_a_broken_file_are_refused(tmp_path: Path) -> None:
    directory = store(tmp_path, record())
    for run in (VARIANT, "../../qa"):
        found = _decide(tmp_path, run=run)
        assert (found["result"], found["reason"]) == ("refused", "not_found")
    expected = _expected(tmp_path)
    (directory / "adjudications.json").write_text("{", encoding="utf-8")

    found = _decide(tmp_path, expected=expected)

    assert (found["result"], found["reason"]) == ("refused", "invalid")
    assert (directory / "adjudications.json").read_text(encoding="utf-8") == "{"


@pytest.mark.real_process
def test_a_failed_report_write_leaves_a_stale_run_that_a_retry_repairs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = store(tmp_path, record())
    replace = os.replace

    def failing(source: Path, target: Path) -> None:
        if target.name == "report.json":
            raise OSError("disk full")
        replace(source, target)

    with monkeypatch.context() as patched:
        patched.setattr(os, "replace", failing)
        found = _decide(tmp_path)

    assert (found["result"], found["reason"]) == ("write_error", "write_failed")
    assert "disk full" in found["message"]
    assert set(_files(directory)) == {"run.json", "adjudications.json", "report.json"}
    assert _run(tmp_path)["state"] == "stale"

    assert _decide(tmp_path)["result"] == "changed"
    assert _run(tmp_path)["state"] == "ok"


# -- the command ------------------------------------------------------------------------------


def _values(repo: Path, **changed: str) -> dict[str, str]:
    return {
        "run": BASELINE, "finding": "f-disputed", "verdict": "confirmed-TP", "by": "lotsmanova",
        "rationale": "--repo=/etc", "expected": _expected(repo), **changed,
    }


def test_the_decision_is_a_reversible_mutation_no_menu_lists(tmp_path: Path) -> None:
    from harness.console.kernel.i18n_strings import EN

    assert ENTRY.key == "review-benchmark-adjudicate"
    assert ENTRY.reversibility is Reversibility.REVERSIBLE
    assert not ENTRY.read_only and not ENTRY.needs_confirmation
    assert ENTRY.inputs == ("run", "finding", "verdict", "by", "rationale", "expected")
    assert ENTRY.available(tmp_path) and ENTRY.title in EN
    source, function = ENTRY.function.split(":")
    assert Path(ENTRY.argv[2]).as_posix().endswith(source)
    assert getattr(review_benchmark_command, function) is review_benchmark_command.main
    service = composition.job_service(tmp_path)
    for section in ("harness", "diagnostics", "decisions", "configuration"):
        assert all(item["command_id"] != ENTRY.key for item in service.commands(section))
    with pytest.raises(JobRejected) as refused:
        service.start({"command_id": ENTRY.key, "values": {"run": BASELINE}})
    assert refused.value.code == "bad_request"


@pytest.mark.real_process
def test_the_catalog_command_decides_from_a_project_outside_the_harness(tmp_path: Path) -> None:
    """The job runs in the served project, where neither `harness` nor `benchmarks` exists."""
    store(tmp_path, record())

    def run(values: dict[str, str]) -> tuple[int, JsonObject]:
        done = subprocess.run(
            process_argv(ENTRY.cli_argv(tmp_path, values)),
            cwd=tmp_path,
            env={key: value for key, value in os.environ.items() if key != "PYTHONPATH"},
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        assert done.stdout, done.stderr
        return done.returncode, cast(JsonObject, json.loads(done.stdout.splitlines()[-1]))

    values = _values(tmp_path)
    code, found = run(values)
    assert (code, found["result"]) == (0, "changed")
    served = read_findings(tmp_path, BASELINE)
    assert served is not None
    decision = next(
        item["decision"] for item in served["findings"] if item["finding_id"] == "f-disputed"
    )
    # A text that looks like a flag stays a text.
    assert decision["rationale"] == "--repo=/etc"

    code, found = run(values)
    assert (code, found["result"], found["reason"]) == (3, "refused", "stale")


@pytest.mark.real_process
def test_the_job_of_the_server_refreshes_the_served_runs(tmp_path: Path) -> None:
    """The composed server: the job runs the command and its end drops the cached run list."""
    # The command journal of the server belongs to a Git project.
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    store(tmp_path, record())

    async def scenario() -> None:
        parts = composition.compose(tmp_path)
        before = json.loads((await parts.screens.review_benchmark()).text)
        assert len(before["runs"][0]["report"]["adjudication"]["open"]) == 2
        job = parts.jobs.start({"command_id": ENTRY.key, "values": _values(tmp_path)})
        assert job.mutating is True
        while job.phase == "running":
            await job.next_change.wait()
        assert (job.phase, job.returncode) == ("completed", 0)
        served = await parts.screens.review_benchmark()
        assert served.cached is False
        assert len(json.loads(served.text)["runs"][0]["report"]["adjudication"]["open"]) == 1
        await parts.jobs.close()

    asyncio.run(scenario())


def test_the_command_reports_a_missing_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in [name for name in sys.modules if name.split(".")[0] == "benchmarks"]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "benchmarks.review_benchmark", None)

    code = review_benchmark_command.main(
        [
            "--repo", str(tmp_path), f"--run={BASELINE}", "--finding=f", "--verdict=confirmed-FP",
            "--by=me", "--rationale=x", "--expected=" + "0" * 64,
        ]
    )

    found = json.loads(capsys.readouterr().out)
    assert (code, found["result"], found["reason"]) == (3, "refused", "unavailable")


def test_the_longest_decision_fits_one_request() -> None:
    """The form allows 64 characters of a name and 1000 of a rationale; both may be Cyrillic."""
    frame = {
        "id": 2**31, "type": "job.start", "command_id": ENTRY.key, "client": "web",
        "values": {
            "run": BASELINE, "finding": "f" * 16, "verdict": "other-valid-finding",
            "by": "Ж" * 64, "rationale": "Ж" * 1000, "expected": "0" * 64,
        },
    }

    assert len(json.dumps(frame, ensure_ascii=False).encode("utf-8")) < MAX_REQUEST_BYTES
