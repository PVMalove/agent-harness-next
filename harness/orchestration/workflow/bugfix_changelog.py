"""The changelog stage of a bugfix batch (#1542, R9; ADR 0052, section 4): ``batch changelog``.

The stage writes the ``patch``/``Fixed`` changelog fragment of the ticket and commits only that
file on top of the reviewed candidate, before QA. The fragment commit is a carried candidate, as
a rebase is (issue #1010): ``bugfix_changelogs`` links it to the reviewed candidate, and the
accepted review of that candidate covers it. ``CHANGELOG.md`` and the version files never change
here; only a release changes them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from harness.orchestration.core import utils
from harness.orchestration.core.git_utils import _git
from harness.orchestration.core.utils import CoordinatorError, JsonObject, _repo
from harness.orchestration.ledger.ledger_ops import (
    _ledger_lock,
    _load_batch,
    _state_root,
)
from harness.orchestration.ledger.lifecycle import LifecycleLedger
from harness.orchestration.ledger.recovery_chain import active_dispatches
from harness.orchestration.worktree_lifecycle import (
    commit_worktree,
    require_committable_worktree,
)
from harness.orchestration.workflow import rebase
from harness.orchestration.workflow.bugfix import move_stage_locked
from harness.orchestration.workflow.history import _latest_developer_candidate
from harness.release.config import ReleaseConfig, parse_release
from harness.release.fragments import FragmentError, parse_fragment, write_fragment
from harness.release.pull_request import ChangedFile, check_pull_request
from harness.release.versions import ReleaseError, resolve_version_files

BUMP = "patch"
CATEGORY = "Fixed"
COMMIT_TITLE = "docs: фрагмент changelog исправления"
ENTRY_REMEDY = (
    "write the entry by the Technical Russian 'Changelog entries' rule, ending with (#<ticket>), "
    "and pass it as --entry-file"
)
# The dispatch entries that are closed: a later stage may start beside them.
_CLOSED_STATES = frozenset({"cancelled", "abandoned"})


def _ticket_number(batch: JsonObject) -> int:
    ticket = str(batch.get("ticket", "")).removeprefix("#")
    if not ticket.isdigit() or int(ticket) < 1:
        raise CoordinatorError(
            f"the changelog fragment needs a numbered ticket; the batch has {batch.get('ticket')!r}",
            remedy="run the bugfix route for a tracker ticket #<n>",
        )
    return int(ticket)


def _release_config(repo: Path) -> ReleaseConfig:
    try:
        project = json.loads(
            (repo / ".harness" / "project.json").read_text(encoding="utf-8")
        )
        if not isinstance(project, dict):
            raise ValueError("project.json must hold an object")
        return parse_release(project)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise CoordinatorError(
            f"cannot read the release settings of .harness/project.json: {exc}",
            remedy="fix the release object of .harness/project.json and run `harness health`",
        ) from exc


def _require_stage(batch: JsonObject) -> None:
    if batch.get("bugfix_stage") != "changelog":
        raise CoordinatorError(
            f"batch {batch['batch_id']} is not at the bugfix stage 'changelog' "
            f"(stage: {batch.get('bugfix_stage')!r})",
            remedy="run batch changelog after the accepted code review of a bugfix batch",
        )
    if batch.get("state") != "awaiting-approval":
        raise CoordinatorError(
            f"batch {batch['batch_id']} is {batch.get('state')!r}, not awaiting-approval",
            remedy="resume or decide the batch before its changelog stage",
        )
    open_dispatches = [
        str(item["dispatch_id"])
        for item in active_dispatches(batch)
        if item.get("decision") is None and item.get("state") not in _CLOSED_STATES
    ]
    if open_dispatches:
        raise CoordinatorError(
            f"batch {batch['batch_id']} has open dispatches: {', '.join(open_dispatches)}",
            remedy="decide or cancel the open dispatches before the changelog stage",
        )


def _changed(
    worktree: Path, base: str, head: str, paths: set[str], fragments: str
) -> list[ChangedFile]:
    """The ``base..head`` diff entries, with their texts for the changelog, versions and fragments."""
    changes: list[ChangedFile] = []
    listing = _git(worktree, "diff", "--name-status", "--no-renames", base, head)
    for line in listing.splitlines():
        status, _, path = line.partition("\t")
        status = status[:1]
        if path not in paths and not path.startswith(f"{fragments}/"):
            changes.append(ChangedFile(path=path, status=status))
            continue
        before = _git(worktree, "show", f"{base}:{path}") if status != "A" else None
        after = _git(worktree, "show", f"{head}:{path}") if status != "D" else None
        changes.append(
            ChangedFile(path=path, status=status, before=before, after=after)
        )
    return changes


def _require_release_files_unchanged(
    worktree: Path, base: str, reviewed: str, config: ReleaseConfig
) -> None:
    """Stop on an ambiguous version, or on a candidate that edits the changelog or a version."""
    try:
        version_files = resolve_version_files(worktree, config).files
    except ReleaseError as exc:
        raise CoordinatorError(
            f"the version of the project is not unambiguous: {exc}",
            remedy="name the version files in release.version_files of .harness/project.json, "
            "with one common version, and run batch changelog again",
        ) from exc
    diff = _changed(
        worktree,
        base,
        reviewed,
        {config.changelog, *version_files},
        config.fragments_dir,
    )
    no_fragment = f"{config.fragments_dir}: no changelog fragment"
    reasons = [
        reason
        for reason in check_pull_request(
            diff, False, version_files=version_files, config=config
        )
        if not reason.startswith(no_fragment)
    ]
    if reasons:
        raise CoordinatorError(
            "the reviewed candidate breaks the changelog rule: " + "; ".join(reasons),
            remedy="a human rewinds the batch to the developer (`batch decide --decision retry`) "
            "to drop the changelog or version edit",
        )


def _entry_text(args: argparse.Namespace, fragment: Path, issue: int) -> str:
    entry_file = getattr(args, "entry_file", None)
    if entry_file is not None:
        try:
            text = Path(entry_file).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as exc:
            raise CoordinatorError(
                f"--entry-file {entry_file} is not a readable UTF-8 file: {exc}",
                remedy=ENTRY_REMEDY,
            ) from exc
    elif fragment.is_file():
        try:
            text = parse_fragment(
                fragment.read_text(encoding="utf-8"), fragment.name
            ).text
        except (OSError, UnicodeDecodeError, FragmentError) as exc:
            raise CoordinatorError(
                f"the fragment {fragment.name} of the candidate is unreadable: {exc}",
                remedy=ENTRY_REMEDY,
            ) from exc
    else:
        raise CoordinatorError(
            f"the candidate has no changelog fragment {fragment.name} and no --entry-file",
            remedy=ENTRY_REMEDY,
        )
    if not text.endswith(f"(#{issue})"):
        raise CoordinatorError(
            f"the changelog entry must end with (#{issue})", remedy=ENTRY_REMEDY
        )
    return text


def _commit(repo: Path, worktree: Path, path: str) -> str:
    if require_committable_worktree(repo, str(worktree)) == "runtime":
        commit_worktree(
            argparse.Namespace(
                repo=str(repo),
                path=str(worktree),
                message=COMMIT_TITLE,
                message_file=None,
                pathspec=[path],
            )
        )
    else:
        _git(worktree, "add", "--", path)
        _git(worktree, "commit", "-m", COMMIT_TITLE, "--", path)
    return _git(worktree, "rev-parse", "HEAD")


def record_changelog(args: argparse.Namespace) -> JsonObject:
    """``batch changelog``: write and commit the ``patch``/``Fixed`` fragment of the bugfix batch
    at the stage ``changelog``, link it to the reviewed candidate and move the stage to ``qa``.

    A fragment equal byte for byte to the one the reviewed candidate holds needs no commit."""
    repo = _repo(args)
    root = _state_root(args, repo)
    config = _release_config(repo)
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        batch = _load_batch(root, args.batch)
        _require_stage(batch)
        issue = _ticket_number(batch)
        reviewed = _latest_developer_candidate(repo, root, batch)
        worktree = Path(str(batch["worktree"]))
        head = _git(worktree, "rev-parse", "HEAD")
        if head != reviewed or _git(worktree, "status", "--porcelain"):
            raise CoordinatorError(
                f"the worktree {worktree} must be clean at the reviewed candidate {reviewed} "
                f"(HEAD: {head})",
                remedy="restore the worktree to the reviewed candidate without losing work, "
                "then run batch changelog again",
            )
        base = rebase.batch_base(repo, batch) or str(batch["base_commit"])
        _require_release_files_unchanged(worktree, base, reviewed, config)
        relative = f"{config.fragments_dir}/{issue}.md"
        fragment = worktree / relative
        text = _entry_text(args, fragment, issue)
        before = fragment.read_bytes() if fragment.is_file() else None
        try:
            write_fragment(worktree / config.fragments_dir, issue, BUMP, CATEGORY, text)
        except FragmentError as exc:
            raise CoordinatorError(
                f"the changelog entry is invalid: {exc}", remedy=ENTRY_REMEDY
            ) from exc
        written = fragment.read_bytes()
        candidate = reviewed if written == before else _commit(repo, worktree, relative)
        batch.setdefault("bugfix_changelogs", []).append(
            {
                "reviewed_candidate": reviewed,
                "candidate": candidate,
                "fragment": relative,
                "fragment_sha256": hashlib.sha256(written).hexdigest(),
                "recorded_at": utils._now(),
            }
        )
        move_stage_locked(ledger, batch, "qa", approver=None, reason=None)
    return {
        "batch_id": batch["batch_id"],
        "bugfix_stage": batch["bugfix_stage"],
        "candidate": candidate,
        "committed": candidate != reviewed,
        "fragment": relative,
        "reviewed_candidate": reviewed,
    }
