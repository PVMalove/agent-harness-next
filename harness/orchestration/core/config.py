"""Project configuration and policy of the orchestration coordinator.

Reads `.harness/project.json`, `.harness/orchestration.json` and the role manifests, and resolves
every policy a batch or dispatch runs under.  Resolution is deliberately tolerant field by field: a
project that authored no orchestration config still gets a working setup and the documented
defaults, and a partially specified policy keeps the defaults for the fields it omits.

The module reads configuration only — it never opens the ledger and never advances state.
"""

from __future__ import annotations

import json
import logging
from fnmatch import fnmatchcase
from pathlib import Path
from typing import cast

from harness.configuration import (
    parse_config_json,
    read_config_bundle,
    read_config_file,
)

from harness.orchestration import extensions
from harness.orchestration.config_boundary import inspect_configuration
from harness.orchestration.contract import (
    APPROVAL_POLICIES,
    AUTO_PILOT_TTY_PROBLEM,
    AUTO_TTY_PROBLEM,
    COMMUNICATION_POLICY_FIELDS,
    DEFAULT_AUTOPILOT_BUDGET_CEILING,
    DEFAULT_AUTOPILOT_PLATFORM_BREAKER,
    DEFAULT_AUTOPILOT_POLICY,
    DEFAULT_LOGGING_FILE_SINK,
    DEFAULT_LOGGING_OVERRIDES,
    DEFAULT_LOGGING_SQLITE_SINK,
    EFFORT_LEVELS,
    HUMAN_APPROVAL_GATES,
    LOGGING_ENRICH_FIELDS,
    ROLE_CONTRACT_STEMS,
    ROLE_NAME_PATTERN,
    ContractError,
    autopilot_policy_problems,
    load_role_manifest,
    logging_problems,
    qa_gate_commands,
    reject_sensitive,
    resolve_assignment,
    resolve_runtime_name,
    validate_role_manifest_data,
    verification_profile_for,
)
from harness.orchestration.core.project_config import (
    _configuration_data as _configuration_data,
    _configuration_object as _configuration_object,
    _project as _project,
)
from harness.orchestration.core.constants import (
    SPECIALIST_WRITER_ROLES,
    AUTO_RETRY_SEVERITIES,
    DEFAULT_ADAPTIVE_CONTINUATION_POLICY,
    DEFAULT_ATTENTION_POLICY,
    DEFAULT_COMMUNICATION_POLICY,
    DEFAULT_CONTEXT_PACKAGE_POLICY,
    DEFAULT_CONTINUATION_POLICY,
    DEFAULT_EXECUTION_POLICY,
    DEFAULT_LEASE_TTL_SECONDS,
    DEFAULT_PREFLIGHT_POLICY,
    DEFAULT_PROFILE,
    DEFAULT_RETRY_POLICY,
    DEFAULT_TEST_PATH_PATTERNS,
    MAX_LEASE_TTL_SECONDS,
    ZERO_ALLOWED_POLICY_FIELDS,
)
from harness.orchestration.core.logging_context import log_guard_event
from harness.orchestration.core.system_fields import enum_problem, enum_remedy
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _non_empty,
    _strings,
)


_logger = logging.getLogger(__name__)
_SOURCE_CONTEXT = "harness.orchestration.core.config"


def _reject_sensitive(value: object, location: str) -> None:
    try:
        reject_sensitive(value, location)
    except ContractError as exc:
        # Log only the location, never the rejected secret value.
        log_guard_event(
            _logger,
            "config.sensitive_value_rejected",
            "sensitive value rejected in %s",
            location,
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            location=location,
        )
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc


def _configured(repo: Path) -> bool:
    """Whether the project actually states an orchestration configuration.

    `harness init` seeds an intentionally empty template. A present-but-empty file states nothing,
    yet taking the configured path on it leaves every role unassigned — a
    freshly initialised project would be unable to start a batch at all, while deleting the file
    would fix it. An empty template therefore means the same as no file: use the documented defaults.
    """
    path = repo / ".harness/orchestration.json"
    try:
        raw = read_config_file(path)
        if raw is None:
            return False
        value = parse_config_json(raw)
    except (OSError, ValueError):
        return True  # let the real loader report the parse failure
    if not isinstance(value, dict):
        return True
    return _configured_value(value)


def _configured_value(value: JsonObject) -> bool:
    authored = {key: item for key, item in value.items() if key != "$schema"}
    seed = {
        "provider_profiles": {},
        "assignment_plans": {},
        "concurrency_budget": 1,
        "verification_commands": [],
    }
    return bool(authored) and authored != seed


def _default_config(repo: Path, *, project: JsonObject | None = None) -> JsonObject:
    """Zero-configuration fallback.  A project that has not authored an orchestration config takes
    the role runtime from the invoking session and every batch states its own scope, so the gated
    pipeline is available before any assignment plan exists."""
    commands = (_project(repo) if project is None else project).get("qa_gate_commands")
    if not isinstance(commands, list) or not all(_non_empty(item) for item in commands):
        commands = []
    return {
        "provider_profiles": {},
        "assignment_plans": {},
        "concurrency_budget": 1,
        "developer_verification_commands": list(commands),
        "verification_commands": list(commands),
    }


def _config(repo: Path) -> JsonObject:
    try:
        bundle = read_config_bundle(repo)
    except (OSError, ValueError):
        log_guard_event(
            _logger,
            "config.read_failed",
            "cannot read project configuration",
            level=logging.ERROR,
            source_context=_SOURCE_CONTEXT,
        )
        raise CoordinatorError(
            "cannot read project configuration",
            remedy="repair the configuration or recover its transaction",
        ) from None
    result = inspect_configuration(
        repo, bundle["orchestration.json"], roles_root=_roles_dir(repo)
    )
    if not result.valid:
        error_count = sum(1 for item in result.diagnostics if item.severity == "error")
        log_guard_event(
            _logger,
            "config.invalid",
            "invalid project orchestration config (%s error(s))",
            error_count,
            level=logging.ERROR,
            source_context=_SOURCE_CONTEXT,
            error_count=error_count,
        )
        raise CoordinatorError(
            "invalid project orchestration config: "
            + "; ".join(
                item.message
                for item in result.diagnostics[:200]
                if item.severity == "error"
            ),
            remedy=f"fix the {len(result.diagnostics)} diagnosed problem(s) before retrying; "
            "use config validate --json for structured diagnostics",
        )
    for item in result.diagnostics:
        log_guard_event(
            _logger,
            "config.diagnostic",
            "WARN: %s",
            json.dumps(item.to_dict(), ensure_ascii=False),
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
        )
    value = result.document
    project = _configuration_data(bundle["project.json"], "project config")
    _reject_sensitive(project, "project config")
    defaults = _default_config(repo, project=project)
    if not value.get("assignment_plans"):
        # Policy-only configuration and QA defaults must belong to the same generation.
        if "developer_verification_commands" not in value:
            del defaults["developer_verification_commands"]
        value = {**defaults, **value}
    from harness.orchestration.workflow_overlays import CONFIG_KEYS, resolve_config

    slots = resolve_config(value)
    if extra := slots["post-developer"]:
        value["developer_verification_commands"] = (
            _developer_verification_commands(value) + extra
        )
    if extra := slots["pre-review"]:
        value["review_verification_commands"] = extra + _review_verification_commands(
            value
        )
    if slots["post-developer"] or slots["pre-review"]:
        value["verification_profiles"] = [
            {
                **profile,
                "developer": profile["developer"] + slots["post-developer"],
                "review": slots["pre-review"] + profile["review"],
            }
            for profile in cast(
                list[JsonObject], value.get("verification_profiles", [])
            )
        ]
    for slot, key in CONFIG_KEYS.items():
        if slots[slot] or key in value:
            value[key] = slots[slot]
    return LoadedConfiguration(value, result.source_sha256, project)


class LoadedConfiguration(dict[str, object]):
    """Canonical config with source identity, without inserting machine metadata as policy."""

    def __init__(
        self, document: JsonObject, source_sha256: str, project: JsonObject
    ) -> None:
        super().__init__(document)
        self.source_sha256 = source_sha256
        self.project_snapshot = project


def _adaptive_continuation_policy(config: JsonObject) -> JsonObject:
    """Adaptive-policy thresholds for a planned-trigger continuation. Project-configurable per
    AC5; an absent or partially-specified `adaptive_continuation_policy` falls back to the
    documented defaults field by field, the same tolerance `_default_config` gives every other
    zero-configuration project.

    When `context_package_policy.max_tokens` is explicitly configured above `context_limit`
    (bounded by `context_window_tokens - reserved_prompt_tokens`), the effective `context_limit`
    follows `max_tokens` so dispatch admission, brief budget, `context_warn_ratio`, and context
    pressure warnings stay aligned with the built Context Package (#1486)."""
    policy = config.get("adaptive_continuation_policy")
    resolved = dict(DEFAULT_ADAPTIVE_CONTINUATION_POLICY)
    if isinstance(policy, dict):
        for key in resolved:
            if key == "context_warn_ratio":
                continue
            value = policy.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
                resolved[key] = value
        ratio = policy.get("context_warn_ratio")
        if (
            isinstance(ratio, (int, float))
            and not isinstance(ratio, bool)
            and 0 < ratio <= 1
        ):
            resolved["context_warn_ratio"] = ratio
    package_cfg = config.get("context_package_policy")
    if isinstance(package_cfg, dict):
        explicit_max = package_cfg.get("max_tokens")
        if (
            isinstance(explicit_max, int)
            and not isinstance(explicit_max, bool)
            and explicit_max >= 1
        ):
            window = package_cfg.get(
                "context_window_tokens",
                DEFAULT_CONTEXT_PACKAGE_POLICY["context_window_tokens"],
            )
            reserve = package_cfg.get(
                "reserved_prompt_tokens",
                DEFAULT_CONTEXT_PACKAGE_POLICY["reserved_prompt_tokens"],
            )
            available = (
                window - reserve
                if isinstance(window, int)
                and not isinstance(window, bool)
                and isinstance(reserve, int)
                and not isinstance(reserve, bool)
                and window > reserve
                else None
            )
            ceiling = (
                min(explicit_max, available) if available is not None else explicit_max
            )
            if ceiling > resolved["context_limit"]:
                resolved["context_limit"] = ceiling
    return resolved


def _context_advisory(config: JsonObject, observed: int | None) -> JsonObject:
    """Advisory-only read of an observed token count against `context_warn_ratio` of
    `context_limit`. Never authorizes a checkpoint or changes state — a coordinator decision does."""
    policy = _adaptive_continuation_policy(config)
    limit = policy["context_limit"]
    warn_at = round(limit * policy["context_warn_ratio"])
    if observed is None or observed < warn_at:
        level = "ok"
    elif observed < limit:
        level = "warn"
    else:
        level = "over"
    return {"level": level, "limit": limit, "warn_at": warn_at, "observed": observed}


def _numeric_policy(
    config: JsonObject, key: str, defaults: dict[str, int]
) -> dict[str, int]:
    """Resolve a small project policy after config validation, retaining safe defaults.

    This second guard makes direct coordinator use safe even if a caller bypasses ``harness
    health``. Fields listed in ``ZERO_ALLOWED_POLICY_FIELDS`` permit zero to explicitly disable
    the feature or retries; all other policy values are positive.
    """
    resolved = dict(defaults)
    configured = config.get(key)
    if not isinstance(configured, dict):
        return resolved
    for name in defaults:
        value = configured.get(name)
        minimum = 0 if (key, name) in ZERO_ALLOWED_POLICY_FIELDS else 1
        if isinstance(value, int) and not isinstance(value, bool) and value >= minimum:
            resolved[name] = value
    return resolved


def _context_package_policy(config: JsonObject) -> dict[str, int]:
    policy = _numeric_policy(
        config, "context_package_policy", DEFAULT_CONTEXT_PACKAGE_POLICY
    )
    if policy["min_starting_files"] > policy["max_starting_files"]:
        raise CoordinatorError(
            "context_package_policy min_starting_files exceeds max_starting_files",
            remedy="set min_starting_files no higher than max_starting_files",
        )
    if policy["reserved_prompt_tokens"] >= policy["context_window_tokens"]:
        raise CoordinatorError(
            "context_package_policy reserved_prompt_tokens must be below context_window_tokens",
            remedy="lower context_package_policy.reserved_prompt_tokens below context_window_tokens",
        )
    available = policy["context_window_tokens"] - policy["reserved_prompt_tokens"]
    if policy["max_tokens"] > available:
        raise CoordinatorError(
            "context_package_policy max_tokens exceeds available context after prompt headroom",
            remedy="lower context_package_policy.max_tokens so it fits inside context_window_tokens minus reserved_prompt_tokens",
        )
    return policy


def _continuation_policy(config: JsonObject) -> dict[str, int]:
    return _numeric_policy(config, "continuation_policy", DEFAULT_CONTINUATION_POLICY)


def _execution_policy(config: JsonObject) -> dict[str, int]:
    return _numeric_policy(config, "execution_policy", DEFAULT_EXECUTION_POLICY)


def _retry_policy(config: JsonObject) -> dict[str, int]:
    return _numeric_policy(config, "retry_policy", DEFAULT_RETRY_POLICY)


def _auto_retry_min_severity(
    config: JsonObject, batch: JsonObject | None = None, override: str | None = None
) -> str:
    """Resolve the review finding threshold: override, then the batch pin, project, defaults."""
    value = override or (batch or {}).get(
        "auto_retry_min_severity", config.get("auto_retry_min_severity", "info")
    )
    if value not in AUTO_RETRY_SEVERITIES:
        raise CoordinatorError(
            f"auto_retry_min_severity must be one of {', '.join(AUTO_RETRY_SEVERITIES)}",
            remedy="set auto_retry_min_severity to info, warning, error or blocker in the project config or batch plan",
        )
    return cast(str, value)


def _attention_policy(config: JsonObject) -> dict[str, int]:
    return _numeric_policy(config, "attention_policy", DEFAULT_ATTENTION_POLICY)


def _approval_ttl(config: JsonObject) -> int | None:
    """Seconds an explicit approval stays valid; ``None`` (the default) means it does not expire."""
    value = config.get("approval_ttl_seconds")
    return (
        value
        if isinstance(value, int) and not isinstance(value, bool) and value >= 1
        else None
    )


def _lease_ttl(config: JsonObject) -> int:
    """Seconds a QA lease of the runtime store lives without a heartbeat (``lease_ttl_seconds``)."""
    value = config.get("lease_ttl_seconds")
    return (
        value
        if isinstance(value, int)
        and not isinstance(value, bool)
        and 1 <= value <= MAX_LEASE_TTL_SECONDS
        else DEFAULT_LEASE_TTL_SECONDS
    )


def _extension_names(config: JsonObject) -> dict[str, str]:
    try:
        return extensions.selected(config)
    except extensions.ExtensionError as exc:
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc


def _orchestration_policy(config: JsonObject) -> JsonObject:
    """The operational policy this brief runs under. Recorded in the immutable brief so a later edit
    to `.harness/orchestration.json` never changes what an in-flight dispatch was approved under."""
    from harness.orchestration.infrastructure_retry import snapshot

    adaptive = _adaptive_continuation_policy(config)
    return {
        "infrastructure_retry": snapshot(config),
        "approval_ttl_seconds": _approval_ttl(config),
        "attention": dict(_attention_policy(config)),
        "context_pressure": {
            "context_limit": adaptive["context_limit"],
            "warning_ratio": adaptive["context_warn_ratio"],
        },
        "extensions": _extension_names(config),
    }


def _preflight_policy(config: JsonObject) -> JsonObject:
    policy: JsonObject = dict(DEFAULT_PREFLIGHT_POLICY)
    configured = config.get("preflight_policy")
    if not isinstance(configured, dict):
        return policy
    for name in DEFAULT_PREFLIGHT_POLICY:
        value = configured.get(name)
        if name == "require_estimates":
            if isinstance(value, bool):
                policy[name] = value
        elif isinstance(value, int) and not isinstance(value, bool) and value >= 1:
            policy[name] = value
    return policy


def _test_path_patterns(config: JsonObject) -> list[str]:
    patterns = config.get("test_path_patterns")
    if (
        isinstance(patterns, list)
        and patterns
        and all(_non_empty(item) for item in patterns)
    ):
        return list(patterns)
    return list(DEFAULT_TEST_PATH_PATTERNS)


def _is_test_path(path: str, patterns: list[str]) -> bool:
    return any(fnmatchcase(path, pattern) for pattern in patterns)


def _roles_dir(repo: Path) -> Path:
    """The role manifests of the runtime actually running -- a batch's pinned snapshot reads its
    own, not the ones a later reinstall left in the checkout."""
    from harness.orchestration.core import workspace  # workspace imports this module

    return workspace._runtime_snapshot_root(repo) / "roles"


def _project_roles_dir(repo: Path) -> Path:
    """Project-owned role manifests directory (outside the hashed runtime package)."""
    return repo.resolve() / ".harness/roles"


def _role_location(repo: Path, name: str) -> tuple[str, Path]:
    """Return `("builtin" | "project", path)` for `name`, refusing collisions and path escapes."""
    builtin_dir = _roles_dir(repo)
    project_dir = _project_roles_dir(repo)
    is_valid_name = name not in ROLE_CONTRACT_STEMS and bool(
        ROLE_NAME_PATTERN.fullmatch(name)
    )
    if is_valid_name:
        builtin_path = builtin_dir / f"{name}.md"
        project_path = project_dir / f"{name}.md"
        has_builtin = builtin_path.is_file()
        has_project = project_path.exists() or project_path.is_symlink()
        if has_builtin and has_project:
            raise CoordinatorError(
                f"project role manifest '.harness/roles/{name}.md' collides with built-in role '{name}'",
                remedy="rename or remove the conflicting file in .harness/roles/",
            )
        if has_builtin:
            return "builtin", builtin_path
        if has_project:
            repo_resolved = repo.resolve()
            try:
                resolved_dir = project_dir.resolve(strict=True)
                resolved_file = project_path.resolve(strict=True)
            except (OSError, RuntimeError) as exc:
                raise CoordinatorError(
                    f"project role manifest '.harness/roles/{name}.md' cannot be resolved: {exc}",
                    remedy="keep the project role manifest inside .harness/roles/",
                ) from exc
            if not resolved_dir.is_relative_to(repo_resolved) or not resolved_file.is_relative_to(repo_resolved):
                raise CoordinatorError(
                    f"project role manifest '.harness/roles/{name}.md' resolves outside the project",
                    remedy="keep project role manifests and symlinks inside the repository",
                )
            if not resolved_file.is_file():
                raise CoordinatorError(
                    f"project role manifest '.harness/roles/{name}.md' is not a file",
                    remedy="replace it with a Markdown role manifest file",
                )
            return "project", resolved_file
    builtin_names = sorted(
        path.stem for path in builtin_dir.glob("*.md") if path.stem not in ROLE_CONTRACT_STEMS
    )
    project_names = (
        sorted(
            path.stem
            for path in project_dir.glob("*.md")
            if path.stem not in ROLE_CONTRACT_STEMS and ROLE_NAME_PATTERN.fullmatch(path.stem)
        )
        if project_dir.is_dir()
        else []
    )
    installed = sorted(set(builtin_names) | set(project_names))
    if installed and (problem := enum_problem("role", name, installed)):
        raise CoordinatorError(problem, remedy=enum_remedy("the role", installed))
    if not is_valid_name:
        raise CoordinatorError(
            f"invalid or reserved role name {name!r}",
            remedy="choose a role name matching ^[a-z0-9][a-z0-9_-]*$ other than common/_common",
        )
    return "builtin", builtin_dir / f"{name}.md"


def _role_with_source(repo: Path, name: str) -> tuple[JsonObject, str]:
    """Load and validate a built-in or project role manifest, returning `(manifest, source)`."""
    source, path = _role_location(repo, name)
    try:
        manifest = load_role_manifest(path)
    except ContractError as exc:
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
    if source == "project":
        problems = validate_role_manifest_data(manifest, name, path.name, source="project")
        if problems:
            raise CoordinatorError(
                "; ".join(problems),
                remedy=f"fix the project role manifest .harness/roles/{name}.md",
            )
    return manifest, source


def _role(repo: Path, name: str) -> JsonObject:
    """The installed manifest of exactly ``name`` (built-in or project-owned)."""
    manifest, _ = _role_with_source(repo, name)
    return manifest


def _verification_commands(config: JsonObject) -> list[str]:
    commands = config.get("verification_commands")
    return _strings(commands, "verification_commands", allow_empty=True)


def _qa_gate_commands(config: JsonObject) -> list[str]:
    """Candidate QA gate: the project's pre-QA checks run first, then the full verification list.

    Only the QA gate takes the pre-QA checks; developer and review fall back to the bare list.
    """
    source = {
        "pre_qa_commands": _qa_preparation_commands(config, "pre_qa_commands"),
        "verification_commands": _verification_commands(config),
    }
    # One function computes the gate here and in the brief check (contract.qa_gate_commands).
    return cast(list[str], qa_gate_commands(source))


def _developer_verification_commands(config: JsonObject) -> list[str]:
    """Focused developer proof, with the historical full-QA list as a safe fallback.

    Older project configs have one verification list.  Keeping that as the fallback preserves their
    existing approval contract, while a project can opt into a narrow developer loop without
    weakening the clean-room QA commands stored separately in ``verification_commands``.
    """
    commands = config.get("developer_verification_commands")
    if commands is None:
        return _verification_commands(config)
    return _strings(commands, "developer_verification_commands", allow_empty=True)


def _review_verification_commands(config: JsonObject) -> list[str]:
    """Focused review proof, with the historical full-QA list as a safe fallback."""
    commands = config.get("review_verification_commands")
    if commands is None:
        return _verification_commands(config)
    return _strings(commands, "review_verification_commands", allow_empty=True)


def _batch_verification_commands(
    config: JsonObject, allowed_paths: list[str]
) -> tuple[list[str], list[str]]:
    """Developer and review commands a new batch freezes.

    The first ``verification_profiles`` entry whose paths cover every allowed path wins; a batch
    that no profile covers whole keeps the general developer and review lists.
    """
    profile = verification_profile_for(config, allowed_paths)
    if profile is None:
        return _developer_verification_commands(config), _review_verification_commands(
            config
        )
    return (
        _strings(
            profile.get("developer"),
            "verification_profiles.developer",
            allow_empty=True,
        ),
        _strings(
            profile.get("review"), "verification_profiles.review", allow_empty=True
        ),
    )


def _qa_preparation_commands(
    config: JsonObject, key: str = "qa_preparation"
) -> list[str]:
    """Commands of a QA preparation key the clean-room QA runs; none when absent.

    ``qa_preparation`` is run before the gate. ``qa_environment_probes`` and
    ``qa_project_file_checks`` are run only after a preparation failure, as independent facts.
    """
    commands = config.get(key)
    if commands is None:
        return []
    return _strings(commands, key, allow_empty=True)


def _worker_attestation_required(config: JsonObject) -> bool:
    value = config.get("worker_attestation_required", False)
    if not isinstance(value, bool):
        raise CoordinatorError(
            "worker_attestation_required must be a boolean",
            remedy="set worker_attestation_required to true or false in the project orchestration config",
        )
    return value


def _communication_policy(config: JsonObject) -> dict[str, str]:
    value = config.get("communication_policy", DEFAULT_COMMUNICATION_POLICY)
    if not isinstance(value, dict) or set(value) != COMMUNICATION_POLICY_FIELDS:
        raise CoordinatorError(
            "communication_policy must contain agent_to_agent_language and coordinator_report_language",
            remedy="set communication_policy to an object with agent_to_agent_language and coordinator_report_language",
        )
    if value != DEFAULT_COMMUNICATION_POLICY:
        raise CoordinatorError(
            "communication_policy must use English for agent communication and Russian for coordinator reports",
            remedy="set communication_policy.agent_to_agent_language to 'en' and coordinator_report_language to 'ru'",
        )
    return dict(value)


def _human_approval_gate(config: JsonObject) -> str:
    gate = config.get("human_approval_gate", "trusted")
    if gate not in HUMAN_APPROVAL_GATES:
        raise CoordinatorError(
            "human_approval_gate must be trusted or tty",
            remedy="set human_approval_gate to 'trusted' or 'tty' in the project orchestration config",
        )
    return cast(str, gate)


def _approval_policy(config: JsonObject) -> str:
    policy = config.get("approval_policy", "manual_all")
    if policy not in APPROVAL_POLICIES:
        log_guard_event(
            _logger,
            "config.approval_policy_invalid",
            "invalid approval_policy: %r",
            policy,
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
        )
        raise CoordinatorError(
            "approval_policy must be manual_all, milestone, low_risk, auto or auto_pilot",
            remedy="set approval_policy to 'manual_all', 'milestone', 'low_risk', 'auto' or 'auto_pilot' in the project orchestration config",
        )
    if policy == "auto" and _human_approval_gate(config) == "tty":
        # `auto` approves by policy, `tty` demands a human on a terminal: no step could ever run.
        log_guard_event(
            _logger,
            "config.approval_policy_invalid",
            "approval_policy=auto incompatible with human_approval_gate=tty",
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            policy="auto",
        )
        raise CoordinatorError(
            AUTO_TTY_PROBLEM,
            remedy="set human_approval_gate to 'trusted', or choose an approval_policy other than 'auto'",
        )
    if policy == "auto_pilot" and _human_approval_gate(config) == "tty":
        log_guard_event(
            _logger,
            "config.approval_policy_invalid",
            "approval_policy=auto_pilot incompatible with human_approval_gate=tty",
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            policy="auto_pilot",
        )
        raise CoordinatorError(
            AUTO_PILOT_TTY_PROBLEM,
            remedy="set human_approval_gate to 'trusted', or choose an approval_policy other than 'auto_pilot'",
        )
    return cast(str, policy)


def _autopilot_policy(config: JsonObject) -> JsonObject:
    """Strictly validate ``autopilot_policy`` and fill omitted fields with documented defaults."""
    if "autopilot_policy" in config:
        problems = autopilot_policy_problems(config["autopilot_policy"])
        if problems:
            log_guard_event(
                _logger,
                "config.autopilot_policy_invalid",
                "invalid autopilot_policy (%s problem(s))",
                len(problems),
                level=logging.WARNING,
                source_context=_SOURCE_CONTEXT,
                problem_count=len(problems),
            )
            raise CoordinatorError(
                "; ".join(problems),
                remedy="fix autopilot_policy in .harness/orchestration.json",
            )
    raw = config.get("autopilot_policy")
    authored = cast(JsonObject, raw) if isinstance(raw, dict) else {}
    raw_breaker = authored.get("platform_breaker")
    breaker = {
        **DEFAULT_AUTOPILOT_PLATFORM_BREAKER,
        **(cast(JsonObject, raw_breaker) if isinstance(raw_breaker, dict) else {}),
    }
    raw_ceiling = authored.get("budget_ceiling")
    ceiling = {
        **DEFAULT_AUTOPILOT_BUDGET_CEILING,
        **(cast(JsonObject, raw_ceiling) if isinstance(raw_ceiling, dict) else {}),
    }
    triggers = authored.get("auto_accept_risk_triggers", [])
    return {
        "profile": authored.get("profile", DEFAULT_AUTOPILOT_POLICY["profile"]),
        "on_ticket_failure": authored.get(
            "on_ticket_failure", DEFAULT_AUTOPILOT_POLICY["on_ticket_failure"]
        ),
        "auto_accept_risk_triggers": list(cast(list[str], triggers)),
        "max_fix_chain_steps": authored.get(
            "max_fix_chain_steps", DEFAULT_AUTOPILOT_POLICY["max_fix_chain_steps"]
        ),
        "veto_breaker_threshold": authored.get(
            "veto_breaker_threshold", DEFAULT_AUTOPILOT_POLICY["veto_breaker_threshold"]
        ),
        "platform_breaker": breaker,
        "final_pr_mode": authored.get(
            "final_pr_mode", DEFAULT_AUTOPILOT_POLICY["final_pr_mode"]
        ),
        "budget_ceiling": ceiling,
    }


def _logging_config(config: JsonObject) -> JsonObject:
    """Strictly validate ``logging`` and fill omitted fields with Serilog-style defaults."""
    if "logging" in config:
        problems = logging_problems(config["logging"])
        if problems:
            log_guard_event(
                _logger,
                "config.logging_config_invalid",
                "invalid logging config (%s problem(s))",
                len(problems),
                level=logging.WARNING,
                source_context=_SOURCE_CONTEXT,
                problem_count=len(problems),
            )
            raise CoordinatorError(
                "; ".join(problems),
                remedy="fix logging in .harness/orchestration.json",
            )
    raw = config.get("logging")
    authored = cast(JsonObject, raw) if isinstance(raw, dict) else {}
    raw_min = authored.get("minimum_level")
    min_level = cast(JsonObject, raw_min) if isinstance(raw_min, dict) else {}
    raw_override = min_level.get("override")
    override = {
        **DEFAULT_LOGGING_OVERRIDES,
        **(cast(JsonObject, raw_override) if isinstance(raw_override, dict) else {}),
    }
    raw_write_to = authored.get("write_to")
    write_to = cast(JsonObject, raw_write_to) if isinstance(raw_write_to, dict) else {}
    raw_file = write_to.get("file")
    file_sink = {
        **DEFAULT_LOGGING_FILE_SINK,
        **(cast(JsonObject, raw_file) if isinstance(raw_file, dict) else {}),
    }
    raw_sqlite = write_to.get("sqlite")
    sqlite_sink = {
        **DEFAULT_LOGGING_SQLITE_SINK,
        **(cast(JsonObject, raw_sqlite) if isinstance(raw_sqlite, dict) else {}),
    }
    enrich = authored.get("enrich")
    return {
        "minimum_level": {
            "default": min_level.get("default", "Information"),
            "override": override,
        },
        "enrich": list(
            cast(list[str], enrich)
            if isinstance(enrich, list)
            else LOGGING_ENRICH_FIELDS
        ),
        "redact_secrets": authored.get("redact_secrets", True),
        "redirect_in_tui": authored.get("redirect_in_tui", True),
        "write_to": {
            "file": file_sink,
            "sqlite": sqlite_sink,
        },
    }


def resolve_log_level(config: JsonObject, source_context: str) -> str:
    """Resolve the effective Serilog log level for ``source_context`` by longest segment prefix."""
    logging_cfg = _logging_config(config)
    minimum = cast(JsonObject, logging_cfg["minimum_level"])
    overrides = cast(dict[str, str], minimum["override"])
    best_prefix: str | None = None
    for prefix in overrides:
        if source_context == prefix or source_context.startswith(prefix + "."):
            if best_prefix is None or len(prefix) > len(best_prefix):
                best_prefix = prefix
    if best_prefix is not None:
        return overrides[best_prefix]
    return cast(str, minimum["default"])


def _resolve_assignment(
    repo: Path,
    config: JsonObject,
    role_name: str,
    runtime_name: str,
    *,
    session_model: object = None,
    session_effort: object = None,
    replay: bool = False,
    role_manifest: JsonObject | None = None,
) -> tuple[JsonObject, list[str], str, str, str, str, str]:
    """Resolve a role's assignment; the second element is the role's write ceiling.

    ``replay`` re-derives the assignment a recorded brief was created with: its session effort is
    the recorded value, which is not re-validated against the current exact-value rule.
    """
    role = role_manifest if role_manifest is not None else _role(repo, role_name)
    if not config.get("assignment_plans"):
        if role_name in SPECIALIST_WRITER_ROLES:
            raise CoordinatorError(
                f"role {role_name!r} has no assignment plan",
                remedy=f"configure assignment_plans[{role_name!r}] in this project",
            )
        if not _non_empty(session_model) or not _non_empty(session_effort):
            raise CoordinatorError(
                "without .harness/orchestration.json the invoking session must supply --model and --effort",
                remedy="pass --model and --effort explicitly, or create .harness/orchestration.json with an assignment plan",
            )
        if not replay and (
            problem := enum_problem("--effort", session_effort, EFFORT_LEVELS)
        ):
            raise CoordinatorError(
                problem,
                remedy=enum_remedy("--effort", EFFORT_LEVELS)
                + "; report complete and an infrastructure retry reuse the previous brief's "
                "resolved_effort, so when that recorded value is not exact, create the next "
                "dispatch with dispatch create --effort and an exact value",
            )
        # No project-owned provider profile exists; the invoking session handles the role.
        return (
            role,
            ["**"],
            DEFAULT_PROFILE,
            session_model.strip(),
            session_effort.strip() if replay else session_effort,
            "in-process",
            runtime_name.strip() if _non_empty(runtime_name) else "session",
        )
    try:
        plan = config.get("assignment_plans", {}).get(role_name)
        resolved_runtime = (
            resolve_runtime_name(plan, runtime_name) if isinstance(plan, dict) else ""
        )
        assignment = resolve_assignment(config, role, role_name, resolved_runtime)
    except ContractError as exc:
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
    return (
        assignment["role"],
        assignment["write_ceiling"],
        assignment["profile_id"],
        assignment["model"],
        assignment["effort"],
        assignment["transport"],
        resolved_runtime,
    )
