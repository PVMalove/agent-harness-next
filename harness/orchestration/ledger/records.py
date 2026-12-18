"""Ledger constants, exceptions, canonical serialization, and typed record Value Objects."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import ClassVar, Protocol, cast

from ...errors import HarnessError
from ..core.constants import (
    BATCH_KINDS,
    BUGFIX_FIELDS,
    BUGFIX_HOTFIX_TARGET_PREFIX,
    BUGFIX_QA_SCOPES,
    BUGFIX_TARGET_PREFIXES,
    INTEGRATION_SOURCE_BRANCH,
    BatchState,
    BugfixStage,
    DispatchState,
)

LEDGER_VERSION = 3
SUPPORTED_LEDGER_VERSIONS = (1, 2, 3)
# The version of ``ledger.json`` that says the runtime store is the authority (ADR 0020).
STORE_LEDGER_VERSION = 4
STORE_EPOCH_MESSAGE = (
    "the runtime store is the authority of this state directory, so the file ledger is closed"
)
STORE_EPOCH_REMEDY = (
    "run the command through the coordinator CLI with the runtime serving "
    "(`harness-runtime serve --repo <repo>`); the coordinator never writes the state files"
)
# A repository without orchestration state gets the runtime store, never a file ledger (ADR 0036).
NEW_PROJECT_MESSAGE = (
    "this repository has no orchestration state, and the coordinator does not create a file "
    "ledger: a new project works on the runtime store"
)


def new_project_remedy(repo: Path | str = "<repo>") -> str:
    """The remedy that leads a repository without orchestration state to its runtime store."""
    return (
        f"run 'harness-runtime init --repo {repo} --approved-by <human> --approved-at <RFC 3339> "
        f"--reason <text>' once (a human approves it), start 'harness-runtime serve --repo {repo}', "
        "then repeat the command"
    )


POINTER_NAME = "ledger.json"
GENERATIONS = "generations"

RECORD_DIRECTORIES = (
    "batches",
    "plans",
    "dispatches",
    "dispatch-status",
    "risk-assessments",
    "context-packages",
    "checkpoints",
    "reports",
    "qa-lane",
    "qa-artifacts",
    "audit",
)

# The record directories of a batch that only the runtime store purges (ADR 0048).
_PURGED_DIRECTORIES = frozenset({"batches", "plans", "dispatches", "dispatch-status"})

# Ledger records are persisted JSON.  Keep the dynamic boundary at ``_read`` explicit while
# preserving arbitrary, forward-compatible JSON in each record's ``extra`` fields.
type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]
type JsonObject = dict[str, JsonValue]


class LedgerError(HarnessError):
    """The durable lifecycle state cannot safely be selected or changed."""


class LedgerLockBusy(LedgerError):
    """Another operation holds the ledger lock."""


class LedgerSandboxDenied(LedgerError):
    """The process may not write the ledger state: an environment limit, not a task error."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _canonical(value: JsonObject) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_state[T: StrEnum](value: object, vocabulary: type[T]) -> T:
    if isinstance(value, str):
        try:
            return vocabulary(value)
        except ValueError:
            pass
    raise LedgerError(
        f"invalid {vocabulary.__name__} value {value!r}",
        remedy=f"use an exact English state from: {', '.join(vocabulary)}; restore the coordinator's recorded state before continuing",
    )


# The fields a bugfix batch names together and an ordinary batch none of (ADR 0052, section 1).
# ``kind`` is shared: a resolver batch names ``kind: resolver`` and stays an ordinary record here.
BUGFIX_RECORD_FIELDS = ("kind", "bugfix", "bugfix_stage")
BUGFIX_SHAPE_REMEDY = (
    "create the bugfix batch with `batch create --kind bugfix --target <integration/|release/...>`; "
    "never edit kind, bugfix or bugfix_stage by hand"
)


def valid_bugfix_target(target: object) -> bool:
    """A branch of ``BUGFIX_TARGET_PREFIXES`` with a name after its prefix."""
    return isinstance(target, str) and any(
        target.startswith(prefix) and len(target) > len(prefix)
        for prefix in BUGFIX_TARGET_PREFIXES
    )


def bugfix_stages(target: str) -> tuple[BugfixStage, ...]:
    """The stages of a bugfix batch for ``target``: a hotfix passes ``release-gate``, a bug
    stops before it."""
    stages = tuple(BugfixStage)
    return stages if target.startswith(BUGFIX_HOTFIX_TARGET_PREFIX) else stages[:-1]


def _refuse_bugfix_shape(message: str) -> None:
    raise LedgerError(message, remedy=BUGFIX_SHAPE_REMEDY)


def validate_bugfix_shape(value: JsonObject) -> None:
    """An ordinary batch names neither ``kind: bugfix`` nor ``bugfix`` nor ``bugfix_stage``; a
    bugfix batch names all three with their closed vocabularies. ``state/src/bugfix.rs`` (``check_shape``) holds the same rule."""
    present = [
        value.get("kind") in BATCH_KINDS,
        "bugfix" in value,
        "bugfix_stage" in value,
    ]
    if not any(present):
        return
    if not all(present):
        _refuse_bugfix_shape(
            "batch kind 'bugfix', bugfix and bugfix_stage are present together or not at all"
        )
    bugfix = value.get("bugfix")
    if not isinstance(bugfix, dict):
        _refuse_bugfix_shape("batch bugfix is not an object")
        return
    if set(bugfix) != BUGFIX_FIELDS:
        _refuse_bugfix_shape("batch bugfix must hold exactly qa_scope and target")
    if bugfix.get("qa_scope") not in BUGFIX_QA_SCOPES:
        _refuse_bugfix_shape("batch bugfix qa_scope is not a known QA scope")
    target = bugfix.get("target")
    if not valid_bugfix_target(target):
        _refuse_bugfix_shape(
            "batch bugfix target must be an integration/<name> or release/<name> branch"
        )
    if value.get("bugfix_stage") not in bugfix_stages(cast(str, target)):
        _refuse_bugfix_shape("batch bugfix_stage is not a stage of its target")


def _validate_record_state(directory: str, value: JsonObject) -> None:
    if directory == "batches":
        _parse_state(value.get("state"), BatchState)
        validate_bugfix_shape(value)
        entries = value.get("dispatches", [])
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and "state" in entry:
                _parse_state(entry["state"], DispatchState)
    elif directory in {"dispatches", "dispatch-status"}:
        _parse_state(value.get("state"), DispatchState)


def store_is_authority(root: Path) -> bool:
    """Whether ``ledger.json`` selects the runtime-store epoch.

    The pointer is the epoch selector of ADR 0020, section 1, not operational state: this is the
    one read of the file ledger that a store-backed command makes."""
    try:
        pointer = json.loads((root / POINTER_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(pointer, dict) and pointer.get("version") == STORE_LEDGER_VERSION


def _derived_id(prefix: str, members: JsonObject) -> str:
    """A deterministic record id: the prefix and the first 32 hex digits of the canonical digest."""
    digest = hashlib.sha256(_canonical(members).encode("utf-8")).hexdigest()
    return f"{prefix}-{digest[:32]}"


@dataclass(frozen=True)
class BatchRecord:
    """Value Object for a ``batches/*.json`` record."""

    directory: ClassVar[str] = "batches"

    batch_id: str
    state: BatchState
    dispatches: list[JsonValue]
    coordinator_approval: JsonObject | None
    extra: JsonObject = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", _parse_state(self.state, BatchState))
        _validate_record_state(self.directory, self.to_dict())

    @property
    def record_id(self) -> str:
        return self.batch_id

    def to_dict(self) -> JsonObject:
        return {
            **self.extra,
            "batch_id": self.batch_id,
            "state": self.state,
            "dispatches": self.dispatches,
            "coordinator_approval": self.coordinator_approval,
        }

    @classmethod
    def from_dict(cls, data: JsonObject) -> BatchRecord:
        known = ("batch_id", "state", "dispatches", "coordinator_approval")
        extra = {key: value for key, value in data.items() if key not in known}
        return cls(
            batch_id=cast(str, data.get("batch_id")),
            state=_parse_state(data.get("state"), BatchState),
            dispatches=cast(list[JsonValue], data.get("dispatches")),
            coordinator_approval=cast(
                JsonObject | None, data.get("coordinator_approval")
            ),
            extra=extra,
        )


@dataclass(frozen=True)
class PlanRecord:
    """Value Object for a ``plans/*.json`` record."""

    directory: ClassVar[str] = "plans"

    batch_id: str
    extra: JsonObject = field(default_factory=dict)

    @property
    def record_id(self) -> str:
        return self.batch_id

    def to_dict(self) -> JsonObject:
        return {**self.extra, "batch_id": self.batch_id}

    @classmethod
    def from_dict(cls, data: JsonObject) -> PlanRecord:
        known = ("batch_id",)
        extra = {key: value for key, value in data.items() if key not in known}
        return cls(batch_id=cast(str, data.get("batch_id")), extra=extra)


@dataclass(frozen=True)
class DispatchRecord:
    """Value Object for a ``dispatches/*.json`` record."""

    directory: ClassVar[str] = "dispatches"

    dispatch_id: str
    batch_id: str
    state: DispatchState
    coordinator_approval: JsonObject | None
    extra: JsonObject = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", _parse_state(self.state, DispatchState))

    @property
    def record_id(self) -> str:
        return self.dispatch_id

    def to_dict(self) -> JsonObject:
        return {
            **self.extra,
            "dispatch_id": self.dispatch_id,
            "batch_id": self.batch_id,
            "state": self.state,
            "coordinator_approval": self.coordinator_approval,
        }

    @classmethod
    def from_dict(cls, data: JsonObject) -> DispatchRecord:
        known = ("dispatch_id", "batch_id", "state", "coordinator_approval")
        extra = {key: value for key, value in data.items() if key not in known}
        return cls(
            dispatch_id=cast(str, data.get("dispatch_id")),
            batch_id=cast(str, data.get("batch_id")),
            state=_parse_state(data.get("state"), DispatchState),
            coordinator_approval=cast(
                JsonObject | None, data.get("coordinator_approval")
            ),
            extra=extra,
        )


@dataclass(frozen=True)
class DispatchStatusRecord:
    """Value Object for a ``dispatch-status/*.json`` record."""

    directory: ClassVar[str] = "dispatch-status"

    dispatch_id: str
    state: DispatchState
    extra: JsonObject = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", _parse_state(self.state, DispatchState))

    @property
    def record_id(self) -> str:
        return self.dispatch_id

    def to_dict(self) -> JsonObject:
        return {**self.extra, "dispatch_id": self.dispatch_id, "state": self.state}

    @classmethod
    def from_dict(cls, data: JsonObject) -> DispatchStatusRecord:
        known = ("dispatch_id", "state")
        extra = {key: value for key, value in data.items() if key not in known}
        return cls(
            dispatch_id=cast(str, data.get("dispatch_id")),
            state=_parse_state(data.get("state"), DispatchState),
            extra=extra,
        )


@dataclass(frozen=True)
class RiskAssessmentRecord:
    """Value Object for a ``risk-assessments/*.json`` record."""

    directory: ClassVar[str] = "risk-assessments"

    risk_assessment_id: str
    extra: JsonObject = field(default_factory=dict)

    @property
    def record_id(self) -> str:
        return self.risk_assessment_id

    def to_dict(self) -> JsonObject:
        return {**self.extra, "risk_assessment_id": self.risk_assessment_id}

    @classmethod
    def from_dict(cls, data: JsonObject) -> RiskAssessmentRecord:
        known = ("risk_assessment_id",)
        extra = {key: value for key, value in data.items() if key not in known}
        return cls(
            risk_assessment_id=cast(str, data.get("risk_assessment_id")), extra=extra
        )


@dataclass(frozen=True)
class ContextPackageRecord:
    """Value Object for a ``context-packages/*.json`` record."""

    directory: ClassVar[str] = "context-packages"

    context_package_id: str
    extra: JsonObject = field(default_factory=dict)

    @property
    def record_id(self) -> str:
        return self.context_package_id

    def to_dict(self) -> JsonObject:
        return {**self.extra, "context_package_id": self.context_package_id}

    @classmethod
    def from_dict(cls, data: JsonObject) -> ContextPackageRecord:
        known = ("context_package_id",)
        extra = {key: value for key, value in data.items() if key not in known}
        return cls(
            context_package_id=cast(str, data.get("context_package_id")), extra=extra
        )


@dataclass(frozen=True)
class CheckpointRecord:
    """Value Object for a ``checkpoints/*.json`` record."""

    directory: ClassVar[str] = "checkpoints"

    checkpoint_id: str
    extra: JsonObject = field(default_factory=dict)

    @property
    def record_id(self) -> str:
        return self.checkpoint_id

    def to_dict(self) -> JsonObject:
        return {**self.extra, "checkpoint_id": self.checkpoint_id}

    @classmethod
    def from_dict(cls, data: JsonObject) -> CheckpointRecord:
        known = ("checkpoint_id",)
        extra = {key: value for key, value in data.items() if key not in known}
        return cls(checkpoint_id=cast(str, data.get("checkpoint_id")), extra=extra)


@dataclass(frozen=True)
class IntegrationRecord:
    """Value Object for a ``reports/integration/*.json`` record."""

    directory: ClassVar[str] = "reports/integration"
    IDENTITY_MEMBERS: ClassVar[tuple[str, ...]] = (
        "ticket",
        "branch",
        "source_batch_id",
        "candidate_sha",
        "target_sha",
    )
    BRANCH_IDENTITY_MEMBERS: ClassVar[tuple[str, ...]] = (
        *IDENTITY_MEMBERS,
        "source_kind",
        "integration_ref",
    )

    integration_record_id: str
    extra: JsonObject = field(default_factory=dict)

    @classmethod
    def derive_id(cls, identity: JsonObject) -> str:
        members = (
            cls.BRANCH_IDENTITY_MEMBERS
            if identity.get("source_kind") == INTEGRATION_SOURCE_BRANCH
            else cls.IDENTITY_MEMBERS
        )
        return _derived_id(
            "integration", {key: identity.get(key) for key in members}
        )

    @property
    def record_id(self) -> str:
        return self.integration_record_id

    def to_dict(self) -> JsonObject:
        return {**self.extra, "integration_record_id": self.integration_record_id}

    @classmethod
    def from_dict(cls, data: JsonObject) -> IntegrationRecord:
        known = ("integration_record_id",)
        extra = {key: value for key, value in data.items() if key not in known}
        return cls(
            integration_record_id=cast(str, data.get("integration_record_id")),
            extra=extra,
        )


@dataclass(frozen=True)
class IntegrationEvidenceRecord:
    """Value Object for a ``reports/integration-evidence/*.json`` record."""

    directory: ClassVar[str] = "reports/integration-evidence"
    ID_MEMBERS: ClassVar[tuple[str, ...]] = (
        "integration_record_id",
        "kind",
        "candidate_sha",
        "target_sha",
        "result",
        "reference",
        "artifact_sha256",
    )

    evidence_id: str
    extra: JsonObject = field(default_factory=dict)

    @classmethod
    def derive_id(cls, members: JsonObject) -> str:
        return _derived_id(
            "evidence", {key: members.get(key) for key in cls.ID_MEMBERS}
        )

    @property
    def record_id(self) -> str:
        return self.evidence_id

    def to_dict(self) -> JsonObject:
        return {**self.extra, "evidence_id": self.evidence_id}

    @classmethod
    def from_dict(cls, data: JsonObject) -> IntegrationEvidenceRecord:
        known = ("evidence_id",)
        extra = {key: value for key, value in data.items() if key not in known}
        return cls(evidence_id=cast(str, data.get("evidence_id")), extra=extra)


@dataclass(frozen=True)
class IntegrationPairRecord:
    """Value Object for a ``reports/integration-pair/*.json`` record."""

    directory: ClassVar[str] = "reports/integration-pair"
    ID_MEMBERS: ClassVar[tuple[str, ...]] = ("candidate_sha", "target_sha")

    pair_id: str
    extra: JsonObject = field(default_factory=dict)

    @classmethod
    def derive_id(cls, members: JsonObject) -> str:
        return _derived_id("pair", {key: members.get(key) for key in cls.ID_MEMBERS})

    @property
    def record_id(self) -> str:
        return self.pair_id

    def to_dict(self) -> JsonObject:
        return {**self.extra, "pair_id": self.pair_id}

    @classmethod
    def from_dict(cls, data: JsonObject) -> IntegrationPairRecord:
        extra = {key: value for key, value in data.items() if key != "pair_id"}
        return cls(pair_id=cast(str, data.get("pair_id")), extra=extra)


@dataclass(frozen=True)
class IntegrationLocalQaRecord:
    """Append-only request, attempt or result in the existing reports contract."""

    directory: ClassVar[str] = "reports/integration-local-qa"
    local_qa_id: str
    extra: JsonObject = field(default_factory=dict)

    @classmethod
    def derive_id(cls, members: JsonObject) -> str:
        return _derived_id("local-qa", members)

    @property
    def record_id(self) -> str:
        return self.local_qa_id

    def to_dict(self) -> JsonObject:
        return {**self.extra, "local_qa_id": self.local_qa_id}

    @classmethod
    def from_dict(cls, data: JsonObject) -> IntegrationLocalQaRecord:
        return cls(
            local_qa_id=cast(str, data.get("local_qa_id")),
            extra={key: value for key, value in data.items() if key != "local_qa_id"},
        )


@dataclass(frozen=True)
class IntegrationRefreshRecord:
    """Value Object for a ``reports/integration-refresh/*.json`` record."""

    directory: ClassVar[str] = "reports/integration-refresh"
    ID_MEMBERS: ClassVar[tuple[str, ...]] = (
        "integration_record_id",
        "previous_candidate_sha",
        "previous_target_sha",
        "new_candidate_sha",
        "target_sha",
    )

    refresh_id: str
    extra: JsonObject = field(default_factory=dict)

    @classmethod
    def derive_id(cls, members: JsonObject) -> str:
        return _derived_id("refresh", {key: members.get(key) for key in cls.ID_MEMBERS})

    @property
    def record_id(self) -> str:
        return self.refresh_id

    def to_dict(self) -> JsonObject:
        return {**self.extra, "refresh_id": self.refresh_id}

    @classmethod
    def from_dict(cls, data: JsonObject) -> IntegrationRefreshRecord:
        known = ("refresh_id",)
        extra = {key: value for key, value in data.items() if key not in known}
        return cls(refresh_id=cast(str, data.get("refresh_id")), extra=extra)


@dataclass(frozen=True)
class ResolverRecord:
    """Value Object for a ``reports/resolver/*.json`` record."""

    directory: ClassVar[str] = "reports/resolver"

    resolver_id: str
    extra: JsonObject = field(default_factory=dict)

    @classmethod
    def derive_id(cls, integration_record_id: str) -> str:
        return _derived_id("resolver", {"integration_record_id": integration_record_id})

    @property
    def record_id(self) -> str:
        return self.resolver_id

    def to_dict(self) -> JsonObject:
        return {**self.extra, "resolver_id": self.resolver_id}

    @classmethod
    def from_dict(cls, data: JsonObject) -> ResolverRecord:
        extra = {key: value for key, value in data.items() if key != "resolver_id"}
        return cls(resolver_id=cast(str, data.get("resolver_id")), extra=extra)


@dataclass(frozen=True)
class ResolverEventRecord:
    """Value Object for a ``reports/resolver-events/*.json`` record."""

    directory: ClassVar[str] = "reports/resolver-events"
    ID_MEMBERS: ClassVar[tuple[str, ...]] = (
        "kind",
        "integration_record_id",
        "target_sha",
        "dispatch_id",
        "discriminator",
    )

    event_id: str
    extra: JsonObject = field(default_factory=dict)

    @classmethod
    def derive_id(cls, members: JsonObject) -> str:
        return _derived_id(
            "resolver-event", {key: members.get(key) for key in cls.ID_MEMBERS}
        )

    @property
    def record_id(self) -> str:
        return self.event_id

    def to_dict(self) -> JsonObject:
        return {**self.extra, "event_id": self.event_id}

    @classmethod
    def from_dict(cls, data: JsonObject) -> ResolverEventRecord:
        extra = {key: value for key, value in data.items() if key != "event_id"}
        return cls(event_id=cast(str, data.get("event_id")), extra=extra)


class LedgerRecordVO(Protocol):
    """Structural shape a Value Object must have to be persisted via ``write_record``/
    ``replace_record``."""

    directory: ClassVar[str]

    @property
    def record_id(self) -> str: ...

    def to_dict(self) -> JsonObject: ...
