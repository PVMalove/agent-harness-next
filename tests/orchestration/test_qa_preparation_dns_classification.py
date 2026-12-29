"""Reproducing red test for #1656: QA preparation uv/Rust DNS and proxy-tunnel classification,
fail-closed environment stop, and FMEA-backed triage refusal for unconfirmed preparation failures."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.gate_runner.gate_runner import StageCommand, diagnose
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.qa_lane import _unreachable_host
from harness.orchestration.workflow import auto_policy, decisions

UV_DNS_TUNNEL_ERROR = (
    "error: Failed to fetch: `https://pypi.org/simple/pytest/`\n"
    "  Caused by: client error (Connect)\n"
    "  Caused by: tunnel error: failed to create underlying connection\n"
    "  Caused by: dns error: failed to lookup address information: Try again\n"
)


def test_qa_preparation_uv_dns_and_tunnel_classification_and_auto_policy() -> None:
    """Reproduce #1656 end-to-end across gate_runner, qa_lane, auto_policy, and decisions."""
    # 1. uv/Rust DNS and proxy-tunnel diagnostics record log:network corroboration while staying
    # fail-closed (unknown) without independent probe + project-file check evidence.
    unconfirmed = diagnose(
        "make bootstrap",
        2,
        UV_DNS_TUNNEL_ERROR,
        ("pyproject.toml", "uv.lock"),
    )
    assert unconfirmed.category == "unknown"
    assert "log:network" in unconfirmed.signals

    confirmed = diagnose(
        "make bootstrap",
        2,
        UV_DNS_TUNNEL_ERROR,
        ("pyproject.toml", "uv.lock"),
        probes=[StageCommand("probe egress", "probe egress", 6, "dns error")],
        file_checks=[
            StageCommand("uv lock --offline --check", "uv lock --offline --check", 0, "")
        ],
    )
    assert confirmed.category == "infrastructure"
    assert "log:network" in confirmed.signals

    # 2. Container egress unreachable-host detection recognises uv/Rust DNS and tunnel failures.
    confirmed_stages: JsonObject = {
        "stages": [
            {
                "stage": "preparation",
                "command": "make bootstrap",
                "result": "fail",
                "exit_code": 2,
                "diagnostics": UV_DNS_TUNNEL_ERROR,
            },
            {
                "stage": "environment-probe",
                "command": "probe egress",
                "result": "fail",
                "exit_code": 6,
                "diagnostics": "dns error: failed to lookup address information",
            },
            {
                "stage": "project-file-check",
                "command": "uv lock --offline --check",
                "result": "pass",
                "exit_code": 0,
            },
        ],
        "failed_stage": "preparation",
        "code_checks_started": "not_started",
        "diagnosis": confirmed.record(),
    }
    assert (
        _unreachable_host(confirmed_stages, ["files.pythonhosted.org", "pypi.org"])
        == "pypi.org"
    )

    # 3. Confirmed QA preparation environment failures classify as qa-environment-failure under auto.
    confirmed_report: JsonObject = {
        "outcome": "blocked",
        "checks_run": [
            {"command": "make verify", "result": "not_run", "evidence": "not reached"}
        ],
        "qa_stages": confirmed_stages,
    }
    env_stop = auto_policy.environment_stop("qa", confirmed_report, Path("/work/repo"))
    assert env_stop is not None
    assert (env_stop.category, env_stop.reason) == (
        "no-automatic-route",
        "qa-environment-failure",
    )
    assert env_stop.evidence["command"] == "make bootstrap"
    failure = env_stop.evidence["failure"]
    assert isinstance(failure, dict)
    assert failure["domain"] == "environment_preparation"
    assert failure["method"] == "structured"

    # 4. Unconfirmed QA preparation failures remain fail-closed (not qa-environment-failure),
    # carry an FMEA entry on refusal, and stop as unknown-reason instead of abandon-dead-end.
    unconfirmed_stages: JsonObject = {
        "stages": [
            {
                "stage": "preparation",
                "command": "make bootstrap",
                "result": "fail",
                "exit_code": 2,
                "diagnostics": UV_DNS_TUNNEL_ERROR,
            },
        ],
        "failed_stage": "preparation",
        "code_checks_started": "not_started",
        "diagnosis": unconfirmed.record(),
    }
    unconfirmed_report: JsonObject = {
        "outcome": "blocked",
        "checks_run": [
            {"command": "make verify", "result": "not_run", "evidence": "not reached"}
        ],
        "qa_stages": unconfirmed_stages,
    }
    assert (
        auto_policy.environment_stop("qa", unconfirmed_report, Path("/work/repo"))
        is None
    )

    with pytest.raises(decisions.UnprovenFailureError) as raised:
        decisions._retry_routing(
            "qa",
            unconfirmed_report,
            dispatch_candidate="a",
            current_candidate="a",
            explicit_category=None,
        )
    assert raised.value.fmea is not None

    stop = auto_policy.finish(
        None, raised.value, budget_exhausted=False, bug_ticket=None
    )
    assert stop is not None
    assert (stop.category, stop.reason) == ("no-automatic-route", "unknown-reason")
    assert stop.evidence.get("fmea") == raised.value.fmea.value
