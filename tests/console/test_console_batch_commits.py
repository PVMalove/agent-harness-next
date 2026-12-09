"""The `batch.commits` reply of «Ход работы»: the commits of a batch branch over its integration
base read with local Git in the batch worktree, each with the role whose report recorded it, its
files with A/M/D and +/− and the HEAD mark, the uncommitted files and the publication state. Read
on every request; nothing is written or fetched."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import cast

import pytest

from harness.console.backend import composition
from harness.console.backend.api.protocol.screens import respond
from harness.console.backend.api.schemas import REPLIES, PagedReply
from harness.console.backend.infrastructure.batch_git import read_batch_commits
from harness.console.kernel.batch_commits import attribute_roles
from harness.console.kernel.protocol import MESSAGE_LIMIT

BATCH = "batch-1"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(cwd: Path, message: str) -> str:
    _git(cwd, "add", "-A")
    _git(cwd, "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "-m", message)
    return _git(cwd, "rev-parse", "HEAD")


def _record(state: Path, path: str, value: dict[str, object]) -> None:
    target = state / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value), encoding="utf-8")


def _project(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    """A repository with an integration base, an issue worktree with three commits on its
    branch, an uncommitted edit, and a file ledger that records two developer reports."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "keep.txt").write_text("one\ntwo\n")
    (repo / "gone.txt").write_text("bye\n")
    base = _commit(repo, "base")
    worktree = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "feature/issue-1-x", str(worktree), base)
    (worktree / "new.py").write_text("a = 1\nb = 2\n")
    first = _commit(worktree, "test: first")
    (worktree / "keep.txt").write_text("one\nTWO\nthree\n")
    (worktree / "gone.txt").unlink()
    second = _commit(worktree, "feat: second")
    (worktree / "new.py").write_text("a = 1\n")
    third = _commit(worktree, "fix: third")
    (worktree / "keep.txt").write_text("one\n")
    (worktree / "scratch.md").write_text("draft\n")
    state = repo / ".harness/orchestration/state"
    _record(
        state,
        f"batches/{BATCH}.json",
        {
            "batch_id": BATCH,
            "state": "active",
            "ticket": "#1",
            "branch": "feature/issue-1-x",
            "integration_ref": "main",
            "integration_base_commit": base,
            "worktree": str(worktree),
            "dispatches": [
                {"dispatch_id": "d-arch", "role": "architect", "state": "reported",
                 "report": "reports/d-arch.json"},
                {"dispatch_id": "d-dev", "role": "developer", "state": "reported",
                 "report": "reports/d-dev.json"},
                {"dispatch_id": "d-dev2", "role": "developer", "state": "reported",
                 "report": "reports/d-dev2.json"},
                {"dispatch_id": "d-review", "role": "code-review", "state": "working"},
            ],
        },
    )
    for dispatch_id, role, snapshot in (
        ("d-arch", "architect", base),
        ("d-dev", "developer", base),
        ("d-dev2", "developer", second),
        ("d-review", "code-review", second),
    ):
        _record(
            state,
            f"dispatches/{dispatch_id}.json",
            {"dispatch_id": dispatch_id, "role": role, "purpose": "work",
             "snapshot_commit": snapshot, "state": "approved"},
        )
    _record(state, "reports/d-arch.json", {"dispatch_id": "d-arch", "role": "architect"})
    # The first developer report maps its commit; the second one only names its head.
    _record(
        state,
        "reports/d-dev.json",
        {"dispatch_id": "d-dev", "role": "developer", "commit_sha": first,
         "commit_map": [{"commit_sha": first, "plan_entry_id": "c1"}]},
    )
    _record(
        state,
        "reports/d-dev2.json",
        {"dispatch_id": "d-dev2", "role": "developer", "commit_sha": second},
    )
    return repo, worktree, {"base": base, "first": first, "second": second, "third": third}


def test_role_attribution_prefers_the_commit_map_then_the_reported_head() -> None:
    commits = ["c1", "c2", "c3", "c4"]  # oldest first
    reports = [
        ("d-a", "developer", "c1", ("c1",)),
        ("d-b", "rebaser", "c3", ()),
        ("d-c", "developer", "zz", ("zz",)),
    ]

    assert attribute_roles(commits, reports) == {
        "c1": ("developer", "d-a", "commit_map"),
        "c2": ("rebaser", "d-b", "report_head"),
        "c3": ("rebaser", "d-b", "report_head"),
    }


@pytest.mark.real_process
def test_the_commits_of_the_worktree_carry_roles_files_and_the_head(tmp_path: Path) -> None:
    repo, worktree, shas = _project(tmp_path)
    before = _git(worktree, "status", "--porcelain")

    payload = read_batch_commits(repo, BATCH)

    assert payload is not None
    assert _git(worktree, "status", "--porcelain") == before
    assert {key: payload[key] for key in ("batch_id", "ticket", "branch", "integration_ref")} == {
        "batch_id": BATCH, "ticket": "#1", "branch": "feature/issue-1-x", "integration_ref": "main",
    }
    assert payload["base"] == shas["base"]
    assert payload["source"] == "worktree" and payload["worktree"] == str(worktree)
    assert payload["head"] == shas["third"] and payload["error"] is None
    commits = cast(list[dict[str, object]], payload["commits"])
    assert [commit["sha"] for commit in commits] == [shas["third"], shas["second"], shas["first"]]
    assert [commit["subject"] for commit in commits] == ["fix: third", "feat: second", "test: first"]
    assert [commit["head"] for commit in commits] == [True, False, False]
    assert [(commit["role"], commit["dispatch_id"], commit["role_source"]) for commit in commits] == [
        (None, None, None),
        ("developer", "d-dev2", "report_head"),
        ("developer", "d-dev", "commit_map"),
    ]
    assert commits[1]["files"] == [
        {"status": "D", "path": "gone.txt", "added": 0, "deleted": 1},
        {"status": "M", "path": "keep.txt", "added": 2, "deleted": 1},
    ]
    assert commits[2]["files"] == [{"status": "A", "path": "new.py", "added": 2, "deleted": 0}]
    assert isinstance(commits[0]["authored_at"], str)
    assert payload["commits_truncated"] is False
    assert payload["uncommitted"] == [
        {"status": "M", "path": "keep.txt", "added": 0, "deleted": 2},
        {"status": "?", "path": "scratch.md", "added": None, "deleted": None},
    ]
    assert payload["publication"] == {
        "state": "local", "dispatch_id": None, "published_sha": None, "remote_tip": None,
    }
    assert payload["dispatches"] == [
        {"dispatch_id": "d-arch", "role": "architect", "purpose": "work", "state": "reported",
         "snapshot_commit": shas["base"], "commits": 0},
        {"dispatch_id": "d-dev", "role": "developer", "purpose": "work", "state": "reported",
         "snapshot_commit": shas["base"], "commits": 1},
        {"dispatch_id": "d-dev2", "role": "developer", "purpose": "work", "state": "reported",
         "snapshot_commit": shas["second"], "commits": 1},
        {"dispatch_id": "d-review", "role": "code-review", "purpose": "work", "state": "working",
         "snapshot_commit": shas["second"], "commits": 0},
    ]


@pytest.mark.real_process
def test_a_publish_report_marks_the_branch_pushed(tmp_path: Path) -> None:
    repo, _, shas = _project(tmp_path)
    state = repo / ".harness/orchestration/state"
    batch = json.loads((state / f"batches/{BATCH}.json").read_text())
    batch["dispatches"].append(
        {"dispatch_id": "d-pub", "role": "developer", "state": "dispatched",
         "report": "reports/d-pub.json"}
    )
    _record(state, f"batches/{BATCH}.json", batch)
    _record(
        state,
        "dispatches/d-pub.json",
        {"dispatch_id": "d-pub", "role": "developer", "purpose": "publish",
         "snapshot_commit": shas["third"], "state": "dispatched"},
    )
    _record(
        state,
        "reports/d-pub.json",
        {"dispatch_id": "d-pub", "role": "developer", "outcome": "completed",
         "commit_sha": shas["third"]},
    )
    _git(repo, "update-ref", "refs/remotes/origin/feature/issue-1-x", shas["third"])

    payload = read_batch_commits(repo, BATCH)

    assert payload is not None
    assert payload["publication"] == {
        "state": "pushed",
        "dispatch_id": "d-pub",
        "published_sha": shas["third"],
        "remote_tip": shas["third"],
    }
    commits = cast(list[dict[str, object]], payload["commits"])
    # A publish dispatch pushes the candidate; it never authors a commit.
    assert commits[0]["role"] is None


@pytest.mark.real_process
def test_a_removed_worktree_falls_back_to_the_branch_then_the_reported_head(tmp_path: Path) -> None:
    repo, worktree, shas = _project(tmp_path)
    _git(repo, "worktree", "remove", "--force", str(worktree))

    payload = read_batch_commits(repo, BATCH)

    assert payload is not None
    assert payload["source"] == "branch" and payload["uncommitted"] is None
    assert [commit["sha"] for commit in cast(list[dict[str, object]], payload["commits"])] == [
        shas["third"], shas["second"], shas["first"],
    ]
    # Once the branch is deleted too, the newest head a report recorded is read.
    _git(repo, "branch", "-D", "feature/issue-1-x")

    merged = read_batch_commits(repo, BATCH)

    assert merged is not None
    assert (merged["source"], merged["head"]) == ("reported_head", shas["second"])
    assert [commit["sha"] for commit in cast(list[dict[str, object]], merged["commits"])] == [
        shas["second"], shas["first"],
    ]


@pytest.mark.real_process
def test_the_reply_pages_the_commits_and_an_unknown_batch_is_not_found(tmp_path: Path) -> None:
    repo, _, _ = _project(tmp_path)
    service = composition.screen_service(repo)

    async def ask(request: dict[str, object]) -> dict[str, object]:
        raw = await respond(json.dumps({"id": 3, **request}), service)
        assert len(raw.encode("utf-8")) < MESSAGE_LIMIT
        return cast(dict[str, object], json.loads(raw))

    reply = asyncio.run(ask({"type": "batch.commits", "batch": BATCH}))
    missing = asyncio.run(ask({"type": "batch.commits", "batch": "batch-2"}))
    malformed = asyncio.run(ask({"type": "batch.commits", "batch": "../x"}))
    forced = asyncio.run(ask({"type": "batch.commits", "batch": BATCH, "force": True}))

    assert isinstance(REPLIES.validate_python(reply), PagedReply)
    assert "cached" not in reply
    assert reply["done"] is True
    assert len(json.loads(cast(str, reply["text"]))["commits"]) == 3
    assert cast(dict[str, object], missing["error"])["code"] == "not_found"
    assert cast(dict[str, object], malformed["error"])["code"] == "not_found"
    assert cast(dict[str, object], forced["error"])["code"] == "bad_request"
