"""The `batch.commits` reply of «Ход работы»: the commits of a batch branch over its integration
base read with local Git in the batch worktree, each with the role whose report recorded it, its
files with A/M/D and +/− and the HEAD mark, the uncommitted files and the publication state. Read
on every request; nothing is written or fetched."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import cast

import pytest

from harness.console.backend import composition
from harness.console.backend.api.protocol.screens import respond
from harness.console.backend.api.schemas import REPLIES, PagedReply
from harness.console.backend.infrastructure.batch_git import (
    RangeCache,
    read_batch_commits,
    read_dispatch_commits,
    run_git,
)
from harness.console.kernel.batch_commits import attribute_roles, commit_checks
from harness.console.kernel.protocol import MESSAGE_LIMIT

BATCH = "batch-1"
HOOK = (
    Path(__file__).resolve().parents[2]
    / "harness"
    / "project"
    / "hooks"
    / "qa-gate-state.py"
)
PATTERN = "^feature/issue-[0-9]+-.+"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(cwd: Path, message: str) -> str:
    _git(cwd, "add", "-A")
    _git(
        cwd, "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "-m", message
    )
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
                {
                    "dispatch_id": "d-arch",
                    "role": "architect",
                    "state": "reported",
                    "report": "reports/d-arch.json",
                },
                {
                    "dispatch_id": "d-dev",
                    "role": "developer",
                    "state": "reported",
                    "report": "reports/d-dev.json",
                },
                {
                    "dispatch_id": "d-dev2",
                    "role": "developer",
                    "state": "reported",
                    "report": "reports/d-dev2.json",
                },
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
            {
                "dispatch_id": dispatch_id,
                "role": role,
                "purpose": "work",
                "snapshot_commit": snapshot,
                "state": "approved",
            },
        )
    _record(
        state, "reports/d-arch.json", {"dispatch_id": "d-arch", "role": "architect"}
    )
    # The first developer report maps its commit; the second one only names its head.
    _record(
        state,
        "reports/d-dev.json",
        {
            "dispatch_id": "d-dev",
            "role": "developer",
            "commit_sha": first,
            "commit_map": [{"commit_sha": first, "plan_entry_id": "c1"}],
        },
    )
    _record(
        state,
        "reports/d-dev2.json",
        {"dispatch_id": "d-dev2", "role": "developer", "commit_sha": second},
    )
    return (
        repo,
        worktree,
        {"base": base, "first": first, "second": second, "third": third},
    )


def _checks(
    state: str,
    evidence: str | None,
    *,
    tests: str = "unknown",
    tests_evidence: str | None = None,
    branch: str = "passed",
    branch_evidence: str | None = PATTERN,
) -> list[dict[str, object]]:
    return [
        {"id": "tests_before_commit", "state": tests, "evidence": tests_evidence},
        {"id": "no_attribution", "state": state, "evidence": evidence},
        {"id": "branch_pattern", "state": branch, "evidence": branch_evidence},
    ]


def test_each_commit_carries_its_tests_attribution_and_branch_checks() -> None:
    commits = [{"sha": sha} for sha in ("c4" * 20, "c3" * 20, "c2" * 20, "c1" * 20)]
    logged = {
        "c4" * 20: (
            "t4",
            "feat: four\n\nCo-Authored-By: Claude <noreply@anthropic.com>\n",
        ),
        "c3" * 20: ("t1", "fix: three, the same tree as one\n"),
        "c2" * 20: ("t2", "feat: two\n\nCo-Authored-By: Ann <ann@example.com>\n"),
        "c1" * 20: ("t1", "test: one\n"),
    }
    reported = [
        ("c1c1c1c", "d-a", True),
        ("c2" * 20, "d-b", False),
        ("ffff", "d-c", True),
    ]
    passes = [("t2", "qa-gate record 2026-12-09T10:00:00+00:00")]

    found = commit_checks(
        commits, logged, "feature/issue-1-x", PATTERN, reported, passes
    )

    assert found == {
        "c4" * 20: _checks("failed", "Co-Authored-By: Claude"),
        "c3" * 20: _checks("passed", None, tests="passed", tests_evidence="report d-a"),
        # A recorded pass of the tree outweighs a report that failed for it.
        "c2" * 20: _checks(
            "passed",
            None,
            tests="passed",
            tests_evidence="qa-gate record 2026-12-09T10:00:00+00:00",
        ),
        "c1" * 20: _checks("passed", None, tests="passed", tests_evidence="report d-a"),
    }
    failed = commit_checks(
        commits[2:3], logged, "feature/issue-1-x", PATTERN, reported, []
    )
    assert failed["c2" * 20][0] == {
        "id": "tests_before_commit",
        "state": "failed",
        "evidence": "report d-b",
    }


@pytest.mark.parametrize(
    ("branch", "pattern", "state", "evidence"),
    [
        ("feature/issue-1-x", PATTERN, "passed", PATTERN),
        ("fix-1", PATTERN, "failed", PATTERN),
        (None, PATTERN, "unknown", None),
        ("feature/issue-1-x", None, "unknown", None),
        ("feature/issue-1-x", "([", "unknown", None),
    ],
)
def test_the_branch_check_matches_the_whole_name_against_the_project_pattern(
    branch: str | None, pattern: str | None, state: str, evidence: str | None
) -> None:
    found = commit_checks(
        [{"sha": "a" * 40}], {"a" * 40: ("t", "m\n")}, branch, pattern, [], []
    )

    assert found["a" * 40][2] == {
        "id": "branch_pattern",
        "state": state,
        "evidence": evidence,
    }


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
def test_the_commits_of_the_worktree_carry_roles_files_and_the_head(
    tmp_path: Path,
) -> None:
    repo, worktree, shas = _project(tmp_path)
    before = _git(worktree, "status", "--porcelain")

    payload = read_batch_commits(repo, BATCH)

    assert payload is not None
    assert _git(worktree, "status", "--porcelain") == before
    assert {
        key: payload[key] for key in ("batch_id", "ticket", "branch", "integration_ref")
    } == {
        "batch_id": BATCH,
        "ticket": "#1",
        "branch": "feature/issue-1-x",
        "integration_ref": "main",
    }
    assert payload["base"] == shas["base"]
    assert payload["source"] == "worktree" and payload["worktree"] == str(worktree)
    assert payload["head"] == shas["third"] and payload["error"] is None
    commits = cast(list[dict[str, object]], payload["commits"])
    assert [commit["sha"] for commit in commits] == [
        shas["third"],
        shas["second"],
        shas["first"],
    ]
    assert [commit["subject"] for commit in commits] == [
        "fix: third",
        "feat: second",
        "test: first",
    ]
    assert [commit["head"] for commit in commits] == [True, False, False]
    assert [
        (commit["role"], commit["dispatch_id"], commit["role_source"])
        for commit in commits
    ] == [
        (None, None, None),
        ("developer", "d-dev2", "report_head"),
        ("developer", "d-dev", "commit_map"),
    ]
    assert commits[1]["files"] == [
        {"status": "D", "path": "gone.txt", "added": 0, "deleted": 1},
        {"status": "M", "path": "keep.txt", "added": 2, "deleted": 1},
    ]
    assert commits[2]["files"] == [
        {"status": "A", "path": "new.py", "added": 2, "deleted": 0}
    ]
    assert isinstance(commits[0]["authored_at"], str)
    assert payload["commits_truncated"] is False
    assert payload["uncommitted"] == [
        {"status": "M", "path": "keep.txt", "added": 0, "deleted": 2},
        {"status": "?", "path": "scratch.md", "added": None, "deleted": None},
    ]
    assert payload["publication"] == {
        "state": "local",
        "dispatch_id": None,
        "published_sha": None,
        "remote_tip": None,
    }
    assert payload["dispatches"] == [
        {
            "dispatch_id": "d-arch",
            "role": "architect",
            "purpose": "work",
            "state": "reported",
            "snapshot_commit": shas["base"],
            "commits": 0,
        },
        {
            "dispatch_id": "d-dev",
            "role": "developer",
            "purpose": "work",
            "state": "reported",
            "snapshot_commit": shas["base"],
            "commits": 1,
        },
        {
            "dispatch_id": "d-dev2",
            "role": "developer",
            "purpose": "work",
            "state": "reported",
            "snapshot_commit": shas["second"],
            "commits": 1,
        },
        {
            "dispatch_id": "d-review",
            "role": "code-review",
            "purpose": "work",
            "state": "working",
            "snapshot_commit": shas["second"],
            "commits": 0,
        },
    ]


def _qa_gate_record(checkout: Path, project: Path) -> None:
    """Run the hook /qa-gate runs after every QA command passed in `checkout`."""
    subprocess.run(
        [sys.executable, str(HOOK), "record"],
        cwd=checkout,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
        input="",
        capture_output=True,
        text=True,
        check=True,
    )


@pytest.mark.real_process
def test_the_checks_of_a_commit_come_from_reports_qa_gate_passes_and_its_message(
    tmp_path: Path,
) -> None:
    repo, worktree, shas = _project(tmp_path)
    (repo / ".harness/project.json").write_text(json.dumps({"branch_pattern": PATTERN}))
    (repo / ".harness/.sandboxes").mkdir(parents=True)
    # The qa-gate marker lives in the checkout, ignored as in a real project.
    (repo / ".git/info/exclude").write_text(".claude/\n")
    state = repo / ".harness/orchestration/state"
    check = {"command": "make test", "evidence": "summary"}
    _record(
        state,
        "reports/d-dev.json",
        {
            "dispatch_id": "d-dev",
            "role": "developer",
            "outcome": "completed",
            "commit_sha": shas["first"][:12],
            "commit_map": [{"commit_sha": shas["first"], "plan_entry_id": "c1"}],
            "checks_run": [{**check, "result": "pass"}],
        },
    )
    _record(
        state,
        "reports/d-dev2.json",
        {
            "dispatch_id": "d-dev2",
            "role": "developer",
            "outcome": "completed",
            "commit_sha": shas["second"],
            "checks_run": [{**check, "result": "fail"}],
        },
    )
    # The tests pass on the uncommitted work, and the commit is made from exactly that work.
    _qa_gate_record(worktree, repo)
    fourth = _commit(
        worktree, "feat: fourth\n\nCo-Authored-By: Claude <noreply@anthropic.com>"
    )

    payload = read_batch_commits(repo, BATCH)

    assert payload is not None
    commits = {
        str(commit["sha"]): {str(item["id"]): item for item in commit["checks"]}
        for commit in cast(list[dict[str, list[dict[str, object]]]], payload["commits"])
    }
    assert list(commits) == [fourth, shas["third"], shas["second"], shas["first"]]
    tests = {
        sha: (
            item["tests_before_commit"]["state"],
            item["tests_before_commit"]["evidence"],
        )
        for sha, item in commits.items()
    }
    assert tests[shas["first"]] == ("passed", "report d-dev")
    assert tests[shas["second"]] == ("failed", "report d-dev2")
    assert tests[shas["third"]] == ("unknown", None)
    assert tests[fourth][0] == "passed"
    assert str(tests[fourth][1]).startswith("qa-gate record ")
    assert {sha: item["no_attribution"]["state"] for sha, item in commits.items()} == {
        fourth: "failed",
        shas["third"]: "passed",
        shas["second"]: "passed",
        shas["first"]: "passed",
    }
    assert commits[fourth]["no_attribution"]["evidence"] == "Co-Authored-By: Claude"
    assert {item["branch_pattern"]["state"] for item in commits.values()} == {"passed"}


@pytest.mark.real_process
def test_the_checks_add_no_git_call_per_commit(tmp_path: Path) -> None:
    repo, _, _ = _project(tmp_path)
    calls: list[str] = []

    def counted(cwd: Path, argv: Sequence[str]) -> tuple[int, str] | None:
        calls.append(argv[0])
        return run_git(cwd, argv)

    payload = read_batch_commits(repo, BATCH, counted)

    assert payload is not None
    # Without a project config or a recorded pass every check that needs one is unknown.
    first = cast(list[dict[str, list[dict[str, object]]]], payload["commits"])[0]
    assert [(item["id"], item["state"]) for item in first["checks"]] == [
        ("tests_before_commit", "unknown"),
        ("no_attribution", "passed"),
        ("branch_pattern", "unknown"),
    ]
    assert sorted(calls) == [
        "diff",
        "log",
        "rev-parse",
        "rev-parse",
        "status",
        "worktree",
    ]


@pytest.mark.real_process
def test_the_roster_count_of_a_dispatch_equals_its_batch_commits_row(
    tmp_path: Path,
) -> None:
    repo, _, _ = _project(tmp_path)
    payload = read_batch_commits(repo, BATCH)
    assert payload is not None
    rows = cast(list[dict[str, object]], payload["dispatches"])

    counts = read_dispatch_commits(repo, BATCH, run_git, RangeCache(8))

    assert counts == {str(row["dispatch_id"]): row["commits"] for row in rows}
    assert counts == {"d-arch": 0, "d-dev": 1, "d-dev2": 1, "d-review": 0}
    assert read_dispatch_commits(repo, "batch-unknown", run_git, RangeCache(8)) is None


@pytest.mark.real_process
def test_the_roster_count_lists_a_range_once_per_head_and_reads_no_files_or_remote(
    tmp_path: Path,
) -> None:
    repo, _, _ = _project(tmp_path)
    calls: list[str] = []

    def counted(cwd: Path, argv: Sequence[str]) -> tuple[int, str] | None:
        calls.append(argv[0])
        return run_git(cwd, argv)

    cache = RangeCache(8)
    first = read_dispatch_commits(repo, BATCH, counted, cache)
    assert sorted(calls) == ["rev-list", "rev-parse", "worktree"]
    calls.clear()

    assert read_dispatch_commits(repo, BATCH, counted, cache) == first
    assert sorted(calls) == ["rev-parse", "worktree"]


@pytest.mark.real_process
def test_the_feed_counts_the_commits_of_a_batch_off_the_event_loop(
    tmp_path: Path,
) -> None:
    repo, _, _ = _project(tmp_path)
    count = composition.roster_commits(repo)

    assert asyncio.run(count(BATCH)) == {
        "d-arch": 0,
        "d-dev": 1,
        "d-dev2": 1,
        "d-review": 0,
    }


def test_an_unanswered_store_read_is_an_unavailable_ledger_for_the_feed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.console.backend.application.ports import WorkerLedgerUnavailable
    from harness.console.backend.infrastructure import batch_git

    def unanswered(repo: Path, paths: Sequence[str]) -> object:
        raise batch_git.LedgerUnavailable("runtime_unavailable: no socket")

    monkeypatch.setattr(batch_git, "read_records", unanswered)

    with pytest.raises(WorkerLedgerUnavailable):
        asyncio.run(composition.roster_commits(tmp_path)(BATCH))


@pytest.mark.real_process
def test_a_removed_worktree_directory_is_not_looked_up_in_the_worktree_list(
    tmp_path: Path,
) -> None:
    repo, worktree, _ = _project(tmp_path)
    _git(repo, "worktree", "remove", "--force", str(worktree))
    calls: list[str] = []

    def counted(cwd: Path, argv: Sequence[str]) -> tuple[int, str] | None:
        calls.append(argv[0])
        return run_git(cwd, argv)

    counts = read_dispatch_commits(repo, BATCH, counted, RangeCache(8))

    assert counts == {"d-arch": 0, "d-dev": 1, "d-dev2": 1, "d-review": 0}
    assert sorted(calls) == ["rev-list", "rev-parse"]


def test_the_range_cache_keeps_the_most_recently_used_ranges_up_to_its_size() -> None:
    cache = RangeCache(2)
    cache.put(("cwd", "b", "h1"), ("h1",))
    cache.put(("cwd", "b", "h2"), ("h2",))
    assert cache.get(("cwd", "b", "h1")) == ("h1",)
    cache.put(("cwd", "b", "h3"), ("h3",))

    assert cache.get(("cwd", "b", "h2")) is None
    assert cache.get(("cwd", "b", "h1")) == ("h1",)
    assert cache.get(("cwd", "b", "h3")) == ("h3",)


@pytest.mark.real_process
def test_a_publish_report_marks_the_branch_pushed(tmp_path: Path) -> None:
    repo, _, shas = _project(tmp_path)
    state = repo / ".harness/orchestration/state"
    batch = json.loads((state / f"batches/{BATCH}.json").read_text())
    batch["dispatches"].append(
        {
            "dispatch_id": "d-pub",
            "role": "developer",
            "state": "dispatched",
            "report": "reports/d-pub.json",
        }
    )
    _record(state, f"batches/{BATCH}.json", batch)
    _record(
        state,
        "dispatches/d-pub.json",
        {
            "dispatch_id": "d-pub",
            "role": "developer",
            "purpose": "publish",
            "snapshot_commit": shas["third"],
            "state": "dispatched",
        },
    )
    _record(
        state,
        "reports/d-pub.json",
        {
            "dispatch_id": "d-pub",
            "role": "developer",
            "outcome": "completed",
            "commit_sha": shas["third"],
        },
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
def test_a_removed_worktree_falls_back_to_the_branch_then_the_reported_head(
    tmp_path: Path,
) -> None:
    repo, worktree, shas = _project(tmp_path)
    _git(repo, "worktree", "remove", "--force", str(worktree))

    payload = read_batch_commits(repo, BATCH)

    assert payload is not None
    assert payload["source"] == "branch" and payload["uncommitted"] is None
    assert [
        commit["sha"] for commit in cast(list[dict[str, object]], payload["commits"])
    ] == [
        shas["third"],
        shas["second"],
        shas["first"],
    ]
    # Once the branch is deleted too, the newest head a report recorded is read.
    _git(repo, "branch", "-D", "feature/issue-1-x")

    merged = read_batch_commits(repo, BATCH)

    assert merged is not None
    assert (merged["source"], merged["head"]) == ("reported_head", shas["second"])
    assert [
        commit["sha"] for commit in cast(list[dict[str, object]], merged["commits"])
    ] == [
        shas["second"],
        shas["first"],
    ]


@pytest.mark.real_process
def test_the_reply_pages_the_commits_and_an_unknown_batch_is_not_found(
    tmp_path: Path,
) -> None:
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
