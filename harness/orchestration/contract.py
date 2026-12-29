"""Переносимая политика манифестов, назначений и заданий диспетчеризации для бэкенд-оркестрации.

Точки входа рантайма намеренно адаптируют этот модуль вместо повторного определения ролевых полномочий.
Модуль не зависит от хранилища состояния координатора или конкретного рантайма, благодаря чему проверки
состояния (health checks) и внутрипроцессные передачи получают одинаковый результат применения политик
для одних и тех же входных данных проекта.
"""

from __future__ import annotations

import math
import re
import shlex
from collections.abc import Iterable, Mapping, Iterator
from pathlib import Path
from typing import TypeGuard, cast

from harness.configuration import (
    read_config_file,
    parse_config_json,
    MODEL_ID as MODEL_ID,
    EFFORT_LEVELS as EFFORT_LEVELS,
)

from ..errors import INTERNAL_INVARIANT_REMEDY, HarnessError
from .core.constants import (
    AUTO_RETRY_SEVERITIES,
    DEFAULT_CONTEXT_PACKAGE_POLICY,
    ZERO_ALLOWED_POLICY_FIELDS,
    DEFAULT_CONTINUATION_POLICY,
    DEFAULT_EXECUTION_POLICY,
    DEFAULT_PREFLIGHT_POLICY,
    MUTATION_QA_ROLE,
    DEFAULT_RETRY_POLICY,
    EXPECTED_FILES_SOURCE,
    MAX_LEASE_TTL_SECONDS,
    PR_PREPARATION_ROLE,
    REVIEW_AXIS_ROLES,
    REVIEW_ROLES,
    SENSITIVE_KEY,
    VERIFICATION_POLICY_STAGE_KINDS,
)
from . import acceptance_commands, verification_plan
from .core.scope import effective_allowed_paths
from .core.system_fields import enum_problem, enum_remedy, near_miss
from .extensions import DEFAULT_EXTENSION, EXTENSION_KINDS, EXTENSION_NAME
from harness.json_types import JsonObject as JsonObject

ROLE_MODES = {"write", "read-only"}
ROLE_TRANSPORTS = {"in-process", "external"}
# An image reference becomes one argv element of the engine: no spaces, and never a leading '-'
# that the engine would read as an option.
CONTAINER_IMAGE_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:@-]{0,254}")
# A variable name only, never ``NAME=value``: the engine reads the value from its own environment.
ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
DOCKER_PROBLEM_PREFIX = "orchestration extensions.runtime_access 'docker'"
# Without a container the built-in executor would leave a role or QA plan without an image.
DOCKER_CONTAINER_PROBLEM = (
    f"{DOCKER_PROBLEM_PREFIX} requires access_policy.defaults.container with a worker_image, "
    "or, without defaults, access_policy.operations.qa.container"
)
ROLE_FIELDS = frozenset(
    {
        "name",
        "mode",
        "required_capabilities",
        "risk_triggers",
        "tools",
        "required_resources",
    }
)
ROLE_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
RESOURCE_KINDS = frozenset({"skill", "rule", "agent"})
PROJECT_ROLE_WRITE_TOOLS = frozenset(
    {"Edit", "Write", "MultiEdit", "NotebookEdit", "write_file", "edit_file", "replace"}
)
# The roles directory also holds the shared role contract, which is no role manifest.
ROLE_CONTRACT_STEM = "common"
# Existing 1.x installations named the shared contract "_common.md".
ROLE_CONTRACT_STEMS = frozenset({ROLE_CONTRACT_STEM, "_common"})
CONFIG_REQUIRED_FIELDS = (
    "provider_profiles",
    "assignment_plans",
    "concurrency_budget",
    "verification_commands",
)
EMPTY_SEED_CONFIG: JsonObject = {
    "provider_profiles": {},
    "assignment_plans": {},
    "concurrency_budget": 1,
    "verification_commands": [],
}
CONFIG_ALLOWED_FIELDS = frozenset(CONFIG_REQUIRED_FIELDS) | {
    "$schema",
    # Legacy zone model: still accepted so an existing project config keeps validating, never required.
    "backend_zones",
    "developer_verification_commands",
    "review_verification_commands",
    "verification_profiles",
    "retry_verification",
    "verification_plan_policy",
    "pre_qa_commands",
    "workflow_overlays",
    "qa_preparation",
    "qa_environment_probes",
    "qa_project_file_checks",
    "test_path_patterns",
    "adaptive_continuation_policy",
    "approval_policy",
    "low_risk_zones",
    "low_risk_paths",
    "context_package_policy",
    "repo_map_policy",
    "continuation_policy",
    "retry_policy",
    "preflight_policy",
    "worker_attestation_required",
    "communication_policy",
    "human_approval_gate",
    "tool_policy",
    "attention_policy",
    "execution_policy",
    "approval_ttl_seconds",
    "lease_ttl_seconds",
    "extensions",
    "access_policy",
    "operations",
    "infrastructure_retry_policy",
    "auto_retry_min_severity",
    "autopilot_policy",
    "logging",
}
# The working set a brief records for a role when the project states no `tool_policy`. It is the
# role's own set, not a deny-list: global runtime tools stay available whatever a brief records.
DEFAULT_ALLOWED_TOOLS = {
    "read-only": ("Read", "Grep", "Glob", "Bash"),
    "write": ("Read", "Grep", "Glob", "Bash", "Edit", "Write"),
}
TOOL_POLICY_SECTIONS = ("modes", "roles")
APPROVAL_POLICIES = {"manual_all", "milestone", "low_risk", "auto", "auto_pilot"}
# `auto` takes every path decision by policy (issue #643), so it needs a project that can trust
# what a worker reports about its own runtime and that does not demand a human on a terminal.
AUTO_TTY_PROBLEM = "orchestration approval_policy 'auto' cannot be combined with human_approval_gate 'tty'"
AUTO_ATTESTATION_PROBLEM = (
    "orchestration approval_policy 'auto' requires worker_attestation_required true"
)
AUTO_PILOT_TTY_PROBLEM = "orchestration approval_policy 'auto_pilot' cannot be combined with human_approval_gate 'tty'"
AUTO_PILOT_ATTESTATION_PROBLEM = "orchestration approval_policy 'auto_pilot' requires worker_attestation_required true"
HUMAN_APPROVAL_GATES = {"trusted", "tty"}
AUTOPILOT_PROFILES = ("dev", "stage", "prod")
AUTOPILOT_ON_TICKET_FAILURE = ("stop", "defer", "skip")
AUTOPILOT_FINAL_PR_MODES = ("draft", "ready")
AUTOPILOT_PLATFORM_BREAKER_FIELDS = frozenset(
    {"enabled", "failure_threshold", "window_seconds"}
)
AUTOPILOT_BUDGET_CEILING_FIELDS = frozenset(
    {"max_tickets", "max_total_dispatches", "max_wall_seconds"}
)
AUTOPILOT_POLICY_FIELDS = frozenset(
    {
        "profile",
        "on_ticket_failure",
        "auto_accept_risk_triggers",
        "max_fix_chain_steps",
        "veto_breaker_threshold",
        "platform_breaker",
        "final_pr_mode",
        "budget_ceiling",
    }
)
DEFAULT_AUTOPILOT_PLATFORM_BREAKER: dict[str, object] = {
    "enabled": True,
    "failure_threshold": 3,
    "window_seconds": 600,
}
DEFAULT_AUTOPILOT_BUDGET_CEILING: dict[str, object] = {
    "max_tickets": 20,
    "max_total_dispatches": 200,
    "max_wall_seconds": 28_800,
}
DEFAULT_AUTOPILOT_POLICY: dict[str, object] = {
    "profile": "prod",
    "on_ticket_failure": "stop",
    "auto_accept_risk_triggers": [],
    "max_fix_chain_steps": 3,
    "veto_breaker_threshold": 3,
    "platform_breaker": DEFAULT_AUTOPILOT_PLATFORM_BREAKER,
    "final_pr_mode": "draft",
    "budget_ceiling": DEFAULT_AUTOPILOT_BUDGET_CEILING,
}
LOGGING_LEVELS = ("Verbose", "Debug", "Information", "Warning", "Error", "Fatal")
LOGGING_SOURCE_CONTEXT_PATTERN = re.compile(
    r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*"
)
LOGGING_ENRICH_FIELDS = (
    "saga_id",
    "step_id",
    "epic_id",
    "batch_id",
    "dispatch_id",
    "ticket",
    "correlation_id",
)
LOGGING_FIELDS = frozenset(
    {
        "minimum_level",
        "enrich",
        "redact_secrets",
        "redirect_in_tui",
        "write_to",
    }
)
LOGGING_MINIMUM_LEVEL_FIELDS = frozenset({"default", "override"})
LOGGING_WRITE_TO_SINKS = ("file", "sqlite")
LOGGING_FILE_SINK_FIELDS = frozenset(
    {"enabled", "max_size", "max_age", "retained_files"}
)
LOGGING_SQLITE_SINK_FIELDS = frozenset({"enabled", "retention_days", "max_rows"})
DEFAULT_LOGGING_OVERRIDES: dict[str, str] = {
    "harness.runtime.saga": "Debug",
    "harness.runtime.autopilot": "Debug",
    "harness.runtime.ipc": "Warning",
    "harness.runtime.poll": "Warning",
    "harness.orchestration.poll": "Warning",
}
DEFAULT_LOGGING_FILE_SINK: dict[str, object] = {
    "enabled": True,
    "max_size": 10_485_760,
    "max_age": 14,
    "retained_files": 10,
}
DEFAULT_LOGGING_SQLITE_SINK: dict[str, object] = {
    "enabled": True,
    "retention_days": 14,
    "max_rows": 100_000,
}
COMMUNICATION_POLICY_FIELDS = frozenset(
    {"agent_to_agent_language", "coordinator_report_language"}
)
COMMUNICATION_LANGUAGES = {"en", "ru"}
CODE_REVIEW_REQUIRED_RISK_TRIGGERS = frozenset(
    {
        "api-public-contract",
        "schema-change",
        "data-migration",
        "outbox",
        "queues",
        "message-schema-routing",
        "transactions",
        "authorization-security",
        "concurrency-retry",
        "retry-dlq",
    }
)


class ContractError(HarnessError):
    """Манифест, назначение или неизменяемое задание нарушают переносимую ролевую политику."""


def fallback_cycles(graph: Mapping[str, list[str]]) -> list[str]:
    """Cycle members in declared fallback chains, without recursion or execution."""
    visited: set[str] = set()
    cyclic: set[str] = set()
    for start in graph:
        if start in visited:
            continue
        path = [start]
        positions = {start: 0}
        frames: list[tuple[str, Iterator[str]]] = [(start, iter(graph.get(start, [])))]
        while frames:
            node, edges = frames[-1]
            target = next(edges, None)
            if target is None:
                frames.pop()
                path.pop()
                positions.pop(node)
                visited.add(node)
            elif target in positions:
                cyclic.update(path[positions[target] :])
            elif target not in visited:
                positions[target] = len(path)
                path.append(target)
                frames.append((target, iter(graph.get(target, []))))
    return sorted(cyclic)


def non_empty(value: object) -> TypeGuard[str]:
    """Проверить, что значение является непустой строкой без пробельных символов по краям."""
    return isinstance(value, str) and bool(value.strip())


def string_list(value: object) -> TypeGuard[list[str]]:
    """Проверить, что значение является списком непустых строк."""
    return isinstance(value, list) and all(non_empty(item) for item in value)


def _is_int(value: object) -> TypeGuard[int]:
    """Проверить, что значение является целым числом и не является булевым флагом."""
    return isinstance(value, int) and not isinstance(value, bool)


_NON_SENSITIVE_BOOLEAN_LOGGING_FIELDS = frozenset({"redact_secrets"})


def reject_sensitive(value: object, location: str) -> None:
    """Рекурсивно отклонить структуры данных, содержащие имена полей, похожие на секреты или токены доступа."""
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise ContractError(
                    f"{location} contains a non-string key",
                    remedy=f"use only string keys in {location}",
                )
            if SENSITIVE_KEY.search(key) and not (
                key in _NON_SENSITIVE_BOOLEAN_LOGGING_FIELDS
                and location.endswith(".logging")
                and isinstance(child, bool)
            ):
                raise ContractError(
                    f"{location} contains secret-shaped field {key!r}",
                    remedy=f"remove the secret-shaped field {key!r} from {location}; credentials never belong in this config",
                )
            reject_sensitive(child, f"{location}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            reject_sensitive(child, f"{location}[{index}]")


def load_role_manifest(path: Path) -> JsonObject:
    """Разобрать компактный frontmatter манифеста роли без зависимости от сторонних YAML-библиотек."""
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ContractError(
            f"role manifest {path.name!r} is not UTF-8 text",
            remedy=f"save {path} as UTF-8",
        ) from exc
    except OSError as exc:
        raise ContractError(
            f"role manifest {path.name!r} cannot be read",
            remedy=f"fix the file-system error above for {path}",
        ) from exc
    match = re.match(r"\A---\r?\n(?P<body>.*?)\r?\n---(?:\r?\n|$)", text, re.DOTALL)
    if not match:
        raise ContractError(
            f"role manifest {path.name!r} has no valid frontmatter",
            remedy=f"start {path.name} with a '---'-delimited YAML-like frontmatter block",
        )
    metadata: dict[str, str | list[str]] = {}
    current: str | None = None
    for line in match.group("body").splitlines():
        if not line.strip():
            continue
        item = re.fullmatch(r"\s+-\s+(.+?)\s*", line)
        if item:
            if current is None:
                raise ContractError(
                    f"role manifest {path.name!r} has an orphan list item",
                    remedy=f"in {path.name}, put each '- item' line under a preceding 'key:' line",
                )
            cast(list[str], metadata.setdefault(current, [])).append(item.group(1))
            continue
        field = re.fullmatch(r"([a-z_]+):\s*(.*?)\s*", line)
        if not field:
            raise ContractError(
                f"role manifest {path.name!r} has invalid frontmatter",
                remedy=f"in {path.name}, use only 'key: value' or '  - item' lines in the frontmatter block",
            )
        key, value = field.groups()
        if value == "[]":
            current = None
            metadata[key] = []
        elif not value:
            current = key
            metadata[key] = []
        else:
            current = None
            metadata[key] = value
    return metadata


def parse_resource_dependency(spec: object) -> tuple[str | None, str]:
    """Parse `<resource_id>` or `<kind>:<resource_id>` into `(kind | None, resource_id)`."""
    if not isinstance(spec, str) or not spec.strip():
        raise ContractError(
            f"invalid required_resources entry {spec!r}",
            remedy="use '<resource_id>' or '<kind>:<resource_id>' with kind in skill, rule, agent",
        )
    if ":" in spec:
        kind, sep, resource_id = spec.partition(":")
        if not sep or kind not in RESOURCE_KINDS or not ROLE_NAME_PATTERN.fullmatch(resource_id):
            raise ContractError(
                f"invalid required_resources entry {spec!r}",
                remedy="use '<resource_id>' or '<kind>:<resource_id>' with kind in skill, rule, agent",
            )
        return kind, resource_id
    if not ROLE_NAME_PATTERN.fullmatch(spec):
        raise ContractError(
            f"invalid required_resources entry {spec!r}",
            remedy=f"use a resource id matching {ROLE_NAME_PATTERN.pattern}",
        )
    return None, spec


def role_required_resources(
    manifest: Mapping[str, object],
) -> tuple[tuple[str | None, str], ...]:
    """Return parsed `required_resources` of a role manifest; legacy manifests yield `()`."""
    raw = manifest.get("required_resources")
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ContractError(
            f"role manifest {manifest.get('name')!r} required_resources must be a list",
            remedy="declare required_resources as a YAML list or [] in the role manifest",
        )
    return tuple(parse_resource_dependency(item) for item in raw)


def role_required_resource_specs(manifest: Mapping[str, object]) -> tuple[str, ...]:
    """Return raw `required_resources` strings of a role manifest; legacy manifests yield `()`."""
    raw = manifest.get("required_resources")
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ContractError(
            f"role manifest {manifest.get('name')!r} required_resources must be a list",
            remedy="declare required_resources as a YAML list or [] in the role manifest",
        )
    for item in raw:
        parse_resource_dependency(item)
    return tuple(str(item) for item in raw)


def validate_role_manifest_data(
    role: Mapping[str, object], stem: str, label: str, *, source: str = "builtin"
) -> list[str]:
    """Validate a parsed role manifest without mutating it; `source` is `builtin` or `project`."""
    prefix = (
        f"project role manifest {label}"
        if source == "project"
        else f"orchestration role manifest {label}"
    )
    problems: list[str] = []
    unknown = sorted(set(role) - ROLE_FIELDS)
    if unknown:
        problems.append(f"{prefix} has unknown field(s): {', '.join(unknown)}")
    if role.get("name") != stem:
        problems.append(f"{prefix} name must be {stem!r}")
    if source == "project" and (
        stem in ROLE_CONTRACT_STEMS or not ROLE_NAME_PATTERN.fullmatch(stem)
    ):
        problems.append(f"{prefix} has invalid or reserved role name {stem!r}")
    if problem := enum_problem(f"{prefix} mode", role.get("mode"), ROLE_MODES):
        problems.append(problem)
    if source == "builtin":
        if not string_list(role.get("required_capabilities")):
            problems.append(f"{prefix} required_capabilities must be a non-empty list")
    elif "required_capabilities" in role and (
        not string_list(role["required_capabilities"]) or not role["required_capabilities"]
    ):
        problems.append(f"{prefix} required_capabilities must be a non-empty list")
    if source == "project":
        tools = role.get("tools")
        if not valid_tool_list(tools):
            problems.append(
                f"{prefix} tools must be a non-empty list of unique tool names"
            )
        elif role.get("mode") == "read-only":
            write_tools = sorted(
                tool
                for tool in tools
                if tool.split("(", 1)[0].strip() in PROJECT_ROLE_WRITE_TOOLS
            )
            if write_tools:
                problems.append(
                    f"{prefix} read-only role cannot declare write tool(s): "
                    + ", ".join(write_tools)
                )
    elif "tools" in role:
        tools = role["tools"]
        if not valid_tool_list(tools):
            problems.append(
                f"{prefix} tools must be a non-empty list of unique tool names"
            )
        elif role.get("mode") == "read-only":
            write_tools = sorted(
                tool
                for tool in tools
                if tool.split("(", 1)[0].strip() in PROJECT_ROLE_WRITE_TOOLS
            )
            if write_tools:
                problems.append(
                    f"{prefix} read-only role cannot declare write tool(s): "
                    + ", ".join(write_tools)
                )
    if "risk_triggers" in role and (
        not string_list(role["risk_triggers"])
        or (source == "project" and not role["risk_triggers"])
    ):
        problems.append(f"{prefix} risk_triggers must be a non-empty list")
    if "required_resources" in role:
        raw_deps = role["required_resources"]
        if not isinstance(raw_deps, list):
            problems.append(f"{prefix} required_resources must be a list")
        else:
            seen: set[str] = set()
            for item in raw_deps:
                try:
                    parse_resource_dependency(item)
                except ContractError as exc:
                    problems.append(f"{prefix} {exc.message}")
                    continue
                if item in seen:
                    problems.append(
                        f"{prefix} required_resources has duplicate '{item}'"
                    )
                seen.add(str(item))
    return problems


def is_clean_path_pattern(path: str) -> bool:
    """Whether a path or glob is repo-relative in its canonical form.

    A leading ``/``, a backslash, or an empty, ``.`` or ``..`` segment (``./src``, ``src//x``,
    ``src/../x``) is never canonical: such a form would be compared literally here and matched
    differently by the glob that checks reported files.
    """
    if not path or path.startswith("/") or "\\" in path:
        return False
    return all(segment not in {"", ".", ".."} for segment in path.split("/"))


def _inside(path: str, boundary: str) -> bool:
    """Проверить, находится ли путь внутри границы (по сегментам пути, а не по префиксу строки).

    Граница ``**`` принимает любой путь, ``dir/**`` - всё строго под ``dir``, любая другая граница -
    только ровно себя. Неканоническая форма пути или границы никогда не считается внутри.
    """
    if not is_clean_path_pattern(path) or not is_clean_path_pattern(boundary):
        return False
    if boundary == "**":
        return True
    if boundary.endswith("/**"):
        prefix = boundary.removesuffix("/**").split("/")
        parts = path.split("/")
        return len(parts) > len(prefix) and parts[: len(prefix)] == prefix
    return path == boundary


def paths_inside(paths: list[str], boundaries: list[str]) -> bool:
    """Whether every path stays inside at least one boundary pattern."""
    return all(
        any(_inside(path, boundary) for boundary in boundaries) for path in paths
    )


VERIFICATION_PROFILE_FIELDS = ("paths", "developer", "review")


def verification_profile_problems(value: object) -> list[str]:
    """Problems of the optional ``verification_profiles`` list; none when the key is absent.

    A profile maps a batch scope (``paths``) to its developer and review commands. Its paths use
    the canonical form ``paths_inside`` compares, so a profile that cannot match is rejected here.
    """
    if value is None:
        return []
    if not isinstance(value, list):
        return [
            "orchestration verification_profiles must be a list of {paths, developer, review} objects when provided"
        ]
    problems: list[str] = []
    for index, profile in enumerate(value):
        label = f"orchestration verification_profiles[{index}]"
        if not isinstance(profile, dict):
            problems.append(
                f"{label} must be an object with paths, developer and review"
            )
            continue
        extra = sorted(set(profile) - set(VERIFICATION_PROFILE_FIELDS))
        if extra:
            problems.append(f"{label} has unknown field(s): {', '.join(extra)}")
        paths = profile.get("paths")
        if not (
            string_list(paths)
            and paths
            and all(is_clean_path_pattern(path) for path in paths)
        ):
            problems.append(
                f"{label}.paths must be a non-empty list of repo-relative paths or globs without a leading '/', a backslash, or a '.', '..' or empty segment"
            )
        for key in ("developer", "review"):
            if not string_list(profile.get(key)):
                problems.append(f"{label}.{key} must be a list of command strings")
    return problems


def verification_profile_for(
    config: Mapping[str, object], allowed_paths: list[str]
) -> Mapping[str, object] | None:
    """The first profile whose paths cover every allowed path of a batch, or none.

    An empty scope covers nothing: ``paths_inside`` holds vacuously for it, and the narrowest
    profile must never become the checks of a batch whose scope is unknown."""
    profiles = config.get("verification_profiles")
    if not isinstance(profiles, list) or not allowed_paths:
        return None
    for profile in profiles:
        if not isinstance(profile, dict):
            continue
        paths = profile.get("paths")
        if string_list(paths) and paths and paths_inside(allowed_paths, paths):
            return profile
    return None


RETRY_VERIFICATION_FIELDS = ("lint", "test_command")


def retry_verification_problems(value: object) -> list[str]:
    """Problems of the optional ``retry_verification`` object; none when the key is absent."""
    if value is None:
        return []
    if not isinstance(value, dict):
        return [
            "orchestration retry_verification must be an object with lint and test_command when provided"
        ]
    problems: list[str] = []
    extra = sorted(set(value) - set(RETRY_VERIFICATION_FIELDS))
    if extra:
        problems.append(
            f"orchestration retry_verification has unknown field(s): {', '.join(extra)}"
        )
    if not string_list(value.get("lint")):
        problems.append(
            "orchestration retry_verification.lint must be a list of command strings"
        )
    if not non_empty(value.get("test_command")):
        problems.append(
            "orchestration retry_verification.test_command must be a non-empty command string"
        )
    return problems


def retry_verification_commands(
    policy: object, related_tests: object
) -> list[str] | None:
    """Checks of a developer-retry brief: the lint commands, then one test command over the tests.

    None without a valid policy or without related tests: the retry then keeps the batch's
    developer commands, because a retry that runs no test would prove nothing.
    """
    if (
        not isinstance(policy, dict)
        or not string_list(related_tests)
        or not related_tests
    ):
        return None
    lint, test_command = policy.get("lint"), policy.get("test_command")
    if not string_list(lint) or not non_empty(test_command):
        return None
    tests = " ".join(shlex.quote(path) for path in related_tests)
    return [*lint, f"{test_command} {tests}"]


def expected_diff_plan(plan: object) -> bool:
    """Whether a plan is a first developer's plan over its expected diff (issue #1292)."""
    source = plan.get("diff_source") if isinstance(plan, dict) else None
    return isinstance(source, dict) and source.get("kind") == EXPECTED_FILES_SOURCE


def mutation_plan_commands(plan: object) -> list[str] | None:
    """The one ``verification_commands`` entry of a mutation-qa brief: the runner operation its
    plan names, such as ``mutation-qa python-ast``; ``None`` for any other plan."""
    if not isinstance(plan, dict) or plan.get("role") != MUTATION_QA_ROLE:
        return None
    stages = plan.get("stages")
    if not isinstance(stages, list):
        return None
    return [shlex.join(stage["argv"]) for stage in stages]


def ticket_diff_plan_commands(plan: object) -> list[str] | None:
    """The ``verification_commands`` a ticket-diff or ticket-impact plan derives, or ``None`` for
    any other plan.

    One command per plan stage, in plan order: the templated static stages, the pytest stage over
    the selected test modules and one cargo command per Rust test target. A pytest stage that
    selects no test adds no command, because its bare argv would run the whole suite (ADR 0023,
    section 7). The acceptance commands are the last stages and keep the exact text of the project
    configuration, because joining their argv again would quote shell syntax (#1715).
    """
    if not isinstance(plan, dict) or verification_plan.scoped_section(plan) is None:
        return None
    stages = plan.get("stages")
    if not isinstance(stages, list):
        return None
    acceptance = plan.get("acceptance_commands") or []
    return [
        shlex.join(stage["argv"])
        for stage in stages[: len(stages) - len(acceptance)]
        if not (stage["kind"] == "pytest" and not stage["nodeids"])
    ] + list(acceptance)


VERIFICATION_PLAN_POLICY_FIELDS = (
    "max_related_tests",
    "stages",
    "ticket_diff_selection",
)
VERIFICATION_PLAN_STAGE_FIELDS = ("stage_id", "kind", "argv", "timeout_seconds")


def _positive_int(value: object) -> bool:
    return _is_int(value) and value >= 1


def verification_plan_policy_problems(value: object) -> list[str]:
    """Problems of the optional ``verification_plan_policy`` object; none when the key is absent.

    The policy names the stage templates of a verification plan and the ``related_tests`` count
    above which the pytest stage widens to the full suite (ADR 0023, section 2). The optional
    boolean ``ticket_diff_selection`` (off when absent) switches a plan for an ``integration/*``
    target to the tests of the ticket's own diff.
    """
    if value is None:
        return []
    label = "orchestration verification_plan_policy"
    if not isinstance(value, dict):
        return [f"{label} must be an object with max_related_tests and stages"]
    problems: list[str] = []
    extra = sorted(set(value) - set(VERIFICATION_PLAN_POLICY_FIELDS))
    if extra:
        problems.append(f"{label} has unknown field(s): {', '.join(extra)}")
    if not _positive_int(value.get("max_related_tests")):
        problems.append(f"{label}.max_related_tests must be a positive integer")
    if "ticket_diff_selection" in value and not isinstance(
        value["ticket_diff_selection"], bool
    ):
        problems.append(f"{label}.ticket_diff_selection must be a boolean")
    stages = value.get("stages")
    if not isinstance(stages, list) or not stages:
        problems.append(f"{label}.stages must be a non-empty list of stage objects")
        return problems
    seen: set[str] = set()
    for index, stage in enumerate(stages):
        where = f"{label}.stages[{index}]"
        if not isinstance(stage, dict):
            problems.append(
                f"{where} must be an object with stage_id, kind, argv and timeout_seconds"
            )
            continue
        extra = sorted(set(stage) - set(VERIFICATION_PLAN_STAGE_FIELDS))
        if extra:
            problems.append(f"{where} has unknown field(s): {', '.join(extra)}")
        stage_id = stage.get("stage_id")
        if not non_empty(stage_id):
            problems.append(f"{where}.stage_id must be a non-empty string")
        elif stage_id in seen:
            problems.append(
                f"{where}.stage_id {stage_id!r} is used by an earlier stage"
            )
        else:
            seen.add(stage_id)
        if problem := enum_problem(
            f"{where}.kind", stage.get("kind"), VERIFICATION_POLICY_STAGE_KINDS
        ):
            problems.append(problem)
        argv = stage.get("argv")
        if not (string_list(argv) and argv):
            problems.append(f"{where}.argv must be a non-empty list of strings")
        if not _positive_int(stage.get("timeout_seconds")):
            problems.append(f"{where}.timeout_seconds must be a positive integer")
    # Without a pytest stage the plan cannot select any related test, so every review and QA
    # proposal with related tests would be refused as impact_not_covered until a supersede.
    if not any(
        isinstance(stage, dict) and stage.get("kind") == "pytest" for stage in stages
    ):
        problems.append(f"{label}.stages must include a stage of kind 'pytest'")
    return problems


def is_developer_retry(brief: Mapping[str, object]) -> bool:
    """Whether a dispatch brief is a developer-retry: its digest-bound transition says so."""
    transition = brief.get("transition")
    return (
        isinstance(transition, dict)
        and transition.get("next_action") == "developer-retry"
    )


def low_risk_patterns(config: Mapping[str, object]) -> list[str]:
    """The path patterns whose batches may continue under ``approval_policy: low_risk``.

    ``low_risk_paths`` is the zone-free declaration. A legacy ``low_risk_zones`` list maps to the
    paths of the zones it names, so an existing configuration keeps exactly the authority it had.
    """
    patterns: list[str] = []
    declared = config.get("low_risk_paths")
    if string_list(declared):
        patterns.extend(declared)
    zones = config.get("backend_zones")
    legacy = config.get("low_risk_zones")
    if string_list(legacy) and isinstance(zones, dict):
        for name in legacy:
            zone = zones.get(name)
            paths = zone.get("paths") if isinstance(zone, dict) else None
            if string_list(paths):
                patterns.extend(paths)
    return patterns


def low_risk_eligible(
    config: Mapping[str, object], batch: Mapping[str, object]
) -> bool:
    """Whether a batch's explicit scope lies entirely inside the project's low-risk paths.

    Nothing is eligible until the project names low-risk paths (or legacy zones). A batch recorded
    before explicit scopes existed has no ``allowed_paths``; it keeps its historical rule: its zone
    must be one of ``low_risk_zones``.
    """
    patterns = low_risk_patterns(config)
    if not patterns:
        return False
    allowed = effective_allowed_paths(batch)
    if allowed is None:
        zone = batch.get("zone")
        legacy = config.get("low_risk_zones")
        return non_empty(zone) and string_list(legacy) and zone in legacy
    return string_list(allowed) and bool(allowed) and paths_inside(allowed, patterns)


def _valid_model(value: object) -> str:
    """Проверить и вернуть корректный идентификатор модели CLI без пробелов."""
    if not non_empty(value) or MODEL_ID.fullmatch(value.strip()) is None:
        raise ContractError(
            "assignment model must be a CLI model ID or alias without spaces",
            remedy="set the assignment's model to a non-empty CLI model ID/alias with no spaces",
        )
    return value.strip()


def _valid_effort(value: object) -> str:
    """Проверить и вернуть допустимый уровень рассуждений (effort): только точное значение."""
    if problem := enum_problem("assignment effort", value, EFFORT_LEVELS):
        raise ContractError(
            problem, remedy=enum_remedy("the assignment's effort", EFFORT_LEVELS)
        )
    return str(value)


def resolve_runtime_name(plan: Mapping[str, object], requested: object) -> str:
    """Разрешить имя рантайма роли без неявного глобального значения по умолчанию провайдера.

    План с одним рантаймом однозначен. План с несколькими рантаймами должен либо указывать
    собственный default_runtime проекта, либо получать явный выбор из CLI. Сохранение этого
    решения в переносимом контракте позволяет preflight, координатору и адаптерам согласовывать
    рантайм до формирования задания.
    """
    runtimes = plan.get("runtimes")
    if not isinstance(runtimes, dict) or not runtimes:
        raise ContractError(
            "assignment plan has no runtime assignments",
            remedy="add at least one entry under the assignment plan's runtimes",
        )
    if non_empty(requested):
        runtime = requested.strip()
        if runtime not in runtimes:
            raise ContractError(
                f"role is not assigned to runtime {runtime!r}",
                remedy=f"pass --runtime as one of the assigned runtimes: {', '.join(sorted(runtimes))}",
            )
        return runtime
    if len(runtimes) == 1:
        return cast(str, next(iter(runtimes)))
    default = plan.get("default_runtime")
    if not non_empty(default) or default.strip() not in runtimes:
        raise ContractError(
            "role has multiple runtimes; configure default_runtime or pass --runtime explicitly",
            remedy=f"set default_runtime to one of {', '.join(sorted(runtimes))} in the assignment plan, or pass --runtime explicitly",
        )
    return default.strip()


def role_write_ceiling(
    config: Mapping[str, object], plan: Mapping[str, object], role_name: str
) -> list[str]:
    """The widest path set a role may ever be handed: the role's own authority limit.

    ``write_paths`` states it. Without it the ceiling is the whole repository, or -- for a legacy
    plan that still names a zone -- that zone's paths. A batch narrows it with its explicit scope.
    """
    zones = config.get("backend_zones")
    zone = zones.get(plan.get("zone")) if isinstance(zones, dict) else None
    zone_paths = zone.get("paths") if isinstance(zone, dict) else None
    boundaries = zone_paths if string_list(zone_paths) and zone_paths else ["**"]
    write_paths = plan.get("write_paths", boundaries)
    if not string_list(write_paths) or not write_paths:
        raise ContractError(
            f"role {role_name!r} has invalid write_paths",
            remedy=f"set assignment_plans[{role_name!r}].write_paths to a non-empty list of strings",
        )
    if not paths_inside(write_paths, boundaries):
        raise ContractError(
            f"role {role_name!r} write_paths must remain inside backend zone {plan.get('zone')!r}",
            remedy=f"narrow assignment_plans[{role_name!r}].write_paths so every path stays inside backend_zones[{plan.get('zone')!r}].paths",
        )
    return list(write_paths)


def resolve_assignment(
    config: Mapping[str, object],
    role: Mapping[str, object],
    role_name: str,
    runtime_name: object,
) -> JsonObject:
    """Разрешить сконфигурированное назначение роли с сохранением авторитета манифеста."""
    assignments = config.get("assignment_plans")
    profiles = config.get("provider_profiles")
    if not isinstance(assignments, dict) or not isinstance(profiles, dict):
        raise ContractError(
            "project orchestration config has invalid assignments or profiles",
            remedy="set assignment_plans and provider_profiles to objects in the project orchestration config",
        )
    mode = role.get("mode")
    if (
        role.get("name") != role_name
        or not isinstance(mode, str)
        or mode not in ROLE_MODES
    ):
        raise ContractError(
            f"role manifest {role_name!r} has invalid name or mode",
            remedy=f"set the role manifest's name to {role_name!r} and mode to one of {sorted(ROLE_MODES)}",
        )
    required = role.get("required_capabilities")
    if required is not None and (
        not isinstance(required, list) or not all(non_empty(item) for item in required)
    ):
        raise ContractError(
            f"role manifest {role_name!r} has invalid required capabilities",
            remedy=f"set required_capabilities to a non-empty list on the {role_name!r} role manifest",
        )
    if required is not None and not required:
        raise ContractError(
            f"role manifest {role_name!r} has no required capabilities",
            remedy=f"add a non-empty required_capabilities list to the {role_name!r} role manifest",
        )
    plan = assignments.get(role_name)
    if plan is None and role_name == MUTATION_QA_ROLE:
        # No model runs the phase, so a project needs no separate assignment for it.
        plan = assignments.get("qa")
    if not isinstance(plan, dict):
        raise ContractError(
            f"role {role_name!r} has no assignment plan",
            remedy=f"add assignment_plans[{role_name!r}] to the project orchestration config",
        )
    transport = plan.get("transport", "in-process")
    if problem := enum_problem(
        f"role {role_name!r} transport", transport, ROLE_TRANSPORTS
    ):
        raise ContractError(
            problem,
            remedy=enum_remedy(
                f"assignment_plans[{role_name!r}].transport", ROLE_TRANSPORTS
            ),
        )
    write_paths = role_write_ceiling(config, plan, role_name)
    runtimes = plan.get("runtimes")
    if not isinstance(runtimes, dict):
        raise ContractError(
            f"role {role_name!r} has no runtime assignments",
            remedy=f"add a runtimes object to assignment_plans[{role_name!r}]",
        )
    resolved_runtime = resolve_runtime_name(plan, runtime_name)
    runtime = runtimes.get(resolved_runtime)
    if not isinstance(runtime, dict):
        raise ContractError(
            f"role {role_name!r} is not assigned to runtime {resolved_runtime!r}",
            remedy=f"add assignment_plans[{role_name!r}].runtimes[{resolved_runtime!r}], or select an assigned runtime",
        )
    profile_ids = runtime.get("profiles")
    if (
        not isinstance(profile_ids, list)
        or not profile_ids
        or not all(non_empty(profile_id) for profile_id in profile_ids)
    ):
        raise ContractError(
            f"role {role_name!r} has no provider profile",
            remedy=f"add a non-empty profiles list to assignment_plans[{role_name!r}].runtimes[{resolved_runtime!r}]",
        )
    profile_id = profile_ids[0]
    for candidate_id in profile_ids:
        profile = profiles.get(candidate_id)
        if not isinstance(profile, dict):
            raise ContractError(
                f"provider profile {candidate_id!r} is invalid",
                remedy=f"define provider_profiles[{candidate_id!r}] as an object",
            )
        capabilities = profile.get("capabilities")
        if required is not None and (
            not isinstance(capabilities, list)
            or not set(required).intersection(capabilities)
        ):
            raise ContractError(
                f"provider profile {candidate_id!r} is incompatible with role {role_name!r}",
                remedy=f"add one of the role's required_capabilities to provider_profiles[{candidate_id!r}].capabilities",
            )
    model = _valid_model(runtime.get("model"))
    effort = _valid_effort(runtime.get("effort"))
    return {
        "role": role,
        "write_ceiling": [] if role["mode"] == "read-only" else write_paths,
        "profile_id": profile_id,
        "model": model,
        "effort": effort,
        "transport": transport,
        "runtime_plan": runtime,
    }


def validate_brief_policy(
    brief: Mapping[str, object],
    project: Mapping[str, object],
    config: Mapping[str, object],
    roles_root: Path,
    *,
    expected_transport: str | None = None,
    role_manifest: JsonObject | None = None,
    allowed_paths: list[str] | None = None,
) -> tuple[JsonObject, JsonObject]:
    """Валидировать относящуюся к политикам часть утверждённого неизменяемого задания диспетчеризации.

    ``allowed_paths`` — область batch brief: по ней выбирается единственный профиль проверок,
    чьи команды допустимы для brief."""
    reject_sensitive(brief, "dispatch brief")
    from .runtime_access import AccessError, validate_binding

    try:
        validate_binding(brief)
    except AccessError as exc:
        raise ContractError(exc.message, remedy=exc.remedy) from exc
    from .infrastructure_retry import pinned
    from .core.utils import CoordinatorError

    try:
        pinned(brief)
    except CoordinatorError as exc:
        raise ContractError(exc.message, remedy=exc.remedy) from exc
    approval = brief.get("coordinator_approval")
    # `transition_digest` binds the approval to the exact transition it was given for; a brief
    # written before that field existed carries the historical two-field approval.
    if (
        not isinstance(approval, dict)
        or set(approval)
        not in (
            {"approved_by", "approved_at"},
            {"approved_by", "approved_at", "transition_digest"},
        )
        or not all(non_empty(value) for value in approval.values())
    ):
        raise ContractError(
            "dispatch brief requires coordinator_approval with approved_by and approved_at",
            remedy="have the coordinator record coordinator_approval.approved_by and .approved_at before this brief is used",
        )
    if (
        expected_transport is not None
        and brief.get("resolved_transport", expected_transport) != expected_transport
    ):
        raise ContractError(
            f"dispatch brief selected a non-{expected_transport} transport",
            remedy=f"send this dispatch through the {expected_transport} adapter, or drop expected_transport if another transport is intended",
        )
    for field in (
        "ticket",
        "role",
        "branch",
        "worktree",
        "definition_of_done",
        "prohibited_changes",
        "verification_commands",
        "required_gates",
        "dependencies",
    ):
        if field not in brief:
            raise ContractError(
                f"dispatch brief is missing {field!r}", remedy=INTERNAL_INVARIANT_REMEDY
            )
    if not non_empty(brief["ticket"]) or not non_empty(brief["role"]):
        raise ContractError(
            "dispatch brief ticket and role must be non-empty strings",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if not non_empty(brief["branch"]) or (
        brief.get("zone") is not None and not non_empty(brief["zone"])
    ):
        raise ContractError(
            "dispatch brief branch must be a non-empty string and zone, when recorded, too",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if not non_empty(brief["worktree"]):
        raise ContractError(
            "dispatch brief worktree must be a non-empty string",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    attestation_required = config.get("worker_attestation_required", False)
    if not isinstance(attestation_required, bool):
        raise ContractError(
            "project worker_attestation_required must be a boolean",
            remedy="set worker_attestation_required to true or false in the project orchestration config",
        )
    if brief.get("worker_attestation_required", False) is not attestation_required:
        raise ContractError(
            "dispatch brief worker_attestation_required does not match project policy",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if attestation_required and (not non_empty(brief.get("snapshot_commit"))):
        raise ContractError(
            "attested dispatch brief requires a non-empty snapshot_commit",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if not isinstance(brief["definition_of_done"], list) or not all(
        non_empty(item) for item in brief["definition_of_done"]
    ):
        raise ContractError(
            "dispatch brief definition_of_done must be a non-empty list of strings",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if not isinstance(brief["prohibited_changes"], list) or not all(
        non_empty(item) for item in brief["prohibited_changes"]
    ):
        raise ContractError(
            "dispatch brief prohibited_changes must be a non-empty list of strings",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    for field in ("verification_commands", "required_gates", "dependencies"):
        entries = brief[field]
        if not isinstance(entries, list) or not all(
            non_empty(item) for item in entries
        ):
            raise ContractError(
                f"dispatch brief {field} must be a list of strings",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
    require_accepted_verification_commands(
        brief["verification_commands"],
        {**config, acceptance_commands.FIELD: acceptance_commands.pairs(brief)},
        str(brief.get("role")),
        str(brief.get("purpose")),
        brief=brief,
        allowed_paths=allowed_paths,
    )
    branch = brief["branch"]
    pattern = project.get("branch_pattern", r"^feature/issue-[0-9]+-.+")
    base = project.get("base_branch", "master")
    try:
        valid_branch = (
            isinstance(pattern, str) and re.fullmatch(pattern, branch) is not None
        )
    except re.error as exc:
        raise ContractError(
            "project config has an invalid branch_pattern",
            remedy="fix the branch_pattern regular expression in the project config",
        ) from exc
    if branch.startswith("integration/") or branch == base or not valid_branch:
        raise ContractError(
            "dispatch brief branch must be an issue branch and never a protected or integration branch",
            remedy=f"use an issue branch matching {pattern!r}, never {base!r} or an integration/* branch",
        )
    role_name = brief["role"]
    role = (
        role_manifest
        if role_manifest is not None
        else load_role_manifest(roles_root / f"{role_name}.md")
    )
    assignment = resolve_assignment(
        config, role, role_name, brief.get("resolved_runtime")
    )
    if brief.get("access") != role["mode"]:
        raise ContractError(
            f"dispatch brief access must be {role['mode']!r} for role {role_name!r}",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    scope = brief.get("write_paths")
    if role["mode"] == "write" and (
        not string_list(scope)
        or not scope
        or not paths_inside(scope, assignment["write_ceiling"])
    ):
        raise ContractError(
            "write dispatch paths must be an explicit scope inside its role write ceiling",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    if role["mode"] == "read-only" and brief.get("write_paths"):
        raise ContractError(
            "read-only role cannot receive write paths",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    for field, expected in (
        ("resolved_provider_profile", assignment["profile_id"]),
        ("resolved_model", assignment["model"]),
        ("resolved_effort", assignment["effort"]),
        ("resolved_transport", assignment["transport"]),
    ):
        if field in brief and brief[field] != expected:
            raise ContractError(
                f"dispatch brief {field} does not match the project assignment",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
    return role, assignment


def _policy_problem(
    config: Mapping[str, object],
    key: str,
    fields: set[str],
    *,
    booleans: set[str] | None = None,
    minimum: int = 1,
) -> list[str]:
    """Валидировать небольшие числовые карты политик без зависимости от JSON-schema в рантайме."""
    value = config.get(key)
    if value is None:
        return []
    if not isinstance(value, dict):
        return [f"orchestration {key} must be an object"]
    problems: list[str] = []
    unknown = sorted(set(value) - fields - (booleans or set()))
    if unknown:
        problems.append(
            f"orchestration {key} has unknown field(s): {', '.join(unknown)}"
        )
    for field in fields:
        if field not in value:
            continue
        item = value[field]
        field_min = 0 if (key, field) in ZERO_ALLOWED_POLICY_FIELDS else minimum
        if isinstance(item, bool) or not isinstance(item, int) or item < field_min:
            qualifier = (
                "a non-negative integer" if field_min == 0 else "a positive integer"
            )
            problems.append(f"orchestration {key}.{field} must be {qualifier}")
    for field in booleans or set():
        if field in value and not isinstance(value[field], bool):
            problems.append(f"orchestration {key}.{field} must be a boolean")
    return problems


REPO_MAP_TIER_ORDER = ("minimal", "full")
REPO_MAP_POLICY_ROLES = ("architect", "developer", "code-review", *REVIEW_AXIS_ROLES)
# Work roles that own no verification gate: the architect runs only decision-specific checks
# (roles/architect.md), so it must never receive the batch's full QA suite in its brief. The
# diagnostician's full suite would fail on its own red test (roles/diagnostician.md).
NO_GATE_WORK_ROLES = frozenset({"architect", "diagnostician", PR_PREPARATION_ROLE})
# Work roles with a focused verification list of their own (``role_verification_commands``): they
# never receive the full QA gate.
FOCUSED_GATE_WORK_ROLES = frozenset({"developer", "rebaser", *REVIEW_ROLES})


def role_verification_commands(
    source: Mapping[str, object], role: str, purpose: str
) -> object:
    """Вернуть список проверок, положенный роли в brief.

    ``source`` — конфиг оркестрации или замороженный batch: developer, rebaser и code-review получают свои
    фокусные списки с откатом на ``verification_commands``, architect — пустой список, остальные
    роли и не-``work`` цели — полный ``verification_commands``. Команды приёмки, которые источник
    отдал QA (``acceptance_commands``, #1715), уходят из списка любой другой роли, если этот список
    содержит весь gate.
    """
    fallback = source.get("verification_commands")
    if purpose != "work":
        return fallback
    if role == MUTATION_QA_ROLE:
        # The command names an operation of the runner; only the plan of a brief derives it.
        return []
    if role in NO_GATE_WORK_ROLES:
        return []
    commands = fallback
    if role in {"developer", "rebaser"}:
        # The rebaser adds no behaviour: the developer's focused proof is enough (ADR 0034).
        commands = source.get("developer_verification_commands", fallback)
    elif role in REVIEW_ROLES:
        commands = source.get("review_verification_commands", fallback)
    if role == "qa" or not string_list(commands) or not string_list(fallback):
        return commands
    return acceptance_commands.leave_to_qa(
        commands, fallback, acceptance_commands.commands(source)
    )


def qa_gate_commands(source: Mapping[str, object]) -> object:
    """Вернуть полный QA gate источника: ``pre_qa_commands``, затем ``verification_commands``.

    Этот список замораживает ``batch create``, и проверка brief допускает его же. Если одно из
    значений не список строк, функция возвращает ``verification_commands`` без изменений: значения
    проверяет вызывающий.
    """
    commands = source.get("verification_commands")
    pre_qa = source.get("pre_qa_commands")
    if not pre_qa or not string_list(pre_qa) or not string_list(commands):
        return commands
    return [*pre_qa, *commands]


# The field of a verification profile that holds the commands of each work role.
PROFILE_FIELD_BY_ROLE = {
    "developer": "developer",
    "code-review": "review",
    **dict.fromkeys(REVIEW_AXIS_ROLES, "review"),
}


def accepted_verification_commands(
    source: Mapping[str, object],
    role: str,
    purpose: str,
    *,
    brief: Mapping[str, object] | None = None,
    allowed_paths: list[str] | None = None,
) -> list[object]:
    """Вернуть допустимые списки проверок для уже записанного brief роли.

    Brief architect, созданный до исключения роли из полного gate, ещё несёт полный
    ``verification_commands``; такие записи остаются валидными, чтобы незавершённые batch
    продолжались без ручной правки ledger.

    Конфиг с ``verification_profiles`` допускает список того профиля, который покрывает
    ``allowed_paths`` batch, и только его: ``batch create`` замораживает именно этот список.
    Brief developer-retry допускает команды ``retry_verification`` источника над
    ``related_tests`` своего Context Package (сводка brief привязана к пакету его
    ``context_package_sha256``); замороженный batch несёт этот ключ, только если он был задан
    при ``batch create``.

    Роль с полным gate допускает его и в форме, которую замораживает ``batch create``: проверки
    ``pre_qa_commands`` перед списком (``qa_gate_commands``).

    Brief с планом ``ticket-diff`` допускает команды, выведенные из плана
    (``ticket_diff_plan_commands``), в том числе brief первого developer с планом по ожидаемому
    diff (#1292).
    """
    if role == MUTATION_QA_ROLE and purpose == "work":
        # Never the full QA gate: the phase runs exactly the stage of its own plan.
        planned = mutation_plan_commands(brief.get("verification_plan") if brief else None)
        return [] if planned is None else [planned]
    accepted = [role_verification_commands(source, role, purpose)]
    if purpose != "work" or role not in FOCUSED_GATE_WORK_ROLES | NO_GATE_WORK_ROLES:
        gate = qa_gate_commands(source)
        if gate not in accepted:
            accepted.append(gate)
    if purpose != "work":
        return accepted
    if role in NO_GATE_WORK_ROLES:
        accepted.append(source.get("verification_commands"))
    field = PROFILE_FIELD_BY_ROLE.get(role)
    profile = (
        verification_profile_for(source, allowed_paths)
        if field is not None and allowed_paths
        else None
    )
    if profile is not None and field is not None and string_list(profile.get(field)):
        accepted.append(profile[field])
    plan = brief.get("verification_plan") if brief is not None else None
    if brief is not None and (
        role != "developer" or is_developer_retry(brief) or expected_diff_plan(plan)
    ):
        derived = ticket_diff_plan_commands(plan)
        if derived is not None:
            accepted.append(derived)
    if role == "developer" and brief is not None and is_developer_retry(brief):
        summary = brief.get("context_package_summary")
        retry = retry_verification_commands(
            source.get("retry_verification"),
            summary.get("related_tests") if isinstance(summary, dict) else None,
        )
        if retry is not None:
            accepted.append(retry)
    return accepted


def require_accepted_verification_commands(
    commands: object,
    source: Mapping[str, object],
    role: str,
    purpose: str,
    *,
    brief: Mapping[str, object] | None = None,
    allowed_paths: list[str] | None = None,
) -> None:
    """Отказать, если ``commands`` нет среди списков, которые ``source`` допускает для роли.

    Одна проверка для ``dispatch create`` (через ``validate_brief_policy``) и ``dispatch preflight``,
    чтобы они не расходились ни в решении, ни в тексте отказа.
    """
    accepted = accepted_verification_commands(
        source, role, purpose, brief=brief, allowed_paths=allowed_paths
    )
    if commands not in accepted:
        raise ContractError(
            "dispatch brief verification_commands must exactly match its project role configuration",
            remedy="regenerate this brief so verification_commands matches the project's role verification_commands",
        )


def _allowed_names(names: Iterable[str]) -> str:
    """The suffix of an unknown-key problem: the exact names the key may take."""
    return f" (allowed: {', '.join(sorted(names))})"


def _repo_map_policy_problems(config: Mapping[str, object]) -> list[str]:
    """Валидировать политику Repo Map без импорта её базовых ресурсов возможностей."""
    value = config.get("repo_map_policy")
    if value is None:
        return []
    if not isinstance(value, dict):
        return ["orchestration repo_map_policy must be an object"]
    numeric = {
        "max_files",
        "max_file_bytes",
        "max_path_length",
        "max_symbol_length",
        "max_signature_length",
        "timeout_seconds",
        "max_tokens",
        "parser_bundle_timeout_seconds",
        "parser_bundle_max_output_bytes",
    }
    patterns = {
        "allow_paths",
        "deny_paths",
        "redact_paths",
        "redact_symbols",
        "python_source_roots",
        "parser_bundle_registry_paths",
    }
    enum_values = {
        "tier": set(REPO_MAP_TIER_ORDER),
        "min_tier": set(REPO_MAP_TIER_ORDER),
    }
    structured = {"min_tier_by_role"}
    unknown = sorted(set(value) - numeric - patterns - set(enum_values) - structured)
    problems: list[str] = []
    if unknown:
        problems.append(
            f"orchestration repo_map_policy has unknown field(s): {', '.join(unknown)}"
        )
    for field in numeric:
        if field in value and (
            not _is_int(value[field]) or cast(int, value[field]) < 1
        ):
            problems.append(
                f"orchestration repo_map_policy.{field} must be a positive integer"
            )
    for field in patterns:
        if field in value:
            item = value[field]
            if not isinstance(item, list) or any(
                not isinstance(entry, str) or not entry for entry in item
            ):
                problems.append(
                    f"orchestration repo_map_policy.{field} must be a list of non-empty path globs"
                )
    for field, choices in enum_values.items():
        if field in value and (
            problem := enum_problem(
                f"orchestration repo_map_policy.{field}", value[field], choices
            )
        ):
            problems.append(problem)
    if "min_tier_by_role" in value:
        by_role = value["min_tier_by_role"]
        if not isinstance(by_role, dict):
            problems.append(
                "orchestration repo_map_policy.min_tier_by_role must be an object"
            )
        else:
            for role_name, tier in by_role.items():
                if role_name not in REPO_MAP_POLICY_ROLES:
                    problems.append(
                        f"orchestration repo_map_policy.min_tier_by_role names unknown role {role_name!r}"
                        + _allowed_names(REPO_MAP_POLICY_ROLES)
                    )
                if problem := enum_problem(
                    f"orchestration repo_map_policy.min_tier_by_role.{role_name}",
                    tier,
                    REPO_MAP_TIER_ORDER,
                ):
                    problems.append(problem)
    return problems


def resolve_min_repo_map_tier(
    config: Mapping[str, object], role_name: str
) -> str | None:
    """Минимальный уровень Repo Map, которому должен соответствовать Context Package роли при допуске к диспетчеризации.

    Порядок разрешения: запись роли в repo_map_policy.min_tier_by_role, затем общерепозиторный
    repo_map_policy.min_tier, иначе None (без ограничений). Без repo_map_policy или без обоих
    полей всегда возвращает None, поэтому проект без этой настройки никогда не блокируется деградацией Repo Map.
    """
    policy = config.get("repo_map_policy")
    if not isinstance(policy, dict):
        return None
    by_role = policy.get("min_tier_by_role")
    if isinstance(by_role, dict):
        role_value = by_role.get(role_name)
        if isinstance(role_value, str) and role_value in REPO_MAP_TIER_ORDER:
            return role_value
    default_value = policy.get("min_tier")
    if isinstance(default_value, str) and default_value in REPO_MAP_TIER_ORDER:
        return default_value
    return None


def resolve_allowed_tools(
    config: Mapping[str, object],
    role_name: str,
    mode: str,
    *,
    role_manifest: Mapping[str, object] | None = None,
    test_author: bool = False,
) -> list[str]:
    """Инструменты, фиксируемые в brief роли.

    Если манифест роли объявляет `tools`, этот список является потолком: `tool_policy.roles[role]`
    может только сужать его (непустое подмножество), а отсутствие записи роли не откатывается к
    `tool_policy.modes[mode]` или `DEFAULT_ALLOWED_TOOLS[mode]`.
    """
    policy = config.get("tool_policy")
    role_entries = (
        policy.get("roles")
        if isinstance(policy, dict) and isinstance(policy.get("roles"), dict)
        else None
    )
    if isinstance(role_manifest, Mapping) and "tools" in role_manifest:
        ceiling = role_manifest["tools"]
        if not valid_tool_list(ceiling):
            raise ContractError(
                f"role manifest {role_name!r} tools must be a non-empty list of unique tool names",
                remedy=f"fix tools in the {role_name!r} role manifest",
            )
        if role_entries is not None and role_name in role_entries:
            override = role_entries[role_name]
            if not valid_tool_list(override):
                raise ContractError(
                    f"tool_policy.roles.{role_name} must be a non-empty list of unique tool names",
                    remedy=f"set tool_policy.roles.{role_name} to a non-empty subset of manifest tools",
                )
            extra = sorted(set(override) - set(ceiling))
            if extra:
                raise ContractError(
                    f"tool_policy.roles.{role_name} exceeds manifest tools: {', '.join(extra)}",
                    remedy=f"keep tool_policy.roles.{role_name} within the role manifest tools {ceiling}",
                )
            return list(override)
        return list(ceiling)
    if isinstance(policy, dict):
        for section, key in (("roles", role_name), ("modes", mode)):
            entries = policy.get(section)
            if isinstance(entries, dict) and key in entries:
                return list(entries[key])
    tools = list(DEFAULT_ALLOWED_TOOLS[mode])
    if test_author and role_name == "developer" and mode == "write":
        tools.append("Agent(test-author)")
    return tools


def valid_tool_list(value: object) -> TypeGuard[list[str]]:
    """Проверить, что значение является непустым списком уникальных имён инструментов."""
    return string_list(value) and bool(value) and len(set(value)) == len(value)


def _tool_policy_problems(
    config: Mapping[str, object],
    role_names: set[str],
    roles: Mapping[str, JsonObject] | None = None,
) -> list[str]:
    """Валидировать структуру и допустимые значения конфигурации tool_policy."""
    if "tool_policy" not in config:
        return []
    policy = config["tool_policy"]
    if not isinstance(policy, dict):
        return ["orchestration tool_policy must be an object"]
    problems: list[str] = []
    unknown = sorted(set(policy) - set(TOOL_POLICY_SECTIONS))
    if unknown:
        problems.append(
            f"orchestration tool_policy has unknown field(s): {', '.join(unknown)}"
        )
    for section, known in (("modes", ROLE_MODES), ("roles", role_names)):
        if section not in policy:
            continue
        entries = policy[section]
        if not isinstance(entries, dict):
            problems.append(f"orchestration tool_policy.{section} must be an object")
            continue
        for name, tools in entries.items():
            if name not in known:
                problems.append(
                    f"orchestration tool_policy.{section} names unknown entry {name!r}"
                    + _allowed_names(known)
                )
            if not valid_tool_list(tools):
                problems.append(
                    f"orchestration tool_policy.{section}.{name} must be a non-empty list of unique tool names"
                )
                continue
            if section == "roles" and roles is not None and name in roles:
                ceiling = roles[name].get("tools")
                if valid_tool_list(ceiling):
                    extra = sorted(set(tools) - set(ceiling))
                    if extra:
                        problems.append(
                            f"orchestration tool_policy.roles.{name} exceeds manifest tools: "
                            + ", ".join(extra)
                        )
    return problems


ATTENTION_POLICY_FIELDS = {
    "retry_queue_seconds": 1,
    "max_infrastructure_retries": 0,
    "stale_dispatch_seconds": 1,
    "heartbeat_interval_seconds": 1,
}


def _operational_policy_problems(config: Mapping[str, object]) -> list[str]:
    """Валидировать параметры операционного цикла: attention_policy, approval_ttl_seconds и extensions."""
    problems: list[str] = []
    if "infrastructure_retry_policy" in config:
        retry = config["infrastructure_retry_policy"]
        if (
            not isinstance(retry, dict)
            or set(retry) != {"enabled"}
            or not isinstance(retry.get("enabled"), bool)
        ):
            problems.append(
                "orchestration infrastructure_retry_policy must contain only enabled (boolean)"
            )
    attention = config.get("attention_policy")
    if attention is not None:
        if not isinstance(attention, dict):
            problems.append("orchestration attention_policy must be an object")
        else:
            unknown = sorted(set(attention) - set(ATTENTION_POLICY_FIELDS))
            if unknown:
                problems.append(
                    f"orchestration attention_policy has unknown field(s): {', '.join(unknown)}"
                )
            for field, minimum in ATTENTION_POLICY_FIELDS.items():
                value = attention.get(field)
                if field in attention and (
                    isinstance(value, bool)
                    or not isinstance(value, int)
                    or value < minimum
                ):
                    qualifier = (
                        "a non-negative integer"
                        if minimum == 0
                        else "a positive integer"
                    )
                    problems.append(
                        f"orchestration attention_policy.{field} must be {qualifier}"
                    )
    ttl = config.get("approval_ttl_seconds")
    if ttl is not None and (
        isinstance(ttl, bool) or not isinstance(ttl, int) or ttl < 1
    ):
        problems.append("orchestration approval_ttl_seconds must be a positive integer")
    lease_ttl = config.get("lease_ttl_seconds")
    if lease_ttl is not None and (
        isinstance(lease_ttl, bool)
        or not isinstance(lease_ttl, int)
        or not 1 <= lease_ttl <= MAX_LEASE_TTL_SECONDS
    ):
        problems.append(
            "orchestration lease_ttl_seconds must be an integer from 1 to "
            f"{MAX_LEASE_TTL_SECONDS}"
        )
    selected = config.get("extensions")
    if selected is not None:
        if not isinstance(selected, dict):
            problems.append("orchestration extensions must be an object")
        else:
            unknown = sorted(set(selected) - set(EXTENSION_KINDS))
            if unknown:
                problems.append(
                    f"orchestration extensions has unknown interface(s): {', '.join(unknown)}"
                    + _allowed_names(EXTENSION_KINDS)
                )
            for kind, name in selected.items():
                if kind not in EXTENSION_KINDS:
                    continue
                # A spelling of 'none' is never taken for a module named 'None'.
                variant = near_miss(name, (DEFAULT_EXTENSION,))
                if variant:
                    problems.append(
                        f"orchestration extensions.{kind} must be 'none' or a name like 'module:factory' "
                        f"(got {name!r}; write exactly {DEFAULT_EXTENSION!r})"
                    )
                elif not isinstance(name, str) or (
                    name != DEFAULT_EXTENSION and EXTENSION_NAME.fullmatch(name) is None
                ):
                    problems.append(
                        f"orchestration extensions.{kind} must be 'none' or a name like 'module:factory'"
                    )
    return problems


def autopilot_policy_problems(value: object) -> list[str]:
    """Validate the optional ``autopilot_policy`` orchestration configuration section."""
    if value is None:
        return ["orchestration autopilot_policy must be an object (got null)"]
    if not isinstance(value, dict):
        return ["orchestration autopilot_policy must be an object"]
    problems: list[str] = []
    unknown = sorted(set(value) - AUTOPILOT_POLICY_FIELDS)
    if unknown:
        problems.append(
            f"orchestration autopilot_policy has unknown field(s): {', '.join(unknown)}"
            + _allowed_names(AUTOPILOT_POLICY_FIELDS)
        )
    enum_fields = {"profile", "on_ticket_failure", "final_pr_mode"}
    for key, item in value.items():
        if key in AUTOPILOT_POLICY_FIELDS and key not in enum_fields and item is None:
            problems.append(f"orchestration autopilot_policy.{key} must not be null")
    if "profile" in value:
        if problem := enum_problem(
            "orchestration autopilot_policy.profile",
            value["profile"],
            AUTOPILOT_PROFILES,
        ):
            problems.append(problem)
    if "on_ticket_failure" in value:
        if problem := enum_problem(
            "orchestration autopilot_policy.on_ticket_failure",
            value["on_ticket_failure"],
            AUTOPILOT_ON_TICKET_FAILURE,
        ):
            problems.append(problem)
    if "final_pr_mode" in value:
        if problem := enum_problem(
            "orchestration autopilot_policy.final_pr_mode",
            value["final_pr_mode"],
            AUTOPILOT_FINAL_PR_MODES,
        ):
            problems.append(problem)
    if (
        "auto_accept_risk_triggers" in value
        and value["auto_accept_risk_triggers"] is not None
    ):
        triggers = value["auto_accept_risk_triggers"]
        if not isinstance(triggers, list):
            problems.append(
                "orchestration autopilot_policy.auto_accept_risk_triggers must be an array of risk trigger strings"
            )
        else:
            seen: set[str] = set()
            for index, trigger in enumerate(triggers):
                if problem := enum_problem(
                    f"orchestration autopilot_policy.auto_accept_risk_triggers[{index}]",
                    trigger,
                    CODE_REVIEW_REQUIRED_RISK_TRIGGERS,
                ):
                    problems.append(problem)
                elif isinstance(trigger, str):
                    if trigger in seen:
                        problems.append(
                            f"orchestration autopilot_policy.auto_accept_risk_triggers contains duplicate trigger {trigger!r}"
                        )
                    seen.add(trigger)
    for int_field in ("max_fix_chain_steps", "veto_breaker_threshold"):
        if int_field in value and value[int_field] is not None:
            item = value[int_field]
            if not _is_int(item) or item < 1:
                problems.append(
                    f"orchestration autopilot_policy.{int_field} must be a positive integer (>= 1)"
                )
    if "platform_breaker" in value and value["platform_breaker"] is not None:
        breaker = value["platform_breaker"]
        if not isinstance(breaker, dict):
            problems.append(
                "orchestration autopilot_policy.platform_breaker must be an object"
            )
        else:
            unknown_breaker = sorted(set(breaker) - AUTOPILOT_PLATFORM_BREAKER_FIELDS)
            if unknown_breaker:
                problems.append(
                    f"orchestration autopilot_policy.platform_breaker has unknown field(s): {', '.join(unknown_breaker)}"
                    + _allowed_names(AUTOPILOT_PLATFORM_BREAKER_FIELDS)
                )
            if "enabled" in breaker and not isinstance(breaker["enabled"], bool):
                problems.append(
                    "orchestration autopilot_policy.platform_breaker.enabled must be a boolean"
                )
            for field in ("failure_threshold", "window_seconds"):
                if field in breaker and (
                    not _is_int(breaker[field]) or cast(int, breaker[field]) < 1
                ):
                    problems.append(
                        f"orchestration autopilot_policy.platform_breaker.{field} must be a positive integer (>= 1)"
                    )
    if "budget_ceiling" in value and value["budget_ceiling"] is not None:
        ceiling = value["budget_ceiling"]
        if not isinstance(ceiling, dict):
            problems.append(
                "orchestration autopilot_policy.budget_ceiling must be an object"
            )
        else:
            unknown_ceiling = sorted(set(ceiling) - AUTOPILOT_BUDGET_CEILING_FIELDS)
            if unknown_ceiling:
                problems.append(
                    f"orchestration autopilot_policy.budget_ceiling has unknown field(s): {', '.join(unknown_ceiling)}"
                    + _allowed_names(AUTOPILOT_BUDGET_CEILING_FIELDS)
                )
            for field in ("max_tickets", "max_total_dispatches", "max_wall_seconds"):
                if field in ceiling and (
                    not _is_int(ceiling[field]) or cast(int, ceiling[field]) < 1
                ):
                    problems.append(
                        f"orchestration autopilot_policy.budget_ceiling.{field} must be a positive integer (>= 1)"
                    )
    return problems


def logging_problems(value: object) -> list[str]:
    """Validate the optional Serilog-style ``logging`` orchestration configuration section."""
    if value is None:
        return ["orchestration logging must be an object (got null)"]
    if not isinstance(value, dict):
        return ["orchestration logging must be an object"]
    problems: list[str] = []
    unknown = sorted(set(value) - LOGGING_FIELDS)
    if unknown:
        problems.append(
            f"orchestration logging has unknown field(s): {', '.join(unknown)}"
            + _allowed_names(LOGGING_FIELDS)
        )
    for key, item in value.items():
        if key in LOGGING_FIELDS and item is None:
            problems.append(f"orchestration logging.{key} must not be null")
    if "minimum_level" in value and value["minimum_level"] is not None:
        minimum = value["minimum_level"]
        if not isinstance(minimum, dict):
            problems.append("orchestration logging.minimum_level must be an object")
        else:
            unknown_min = sorted(set(minimum) - LOGGING_MINIMUM_LEVEL_FIELDS)
            if unknown_min:
                problems.append(
                    f"orchestration logging.minimum_level has unknown field(s): {', '.join(unknown_min)}"
                    + _allowed_names(LOGGING_MINIMUM_LEVEL_FIELDS)
                )
            if "default" in minimum:
                if problem := enum_problem(
                    "orchestration logging.minimum_level.default",
                    minimum["default"],
                    LOGGING_LEVELS,
                ):
                    problems.append(problem)
            if "override" in minimum:
                overrides = minimum["override"]
                if not isinstance(overrides, dict):
                    problems.append(
                        "orchestration logging.minimum_level.override must be an object"
                    )
                else:
                    for ctx, level in overrides.items():
                        if (
                            not isinstance(ctx, str)
                            or LOGGING_SOURCE_CONTEXT_PATTERN.fullmatch(ctx) is None
                        ):
                            problems.append(
                                f"orchestration logging.minimum_level.override has invalid source_context key {ctx!r}; "
                                "expected dot-separated identifier segments matching ^[A-Za-z][A-Za-z0-9_]*(?:\\.[A-Za-z][A-Za-z0-9_]*)*$"
                            )
                        if problem := enum_problem(
                            f"orchestration logging.minimum_level.override.{ctx}",
                            level,
                            LOGGING_LEVELS,
                        ):
                            problems.append(problem)
    if "enrich" in value and value["enrich"] is not None:
        enrich = value["enrich"]
        if not isinstance(enrich, list):
            problems.append(
                "orchestration logging.enrich must be an array of enrich field strings"
            )
        else:
            seen: set[str] = set()
            for index, field in enumerate(enrich):
                if problem := enum_problem(
                    f"orchestration logging.enrich[{index}]",
                    field,
                    LOGGING_ENRICH_FIELDS,
                ):
                    problems.append(problem)
                elif isinstance(field, str):
                    if field in seen:
                        problems.append(
                            f"orchestration logging.enrich contains duplicate field {field!r}"
                        )
                    seen.add(field)
    for bool_field in ("redact_secrets", "redirect_in_tui"):
        if bool_field in value and value[bool_field] is not None:
            if not isinstance(value[bool_field], bool):
                problems.append(f"orchestration logging.{bool_field} must be a boolean")
    if "write_to" in value and value["write_to"] is not None:
        write_to = value["write_to"]
        if not isinstance(write_to, dict):
            problems.append("orchestration logging.write_to must be an object")
        else:
            unknown_sinks = sorted(set(write_to) - set(LOGGING_WRITE_TO_SINKS))
            if unknown_sinks:
                problems.append(
                    f"orchestration logging.write_to has unknown sink(s): {', '.join(unknown_sinks)}"
                    + _allowed_names(LOGGING_WRITE_TO_SINKS)
                )
            if "file" in write_to:
                file_sink = write_to["file"]
                if not isinstance(file_sink, dict):
                    problems.append(
                        "orchestration logging.write_to.file must be an object"
                    )
                else:
                    unknown_file = sorted(set(file_sink) - LOGGING_FILE_SINK_FIELDS)
                    if unknown_file:
                        problems.append(
                            f"orchestration logging.write_to.file has unknown field(s): {', '.join(unknown_file)}"
                            + _allowed_names(LOGGING_FILE_SINK_FIELDS)
                        )
                    if "enabled" in file_sink and not isinstance(
                        file_sink["enabled"], bool
                    ):
                        problems.append(
                            "orchestration logging.write_to.file.enabled must be a boolean"
                        )
                    for field in ("max_size", "max_age", "retained_files"):
                        if field in file_sink and (
                            not _is_int(file_sink[field])
                            or cast(int, file_sink[field]) < 1
                        ):
                            problems.append(
                                f"orchestration logging.write_to.file.{field} must be a positive integer (>= 1)"
                            )
            if "sqlite" in write_to:
                sqlite_sink = write_to["sqlite"]
                if not isinstance(sqlite_sink, dict):
                    problems.append(
                        "orchestration logging.write_to.sqlite must be an object"
                    )
                else:
                    unknown_sqlite = sorted(
                        set(sqlite_sink) - LOGGING_SQLITE_SINK_FIELDS
                    )
                    if unknown_sqlite:
                        problems.append(
                            f"orchestration logging.write_to.sqlite has unknown field(s): {', '.join(unknown_sqlite)}"
                            + _allowed_names(LOGGING_SQLITE_SINK_FIELDS)
                        )
                    if "enabled" in sqlite_sink and not isinstance(
                        sqlite_sink["enabled"], bool
                    ):
                        problems.append(
                            "orchestration logging.write_to.sqlite.enabled must be a boolean"
                        )
                    for field in ("retention_days", "max_rows"):
                        if field in sqlite_sink and (
                            not _is_int(sqlite_sink[field])
                            or cast(int, sqlite_sink[field]) < 1
                        ):
                            problems.append(
                                f"orchestration logging.write_to.sqlite.{field} must be a positive integer (>= 1)"
                            )
    return problems


def _docker_container_named(policy: object) -> bool:
    """Whether the built-in container executor has a container to run: the defaults name it,
    or, without defaults, ``operations.qa`` does (#1014)."""
    if not isinstance(policy, dict):
        return False
    if "defaults" in policy:
        defaults = policy["defaults"]
        return isinstance(defaults, dict) and "container" in defaults
    operations = policy.get("operations")
    qa = operations.get("qa") if isinstance(operations, dict) else None
    return isinstance(qa, dict) and "container" in qa


# Diagnostic messages stay within the 256 characters that ``safe_value`` shows.
def docker_in_process_warning(role: str) -> str:
    """The executor launches only an external dispatch (ADR 0025), so an in-process role that
    access_policy names is blocked at every dispatch preflight (#1014)."""
    return (
        f"{DOCKER_PROBLEM_PREFIX} blocks in-process role {role!r}: set its transport to external, "
        f"or remove access_policy.defaults and access_policy.roles.{role}"
    )


def docker_role_container_warning(role: str) -> str:
    """Without defaults, a ``roles`` override puts its role under the executor with no
    container, so its dispatch preflight is blocked (#1014)."""
    return (
        f"{DOCKER_PROBLEM_PREFIX} has no container for role {role!r}: access_policy has no "
        f"defaults, so set access_policy.roles.{role}.container"
    )


def docker_role_warnings(config: Mapping[str, object]) -> list[str]:
    """The roles the built-in container executor would block at every dispatch preflight, named
    when the config loads (#1014): an in-process role that access_policy names, and, without
    defaults, a role override without a container. Warnings, not errors: the config still serves
    its other roles, its container QA and the commands of past dispatches."""
    extensions = config.get("extensions")
    policy = config.get("access_policy")
    if not (
        isinstance(extensions, dict)
        and extensions.get("runtime_access") == "docker"
        and isinstance(policy, dict)
    ):
        return []
    assignments = config.get("assignment_plans")
    warnings = [
        docker_in_process_warning(role)
        for role, plan in sorted(
            assignments.items() if isinstance(assignments, dict) else ()
        )
        # QA runs as the coordinator's own operation, never through its role transport.
        if role != "qa"
        and isinstance(plan, dict)
        and plan.get("transport", "in-process") == "in-process"
        and role_access_authored(policy, role)
    ]
    roles = policy.get("roles")
    if "defaults" not in policy and isinstance(roles, dict):
        warnings.extend(
            docker_role_container_warning(role)
            for role, layer in sorted(roles.items())
            if isinstance(layer, dict) and "container" not in layer
        )
    return warnings


def context_limit_warnings(config: Mapping[str, object]) -> list[str]:
    """Warn when an explicit ``adaptive_continuation_policy.context_limit`` is below an explicit
    ``context_package_policy.max_tokens`` and will be raised automatically (#1486)."""
    adaptive = config.get("adaptive_continuation_policy")
    package = config.get("context_package_policy")
    if not (isinstance(adaptive, dict) and isinstance(package, dict)):
        return []
    limit = adaptive.get("context_limit")
    max_tokens = package.get("max_tokens")
    if not (_is_int(limit) and _is_int(max_tokens) and limit >= 1 and max_tokens >= 1):
        return []
    window = (
        DEFAULT_CONTEXT_PACKAGE_POLICY["context_window_tokens"]
        if "context_window_tokens" not in package
        else package.get("context_window_tokens")
    )
    reserve = (
        DEFAULT_CONTEXT_PACKAGE_POLICY["reserved_prompt_tokens"]
        if "reserved_prompt_tokens" not in package
        else package.get("reserved_prompt_tokens")
    )
    if (
        not (_is_int(window) and _is_int(reserve))
        or reserve >= window
        or max_tokens > window - reserve
    ):
        return []
    if limit < max_tokens:
        return [
            f"adaptive_continuation_policy.context_limit ({limit}) is below "
            f"context_package_policy.max_tokens ({max_tokens}); effective context_limit "
            f"is raised automatically to {max_tokens}"
        ]
    return []


def role_access_authored(policy: object, role: str | None) -> bool:
    """Whether access_policy names the access of worker ``role``: its ``defaults`` or its own
    ``roles`` override. Any other role keeps the legacy inherit launch (#1014, ADR 0025)."""
    if not isinstance(policy, dict):
        return False
    roles = policy.get("roles")
    return "defaults" in policy or (
        role is not None and isinstance(roles, dict) and role in roles
    )


def access_policy_problems(value: object, roles: set[str]) -> list[str]:
    """Validate authored access independently of role transport and tool policy."""
    from .core.constants import (
        ACCESS_MODES,
        ACCESS_OPERATIONS,
        ACCESS_PERMISSIONS,
        ACCESS_RESOURCES,
        CONTAINER_ENGINES,
    )
    from .container_executor import RUNTIME_SET_NAMES

    errors: list[str] = []
    host_pattern = re.compile(
        r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$"
    )

    def component(item: object, label: str) -> None:
        if not isinstance(item, dict) or set(item) - {
            "mode",
            "network",
            "filesystem",
            "container",
            "environment",
        }:
            errors.append(f"{label} must be an access component object with known keys")
            return
        if "mode" in item and (
            problem := enum_problem(f"{label}.mode", item["mode"], ACCESS_MODES)
        ):
            errors.append(problem)
        if "container" in item:
            container = item["container"]
            if (
                not isinstance(container, dict)
                or set(container) - {"engine", "worker_image", "proxy_image"}
                or "worker_image" not in container
                or container.get("engine", CONTAINER_ENGINES[0])
                not in CONTAINER_ENGINES
                or any(
                    not isinstance(container[key], str)
                    or CONTAINER_IMAGE_REF.fullmatch(container[key]) is None
                    for key in ("worker_image", "proxy_image")
                    if key in container
                )
            ):
                errors.append(
                    f"{label}.container must name a worker_image, an optional proxy_image as "
                    "image references without spaces or a leading '-', and an optional engine "
                    "docker or podman"
                )
        if "environment" in item:
            names = item["environment"]
            if (
                not isinstance(names, list)
                or any(
                    not isinstance(name, str)
                    or ENVIRONMENT_NAME.fullmatch(name) is None
                    for name in names
                )
                or len(set(names)) != len(names)
            ):
                errors.append(
                    f"{label}.environment must list unique variable names, never values"
                )
        if "network" in item:
            network = item["network"]
            hosts = network.get("hosts") if isinstance(network, dict) else None
            if (
                not isinstance(network, dict)
                or set(network) != {"hosts"}
                or not isinstance(hosts, list)
                or any(
                    not isinstance(host, str)
                    or host_pattern.fullmatch(host) is None
                    or any(
                        not part
                        or len(part) > 63
                        or part.startswith("-")
                        or part.endswith("-")
                        for part in host.split(".")
                    )
                    for host in hosts
                )
            ):
                errors.append(
                    f"{label}.network must contain explicit DNS hosts without URLs, ports or wildcards"
                )
        if "filesystem" in item:
            filesystem = item["filesystem"]
            if not isinstance(filesystem, list):
                errors.append(f"{label}.filesystem must be a list")
                return
            invalid = f"{label}.filesystem has an invalid resource/access requirement; cache needs an explicit path"
            variables: list[object] = []
            for requirement in filesystem:
                if not isinstance(requirement, dict) or set(requirement) - {
                    "resource",
                    "access",
                    "path",
                    "variable",
                }:
                    errors.append(invalid)
                    continue
                values = [
                    problem
                    for problem in (
                        enum_problem(
                            f"{label}.filesystem resource",
                            requirement.get("resource"),
                            ACCESS_RESOURCES,
                        ),
                        enum_problem(
                            f"{label}.filesystem access",
                            requirement.get("access"),
                            ACCESS_PERMISSIONS,
                        ),
                    )
                    if problem
                ]
                errors.extend(values)
                if not values and (
                    (
                        requirement["resource"] == "cache"
                        and (
                            not non_empty(requirement.get("path"))
                            or "\x00" in requirement["path"]
                        )
                    )
                    or (
                        requirement["resource"] != "cache"
                        and ("path" in requirement or "variable" in requirement)
                    )
                ):
                    errors.append(invalid)
                if "variable" in requirement:
                    variables.append(requirement["variable"])
            if any(
                not isinstance(name, str)
                or ENVIRONMENT_NAME.fullmatch(name) is None
                or name in RUNTIME_SET_NAMES
                for name in variables
            ) or len(set(map(str, variables))) != len(variables):
                errors.append(
                    f"{label}.filesystem cache variable must be a unique variable name that "
                    f"the runtime does not set itself ({', '.join(sorted(RUNTIME_SET_NAMES))})"
                )

    if not isinstance(value, dict) or set(value) - {"defaults", "roles", "operations"}:
        return [
            "access_policy must be an object with defaults, roles and operations only"
        ]
    if "defaults" in value:
        component(value["defaults"], "access_policy.defaults")
    for section, names in (("roles", roles), ("operations", set(ACCESS_OPERATIONS))):
        if section not in value:
            continue
        overrides = value[section]
        if not isinstance(overrides, dict):
            errors.append(f"access_policy.{section} must be an object")
            continue
        for name, item in overrides.items():
            if name not in names:
                errors.append(
                    f"access_policy.{section} has unknown name {name!r}"
                    + _allowed_names(names)
                )
            component(item, f"access_policy.{section}.{name}")
    return errors


MUTATION_QA_FIELDS = (
    "worker_image",
    "resources",
    "offline",
    "caches",
    "lease_seconds",
    "max_infrastructure_retries",
)
MUTATION_QA_RESOURCES = ("cpus", "memory_mb")
MUTATION_QA_CACHE_FIELDS = ("path", "access", "variable")


def _unknown_fields(value: JsonObject, known: Iterable[str], label: str) -> list[str]:
    extra = sorted(set(value) - set(known))
    return [f"{label} has unknown field(s): {', '.join(extra)}"] if extra else []


def _mutation_cache_problems(caches: object, label: str) -> list[str]:
    """A mutation cache is a ``cache`` requirement of ``access_policy`` without its ``resource``."""
    if not isinstance(caches, list) or not all(isinstance(item, dict) for item in caches):
        return [f"{label} must be a list of objects with path, access and variable"]
    problems = [
        problem
        for index, item in enumerate(caches)
        for problem in _unknown_fields(
            item, MUTATION_QA_CACHE_FIELDS, f"{label}[{index}]"
        )
    ]
    if problems:
        return problems
    filesystem = [{**item, "resource": "cache"} for item in caches]
    return [
        problem.replace("access_policy.defaults.filesystem", label)
        for problem in access_policy_problems(
            {"defaults": {"filesystem": filesystem}}, set()
        )
    ]


def operations_problems(value: object) -> list[str]:
    """Problems of the optional ``operations`` object: the container and the limits of the
    ``mutation-qa`` phase (ADR 0054, section 5). Its mutation policy lives in ``project.json``."""
    label = "orchestration operations"
    if not isinstance(value, dict):
        return [f"{label} must be an object"]
    problems = _unknown_fields(value, ("mutation_qa",), label)
    if "mutation_qa" not in value:
        return problems
    label = f"{label}.mutation_qa"
    operation = value["mutation_qa"]
    if not isinstance(operation, dict):
        return [*problems, f"{label} must be an object"]
    problems += _unknown_fields(operation, MUTATION_QA_FIELDS, label)
    if "worker_image" in operation:
        image = operation["worker_image"]
        if not isinstance(image, str) or CONTAINER_IMAGE_REF.fullmatch(image) is None:
            problems.append(
                f"{label}.worker_image must be an image reference without spaces or a leading '-'"
            )
    if "resources" in operation:
        resources = operation["resources"]
        if not isinstance(resources, dict):
            problems.append(f"{label}.resources must be an object")
        else:
            problems += _unknown_fields(
                resources, MUTATION_QA_RESOURCES, f"{label}.resources"
            )
            cpus = resources.get("cpus", 1)
            if not (
                _is_int(cpus) or isinstance(cpus, float) and math.isfinite(cpus)
            ) or not cpus > 0:
                problems.append(f"{label}.resources.cpus must be a finite number > 0")
            if not _positive_int(resources.get("memory_mb", 1)):
                problems.append(
                    f"{label}.resources.memory_mb must be a positive integer"
                )
    if operation.get("offline", True) is not True:
        problems.append(f"{label}.offline must be true: the phase never gets a network")
    if "caches" in operation:
        problems += _mutation_cache_problems(operation["caches"], f"{label}.caches")
    if not _positive_int(operation.get("lease_seconds", 1)):
        problems.append(f"{label}.lease_seconds must be a positive integer")
    retries = operation.get("max_infrastructure_retries", 0)
    if not _is_int(retries) or retries < 0:
        problems.append(
            f"{label}.max_infrastructure_retries must be a non-negative integer"
        )
    return problems


def health_problems(
    config_path: Path,
    roles_root: Path,
    *,
    project_roles_root: Path | None = None,
) -> list[str]:
    """Вернуть диагностические замечания к здоровью конфигурации без изменения состояния проекта."""
    problems: list[str] = []
    try:
        raw = read_config_file(config_path)
        if raw is None:
            return problems
        config = parse_config_json(raw)
    except (OSError, ValueError) as exc:
        return [f"{config_path.as_posix()} is not valid JSON: {exc}"]
    if not isinstance(config, dict):
        return [f"{config_path.as_posix()} must contain a JSON object"]
    return configuration_problems(
        config,
        roles_root,
        config_path.as_posix(),
        project_roles_root=project_roles_root,
    )


def configuration_problems(
    config: JsonObject,
    roles_root: Path,
    location: str = ".harness/orchestration.json",
    *,
    project_roles_root: Path | None = None,
) -> list[str]:
    """Validate a draft without writing it to the active project config."""
    problems: list[str] = []
    # No shipped config field has a nullable type. Missing optional fields are different
    # from explicitly authored nulls, including in nested policies.
    pending: list[object] = [config]
    while pending:
        item = pending.pop()
        if item is None:
            problems.append(
                "orchestration configuration does not allow explicit null values"
            )
            break
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    reject_error: ContractError | None = None
    try:
        reject_sensitive(config, "project orchestration config")
    except ContractError as exc:
        reject_error = exc
    if reject_error:
        problems.append(str(reject_error))
    # Access-only projects keep session assignments; validate authored values before defaults.
    if not any(
        config.get(key)
        for key in ("assignment_plans", "backend_zones", "provider_profiles")
    ):
        config = {
            "provider_profiles": {},
            "assignment_plans": {},
            "concurrency_budget": 1,
            "verification_commands": [],
            **config,
        }
    missing = [field for field in CONFIG_REQUIRED_FIELDS if field not in config]
    if missing:
        problems.append(f"{location} missing required field(s): {', '.join(missing)}")
    extra = sorted(set(config) - CONFIG_ALLOWED_FIELDS)
    if extra:
        problems.append(f"{location} has unknown field(s): {', '.join(extra)}")
    roles: dict[str, JsonObject] = {}
    if not roles_root.is_dir():
        if {
            key: value for key, value in config.items() if key != "$schema"
        } != EMPTY_SEED_CONFIG:
            problems.append("missing .harness/orchestration/roles")
    else:
        for path in sorted(roles_root.glob("*.md")):
            if path.stem in ROLE_CONTRACT_STEMS:
                continue
            try:
                role = load_role_manifest(path)
            except ContractError as exc:
                problems.append(
                    str(exc).replace("role manifest", "orchestration role manifest")
                )
                continue
            role_problems = validate_role_manifest_data(
                role, path.stem, path.name, source="builtin"
            )
            problems.extend(role_problems)
            if isinstance(role.get("name"), str):
                if role["name"] in roles:
                    problems.append(
                        f"duplicate orchestration role manifest: {role['name']}"
                    )
                roles[role["name"]] = role
    project_role_names: set[str] = set()
    if project_roles_root is not None and (
        project_roles_root.exists() or project_roles_root.is_symlink()
    ):
        repo_boundary = (
            project_roles_root.parent.parent.resolve()
            if project_roles_root.parts[-2:] == (".harness", "roles")
            else project_roles_root.resolve()
        )
        try:
            resolved_dir = project_roles_root.resolve(strict=True)
        except (OSError, RuntimeError):
            problems.append("project roles directory '.harness/roles' cannot be resolved")
            resolved_dir = None
        if resolved_dir is not None and not resolved_dir.is_relative_to(repo_boundary):
            problems.append(
                "project roles directory '.harness/roles' resolves outside the project"
            )
            resolved_dir = None
        if resolved_dir is not None and resolved_dir.is_dir():
            for path in sorted(project_roles_root.glob("*.md")):
                if path.stem in ROLE_CONTRACT_STEMS:
                    problems.append(
                        f"project role manifest {path.name} uses reserved contract stem {path.stem!r}"
                    )
                    continue
                if not ROLE_NAME_PATTERN.fullmatch(path.stem):
                    problems.append(
                        f"project role manifest {path.name} has invalid role name {path.stem!r}"
                    )
                    continue
                if path.stem in roles:
                    problems.append(
                        f"project role manifest {path.name} collides with built-in role {path.stem!r}"
                    )
                    continue
                try:
                    resolved_file = path.resolve(strict=True)
                except (OSError, RuntimeError):
                    problems.append(
                        f"project role manifest {path.name} cannot be resolved"
                    )
                    continue
                if not resolved_file.is_relative_to(repo_boundary):
                    problems.append(
                        f"project role manifest {path.name} resolves outside the project"
                    )
                    continue
                try:
                    role = load_role_manifest(resolved_file)
                except ContractError as exc:
                    problems.append(
                        str(exc).replace("role manifest", "project role manifest")
                    )
                    continue
                role_problems = validate_role_manifest_data(
                    role, path.stem, path.name, source="project"
                )
                problems.extend(role_problems)
                if not role_problems and isinstance(role.get("name"), str):
                    roles[role["name"]] = role
                    project_role_names.add(role["name"])
    review = roles.get("code-review")
    if review is not None:
        if review.get("mode") != "read-only":
            problems.append("code-review role manifest must remain read-only")
        if "code-review" not in set(review.get("required_capabilities", [])):
            problems.append(
                "code-review role manifest must require the code-review capability"
            )
        missing_triggers = sorted(
            CODE_REVIEW_REQUIRED_RISK_TRIGGERS - set(review.get("risk_triggers", []))
        )
        if missing_triggers:
            problems.append(
                "code-review role manifest is missing required risk trigger(s): "
                + ", ".join(missing_triggers)
            )
    if "access_policy" in config:
        problems.extend(access_policy_problems(config["access_policy"], set(roles)))
    if "operations" in config:
        problems.extend(operations_problems(config["operations"]))
    selected_extensions = config.get("extensions")
    if (
        isinstance(selected_extensions, dict)
        and selected_extensions.get("runtime_access") == "docker"
        and not _docker_container_named(config.get("access_policy"))
    ):
        problems.append(DOCKER_CONTAINER_PROBLEM)
    profiles = config.get("provider_profiles")
    profile_capabilities: dict[str, set[str]] = {}
    profile_fallbacks: dict[str, list[str]] = {}
    if not isinstance(profiles, dict):
        problems.append("orchestration provider_profiles must be an object")
        profiles = {}
    for profile_id, profile in profiles.items():
        if not non_empty(profile_id):
            problems.append(
                "orchestration provider profile IDs must be non-empty strings"
            )
            continue
        if not isinstance(profile, dict):
            problems.append(f"provider profile {profile_id!r} must be an object")
            continue
        extra_profile = sorted(
            set(profile) - {"capabilities", "fallback", "known_limitations"}
        )
        if extra_profile:
            problems.append(
                f"provider profile {profile_id!r} has unknown field(s): {', '.join(extra_profile)}; "
                "credentials and role-policy overrides are not allowed"
            )
        for field in ("capabilities", "fallback", "known_limitations"):
            if field not in profile:
                problems.append(
                    f"provider profile {profile_id!r} missing required field: {field}"
                )
        capabilities = profile.get("capabilities")
        if not string_list(capabilities) or not capabilities:
            problems.append(
                f"provider profile {profile_id!r} capabilities must be a non-empty list"
            )
            capabilities = []
        profile_capabilities[profile_id] = set(capabilities)
        if not string_list(profile.get("fallback")):
            problems.append(
                f"provider profile {profile_id!r} fallback must be a list of profile IDs"
            )
            profile_fallbacks[profile_id] = []
        else:
            profile_fallbacks[profile_id] = profile["fallback"]
        if not string_list(profile.get("known_limitations")):
            problems.append(
                f"provider profile {profile_id!r} known_limitations must be a list of strings"
            )
    for profile_id, fallbacks in profile_fallbacks.items():
        for fallback_id in fallbacks:
            if fallback_id not in profiles:
                problems.append(
                    f"provider profile {profile_id!r} references unknown fallback profile {fallback_id!r}"
                )
    for profile_id in fallback_cycles(profile_fallbacks):
        problems.append(
            f"provider profile {profile_id!r} fallback chain contains a cycle"
        )
    # backend_zones is a legacy declaration: optional, validated only when a project still states it.
    zones = config.get("backend_zones", {})
    if not isinstance(zones, dict):
        problems.append("orchestration backend_zones must be an object")
        zones = {}
    for zone_id, zone in zones.items():
        if not non_empty(zone_id):
            problems.append("orchestration backend zone IDs must be non-empty strings")
            continue
        if not isinstance(zone, dict):
            problems.append(f"backend zone {zone_id!r} must be an object")
            continue
        extra_zone = sorted(set(zone) - {"paths"})
        if extra_zone:
            problems.append(
                f"backend zone {zone_id!r} has unknown field(s): {', '.join(extra_zone)}"
            )
        if not string_list(zone.get("paths")) or not zone["paths"]:
            problems.append(f"backend zone {zone_id!r} paths must be a non-empty list")
    assignments = config.get("assignment_plans")
    if isinstance(assignments, dict):
        if assignments and "code-review" not in assignments:
            problems.append(
                "orchestration assignment_plans must include code-review for the mandatory high-risk role gate"
            )
        for role_name, plan in assignments.items():
            if role_name not in roles:
                problems.append(
                    f"unknown role in orchestration assignment_plans: {role_name}"
                )
                continue
            if not isinstance(plan, dict):
                problems.append(
                    f"assignment plan for role {role_name!r} must be an object"
                )
                continue
            extra_plan = sorted(
                set(plan)
                - {"zone", "write_paths", "runtimes", "transport", "default_runtime"}
            )
            if extra_plan:
                problems.append(
                    f"assignment plan for role {role_name!r} cannot override role manifest fields: {', '.join(extra_plan)}"
                )
            if "transport" in plan and (
                problem := enum_problem(
                    f"assignment plan for role {role_name!r} transport",
                    plan["transport"],
                    ROLE_TRANSPORTS,
                )
            ):
                problems.append(problem)
            zone_id = plan.get("zone")
            if "zone" in plan and not non_empty(zone_id):
                problems.append(
                    f"assignment plan for role {role_name!r} zone must be a non-empty string"
                )
            elif "zone" in plan and zone_id not in zones:
                problems.append(
                    f"unknown backend zone {zone_id!r} for role {role_name!r}"
                )
            write_paths = plan.get("write_paths")
            if write_paths is not None and (
                not string_list(write_paths) or not write_paths
            ):
                problems.append(
                    f"assignment plan for role {role_name!r} write_paths must be a non-empty list when provided"
                )
            elif (
                write_paths is not None
                and isinstance(zone_id, str)
                and isinstance(zones.get(zone_id), dict)
            ):
                boundaries = zones[zone_id].get("paths")
                if string_list(boundaries) and any(
                    not any(_inside(path, boundary) for boundary in boundaries)
                    for path in write_paths
                ):
                    problems.append(
                        f"assignment plan for role {role_name!r} write_paths must remain inside zone {zone_id!r}"
                    )
            runtimes = plan.get("runtimes")
            if not isinstance(runtimes, dict) or not runtimes:
                problems.append(
                    f"assignment plan for role {role_name!r} runtimes must be a non-empty object"
                )
                continue
            default_runtime = plan.get("default_runtime")
            if default_runtime is not None and (
                not non_empty(default_runtime)
                or default_runtime.strip() not in runtimes
            ):
                problems.append(
                    f"assignment plan for role {role_name!r} default_runtime must name one configured runtime"
                )
            for runtime_name in runtimes:
                runtime = runtimes[runtime_name]
                if not non_empty(runtime_name) or not isinstance(runtime, dict):
                    problems.append(
                        f"assignment runtime for role {role_name!r} must be a named object"
                    )
                    continue
                extra_runtime = sorted(set(runtime) - {"profiles", "model", "effort"})
                if extra_runtime:
                    problems.append(
                        f"assignment runtime {runtime_name!r} for role {role_name!r} has unknown field(s): {', '.join(extra_runtime)}"
                    )
                profile_ids = runtime.get("profiles")
                if not string_list(profile_ids) or not profile_ids:
                    problems.append(
                        f"assignment runtime {runtime_name!r} for role {role_name!r} profiles must be a non-empty list"
                    )
                    profile_ids = []
                if not non_empty(runtime.get("model")):
                    problems.append(
                        f"assignment runtime {runtime_name!r} for role {role_name!r} model must be a non-empty string"
                    )
                model = runtime.get("model")
                if non_empty(model) and MODEL_ID.fullmatch(model.strip()) is None:
                    problems.append(
                        f"assignment runtime {runtime_name!r} for role {role_name!r} model must be a CLI model ID or alias without spaces"
                    )
                # A present effort gets exactly one problem: the exact-value refusal.
                if "effort" not in runtime:
                    problems.append(
                        f"assignment runtime {runtime_name!r} for role {role_name!r} effort must be a non-empty string"
                    )
                elif problem := enum_problem(
                    f"assignment runtime {runtime_name!r} for role {role_name!r} effort",
                    runtime["effort"],
                    EFFORT_LEVELS,
                ):
                    problems.append(problem)
                for profile_id in profile_ids:
                    required_caps = roles[role_name].get("required_capabilities")
                    if profile_id not in profiles:
                        problems.append(
                            f"unknown provider profile {profile_id!r} for role {role_name!r}"
                        )
                    elif (
                        required_caps is not None or role_name not in project_role_names
                    ) and not set(required_caps or []).intersection(
                        profile_capabilities.get(profile_id, set())
                    ):
                        problems.append(
                            f"provider profile {profile_id!r} has incompatible capability for role {role_name!r}; requires one of {', '.join(sorted(required_caps or []))}"
                        )
                try:
                    resolve_assignment(
                        config,
                        roles[role_name],
                        role_name,
                        runtime_name,
                    )
                except ContractError as exc:
                    problems.append(str(exc))
    elif assignments is not None:
        problems.append("orchestration assignment_plans must be an object")
    budget = config.get("concurrency_budget")
    if isinstance(budget, bool) or not isinstance(budget, int) or budget < 1:
        problems.append("orchestration concurrency_budget must be a positive integer")
    if not string_list(config.get("verification_commands")):
        problems.append("orchestration verification_commands must be a list of strings")
    developer_commands = config.get("developer_verification_commands")
    if developer_commands is not None and not string_list(developer_commands):
        problems.append(
            "orchestration developer_verification_commands must be a list of strings when provided"
        )
    review_commands = config.get("review_verification_commands")
    if review_commands is not None and not string_list(review_commands):
        problems.append(
            "orchestration review_verification_commands must be a list of strings when provided"
        )
    problems.extend(verification_profile_problems(config.get("verification_profiles")))
    problems.extend(retry_verification_problems(config.get("retry_verification")))
    problems.extend(
        verification_plan_policy_problems(config.get("verification_plan_policy"))
    )
    from harness.orchestration.workflow_overlays import resolve_slots

    try:
        resolve_slots(config.get("workflow_overlays", []))
    except ValueError as exc:
        problems.append(str(exc))
    for qa_key in (
        "pre_qa_commands",
        "qa_preparation",
        "qa_environment_probes",
        "qa_project_file_checks",
    ):
        qa_commands = config.get(qa_key)
        if qa_commands is not None and not string_list(qa_commands):
            problems.append(
                f"orchestration {qa_key} must be a list of strings when provided"
            )
    approval_policy = config.get("approval_policy", "manual_all")
    if problem := enum_problem(
        "orchestration approval_policy", approval_policy, APPROVAL_POLICIES
    ):
        problems.append(problem)
    human_gate = config.get("human_approval_gate", "trusted")
    if problem := enum_problem(
        "orchestration human_approval_gate", human_gate, HUMAN_APPROVAL_GATES
    ):
        problems.append(problem)
    if approval_policy == "auto":
        if human_gate == "tty":
            problems.append(AUTO_TTY_PROBLEM)
        if config.get("worker_attestation_required", False) is not True:
            problems.append(AUTO_ATTESTATION_PROBLEM)
    elif approval_policy == "auto_pilot":
        if human_gate == "tty":
            problems.append(AUTO_PILOT_TTY_PROBLEM)
        if config.get("worker_attestation_required", False) is not True:
            problems.append(AUTO_PILOT_ATTESTATION_PROBLEM)
    low_risk_zones = config.get("low_risk_zones")
    if low_risk_zones is not None and (
        not string_list(low_risk_zones) or not set(low_risk_zones).issubset(zones)
    ):
        problems.append(
            "orchestration low_risk_zones must name configured backend zones"
        )
    low_risk_paths = config.get("low_risk_paths")
    if low_risk_paths is not None and (
        not string_list(low_risk_paths) or not low_risk_paths
    ):
        problems.append(
            "orchestration low_risk_paths must be a non-empty list of path patterns when provided"
        )
    elif string_list(low_risk_paths) and not all(
        is_clean_path_pattern(pattern) for pattern in low_risk_paths
    ):
        problems.append(
            "orchestration low_risk_paths entries must be repo-relative patterns such as 'src/**' without './', '//' or '..' segments"
        )
    attestation_required = config.get("worker_attestation_required")
    if attestation_required is not None and not isinstance(attestation_required, bool):
        problems.append(
            "orchestration worker_attestation_required must be a boolean when provided"
        )
    communication_policy = config.get("communication_policy")
    if communication_policy is not None:
        if (
            not isinstance(communication_policy, dict)
            or set(communication_policy) != COMMUNICATION_POLICY_FIELDS
        ):
            problems.append(
                "orchestration communication_policy must contain exactly agent_to_agent_language and coordinator_report_language"
            )
        elif languages := [
            problem
            for field in sorted(COMMUNICATION_POLICY_FIELDS)
            if (
                problem := enum_problem(
                    f"orchestration communication_policy.{field}",
                    communication_policy[field],
                    COMMUNICATION_LANGUAGES,
                )
            )
        ]:
            problems.extend(languages)
        elif communication_policy["agent_to_agent_language"] != "en":
            problems.append(
                "orchestration communication_policy agent_to_agent_language must be en"
            )
        elif communication_policy["coordinator_report_language"] != "ru":
            problems.append(
                "orchestration communication_policy coordinator_report_language must be ru"
            )
    problems.extend(_tool_policy_problems(config, set(roles), roles))
    problems.extend(_operational_policy_problems(config))
    problems.extend(
        _policy_problem(
            config, "context_package_policy", set(DEFAULT_CONTEXT_PACKAGE_POLICY)
        )
    )
    problems.extend(_repo_map_policy_problems(config))
    context_policy = config.get("context_package_policy")
    if isinstance(context_policy, dict):
        minimum_files = context_policy.get("min_starting_files")
        maximum_files = context_policy.get("max_starting_files")
        if (
            _is_int(minimum_files)
            and _is_int(maximum_files)
            and minimum_files > maximum_files
        ):
            problems.append(
                "orchestration context_package_policy.min_starting_files must not exceed max_starting_files"
            )
        maximum = (
            DEFAULT_CONTEXT_PACKAGE_POLICY["max_tokens"]
            if "max_tokens" not in context_policy
            else context_policy.get("max_tokens")
        )
        window = (
            DEFAULT_CONTEXT_PACKAGE_POLICY["context_window_tokens"]
            if "context_window_tokens" not in context_policy
            else context_policy.get("context_window_tokens")
        )
        reserve = (
            DEFAULT_CONTEXT_PACKAGE_POLICY["reserved_prompt_tokens"]
            if "reserved_prompt_tokens" not in context_policy
            else context_policy.get("reserved_prompt_tokens")
        )
        if _is_int(maximum) and _is_int(window) and _is_int(reserve):
            if reserve >= window:
                problems.append(
                    "orchestration context_package_policy.reserved_prompt_tokens must be below context_window_tokens"
                )
            elif maximum > window - reserve:
                problems.append(
                    "orchestration context_package_policy.max_tokens must fit inside context_window_tokens minus reserved_prompt_tokens"
                )
    problems.extend(
        _policy_problem(config, "continuation_policy", set(DEFAULT_CONTINUATION_POLICY))
    )
    problems.extend(
        _policy_problem(config, "execution_policy", set(DEFAULT_EXECUTION_POLICY))
    )
    problems.extend(
        _policy_problem(config, "retry_policy", set(DEFAULT_RETRY_POLICY), minimum=0)
    )
    problems.extend(
        _policy_problem(
            config,
            "preflight_policy",
            set(DEFAULT_PREFLIGHT_POLICY) - {"require_estimates"},
            booleans={"require_estimates"},
        )
    )
    if "auto_retry_min_severity" in config and (
        problem := enum_problem(
            "orchestration auto_retry_min_severity",
            config["auto_retry_min_severity"],
            AUTO_RETRY_SEVERITIES,
        )
    ):
        problems.append(problem)
    if "autopilot_policy" in config:
        problems.extend(autopilot_policy_problems(config["autopilot_policy"]))
    if "logging" in config:
        problems.extend(logging_problems(config["logging"]))
    return problems
