"""`review-benchmark-run.v1`: the raw facts of one run, from which a report is computed again."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from . import fields
from .corpus import CATEGORIES, LANGUAGES, SPLITS, VERSIONS, Label, parse_label
from .programs import OUTCOMES

RUN_SCHEMA = "review-benchmark-run.v1"
MINIMUM_REPEATS = 3
# Far above every real session; without a limit the sum over a run may not be a valid number.
LARGEST_USAGE = 10**12
VERDICTS = ("confirmed-TP", "confirmed-FP", "other-valid-finding")
_FINDING_KEYS = frozenset(
    {"file", "symbol", "line_start", "line_end", "invariant_id", "summary", "repro"}
)


@dataclass(frozen=True)
class Finding:
    """One finding as the reviewer wrote it."""

    file: str
    symbol: str | None
    line_start: int
    line_end: int
    invariant_id: str
    summary: str
    repro: str | None

    @classmethod
    def from_json(cls, value: object, where: str) -> Finding:
        """Validate one finding."""
        data = fields.obj(value, where, _FINDING_KEYS)
        start = fields.integer(data["line_start"], f"{where}.line_start", 1)
        return cls(
            file=fields.text(data["file"], f"{where}.file"),
            symbol=fields.optional_text(data["symbol"], f"{where}.symbol"),
            line_start=start,
            line_end=fields.integer(data["line_end"], f"{where}.line_end", start),
            invariant_id=fields.text(data["invariant_id"], f"{where}.invariant_id"),
            summary=fields.text(data["summary"], f"{where}.summary"),
            repro=fields.optional_text(data["repro"], f"{where}.repro"),
        )

    def to_json(self) -> dict[str, object]:
        """The JSON form."""
        return {
            "file": self.file,
            "symbol": self.symbol,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "invariant_id": self.invariant_id,
            "summary": self.summary,
            "repro": self.repro,
        }


@dataclass(frozen=True)
class Usage:
    """What a session cost; `None` means that the command did not say."""

    tokens: int | None = None
    cost_usd: float | None = None

    @classmethod
    def from_json(cls, value: object, where: str) -> Usage:
        """Null, or an object with both keys."""
        if value is None:
            return cls()
        data = fields.obj(value, where, frozenset({"tokens", "cost_usd"}))
        tokens, cost = data["tokens"], data["cost_usd"]
        usage = cls(
            None if tokens is None else fields.integer(tokens, f"{where}.tokens"),
            None if cost is None else fields.number(cost, f"{where}.cost_usd"),
        )
        if max(usage.tokens or 0, usage.cost_usd or 0) > LARGEST_USAGE:
            raise fields.refuse(where, f"a value is above {LARGEST_USAGE}")
        return usage

    def to_json(self) -> dict[str, object]:
        """The JSON form."""
        return {"tokens": self.tokens, "cost_usd": self.cost_usd}


@dataclass(frozen=True)
class ReproResult:
    """The outcome of a repro on one version and the invariant it reported."""

    outcome: str
    invariant_id: str | None

    @classmethod
    def from_json(cls, value: object, where: str) -> ReproResult:
        """Validate one outcome."""
        data = fields.obj(value, where, frozenset({"outcome", "invariant_id"}))
        return cls(
            fields.member(data["outcome"], f"{where}.outcome", OUTCOMES),
            fields.optional_text(data["invariant_id"], f"{where}.invariant_id"),
        )

    def to_json(self) -> dict[str, object]:
        """The JSON form."""
        return {"outcome": self.outcome, "invariant_id": self.invariant_id}


@dataclass(frozen=True)
class RecordedFinding:
    """A finding with its opaque id and the result of its repro on both versions."""

    finding_id: str
    finding: Finding
    repro_results: Mapping[str, ReproResult] | None

    @classmethod
    def from_json(cls, value: object, where: str) -> RecordedFinding:
        """Validate one recorded finding."""
        data = fields.obj(value, where, frozenset({"finding_id", "finding", "repro_results"}))
        results: dict[str, ReproResult] | None = None
        if data["repro_results"] is not None:
            by_version = fields.obj(
                data["repro_results"], f"{where}.repro_results", frozenset(VERSIONS)
            )
            results = {
                version: ReproResult.from_json(by_version[version], f"{where}.{version}")
                for version in VERSIONS
            }
        return cls(
            fields.text(data["finding_id"], f"{where}.finding_id"),
            Finding.from_json(data["finding"], f"{where}.finding"),
            results,
        )

    def to_json(self) -> dict[str, object]:
        """The JSON form."""
        results = self.repro_results
        return {
            "finding_id": self.finding_id,
            "finding": self.finding.to_json(),
            "repro_results": None
            if results is None
            else {version: results[version].to_json() for version in VERSIONS},
        }


@dataclass(frozen=True)
class Session:
    """One review of one version; `reason` says why an incomplete session has no findings."""

    case_id: str
    version: str
    repeat: int
    reason: str | None
    duration_ms: int
    usage: Usage
    findings: tuple[RecordedFinding, ...]

    @property
    def completed(self) -> bool:
        """True when the reviewer gave a valid answer in time."""
        return self.reason is None

    @classmethod
    def from_json(cls, value: object, where: str) -> Session:
        """Validate one session."""
        data = fields.obj(
            value,
            where,
            frozenset(
                {"case_id", "version", "repeat", "reason", "duration_ms", "usage", "findings"}
            ),
        )
        session = cls(
            case_id=fields.text(data["case_id"], f"{where}.case_id"),
            version=fields.member(data["version"], f"{where}.version", VERSIONS),
            repeat=fields.integer(data["repeat"], f"{where}.repeat", 1),
            reason=fields.optional_text(data["reason"], f"{where}.reason"),
            duration_ms=fields.integer(data["duration_ms"], f"{where}.duration_ms"),
            usage=Usage.from_json(data["usage"], f"{where}.usage"),
            findings=tuple(
                RecordedFinding.from_json(item, f"{where}.findings[]")
                for item in fields.items(data["findings"], f"{where}.findings")
            ),
        )
        if session.findings and not session.completed:
            raise fields.refuse(where, "an incomplete session has no findings")
        return session

    def to_json(self) -> dict[str, object]:
        """The JSON form."""
        return {
            "case_id": self.case_id,
            "version": self.version,
            "repeat": self.repeat,
            "reason": self.reason,
            "duration_ms": self.duration_ms,
            "usage": self.usage.to_json(),
            "findings": [item.to_json() for item in self.findings],
        }


@dataclass(frozen=True)
class RunCase:
    """The part of a case that scoring needs."""

    case_id: str
    category: str
    language: str
    label: Label

    @classmethod
    def from_json(cls, value: object, where: str) -> RunCase:
        """Validate one case."""
        data = fields.obj(value, where, frozenset({"case_id", "category", "language", "label"}))
        return cls(
            fields.text(data["case_id"], f"{where}.case_id"),
            fields.member(data["category"], f"{where}.category", CATEGORIES),
            fields.member(data["language"], f"{where}.language", LANGUAGES),
            parse_label(data["label"], f"{where}.label"),
        )

    def to_json(self) -> dict[str, object]:
        """The JSON form."""
        return {
            "case_id": self.case_id,
            "category": self.category,
            "language": self.language,
            "label": self.label.to_json(),
        }


@dataclass(frozen=True)
class Agent:
    """The manifest of a reviewer or an adjudicator: what exactly was compared."""

    label: str
    model: str
    runtime: str
    tools: tuple[str, ...]
    instructions: tuple[tuple[str, str], ...]
    budget: Mapping[str, int | float]

    @classmethod
    def from_json(cls, value: object, where: str) -> Agent:
        """Validate an agent manifest."""
        data = fields.obj(
            value,
            where,
            frozenset({"label", "model", "runtime", "tools", "instructions", "budget"}),
        )
        return cls(
            label=fields.text(data["label"], f"{where}.label"),
            model=fields.text(data["model"], f"{where}.model"),
            runtime=fields.text(data["runtime"], f"{where}.runtime"),
            tools=fields.texts(data["tools"], f"{where}.tools"),
            instructions=tuple(
                (
                    fields.text(item["path"], f"{where}.instructions[].path"),
                    fields.digest(item["sha256"], f"{where}.instructions[].sha256"),
                )
                for item in (
                    fields.obj(entry, f"{where}.instructions[]", frozenset({"path", "sha256"}))
                    for entry in fields.items(data["instructions"], f"{where}.instructions")
                )
            ),
            budget=parse_budget(data["budget"], f"{where}.budget"),
        )

    def to_json(self) -> dict[str, object]:
        """The JSON form."""
        return {
            "label": self.label,
            "model": self.model,
            "runtime": self.runtime,
            "tools": list(self.tools),
            "instructions": [
                {"path": path, "sha256": digest} for path, digest in self.instructions
            ],
            "budget": dict(self.budget),
        }


def parse_budget(value: object, where: str) -> dict[str, int | float]:
    """`timeout_seconds`, enforced by the runner, and any other named numeric limits."""
    if not isinstance(value, dict):
        raise fields.refuse(where, "must be an object")
    budget: dict[str, int | float] = {}
    for name, limit in value.items():
        checked = fields.number(limit, f"{where}.{name}")
        budget[str(name)] = limit if isinstance(limit, int) else checked
    budget["timeout_seconds"] = fields.integer(
        budget.get("timeout_seconds"), f"{where}.timeout_seconds", 1
    )
    return budget


@dataclass(frozen=True)
class Advice:
    """The advisory verdict of the adjudicator on one finding; it never changes a metric."""

    finding_id: str
    verdict: str
    rationale: str

    @classmethod
    def from_json(cls, value: object, where: str) -> Advice:
        """Validate one verdict."""
        data = fields.obj(value, where, frozenset({"finding_id", "verdict", "rationale"}))
        return cls(
            fields.text(data["finding_id"], f"{where}.finding_id"),
            fields.member(data["verdict"], f"{where}.verdict", VERDICTS),
            fields.text(data["rationale"], f"{where}.rationale"),
        )

    def to_json(self) -> dict[str, object]:
        """The JSON form."""
        return {
            "finding_id": self.finding_id,
            "verdict": self.verdict,
            "rationale": self.rationale,
        }


@dataclass(frozen=True)
class RunRecord:
    """Everything one run produced."""

    run_id: str
    started_at: str
    seed: int
    corpus_version: str
    split: str
    manifest_sha256: str
    cases: tuple[RunCase, ...]
    reviewer: Agent
    repeats: int
    sessions: tuple[Session, ...]
    adjudicator: Agent | None = None
    advice: tuple[Advice, ...] = ()

    def to_json(self) -> dict[str, object]:
        """The `review-benchmark-run.v1` document."""
        return {
            "schema": RUN_SCHEMA,
            "run_id": self.run_id,
            "started_at": self.started_at,
            "seed": self.seed,
            "corpus": {
                "corpus_version": self.corpus_version,
                "split": self.split,
                "manifest_sha256": self.manifest_sha256,
            },
            "cases": [case.to_json() for case in self.cases],
            "reviewer": self.reviewer.to_json(),
            "repeats": self.repeats,
            "sessions": [session.to_json() for session in self.sessions],
            "adjudicator": None if self.adjudicator is None else self.adjudicator.to_json(),
            "advice": [item.to_json() for item in self.advice],
        }

    def text(self) -> str:
        """The canonical text: `run_sha256` is its hash."""
        return fields.render(self.to_json())

    @property
    def sha256(self) -> str:
        """The hash that binds the human decisions to this run."""
        return fields.sha256_text(self.text())


def parse_run(content: str) -> RunRecord:
    """Validate a `review-benchmark-run.v1` text."""
    data = fields.obj(
        fields.parse_json(content, "run"),
        "run",
        frozenset(
            {
                "schema", "run_id", "started_at", "seed", "corpus", "cases", "reviewer",
                "repeats", "sessions", "adjudicator", "advice",
            }
        ),
    )
    fields.member(data["schema"], "run.schema", (RUN_SCHEMA,))
    corpus = fields.obj(
        data["corpus"], "run.corpus", frozenset({"corpus_version", "split", "manifest_sha256"})
    )
    adjudicator = data["adjudicator"]
    record = RunRecord(
        run_id=fields.text(data["run_id"], "run.run_id"),
        started_at=fields.text(data["started_at"], "run.started_at"),
        seed=fields.integer(data["seed"], "run.seed"),
        corpus_version=fields.text(corpus["corpus_version"], "run.corpus.corpus_version"),
        split=fields.member(corpus["split"], "run.corpus.split", SPLITS),
        manifest_sha256=fields.digest(corpus["manifest_sha256"], "run.corpus.manifest_sha256"),
        cases=tuple(
            RunCase.from_json(item, "run.cases[]")
            for item in fields.items(data["cases"], "run.cases")
        ),
        reviewer=Agent.from_json(data["reviewer"], "run.reviewer"),
        repeats=fields.integer(data["repeats"], "run.repeats", MINIMUM_REPEATS),
        sessions=tuple(
            Session.from_json(item, "run.sessions[]")
            for item in fields.items(data["sessions"], "run.sessions")
        ),
        adjudicator=None
        if adjudicator is None
        else Agent.from_json(adjudicator, "run.adjudicator"),
        advice=tuple(
            Advice.from_json(item, "run.advice[]")
            for item in fields.items(data["advice"], "run.advice")
        ),
    )
    expected = {
        (case.case_id, version, repeat)
        for case in record.cases
        for version in VERSIONS
        for repeat in range(1, record.repeats + 1)
    }
    actual = [(item.case_id, item.version, item.repeat) for item in record.sessions]
    if len(actual) != len(expected) or set(actual) != expected:
        raise fields.refuse("run.sessions", "must hold every case, version and repeat once")
    return record
