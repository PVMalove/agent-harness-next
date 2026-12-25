"""The parameter catalog of the Settings wizard: every setting of project.json and
orchestration.json the installed schemas define. A scalar is one field; a list, a map or a
reference is one JSON field. The settings the console knows come first, grouped like the mockup
(Orchestrator, Project, QA, Dispatch, Hooks) and with a Russian label; the others follow in schema
order, labelled by their key. The type, the choices, the default, the lower bound and the
description come from the installed schema. The console
recommendation comes from the shared wizard steps over the masked snapshot documents. The wizard
writes nothing itself: its answers become a configuration draft of the confirmed write path."""

from __future__ import annotations

from pathlib import Path

from ...configuration_schema import load_schema
from ...json_types import JsonObject
from .configuration import ConfigurationDraft
from .configuration_snapshot import ConfigurationFacts
from .configuration_steps import ConfigurationStep, steps_for

# (group id, Russian group label), in the mockup order.
GROUPS: tuple[tuple[str, str], ...] = (
    ("orchestrator", "Оркестратор"),
    ("project", "Проект"),
    ("qa", "QA"),
    ("dispatch", "Dispatch"),
    ("hooks", "Хуки"),
)

# (group, file, path, Russian label).
_PARAMETERS: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    (
        "orchestrator",
        "orchestration.json",
        ("approval_policy",),
        "Политика согласования",
    ),
    (
        "orchestrator",
        "orchestration.json",
        ("human_approval_gate",),
        "Проверка согласования человеком",
    ),
    (
        "orchestrator",
        "orchestration.json",
        ("concurrency_budget",),
        "Одновременных batch",
    ),
    (
        "orchestrator",
        "orchestration.json",
        ("worker_attestation_required",),
        "Аттестация всех воркеров",
    ),
    (
        "orchestrator",
        "orchestration.json",
        ("auto_retry_min_severity",),
        "Минимальная серьёзность для повтора",
    ),
    (
        "orchestrator",
        "orchestration.json",
        ("retry_policy", "max_developer_retries"),
        "Повторов разработчика",
    ),
    (
        "orchestrator",
        "orchestration.json",
        ("infrastructure_retry_policy", "enabled"),
        "Инфраструктурные повторы",
    ),
    (
        "orchestrator",
        "orchestration.json",
        ("attention_policy", "max_infrastructure_retries"),
        "Инфраструктурных повторов до остановки",
    ),
    ("project", "project.json", ("language",), "Язык отчётов"),
    ("project", "project.json", ("base_branch",), "Базовая ветка"),
    ("qa", "project.json", ("shell",), "Оболочка qa-gate"),
    (
        "qa",
        "orchestration.json",
        ("execution_policy", "qa_lease_seconds"),
        "Аренда QA lane, с",
    ),
    (
        "dispatch",
        "orchestration.json",
        ("execution_policy", "dispatch_wait_timeout_seconds"),
        "Ожидание dispatch, с",
    ),
    (
        "dispatch",
        "orchestration.json",
        ("execution_policy", "dispatch_poll_interval_seconds"),
        "Интервал опроса dispatch, с",
    ),
    (
        "dispatch",
        "orchestration.json",
        ("attention_policy", "stale_dispatch_seconds"),
        "Молчание воркера до зависания, с",
    ),
    (
        "dispatch",
        "orchestration.json",
        ("attention_policy", "heartbeat_interval_seconds"),
        "Интервал heartbeat, с",
    ),
    ("hooks", "project.json", ("branch_pattern",), "Шаблон имени ветки"),
    (
        "project",
        "project.json",
        ("standards_rag", "enabled"),
        "Standards RAG: включён",
    ),
    (
        "project",
        "project.json",
        ("standards_rag", "top_k"),
        "Standards RAG: top_k",
    ),
    (
        "project",
        "project.json",
        ("standards_rag", "min_recall_at_5"),
        "Standards RAG: минимум Recall@5",
    ),
    (
        "project",
        "project.json",
        ("standards_rag", "max_noise_ratio"),
        "Standards RAG: максимум шума",
    ),
)


_SCALARS = frozenset({"string", "integer", "number", "boolean"})
# Keys that are no setting: the schema pointer of a document.
_SKIPPED = frozenset({"$schema"})
_FILE_GROUP = {"orchestration.json": "orchestrator", "project.json": "project"}


def _leaves(
    node: JsonObject, path: tuple[str, ...] = ()
) -> list[tuple[tuple[str, ...], JsonObject]]:
    """The settings below `node` in schema order: an object that lists its properties is opened,
    every other node is one setting."""
    properties = node.get("properties")
    if path and not isinstance(properties, dict):
        return [(path, node)]
    if not isinstance(properties, dict):
        return []
    found: list[tuple[tuple[str, ...], JsonObject]] = []
    for key, child in properties.items():
        if key in _SKIPPED or not isinstance(child, dict):
            continue
        found.extend(_leaves(child, (*path, key)))
    return found


def _item_type(node: JsonObject) -> str | None:
    """The scalar type of a list's items or of a map's values; None for any other setting."""
    holder = (
        node.get("items")
        if node.get("type") == "array"
        else node.get("additionalProperties")
    )
    kind = holder.get("type") if isinstance(holder, dict) else None
    return kind if isinstance(kind, str) and kind in _SCALARS else None


def _kind(node: JsonObject) -> object:
    if isinstance(node.get("enum"), list):
        return "enum"
    kind = node.get("type")
    return kind if kind in _SCALARS or kind in ("array", "object") else "json"


_FileSteps = dict[
    str, tuple[ConfigurationDraft, dict[tuple[str, ...], ConfigurationStep]]
]


def _steps(repo: Path, facts: ConfigurationFacts | None) -> _FileSteps:
    """Per file, the draft of the masked snapshot document and its wizard steps by path; a file
    the snapshot cannot draft has none."""
    found: _FileSteps = {}
    if facts is None:
        return found
    for file in sorted({file for _group, file, _path, _label in _PARAMETERS}):
        try:
            draft = ConfigurationDraft.from_snapshot(repo, facts, (file,))
            steps = steps_for(draft)
        except (OSError, ValueError):
            continue
        found[file] = (draft, {step.path: step for step in steps if step.file == file})
    return found


def _recommendation(
    steps: _FileSteps, file: str, path: tuple[str, ...]
) -> dict[str, object] | None:
    if file not in steps or path not in steps[file][1]:
        return None
    draft, by_path = steps[file]
    value, reason = by_path[path].recommendation(draft)
    return None if value is None else {"value": value, "reason": reason}


def wizard_parameters(
    repo: Path, facts: ConfigurationFacts | None = None
) -> list[dict[str, object]]:
    """The wizard parameters the installed schemas define, in the mockup group order; a schema
    that cannot be read contributes none, and a path it lacks is left out. With the snapshot
    `facts`, each carries the console recommendation `{value, reason}`, else null."""
    steps = _steps(repo, facts)
    known = {(file, path): (group, label) for group, file, path, label in _PARAMETERS}
    schemas: dict[str, JsonObject | None] = {}
    for file in _FILE_GROUP:
        try:
            schemas[file] = load_schema(repo, file)
        except (OSError, ValueError):
            schemas[file] = None
    nodes: dict[tuple[str, tuple[str, ...]], JsonObject] = {}
    for file, schema in schemas.items():
        if schema is not None:
            nodes.update({(file, path): node for path, node in _leaves(schema)})
    order = [(file, path) for _group, file, path, _label in _PARAMETERS]
    order += [key for key in nodes if key not in known]
    found: list[dict[str, object]] = []
    for file, path in order:
        node = nodes.get((file, path))
        if node is None:
            continue
        # The outline names the object, so a setting is labelled by the rest of its path.
        group, label = known.get((file, path)) or (
            _FILE_GROUP[file],
            ".".join(path[1:] or path),
        )
        choices = node.get("enum")
        found.append(
            {
                "group": group,
                "file": file,
                "path": list(path),
                "label": label,
                "type": _kind(node),
                "item_type": _item_type(node),
                "choices": list(choices) if isinstance(choices, list) else [],
                "default": node.get("default"),
                "minimum": node.get("minimum"),
                "maximum": node.get("maximum"),
                "description": node.get("description", ""),
                "recommendation": _recommendation(steps, file, path),
            }
        )
    return found
