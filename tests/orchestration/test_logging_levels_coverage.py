"""Coverage and logging_levels tests for Python orchestration telemetry (#1597)."""

from __future__ import annotations

import argparse
import io
import json
import logging
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from harness.console.backend.domain.logs import (
    LEVEL_TO_STDLIB,
    LogEvent,
    _LOG_CONTEXT as console_log_context_var,
    current_log_context as console_current_log_context,
    effective_minimum_level,
    log_context as console_log_context,
)
from harness.console.backend.infrastructure.logging_setup import configure_logging
from harness.orchestration import coordinator
from harness.orchestration.contract import (
    DEFAULT_LOGGING_OVERRIDES,
    LOGGING_ENRICH_FIELDS,
    LOGGING_SOURCE_CONTEXT_PATTERN,
)
from harness.orchestration.core import config as core_config
from harness.orchestration.core import logging_context as orch_log_ctx
from harness.orchestration.core import scope as core_scope
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow import delivery, fix_forward, integration, reports

REPO_ROOT = Path(__file__).resolve().parents[2]


class _CollectingSink:
    def __init__(self) -> None:
        self.events: list[LogEvent] = []

    def publish(self, event: LogEvent) -> None:
        self.events.append(event)


def _attach_all_sinks(
    tmp_path: Path,
    sink: _CollectingSink,
    *,
    overrides: dict[str, str] | None = None,
    secret: str | None = None,
    redirect_in_tui: bool = False,
) -> object:
    return configure_logging(
        tmp_path,
        sink=sink,
        secret_supplier=(lambda: (secret,) if secret else ()),
        config={
            "minimum_level": {
                "default": "Debug",
                "override": overrides
                if overrides is not None
                else dict(DEFAULT_LOGGING_OVERRIDES),
            },
            "enrich": list(LOGGING_ENRICH_FIELDS),
            "redact_secrets": True,
            "redirect_in_tui": redirect_in_tui,
            "write_to": {"file": {"enabled": True}, "sqlite": {"enabled": True}},
        },
    )


def _assert_warn_or_error(
    events: list[LogEvent], expected_event: str, expected_context: str | None = None
) -> list[LogEvent]:
    matched = [e for e in events if e.properties.get("event") == expected_event]
    assert matched, f"Expected event={expected_event!r}, got {[e.properties.get('event') for e in events]}"
    for entry in matched:
        assert (
            LEVEL_TO_STDLIB[entry.level] >= 30
        ), f"Event {expected_event!r} logged at {entry.level}, expected Warning/Error"
        assert LOGGING_SOURCE_CONTEXT_PATTERN.fullmatch(entry.source_context)
        if expected_context is not None:
            assert entry.source_context == expected_context
    return matched


def test_unified_contextvar_shares_all_seven_enrich_fields(tmp_path: Path) -> None:
    assert console_log_context_var is orch_log_ctx._LOG_CONTEXT
    assert orch_log_ctx.ENRICH_FIELDS == tuple(LOGGING_ENRICH_FIELDS)

    sink = _CollectingSink()
    handle = _attach_all_sinks(tmp_path, sink, redirect_in_tui=True)
    try:
        with orch_log_ctx.log_context(
            saga_id="saga-1",
            step_id="step-1",
            epic_id="epic-1",
            batch_id="batch-1",
            dispatch_id="dispatch-1",
            ticket="#1597",
            correlation_id="corr-outer",
        ):
            with console_log_context(
                step_id="step-nested", correlation_id="corr-inner"
            ):
                assert orch_log_ctx.current_log_context()["saga_id"] == "saga-1"
                assert orch_log_ctx.current_log_context()["step_id"] == "step-nested"
                assert console_current_log_context()["correlation_id"] == "corr-inner"
                orch_log_ctx.log_guard_event(
                    logging.getLogger("harness.orchestration.test"),
                    "test.nested_context",
                    "nested context check",
                    level=logging.WARNING,
                    source_context="harness.orchestration.test",
                )
            assert console_current_log_context()["step_id"] == "step-1"
            assert console_current_log_context()["correlation_id"] == "corr-outer"
    finally:
        handle.close()  # type: ignore[attr-defined]

    matched = _assert_warn_or_error(sink.events, "test.nested_context")
    ev = matched[0]
    assert ev.saga_id == "saga-1"
    assert ev.step_id == "step-nested"
    assert ev.epic_id == "epic-1"
    assert ev.batch_id == "batch-1"
    assert ev.dispatch_id == "dispatch-1"
    assert ev.ticket == "#1597"
    assert ev.correlation_id == "corr-inner"


def test_bind_cli_handler_and_null_handler_keep_stderr_clean(tmp_path: Path) -> None:
    sink = _CollectingSink()
    handle = _attach_all_sinks(tmp_path, sink, redirect_in_tui=True)
    try:

        def failing(args: argparse.Namespace) -> dict[str, object]:
            assert orch_log_ctx.current_log_context()["batch_id"] == "batch-42"
            assert orch_log_ctx.current_log_context()["dispatch_id"] == "dispatch-42"
            assert orch_log_ctx.current_log_context()["correlation_id"].startswith(
                "cli-"
            )
            raise CoordinatorError("boom", remedy="fix it")

        wrapped = orch_log_ctx.bind_cli_handler(
            failing, command="batch", subcommand="show"
        )
        ns = argparse.Namespace(batch="batch-42", dispatch="dispatch-42")
        with pytest.raises(CoordinatorError, match="boom"):
            wrapped(ns)
    finally:
        handle.close()  # type: ignore[attr-defined]

    matched = _assert_warn_or_error(
        sink.events, "cli.handler_error", "harness.orchestration.cli"
    )
    assert matched[0].batch_id == "batch-42"
    assert matched[0].dispatch_id == "dispatch-42"

    # Standalone subprocess without handlers must not emit logging.lastResort stderr noise.
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import logging; "
                "import harness.orchestration.core.logging_context as lc; "
                "lc.log_guard_event(logging.getLogger('harness.orchestration.cli'), "
                "'cli.test', 'silent standalone warning')"
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stderr == ""


def test_longest_prefix_segment_boundary_and_poll_suppression(tmp_path: Path) -> None:
    assert (
        effective_minimum_level(
            "Debug", DEFAULT_LOGGING_OVERRIDES, "harness.orchestration.poll.wait"
        )
        == "Warning"
    )
    assert (
        effective_minimum_level(
            "Debug", DEFAULT_LOGGING_OVERRIDES, "harness.orchestration.poll_v2"
        )
        == "Debug"
    )

    sink = _CollectingSink()
    handle = _attach_all_sinks(tmp_path, sink, redirect_in_tui=True)
    try:
        logging.getLogger("harness.orchestration.poll.dispatch_wait").debug(
            "suppressed poll tick",
            extra={"source_context": "harness.orchestration.poll.dispatch_wait"},
        )
        logging.getLogger("harness.orchestration.poll_v2").debug(
            "allowed poll_v2 tick",
            extra={"source_context": "harness.orchestration.poll_v2"},
        )
    finally:
        handle.close()  # type: ignore[attr-defined]

    assert not any(
        e.source_context == "harness.orchestration.poll.dispatch_wait"
        for e in sink.events
    )
    assert any(e.source_context == "harness.orchestration.poll_v2" for e in sink.events)


def test_orchestration_guards_log_warn_or_error_and_redact_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "ghp_supersecret1597TOKENvalueXYZ123"
    sink = _CollectingSink()
    stderr_capture = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr_capture)
    handle = _attach_all_sinks(tmp_path, sink, secret=secret, redirect_in_tui=False)
    try:
        with pytest.raises(CoordinatorError):
            core_config._reject_sensitive({"api_token": secret}, "test.config")
        with pytest.raises(CoordinatorError):
            core_config._approval_policy({"approval_policy": "bogus"})
        with pytest.raises(CoordinatorError):
            core_config._autopilot_policy({"autopilot_policy": {"profile": "bad"}})
        with pytest.raises(CoordinatorError):
            core_config._logging_config(
                {"logging": {"minimum_level": {"default": "Loud"}}}
            )
        with pytest.raises(CoordinatorError):
            core_scope.scope_extensions(
                {"batch_id": "batch-s1", "scope_extensions": "nope"}
            )
        with pytest.raises(CoordinatorError):
            delivery._validate_checkout(tmp_path / "missing-checkout", "abc", None, [])
        assert not fix_forward.verify_trusted_fix_source(
            author="spoof", author_association="NONE", trusted_actors=["owner"]
        )
        assert not fix_forward.check_fix_chain_limit(
            steps_taken=5, max_fix_chain_steps=2
        )["allowed"]
        with pytest.raises(CoordinatorError):
            integration.require_ticket_merge_target("master", "master")
        with pytest.raises(CoordinatorError):
            reports._validate_report(
                {"bad": secret},
                {
                    "dispatch_id": "d-1",
                    "batch_id": "b-1",
                    "ticket": "#1597",
                    "role": "developer",
                },
                {"mode": "write", "name": "developer"},
            )
        linked = tmp_path / "linked"
        linked.mkdir()
        (linked / ".git").write_text(
            "gitdir: /main/.git/worktrees/linked\n", encoding="utf-8"
        )
        with pytest.raises(CoordinatorError):
            coordinator._refuse_linked_worktree(linked)
    finally:
        handle.close()  # type: ignore[attr-defined]

    for event_name, ctx in (
        ("config.sensitive_value_rejected", "harness.orchestration.core.config"),
        ("config.approval_policy_invalid", "harness.orchestration.core.config"),
        ("config.autopilot_policy_invalid", "harness.orchestration.core.config"),
        ("config.logging_config_invalid", "harness.orchestration.core.config"),
        ("scope.extension_invalid", "harness.orchestration.core.scope"),
        ("delivery.checkout_invalid", "harness.orchestration.workflow.delivery"),
        ("fix_forward.untrusted_source", "harness.orchestration.workflow.fix_forward"),
        (
            "fix_forward.chain_limit_exceeded",
            "harness.orchestration.workflow.fix_forward",
        ),
        (
            "integration.target_branch_refused",
            "harness.orchestration.workflow.integration",
        ),
        ("report.validation_failed", "harness.orchestration.workflow.reports"),
        ("cli.linked_worktree_refused", "harness.orchestration.cli"),
    ):
        _assert_warn_or_error(sink.events, event_name, ctx)

    # Verify secret redaction across stream sink, stderr, CLEF files, and SQLite.
    for ev in sink.events:
        assert secret not in json.dumps(ev.to_wire())
    assert secret not in stderr_capture.getvalue()

    logs_dir = tmp_path / ".harness" / ".sandboxes" / "logs" / "console"
    clef_files = list(logs_dir.glob("*.clef.jsonl"))
    assert clef_files
    for path in clef_files:
        assert secret not in path.read_text(encoding="utf-8")

    db_path = logs_dir / "telemetry.sqlite3"
    assert db_path.is_file()
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT message, properties_json FROM telemetry_logs"
        ).fetchall()
    assert rows
    for msg, props in rows:
        assert secret not in msg
        assert secret not in (props or "")


def test_changelog_fragment_1597_matches_adr_0053_format() -> None:
    fragment = REPO_ROOT / "changelog.d" / "1597.md"
    if not fragment.is_file():
        changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        assert "(#1597)" in changelog
        return
    text = fragment.read_text(encoding="utf-8")
    match = re.match(
        r"\A---\nbump: (patch|minor|major)\ncategory: (Breaking Changes|Added|Changed|Deprecated|Removed|Fixed|Security)\n---\n\n- \*\*\[[^\]]+\]:\*\* .+ \(#1597\)\n\Z",
        text,
        re.DOTALL,
    )
    assert match is not None, f"Unexpected changelog fragment format: {text!r}"
