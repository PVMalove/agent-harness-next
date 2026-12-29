"""FMEA qa-preparation-unconfirmed (#1656): unconfirmed QA preparation failure emits the
catalogued FMEA entry, stops auto batches as unknown-reason, and recovers through independent
probes/checks or explicit --reason-category triage."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.gate_runner.gate_runner import StageCommand, diagnose
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.workflow import auto_policy, decisions

UV_DNS_ERROR = (
    "error: Failed to fetch: `https://pypi.org/simple/pytest/`\n"
    "  Caused by: tunnel error: failed to create underlying connection\n"
    "  Caused by: dns error: failed to lookup address information: Try again\n"
)


@pytest.mark.fmea
def test_qa_preparation_unconfirmed_emits_fmea_and_recovers() -> None:
    entry = find_entry(FmeaId.QA_PREPARATION_UNCONFIRMED)
    assert entry is not None
    assert "--reason-category" in entry.recovery
    assert "qa_environment_probes" in entry.recovery
    assert "qa_project_file_checks" in entry.recovery

    # 1. Without independent probes/checks, preparation failure stays unknown and emits FMEA.
    unconfirmed_diag = diagnose(
        "make bootstrap", 2, UV_DNS_ERROR, ("pyproject.toml", "uv.lock")
    )
    assert unconfirmed_diag.category == "unknown"
    unconfirmed_report: JsonObject = {
        "outcome": "blocked",
        "qa_stages": {
            "stages": [
                {
                    "stage": "preparation",
                    "command": "make bootstrap",
                    "result": "fail",
                    "exit_code": 2,
                    "diagnostics": UV_DNS_ERROR,
                }
            ],
            "failed_stage": "preparation",
            "code_checks_started": "not_started",
            "diagnosis": unconfirmed_diag.record(),
        },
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
    assert raised.value.fmea is FmeaId.QA_PREPARATION_UNCONFIRMED
    assert raised.value.remedy == entry.recovery

    stop = auto_policy.finish(
        None, raised.value, budget_exhausted=False, bug_ticket=None
    )
    assert stop is not None
    assert (stop.category, stop.reason) == ("no-automatic-route", "unknown-reason")
    assert stop.evidence["fmea"] == FmeaId.QA_PREPARATION_UNCONFIRMED.value

    # 2. Recovery A: operator triage names --reason-category explicitly.
    triaged = decisions._retry_routing(
        "qa",
        unconfirmed_report,
        dispatch_candidate="a",
        current_candidate="a",
        explicit_category="verification-infrastructure",
    )
    assert triaged["route"] == "same-candidate-rerun"
    assert triaged["next_role"] == "qa"

    # 3. Recovery B: configuring independent probe + offline lockfile check confirms infrastructure.
    confirmed_diag = diagnose(
        "make bootstrap",
        2,
        UV_DNS_ERROR,
        ("pyproject.toml", "uv.lock"),
        probes=[StageCommand("probe egress", "probe egress", 6, "dns error")],
        file_checks=[
            StageCommand("uv lock --offline --check", "uv lock --offline --check", 0, "")
        ],
    )
    assert confirmed_diag.category == "infrastructure"
    confirmed_report: JsonObject = {
        "outcome": "blocked",
        "qa_stages": {
            "stages": [
                {
                    "stage": "preparation",
                    "command": "make bootstrap",
                    "result": "fail",
                    "exit_code": 2,
                    "diagnostics": UV_DNS_ERROR,
                },
                {
                    "stage": "environment-probe",
                    "command": "probe egress",
                    "result": "fail",
                    "exit_code": 6,
                    "diagnostics": "dns error",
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
            "diagnosis": confirmed_diag.record(),
        },
    }
    env_stop = auto_policy.environment_stop("qa", confirmed_report, Path("/work/repo"))
    assert env_stop is not None
    assert (env_stop.category, env_stop.reason) == (
        "no-automatic-route",
        "qa-environment-failure",
    )
    assert env_stop.evidence["failure"]["domain"] == "environment_preparation"
