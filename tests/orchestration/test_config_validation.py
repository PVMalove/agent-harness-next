"""Public configuration CLI behavior, with real parsers, manifests and storage."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from harness.console.kernel.configuration import default_document
from harness.json_types import JsonObject

PACKAGE = Path(__file__).resolve().parents[2]
COORDINATOR = PACKAGE / "harness/orchestration/coordinator.py"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / ".harness").mkdir(parents=True)
    shutil.copytree(
        PACKAGE / "harness/orchestration/roles",
        root / ".harness/orchestration/roles",
    )
    (root / ".harness/project.json").write_text(
        json.dumps(default_document(root, "project.json")), encoding="utf-8"
    )
    shutil.copyfile(
        PACKAGE / "harness/orchestration.example.json",
        root / ".harness/orchestration.json",
    )
    return root


def run_cli(project: Path, *flags: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(COORDINATOR),
            "config",
            "validate",
            "--repo",
            str(project),
            *flags,
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )


def read_config(project: Path) -> JsonObject:
    value: JsonObject = json.loads(
        (project / ".harness/orchestration.json").read_bytes()
    )
    return value


def write_config(project: Path, value: JsonObject) -> None:
    (project / ".harness/orchestration.json").write_text(
        json.dumps(value), encoding="utf-8"
    )


def test_runtime_normalizes_config_enum_and_reports_warning_without_writing(
    project: Path,
) -> None:
    authored = read_config(project)
    authored["assignment_plans"]["architect"]["runtimes"]["claude"]["effort"] = " HIGH "
    write_config(project, authored)
    before = (project / ".harness/orchestration.json").read_bytes()

    result = run_cli(project, "--json")

    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert output["valid"] is True
    assert (
        output["document"]["assignment_plans"]["architect"]["runtimes"]["claude"][
            "effort"
        ]
        == "high"
    )
    assert (
        output["diagnostics"][0]["pointer"]
        == "/assignment_plans/architect/runtimes/claude/effort"
    )
    assert output["diagnostics"][0]["severity"] == "warning"
    assert (project / ".harness/orchestration.json").read_bytes() == before


def test_partial_policy_is_validated_without_discarding_authored_values(
    project: Path,
) -> None:
    write_config(
        project,
        {
            "approval_policy": " MANUAL-ALL ",
            "retry_policy": {"max_developer_retries": 0},
        },
    )

    result = run_cli(project, "--json")

    assert result.returncode == 0, result.stdout + result.stderr
    output = json.loads(result.stdout)
    assert output["document"]["approval_policy"] == "manual_all"
    assert output["document"]["retry_policy"]["max_developer_retries"] == 0


def test_duplicate_json_keys_are_fatal_before_normalization(project: Path) -> None:
    path = project / ".harness/orchestration.json"
    path.write_text('{"approval_policy":"manual_all","approval_policy":"auto"}')

    result = run_cli(project, "--json")

    assert result.returncode == 2
    output = json.loads(result.stdout)
    assert output["valid"] is False
    assert "duplicate" in output["diagnostics"][0]["message"]
    assert output["document"] is None


def test_fix_preview_and_apply_use_a_backup_without_losing_authored_values(
    project: Path,
) -> None:
    authored = read_config(project)
    authored["assignment_plans"]["architect"]["runtimes"]["claude"]["effort"] = " HIGH "
    write_config(project, authored)
    before = (project / ".harness/orchestration.json").read_bytes()

    preview = run_cli(project, "--fix", "--dry-run", "--json")

    assert preview.returncode == 0, preview.stderr
    assert "HIGH" in json.loads(preview.stdout)["diff"]
    assert (project / ".harness/orchestration.json").read_bytes() == before
    assert not (project / ".harness/config_versions").exists()

    applied = run_cli(project, "--fix", "--json")

    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert (
        read_config(project)["assignment_plans"]["architect"]["runtimes"]["claude"][
            "effort"
        ]
        == "high"
    )
    backup_id = json.loads(applied.stdout)["backup_version"]
    assert (
        project / ".harness/config_versions" / backup_id / "orchestration.json"
    ).read_bytes() == before


def test_schema_diagnostics_aggregate_exact_nested_pointers(project: Path) -> None:
    authored = read_config(project)
    authored["assignment_plans"]["architect"]["runtimes"]["claude"]["effort"] = "hgh"
    authored["concurrency_budget"] = False
    write_config(project, authored)

    result = run_cli(project, "--json")

    assert result.returncode == 2
    diagnostics = json.loads(result.stdout)["diagnostics"]
    by_pointer = {entry["pointer"]: entry for entry in diagnostics}
    assert "/concurrency_budget" in by_pointer
    assert (
        by_pointer["/assignment_plans/architect/runtimes/claude/effort"][
            "received_redacted"
        ]
        == "hgh"
    )
    assert (
        "high"
        in by_pointer["/assignment_plans/architect/runtimes/claude/effort"]["expected"][
            "enum"
        ]
    )


@pytest.mark.parametrize("value", ["hgh", None, ["high"], {"value": "high"}])
def test_unknown_or_nonstring_effort_is_never_fixed(
    project: Path, value: object
) -> None:
    authored = read_config(project)
    authored["assignment_plans"]["architect"]["runtimes"]["claude"]["effort"] = value
    write_config(project, authored)
    before = (project / ".harness/orchestration.json").read_bytes()

    result = run_cli(project, "--fix", "--json")

    assert result.returncode == 2
    assert json.loads(result.stdout)["document"] is None
    assert (project / ".harness/orchestration.json").read_bytes() == before
    assert not (project / ".harness/config_versions").exists()


def test_canonical_mode_refuses_normalizable_spelling(project: Path) -> None:
    authored = read_config(project)
    authored["approval_policy"] = " MANUAL-ALL "
    write_config(project, authored)

    result = run_cli(project, "--canonical", "--json")

    assert result.returncode == 2
    entry = json.loads(result.stdout)["diagnostics"][0]
    assert entry["pointer"] == "/approval_policy"
    assert entry["suggestion"] == "manual_all"


def test_fallback_cycle_is_fatal(project: Path) -> None:
    authored = read_config(project)
    authored["provider_profiles"]["claude-profile"]["fallback"] = ["claude-profile"]
    write_config(project, authored)

    result = run_cli(project, "--json")

    assert result.returncode == 2
    assert "cycle" in result.stdout


def test_secret_diagnostics_do_not_echo_authored_values(project: Path) -> None:
    write_config(project, {"secret": "private-test-value"})

    result = run_cli(project, "--fix", "--json")

    assert result.returncode == 2
    assert "private-test-value" not in result.stdout + result.stderr
    assert json.loads(result.stdout)["document"] is None


def test_ids_and_model_names_keep_their_authored_spelling(project: Path) -> None:
    authored = read_config(project)
    authored["assignment_plans"]["architect"]["runtimes"]["claude"]["model"] = (
        "My.Model"
    )
    write_config(project, authored)

    result = run_cli(project, "--json")

    assert result.returncode == 0
    assert (
        json.loads(result.stdout)["document"]["assignment_plans"]["architect"][
            "runtimes"
        ]["claude"]["model"]
        == "My.Model"
    )


@pytest.mark.parametrize(
    "raw", [b"{", b"[" * 70 + b"0" + b"]" * 70, b'{"concurrency_budget":NaN}']
)
def test_malformed_nonfinite_or_deep_json_fails_safely(
    project: Path, raw: bytes
) -> None:
    (project / ".harness/orchestration.json").write_bytes(raw)

    result = run_cli(project, "--json")

    assert result.returncode == 2
    assert "Traceback" not in result.stdout + result.stderr
    assert json.loads(result.stdout)["valid"] is False


def test_corrupt_installed_schema_returns_diagnostics_without_a_traceback(
    project: Path,
) -> None:
    (project / ".harness/orchestration/orchestration.schema.json").write_text("{")

    result = run_cli(project, "--json")

    assert result.returncode == 2
    assert "Traceback" not in result.stdout + result.stderr
    output = json.loads(result.stdout)
    assert output["valid"] is False
    assert output["diagnostics"][0]["code"] == "config-schema"


def test_partial_policy_fix_is_accepted_by_the_storage_validator(project: Path) -> None:
    write_config(project, {"approval_policy": " MANUAL-ALL "})

    result = run_cli(project, "--fix", "--json")

    assert result.returncode == 0, result.stdout + result.stderr
    assert read_config(project) == {"approval_policy": "manual_all"}


@pytest.mark.parametrize(
    "field",
    [
        "developer_verification_commands",
        "communication_policy",
        "attention_policy",
        "qa_preparation",
        "extensions",
    ],
)
def test_direct_contract_and_cli_both_reject_optional_null(
    project: Path, field: str
) -> None:
    from harness.orchestration.contract import configuration_problems

    authored = read_config(project)
    authored[field] = None
    write_config(project, authored)
    assert configuration_problems(authored, project / ".harness/orchestration/roles")
    assert run_cli(project, "--json").returncode == 2


def test_health_rejects_duplicate_json_keys(project: Path) -> None:
    from harness.orchestration.contract import health_problems

    path = project / ".harness/orchestration.json"
    path.write_text('{"approval_policy":"auto","approval_policy":"manual_all"}')
    assert any(
        "duplicate" in problem
        for problem in health_problems(path, project / ".harness/orchestration/roles")
    )


def test_incomplete_installed_registry_returns_safe_diagnostics(
    project: Path, tmp_path: Path
) -> None:
    package = tmp_path / "installed" / "harness"
    shutil.copytree(
        PACKAGE / "harness", package, ignore=shutil.ignore_patterns("__pycache__")
    )
    registry = package / "orchestration/system_fields.v1.json"
    document = json.loads(registry.read_bytes())
    del document["fields"]["config.approval_policy"]
    registry.write_text(json.dumps(document))
    result = subprocess.run(
        [
            sys.executable,
            str(package / "orchestration/coordinator.py"),
            "config",
            "validate",
            "--repo",
            str(project),
            "--json",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 2
    assert "Traceback" not in result.stdout + result.stderr
    output = json.loads(result.stdout)
    assert output["valid"] is False
    assert output["diagnostics"][0]["code"] == "config-contract"


def test_unresolved_installed_schema_reference_returns_diagnostics(
    project: Path,
) -> None:
    (project / ".harness/orchestration/orchestration.schema.json").write_text(
        '{"$ref":"#/definitions/missing"}'
    )
    result = run_cli(project, "--json")
    assert result.returncode == 2
    assert "Traceback" not in result.stdout + result.stderr
    assert json.loads(result.stdout)["valid"] is False


def test_overlapping_alias_rule_is_diagnosed_without_guessing(
    project: Path, tmp_path: Path
) -> None:
    package = tmp_path / "installed" / "harness"
    shutil.copytree(
        PACKAGE / "harness", package, ignore=shutil.ignore_patterns("__pycache__")
    )
    registry = package / "orchestration/system_fields.v1.json"
    document = json.loads(registry.read_bytes())
    values = document["fields"]["config.approval_policy"]["values"]
    values["manual-all"] = values["manual_all"]
    registry.write_text(json.dumps(document))
    authored = read_config(project)
    authored["approval_policy"] = " MANUAL-ALL "
    write_config(project, authored)
    before = (project / ".harness/orchestration.json").read_bytes()
    result = subprocess.run(
        [
            sys.executable,
            str(package / "orchestration/coordinator.py"),
            "config",
            "validate",
            "--repo",
            str(project),
            "--fix",
            "--json",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 2
    assert json.loads(result.stdout)["diagnostics"][0]["code"] == "config-ambiguous"
    assert (project / ".harness/orchestration.json").read_bytes() == before


def test_lease_ttl_seconds_is_an_optional_integer_from_one_second_to_a_day(
    project: Path,
) -> None:
    from harness.orchestration.contract import configuration_problems
    from harness.orchestration.core.config import _lease_ttl

    roles = project / ".harness/orchestration/roles"
    authored = read_config(project)
    assert _lease_ttl(authored) == 300
    for valid in (1, 300, 86_400):
        assert not configuration_problems(
            {**authored, "lease_ttl_seconds": valid}, roles
        )
        assert _lease_ttl({"lease_ttl_seconds": valid}) == valid
    for invalid in (0, 86_401, "300", True, 1.5):
        problems = configuration_problems(
            {**authored, "lease_ttl_seconds": invalid}, roles
        )
        assert any("lease_ttl_seconds" in problem for problem in problems), invalid
    write_config(project, {**authored, "lease_ttl_seconds": 0})
    assert run_cli(project, "--json").returncode == 2


def test_pre_qa_commands_are_project_configuration(project: Path) -> None:
    authored = read_config(project)
    authored["pre_qa_commands"] = ["python check_compatibility.py"]
    write_config(project, authored)

    result = run_cli(project, "--json")

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout)["document"]["pre_qa_commands"] == [
        "python check_compatibility.py"
    ]


def _without_risk_triggers(manifest: Path) -> None:
    lines = manifest.read_text(encoding="utf-8").split("\n")
    start = lines.index("risk_triggers:")
    end = start + 1
    while lines[end].startswith("  - "):
        end += 1
    manifest.write_text("\n".join(lines[:start] + lines[end:]), encoding="utf-8")


def test_only_the_code_review_manifest_needs_risk_triggers(project: Path) -> None:
    """#1234: only the code-review triggers route anything, so other roles may omit the field."""
    from harness.orchestration.contract import configuration_problems

    roles = project / ".harness/orchestration/roles"
    authored = read_config(project)
    _without_risk_triggers(roles / "developer.md")
    assert not configuration_problems(authored, roles)
    _without_risk_triggers(roles / "code-review.md")
    problems = configuration_problems(authored, roles)
    assert any(
        "code-review" in problem and "risk trigger" in problem for problem in problems
    )


def test_context_package_policy_precedent_card_limits_validation(project: Path) -> None:
    from harness.orchestration.core.config import _context_package_policy

    authored = read_config(project)
    # Omitted fields stay valid and resolve to defaults 5 and 10000
    authored_without = dict(authored)
    policy_without = dict(authored_without.get("context_package_policy", {}))
    policy_without.pop("max_precedent_cards", None)
    policy_without.pop("precedent_cards_max_tokens", None)
    authored_without["context_package_policy"] = policy_without
    write_config(project, authored_without)
    assert run_cli(project, "--json").returncode == 0
    resolved_defaults = _context_package_policy(authored_without)
    assert resolved_defaults["max_precedent_cards"] == 5
    assert resolved_defaults["precedent_cards_max_tokens"] == 10_000

    # Zero is permitted to disable cards explicitly
    authored_zero = dict(authored)
    authored_zero["context_package_policy"] = {
        **policy_without,
        "max_precedent_cards": 0,
        "precedent_cards_max_tokens": 0,
    }
    write_config(project, authored_zero)
    assert run_cli(project, "--json").returncode == 0
    resolved_zero = _context_package_policy(authored_zero)
    assert resolved_zero["max_precedent_cards"] == 0
    assert resolved_zero["precedent_cards_max_tokens"] == 0

    # Positive values are accepted
    authored_pos = dict(authored)
    authored_pos["context_package_policy"] = {
        **policy_without,
        "max_precedent_cards": 3,
        "precedent_cards_max_tokens": 4000,
    }
    write_config(project, authored_pos)
    assert run_cli(project, "--json").returncode == 0
    resolved_pos = _context_package_policy(authored_pos)
    assert resolved_pos["max_precedent_cards"] == 3
    assert resolved_pos["precedent_cards_max_tokens"] == 4000

    # Negative values are rejected by schema
    for field in ("max_precedent_cards", "precedent_cards_max_tokens"):
        authored_neg = dict(authored)
        authored_neg["context_package_policy"] = {**policy_without, field: -1}
        write_config(project, authored_neg)
        result = run_cli(project, "--json")
        assert result.returncode == 2, field


def test_auto_pilot_alias_and_constraints(project: Path) -> None:
    from harness.orchestration.core.config import _approval_policy
    from harness.orchestration.core.utils import CoordinatorError

    write_config(
        project,
        {
            "approval_policy": " AUTO-PILOT ",
            "worker_attestation_required": True,
            "human_approval_gate": "trusted",
        },
    )
    result = run_cli(project, "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    output = json.loads(result.stdout)
    assert output["document"]["approval_policy"] == "auto_pilot"
    assert _approval_policy(output["document"]) == "auto_pilot"

    with pytest.raises(CoordinatorError, match="auto_pilot"):
        _approval_policy(
            {
                "approval_policy": "auto_pilot",
                "human_approval_gate": "tty",
                "worker_attestation_required": True,
            }
        )

    write_config(project, {"approval_policy": "auto_pilot"})
    missing_att = run_cli(project, "--json")
    assert missing_att.returncode == 2
    assert "worker_attestation_required" in missing_att.stdout


def test_autopilot_policy_defaults_valid_and_invalid(project: Path) -> None:
    from harness.orchestration.contract import configuration_problems
    from harness.orchestration.core.config import _autopilot_policy
    from harness.orchestration.core.utils import CoordinatorError

    roles = project / ".harness/orchestration/roles"
    authored = read_config(project)

    # Legacy config without autopilot_policy gets documented defaults
    assert not configuration_problems(authored, roles)
    defaults = _autopilot_policy(authored)
    assert defaults == {
        "profile": "prod",
        "on_ticket_failure": "stop",
        "auto_accept_risk_triggers": [],
        "max_fix_chain_steps": 3,
        "veto_breaker_threshold": 3,
        "platform_breaker": {
            "enabled": True,
            "failure_threshold": 3,
            "window_seconds": 600,
        },
        "final_pr_mode": "draft",
        "budget_ceiling": {
            "max_tickets": 20,
            "max_total_dispatches": 200,
            "max_wall_seconds": 28800,
        },
    }
    # Defaults must be fresh copies
    defaults["auto_accept_risk_triggers"].append("outbox")
    defaults["platform_breaker"]["enabled"] = False
    assert _autopilot_policy(authored)["auto_accept_risk_triggers"] == []
    assert _autopilot_policy(authored)["platform_breaker"]["enabled"] is True

    # Full valid section with all 8 fields
    full = {
        "profile": "stage",
        "on_ticket_failure": "defer",
        "auto_accept_risk_triggers": ["api-public-contract", "transactions"],
        "max_fix_chain_steps": 5,
        "veto_breaker_threshold": 2,
        "platform_breaker": {
            "enabled": False,
            "failure_threshold": 4,
            "window_seconds": 900,
        },
        "final_pr_mode": "ready",
        "budget_ceiling": {
            "max_tickets": 10,
            "max_total_dispatches": 100,
            "max_wall_seconds": 3600,
        },
    }
    assert not configuration_problems({**authored, "autopilot_policy": full}, roles)
    assert _autopilot_policy({**authored, "autopilot_policy": full}) == full
    write_config(project, {**authored, "autopilot_policy": full})
    result = run_cli(project, "--json")
    assert result.returncode == 0, result.stdout + result.stderr

    # Partial section preserves documented defaults for omitted fields
    partial = {
        "profile": "dev",
        "platform_breaker": {"failure_threshold": 7},
        "budget_ceiling": {"max_tickets": 5},
    }
    resolved_partial = _autopilot_policy({**authored, "autopilot_policy": partial})
    assert resolved_partial["profile"] == "dev"
    assert resolved_partial["on_ticket_failure"] == "stop"
    assert resolved_partial["platform_breaker"] == {
        "enabled": True,
        "failure_threshold": 7,
        "window_seconds": 600,
    }
    assert resolved_partial["budget_ceiling"] == {
        "max_tickets": 5,
        "max_total_dispatches": 200,
        "max_wall_seconds": 28800,
    }

    # Invalid cases must fail in both contract.configuration_problems and _autopilot_policy
    invalid_cases: list[tuple[object, str]] = [
        ("invalid", "autopilot_policy"),
        (None, "autopilot_policy"),
        ({"unknown_field": 1}, "unknown_field"),
        ({"profile": "staging"}, "profile"),
        ({"on_ticket_failure": "retry"}, "on_ticket_failure"),
        ({"auto_accept_risk_triggers": "outbox"}, "auto_accept_risk_triggers"),
        (
            {"auto_accept_risk_triggers": ["unknown-trigger"]},
            "auto_accept_risk_triggers",
        ),
        (
            {"auto_accept_risk_triggers": ["outbox", "outbox"]},
            "auto_accept_risk_triggers",
        ),
        ({"max_fix_chain_steps": 0}, "max_fix_chain_steps"),
        ({"max_fix_chain_steps": True}, "max_fix_chain_steps"),
        ({"max_fix_chain_steps": 1.5}, "max_fix_chain_steps"),
        ({"veto_breaker_threshold": -1}, "veto_breaker_threshold"),
        ({"veto_breaker_threshold": False}, "veto_breaker_threshold"),
        ({"platform_breaker": "bad"}, "platform_breaker"),
        ({"platform_breaker": {"extra": True}}, "extra"),
        ({"platform_breaker": {"enabled": "yes"}}, "enabled"),
        ({"platform_breaker": {"failure_threshold": 0}}, "failure_threshold"),
        ({"platform_breaker": {"window_seconds": True}}, "window_seconds"),
        ({"final_pr_mode": "merge"}, "final_pr_mode"),
        ({"budget_ceiling": []}, "budget_ceiling"),
        ({"budget_ceiling": {"extra": 1}}, "extra"),
        ({"budget_ceiling": {"max_tickets": 0}}, "max_tickets"),
        ({"budget_ceiling": {"max_total_dispatches": False}}, "max_total_dispatches"),
        ({"budget_ceiling": {"max_wall_seconds": -5}}, "max_wall_seconds"),
        ({"profile": None}, "null"),
    ]
    for bad, needle in invalid_cases:
        problems = configuration_problems({**authored, "autopilot_policy": bad}, roles)
        assert problems and any(needle in p for p in problems), (bad, problems)
        with pytest.raises(CoordinatorError, match=needle):
            _autopilot_policy({**authored, "autopilot_policy": bad})

    write_config(project, {**authored, "autopilot_policy": {"unknown_field": 1}})
    assert run_cli(project, "--json").returncode == 2


def test_logging_defaults_prefix_resolution_and_validation(project: Path) -> None:
    from harness.orchestration.contract import configuration_problems
    from harness.orchestration.core.config import _logging_config, resolve_log_level
    from harness.orchestration.core.utils import CoordinatorError

    roles = project / ".harness/orchestration/roles"
    authored = read_config(project)

    assert not configuration_problems(authored, roles)
    defaults = _logging_config(authored)
    assert defaults == {
        "minimum_level": {
            "default": "Information",
            "override": {
                "harness.runtime.saga": "Debug",
                "harness.runtime.autopilot": "Debug",
                "harness.runtime.ipc": "Warning",
                "harness.runtime.poll": "Warning",
                "harness.orchestration.poll": "Warning",
            },
        },
        "enrich": [
            "saga_id",
            "step_id",
            "epic_id",
            "batch_id",
            "dispatch_id",
            "ticket",
            "correlation_id",
        ],
        "redact_secrets": True,
        "redirect_in_tui": True,
        "write_to": {
            "file": {
                "enabled": True,
                "max_size": 10_485_760,
                "max_age": 14,
                "retained_files": 10,
            },
            "sqlite": {
                "enabled": True,
                "retention_days": 14,
                "max_rows": 100_000,
            },
        },
    }

    # Longest-prefix matching with segment boundary
    assert resolve_log_level(authored, "harness.other") == "Information"
    assert resolve_log_level(authored, "harness.runtime.saga") == "Debug"
    assert resolve_log_level(authored, "harness.runtime.saga.step") == "Debug"
    assert resolve_log_level(authored, "harness.runtime.autopilot") == "Debug"
    assert resolve_log_level(authored, "harness.runtime.ipc") == "Warning"
    assert resolve_log_level(authored, "harness.runtime.poll.loop") == "Warning"
    assert resolve_log_level(authored, "harness.orchestration.poll") == "Warning"
    # Segment boundary: ipc_v2 must NOT match harness.runtime.ipc
    assert resolve_log_level(authored, "harness.runtime.ipc_v2") == "Information"

    custom = {
        **authored,
        "logging": {
            "minimum_level": {
                "default": "Warning",
                "override": {
                    "harness.runtime": "Information",
                    "harness.runtime.saga": "Verbose",
                    "harness.runtime.saga.tx": "Error",
                },
            },
            "enrich": ["saga_id", "ticket"],
            "redact_secrets": False,
            "redirect_in_tui": False,
            "write_to": {
                "file": {
                    "enabled": True,
                    "max_size": 1024,
                    "max_age": 7,
                    "retained_files": 3,
                },
                "sqlite": {
                    "enabled": False,
                    "retention_days": 5,
                    "max_rows": 500,
                },
            },
        },
    }
    assert not configuration_problems(custom, roles)
    assert resolve_log_level(custom, "harness.other") == "Warning"
    assert resolve_log_level(custom, "harness.runtime.other") == "Information"
    assert resolve_log_level(custom, "harness.runtime.saga") == "Verbose"
    assert resolve_log_level(custom, "harness.runtime.saga.tx") == "Error"
    assert resolve_log_level(custom, "harness.runtime.saga.tx.commit") == "Error"
    assert resolve_log_level(custom, "harness.runtime.saga.tx2") == "Verbose"
    # Default override kept when not overridden
    assert resolve_log_level(custom, "harness.runtime.autopilot") == "Debug"

    write_config(project, custom)
    result = run_cli(project, "--json")
    assert result.returncode == 0, result.stdout + result.stderr

    invalid_cases: list[tuple[object, str]] = [
        ("invalid", "logging"),
        (None, "logging"),
        ({"extra": 1}, "extra"),
        ({"minimum_level": {"default": "Trace"}}, "default"),
        ({"minimum_level": {"default": "debug"}}, "default"),
        ({"minimum_level": {"override": {"harness.runtime.saga": "info"}}}, "override"),
        ({"minimum_level": {"override": {"": "Debug"}}}, "override"),
        ({"minimum_level": {"override": {"bad..name": "Debug"}}}, "override"),
        (
            {"minimum_level": {"override": {"harness.runtime.saga\n": "Debug"}}},
            "override",
        ),
        ({"minimum_level": {"extra": 1}}, "extra"),
        ({"enrich": ["saga_id", "unknown_field"]}, "enrich"),
        ({"enrich": ["saga_id", "saga_id"]}, "enrich"),
        ({"redact_secrets": "true"}, "redact_secrets"),
        ({"redirect_in_tui": 1}, "redirect_in_tui"),
        ({"write_to": {"seq": {"url": "http://localhost"}}}, "seq"),
        ({"write_to": {"otlp": {"enabled": True}}}, "otlp"),
        ({"write_to": {"file": {"max_size": 0}}}, "max_size"),
        ({"write_to": {"file": {"max_size": True}}}, "max_size"),
        ({"write_to": {"file": {"max_age": -1}}}, "max_age"),
        ({"write_to": {"file": {"retained_files": 0}}}, "retained_files"),
        ({"write_to": {"file": {"enabled": "yes"}}}, "enabled"),
        ({"write_to": {"file": {"extra": 1}}}, "extra"),
        ({"write_to": {"sqlite": {"retention_days": 0}}}, "retention_days"),
        ({"write_to": {"sqlite": {"max_rows": 0}}}, "max_rows"),
        ({"write_to": {"sqlite": {"max_rows": 1.5}}}, "max_rows"),
        ({"write_to": {"sqlite": {"enabled": 0}}}, "enabled"),
        ({"write_to": {"sqlite": {"extra": 1}}}, "extra"),
    ]
    for bad, needle in invalid_cases:
        problems = configuration_problems({**authored, "logging": bad}, roles)
        assert problems and any(needle in p for p in problems), (bad, problems)
        with pytest.raises(CoordinatorError, match=needle):
            _logging_config({**authored, "logging": bad})

    write_config(project, {**authored, "logging": {"write_to": {"seq": {}}}})
    assert run_cli(project, "--json").returncode == 2
