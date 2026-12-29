"""Встроенные определения графов flow для явного выбора (тикет #1171).

Модуль не импортирует `harness.orchestration`, чтобы `harness flows` и `harness health` работали
без пакета оркестрации. Граф `builtin-backend` воспроизводит стадии `backend-orchestration`
поверх движка flow из #1168–#1170 без переопределения ролей и без изменения поведения проектов без
`.harness/flows.json`.
"""

from __future__ import annotations

import hashlib
import json

from harness.json_types import JsonObject

BUILTIN_BACKEND_FLOW_NAME = "builtin-backend"
BUILTIN_FLOW_NAMES = frozenset({BUILTIN_BACKEND_FLOW_NAME})
DEFAULT_ARCHITECT_MAX_VISITS = 3
DEFAULT_MAX_DEVELOPER_RETRIES = 3
MAX_FLOW_VISITS = 100


def is_builtin_flow_name(name: object) -> bool:
    """Проверить, совпадает ли имя с зарезервированным встроенным flow."""
    return isinstance(name, str) and name in BUILTIN_FLOW_NAMES


def build_builtin_backend_flow(
    *,
    writer_role: str = "developer",
    max_developer_retries: int = DEFAULT_MAX_DEVELOPER_RETRIES,
    mutation_qa: bool = False,
) -> JsonObject:
    """Построить канонический граф `builtin-backend` для заданного `writer_role`.

    С `mutation_qa` между `qa` и `publish` стоит фаза мутаций (ADR 0054), как в штатном pipeline
    с включённой политикой. Без него граф не меняется, и его контрольная сумма остаётся прежней.
    """
    retries = max(0, max_developer_retries)
    max_developer_visits = min(MAX_FLOW_VISITS, 1 + retries)
    mutation_stage: JsonObject = {
        "mutation-qa": {
            "kind": "role",
            "role": "mutation-qa",
            "max_visits": max_developer_visits,
            "on": {
                "completed": "publish",
                "changes_requested": "developer",
            },
        },
    }
    return {
        "start": "architect",
        "stages": {
            "architect": {
                "kind": "role",
                "role": "architect",
                "max_visits": DEFAULT_ARCHITECT_MAX_VISITS,
                "on": {
                    "completed": "developer",
                    "changes_requested": "architect",
                },
            },
            "developer": {
                "kind": "role",
                "role": writer_role,
                "max_visits": max_developer_visits,
                "on": {
                    "completed": "code-review",
                    "changes_requested": "developer",
                },
            },
            "code-review": {
                "kind": "role",
                "role": "code-review",
                "max_visits": max_developer_visits,
                "on": {
                    "completed": "qa",
                    "changes_requested": "developer",
                },
            },
            "qa": {
                "kind": "role",
                "role": "qa",
                "max_visits": max_developer_visits,
                "on": {
                    "completed": "mutation-qa" if mutation_qa else "publish",
                    "changes_requested": "developer",
                },
            },
            **(mutation_stage if mutation_qa else {}),
            "publish": {
                "kind": "role",
                "role": writer_role,
                "purpose": "publish",
                "on": {
                    "completed": "end",
                },
            },
        },
    }


def get_builtin_flow(
    name: str,
    *,
    writer_role: str = "developer",
    max_developer_retries: int = DEFAULT_MAX_DEVELOPER_RETRIES,
    mutation_qa: bool = False,
) -> JsonObject:
    """Вернуть определение встроенного flow по его зарезервированному имени."""
    if name == BUILTIN_BACKEND_FLOW_NAME:
        return build_builtin_backend_flow(
            writer_role=writer_role,
            max_developer_retries=max_developer_retries,
            mutation_qa=mutation_qa,
        )
    raise KeyError(f"unknown built-in flow '{name}'")


def canonical_builtin_flow_sha256(name: str, flow: JsonObject) -> str:
    """Вычислить канонический SHA-256 встроенного определения flow."""
    payload = json.dumps(
        {"version": 1, "flow_name": name, "flow": flow},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
