"""The «Ход работы» poll shows a running external worker whatever the console server does (#1281)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from harness.console.kernel.reports import BatchSummary, LedgerView, StageEntry
from harness.console.tui.client import ConnectionLost, WorkerSteps
from harness.console.tui.screens import worker_observation
from harness.console.tui.screens.worker_observation import (
    HeaderLine,
    Poll,
    PollGate,
    WorkerObservationScreen,
    poll_worker,
    session_choices,
    session_options,
)

DISPATCH = "dispatch-18b68696-832e-437d-9721-c80114285a64"
REPO = Path("/repo")


def _working(offset: int) -> dict[str, object]:
    """What the observer reads for a live external worker from its `stdout.log`."""
    events = (
        [
            {"kind": "tool", "text": "Bash"},
            {"kind": "output", "text": "verify.py вернул rc=1; ищу упавший шаг."},
        ]
        if offset == 0
        else []
    )
    return {
        "dispatch_id": DISPATCH,
        "ticket": "#1028",
        "state": "working",
        "startup": {"observation": {"state": "live"}},
        "heartbeat_at": "2026-11-26T13:11:45Z",
        "events": events,
        "next_offset": 392703,
        "reset": False,
        "stream_state": "connected",
        "last_event_age_seconds": 3,
    }


def _observer(repo: Path, dispatch: str, offset: int) -> dict[str, object]:
    return _working(offset)


def _poll(reader: object, **offsets: object) -> Poll:
    arguments = {"observer_offset": 0, "server_offset": 0, "steps_failure": None}
    return poll_worker(REPO, DISPATCH, _observer, reader, **{**arguments, **offsets})  # type: ignore[arg-type]


def _page(offset: int) -> WorkerSteps:
    return WorkerSteps(
        source="structured",
        structure="available",
        state="connected",
        reason=None,
        message="",
        offset=offset,
        reset=False,
        more=False,
        last_step_age_seconds=1,
        steps=(("tool", "Read"),),
    )


@pytest.mark.parametrize("server", ["none", "unknown_dispatch", "busy", "broken"])
def test_a_running_external_worker_shows_its_facts_and_observer_steps_without_a_server_page(
    monkeypatch: pytest.MonkeyPatch, server: str
) -> None:
    monkeypatch.setattr(worker_observation, "STEPS_WAIT_SECONDS", 0.05)
    held = threading.Event()  # another screen holds the console connection
    calls: list[tuple[str, int]] = []

    def steps(dispatch: str, offset: int) -> WorkerSteps | None:
        calls.append((dispatch, offset))
        if server == "busy":
            held.wait(10)
        if server == "broken":
            raise ConnectionLost("соединение с сервером консоли потеряно")
        return None  # the server ledger does not know the dispatch

    try:
        first = _poll(None if server == "none" else steps)
    finally:
        held.set()

    shown = first.snapshot
    assert (shown["state"], shown["heartbeat_at"], shown["stream_state"]) == (
        "working",
        "2026-11-26T13:11:45Z",
        "connected",
    )
    assert [event["text"] for event in shown["events"]] == [
        "Bash",
        "verify.py вернул rc=1; ищу упавший шаг.",
    ]
    assert "steps_reason" not in shown
    assert first.observer_offset == 392703
    assert first.steps_failure is not None

    # The next poll follows the observer from its own offset and does not ask the server again.
    calls.clear()
    second = _poll(
        steps, observer_offset=first.observer_offset, steps_failure=first.steps_failure
    )
    assert calls == []
    assert second.snapshot["events"] == []
    assert second.steps_failure == first.steps_failure


def test_a_server_page_replaces_the_observer_events_and_keeps_both_offsets() -> None:
    result = _poll(lambda dispatch, offset: _page(offset + 10), server_offset=5)

    assert result.snapshot["events"] == [{"kind": "tool", "text": "Read"}]
    assert result.snapshot["next_offset"] == 15
    assert result.observer_offset == 392703
    assert result.steps_failure is None


def test_a_failed_observer_is_an_observation_error_never_a_silent_stop() -> None:
    def failing(repo: Path, dispatch: str, offset: int) -> dict[str, object]:
        raise TimeoutError("runtime store did not answer")

    result = poll_worker(
        REPO,
        DISPATCH,
        failing,
        None,
        observer_offset=7,
        server_offset=0,
        steps_failure=None,
    )

    assert result.snapshot == {"dispatch_id": DISPATCH, "observation_error": True}
    assert result.observer_offset == 7


def test_a_hung_poll_is_reported_as_stalled_and_a_new_view_polls_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker_observation, "POLL_STALL_SECONDS", 10.0)
    now = [100.0]
    gate = PollGate(clock=lambda: now[0])

    assert gate.begin(0)
    assert not gate.begin(0)
    assert not gate.stalled(0)
    now[0] = 110.0
    assert gate.stalled(0)
    # Another session or a reconnect starts a new view while the old poll still hangs.
    assert gate.begin(1)
    gate.finish(0)  # the late poll of the old view releases nothing
    assert not gate.begin(1)
    gate.finish(1)
    assert gate.begin(1)


def _stage(
    dispatch: str, batch: str, ticket: str, state: str, started_at: str
) -> StageEntry:
    return StageEntry(
        dispatch, batch, ticket, "developer", state, started_at, started_at=started_at
    )


def test_the_session_list_groups_sessions_by_task_in_the_roster_order_and_keeps_a_missing_dispatch_first() -> (
    None
):
    """Tasks by descending ticket number, the batches of one task from newest to oldest and
    dispatches in pipeline order, as the web roster lists them (#1349)."""
    batch_new = "batch-0a1b2c3d-1111-2222-3333-444455556666"
    view = LedgerView(
        batches=[
            BatchSummary("batch-12-old", "#12", "abandoned", "2026-11-01T10:00:00Z"),
            BatchSummary(batch_new, "#12", "active", "2026-11-20T10:00:00Z"),
            BatchSummary("batch-1349", "#1349", "active", "2026-10-01T10:00:00Z"),
        ],
        stages=[
            _stage(
                "dispatch-old",
                "batch-12-old",
                "#12",
                "abandoned",
                "2026-11-01T11:00:00Z",
            ),
            _stage(
                "dispatch-new-qa", batch_new, "#12", "working", "2026-11-20T12:00:00Z"
            ),
            _stage(
                "dispatch-new-dev", batch_new, "#12", "reported", "2026-11-20T11:00:00Z"
            ),
            _stage(
                "dispatch-1349",
                "batch-1349",
                "#1349",
                "reported",
                "2026-10-01T11:00:00Z",
            ),
            _stage(
                "dispatch-lost", "batch-unknown", "", "working", "2026-12-01T11:00:00Z"
            ),
        ],
    )

    found = session_choices(view, "dispatch-missing")

    assert [value for _, value in found.choices] == [
        "dispatch-missing",
        "dispatch-1349",
        "dispatch-new-dev",
        "dispatch-new-qa",
        "dispatch-old",
        "dispatch-lost",
    ]
    assert found.choices[1][0] == "#1349 · developer"
    # One line per batch group: the task, the short batch and its creation minute without the year.
    assert found.headers == {
        "dispatch-1349": [HeaderLine("#1349", "batch-1349 · 01-10 10:00")],
        "dispatch-new-dev": [HeaderLine("#12", "b0a1b2c3d · 20-11 10:00")],
        "dispatch-old": [HeaderLine("#12", "batch-12-old · 01-11 10:00")],
        "dispatch-lost": [HeaderLine("", "batch-unknown")],
    }
    # The default session is the first one still running in that order.
    assert found.default() == "dispatch-new-qa"
    assert found.batches == frozenset({"batch-12-old", batch_new, "batch-1349"})
    assert set(found.stages) == {
        "dispatch-old",
        "dispatch-new-qa",
        "dispatch-new-dev",
        "dispatch-1349",
        "dispatch-lost",
    }
    assert session_choices(LedgerView(), None).choices == []
    assert session_choices(LedgerView(), None).default() is None


def test_a_group_header_is_a_disabled_option_before_its_first_session() -> None:
    from rich.text import Text

    from harness.console.kernel import brand

    choices = [("#12 · qa", "dispatch-a"), ("#12 · developer", "dispatch-b")]

    options = session_options(
        [*choices, ("#11 · qa", "dispatch-c")],
        lambda label, dispatch: Text(label),
        {
            "dispatch-a": [HeaderLine("#12", "batch-1 · 20-11 10:00")],
            "dispatch-c": [HeaderLine("#11", "batch-2 · 19-11 09:00")],
        },
    )

    # The sessions of one batch are consecutive lines; a separator parts two groups (#1388).
    assert [
        (None, None)
        if option is None
        else (str(option.prompt), option.id, option.disabled)
        for option in options
    ] == [
        ("#12 · batch-1 · 20-11 10:00", None, True),
        ("  #12 · qa", "dispatch-a", False),
        ("  #12 · developer", "dispatch-b", False),
        (None, None),
        ("#11 · batch-2 · 19-11 09:00", None, True),
        ("  #11 · qa", "dispatch-c", False),
    ]
    header = options[0].prompt  # type: ignore[union-attr]
    assert header.spans[0].style.endswith(brand.PALETTE["foreground"])  # type: ignore[union-attr]
    assert "bold" in str(header.spans[0].style)  # type: ignore[union-attr]


def test_the_header_of_a_group_without_a_ticket_is_shown_in_the_console_language() -> (
    None
):
    from rich.text import Text

    options = session_options(
        [("· developer", "dispatch-a")],
        lambda label, dispatch: Text(label),
        {"dispatch-a": [HeaderLine("", "batch-unknown")]},
        language="en",
    )

    assert [str(option.prompt) for option in options if option is not None][
        0
    ] == "No task · batch-unknown"


def test_each_session_is_one_option_with_its_card_and_the_dispatch_as_its_id() -> None:
    from rich.text import Text

    choices = [(f"#{n} · developer", f"dispatch-{n}") for n in range(800)]

    options = session_options(
        choices, lambda label, dispatch: Text(f"{label}\n{dispatch}")
    )

    shown = [option for option in options if option is not None]
    assert [option.id for option in shown] == [dispatch for _, dispatch in choices]
    # A session sits two columns under its group line, so the list reads as a tree (#1388).
    assert str(shown[1].prompt) == "  #1 · developer\ndispatch-1"
    # Without group headers the list has no separators: one line per session (#1388).
    assert None not in options
    assert session_options([], lambda label, dispatch: Text(label)) == []


def _plain(renderable: object, width: int = 40) -> list[str]:
    from rich.console import Console

    console = Console(width=width, record=True, color_system=None)
    console.print(renderable)
    return [line.rstrip() for line in console.export_text().splitlines()]


def test_a_session_event_reads_as_in_claude_cli() -> None:
    """A message or a tool call is a ● line after a blank line; its result hangs under it on
    └; a long line wraps under the text, not under the marker."""
    from harness.console.tui.screens.worker_observation import transcript_row

    assert _plain(transcript_row({"kind": "output", "text": "Читаю тикет"})) == [
        "",
        "● Читаю тикет",
    ]
    assert _plain(transcript_row({"kind": "tool", "text": "Read"})) == ["", "● Read"]
    assert _plain(transcript_row({"kind": "tool-result", "text": "4 passed"})) == [
        "  └  4 passed"
    ]
    assert _plain(transcript_row({"kind": "output", "text": "a\nb"})) == [
        "",
        "● a",
        "  b",
    ]
    assert _plain(transcript_row({"kind": "error", "text": "boom"})) == ["", "● boom"]
    assert _plain(transcript_row({"kind": "new-kind", "text": "x"})) == ["", "● x"]


def test_a_model_message_reads_without_its_markdown_marks() -> None:
    """#1388: bold stays bold without `**`, code takes the accent without backticks, and a list
    item starts with `•`; a tool name is shown as it came."""
    from harness.console.tui.screens.worker_observation import transcript_row

    message = {
        "kind": "output",
        "text": "- **Тесты.** Три теста в `crates/ipc`\n  - **`Server`** готов",
    }
    assert _plain(transcript_row(message)) == [
        "",
        "● • Тесты. Три теста в crates/ipc",
        "    • Server готов",
    ]
    assert _plain(transcript_row({"kind": "log", "text": "**итог** `ok`"})) == [
        "  итог ok"
    ]
    assert _plain(transcript_row({"kind": "tool", "text": "**Bash**"})) == [
        "",
        "● **Bash**",
    ]


def test_a_tool_result_with_line_numbers_shows_them_in_a_gutter() -> None:
    """Read output (`number<TAB>line` or `number→line`) keeps the numbers in a muted column
    apart from the code, so a numbered line no longer reads as text."""
    from harness.console.tui.screens.worker_observation import transcript_row

    text = "    38\t\n    45\tand, only\n   102→- refs"
    assert _plain(transcript_row({"kind": "tool-result", "text": text})) == [
        "  └   38",
        "      45  and, only",
        "     102  - refs",
    ]


def test_a_long_tool_result_folds_to_its_first_lines_until_expanded() -> None:
    from harness.console.tui.screens.worker_observation import (
        RESULT_LINES,
        transcript_row,
    )

    text = "\n".join(f"line {n}" for n in range(1, RESULT_LINES + 8))
    folded = _plain(transcript_row({"kind": "tool-result", "text": text}))
    assert folded[0] == "  └  line 1"
    assert folded[RESULT_LINES - 1] == f"     line {RESULT_LINES}"
    assert folded[RESULT_LINES:] == ["     … ещё 7 строк · ctrl+o"]
    english = _plain(transcript_row({"kind": "tool-result", "text": text}, "en"))
    assert english[-1] == "     … 7 more lines · ctrl+o"
    expanded = _plain(
        transcript_row({"kind": "tool-result", "text": text}, expanded=True)
    )
    assert len(expanded) == RESULT_LINES + 7
    assert expanded[-1] == f"     line {RESULT_LINES + 7}"


def test_a_diff_in_a_tool_result_marks_added_and_removed_lines() -> None:
    from rich.console import Console

    from harness.console.kernel import brand
    from harness.console.tui.screens.worker_observation import transcript_row

    text = "@@ -1,2 +1,2 @@\n-old line\n+new line\n same"
    console = Console(width=40)
    segments = list(
        console.render(transcript_row({"kind": "tool-result", "text": text}))
    )

    def colour(word: str) -> str:
        found = next(segment for segment in segments if word in segment.text)
        return str(found.style.color.name if found.style and found.style.color else "")

    assert colour("new line") == brand.PALETTE["success"].lower()
    assert colour("old line") == brand.PALETTE["error"].lower()


def test_a_finished_qa_stage_shows_its_result_under_the_stage() -> None:
    from harness.console.tui.screens.worker_observation import transcript_row

    def mark(text: str) -> str:
        return _plain(transcript_row({"kind": "stage-result", "text": text}))[0][:7]

    assert mark("pytest: pass · exit 0") == "  └  ● "
    assert mark("pytest: fail · exit 1") == "  └  ■ "
    assert mark("lint: not_run") == "  └  ○ "


def test_the_batch_timeline_shows_the_kind_and_the_role_as_icons_with_a_legend() -> (
    None
):
    from harness.console.tui.screens.worker_observation import (
        timeline_legend,
        timeline_table,
    )

    rows = [
        ("13:01:04", "decision", "-", "политика auto: dispatch"),
        (
            "13:01:04",
            "dispatch",
            "architect",
            "architect: dispatch-b7fb27f0-e109-4359-a7d3-f9a12c2983ff, итог: reported",
        ),
        ("13:03:01", "report", "architect", "отчёт architect: completed"),
        ("13:04:00", "dispatch", "developer", "developer: dispatch-c1"),
    ]
    assert _plain(timeline_table(rows), 80) == [
        "13:01:04 ◊   политика auto: dispatch",
        "13:01:04 ► ▲ architect: db7fb27f0, итог: reported",
        "13:03:01 ● ▲ отчёт architect: completed",
        "13:04:00 ► ■ developer: dispatch-c1",
    ]
    assert (
        timeline_legend(rows).plain
        == "◊ решение   ► dispatch   ● отчёт   ▲ architect   ■ developer"
    )
    assert timeline_legend(rows, "en").plain.startswith(
        "◊ decision   ► dispatch   ● report"
    )


def test_an_events_row_shows_the_chip_and_the_first_line() -> None:
    """The chip names the kind (its legend is under the tab), so no word repeats it."""
    from harness.console.tui.screens.worker_observation import event_row

    row = _plain(event_row({"kind": "tool", "text": "Bash pytest\nmore\nlines"}), 60)
    assert row == [" ♦  Bash pytest  +2"]
    assert _plain(event_row({"kind": "error", "text": "boom"}, "en"), 60) == [
        " ■  boom"
    ]


def test_event_kind_result_is_renamed_to_report_and_structured_rows_fold_raw_text() -> (
    None
):
    from harness.console.tui.screens.worker_observation import (
        EVENT_KINDS,
        transcript_row,
    )

    assert EVENT_KINDS["result"][1] == "отчёт"
    assert EVENT_KINDS["result"][2] == "report"

    arch = {
        "commit_plan": [
            {"id": "c1", "summary": "Plan", "expected_paths": ["a.py", "b.py"]}
        ],
        "risks": {"status": "none", "details": ""},
        "blockers": {"status": "none", "details": ""},
        "output": "RAW-ARCH-BODY",
    }
    collapsed = "\n".join(
        _plain(
            transcript_row(
                {"kind": "result", "text": "RAW-ARCH-BODY"},
                role="architect",
                report=arch,
            )
        )
    )
    assert "Отчёт · architect" in collapsed
    assert "План коммитов: 1" in collapsed
    assert "RAW-ARCH-BODY" not in collapsed
    assert "ctrl+o" in collapsed
    expanded = "\n".join(
        _plain(
            transcript_row(
                {"kind": "result", "text": "RAW-ARCH-BODY"},
                role="architect",
                report=arch,
                expanded=True,
            )
        )
    )
    assert "RAW-ARCH-BODY" in expanded
    assert "a.py" in expanded

    dev = {
        "outcome": "completed",
        "commit_sha": "abcdef123456",
        "changed_files": ["harness/console/tui/icons.py"],
        "checks_run": [{"command": "pytest", "result": "pass"}],
        "risks": {"status": "present", "details": "Minor risk"},
        "blockers": {"status": "none", "details": ""},
    }
    dev_text = "\n".join(
        _plain(
            transcript_row(
                {"kind": "result", "text": ""},
                role="developer",
                report=dev,
                language="en",
            )
        )
    )
    assert "Report · developer" in dev_text
    assert "Risks: present — Minor risk" in dev_text
    assert "Blockers: none" in dev_text

    review = {
        "recommendation": "accept",
        "review": {
            "standards": {
                "findings": [
                    {"severity": "warn", "summary": "Fix style", "evidence": "a.py:10"}
                ]
            }
        },
        "risks": {"status": "none", "details": ""},
        "blockers": {"status": "none", "details": ""},
    }
    rev_text = "\n".join(
        _plain(
            transcript_row(
                {"kind": "result", "text": ""}, role="code-review", report=review
            ),
            100,
        )
    )
    assert "warn · standards · a.py:10 · Fix style" in rev_text

    qa = {
        "qa_stages": {
            "stages": [
                {"stage_id": "lint", "result": "pass"},
                {"stage_id": "e2e", "result": "not_run"},
            ]
        },
        "output": f"qa-artifacts/{'b' * 64}.log",
        "risks": {"status": "none", "details": ""},
        "blockers": {"status": "none", "details": ""},
    }
    qa_text = "\n".join(
        _plain(transcript_row({"kind": "result", "text": ""}, role="qa", report=qa))
    )
    assert "pass 1 · fail 0 · skip 1" in qa_text
    assert f"sha256:{'b' * 12}" in qa_text


def test_live_transcript_row_calls_pass_role_and_stage_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from harness.console.kernel.reports import ReportEntry
    from harness.console.tui.screens import worker_observation as mod
    from harness.orchestration.ledger.lifecycle import JsonObject
    from rich.console import RenderableType

    report_payload: JsonObject = {
        "outcome": "completed",
        "risks": {"status": "none", "details": ""},
        "blockers": {"status": "none", "details": ""},
        "output": "RAW-LIVE-BODY",
    }
    entry = ReportEntry(
        "d-live-rep",
        "b-1",
        "#1616",
        "developer",
        "completed",
        "2026-12-24T09:00:00Z",
        report_payload,
    )
    stage = StageEntry(
        "d-live-rep",
        "b-1",
        "#1616",
        "developer",
        "reported",
        "2026-12-24T09:00:00Z",
        report=entry,
    )
    captured: list[tuple[str, object]] = []
    real_transcript_row = mod.transcript_row

    def spy_transcript_row(
        event: JsonObject,
        language: str = "ru",
        *,
        expanded: bool = False,
        role: str = "",
        report: JsonObject | None = None,
    ) -> RenderableType:
        captured.append((role, report))
        return real_transcript_row(
            event, language, expanded=expanded, role=role, report=report
        )

    monkeypatch.setattr(mod, "transcript_row", spy_transcript_row)

    class _FakeLog:
        def __init__(self) -> None:
            self.items: list[RenderableType] = []

        def clear(self) -> None:
            self.items.clear()

        def write(self, item: RenderableType, **_kwargs: object) -> None:
            self.items.append(item)

    class _FakeWidget:
        def __init__(self) -> None:
            self.disabled = False
            self.display = True
            self.value = "all"
            self.crumbs = ""

        def update(self, _value: object) -> None:
            return None

        def refresh_status(self) -> None:
            return None

        def set_crumbs(self, _value: object) -> None:
            return None

        def set_value(self, _value: object) -> None:
            return None

        @property
        def content_size(self) -> object:
            return type("_Size", (), {"width": 40})()

    output_log = _FakeLog()
    events_log = _FakeLog()
    widgets: dict[object, object] = {
        "#worker-output": output_log,
        "#worker-events": events_log,
    }
    screen = WorkerObservationScreen(Path("."), dispatch="d-live-rep")
    screen._stages = {"d-live-rep": stage}
    screen._events = [{"kind": "result", "text": "RAW-LIVE-BODY"}]
    screen.snapshot = {"dispatch_id": "d-live-rep", "role": "developer"}
    monkeypatch.setattr(
        screen,
        "query_one",
        lambda selector, *_args: widgets.setdefault(selector, _FakeWidget()),
    )
    monkeypatch.setattr(
        WorkerObservationScreen,
        "app",
        property(lambda _self: type("_App", (), {"language": "ru"})()),
    )

    screen._rebuild_logs()
    assert captured == [("developer", report_payload)]
    collapsed = "\n".join(_plain(output_log.items[0]))
    assert "Отчёт · developer" in collapsed
    assert "RAW-LIVE-BODY" not in collapsed

    captured.clear()
    output_log.clear()
    screen._events = []
    screen._render_snapshot(
        {
            "dispatch_id": "d-live-rep",
            "role": "developer",
            "state": "reported",
            "events": [{"kind": "result", "text": "RAW-LIVE-BODY"}],
        },
        "d-live-rep",
    )
    assert captured == [("developer", report_payload)]
    rendered = "\n".join(_plain(output_log.items[0]))
    assert "Отчёт · developer" in rendered
    assert "RAW-LIVE-BODY" not in rendered

    # When sessions load after a result event already arrived, logs are rebuilt with stage.report.
    captured.clear()
    output_log.clear()
    screen._stages = {}
    found = session_choices(
        LedgerView(
            batches=[BatchSummary("b-1", "#1616", "active", "2026-12-24T08:00:00Z")],
            stages=[stage],
        ),
        "d-live-rep",
    )
    screen._paint_sessions = lambda: None  # type: ignore[method-assign]
    screen._show_sessions(found)
    assert captured == [("developer", report_payload)]


def test_header_line_renders_fast_implement_badge_without_batch_id() -> None:
    from harness.console.tui.screens.worker_observation import HeaderLine, _header_text

    rendered = _header_text("ru", HeaderLine("#1616", "b12345678", fast_implement=True))
    assert "#1616" in rendered.plain
    assert "/fast-implement" in rendered.plain
    assert "b12345678" not in rendered.plain


def test_session_choices_and_cards_mark_direct_fast_implement_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fast_one = _stage("d-fast-1", "", "#1616", "working", "2026-12-24T09:00:00Z")
    fast_two = _stage("d-fast-2", "", "#1616", "reported", "2026-12-24T09:10:00Z")
    normal = _stage("d-normal", "b-1", "#1616", "reported", "2026-12-24T08:00:00Z")
    view = LedgerView(
        batches=[BatchSummary("b-1", "#1616", "active", "2026-12-24T07:59:00Z")],
        stages=[normal, fast_one, fast_two],
        _dispatches={
            "d-fast-1": {"dispatch_id": "d-fast-1", "purpose": "fast-implement"},
            "d-fast-2": {"dispatch_id": "d-fast-2", "purpose": "fast-implement"},
            "d-normal": {"dispatch_id": "d-normal", "purpose": "work"},
        },
    )

    found = session_choices(view, "d-fast-1")
    # Each direct /fast-implement run gets its own header instead of collapsing on empty batch_id.
    assert found.headers["d-fast-1"] == [HeaderLine("#1616", "", fast_implement=True)]
    assert found.headers["d-fast-2"] == [HeaderLine("#1616", "", fast_implement=True)]
    assert found.headers["d-normal"] == [
        HeaderLine("#1616", "b-1 · 24-12 07:59", fast_implement=False)
    ]

    monkeypatch.setattr(
        WorkerObservationScreen,
        "app",
        property(lambda _self: type("_App", (), {"language": "ru"})()),
    )
    screen = WorkerObservationScreen(Path("."), dispatch="d-fast-1")
    screen._view = view
    screen._stages = found.stages
    screen._deleting = found.deleting

    assert "/fast-implement" in screen._session_card("label", "d-fast-1").plain
    assert "/fast-implement" not in screen._session_card("label", "d-normal").plain

    updates: dict[str, object] = {}

    class _FakeStatic:
        def __init__(self, selector: str) -> None:
            self._selector = selector
            self.display = True

        def update(self, value: object) -> None:
            updates[self._selector] = value

        def set_crumbs(self, _value: object) -> None:
            return None

        def set_value(self, _value: object) -> None:
            return None

        @property
        def content_size(self) -> object:
            return type("_Size", (), {"width": 40})()

    widgets: dict[str, _FakeStatic] = {}
    monkeypatch.setattr(
        screen,
        "query_one",
        lambda selector, *_args: widgets.setdefault(
            str(selector), _FakeStatic(str(selector))
        ),
    )
    screen._paint_context(
        {
            "dispatch_id": "d-fast-1",
            "ticket": "#1616",
            "role": "developer",
            "state": "working",
        },
        "live",
        [],
    )
    assert "/fast-implement" in str(updates["#worker-title"])
    pipeline_text = updates["#worker-pipeline"]
    plain_pipeline = (
        pipeline_text.plain if hasattr(pipeline_text, "plain") else str(pipeline_text)
    )
    assert "/fast-implement" in plain_pipeline
    assert "без batch координатора" in plain_pipeline


def test_the_legend_names_every_chip_and_never_splits_a_pair() -> None:
    from harness.console.tui.screens.worker_observation import EVENT_KINDS, legend_text

    lines = _plain(legend_text(), 60)
    text = "\n".join(lines)
    for glyph, label, _english, _colour in EVENT_KINDS.values():
        assert f"{glyph}  {label}" in text


def test_the_context_names_the_block_reason_first_and_fits_long_values() -> None:
    from harness.console.tui.screens.worker_observation import context_rows

    rows = context_rows(
        {
            "dispatch_id": "dispatch-e98a4a72-50ac-4fd8-b421-1db55c17f287",
            "role": "developer",
            "runtime": "claude",
            "model": "opus",
            "effort": "high",
            "access_mode": "container",
            "failure": {"error": "permission denied"},
            "worktree": "/work/project/.harness/.sandboxes/worktrees/feature-issue-887-kpi",
        },
        30,
        lambda text: text,
    )
    shown = {label: value.plain for label, value in rows}
    assert rows[0][0] == "Причина" and shown["Причина"] == "permission denied"
    assert shown["Dispatch"] == "de98a4a72"
    # One fact per line, so the panel stays narrow: role, runtime, model and effort apart.
    assert shown["Роль"] == "developer"
    assert shown["Runtime"] == "Claude Code"
    assert shown["Модель"] == "opus"
    assert shown["Усилие"] == "high"
    assert shown["Сессия"] == "не наблюдалась"
    assert shown["Worktree"] == "…/feature-issue-887-kpi"


def test_the_status_lines_word_the_process_ledger_stream_and_heartbeat() -> None:
    from harness.console.tui.screens.worker_observation import (
        heartbeat_line,
        process_line,
    )

    snapshot = {
        "state": "working",
        "stream_state": "connected",
        "heartbeat_at": "2026-11-08T11:35:00+00:00",
        "last_event_age_seconds": 2,
    }
    assert (
        process_line(snapshot, "live", "ru").plain
        == "► процесс работает · ledger ► Выполняется · поток подключён"
    )
    assert process_line(snapshot, "absent", "en").plain.startswith(
        "○ process not found"
    )
    assert (
        heartbeat_line(snapshot, "ru").plain
        == "heartbeat 08.11.2026 11:35:00 UTC · событие 2 с назад"
    )
    assert heartbeat_line({}, "en").plain == "heartbeat not observed · no events yet"
    # A finished dispatch says how long it ran instead of an event age that keeps growing.
    finished = {**snapshot, "state": "reported", "last_event_age_seconds": 11820}
    assert heartbeat_line(finished, "ru", ran="12 мин").plain == (
        "heartbeat 08.11.2026 11:35:00 UTC · шёл 12 мин"
    )
    assert heartbeat_line(finished, "en", ran="12 min").plain.endswith(" · ran 12 min")


def test_a_batch_scoped_session_list_holds_only_that_batchs_dispatches() -> None:
    """Enter on a batch in Orchestration opens Agent activity for that batch alone (#1351)."""
    view = LedgerView(
        batches=[
            BatchSummary("b-1", "#1", "active", "2026-11-01T10:00:00Z"),
            BatchSummary("b-2", "#2", "active", "2026-11-02T10:00:00Z"),
        ],
        stages=[
            _stage("d-1a", "b-1", "#1", "reported", "2026-11-01T11:00:00Z"),
            _stage("d-2", "b-2", "#2", "working", "2026-11-02T11:00:00Z"),
            _stage("d-1b", "b-1", "#1", "working", "2026-11-01T12:00:00Z"),
        ],
    )

    found = session_choices(view, None, batch="b-1")

    assert [value for _, value in found.choices] == ["d-1a", "d-1b"]
    assert set(found.stages) == {"d-1a", "d-1b"}
    assert found.default() == "d-1b"
    assert session_choices(view, None, batch="b-9").choices == []


def test_the_activity_screen_remembers_the_batch_it_is_scoped_to() -> None:
    screen = WorkerObservationScreen(Path("."), batch="b-1")
    assert screen.batch_scope == "b-1" and screen.dispatch is None
    assert WorkerObservationScreen(Path(".")).batch_scope is None


def _trash_view() -> LedgerView:
    """A task with a closed batch and a live one, and another task with a batch being deleted."""
    return LedgerView(
        batches=[
            BatchSummary("b-done", "#1355", "completed", "2026-12-01T10:00:00Z"),
            BatchSummary("b-live", "#1355", "active", "2026-12-02T10:00:00Z"),
            BatchSummary("b-gone", "#1354", "deleting", "2026-11-30T10:00:00Z"),
            BatchSummary("b-solo", "#1353", "active", "2026-11-29T10:00:00Z"),
        ],
        stages=[
            _stage("d-done-dev", "b-done", "#1355", "reported", "2026-12-01T11:00:00Z"),
            _stage("d-done-qa", "b-done", "#1355", "reported", "2026-12-01T12:00:00Z"),
            _stage("d-live", "b-live", "#1355", "working", "2026-12-02T11:00:00Z"),
            _stage(
                "d-gone-left", "b-gone", "#1354", "reported", "2026-11-30T11:00:00Z"
            ),
            _stage("d-gone", "b-gone", "#1354", "deleting", "2026-11-30T12:00:00Z"),
            _stage("d-solo", "b-solo", "#1353", "working", "2026-11-29T11:00:00Z"),
        ],
    )


def test_the_trash_is_enabled_for_a_closed_batch_and_disabled_for_a_live_one() -> None:
    """#1355: the task, batch and dispatch targets follow the coordinator's deletable states."""
    from harness.console.tui.screens.worker_observation import delete_targets

    view = _trash_view()

    closed = delete_targets(view, "d-done-dev")
    assert closed is not None
    assert (closed.task.selector, closed.task.value, closed.task.enabled) == (
        "ticket",
        "#1355",
        True,
    )
    assert closed.task.batches == (("b-done", ("d-done-dev", "d-done-qa")),)
    assert closed.task.skipped == ("b-live",)
    assert (closed.batch.selector, closed.batch.value, closed.batch.enabled) == (
        "batch",
        "b-done",
        True,
    )
    assert closed.batch.batches == (("b-done", ("d-done-dev", "d-done-qa")),)
    assert (
        closed.dispatch.selector,
        closed.dispatch.value,
        closed.dispatch.enabled,
    ) == (
        "dispatch",
        "d-done-dev",
        True,
    )

    live = delete_targets(view, "d-live")
    assert live is not None
    assert live.task.enabled is True
    assert live.batch.enabled is False
    assert live.dispatch.enabled is False

    alone = delete_targets(view, "d-solo")
    assert alone is not None
    assert (alone.task.enabled, alone.batch.enabled, alone.dispatch.enabled) == (
        False,
        False,
        False,
    )
    deleting = delete_targets(view, "d-gone-left")
    assert deleting is not None and deleting.batch.enabled is False
    assert delete_targets(view, "d-unknown") is None


def test_a_dispatch_marked_for_deletion_leaves_the_session_list_and_its_batch_is_labelled() -> (
    None
):
    from rich.text import Text

    view = _trash_view()

    found = session_choices(view, "d-gone")

    ids = [value for _, value in found.choices]
    assert "d-gone" not in ids and "d-gone-left" in ids
    assert "d-gone" not in found.stages
    assert found.headers["d-gone-left"] == [
        HeaderLine("#1354", "b-gone · 30-11 10:00", deleting=True)
    ]
    assert found.headers["d-done-dev"] == [HeaderLine("#1355", "b-done · 01-12 10:00")]
    assert found.deleting == frozenset({"b-gone"})

    def rendered(language: str) -> list[str]:
        options = session_options(
            found.choices, lambda label, dispatch: Text(label), found.headers, language
        )
        return [
            str(option.prompt)
            for option in options
            if option is not None and option.disabled
        ]

    # The trash icon alone marks the batch, in either language (#1388).
    assert "#1354 · b-gone · 30-11 10:00 · ×" in rendered("ru")
    assert "#1354 · b-gone · 30-11 10:00 · ×" in rendered("en")


def test_a_batch_line_carries_the_deleting_label_only_by_the_batch_state() -> None:
    """#1355: the label follows the structural flag, never the text of the line."""
    from rich.text import Text

    look_alike = [(" b-x", "d-x")]
    headers = {"d-x": [HeaderLine("#1", "b-x · Удаляется")]}

    options = session_options(
        look_alike, lambda label, dispatch: Text(label), headers, "en"
    )

    lines = [
        str(option.prompt)
        for option in options
        if option is not None and option.disabled
    ]
    assert not any(line.endswith("×") for line in lines)


def test_the_confirmation_lists_what_each_level_marks_and_sends_one_selector_with_the_approval() -> (
    None
):
    from datetime import UTC, datetime

    from harness.console.tui.screens.worker_observation import (
        MARK_DELETE_COMMAND,
        MarkDeleteDialog,
        delete_targets,
        mark_delete_values,
    )

    targets = delete_targets(_trash_view(), "d-done-dev")
    assert targets is not None
    dialog = MarkDeleteDialog(targets, "en")

    assert dialog.level == "batch"
    assert dialog.listing().splitlines() == [
        "Batch: b-done",
        "batch b-done",
        "  d-done-dev",
        "  d-done-qa",
    ]
    dialog.level = "task"
    assert dialog.listing().splitlines() == [
        "Task: #1355",
        "Every closed batch of the task will be marked.",
        "batch b-done",
        "  d-done-dev",
        "  d-done-qa",
        "Live batches are not marked: b-live",
    ]
    assert MARK_DELETE_COMMAND == "batch-mark-delete"
    assert mark_delete_values(
        targets.dispatch,
        " operator ",
        " closed work ",
        datetime(2026, 12, 4, 7, 0, 1, 500, tzinfo=UTC),
    ) == {
        "dispatch": "d-done-dev",
        "approved_by": "operator",
        "approved_at": "2026-12-04T07:00:01Z",
        "reason": "closed work",
    }
    live = delete_targets(_trash_view(), "d-live")
    assert live is not None and MarkDeleteDialog(live).level == "task"


def test_a_session_shows_its_start_while_running_and_its_end_once_finished() -> None:
    """#1388: the date and time without the year; the end is the report time when there is one."""
    from harness.console.kernel.reports import ReportEntry
    from harness.console.tui.screens.worker_observation import (
        session_moment,
        session_ran,
    )

    running = _stage("d-run", "b-1", "#1", "working", "2026-12-04T08:39:10+00:00")
    report = ReportEntry(
        "d-done", "b-1", "#1", "developer", "completed", "2026-12-04T09:51:00+00:00", {}
    )
    done = StageEntry(
        "d-done",
        "b-1",
        "#1",
        "developer",
        "reported",
        "2026-12-04T09:51:00+00:00",
        report=report,
        started_at="2026-12-04T08:39:10+00:00",
    )

    assert session_moment(running) == "04-12 08:39"
    assert session_moment(done) == "04-12 09:51"
    assert session_ran(done, "ru") == "1 ч 11 мин"
    assert session_ran(running, "ru") == ""


def test_the_work_view_opens_a_running_session_of_an_open_batch_or_else_the_first_one() -> (
    None
):
    """#1388: an approved dispatch that never ran (`#1101 qa`) or a stale live status of a closed
    batch is not where the view opens: only a dispatched or working dispatch of an open batch
    is, and without one the view opens the first session of the list."""
    view = LedgerView(
        batches=[
            BatchSummary("b-1356", "#1356", "completed", "2026-12-04T08:39:00Z"),
            BatchSummary("b-1101", "#1101", "active", "2026-11-13T05:00:00Z"),
            BatchSummary("b-1097", "#1097", "abandoned", "2026-11-13T10:00:00Z"),
        ],
        stages=[
            _stage("d-1356", "b-1356", "#1356", "reported", "2026-12-04T08:40:00Z"),
            _stage("d-1101", "b-1101", "#1101", "approved", "2026-11-13T05:26:00Z"),
            _stage("d-1097", "b-1097", "#1097", "working", "2026-11-13T13:20:00Z"),
        ],
    )

    assert session_choices(view, None).default() == "d-1356"

    running = LedgerView(
        batches=[
            *view.batches,
            BatchSummary("b-1400", "#1400", "active", "2026-12-04T09:00:00Z"),
        ],
        stages=[
            *view.stages,
            _stage("d-1400", "b-1400", "#1400", "dispatched", "2026-12-04T09:01:00Z"),
        ],
    )
    assert session_choices(running, None).default() == "d-1400"


def test_the_work_view_path_names_a_batch_only_when_orchestration_scoped_it() -> None:
    """#1388: opened from Home the path is «Главная › Ход работы», whatever session is observed;
    opened for a batch from Orchestration it names that batch as a plain label."""
    from types import SimpleNamespace

    home = SimpleNamespace(batch_scope=None)
    scoped = SimpleNamespace(batch_scope="batch-1")
    snapshot = {"batch_id": "batch-other"}

    unscoped = WorkerObservationScreen._worker_crumbs(home, snapshot)  # type: ignore[arg-type]
    crumbs = WorkerObservationScreen._worker_crumbs(scoped, snapshot)  # type: ignore[arg-type]

    assert [crumb.label for crumb in unscoped] == ["Главная", "Ход работы"]
    assert [crumb.label for crumb in crumbs] == [
        "Главная",
        "Оркестрация",
        "batch-1",
        "Ход работы",
    ]
    assert not crumbs[2].is_link
