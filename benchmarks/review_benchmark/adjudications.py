"""`review-benchmark-adjudications.v1`: the decisions of a human, bound to one run by its hash."""

from __future__ import annotations

from dataclasses import dataclass

from harness.errors import HarnessError

from . import fields
from .record import VERDICTS, RunRecord

ADJUDICATIONS_SCHEMA = "review-benchmark-adjudications.v1"
_DECISION_KEYS = frozenset(
    {"finding_id", "verdict", "adjudicated_by", "adjudicated_at", "rationale"}
)


class AdjudicationError(HarnessError):
    """The decisions do not belong to the run they are applied to."""


@dataclass(frozen=True)
class Decision:
    """The final verdict of a human on one finding."""

    finding_id: str
    verdict: str
    adjudicated_by: str
    adjudicated_at: str
    rationale: str

    @classmethod
    def from_json(cls, value: object, where: str) -> Decision:
        """Validate one decision."""
        data = fields.obj(value, where, _DECISION_KEYS)
        return cls(
            fields.text(data["finding_id"], f"{where}.finding_id"),
            fields.member(data["verdict"], f"{where}.verdict", VERDICTS),
            fields.text(data["adjudicated_by"], f"{where}.adjudicated_by"),
            fields.day(data["adjudicated_at"], f"{where}.adjudicated_at"),
            fields.text(data["rationale"], f"{where}.rationale"),
        )


@dataclass(frozen=True)
class Adjudications:
    """The file `adjudications.json` of a run."""

    run_id: str
    run_sha256: str
    decisions: tuple[Decision, ...] = ()

    def text(self) -> str:
        """The canonical text."""
        return fields.render(
            {
                "schema": ADJUDICATIONS_SCHEMA,
                "run_id": self.run_id,
                "run_sha256": self.run_sha256,
                "decisions": [dict(vars(item)) for item in self.decisions],
            }
        )

    @property
    def sha256(self) -> str:
        """The hash the report names."""
        return fields.sha256_text(self.text())

    def by_finding(self, record: RunRecord, known: dict[str, str]) -> dict[str, str]:
        """Verdicts by finding id; `known` maps each scored finding to the version it is about."""
        if (self.run_id, self.run_sha256) != (record.run_id, record.sha256):
            raise AdjudicationError(
                "the decisions belong to another run",
                remedy="use the adjudications.json that `run` wrote next to this run.json",
            )
        verdicts: dict[str, str] = {}
        for item in self.decisions:
            problem = None
            if item.finding_id not in known:
                problem = "is unknown or a duplicate"
            elif item.finding_id in verdicts:
                problem = "is decided twice"
            elif item.verdict == "confirmed-TP" and known[item.finding_id] == "correct":
                problem = "is on the correct version, which has no defect to confirm"
            if problem is not None:
                raise AdjudicationError(
                    f"finding {item.finding_id} {problem}",
                    remedy="decide only the findings of adjudication.open in report.json",
                )
            verdicts[item.finding_id] = item.verdict
        return verdicts


def parse_adjudications(content: str) -> Adjudications:
    """Validate a `review-benchmark-adjudications.v1` text."""
    data = fields.obj(
        fields.parse_json(content, "adjudications"),
        "adjudications",
        frozenset({"schema", "run_id", "run_sha256", "decisions"}),
    )
    fields.member(data["schema"], "adjudications.schema", (ADJUDICATIONS_SCHEMA,))
    return Adjudications(
        fields.text(data["run_id"], "adjudications.run_id"),
        fields.digest(data["run_sha256"], "adjudications.run_sha256"),
        tuple(
            Decision.from_json(item, "adjudications.decisions[]")
            for item in fields.items(data["decisions"], "adjudications.decisions")
        ),
    )
