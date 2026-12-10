"""The Repo Map screen's facts as one value: HEAD, the map cached for it, the tier the policy asks
for, the parser bundle, the project languages and the memory status, with what the kernel derives
from the map (`repo_map_coverage`): the kind of each signature, the coverage by file class and how
the general map was cut from the commit (`general`: built when, policy-allowed and budget-cut files). `RepoMapFacts.to_payload` and
`RepoMapFacts.from_payload` are the wire codec of a `repo_map.snapshot` reply; reading the payload
back is strict, so a reply off the schema is a `ValueError`, never a half-filled screen."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from harness.repo_map.bundle_fetch import ParserStatus

from .json_shape import json_bool, json_int, json_object, json_str
from .repo_map import RepoMapView, parse_map
from .repo_map_coverage import MapSelection, coverage, symbol_kinds
from .repo_map_settings import MemoryDocument, MemoryStatus, TierSetting

T = TypeVar("T")

_FIELDS = frozenset(
    {
        "head",
        "map",
        "stale_map",
        "tier",
        "memory",
        "parsers",
        "language_files",
        "symbol_kinds",
        "coverage",
        "derived_commit",
        "general",
    }
)
_COVERAGE_FIELDS = frozenset({"source", "docs", "tests", "excluded"})
_GENERAL_FIELDS = frozenset(
    {"built_at", "policy_allowed", "budget_excluded", "policy_excluded"}
)
_TIER_FIELDS = frozenset({"tier", "editable", "reason"})
_MEMORY_FIELDS = frozenset(
    {
        "enabled",
        "active",
        "source_types",
        "indexed",
        "problem",
        "inactive",
        "top_k",
        "max_tokens",
        "documents",
        "by_source",
    }
)
_DOCUMENT_FIELDS = frozenset({"source_type", "title", "status", "path", "source_hash"})
_PARSER_FIELDS = frozenset({"registry", "pair", "source", "grammars", "problem"})


@dataclass(frozen=True)
class RepoMapFacts:
    """What the Repo Map screen shows; `head` is None outside a Git repository with commits,
    `view` without a cached map for HEAD and `parsers` when the bundle cannot be read.
    `excluded` counts the files tracked at the map's commit that the map leaves out; None when
    there is no map or Git cannot tell. The symbol kinds and the coverage describe the shown map:
    `view`, else the `stale` map, whose commit `derived_commit` names in the payload."""

    head: str | None
    view: RepoMapView | None
    tier: TierSetting
    memory: MemoryStatus
    parsers: ParserStatus | None
    language_files: dict[str, int]
    excluded: int | None = None
    # The latest cached map of another commit when HEAD has none: shown "stale for HEAD".
    stale: RepoMapView | None = None
    # How `view`, the general map of HEAD (built without seeds), was cut; None without a map.
    general: MapSelection | None = None

    @property
    def derived(self) -> RepoMapView | None:
        """The map the symbol kinds and the coverage describe: HEAD's, else the stale one."""
        return self.view if self.view is not None else self.stale

    def to_payload(self) -> dict[str, object]:
        """The JSON object of a `repo_map.snapshot` reply."""
        memory, parsers, derived = self.memory, self.parsers, self.derived
        return {
            "head": self.head,
            "map": None if self.view is None else self.view.payload,
            "stale_map": None if self.stale is None else self.stale.payload,
            "tier": {
                "tier": self.tier.tier,
                "editable": self.tier.editable,
                "reason": self.tier.reason,
            },
            "memory": {
                "enabled": memory.enabled,
                "active": memory.active,
                "source_types": list(memory.source_types),
                "indexed": memory.indexed,
                "problem": memory.problem,
                "inactive": memory.inactive,
                "top_k": memory.top_k,
                "max_tokens": memory.max_tokens,
                "documents": [
                    {
                        "source_type": item.source_type,
                        "title": item.title,
                        "status": item.status,
                        "path": item.path,
                        "source_hash": item.source_hash,
                    }
                    for item in memory.documents
                ],
                "by_source": dict(memory.by_source),
            },
            "parsers": None
            if parsers is None
            else {
                "registry": str(parsers.registry),
                "pair": parsers.pair,
                "source": parsers.source,
                "grammars": list(parsers.grammars),
                "problem": parsers.problem,
            },
            "language_files": dict(self.language_files),
            "symbol_kinds": None if derived is None else symbol_kinds(derived),
            "coverage": None
            if derived is None
            else coverage(derived, self.excluded).to_payload(),
            "derived_commit": None if derived is None else derived.commit,
            "general": None
            if self.view is None or self.general is None
            else self.general.to_payload(),
        }

    @classmethod
    def from_payload(cls, payload: object) -> RepoMapFacts:
        """The facts a `to_payload` result (read back from JSON) describes; a map that fails the
        schema v1 check is refused like any other field off the schema."""
        found = _object(payload, _FIELDS)
        view: RepoMapView | None = None
        if found["map"] is not None:
            parsed = parse_map(found["map"], origin="кэш")
            if isinstance(parsed, str):
                raise ValueError(parsed)
            view = parsed
        stale: RepoMapView | None = None
        if found["stale_map"] is not None:
            parsed_stale = parse_map(found["stale_map"], origin="кэш")
            if isinstance(parsed_stale, str):
                raise ValueError(parsed_stale)
            stale = parsed_stale
        files = _object(found["language_files"], None)
        excluded = _derived(
            view if view is not None else stale,
            found["symbol_kinds"],
            found["coverage"],
            found["derived_commit"],
        )
        general = _optional(found["general"], _general)
        if view is None and general is not None:
            raise ValueError("the general map facts need a map")
        return cls(
            head=_optional(found["head"], _str),
            view=view,
            tier=_tier(found["tier"]),
            memory=_memory(found["memory"]),
            parsers=_optional(found["parsers"], _parsers),
            language_files={key: _int(count) for key, count in files.items()},
            excluded=excluded,
            stale=stale,
            general=general,
        )


def _derived(
    view: RepoMapView | None, kinds: object, found: object, commit: object
) -> int | None:
    """The `excluded` count of the payload; the kinds and the class counts must be the ones the
    kernel derives from the shown map (HEAD's, else the stale one), `commit` must name that map's
    commit, and all three are null without a map."""
    if view is None:
        if kinds is not None or found is not None or commit is not None:
            raise ValueError("symbol kinds and coverage need a map")
        return None
    if commit != view.commit:
        raise ValueError("symbol kinds and coverage name another commit")
    fields = _object(found, _COVERAGE_FIELDS)
    excluded = _optional(fields["excluded"], _int)
    if kinds != symbol_kinds(view) or found != coverage(view, excluded).to_payload():
        raise ValueError("symbol kinds or coverage do not match the map")
    return excluded


def _object(value: object, fields: frozenset[str] | None) -> dict[str, object]:
    found = json_object(value, "expected a JSON object")
    if fields is not None and set(found) != fields:
        raise ValueError(f"expected the fields {sorted(fields)}")
    return found


def _optional(value: object, read: Callable[[object], T]) -> T | None:
    return None if value is None else read(value)


def _int(value: object) -> int:
    return json_int(value, "expected an integer")


def _str(value: object) -> str:
    return json_str(value, "expected a string")


def _bool(value: object) -> bool:
    return json_bool(value, "expected a boolean")


def _strs(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError("expected a list of strings")
    return tuple(_str(item) for item in value)


def _general(value: object) -> MapSelection:
    found = _object(value, _GENERAL_FIELDS)
    return MapSelection(
        built_at=_optional(found["built_at"], _str),
        policy_allowed=_optional(found["policy_allowed"], _int),
        budget_excluded=_optional(found["budget_excluded"], _int),
        policy_excluded=_optional(found["policy_excluded"], _int),
    )


def _tier(value: object) -> TierSetting:
    found = _object(value, _TIER_FIELDS)
    return TierSetting(
        _str(found["tier"]), _bool(found["editable"]), _str(found["reason"])
    )


def _memory(value: object) -> MemoryStatus:
    found = _object(value, _MEMORY_FIELDS)
    return MemoryStatus(
        enabled=_bool(found["enabled"]),
        active=_bool(found["active"]),
        source_types=_strs(found["source_types"]),
        indexed=_optional(found["indexed"], _int),
        problem=_str(found["problem"]),
        inactive=_str(found["inactive"]),
        top_k=_optional(found["top_k"], _int),
        max_tokens=_optional(found["max_tokens"], _int),
        documents=tuple(_document(item) for item in _list(found["documents"])),
        by_source=tuple(
            (kind, _int(count))
            for kind, count in _object(found["by_source"], None).items()
        ),
    )


def _document(value: object) -> MemoryDocument:
    found = _object(value, _DOCUMENT_FIELDS)
    return MemoryDocument(
        _str(found["source_type"]),
        _str(found["title"]),
        _str(found["status"]),
        _str(found["path"]),
        _str(found["source_hash"]),
    )


def _list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise ValueError("expected a list")
    return value


def _parsers(value: object) -> ParserStatus:
    found = _object(value, _PARSER_FIELDS)
    return ParserStatus(
        registry=Path(_str(found["registry"])),
        pair=_optional(found["pair"], _str),
        source=_optional(found["source"], _str),
        grammars=_strs(found["grammars"]),
        problem=_optional(found["problem"], _str),
    )


def shown_view(facts: RepoMapFacts, built: RepoMapView | None) -> RepoMapView | None:
    """The map the Repo Map screen shows after a snapshot: the server's map for HEAD, else the
    map `built` on the screen for that same HEAD (a degraded build is not cached), else none."""
    if facts.view is not None:
        return facts.view
    if built is not None and facts.head is not None and built.commit == facts.head:
        return built
    return None
