"""Integration accounting after a terminal publish (issue #532).

A completed batch is history: it is never reopened and its reports are never rewritten.  This
module records, next to that history, the link a later integration step needs -- ticket, issue
branch, source batch, published candidate SHA and the integration (target) SHA the candidate was
checked against -- as an immutable ``IntegrationRecord``.  Every operation here only reads the
batch, plan, dispatch and report records and writes records under ``reports/integration*``, so
repeating one neither loses nor duplicates registered work.

Whether the recorded pair is still the current one is an observation, never a decision: the
integration ref moving makes the record ``stale``, which asks for a new check of the new pair and
never lets old QA stand in for it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple, Protocol

from harness.errors import INTERNAL_INVARIANT_REMEDY
from harness.fmea.ids import FmeaId
from harness.health.project_tracker import resolve_project_tracker
from harness.orchestration import acceptance_commands
from harness.orchestration.core import ci_source
from harness.orchestration.core import utils
from harness.orchestration.core.config import _config, _reject_sensitive
from harness.orchestration.core.constants import (
    ACCEPTED_DECISIONS,
    INTEGRATION_CI_COLLECTED,
    INTEGRATION_CI_COLLECTED_FAILURE,
    INTEGRATION_EVIDENCE_KINDS,
    INTEGRATION_EVIDENCE_RESULTS,
    INTEGRATION_RECORD_ID_PATTERN,
    INTEGRATION_REFERENCE_MAX_CHARS,
    INTEGRATION_SHA_PATTERN,
    INTEGRATION_SOURCE_BRANCH,
    INTEGRATION_SOURCE_PUBLISH,
    EvidenceVerification,
    IntegrationCheckResult,
    IntegrationTargetState,
    ReleaseGateRefusal,
    batch_writer_role,
)
from harness.orchestration.core.git_utils import (
    _candidate_commit,
    _git,
    _remote_branch_tip,
)
from harness.orchestration.core import state_view
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _canonical,
    _non_empty,
    _repo,
    _safe_id,
)
from harness.orchestration.core.workspace import (
    _integration_ref,
    _required_base_branch,
)
from harness.orchestration.ledger.ledger_ops import (
    read_state_record,
    _ledger_lock,
    _load_batch,
    _load_dispatch,
    _records_root,
    _state_root,
    _write_record,
)
from harness.orchestration.ledger.lifecycle import (
    IntegrationEvidenceRecord,
    IntegrationRecord,
    LifecycleLedger,
)
from harness.orchestration.core.logging_context import log_guard_event
from harness.orchestration.workflow import history, integration_pairs, release_gate

INTEGRATION_RECORD_CONTRACT = 1
INTEGRATION_BRANCH_PREFIX = "integration/"
_SOURCE_CONTEXT = "harness.orchestration.workflow.integration"
logger = logging.getLogger(__name__)


class HeadShaDriftError(CoordinatorError):
    """Raised by a merge adapter when the tracker returns HTTP 409 for head SHA drift."""

    http_status = 409

    def __init__(
        self,
        message: str,
        *,
        remedy: str = "refresh the PR head SHA and re-verify before retrying the merge",
    ) -> None:
        super().__init__(message, remedy=remedy)


# The epic names its integration branch in its `## Integration Branch` section, on its `Branch:`
# line when it has one (/publish-epic).
_EPIC_SECTION = re.compile(r"^##\s+Integration Branch\s*$", re.MULTILINE)
_EPIC_BRANCH = re.compile(r"integration/[A-Za-z0-9._/-]*[A-Za-z0-9_-]")
# How the tracker CLI reads an issue body: executable, `-R` address and output arguments.
_TRACKER_ISSUE_CLI = {
    "github": ("gh", "{host}/{project}", ("--json", "body", "-q", ".body")),
    "gitlab": ("glab", "https://{host}/{project}", ("-F", "json")),
}
_TRACKER_TIMEOUT_SECONDS = 60
# A refreshed candidate is confirmed only by a passed CI or local-QA check of its own pair: resolver
# evidence records a conflict resolution, never the verification of the result.
_INTEGRATION_VERIFICATION_KINDS = ("ci", "local-qa")


def _satisfies(link: JsonObject, pair: JsonObject) -> bool:
    """A passed check of exactly this pair.  CI counts only when 'integration collect-ci' accepted
    it (issue #535): a CI result linked by hand stays unverified evidence."""
    if (
        _integration_result(link.get("result")) != IntegrationCheckResult.PASSED
        or link["candidate_sha"] != pair["candidate_sha"]
        or link["target_sha"] != pair["target_sha"]
    ):
        return False
    if link["kind"] == "ci":
        return link.get("verification") == INTEGRATION_CI_COLLECTED
    return bool(link["kind"] == "local-qa")


def _qa_replacement(
    links: list[JsonObject], pair: JsonObject, state: str
) -> JsonObject:
    """Whether collector-accepted CI stands in for a repeat of full local QA of the current pair.
    The original QA reports are never touched; this block only reports the replacement."""
    collected = [
        link
        for link in links
        if link["kind"] == "ci" and link.get("verification") == INTEGRATION_CI_COLLECTED
    ]
    current = [link for link in collected if _satisfies(link, pair)]
    if current and state == IntegrationTargetState.CURRENT:
        verified = current[-1]["collector"]
        return {
            "applies": True,
            "reason": None,
            "re_refresh_required": False,
            "evidence_id": current[-1]["evidence_id"],
            **{
                key: verified[key]
                for key in (
                    "source",
                    "repository",
                    "pull_request",
                    "candidate_sha",
                    "target_sha",
                    "merge_commit_sha",
                    "checks",
                )
            },
        }
    if current:
        reason = (
            "integration_moved"
            if state == IntegrationTargetState.STALE
            else "integration_unreadable"
        )
        verified = current[-1]["collector"]
        return {
            "applies": False,
            "reason": reason,
            "re_refresh_required": True,
            "evidence_id": current[-1]["evidence_id"],
            "candidate_sha": verified["candidate_sha"],
            "target_sha": verified["target_sha"],
            "merge_commit_sha": verified["merge_commit_sha"],
        }
    return {
        "applies": False,
        "reason": "no_collected_ci" if not collected else "pair_changed",
        "re_refresh_required": False,
    }


def _sha256(value: JsonObject) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def source_kind(record: JsonObject) -> str:
    """The source of ``record``: ``integration-branch`` or ``publish`` (a record without the
    field). The one place that tells the two kinds apart."""
    identity = record.get("identity") or {}
    return str(identity.get("source_kind") or INTEGRATION_SOURCE_PUBLISH)


def is_integration_branch(record: JsonObject) -> bool:
    """Whether ``record`` links an ``integration/*`` branch rather than a published ticket batch."""
    return source_kind(record) == INTEGRATION_SOURCE_BRANCH


def require_ticket_branch(record: JsonObject, command: str) -> None:
    """Refuse ``command``, which rewrites the branch of a published batch, for an integration-branch
    record: the harness never rewrites an ``integration/*`` branch."""
    if is_integration_branch(record):
        branch = record["identity"]["branch"]
        raise CoordinatorError(
            f"integration {command} rewrites a ticket branch, and record "
            f"{record['integration_record_id']} links the integration branch {branch!r}",
            remedy=f"update {branch} through a fix ticket based on it, then run 'integration "
            "prepare' for its new head: that records the new pair",
        )


def _text(args: argparse.Namespace, name: str) -> str:
    value = getattr(args, name, None)
    return value.strip() if _non_empty(value) else ""


def _verified_dispatch(root: Path, entry: JsonObject) -> JsonObject:
    """The dispatch brief of a batch entry, checked against the digest the batch recorded."""
    dispatch = _load_dispatch(root, entry["dispatch_id"])
    if entry.get("brief_sha256") != _sha256(dispatch):
        raise CoordinatorError(
            "dispatch record failed immutable brief integrity check",
            remedy="the dispatch record was modified after its brief integrity hash was recorded -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    return dispatch


def _accepted_publish(root: Path, batch: JsonObject) -> JsonObject | None:
    """The latest accepted publish of ``batch``: its entry, report and candidate, or ``None`` when
    the batch has never published."""
    writer_role = batch_writer_role(batch)
    for entry in reversed(batch.get("dispatches", [])):
        if entry.get("role") != writer_role or entry.get("state") != "reported":
            continue
        if (entry.get("decision") or {}).get("decision") not in ACCEPTED_DECISIONS:
            continue
        dispatch = _verified_dispatch(root, entry)
        if dispatch.get("purpose") != "publish":
            continue
        report = history._pending_report(root, batch, entry)
        # A conditional publish was proven by the remote tip when it was accepted.
        conditional = entry["decision"].get("decision") == "accept-conditional"
        if report.get("outcome") != "completed" and not conditional:
            continue
        candidate = dispatch.get("candidate_commit")
        if report.get("commit_sha") != candidate:
            raise CoordinatorError(
                "the accepted publish report does not name the candidate of its brief",
                remedy="the publish evidence is inconsistent -- "
                + INTERNAL_INVARIANT_REMEDY,
            )
        return {"entry": entry, "candidate": candidate}
    return None


def _select_source(
    root: Path, ticket: str, branch: str, requested: object, candidate: str | None
) -> tuple[JsonObject, JsonObject]:
    """The one terminal batch that published this ticket branch -- never a substitute for it."""
    batches = history._batches_for_ticket_branch(root, ticket, branch)
    if requested is not None:
        batch_id = _safe_id(requested, "batch")
        batches = [batch for batch in batches if batch.get("batch_id") == batch_id]
        if not batches:
            raise CoordinatorError(
                "requested batch does not match the ticket and issue branch",
                remedy="pass a --batch that belongs to this --ticket and --branch (see 'batch list')",
            )
    published = []
    for batch in batches:
        proof = (
            _accepted_publish(root, batch)
            if batch.get("state") == "completed"
            else None
        )
        if proof is not None:
            published.append((batch, proof))
    if not published:
        raise CoordinatorError(
            "no completed batch has an accepted publish for this ticket and issue branch",
            remedy="finish the publish dispatch and accept its report so the batch completes; "
            "integration prepare publishes nothing itself",
        )
    if candidate is not None:
        narrowed = [item for item in published if item[1]["candidate"] == candidate]
        if not narrowed:
            known = ", ".join(sorted({item[1]["candidate"] for item in published}))
            raise CoordinatorError(
                f"candidate {candidate} is not the published commit of this ticket branch ({known})",
                remedy="pass the candidate SHA from the accepted publish report, or omit --candidate-commit",
            )
        published = narrowed
    if len(published) > 1:
        ids = ", ".join(str(item[0]["batch_id"]) for item in published)
        raise CoordinatorError(
            f"several batches published this ticket branch ({ids}); no batch is chosen for you",
            remedy="pass --batch with the batch whose publish you are integrating",
        )
    return published[0]


@dataclass(frozen=True)
class _Request:
    """What ``integration prepare`` was asked to link."""

    ticket: str
    branch: str
    remote: str
    candidate: str | None
    batch: object
    target: str


class _Source(NamedTuple):
    """The record a source yields: its identity, its source facts and the QA selection its pair
    requires."""

    identity: JsonObject
    facts: JsonObject
    selection: str


def _ticket_branch_source(repo: Path, root: Path, request: _Request) -> _Source:
    """The identity, source facts and pair selection of a published ticket branch."""
    if request.target:
        raise CoordinatorError(
            "--target names the pull request target of an integration/* branch",
            remedy="omit --target: a ticket branch targets the integration ref its batch recorded",
        )
    ticket, branch = request.ticket, request.branch
    batch, publish = _select_source(
        root, ticket, branch, request.batch, request.candidate
    )
    target = batch.get("integration_base_commit")
    if not _non_empty(target):
        raise CoordinatorError(
            "the source batch recorded no integration base commit",
            remedy="this batch predates integration-base tracking; re-plan it to record one",
        )
    identity: JsonObject = {
        "ticket": ticket,
        "branch": branch,
        "source_batch_id": batch["batch_id"],
        "candidate_sha": publish["candidate"],
        "published_sha": publish["candidate"],
        "integration_ref": _integration_ref(repo, batch),
        "target_sha": target,
        "remote": request.remote,
    }
    facts = _source_facts(root, batch, publish, target)
    return _Source(identity, facts, release_gate.required_selection(repo, batch))


def epic_integration_branch(body: str) -> str | None:
    """The branch an epic body names in its `## Integration Branch` section: its `Branch:` line,
    else the first ``integration/*`` name of the section; ``None`` without one."""
    found = _EPIC_SECTION.search(body)
    if found is None:
        return None
    lines = body[found.end() :].split("\n## ", 1)[0].splitlines()
    named = [line for line in lines if line.strip(" -*").lower().startswith("branch:")]
    for line in (*named, *lines):
        match = _EPIC_BRANCH.search(line)
        if match:
            return match.group(0)
    return None


def tracker_issue_body(repo: Path, ticket: str) -> str:
    """The body of issue ``ticket`` (``#<n>``) through the project's GitHub or GitLab CLI."""
    tracker = resolve_project_tracker(repo).effective
    number = ticket.removeprefix("#")
    cli = _TRACKER_ISSUE_CLI.get(tracker.type or "")
    if cli is None or not tracker.host or not tracker.project or not number.isdigit():
        raise CoordinatorError(
            f"integration prepare reads epic {ticket!r} from a GitHub or GitLab tracker",
            remedy='pass --ticket "#<epic>" of the project\'s GitHub or GitLab tracker; a local '
            "markdown tracker opens no pull request",
        )
    tool, address, output = cli
    executable = shutil.which(tool)
    if executable is None:
        raise CoordinatorError(
            f"{tool} is not on PATH, so epic {ticket} cannot be read",
            remedy=f"install and authenticate {tool}, then repeat integration prepare",
        )
    argv = [executable, "issue", "view", number, "-R"]
    argv += [address.format(host=tracker.host, project=tracker.project), *output]
    try:
        done = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=_TRACKER_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CoordinatorError(
            f"{tool} did not answer within {_TRACKER_TIMEOUT_SECONDS} s for epic {ticket}",
            remedy="repeat integration prepare when the tracker answers",
        ) from exc
    if done.returncode != 0:
        raise CoordinatorError(
            f"{tool} cannot read epic {ticket}: {done.stderr.strip()[:300]}",
            remedy=f"check {tool} auth status and the ticket number, then repeat",
        )
    if tool == "glab":
        description = json.loads(done.stdout).get("description")
        return description if isinstance(description, str) else ""
    return done.stdout


def _integration_branch_source(
    repo: Path, request: _Request, epic_body: Callable[[Path, str], str]
) -> _Source:
    """The identity, source facts and pair selection of an epic's integration branch (#1278).

    The epic, read through ``epic_body``, must name the branch in its `## Integration Branch`
    section. The candidate is the remote head of the branch and the target the remote head of
    the pull request target: ``--target``, ``base_branch`` by default, or another
    ``integration/*``. All of it is read from the tracker and Git, so a moved head or target is a
    new pair with a new record. No batch QA covers the pair, so it requires ``full``: CI that
    ``integration collect-ci`` accepts, or local QA."""
    branch, remote, candidate = request.branch, request.remote, request.candidate
    if request.batch is not None:
        raise CoordinatorError(
            f"{branch!r} is an integration branch: no batch published it",
            remedy="omit --batch; the record links the remote head of the branch and its target",
        )
    named = epic_integration_branch(epic_body(repo, request.ticket))
    if named != branch:
        raise CoordinatorError(
            f"epic {request.ticket} names integration branch {named!r} in its "
            f"## Integration Branch section, not {branch!r}",
            remedy="pass the epic whose ## Integration Branch section names this branch",
        )
    base = _required_base_branch(repo)
    target_ref = request.target or base
    if target_ref == branch or not (
        target_ref == base or target_ref.startswith(INTEGRATION_BRANCH_PREFIX)
    ):
        raise CoordinatorError(
            f"the pull request of {branch!r} cannot target {target_ref!r}",
            remedy=f"pass --target {base} (base_branch, the default) or another integration/* "
            "branch",
        )
    head = _remote_branch_tip(repo, remote, branch)
    if head is None:
        raise CoordinatorError(
            f"{branch!r} is not a branch of remote {remote!r}",
            remedy=f"push {branch} to {remote}, or pass the --remote that holds it",
        )
    if candidate is not None and candidate != head:
        raise CoordinatorError(
            f"candidate {candidate} is not the remote head {head} of {branch!r}",
            remedy="pass the current remote head as --candidate-commit, or omit it",
        )
    target = _remote_branch_tip(repo, remote, target_ref)
    if target is None:
        raise CoordinatorError(
            f"the target {target_ref!r} is not a branch of remote {remote!r}",
            remedy="pass a --target that exists on the remote",
        )
    identity: JsonObject = {
        "ticket": request.ticket,
        "branch": branch,
        "source_batch_id": None,
        "source_kind": INTEGRATION_SOURCE_BRANCH,
        "candidate_sha": head,
        "published_sha": head,
        "integration_ref": target_ref,
        "target_sha": target,
        "remote": remote,
    }
    facts: JsonObject = {
        "epic": {"ticket": request.ticket, "integration_branch": branch},
        "pair": {"candidate_sha": head, "target_sha": target},
    }
    return _Source(identity, facts, release_gate.SELECTION_FULL)


def _evidence_reference(entry: JsonObject) -> JsonObject:
    return {
        "dispatch_id": entry["dispatch_id"],
        "brief_sha256": entry["brief_sha256"],
        "report_path": entry["report"],
        "report_sha256": entry["report_sha256"],
    }


def _source_facts(
    root: Path, batch: JsonObject, publish: JsonObject, target_sha: str
) -> JsonObject:
    """The deterministic ledger facts an integration record links: no timestamps, only references
    to immutable records by digest, so recomputing them later detects any rewriting of history."""
    candidate = publish["candidate"]
    try:
        qa_report = history._accepted_qa_for_candidate(root, batch, candidate)
    except CoordinatorError as exc:
        raise CoordinatorError(
            "integration prepare requires accepted green QA evidence for the published candidate",
            remedy="accept green QA evidence for the candidate commit; prepare does not run QA",
        ) from exc
    qa_entry = next(
        (
            item
            for item in batch["dispatches"]
            if item.get("dispatch_id") == qa_report.get("dispatch_id")
        ),
        None,
    )
    if qa_entry is None:
        raise CoordinatorError(
            "accepted QA report is not linked to a dispatch of its batch",
            remedy="the QA evidence is inconsistent -- " + INTERNAL_INVARIANT_REMEDY,
        )
    _verified_dispatch(root, qa_entry)
    checks = [
        {"command": check.get("command"), "result": check.get("result")}
        for check in qa_report.get("checks_run", [])
        if isinstance(check, dict)
    ]
    return {
        "batch_state": batch["state"],
        "publish": _evidence_reference(publish["entry"]),
        "qa": {
            **_evidence_reference(qa_entry),
            "candidate_commit": candidate,
            "outcome": qa_report.get("outcome"),
            "checks_run": checks,
        },
        "pair": {"candidate_sha": candidate, "target_sha": target_sha},
    }


def _record_path(root: Path, record_id: str) -> Path:
    return _records_root(root) / IntegrationRecord.directory / f"{record_id}.json"


def _observe(repo: Path, identity: JsonObject) -> JsonObject:
    """Where the integration ref points now, compared with the recorded target.  A remote that
    cannot answer is ``unavailable``, which -- like ``stale`` -- asks for a refresh."""
    try:
        tip = _remote_branch_tip(repo, identity["remote"], identity["integration_ref"])
    except CoordinatorError as exc:
        return {
            "state": IntegrationTargetState.UNAVAILABLE,
            "integration_tip": None,
            "reason": exc.message,
        }
    if tip is None:
        return {
            "state": IntegrationTargetState.UNAVAILABLE,
            "integration_tip": None,
            "reason": f"{identity['integration_ref']!r} is not a branch of remote {identity['remote']!r}",
        }
    state = (
        IntegrationTargetState.CURRENT
        if tip == identity["target_sha"]
        else IntegrationTargetState.STALE
    )
    return {"state": state, "integration_tip": tip}


def _require_remote(repo: Path, remote: str) -> None:
    if remote not in _git(repo, "remote").splitlines():
        raise CoordinatorError(
            "integration remote is not configured for this repository",
            remedy="pass --remote naming a configured remote, or add it with 'git remote add'",
        )


def _verify_unmoved(repo: Path, identity: JsonObject) -> JsonObject:
    """Both independent proofs the pair is real: the published branch is the candidate on the
    remote, and the integration ref has not moved from the recorded target."""
    remote, branch = identity["remote"], identity["branch"]
    published = _remote_branch_tip(repo, remote, branch)
    if published != identity["candidate_sha"]:
        raise CoordinatorError(
            f"remote branch {branch!r} is {published or 'missing'}, not the published candidate "
            f"{identity['candidate_sha']}",
            remedy="run prepare before the branch is merged or deleted; re-publish the accepted "
            "candidate through a publish dispatch if the remote branch was changed",
        )
    tip = _remote_branch_tip(repo, remote, identity["integration_ref"])
    if tip != identity["target_sha"]:
        raise CoordinatorError(
            f"integration ref {identity['integration_ref']!r} is {tip or 'missing'}, not the "
            f"recorded target {identity['target_sha']}; no record exists for the new pair",
            remedy="run a new developer rebase dispatch and a new QA for the new pair through the "
            "normal route; prepare changes nothing",
        )
    return {"remote_branch_sha": published, "integration_tip": tip}


def _evidence_links(root: Path, record_id: str) -> list[JsonObject]:
    directory = _records_root(root) / IntegrationEvidenceRecord.directory
    links = []
    for path in state_view.glob(directory, "*.json"):
        link = read_state_record(root, path, "integration evidence record")
        if link.get("integration_record_id") == record_id:
            link["result"] = _integration_result(link.get("result"))
            links.append(link)
    return links


def _prepared(
    record: JsonObject,
    links: list[JsonObject],
    observed: JsonObject,
    *,
    created: bool,
    tree: str,
) -> JsonObject:
    identity = record["identity"]
    return {
        "integration_record_id": record["integration_record_id"],
        "created": created,
        "ticket": identity["ticket"],
        "branch": identity["branch"],
        "source_batch_id": identity["source_batch_id"],
        "source_kind": source_kind(record),
        "candidate_sha": identity["candidate_sha"],
        "published_sha": identity["published_sha"],
        "target_sha": identity["target_sha"],
        "candidate_tree_sha": tree,
        "integration_ref": identity["integration_ref"],
        "source_evidence": record["source"],
        "evidence_links": [link["evidence_id"] for link in links],
        "status": observed,
    }


def integration_prepare(args: argparse.Namespace) -> JsonObject:
    """Record the integration link of one published ticket branch, or of an epic's
    ``integration/*`` branch and its pull request target (#1278); idempotent."""
    repo = _repo(args)
    root = _state_root(args, repo)
    ticket, branch = _text(args, "ticket"), _text(args, "branch")
    if not ticket or not branch:
        raise CoordinatorError(
            "integration prepare requires non-empty ticket and branch",
            remedy="pass non-empty --ticket and --branch",
        )
    remote = _text(args, "remote") or "origin"
    requested = _text(args, "candidate_commit")
    candidate = _candidate_commit(repo, requested) if requested else None
    _require_remote(repo, remote)
    request = _Request(
        ticket,
        branch,
        remote,
        candidate,
        getattr(args, "batch", None),
        _text(args, "target"),
    )
    epic_body = getattr(args, "epic_source", None) or tracker_issue_body
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        identity, facts, selection = (
            _integration_branch_source(repo, request, epic_body)
            if branch.startswith(INTEGRATION_BRANCH_PREFIX)
            else _ticket_branch_source(repo, root, request)
        )
        record_id = IntegrationRecord.derive_id(identity)
        path = _record_path(root, record_id)
        if state_view.is_file(path):
            record = read_state_record(root, path, "integration record")
            if record.get("source_sha256") != _sha256(facts):
                raise CoordinatorError(
                    "the recorded integration evidence no longer matches the batch history",
                    remedy="the ledger was changed after the record was written -- "
                    + INTERNAL_INVARIANT_REMEDY,
                )
            links = _evidence_links(root, record_id)
            created = False
        else:
            observed = _verify_unmoved(repo, identity)
            record = {
                "integration_record_id": record_id,
                "contract": INTEGRATION_RECORD_CONTRACT,
                "created_at": utils._now(),
                "identity": identity,
                "source": facts,
                "source_sha256": _sha256(facts),
                "observed_at_prepare": {**observed, "observed_at": utils._now()},
            }
            _write_record(ledger, IntegrationRecord.from_dict(record))
            links, created = [], True
        # A record prepared before the pair record existed gets its pair here as well.
        pair = release_gate.record_pair(
            ledger, repo, identity["candidate_sha"], identity["target_sha"], selection
        )
    state = (
        {
            "state": IntegrationTargetState.CURRENT,
            "integration_tip": record["identity"]["target_sha"],
        }
        if created
        else _observe(repo, record["identity"])
    )
    return _prepared(
        record, links, state, created=created, tree=pair["candidate_tree_sha"]
    )


def _load_record(root: Path, record_id: object) -> JsonObject:
    """An integration record that is still exactly what was written: its id derives from its
    identity and its source facts match their digest."""
    if (
        not isinstance(record_id, str)
        or INTEGRATION_RECORD_ID_PATTERN.fullmatch(record_id) is None
    ):
        raise CoordinatorError(
            "integration record id is not valid",
            remedy="pass the integration_record_id that 'integration prepare' returned",
        )
    path = _record_path(root, record_id)
    if not state_view.is_file(path):
        raise CoordinatorError(
            f"no integration record {record_id}",
            fmea=FmeaId.INTEGRATION_RECORD_MISSING,
        )
    record = read_state_record(root, path, "integration record")
    if (
        record.get("integration_record_id") != record_id
        or record_id != (IntegrationRecord.derive_id(record.get("identity") or {}))
        or record.get("source_sha256") != _sha256(record.get("source") or {})
    ):
        raise CoordinatorError(
            "the integration record failed its integrity check",
            remedy="the record was modified after it was written -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    return record


def _choice(args: argparse.Namespace, name: str, allowed: tuple[str, ...]) -> str:
    value = _text(args, name)
    if value not in allowed:
        raise CoordinatorError(
            f"{name} must be one of {', '.join(allowed)}",
            remedy=f"pass --{name.replace('_', '-')} as one of: {', '.join(allowed)}",
        )
    return value


def _integration_result(value: object) -> IntegrationCheckResult:
    if isinstance(value, str):
        try:
            return IntegrationCheckResult(value)
        except ValueError:
            pass
    raise CoordinatorError(
        f"result must be one of {', '.join(INTEGRATION_EVIDENCE_RESULTS)}: {value!r}",
        remedy=f"use an exact English integration result from: {', '.join(INTEGRATION_EVIDENCE_RESULTS)}; command checks use the separate pass/fail/not_run vocabulary",
    )


def _sha(args: argparse.Namespace, name: str, *, required: bool = True) -> str | None:
    value = _text(args, name)
    if not value and not required:
        return None
    if INTEGRATION_SHA_PATTERN.fullmatch(value) is None:
        raise CoordinatorError(
            f"{name} must be a full lowercase hexadecimal SHA (40 or 64 digits)",
            remedy=f"pass --{name.replace('_', '-')} as the full SHA of the checked commit",
        )
    return value


def integration_link_evidence(args: argparse.Namespace) -> JsonObject:
    """Register a new check of a candidate/target pair against an integration record.

    This is the one public route by which future CI, local-QA and resolver evidence is linked.  It
    records the link as an immutable event next to the record, never inside it: the record's own
    initial (source) evidence stays tied to its original pair, and a registered check applies to
    the pair it names and to no other.  ``verification`` stays ``unverified`` until a later route
    verifies the artifact; registering is not accepting.
    """
    repo = _repo(args)
    root = _state_root(args, repo)
    kind = _choice(args, "kind", INTEGRATION_EVIDENCE_KINDS)
    result = _integration_result(getattr(args, "result", None))
    candidate = _sha(args, "candidate_commit")
    target = _sha(args, "target_commit")
    artifact = _sha(args, "artifact_sha256", required=False)
    reference = _text(args, "reference")
    if not reference or len(reference) > INTEGRATION_REFERENCE_MAX_CHARS:
        raise CoordinatorError(
            f"reference must be a non-empty string of at most {INTEGRATION_REFERENCE_MAX_CHARS} characters",
            remedy="pass --reference naming where the check result can be inspected (a run URL or an artifact path)",
        )
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        record = _load_record(root, getattr(args, "record", None))
        members: JsonObject = {
            "integration_record_id": record["integration_record_id"],
            "kind": kind,
            "candidate_sha": candidate,
            "target_sha": target,
            "result": result,
            "reference": reference,
            "artifact_sha256": artifact,
        }
        return _store_evidence(
            root, ledger, members, EvidenceVerification.UNVERIFIED, {}
        )


def _store_evidence(
    root: Path,
    ledger: LifecycleLedger,
    members: JsonObject,
    verification: str,
    extra: JsonObject,
) -> JsonObject:
    """Write one immutable pair-check record (the caller holds the ledger lock); the same members
    find the existing record instead of writing another."""
    members = {**members, "result": _integration_result(members.get("result"))}
    evidence_id = IntegrationEvidenceRecord.derive_id(members)
    path = (
        _records_root(root)
        / IntegrationEvidenceRecord.directory
        / f"{evidence_id}.json"
    )
    if state_view.is_file(path):
        existing = read_state_record(root, path, "integration evidence record")
        existing["result"] = _integration_result(existing.get("result"))
        return {
            "evidence_id": evidence_id,
            "integration_record_id": members["integration_record_id"],
            "linked": False,
            "evidence": existing,
        }
    document: JsonObject = {
        "evidence_id": evidence_id,
        **members,
        "scope": "pair-check",
        "recorded_at": utils._now(),
        "verification": verification,
        **extra,
    }
    _reject_sensitive(document, "integration evidence")
    _write_record(ledger, IntegrationEvidenceRecord.from_dict(document))
    return {
        "evidence_id": evidence_id,
        "integration_record_id": members["integration_record_id"],
        "linked": True,
        "evidence": document,
    }


def _resolve_record(root: Path, args: argparse.Namespace) -> JsonObject:
    """The record named by ``--record``, or the only one of ``--ticket`` and ``--branch``."""
    if getattr(args, "record", None) is not None:
        return _load_record(root, args.record)
    ticket, branch = _text(args, "ticket"), _text(args, "branch")
    if not ticket or not branch:
        raise CoordinatorError(
            "integration status needs --record, or both --ticket and --branch",
            remedy="pass --record with the id 'integration prepare' returned, or --ticket and --branch",
        )
    directory = _records_root(root) / IntegrationRecord.directory
    requested = getattr(args, "batch", None)
    matches = []
    for path in state_view.glob(directory, "*.json"):
        identity = (
            read_state_record(root, path, "integration record").get("identity") or {}
        )
        if (
            identity.get("ticket") == ticket
            and identity.get("branch") == branch
            and (requested is None or identity.get("source_batch_id") == requested)
        ):
            matches.append(path.stem)
    if not matches:
        raise CoordinatorError(
            "no integration record exists for the ticket branch",
            fmea=FmeaId.INTEGRATION_RECORD_MISSING,
        )
    if len(matches) > 1:
        raise CoordinatorError(
            f"several integration records match the ticket branch ({', '.join(matches)})",
            remedy="pass --record (or --batch) to name the one to observe",
        )
    return _load_record(root, matches[0])


def _check_history_unchanged(root: Path, record: JsonObject) -> None:
    """The batch history the record links is still what it was when the record was written; an
    integration-branch record links no batch history."""
    if is_integration_branch(record):
        return
    batch = _load_batch(root, record["identity"]["source_batch_id"])
    for key in ("publish", "qa"):
        recorded = record["source"][key]
        entry = next(
            (
                item
                for item in batch.get("dispatches", [])
                if item.get("dispatch_id") == recorded["dispatch_id"]
            ),
            None,
        )
        if entry is None or any(
            entry.get(field) != recorded[field]
            for field in ("brief_sha256", "report_sha256")
        ):
            raise CoordinatorError(
                f"the {key} evidence of the integration record no longer matches the batch history",
                remedy="the ledger was changed after the record was written -- "
                + INTERNAL_INVARIANT_REMEDY,
            )
        _verified_dispatch(root, entry)
        history._pending_report(root, batch, entry)


def _notice(
    state: str,
    record: JsonObject,
    observed: JsonObject,
    pair: JsonObject,
    verified: bool,
) -> str:
    target = pair["target_sha"]
    if (
        state == IntegrationTargetState.CURRENT
        and pair["candidate_sha"] != record["identity"]["candidate_sha"]
    ):
        if verified:
            return (
                f"The branch was refreshed onto {target}; a passed integration check covers the "
                f"new candidate {pair['candidate_sha']}. No re-review is required."
            )
        return (
            f"The branch was refreshed onto {target} as candidate {pair['candidate_sha']}. The old "
            "QA is historical evidence and does not confirm it: CI collected by 'integration collect-ci' or local "
            "integration QA (register it with 'integration link-evidence') of the new pair is required. No re-review is "
            "required because of the refresh alone."
        )
    if state == IntegrationTargetState.CURRENT:
        return f"The integration ref still points at the recorded target {target}."
    if state == IntegrationTargetState.STALE:
        return (
            f"The integration ref moved from {target} to {observed['integration_tip']}. The initial "
            "evidence covers only the recorded pair; a new check of the new candidate/target pair "
            "is needed. Nothing was dispatched or changed."
        )
    return (
        f"The integration ref could not be read ({observed['reason']}), so the recorded pair "
        "cannot be confirmed current. Nothing was dispatched or changed."
    )


def _local_pair_current(
    repo: Path,
    identity: JsonObject,
    links: list[JsonObject],
    pair: JsonObject,
    state: str,
) -> bool:
    """Whether the remote issue branch still is the candidate of the pair: only then does a local
    QA of that candidate say anything about what a pull request carries."""
    if (
        not any(link["kind"] == "local-qa" for link in links)
        or state != IntegrationTargetState.CURRENT
    ):
        return False
    try:
        return bool(
            _remote_branch_tip(repo, identity["remote"], identity["branch"])
            == pair["candidate_sha"]
        )
    except CoordinatorError:
        return False


def _pair_checks(
    root: Path,
    links: list[JsonObject],
    pair: JsonObject,
    tip: str | None,
    local_pair_current: bool,
) -> list[JsonObject]:
    from harness.orchestration.workflow.local_qa import verified_evidence

    return [
        {
            "evidence_id": link["evidence_id"],
            "kind": link["kind"],
            "result": link["result"],
            "pair": {
                "candidate_sha": link["candidate_sha"],
                "target_sha": link["target_sha"],
            },
            "applies_to_current_pair": tip is not None
            and link["target_sha"] == tip
            and (
                link["kind"] != "local-qa"
                or local_pair_current
                and link["candidate_sha"] == pair["candidate_sha"]
            ),
            "verification": EvidenceVerification.VERIFIED
            if link["kind"] == "local-qa" and verified_evidence(root, link)
            else EvidenceVerification.UNVERIFIED
            if link["kind"] == "local-qa"
            else link["verification"],
        }
        for link in links
    ]


def integration_status(args: argparse.Namespace) -> JsonObject:
    """Observe whether an integration record's pair is still current; strictly read-only.

    A moved integration ref is reported as ``stale`` and asks for a refresh.  Old evidence is never
    carried over to a new pair: each piece of evidence says which pair it covers and whether that
    is the pair the integration ref is at now.  Observing creates no dispatch and writes nothing,
    so repeating it is always safe.
    """
    repo = _repo(args)
    root = _state_root(args, repo)
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        record = _resolve_record(root, args)
        _check_history_unchanged(root, record)
        links = _evidence_links(root, record["integration_record_id"])
        pair = integration_pairs.current_pair(root, record)
        refreshes = integration_pairs.refresh_records(
            root, record["integration_record_id"]
        )
        tree = release_gate.stored_tree(ledger, pair)
    identity = record["identity"]
    observed = _observe(repo, {**identity, "target_sha": pair["target_sha"]})
    state = observed["state"]
    tip = observed["integration_tip"]
    from harness.orchestration.workflow.local_qa import verified_evidence

    local_pair_current = _local_pair_current(repo, identity, links, pair, state)
    # No batch QA covers an integration-branch pair: like a refreshed pair, it needs its own check.
    kind = source_kind(record)
    branch_record = kind == INTEGRATION_SOURCE_BRANCH
    verified = (not refreshes and not branch_record) or any(
        _satisfies(link, pair)
        and (
            link["kind"] != "local-qa"
            or local_pair_current
            and verified_evidence(root, link)
        )
        for link in links
    )
    return {
        "integration_record_id": record["integration_record_id"],
        "ticket": identity["ticket"],
        "branch": identity["branch"],
        "source_batch_id": identity["source_batch_id"],
        "candidate_sha": pair["candidate_sha"],
        "original_candidate_sha": identity["candidate_sha"],
        "integration_ref": identity["integration_ref"],
        "target_sha": pair["target_sha"],
        "original_target_sha": identity["target_sha"],
        "candidate_tree_sha": tree,
        "state": state,
        "integration_tip": tip,
        "refresh_required": state != IntegrationTargetState.CURRENT,
        "source_kind": kind,
        "source_evidence": {
            "pair": record["source"]["pair"],
            "applies_to_current_pair": state == IntegrationTargetState.CURRENT
            and not refreshes
            and not branch_record,
            "qa": None if branch_record else record["source"]["qa"],
            "publish": None if branch_record else record["source"]["publish"],
        },
        "refreshes": [
            {
                key: item[key]
                for key in (
                    "refresh_id",
                    "previous_candidate_sha",
                    "new_candidate_sha",
                    "target_sha",
                )
            }
            for item in refreshes
        ],
        "verification": {
            "required": bool(refreshes) or branch_record,
            "satisfied": verified,
            "accepted_kinds": list(_INTEGRATION_VERIFICATION_KINDS),
            "re_review_required": False,
        },
        "qa_replacement": _qa_replacement(links, pair, state),
        "pair_checks": _pair_checks(root, links, pair, tip, local_pair_current),
        "notice": _notice(state, record, observed, pair, verified),
    }


def _required_checks(repo: Path) -> list[str]:
    """``ci_required_checks`` of .harness/project.json; anything unusable means not configured."""
    try:
        data = json.loads((repo / ".harness/project.json").read_text(encoding="utf-8"))
        value = data.get("ci_required_checks") if isinstance(data, dict) else None
    except (OSError, ValueError):
        return []
    if (
        isinstance(value, list)
        and all(isinstance(item, str) and item.strip() for item in value)
        and len(set(value)) == len(value)
    ):
        return list(value)
    return []


# What a fallback of 'collect-ci' asks next, in one place: wait for a check that is still running,
# otherwise run local QA and name why combined-result CI cannot confirm the pair.
_CI_FALLBACK_NEXT: dict[str, tuple[str, str | None]] = {
    "pending_check": ("wait", None),
    "not_configured": ("local-qa", "absent"),
    "unsupported_tracker": ("local-qa", "absent"),
    "unavailable": ("local-qa", "unavailable"),
}


def ci_next(outcome: str, reason: str | None) -> JsonObject | None:
    """The deterministic next action of a collect-ci verdict; an accepted one needs none."""
    if outcome == "accepted":
        return None
    if outcome == "failed":
        return {"action": "route", "ci_condition": None}
    action, condition = _CI_FALLBACK_NEXT.get(str(reason), ("local-qa", "unusable"))
    return {"action": action, "ci_condition": condition}


def _collected(
    outcome: str, reason: str | None, detail: str, **extra: object
) -> JsonObject:
    hint = ci_next(outcome, reason)
    return {
        "outcome": outcome,
        "reason": reason,
        "detail": detail,
        "recorded": False,
        "local_qa_required": outcome != "accepted",
        **({"next": hint} if hint else {}),
        **extra,
    }


def integration_collect_ci(args: argparse.Namespace) -> JsonObject:
    """Collect CI evidence for the combined result of a pull request into the integration record.

    Read-only towards the tracker: it never opens or merges a pull request and never touches branch
    protection.  Only a verdict of ``accepted`` or ``failed`` is recorded; every ``fallback``
    (unsupported tracker, unavailable or unusable CI, unknown checkout, stale or foreign pair,
    missing or pending check) records nothing and says that local QA is still needed.  A required
    ``*-light`` check confirms only a pair whose stored QA selection is ``ticket-diff``; for any
    other pair, and for a batch whose acceptance criteria name a command of QA (#1715), it is the
    fallback ``light_check`` (issue #937): the light check does not run that command.
    """
    repo = _repo(args)
    root = _state_root(args, repo)
    number = _pull_request_number(args)
    if number is None:
        raise CoordinatorError(
            "collect-ci requires a positive pull request number",
            remedy="pass --pull-request with the number of the pull request",
        )
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        record = _resolve_record(root, args)
        pair = integration_pairs.current_pair(root, record)
        # Read inside the lock: in the runtime-store epoch the pair record lives in the store view.
        selection = release_gate.pair_selection(
            ledger, pair["candidate_sha"], pair["target_sha"]
        )
        source_batch = record["identity"].get("source_batch_id")
        acceptance = (
            acceptance_commands.commands(_load_batch(root, source_batch))
            if source_batch
            else []
        )
    tracker = resolve_project_tracker(repo).effective
    if tracker.type != "github" or not tracker.host or not tracker.project:
        return _collected(
            "fallback",
            "unsupported_tracker",
            "CI evidence is collected only for a GitHub tracker; use local integration QA",
            integration_record_id=record["integration_record_id"],
        )
    required = _required_checks(repo)
    source = getattr(args, "ci_source", None) or ci_source.GitHubCiSource(
        host=tracker.host
    )
    observation = source.observe(tracker.project, number)
    verdict = ci_source.evaluate(
        observation,
        repository=tracker.project,
        pull_request=number,
        candidate_sha=pair["candidate_sha"],
        target_sha=pair["target_sha"],
        required_checks=required,
        base_ref=record["identity"]["integration_ref"],
        allow_light=selection == release_gate.SELECTION_TICKET_DIFF and not acceptance,
    )
    result = _collected(
        verdict.outcome,
        verdict.reason,
        verdict.detail,
        integration_record_id=record["integration_record_id"],
        pair={"candidate_sha": pair["candidate_sha"], "target_sha": pair["target_sha"]},
    )
    verified = verdict.verified
    if verdict.outcome == "fallback" or verified is None:
        return result
    with _ledger_lock(ledger):
        record = _load_record(root, record["integration_record_id"])
        if integration_pairs.current_pair(root, record) != pair:
            return _collected(
                "fallback",
                "stale_candidate",
                "the integration pair moved while CI was collected",
                integration_record_id=record["integration_record_id"],
            )
        accepted = verdict.outcome == "accepted"
        members: JsonObject = {
            "integration_record_id": record["integration_record_id"],
            "kind": "ci",
            "candidate_sha": pair["candidate_sha"],
            "target_sha": pair["target_sha"],
            "result": IntegrationCheckResult.PASSED
            if accepted
            else IntegrationCheckResult.FAILED,
            "reference": f"{verified['source']}:{verified['repository']}/pull/{number}"
            f"@{verified['merge_commit_sha']}",
            "artifact_sha256": _sha256(verified),
        }
        stored = _store_evidence(
            root,
            ledger,
            members,
            INTEGRATION_CI_COLLECTED if accepted else INTEGRATION_CI_COLLECTED_FAILURE,
            {"collector": verified},
        )
    return {
        **result,
        "recorded": True,
        "evidence_id": stored["evidence_id"],
        "linked": stored["linked"],
        "verified": verified,
    }


# -- the next step of a PR continuation (issue #537) ------------------------------------------------


def _pull_request_number(args: argparse.Namespace) -> int | None:
    number = getattr(args, "pull_request", None)
    if number is None:
        return None
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        raise CoordinatorError(
            "the pull request number must be a positive integer",
            remedy="pass --pull-request with the number of the opened pull request",
        )
    return number


def _failed_pair_checks(links: list[JsonObject], pair: JsonObject) -> list[str]:
    """Code failures of exactly this pair: a collector-recorded CI failure or a failed generated
    local-QA gate.  An operational outcome (CI fallback, unavailable local QA) records no failed
    evidence at all, and a hand-linked result is never verified, so neither can appear here."""
    return [
        link["evidence_id"]
        for link in links
        if link["result"] == IntegrationCheckResult.FAILED
        and link["candidate_sha"] == pair["candidate_sha"]
        and link["target_sha"] == pair["target_sha"]
        and (
            link["kind"] == "ci"
            and link.get("verification") == INTEGRATION_CI_COLLECTED_FAILURE
            or link["kind"] == "local-qa"
            and bool(link.get("local_qa_request_id"))
        )
    ]


def _verified_source(status: JsonObject) -> tuple[str, JsonObject]:
    """Where the verification of the current pair comes from: the original QA of an unrefreshed
    pair, else the accepted CI, else the generated and verified local QA. An integration-branch
    pair has no original QA."""
    if not status["refreshes"] and status["source_kind"] == INTEGRATION_SOURCE_PUBLISH:
        return "original-qa", status["source_evidence"]["qa"]
    replacement = status["qa_replacement"]
    if replacement["applies"]:
        return "ci", {
            key: replacement[key]
            for key in (
                "evidence_id",
                "source",
                "repository",
                "pull_request",
                "merge_commit_sha",
            )
        }
    local = [
        check
        for check in status["pair_checks"]
        if check["kind"] == "local-qa"
        and check["result"] == IntegrationCheckResult.PASSED
        and check["applies_to_current_pair"]
        and check["verification"] == EvidenceVerification.VERIFIED
    ]
    return "local-qa", {"evidence_id": local[-1]["evidence_id"]}


def _has_passed_check(
    links: list[JsonObject], pair: JsonObject, pair_checks: list[JsonObject]
) -> bool:
    """A passed, verified check of the current pair, original or refreshed: it supersedes an
    earlier failed one.  ``verification.satisfied`` cannot say it, because it is true for any
    pair that was never refreshed."""
    usable = {
        check["evidence_id"]
        for check in pair_checks
        if check["applies_to_current_pair"]
        and check["verification"] != EvidenceVerification.UNVERIFIED
    }
    return any(
        link["evidence_id"] in usable and _satisfies(link, pair) for link in links
    )


def pair_has_passed_check(
    repo: Path,
    root: Path,
    record: JsonObject,
    links: list[JsonObject],
    pair: JsonObject,
) -> bool:
    """The rule of ``_has_passed_check`` for a record whose status is not at hand: the one rule
    both ``integration next`` and ``integration resolve`` use to tell a failed check superseded."""
    identity = record["identity"]
    observed = _observe(repo, {**identity, "target_sha": pair["target_sha"]})
    current = _local_pair_current(repo, identity, links, pair, observed["state"])
    checks = _pair_checks(root, links, pair, observed["integration_tip"], current)
    return _has_passed_check(links, pair, checks)


def _route_failure(
    repo: Path,
    root: Path,
    record_id: str,
    status: JsonObject,
    failed: list[str],
    refreshed: bool,
) -> JsonObject:
    """Route a failed check of the current pair that ``status`` ('integration status') names.  A
    refreshed or resolver-produced candidate failed because of its combination with the target:
    the same resolver continues, inside the budget that is derived from its append-only events (a
    human answer or a CI wait never resets it).  A failure of the original, never-refreshed pair
    is the task's own defect: the ordinary developer with review and QA takes it. A failed check of
    an integration-branch pair is fixed by an ordinary fix ticket based on that branch."""
    if status["source_kind"] == INTEGRATION_SOURCE_BRANCH:
        return {
            "step": "route-failure",
            "route": "fix-ticket",
            "failed_evidence": failed,
            "next": [
                f"file a fix ticket whose base is {status['branch']} and run it through the "
                "ordinary /implement route; the harness never writes the integration branch",
                f"after its merge: integration prepare --ticket {status['ticket']} --branch "
                f"{status['branch']} --target {status['integration_ref']}, then integration next "
                "--record <new record> (the failed evidence of this record stays history)",
            ],
        }
    if not refreshed:
        return {
            "step": "route-failure",
            "route": "developer",
            "failed_evidence": failed,
            "next": [
                f"batch create --ticket {status['ticket']} --branch {status['branch']} --worktree <worktree of "
                f"the issue branch> --integration-ref {status['integration_ref']} ... (the ordinary /implement "
                "route: its own architect, developer, code-review, QA and publish; the completed source "
                "batch is terminal, never decided again and does not block a new batch of the same ticket "
                "and branch)",
                f"after its accepted publish: integration prepare --ticket {status['ticket']} --branch "
                f"{status['branch']} --batch <new batch>, then integration next --record <new record> "
                "--pull-request <number> (the failed evidence of this record stays history)",
            ],
        }
    from harness.orchestration.workflow import resolver_state

    current, fixes, reason = resolver_state.exhaustion(
        root, _config(repo), record_id, status["target_sha"]
    )
    exhausted = reason is not None
    result: JsonObject = {
        "step": "human-decision" if exhausted else "route-failure",
        "route": "resolver",
        "failed_evidence": failed,
        "budget": current,
        "fixes_on_target": fixes,
    }
    if exhausted:
        result["next"] = [
            "integration resolver-event --record <id> --kind human-decision --dispatch <resolver dispatch> "
            "--decided-by <name> --note <decision> --extends-budget"
        ]
    else:
        result["next"] = [
            "integration resolve --record <id>  (a failed verification of the refreshed pair; "
            "then batch approve and dispatch create --role conflict-resolver in the coordinator session)"
        ]
    return result


def integration_next(args: argparse.Namespace) -> JsonObject:
    """The next step of a PR continuation of one integration record; strictly read-only.

    It classifies what ``integration status`` and the recorded evidence already say, and never
    writes Git, the ledger, a dispatch or a pull request, and never asks the tracker.  The steps:
    ``unavailable`` (the integration ref cannot be read: an operational stop), ``resolver-open``
    (a resolver batch is open: wait, no cycle is spent), ``refresh``, ``route-failure`` /
    ``human-decision`` (a failed check of the current pair), ``confirm-pr`` (before a pull
    request exists), ``verify`` (a refreshed pair of an opened pull request still needs CI or
    local QA) and ``handoff`` (the pair is current and verified: the facts for a manual merge).

    The Release Gate (ADR 0026, section 4) refuses the handoff as ``release-gate-refused`` when the
    remote issue branch is not the candidate, the target is not in its history, or -- in the
    runtime-store epoch -- ``qa_evidence_verify`` does not answer ``ok``. After a merge,
    ``--merge-commit`` compares the tree of the commit the merge created with the pair's
    ``candidate_tree_sha``: ``merged`` or ``merge-tree-mismatch``."""
    from harness.orchestration.workflow import resolver

    repo = _repo(args)
    root = _state_root(args, repo)
    number = _pull_request_number(args)
    merge_commit = _text(args, "merge_commit")
    if merge_commit and number is None:
        raise CoordinatorError(
            "--merge-commit checks the merge of a pull request",
            remedy="pass --pull-request with the number of the merged pull request",
        )
    status = integration_status(args)
    record_id = status["integration_record_id"]
    refreshed = bool(status["refreshes"])
    result: JsonObject = {
        "integration_record_id": record_id,
        "ticket": status["ticket"],
        "branch": status["branch"],
        "candidate_sha": status["candidate_sha"],
        "target_sha": status["target_sha"],
        "integration_tip": status["integration_tip"],
        "state": status["state"],
        "refreshed": refreshed,
        "candidate_tree_sha": status["candidate_tree_sha"],
    }
    if merge_commit:
        # After the merge the integration ref points to the merge commit: the pair is stale by
        # construction, so only the tree decides.
        return {**result, **_merged(repo, root, record_id, status, merge_commit)}
    if status["state"] == IntegrationTargetState.UNAVAILABLE:
        return {
            **result,
            "step": "unavailable",
            "next": [
                "restore access to the integration ref, then repeat 'integration next'"
            ],
        }
    with _ledger_lock(LifecycleLedger(root)):
        open_batch = resolver.open_resolver_batch(root, record_id)
        links = _evidence_links(root, record_id)
        identity = _load_record(root, record_id)["identity"]
    if open_batch is not None:
        return {
            **result,
            "step": "resolver-open",
            "batch_id": open_batch["batch_id"],
            "batch_state": open_batch["state"],
            "next_action": open_batch.get("next_action"),
            "next": [
                "the coordinator workflow continues the open resolver batch; wait"
            ],
        }
    branch_record = status["source_kind"] == INTEGRATION_SOURCE_BRANCH
    if status["state"] != IntegrationTargetState.CURRENT:
        return {
            **result,
            "step": "refresh",
            "next": [
                f"{status['integration_ref']} moved past {status['target_sha']}: bring it into "
                f"{status['branch']} through a fix ticket based on {status['branch']}; the "
                "harness never rewrites an integration branch",
                f"then integration prepare --ticket {status['ticket']} --branch "
                f"{status['branch']} --target {status['integration_ref']} records the new pair",
            ]
            if branch_record
            else [
                "integration refresh --record <id>; a 'conflict' result continues with 'integration resolve'"
            ],
        }
    satisfied = status["verification"]["satisfied"]
    failed = _failed_pair_checks(links, status)
    if failed and not _has_passed_check(links, status, status["pair_checks"]):
        return {
            **result,
            **_route_failure(repo, root, record_id, status, failed, refreshed),
        }
    if number is None:
        pending = (refreshed or branch_record) and not satisfied
        return {
            **result,
            "step": "confirm-pr",
            "qa_source": "verification-pending-after-pr"
            if pending
            else _verified_source(status)[0],
            "next": [
                "ask for a separate explicit confirmation naming candidate_sha and target_sha, then "
                "open the pull request"
            ],
        }
    if not satisfied:
        return {
            **result,
            "step": "verify",
            "next": [
                "integration collect-ci --record <id> --pull-request <number>",
                "on next.action 'local-qa': integration local-qa --record <id> --ci-condition <ci_condition> "
                "--reason <reason>; then repeat 'integration next'",
            ],
        }
    pair = {
        "candidate_sha": status["candidate_sha"],
        "target_sha": status["target_sha"],
    }
    if status["candidate_tree_sha"] is None:
        raise CoordinatorError(
            "the Release Gate pair of the current candidate is not recorded",
            remedy=_PAIR_REMEDY,
        )
    refusals, verdict = release_gate.handoff_gate(
        repo, root, identity["remote"], identity["branch"], pair
    )
    if refusals:
        log_guard_event(
            logger,
            "integration.release_gate_refused",
            "release gate refused handoff for %s (%s refusal(s))",
            identity["branch"],
            len(refusals),
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            refusal_count=len(refusals),
        )
        return {
            **result,
            "step": "release-gate-refused",
            "refusals": refusals,
            "qa_evidence": verdict,
            "next": [
                "no merge: the Release Gate refuses this pair; a moved issue branch needs the "
                "accepted candidate published again, and refused QA evidence a new full QA of "
                "exactly this pair"
            ],
        }
    source, reference = _verified_source(status)
    return {
        **result,
        "step": "handoff",
        "handoff": {
            "candidate_sha": status["candidate_sha"],
            "target_sha": status["target_sha"],
            "candidate_tree_sha": status["candidate_tree_sha"],
            "qa_source": source,
            "reference": reference,
            "refreshed": refreshed,
            "qa_evidence": None if verdict is None else verdict["confirmed_by"],
        },
        "next": [
            "repeat 'integration next' just before a manual merge; after it, check the tree with "
            "'integration next --pull-request <number> --merge-commit <sha>'"
        ],
    }


_PAIR_REMEDY = (
    "repeat 'integration prepare' with the ticket and branch: it records the pair of a prepared "
    "record; a refreshed pair is recorded by its refresh"
)


def _merged(
    repo: Path, root: Path, record_id: str, status: JsonObject, merge_commit: str
) -> JsonObject:
    """Compare the tree of the commit a merge created with the ``candidate_tree_sha`` of the
    current pair; read-only, like the rest of ``integration next``."""
    with _ledger_lock(LifecycleLedger(root)):
        identity = _load_record(root, record_id)["identity"]
    expected = status["candidate_tree_sha"]
    if expected is None:
        raise CoordinatorError(
            "the Release Gate pair of the merged candidate is not recorded",
            remedy=_PAIR_REMEDY,
        )
    tree = release_gate.merged_tree(
        repo, identity["remote"], identity["integration_ref"], merge_commit
    )
    checked = {"merge_commit": merge_commit, "merged_tree_sha": tree}
    if tree == expected:
        return {
            **checked,
            "step": "merged",
            "next": [
                "the merged tree is the candidate tree; close the ticket as usual"
            ],
        }
    log_guard_event(
        logger,
        "integration.merge_tree_mismatch",
        "merged tree mismatch for %s",
        merge_commit,
        level=logging.WARNING,
        source_context=_SOURCE_CONTEXT,
        merge_commit=merge_commit,
    )
    return {
        **checked,
        "step": "merge-tree-mismatch",
        "refusals": [ReleaseGateRefusal.MERGED_TREE_MISMATCH],
        "next": [
            f"blocker: the tree of {merge_commit} is not the candidate tree that QA checked; "
            f"the next merge from {identity['integration_ref']} needs a new full QA of its head"
        ],
    }


def require_ticket_merge_target(target_branch: str, base_branch: str) -> None:
    """Forbid auto-merging directly into ``base_branch`` or any branch outside ``integration/*``."""
    if target_branch == base_branch or not target_branch.startswith(
        INTEGRATION_BRANCH_PREFIX
    ):
        log_guard_event(
            logger,
            "integration.target_branch_refused",
            "auto_pilot refused auto-merge into forbidden target branch %r (base_branch=%r)",
            target_branch,
            base_branch,
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            target_branch=target_branch,
            base_branch=base_branch,
        )
        raise CoordinatorError(
            f"auto_pilot forbids auto-merge into {target_branch!r} "
            f"(base_branch={base_branch!r}); only {INTEGRATION_BRANCH_PREFIX}* targets "
            "may be auto-merged",
            remedy="merge ticket PRs into the epic integration/* branch and leave the final PR "
            "for explicit human merge",
        )


class _MergeFn(Protocol):
    def __call__(
        self, *, pr_number: int, expected_head_sha: str, target_branch: str
    ) -> JsonObject: ...


class _OpenPrFn(Protocol):
    def __call__(
        self, *, head: str, base: str, draft: bool, auto_merge: bool
    ) -> JsonObject: ...


def head_pinned_merge(
    *,
    pr_number: int,
    expected_head_sha: str,
    observed_head_sha: str,
    target_branch: str,
    base_branch: str,
    merge_fn: _MergeFn,
) -> JsonObject:
    """Attempt a head-pinned merge into ``integration/*``, skipping on SHA drift (HTTP 409)."""
    require_ticket_merge_target(target_branch, base_branch)
    if observed_head_sha != expected_head_sha:
        log_guard_event(
            logger,
            "integration.head_sha_drift",
            "head_sha drift (409) for PR #%s into %s: expected=%s observed=%s; skipping merge",
            pr_number,
            target_branch,
            expected_head_sha,
            observed_head_sha,
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            pr_number=pr_number,
            target_branch=target_branch,
            http_status=409,
        )
        return {
            "status": "skipped",
            "reason": "head-sha-drift",
            "http_status": 409,
            "merged": False,
            "pr_number": pr_number,
            "expected_head_sha": expected_head_sha,
            "observed_head_sha": observed_head_sha,
            "target_branch": target_branch,
        }
    try:
        result = merge_fn(
            pr_number=pr_number,
            expected_head_sha=expected_head_sha,
            target_branch=target_branch,
        )
    except HeadShaDriftError:
        log_guard_event(
            logger,
            "integration.head_sha_drift",
            "head_sha drift (409) returned by tracker during merge of PR #%s; skipping merge",
            pr_number,
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            pr_number=pr_number,
            target_branch=target_branch,
            http_status=409,
        )
        return {
            "status": "skipped",
            "reason": "head-sha-drift",
            "http_status": 409,
            "merged": False,
            "pr_number": pr_number,
            "expected_head_sha": expected_head_sha,
            "observed_head_sha": observed_head_sha,
            "target_branch": target_branch,
        }
    if isinstance(result, dict) and result.get("http_status") == 409:
        log_guard_event(
            logger,
            "integration.head_sha_drift",
            "tracker responded with HTTP 409 for PR #%s; skipping merge",
            pr_number,
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            pr_number=pr_number,
            target_branch=target_branch,
            http_status=409,
        )
        return {
            "status": "skipped",
            "reason": "head-sha-drift",
            "http_status": 409,
            "merged": False,
            "pr_number": pr_number,
            "expected_head_sha": expected_head_sha,
            "observed_head_sha": observed_head_sha,
            "target_branch": target_branch,
        }
    return {
        "status": "merged",
        "merged": True,
        "pr_number": pr_number,
        "expected_head_sha": expected_head_sha,
        "target_branch": target_branch,
        "result": result,
    }


def open_final_integration_pr(
    *,
    epic_id: str,
    integration_branch: str,
    base_branch: str,
    draft: bool = True,
    open_pr_fn: _OpenPrFn,
) -> JsonObject:
    """Open the final epic PR from ``integration/*`` into ``base_branch`` with ``auto_merge=False``."""
    require_ticket_merge_target(integration_branch, base_branch)
    opened = open_pr_fn(
        head=integration_branch,
        base=base_branch,
        draft=draft,
        auto_merge=False,
    )
    if isinstance(opened, dict) and opened.get("auto_merge") is True:
        log_guard_event(
            logger,
            "integration.auto_merge_refused",
            "tracker returned auto_merge=true for final PR of epic %s into %r; rejecting",
            epic_id,
            base_branch,
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            epic_id=epic_id,
            base_branch=base_branch,
        )
        raise CoordinatorError(
            f"auto-merge of the final integration PR into {base_branch!r} is forbidden",
            remedy="leave the final integration PR open for explicit human merge",
        )
    return {
        "status": "awaiting_human_merge",
        "epic_id": epic_id,
        "integration_branch": integration_branch,
        "base_branch": base_branch,
        "draft": draft,
        "auto_merge": False,
        "pr": opened,
    }
