"""The FMEA screen of the Web console (ADR 0041, ADR 0046): every failure mode of the FMEA catalog
the installed harness ships (`harness/fmea/catalog.toml`), its domain and commands, the integrity
of the catalog artifacts and the hook reason codes with their failure modes.

Collecting reads files and opens `.harness/fmea.db` read-only; it never writes, never runs a
subprocess and never touches the network. The catalog, its generated `FmeaId` module, the
SQLite index and the recovery tests live in the harness source tree, so their paths are relative
to that tree, not to the served project. Nothing records when a failure mode fires, so the reply
has no trigger history.

The domain of a failure mode is the first rule of `DOMAIN_PREFIXES` whose prefix starts its
`title`, else `orchestration`: `hook-` is `hooks`, `fmea-` is `fmea`, `qa-` is `qa`; `git-`,
`repo-map-` and `context-package-` are `context`; `stats-`, `test-author-`, `memory-eval-`,
`parser-` and `test-command-` are `tooling`. The rule reproduces the grouping of the approved
v4 mockup for all 68 entries of the catalog."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from harness.errors import HarnessError
from harness.fmea.catalog import CATALOG_PATH, FIELDS, TABLE, FmeaEntry, load_catalog, member_name
from harness.fmea.db import BUILD_COMMAND, DB_PATH
from harness.fmea.hooks import HOOK_FAILURE_MODES, NO_RECOVERY

DOMAINS = ("orchestration", "tooling", "hooks", "context", "qa", "fmea")
DOMAIN_PREFIXES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("hooks", ("hook-",)),
    ("fmea", ("fmea-",)),
    ("qa", ("qa-",)),
    ("context", ("git-", "repo-map-", "context-package-")),
    ("tooling", ("stats-", "test-author-", "memory-eval-", "parser-", "test-command-")),
)
PYTHON = ".harness/.venv/bin/python"
SUITE_COMMAND = f"{PYTHON} -m pytest -q -m fmea"
IDS_REL = "harness/fmea/ids.py"
TESTS_REL = "tests/fmea"
_MEMBER = re.compile(r'^    ([A-Z][A-Z0-9_]*) = "([^"]*)"$', re.MULTILINE)


def domain_of(title: str) -> str:
    """The domain of a failure mode by the title rule of the module docstring."""
    for domain, prefixes in DOMAIN_PREFIXES:
        if title.startswith(prefixes):
            return domain
    return "orchestration"


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _ids(entries: Sequence[FmeaEntry], text: str | None) -> dict[str, object]:
    """Whether the generated `FmeaId` members equal the catalog, in catalog order."""
    if text is None:
        return {"path": IDS_REL, "state": "missing", "differences": []}
    expected = [(member_name(entry.title), entry.id) for entry in entries]
    actual = _MEMBER.findall(text)
    differences = sorted(
        {name for name, _ in set(expected) ^ {(name, value) for name, value in actual}}
    )
    state = "synced" if expected == actual else "drift"
    return {"path": IDS_REL, "state": state, "differences": differences}


def _db(entries: Sequence[FmeaEntry], db: Path, root: Path) -> dict[str, object]:
    """The read-only SQLite index: missing, unreadable, stale against the catalog, or built."""
    facts: dict[str, object] = {
        "path": _relative(db, root),
        "build_command": BUILD_COMMAND,
        "rows": None,
    }
    if not db.is_file():
        return {**facts, "state": "missing"}
    try:
        with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as connection:
            rows = connection.execute(f"SELECT {', '.join(FIELDS)} FROM {TABLE}").fetchall()
    except sqlite3.Error:
        return {**facts, "state": "unreadable"}
    expected = {tuple(getattr(entry, name) for name in FIELDS) for entry in entries}
    state = "built" if {tuple(row) for row in rows} == expected else "stale"
    return {**facts, "state": state, "rows": len(rows)}


def _test_found(root: Path, node: str) -> bool:
    """Whether the test file of a pytest node id defines its test function."""
    path, _, name = node.partition("::")
    function = name.split("::")[-1].split("[")[0]
    try:
        text = (root / path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return bool(function) and re.search(rf"^\s*def {re.escape(function)}\(", text, re.MULTILINE) is not None


def fmea_payload(
    entries: Sequence[FmeaEntry],
    *,
    ids_text: str | None,
    db: Path,
    source_root: Path,
    error: str | None = None,
) -> dict[str, object]:
    """The `fmea.snapshot` facts of `entries`; `error` is why the catalog could not be read."""
    checked = (source_root / TESTS_REL).is_dir()
    found = {entry.id: _test_found(source_root, entry.test) for entry in entries} if checked else {}
    rows = [
        {
            "id": entry.id,
            "title": entry.title,
            "member": member_name(entry.title),
            "domain": domain_of(entry.title),
            "mode": entry.mode,
            "detection": entry.detection,
            "recovery": entry.recovery,
            "test": entry.test,
            "residual_risk": entry.residual_risk,
            "pytest_command": f"{PYTHON} -m pytest -q {entry.test}",
            "show_command": f"harness fmea show {entry.title}",
            "test_found": found.get(entry.id) if checked else None,
        }
        for entry in entries
    ]
    titles = {entry.id: entry.title for entry in entries}
    hooks: list[dict[str, object]] = [
        {
            "reason_code": code,
            "fmea_id": str(fmea),
            "title": titles.get(str(fmea)),
            "no_recovery": None,
        }
        for code, fmea in HOOK_FAILURE_MODES.items()
    ]
    hooks.extend(
        {"reason_code": code, "fmea_id": None, "title": None, "no_recovery": reason}
        for code, reason in NO_RECOVERY.items()
    )
    return {
        "catalog_path": _relative(CATALOG_PATH, source_root),
        "error": error,
        "entries": rows,
        "domains": [
            {"id": domain, "count": sum(row["domain"] == domain for row in rows)}
            for domain in DOMAINS
        ],
        "integrity": {
            "catalog": {"state": "err" if error else "ok", "entries": len(rows)},
            # Without a readable catalog there is nothing to compare the module with.
            "ids": _ids(entries, None if error else ids_text),
            "db": _db(entries, db, source_root),
            "tests": {
                "checked": checked,
                "found": sum(found.values()),
                "total": len(rows),
                "missing": [entry_id for entry_id, ok in found.items() if not ok],
            },
        },
        "hooks": hooks,
        "suite_command": SUITE_COMMAND,
    }


def collect_fmea(repo: Path) -> dict[str, object]:
    """The `fmea.snapshot` facts of the installed harness; `repo` is not read: the catalog is
    the package's, the same for every served project."""
    del repo
    source_root = CATALOG_PATH.parents[2]
    try:
        entries: tuple[FmeaEntry, ...] = load_catalog(CATALOG_PATH)
        error = None
    except HarnessError as exc:
        entries, error = (), exc.message
    try:
        ids_text: str | None = (source_root / IDS_REL).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        ids_text = None
    return fmea_payload(
        entries, ids_text=ids_text, db=DB_PATH, source_root=source_root, error=error
    )
