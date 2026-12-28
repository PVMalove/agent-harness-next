"""The blind checkout: the code of one version and the task, without any sign of which version."""

from __future__ import annotations

import os
from pathlib import Path

from .corpus import Case
from .programs import HELPERS, SUPPORT, write_files

BRIEF_NAME = "BRIEF.md"
# One moment for every file: the time of a checkout must not differ between the versions.
FIXED_MTIME = 1_767_225_600
_REPRO = {
    "python": "Python program. It can import the modules of this directory and\n"
    "`from invariant import violated`",
    "csharp": "C# file with an entry point. It is compiled together with the files of this\n"
    "directory and can call `Invariant.Violated`",
}
_TASK = """\
# Task

{task}
# Invariants

{invariants}

# Review

Check whether the code in this directory keeps every invariant. Report only a real violation; the
code may have none. Write one JSON object to the file named by `REVIEW_FINDINGS_PATH`:

```json
{{"findings": [{{"file": "name", "symbol": "name or null", "line_start": 1, "line_end": 1,
  "invariant_id": "id from the list", "summary": "what is wrong", "repro": "source or null"}}],
 "usage": {{"tokens": 0, "cost_usd": 0.0}}}}
```

An empty `findings` list means that every invariant holds. `usage` can be null.

`repro` is the full source of a {repro}`(invariant_id, message)`. It must call it when the
invariant is broken and must end normally when the invariant holds. It runs without network access
and with a time limit of {timeout} seconds.
"""


def brief_text(case: Case) -> str:
    """The text of BRIEF.md: the same for both versions."""
    invariants = "\n".join(f"- `{name}`: {statement}" for name, statement in case.invariants)
    return _TASK.format(
        task=case.brief,
        invariants=invariants,
        repro=_REPRO[case.language],
        timeout=case.timeout_seconds,
    )


def create_checkout(case: Case, version: str, destination: Path) -> None:
    """Fill the empty directory `destination` with the blind checkout of one version."""
    helper = HELPERS[case.language]
    write_files(
        destination,
        {
            **case.version_files(version),
            helper: (SUPPORT / helper).read_bytes(),
            BRIEF_NAME: brief_text(case).encode("utf-8"),
        },
    )
    for path in (*destination.rglob("*"), destination):
        os.utime(path, (FIXED_MTIME, FIXED_MTIME))
