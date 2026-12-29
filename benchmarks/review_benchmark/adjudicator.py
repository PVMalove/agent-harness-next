"""The blind advisory adjudicator: a command with another model that sorts disputed findings.

It reads the code, the task and the findings under opaque ids. It never learns the version, the
label, the result of a repro or the name of the reviewer, and its answer never changes a metric.
"""

from __future__ import annotations

import secrets
import tempfile
from collections.abc import Sequence
from pathlib import Path

from . import fields
from .checkout import create_checkout
from .corpus import Case
from .fields import FieldError
from .record import Advice, RunRecord
from .reviewer import AgentCommand
from .scorer import Scored, machine_verdicts

FINDINGS_NAME = "FINDINGS.json"
_INSTRUCTIONS = """\
# Judge the findings

`FINDINGS.json` holds the findings of a review of this directory. Judge each one by the code and the
invariants above. Write one JSON object to the file named by `REVIEW_FINDINGS_PATH`:

```json
{"verdicts": [{"finding_id": "id", "verdict": "confirmed-TP", "rationale": "why"}]}
```

- `confirmed-TP`: the code breaks the named invariant at the named place.
- `confirmed-FP`: the finding is wrong.
- `other-valid-finding`: the finding is right, but it is not about the named invariant.
"""


def _advise_group(
    case: Case, version: str, group: Sequence[Scored], command: AgentCommand
) -> tuple[Advice, ...]:
    with tempfile.TemporaryDirectory(prefix="review-", ignore_cleanup_errors=True) as scratch:
        checkout = Path(scratch) / secrets.token_hex(8)
        checkout.mkdir()
        listing = [
            {"finding_id": entry.item.finding_id, **entry.item.finding.to_json()}
            for entry in sorted(group, key=lambda entry: entry.item.finding_id)
        ]
        create_checkout(
            case,
            version,
            checkout,
            instructions=_INSTRUCTIONS,
            extra={FINDINGS_NAME: fields.render({"findings": listing}).encode("utf-8")},
        )
        answer = command.run(checkout)
    if answer.reason is not None:
        return ()
    known = {entry.item.finding_id for entry in group}
    try:
        data = fields.obj(answer.value, "answer", frozenset({"verdicts"}))
        advice = tuple(
            Advice.from_json(item, "answer.verdicts[]")
            for item in fields.items(data["verdicts"], "answer.verdicts")
        )
    except FieldError:
        return ()
    names = [item.finding_id for item in advice]
    # A verdict on an unknown or repeated id makes the whole answer unreliable.
    return advice if len(set(names)) == len(names) and set(names) <= known else ()


def advise(
    record: RunRecord, cases: Sequence[Case], command: AgentCommand
) -> tuple[Advice, ...]:
    """Advice on the disputed findings; a failed session leaves its findings without advice."""
    groups: dict[tuple[str, str], list[Scored]] = {}
    for entry in machine_verdicts(record):
        if entry.reason is not None:
            key = (entry.session.case_id, entry.session.version)
            groups.setdefault(key, []).append(entry)
    by_id = {case.case_id: case for case in cases}
    return tuple(
        item
        for (case_id, version), group in groups.items()
        for item in _advise_group(by_id[case_id], version, group, command)
    )
