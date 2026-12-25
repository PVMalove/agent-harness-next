"""The `fmea.snapshot` reply: every failure mode of the shipped FMEA catalog with its domain and
commands, the integrity of the catalog artifacts and the hook reason codes, paged like the other
screens, cached until forced and read only."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections import Counter
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from harness.console.backend import composition
from harness.console.backend.api.protocol.screens import respond
from harness.console.backend.api.schemas import REPLIES, ScreenSnapshotReply
from harness.console.backend.application.screens import ScreenService
from harness.console.kernel.fmea_snapshot import (
    DOMAINS,
    collect_fmea,
    domain_of,
    fmea_payload,
)
from harness.console.kernel.protocol import MESSAGE_LIMIT
from harness.fmea.catalog import CATALOG_PATH, load_catalog, member_name
from harness.fmea.db import build_db
from harness.fmea.hooks import HOOK_FAILURE_MODES, NO_RECOVERY
from harness.fmea.ids import FmeaId
from harness.fmea.triggers import RECOVERY_ATTEMPTS

ENTRIES = load_catalog()
SOURCE_ROOT = CATALOG_PATH.parents[2]
IDS_TEXT = (SOURCE_ROOT / "harness/fmea/ids.py").read_text(encoding="utf-8")


def _ask(service: ScreenService, request: dict[str, object]) -> dict[str, object]:
    raw = asyncio.run(respond(json.dumps({"id": 7, **request}), service))
    assert len(raw.encode("utf-8")) < MESSAGE_LIMIT
    reply = json.loads(raw)
    assert isinstance(reply, dict)
    return reply


def _whole(
    service: ScreenService, request: dict[str, object]
) -> tuple[dict[str, object], object]:
    """The first reply and the JSON value of all its pages."""

    async def scenario() -> tuple[dict[str, object], object]:
        first = json.loads(await respond(json.dumps({"id": 1, **request}), service))
        assert first["ok"] is True, first
        text, done, offset = first["text"], first["done"], first["next"]
        while not done:
            page = json.loads(
                await respond(
                    json.dumps(
                        {
                            "id": 2,
                            "type": "snapshot.page",
                            "snapshot_id": first["snapshot_id"],
                            "offset": offset,
                        }
                    ),
                    service,
                )
            )
            assert len(json.dumps(page).encode("utf-8")) < MESSAGE_LIMIT
            text += page["text"]
            done, offset = page["done"], page["next"]
        return first, json.loads(text)

    return asyncio.run(scenario())


def test_the_domain_rule_reproduces_the_approved_grouping() -> None:
    counts = Counter(domain_of(entry.title) for entry in ENTRIES)

    assert set(counts) <= set(DOMAINS)
    assert counts == {
        "orchestration": 34,
        "tooling": 19,
        "hooks": 11,
        "context": 9,
        "qa": 6,
        "fmea": 1,
    }
    assert domain_of("hook-anything") == "hooks"
    assert domain_of("git-remote-unreachable") == "context"
    assert domain_of("qa-evidence-missing") == "qa"
    assert domain_of("parser-language-unknown") == "tooling"
    assert domain_of("dispatch-not-sendable") == "orchestration"


def test_the_reply_pages_every_failure_mode_of_the_catalog() -> None:
    service = composition.screen_service(
        Path("/nonexistent-project"), fmea=collect_fmea
    )

    first, payload = _whole(service, {"type": "fmea.snapshot"})

    assert isinstance(REPLIES.validate_python(first), ScreenSnapshotReply)
    assert first["cached"] is False
    snapshot = cast(dict[str, object], payload)
    entries = cast(list[dict[str, object]], snapshot["entries"])
    assert [entry["id"] for entry in entries] == [entry.id for entry in ENTRIES]
    head, catalog = entries[0], ENTRIES[0]
    assert head == {
        "id": catalog.id,
        "title": catalog.title,
        "member": member_name(catalog.title),
        "domain": domain_of(catalog.title),
        "mode": catalog.mode,
        "detection": catalog.detection,
        "recovery": catalog.recovery,
        "test": catalog.test,
        "residual_risk": catalog.residual_risk,
        "pytest_command": f".harness/.venv/bin/python -m pytest -q {catalog.test}",
        "show_command": f"harness fmea show {catalog.title}",
        "test_found": True,
    }
    assert snapshot["domains"] == [
        {"id": domain, "count": sum(entry["domain"] == domain for entry in entries)}
        for domain in DOMAINS
    ]
    assert snapshot["catalog_path"] == "harness/fmea/catalog.toml"
    assert snapshot["error"] is None
    assert snapshot["suite_command"] == ".harness/.venv/bin/python -m pytest -q -m fmea"
    hooks = cast(list[dict[str, object]], snapshot["hooks"])
    assert [hook["reason_code"] for hook in hooks] == [
        *HOOK_FAILURE_MODES,
        *NO_RECOVERY,
    ]
    assert hooks[0] == {
        "reason_code": "branch-name",
        "fmea_id": str(HOOK_FAILURE_MODES["branch-name"]),
        "title": "hook-branch-name",
        "no_recovery": None,
    }
    assert hooks[-1]["fmea_id"] is None and isinstance(hooks[-1]["no_recovery"], str)
    assert snapshot["triggers"] == []
    assert snapshot["budget"] == RECOVERY_ATTEMPTS
    assert snapshot["journal"] == {
        "path": ".harness/.sandboxes/logs/fmea-triggers.jsonl",
        "state": "absent",
        "lines": 0,
    }


def test_the_integrity_reports_the_ids_module_the_database_and_the_tests(
    tmp_path: Path,
) -> None:
    db = tmp_path / "fmea.db"

    missing = fmea_payload(ENTRIES, ids_text=IDS_TEXT, db=db, source_root=SOURCE_ROOT)
    build_db(ENTRIES, db)
    built = fmea_payload(ENTRIES, ids_text=IDS_TEXT, db=db, source_root=SOURCE_ROOT)
    with closing(sqlite3.connect(db)) as connection:
        connection.execute("DELETE FROM failure_mode WHERE title = 'git-timeout'")
        connection.commit()
    stale = fmea_payload(ENTRIES, ids_text=IDS_TEXT, db=db, source_root=SOURCE_ROOT)
    db.write_bytes(b"not a database")
    unreadable = fmea_payload(
        ENTRIES, ids_text=IDS_TEXT, db=db, source_root=SOURCE_ROOT
    )

    def integrity(payload: dict[str, object]) -> dict[str, dict[str, object]]:
        return cast(dict[str, dict[str, object]], payload["integrity"])

    assert integrity(missing)["catalog"] == {"state": "ok", "entries": len(ENTRIES)}
    assert integrity(missing)["ids"] == {
        "path": "harness/fmea/ids.py",
        "state": "synced",
        "differences": [],
    }
    assert integrity(missing)["db"]["state"] == "missing"
    assert (
        integrity(missing)["db"]["build_command"] == "python scripts/fmea_catalog.py db"
    )
    assert integrity(built)["db"]["state"] == "built"
    assert integrity(built)["db"]["rows"] == len(ENTRIES)
    assert integrity(stale)["db"]["state"] == "stale"
    assert integrity(stale)["db"]["rows"] == len(ENTRIES) - 1
    assert integrity(unreadable)["db"]["state"] == "unreadable"
    assert integrity(built)["tests"] == {
        "checked": True,
        "found": len(ENTRIES),
        "total": len(ENTRIES),
        "missing": [],
    }


def test_a_drifted_ids_module_and_missing_tests_are_reported(tmp_path: Path) -> None:
    drifted = IDS_TEXT.replace("    GIT_TIMEOUT = ", "    GIT_TIMEOUT_OLD = ")

    payload = fmea_payload(
        ENTRIES, ids_text=drifted, db=tmp_path / "x.db", source_root=tmp_path
    )

    integrity = cast(dict[str, dict[str, object]], payload["integrity"])
    assert integrity["ids"]["state"] == "drift"
    assert integrity["ids"]["differences"] == ["GIT_TIMEOUT", "GIT_TIMEOUT_OLD"]
    assert integrity["tests"] == {
        "checked": False,
        "found": 0,
        "total": len(ENTRIES),
        "missing": [],
    }
    entries = cast(list[dict[str, object]], payload["entries"])
    assert {entry["test_found"] for entry in entries} == {None}
    no_module = fmea_payload(
        ENTRIES, ids_text=None, db=tmp_path / "x.db", source_root=tmp_path
    )
    assert (
        cast(dict[str, dict[str, object]], no_module["integrity"])["ids"]["state"]
        == "missing"
    )


def test_an_unreadable_catalog_is_an_error_without_entries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    broken = tmp_path / "catalog.toml"
    broken.write_text("[[failure_mode]]\nid = 1\n", encoding="utf-8")
    from harness.console.kernel import fmea_snapshot

    monkeypatch.setattr(fmea_snapshot, "CATALOG_PATH", broken)

    payload = collect_fmea(tmp_path)

    assert payload["entries"] == []
    assert isinstance(payload["error"], str) and "must be a string" in payload["error"]
    assert (
        cast(dict[str, dict[str, object]], payload["integrity"])["catalog"]["state"]
        == "err"
    )


def test_the_reply_is_cached_until_forced_and_refuses_unknown_fields(
    tmp_path: Path,
) -> None:
    calls: list[Path] = []

    def collect(repo: Path) -> dict[str, object]:
        calls.append(repo)
        return {"entries": []}

    service = composition.screen_service(tmp_path, fmea=collect)

    async def scenario() -> list[dict[str, object]]:
        replies = []
        for request in (
            {"type": "fmea.snapshot"},
            {"type": "fmea.snapshot"},
            {"type": "fmea.snapshot", "force": True},
        ):
            replies.append(
                json.loads(await respond(json.dumps({"id": 1, **request}), service))
            )
        return replies

    first, second, forced = asyncio.run(scenario())

    assert (first["cached"], second["cached"], forced["cached"]) == (False, True, False)
    assert len(calls) == 2
    refused: list[dict[str, object]] = [
        {"type": "fmea.snapshot", "online": True},
        {"type": "fmea.snapshot", "force": "yes"},
    ]
    for request in refused:
        reply = _ask(service, request)
        assert cast(dict[str, object], reply["error"])["code"] == "bad_request"


JOURNAL = ".harness/.sandboxes/logs/fmea-triggers.jsonl"
HOOK_GUID = str(HOOK_FAILURE_MODES["branch-name"])
CLI_GUID = str(FmeaId.COORDINATOR_REPO_IS_LINKED_WORKTREE)


def hook_trigger(at: str, guid: str = HOOK_GUID) -> dict[str, object]:
    return {
        "kind": "trigger",
        "source": "hook",
        "hook_id": "check-branch-name",
        "reason_code": "branch-name",
        "fmea": guid,
        "decision": "block",
        "runtime": "claude",
        "event": "PreToolUse",
        "tool": "Bash",
        "at": at,
    }


def hook_recovery(at: str) -> dict[str, object]:
    return {
        "kind": "recovery",
        "source": "hook",
        "hook_id": "check-branch-name",
        "fmea": HOOK_GUID,
        "runtime": "claude",
        "at": at,
    }


def cli_trigger(at: str, batch: str | None = "b-1") -> dict[str, object]:
    return {
        "kind": "trigger",
        "source": "coordinator",
        "command": "batch approve",
        "fmea": CLI_GUID,
        "title": "coordinator-repo-is-linked-worktree",
        "code": "CoordinatorError",
        "batch": batch,
        "dispatch": None,
        "at": at,
    }


def cli_stop(at: str, **fields: object) -> dict[str, object]:
    return {
        "kind": "stop",
        "source": "harness",
        "command": "doctor",
        "code": "HarnessError",
        "batch": None,
        "dispatch": "d-7",
        "at": at,
        **fields,
    }


def write_journal(
    root: Path, records: Sequence[object], *, rotated: Sequence[object] = ()
) -> None:
    path = root / JOURNAL
    path.parent.mkdir(parents=True, exist_ok=True)
    for target, items in ((path.with_name(f"{path.name}.1"), rotated), (path, records)):
        if items:
            target.write_text(
                "".join(
                    (item if isinstance(item, str) else json.dumps(item)) + "\n"
                    for item in items
                ),
                encoding="utf-8",
            )


def test_triggers_count_attempts_until_a_recovery_and_stop_above_the_budget(
    tmp_path: Path,
) -> None:
    write_journal(
        tmp_path,
        [
            hook_trigger("2026-12-09T10:00:00+00:00"),
            hook_trigger("2026-12-09T10:01:00+00:00"),
            hook_recovery("2026-12-09T10:02:00+00:00"),
            cli_trigger("2026-12-09T10:03:00+00:00"),
            hook_trigger("2026-12-09T10:04:00+00:00"),
            cli_trigger("2026-12-09T10:05:00+00:00"),
            "not json",
            cli_trigger("2026-12-09T10:06:00+00:00", batch=None),
        ],
    )

    payload = collect_fmea(tmp_path)

    assert payload["journal"] == {"path": JOURNAL, "state": "present", "lines": 8}
    rows = cast(list[dict[str, object]], payload["triggers"])
    assert [
        (str(row["at"])[11:16], row["source"], row["attempt"], row["outcome"])
        for row in rows
    ] == [
        ("10:06", "coordinator", 3, "stopped"),
        ("10:05", "coordinator", 2, "stopped"),
        ("10:04", "hook", 1, "open"),
        ("10:03", "coordinator", 1, "stopped"),
        ("10:01", "hook", 2, "recovered"),
        ("10:00", "hook", 1, "recovered"),
    ]
    assert rows[0] == {
        "at": "2026-12-09T10:06:00+00:00",
        "source": "coordinator",
        "origin": "batch approve",
        "fmea_id": CLI_GUID,
        "title": "coordinator-repo-is-linked-worktree",
        "reason_code": None,
        "code": "CoordinatorError",
        "attempt": 3,
        "budget": 2,
        "outcome": "stopped",
        "batch": None,
        "dispatch": None,
    }
    hook = rows[2]
    assert (hook["origin"], hook["title"], hook["reason_code"], hook["code"]) == (
        "check-branch-name",
        "hook-branch-name",
        "branch-name",
        None,
    )


def test_triggers_read_the_rotated_generation_first_and_keep_the_newest(
    tmp_path: Path,
) -> None:
    older = [
        hook_trigger(f"2026-12-08T10:{minute:02d}:00+00:00") for minute in range(30)
    ]
    newer = [
        hook_trigger(f"2026-12-09T10:{minute:02d}:00+00:00") for minute in range(30)
    ]
    write_journal(tmp_path, newer, rotated=older)

    payload = collect_fmea(tmp_path)

    rows = cast(list[dict[str, object]], payload["triggers"])
    assert len(rows) == 50
    assert rows[0]["at"] == "2026-12-09T10:29:00+00:00"
    assert rows[0]["attempt"] == 60
    assert cast(dict[str, object], payload["journal"])["lines"] == 60


def test_a_worktree_reads_the_journal_of_its_main_checkout(tmp_path: Path) -> None:
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "w").mkdir(parents=True)
    (main / ".git" / "worktrees" / "w" / "commondir").write_text(
        "../..\n", encoding="utf-8"
    )
    worktree = tmp_path / "w"
    worktree.mkdir()
    (worktree / ".git").write_text(
        f"gitdir: {main / '.git' / 'worktrees' / 'w'}\n", encoding="utf-8"
    )
    write_journal(main, [hook_trigger("2026-12-09T10:00:00+00:00")])

    payload = collect_fmea(worktree)

    assert len(cast(list[object], payload["triggers"])) == 1


def test_a_stop_without_fmea_is_a_stopped_row_apart_from_the_fmea_streaks(
    tmp_path: Path,
) -> None:
    write_journal(
        tmp_path,
        [
            hook_trigger("2026-12-09T10:00:00+00:00"),
            cli_stop("2026-12-09T10:01:00+00:00"),
            cli_stop("2026-12-09T10:02:00+00:00", source=None),
            hook_trigger("2026-12-09T10:03:00+00:00"),
        ],
    )

    payload = collect_fmea(tmp_path)

    rows = cast(list[dict[str, object]], payload["triggers"])
    assert [(row["source"], row["attempt"], row["outcome"]) for row in rows] == [
        ("hook", 2, "open"),
        ("harness", 1, "stopped"),
        ("hook", 1, "open"),
    ]
    assert rows[1] == {
        "at": "2026-12-09T10:01:00+00:00",
        "source": "harness",
        "origin": "doctor",
        "fmea_id": None,
        "title": None,
        "reason_code": None,
        "code": "HarnessError",
        "attempt": 1,
        "budget": 2,
        "outcome": "stopped",
        "batch": None,
        "dispatch": "d-7",
    }
