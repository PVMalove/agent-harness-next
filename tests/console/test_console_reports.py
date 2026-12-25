"""Unit tests of console logic; no application startup or external processes."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from harness.console.kernel import reports
from harness.console.kernel.reports import (
    BatchSummary,
    ReportEntry,
    StageEntry,
    batch_status,
    load_ledger_view,
    outcome_status,
    report_section_lines,
    stage_status,
)
from harness.orchestration.ledger.lifecycle import JsonObject


def test_stage_filters_combine_and_sort_unknown_times_last() -> None:
    from harness.console.kernel.reports import ReportEntry, StageEntry, select_stages

    report = ReportEntry(
        "dispatch-old",
        "batch-a",
        "#10",
        "developer",
        "completed",
        "2026-10-12T09:00:00Z",
        {},
    )
    stages = [
        StageEntry(
            "dispatch-unknown", "batch-b", "#20", "qa", "неизвестно", "bad date"
        ),
        StageEntry(
            "dispatch-live",
            "batch-a",
            "#10",
            "developer",
            "working",
            "2026-10-12T12:00:00+02:00",
        ),
        StageEntry(
            "dispatch-old",
            "batch-a",
            "#10",
            "developer",
            "reported",
            report.reported_at,
            report,
        ),
        StageEntry(
            "dispatch-tie",
            "batch-c",
            "#30",
            "architect",
            "dispatched",
            "2026-10-12T10:00:00Z",
        ),
    ]
    assert [entry.dispatch_id for entry in select_stages(stages)] == [
        "dispatch-live",
        "dispatch-tie",
        "dispatch-old",
        "dispatch-unknown",
    ]
    assert [entry.dispatch_id for entry in select_stages(stages, descending=False)] == [
        "dispatch-old",
        "dispatch-live",
        "dispatch-tie",
        "dispatch-unknown",
    ]
    assert [
        entry.dispatch_id
        for entry in select_stages(
            stages,
            ticket="10",
            role="Developer",
            state="working",
            completion="open",
            date="2026-10-12",
        )
    ] == ["dispatch-live"]
    assert [
        entry.dispatch_id
        for entry in select_stages(stages, outcome="completed", completion="finished")
    ] == ["dispatch-old"]
    assert select_stages(stages, state="working", outcome="completed") == []
    assert [
        entry.dispatch_id
        for entry in select_stages(stages, sort_by="role", descending=False)
    ] == ["dispatch-tie", "dispatch-live", "dispatch-old", "dispatch-unknown"]
    assert [
        entry.dispatch_id
        for entry in select_stages(stages, sort_by="state", descending=False)
    ] == ["dispatch-tie", "dispatch-old", "dispatch-live", "dispatch-unknown"]


def test_missing_ledger_is_reported_as_unavailable(tmp_path: Path) -> None:
    view = load_ledger_view(tmp_path)
    assert view.unavailable is not None
    assert view.reports == []
    assert view.batches == []


def _stage(state: str, outcome: str | None) -> StageEntry:
    report = (
        ReportEntry("dispatch-x", "batch-x", "#1", "developer", outcome, "", {})
        if outcome is not None
        else None
    )
    return StageEntry("dispatch-x", "batch-x", "#1", "developer", state, "", report)


def test_stage_status_is_a_symbol_and_a_label_for_every_known_outcome() -> None:
    cases = {
        ("reported", "completed"): "✔ отчёт получен · завершено",
        ("reported", "blocked"): "⚠ отчёт получен · заблокировано",
        ("reported", "failed"): "✖ отчёт получен · ошибка",
        ("working", None): "▶ в работе · отчёта ещё нет",
    }
    for (state, outcome), shown in cases.items():
        assert stage_status(_stage(state, outcome)).render("ru") == shown


def test_stage_status_is_shorter_on_a_narrow_terminal_and_follows_the_language() -> (
    None
):
    entry = _stage("reported", "completed")
    assert stage_status(entry, narrow=True).render("ru") == "✔ отчёт · завершено"
    assert stage_status(entry).render("en") == "✔ report received · completed"


def test_stage_status_shows_an_unknown_ledger_value_as_it_is() -> None:
    assert (
        stage_status(_stage("reported", "weird")).render("ru")
        == "⚠ отчёт получен · weird"
    )
    assert (
        stage_status(_stage("queued", None)).render("ru") == "⚠ queued · отчёта ещё нет"
    )


def test_batch_status_names_the_state_with_a_symbol_and_keeps_an_unknown_one() -> None:
    def batch(state: str) -> BatchSummary:
        return BatchSummary("batch-x", "#1", state, "")

    assert batch_status(batch("completed")).render("ru") == "✔ завершён"
    assert batch_status(batch("blocked")).render("ru") == "⚠ заблокирован"
    assert batch_status(batch("active")).render("en") == "▶ in progress"
    assert batch_status(batch("mystery")).render("ru") == "⚠ mystery"


def test_outcome_status_keeps_the_ledger_word_beside_its_symbol() -> None:
    assert outcome_status("completed").render("ru") == "✔ завершено"
    assert outcome_status("completed").render("en") == "✔ completed"
    assert outcome_status("blocked").render("ru") == "⚠ заблокировано"
    assert outcome_status("failed").render("ru") == "✖ ошибка"
    assert outcome_status("odd").render("ru") == "⚠ odd"


def test_report_review_axis_verdict_follows_the_recorded_severity_not_the_findings_count() -> (
    None
):
    info: JsonObject = {"severity": "info", "summary": "заметка", "evidence": "a.py:1"}
    review: JsonObject = {
        "candidate_commit": "c" * 40,
        "standards": {"severity": "clean", "findings": [info]},
        "spec": {"severity": "warning", "findings": []},
    }
    lines = dict(report_section_lines({"review": review}))["Review"]
    axes = {
        text.split(" · ")[0]: status.render("ru")
        for status, text in lines
        if status is not None
    }
    assert axes == {"standards": "✔ чисто", "spec": "⚠ замечания"}

    for severity, shown in (
        ("none", "✔ нет замечаний"),
        ("clean", "✔ чисто"),
        ("warning", "⚠ замечания"),
        ("blocker", "✖ блокер"),
    ):
        single: JsonObject = {"standards": {"severity": severity, "findings": []}}
        [(status, text)] = dict(report_section_lines({"review": single}))["Review"][1:]
        assert status is not None and status.render("ru") == shown
        assert text == "standards · находок: 0"


def test_filters_combine_without_loading_a_ledger() -> None:
    from harness.console.kernel.reports import filter_reports

    reports = [
        ReportEntry("a", "batch", "#101", "developer", "completed", "2026-01-02", {}),
        ReportEntry("b", "batch", "#101", "qa", "blocked", "2026-01-03", {}),
        ReportEntry("c", "other", "#202", "developer", "blocked", "", {}),
    ]
    assert filter_reports(reports, ticket="101", role="Developer") == [reports[0]]
    assert filter_reports(reports, outcome="blocked", date="2026-01") == [reports[1]]
    assert filter_reports(reports, date="1999") == []
    assert filter_reports(reports) == reports


def _codec_view() -> reports.LedgerView:
    report = reports.ReportEntry(
        dispatch_id="d-1",
        batch_id="b-1",
        ticket="#1",
        role="developer",
        outcome="completed",
        reported_at="2026-01-01T00:00:00+00:00",
        report={
            "output": "body",
            "checks_run": [],
            "risks": {"status": "present", "details": "r"},
            "blockers": {"status": "none", "details": ""},
        },
    )
    view = reports.LedgerView(
        reports=[report],
        batches=[
            reports.BatchSummary(
                "b-1", "#1", "active", "2026-01-01", "feature/x", pr_url="u"
            )
        ],
        qa_runs=[
            reports.QaRun(
                artifact="qa-artifacts/a.log",
                logged_at="t",
                dispatch_id=None,
                ticket="?",
                outcome="нет отчёта",
                commands=[("make lint", 0), ("pytest", 1)],
                tail=["a", "b"],
                total_lines=2,
            )
        ],
        qa_attempts=[reports.QaAttempt("d-2", "run", "t", "boom")],
        unavailable=None,
        _dispatches={
            "d-1": {"dispatch_id": "d-1", "role": "developer", "secret": "x"},
            "d-2": {"dispatch_id": "d-2"},
        },
        _batch_records={"b-1": {"batch_id": "b-1"}},
    )
    view.stages.extend(
        [
            reports.StageEntry(
                "d-1", "b-1", "#1", "developer", "reported", "t", report
            ),
            reports.StageEntry(
                "d-2", "b-1", "#1", "qa", "working", "t", None, "t0", "t1"
            ),
        ]
    )
    return view


def test_the_ledger_payload_round_trips_without_report_bodies_or_raw_records() -> None:
    view = _codec_view()
    payload = reports.ledger_payload(view)
    text_form = json.dumps(payload)
    assert "body" not in text_form and "secret" not in text_form
    head = payload["reports"][0]  # type: ignore[index]
    assert (head["has_risks"], head["has_blockers"]) == (True, False)
    stage = payload["stages"][1]  # type: ignore[index]
    assert (stage["started_at"], stage["heartbeat_at"]) == ("t0", "t1")
    back = reports.ledger_from_payload(json.loads(text_form))
    bodiless = replace(view.reports[0], report={})
    assert back.reports == [bodiless]
    assert back.batches == view.batches
    assert back.qa_runs == view.qa_runs and back.qa_attempts == view.qa_attempts
    assert back.stages == [replace(view.stages[0], report=bodiless), view.stages[1]]
    assert back.unavailable is None
    assert sorted(back.dispatch_records(), key=str) == sorted(
        [{"role": "developer"}, {}], key=str
    )
    assert back.timeline("b-1") is None


def test_a_batch_carries_its_ticket_title_through_the_payload() -> None:
    view = reports.LedgerView(
        batches=[reports.BatchSummary("b-1", "#1", "active", "t", title="Карта задачи")]
    )
    payload = reports.ledger_payload(view)
    assert payload["batches"][0]["title"] == "Карта задачи"  # type: ignore[index]
    back = reports.ledger_from_payload(json.loads(json.dumps(payload)))
    assert back.batches == view.batches


def _transition(batch_id: str, at: str, before: str, after: str) -> JsonObject:
    return {
        "at": at,
        "action": "transition",
        "details": {"path": f"batches/{batch_id}.json", "from": before, "to": after},
    }


def test_a_batch_carries_the_time_it_entered_a_finished_state() -> None:
    records: dict[str, list[JsonObject]] = {name: [] for name in reports._DIRECTORIES}
    records["batches"] = [
        {"batch_id": "done", "ticket": "#1", "state": "deleting", "created_at": "t0"},
        {"batch_id": "running", "ticket": "#2", "state": "active", "created_at": "t0"},
        {
            "batch_id": "unknown",
            "ticket": "#3",
            "state": "completed",
            "created_at": "t0",
        },
    ]
    records["audit"] = [
        _transition("done", "t1", "planned", "active"),
        _transition("done", "t3", "completed", "deleting"),
        _transition("done", "t2", "active", "completed"),
        _transition("running", "t1", "planned", "active"),
    ]
    view = reports._build_view(records, ())
    completed = {batch.batch_id: batch.completed_at for batch in view.batches}
    assert completed == {"done": "t2", "running": "", "unknown": ""}
    back = reports.ledger_from_payload(
        json.loads(json.dumps(reports.ledger_payload(view)))
    )
    assert back.batches == view.batches


def test_a_malformed_ledger_payload_is_refused() -> None:
    payload = reports.ledger_payload(_codec_view())
    broken: object
    for broken in (
        [],
        {**payload, "extra": 1},
        {**payload, "version": 99},
        {**payload, "batches": [{"batch_id": 1}]},
        {**payload, "stages": [{**payload["stages"][0], "report": "nope"}]},  # type: ignore[index]
        {**payload, "qa_runs": [{**payload["qa_runs"][0], "commands": [["x"]]}]},  # type: ignore[index]
        {**payload, "dispatches": {"d": {"role": 1}}},
        {**payload, "version": 1},
        {**payload, "reports": [{**payload["reports"][0], "has_risks": "yes"}]},  # type: ignore[index]
        {**payload, "stages": [{**payload["stages"][1], "heartbeat_at": None}]},  # type: ignore[index]
    ):
        with pytest.raises(ValueError):
            reports.ledger_from_payload(broken)


def test_the_timeline_payload_round_trips_and_refuses_a_broken_one() -> None:
    timeline = reports.BatchTimeline(
        batch=reports.BatchSummary("b-1", "#1", "active", "t"),
        role_flow=["developer", "qa"],
        events=[
            reports.TimelineEvent("t1", "state", "active"),
            reports.TimelineEvent("t2", "dispatch", "d-1", role="developer"),
        ],
    )
    payload = json.loads(json.dumps(reports.timeline_payload(timeline)))
    assert reports.timeline_from_payload(payload) == timeline
    with pytest.raises(ValueError):
        reports.timeline_from_payload({**payload, "events": [{"at": "t"}]})


def test_the_reports_and_orchestration_screens_read_nothing_on_the_ui_thread() -> None:
    """The snapshot read goes over the network: constructing a screen, which happens on the UI
    thread, must leave it to the screen's worker."""
    from harness.console.tui.screens.orchestration import OrchestrationScreen
    from harness.console.tui.screens.reports import ReportsScreen

    from ._home_client import FakeHomeClient
    from ._screen_facts import ledger

    client = FakeHomeClient(Path("."), load_ledger=lambda repo: ledger())
    ReportsScreen(Path("."), client)
    OrchestrationScreen(Path("."), client=client)
    assert client.screen_requests == []


def test_the_reports_screen_reads_the_ledger_and_bodies_through_the_client() -> None:
    from harness.console.tui.client import ServerUnavailable
    from harness.console.tui.screens import reports as screen

    from ._home_client import FakeHomeClient
    from ._screen_facts import BODY, ledger

    client = FakeHomeClient(Path("."), load_ledger=lambda repo: ledger())
    view = screen.read_view(client)
    assert view.reports[0].report == {} and view.unavailable is None
    found = screen.read_report(client, view.reports[0])
    assert isinstance(found, ReportEntry) and found.report == {"output": BODY}
    timeline = screen.read_timeline(client, "b-1")
    assert not isinstance(timeline, str) and timeline.batch.batch_id == "b-1"
    missing = replace(view.reports[0], dispatch_id="d-9")
    assert screen.read_report(client, missing) == screen.REPORT_MISSING
    assert screen.read_timeline(client, "b-9") == screen.TIMELINE_MISSING

    def down(*args: object, **kwargs: object) -> object:
        raise ServerUnavailable("нет сервера")

    client.reports = down  # type: ignore[method-assign,assignment]
    client.report = down  # type: ignore[method-assign,assignment]
    client.timeline = down  # type: ignore[method-assign,assignment]
    unavailable = screen.read_view(client, online=True).unavailable
    assert unavailable is not None and "нет сервера" in unavailable
    assert "нет сервера" in str(screen.read_report(client, view.reports[0]))
    assert "нет сервера" in str(screen.read_timeline(client, "b-1"))


def test_a_check_result_is_worded_in_the_console_language() -> None:
    report: JsonObject = {
        "checks_run": [
            {"command": "make lint", "result": "pass", "evidence": "ok"},
            {"command": "pytest", "result": "fail", "evidence": "1 failed"},
            {"command": "e2e", "result": "not_run", "evidence": ""},
        ]
    }
    lines = dict(report_section_lines(report))["Checks"]
    assert [status.render("ru") for status, _ in lines if status] == [
        "✔ пройдена",
        "✖ не пройдена",
        "○ не запускалась",
    ]
    assert [status.render("en") for status, _ in lines if status] == [
        "✔ passed",
        "✖ failed",
        "○ not run",
    ]
