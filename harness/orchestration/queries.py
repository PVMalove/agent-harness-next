"""Public read-only orchestration queries for external boundaries (MCP server, tooling).

Keeps callers outside ``harness.orchestration`` decoupled from private workflow helpers and
CLI ``argparse.Namespace`` objects.
"""

from __future__ import annotations

from pathlib import Path

from harness.json_types import JsonObject
from harness.orchestration.core.constants import STATE_REL
from harness.orchestration.ledger.ledger_ops import (
    _load_batch,
    _load_context_package,
    repo_state,
)
from harness.orchestration.workflow.history import (
    _accepted_qa_for_candidate,
    _batch_for_ticket_branch,
    _context_package_summary,
    _validate_batch_integrity,
    _validate_context_package,
)


def read_accepted_qa(
    repo: Path,
    *,
    ticket: str,
    branch: str,
    candidate_commit: str,
) -> JsonObject:
    """Return the accepted QA outcome for ``candidate_commit``, or an error payload."""
    if not (repo / STATE_REL.parent).is_dir():
        return {"error": {"code": "orchestration_not_installed", "retryable": False}}
    root = (repo / STATE_REL).resolve()
    with repo_state(repo, root):
        batch = _batch_for_ticket_branch(root, ticket, branch, candidate_commit)
        report = _accepted_qa_for_candidate(root, batch, candidate_commit)
    return {
        "candidate_commit": candidate_commit,
        "batch_id": batch["batch_id"],
        "outcome": report["outcome"],
    }


def read_context_package(
    repo: Path,
    *,
    batch_id: str,
    package_id: str,
    section: str = "summary",
) -> JsonObject:
    """Return a validated immutable Context Package (full or requested section)."""
    root = (repo / STATE_REL).resolve()
    with repo_state(repo, root):
        batch = _load_batch(root, batch_id)
        _validate_batch_integrity(root, batch)
        package = _load_context_package(root, package_id)
        _validate_context_package(root, batch, package)
    if section == "full":
        return package
    data = (
        _context_package_summary(package) if section == "summary" else package[section]
    )
    return {
        "context_package_id": package["context_package_id"],
        "candidate_commit": package["candidate_commit"],
        section: data,
    }
