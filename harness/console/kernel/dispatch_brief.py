"""The brief of one dispatch for «Отчёты и публикация» (`reports.brief`): the role, the purpose,
the objective, the scope and the constraints of the immutable dispatch record. Pure: the record
comes from the ledger view, which reads `dispatches/<id>.json` by path.

The dispatch record is itself the approved brief, and it also holds worktree and staging paths,
the approval, the resolved runtime and the Context Package. Only the fields of `BRIEF_FIELDS`
are served; every string passes `mask_secrets`, so a recognizable secret is never shown."""

from __future__ import annotations

from collections.abc import Mapping

from ...configuration import mask_secrets
from ...json_types import JsonObject
from .reports import LedgerView

# The text fields of the brief, served as they are recorded.
_TEXT_FIELDS = (
    "batch_id",
    "ticket",
    "role",
    "access",
    "purpose",
    "branch",
    "created_at",
)
# The list fields of the brief by their served name and their record name: `objective` is the
# definition of done; the paths are project-relative.
_LIST_FIELDS = (
    ("objective", "definition_of_done"),
    ("write_paths", "write_paths"),
    ("allowed_paths", "allowed_paths"),
    ("review_scope", "review_scope"),
    ("prohibited_changes", "prohibited_changes"),
    ("verification_commands", "verification_commands"),
    ("required_gates", "required_gates"),
)
BRIEF_FIELDS = ("dispatch_id", *_TEXT_FIELDS, *(name for name, _ in _LIST_FIELDS))


def _text(value: object) -> str:
    return str(mask_secrets(value)) if isinstance(value, str) else ""


def _texts(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [_text(item) for item in value if isinstance(item, str)]


def brief_payload(dispatch_id: str, record: Mapping[str, object]) -> JsonObject:
    """The allowlisted brief of one dispatch record."""
    brief: JsonObject = {"dispatch_id": dispatch_id}
    for name in _TEXT_FIELDS:
        brief[name] = _text(record.get(name))
    for name, source in _LIST_FIELDS:
        brief[name] = _texts(record.get(source))
    return brief


def dispatch_brief(view: LedgerView, dispatch_id: str) -> JsonObject | None:
    """The brief of `dispatch_id`, or None when the ledger has no such dispatch."""
    record = view.dispatches_by_id().get(dispatch_id)
    return None if record is None else brief_payload(dispatch_id, record)
