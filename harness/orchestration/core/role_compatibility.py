"""Compatibility evaluator for `(role, profile, runtime)` and unenforced project-role restrictions.

Pure module with no I/O or ledger access. Models the actual enforcement properties verified in
`harness/adapters/{claude,codex,gemini,antigravity}_worker.py` and `skill_session.py`.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from harness.json_types import JsonObject
from harness.orchestration.contract import (
    ContractError,
    parse_resource_dependency,
    role_required_resources,
)
from harness.orchestration.core.constants import (
    BATCH_WRITER_ROLES,
    PR_PREPARATION_ROLE,
    REVIEW_AXIS_ROLES,
)

UNENFORCED_RESTRICTION_FIELDS = frozenset(
    {"code", "restriction", "runtime", "transport", "reason"}
)

STANDARD_CONTEXT_PACKAGE_ROLES = frozenset(
    {
        "architect",
        "diagnostician",
        *BATCH_WRITER_ROLES,
        "verification",
        "code-review",
        *REVIEW_AXIS_ROLES,
        PR_PREPARATION_ROLE,
    }
)


@dataclass(frozen=True)
class RuntimeCapabilities:
    """Verified enforcement and native discovery properties of one runtime/transport."""

    enforces_allowed_tools: bool
    enforces_tool_scope: bool
    enforces_read_only_fs: bool
    requires_shell_for_write_probe: bool
    shell_tools: frozenset[str]
    native_discovery: frozenset[str]
    known_tools: frozenset[str] | None = None


_CLAUDE_EXTERNAL = RuntimeCapabilities(
    enforces_allowed_tools=True,
    enforces_tool_scope=True,
    enforces_read_only_fs=False,
    requires_shell_for_write_probe=True,
    shell_tools=frozenset({"Bash"}),
    native_discovery=frozenset({"skill", "rule", "agent"}),
    known_tools=None,
)

_CODEX_EXTERNAL = RuntimeCapabilities(
    enforces_allowed_tools=False,
    enforces_tool_scope=False,
    enforces_read_only_fs=True,
    requires_shell_for_write_probe=False,
    shell_tools=frozenset(),
    native_discovery=frozenset({"skill"}),
    known_tools=None,
)

_GEMINI_EXTERNAL = RuntimeCapabilities(
    enforces_allowed_tools=True,
    enforces_tool_scope=False,
    enforces_read_only_fs=False,
    requires_shell_for_write_probe=True,
    shell_tools=frozenset({"Bash", "run_shell_command"}),
    native_discovery=frozenset({"skill"}),
    known_tools=frozenset(
        {
            "Read",
            "Grep",
            "Glob",
            "Bash",
            "Edit",
            "MultiEdit",
            "Write",
            "NotebookEdit",
            "read_file",
            "list_directory",
            "grep_search",
            "search_file_content",
            "glob",
            "run_shell_command",
            "replace",
            "write_file",
            "web_fetch",
            "google_web_search",
            "save_memory",
            "activate_skill",
        }
    ),
)

_ANTIGRAVITY_EXTERNAL = RuntimeCapabilities(
    enforces_allowed_tools=True,
    enforces_tool_scope=False,
    enforces_read_only_fs=False,
    requires_shell_for_write_probe=True,
    shell_tools=frozenset({"Bash", "run_command"}),
    native_discovery=frozenset({"skill"}),
    known_tools=frozenset(
        {
            "Read",
            "Grep",
            "Glob",
            "Bash",
            "Edit",
            "MultiEdit",
            "Write",
            "NotebookEdit",
            "read_file",
            "list_dir",
            "grep_search",
            "find_by_name",
            "run_command",
            "edit_file",
            "write_file",
            "search_web",
        }
    ),
)

_IN_PROCESS = RuntimeCapabilities(
    enforces_allowed_tools=False,
    enforces_tool_scope=False,
    enforces_read_only_fs=False,
    requires_shell_for_write_probe=False,
    shell_tools=frozenset(),
    native_discovery=frozenset({"skill", "rule", "agent"}),
    known_tools=None,
)

EXTERNAL_CAPABILITIES: dict[str, RuntimeCapabilities] = {
    "claude": _CLAUDE_EXTERNAL,
    "codex": _CODEX_EXTERNAL,
    "gemini": _GEMINI_EXTERNAL,
    "antigravity": _ANTIGRAVITY_EXTERNAL,
}


@dataclass(frozen=True)
class CompatibilityResult:
    """Hard launch errors and deterministic unenforced-restriction warnings."""

    hard_errors: tuple[str, ...]
    unenforced_restrictions: tuple[JsonObject, ...]


def capabilities_for(runtime: str, transport: str) -> RuntimeCapabilities:
    """Return adapter capability model for `(runtime, transport)`."""
    if transport == "in-process" or runtime == "session":
        return _IN_PROCESS
    return EXTERNAL_CAPABILITIES.get(runtime, _IN_PROCESS)


def uses_context_package(role_name: str, *, role_source: str | None = None) -> bool:
    """Return True when a role receives the automatic shared Context Package."""
    return role_name in STANDARD_CONTEXT_PACKAGE_ROLES or role_source == "project"


def restriction_digest(items: Sequence[Mapping[str, object]]) -> str:
    """Canonical SHA-256 of an `unenforced_restrictions` list."""
    canonical = json.dumps(
        [dict(item) for item in items],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_unenforced_restrictions(value: object) -> list[str]:
    """Validate persisted `unenforced_restrictions` list shape."""
    if not isinstance(value, list):
        return ["dispatch unenforced_restrictions must be a list"]
    problems: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict) or set(item) != UNENFORCED_RESTRICTION_FIELDS:
            problems.append(
                f"dispatch unenforced_restrictions[{index}] must have keys "
                + ", ".join(sorted(UNENFORCED_RESTRICTION_FIELDS))
            )
            continue
        for key in sorted(UNENFORCED_RESTRICTION_FIELDS):
            val = item.get(key)
            if not isinstance(val, str) or not val.strip():
                problems.append(
                    f"dispatch unenforced_restrictions[{index}].{key} must be a non-empty string"
                )
    return problems


def profile_resource_pairs(
    batch: Mapping[str, object],
    flow_stage: Mapping[str, object] | None = None,
) -> tuple[tuple[str, str], ...]:
    """Return `(kind, resource_id)` pairs of the stage's pinned flow profile, or `()`."""
    if not isinstance(flow_stage, dict):
        return ()
    profile_name = flow_stage.get("profile")
    if not isinstance(profile_name, str):
        return ()
    contract = batch.get("flow_contract")
    if not isinstance(contract, dict):
        return ()
    profiles = contract.get("profiles")
    catalog = contract.get("resources")
    if not isinstance(profiles, dict) or not isinstance(catalog, dict):
        return ()
    profile = profiles.get(profile_name)
    if not isinstance(profile, dict):
        return ()
    ids = profile.get("resources")
    if not isinstance(ids, list):
        return ()
    pairs: list[tuple[str, str]] = []
    for rid in ids:
        if not isinstance(rid, str):
            continue
        meta = catalog.get(rid)
        kind = meta.get("kind") if isinstance(meta, dict) else None
        if isinstance(kind, str):
            pairs.append((kind, rid))
    return tuple(sorted(pairs))


def evaluate(
    *,
    role_name: str,
    role_manifest: Mapping[str, object],
    role_source: str,
    runtime: str,
    transport: str,
    allowed_tools: Sequence[str],
    write_paths: Sequence[str] = (),
    access_mode: str = "inherit",
    required_resources: Sequence[tuple[str | None, str] | str] | None = None,
    profile_resources: Sequence[tuple[str, str]] = (),
) -> CompatibilityResult:
    """Evaluate hard incompatibilities and unenforced restrictions for one launch.

    Hard errors stop launch for any role. Unenforced restrictions are emitted only when
    `role_source == "project"` so built-in role contracts stay unchanged.
    """
    hard_errors: list[str] = []
    warnings: list[JsonObject] = []

    if required_resources is None:
        try:
            parsed_deps = role_required_resources(role_manifest)
        except ContractError as exc:
            return CompatibilityResult(hard_errors=(exc.message,), unenforced_restrictions=())
    else:
        parsed_list: list[tuple[str | None, str]] = []
        for entry in required_resources:
            if isinstance(entry, str):
                try:
                    parsed_list.append(parse_resource_dependency(entry))
                except ContractError as exc:
                    hard_errors.append(exc.message)
            else:
                parsed_list.append((entry[0], entry[1]))
        parsed_deps = tuple(parsed_list)

    by_id = {rid: kind for kind, rid in profile_resources}
    for req_kind, req_id in parsed_deps:
        spec = f"{req_kind}:{req_id}" if req_kind is not None else req_id
        if req_id not in by_id:
            hard_errors.append(
                f"role '{role_name}' requires resource '{spec}', which is missing from the stage profile"
            )
            continue
        if req_kind is not None and by_id[req_id] != req_kind:
            hard_errors.append(
                f"role '{role_name}' requires resource '{spec}' (kind '{req_kind}'), "
                f"but profile resource '{req_id}' has kind '{by_id[req_id]}'"
            )

    cap = capabilities_for(runtime, transport)
    mode = str(role_manifest.get("mode", "read-only"))
    tools = [str(tool) for tool in allowed_tools]
    plain_tools = {tool for tool in tools if "(" not in tool}
    base_tools = {tool.split("(", 1)[0].strip() for tool in tools}

    if transport == "external":
        for req_kind, req_id in parsed_deps:
            effective_kind = req_kind or by_id.get(req_id)
            if effective_kind == "agent" and "agent" not in cap.native_discovery:
                spec = f"{req_kind}:{req_id}" if req_kind is not None else req_id
                hard_errors.append(
                    f"role '{role_name}' requires agent resource '{spec}', "
                    f"but runtime '{runtime}' does not discover .claude/agents"
                )
        if cap.requires_shell_for_write_probe and not (plain_tools & cap.shell_tools):
            needed = " or ".join(sorted(cap.shell_tools))
            hard_errors.append(
                f"external runtime '{runtime}' requires plain {needed} in allowed_tools "
                "for the mandatory write probe"
            )

    if role_source == "project":
        def warn(code: str, restriction: str, reason: str) -> None:
            warnings.append(
                {
                    "code": code,
                    "restriction": restriction,
                    "runtime": runtime,
                    "transport": transport,
                    "reason": reason,
                }
            )

        if transport == "in-process" or runtime == "session":
            warn(
                "in-process-restrictions-not-enforced",
                "mode/tools/write_paths",
                "in-process session inherits coordinator permissions and does not enforce tool or filesystem restrictions",
            )
        else:
            if not cap.enforces_allowed_tools:
                warn(
                    "tools-not-enforced",
                    "allowed_tools",
                    f"runtime '{runtime}' receives allowed_tools only as prompt instructions, not as tool-call enforcement",
                )
            elif not cap.enforces_tool_scope:
                scoped = sorted(tool for tool in tools if "(" in tool)
                if scoped:
                    warn(
                        "tool-scope-not-enforced",
                        f"tools:{','.join(scoped)}",
                        f"runtime '{runtime}' checks only tool base names and ignores Tool(...) argument scopes",
                    )
            if cap.known_tools is not None:
                unmapped = sorted(base_tools - cap.known_tools)
                if unmapped:
                    warn(
                        "unmapped-tool",
                        f"tools:{','.join(unmapped)}",
                        f"runtime '{runtime}' has no adapter mapping for tool(s): {', '.join(unmapped)}",
                    )
            all_shell = {"Bash", "run_shell_command", "run_command"}
            if (
                mode == "read-only"
                and not cap.enforces_read_only_fs
                and access_mode != "sandbox"
                and (base_tools & all_shell)
            ):
                warn(
                    "read-only-bash-not-sandboxed",
                    "mode:read-only+shell",
                    f"runtime '{runtime}' allows shell execution outside a sandbox container, so mode: read-only is not filesystem-enforced for shell commands",
                )
            if (
                mode == "write"
                and write_paths
                and list(write_paths) != ["**"]
                and access_mode != "sandbox"
            ):
                warn(
                    "write-paths-not-sandboxed",
                    "write_paths",
                    "narrow write_paths are enforced only in reports/prompts outside a sandbox container",
                )
            if "rule" not in cap.native_discovery:
                rules = sorted({rid for kind, rid in profile_resources if kind == "rule"})
                if rules:
                    warn(
                        "rule-not-autoloaded",
                        f"rules:{','.join(rules)}",
                        f"runtime '{runtime}' does not auto-load .claude/rules",
                    )
            if "agent" not in cap.native_discovery:
                required_ids = {
                    req_id
                    for req_kind, req_id in parsed_deps
                    if (req_kind or by_id.get(req_id)) == "agent"
                }
                optional_agents = sorted(
                    {
                        rid
                        for kind, rid in profile_resources
                        if kind == "agent" and rid not in required_ids
                    }
                )
                if optional_agents:
                    warn(
                        "resource-kind-not-discovered",
                        f"agents:{','.join(optional_agents)}",
                        f"runtime '{runtime}' does not discover .claude/agents",
                    )

    warnings.sort(key=lambda item: (str(item["code"]), str(item["restriction"])))
    return CompatibilityResult(
        hard_errors=tuple(hard_errors),
        unenforced_restrictions=tuple(warnings),
    )
