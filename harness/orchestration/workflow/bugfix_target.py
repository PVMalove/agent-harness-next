"""The target of a bugfix batch (#1542, R2 and R10): ``batch preflight --kind bugfix`` and
``batch release-branch``.

``select_bugfix_target`` is a pure function of a ticket snapshot, the request of ``/fix-bug
--target``, the released tags and the release branches on the remote. It never writes to the
tracker: it returns the ordered ``tracker_actions`` that the ``/fix-bug`` skill applies through the
tracker CLI after the human confirms them, as ``--ticket-rca-file`` does for ``batch auto-decide``.
Every stop is a ``CoordinatorError`` raised before any write.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import cast

from harness.orchestration.core.git_utils import (
    _git,
    _remote_branch_tip,
    git_environment,
    git_failure,
)
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _non_empty,
    _repo,
)
from harness.orchestration.workflow.integration import epic_integration_branch

BUG_LABEL = "type::bug"
HOTFIX_LABEL = "type::hotfix"
TYPE_PREFIX = "type::"
SPECS_LABEL = "status::specs"
DEFAULT_REMOTE = "origin"
RELEASE_PREFIX = "release/"
INTEGRATION_PREFIX = "integration/"
# The timeout of one read of the remote; ``ls-remote`` answers at once or the remote is down.
REMOTE_TIMEOUT_SECONDS = 60

_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
_LINE = re.compile(r"^(\d+)\.(\d+)$")
SNAPSHOT_SHAPE = (
    '{"ticket": "#N", "labels": [str], "body": str, "parent": null | {"ticket": "#E", '
    '"body": str}, "epics": [{"ticket": "#E", "body": str, "labels": [str], "state": str}]}'
)


def _released(tags: list[str]) -> list[tuple[int, int, int]]:
    """The ``vX.Y.Z`` tags as version triples; every other tag name is ignored."""
    versions: list[tuple[int, int, int]] = []
    for tag in tags:
        match = _TAG.match(tag)
        if match:
            versions.append((int(match[1]), int(match[2]), int(match[3])))
    return versions


def latest_line_tag(tags: list[str], line: str | None) -> tuple[str, str]:
    """The line ``X.Y`` and its newest tag ``vX.Y.Z``: of ``line``, or of the newest release."""
    versions = _released(tags)
    if not versions:
        raise CoordinatorError(
            "no release tag vX.Y.Z exists, so a hotfix has no released line to fix",
            remedy="release the project first, or treat the defect as type::bug of an epic",
        )
    if line is None:
        newest = max(versions)
    else:
        match = _LINE.match(line)
        wanted = (int(match[1]), int(match[2])) if match else None
        in_line = [version for version in versions if version[:2] == wanted]
        if not in_line:
            lines = sorted({version[:2] for version in versions})
            raise CoordinatorError(
                f"line {line} has no release tag; released lines: "
                + ", ".join(f"{major}.{minor}" for major, minor in lines),
                remedy="pass --target hotfix=<X.Y> with one of the released lines",
            )
        newest = max(in_line)
    major, minor, patch = newest
    return f"{major}.{minor}", f"v{major}.{minor}.{patch}"


def _type_label(labels: list[str]) -> str:
    types = [label for label in labels if label.startswith(TYPE_PREFIX)]
    if len(types) != 1 or types[0] not in (BUG_LABEL, HOTFIX_LABEL):
        found = ", ".join(types) or "none"
        raise CoordinatorError(
            f"a bugfix ticket needs exactly one label of {BUG_LABEL} or {HOTFIX_LABEL} and no "
            f"other {TYPE_PREFIX}* label; found: {found}",
            remedy=f"label the ticket {BUG_LABEL} (a bug of an epic) or {HOTFIX_LABEL} (a defect "
            "of a released line) and run /fix-bug again",
        )
    return types[0]


def _parse_request(request: str | None) -> tuple[str | None, str | None]:
    """The kind (``hotfix``/``integration``) and value of a ``/fix-bug --target`` request."""
    if request is None:
        return None, None
    if request == "hotfix":
        return "hotfix", None
    kind, separator, value = request.partition("=")
    if separator and kind == "hotfix" and _LINE.match(value):
        return "hotfix", value
    if (
        separator
        and kind == "integration"
        and value.startswith(INTEGRATION_PREFIX)
        and len(value) > len(INTEGRATION_PREFIX)
    ):
        return "integration", value
    raise CoordinatorError(
        f"unknown bugfix target {request!r}",
        remedy="pass --bugfix-target hotfix, hotfix=<X.Y> or integration=integration/<name>",
    )


def _is_open_specs_epic(epic: JsonObject) -> bool:
    labels = epic.get("labels")
    return (
        str(epic.get("state", "")).lower() == "open"
        and isinstance(labels, list)
        and SPECS_LABEL in labels
    )


def _integration_target(
    snapshot: JsonObject, branch: str | None
) -> tuple[str, JsonObject, list[JsonObject]]:
    """The integration branch, the epic and the tracker actions of a bug."""
    parent = snapshot.get("parent")
    if isinstance(parent, dict):
        epic_branch = epic_integration_branch(str(parent["body"]))
        if epic_branch is None:
            raise CoordinatorError(
                f"parent epic {parent['ticket']} names no branch in its ## Integration Branch "
                "section",
                remedy="record the epic's integration/<name> branch in its ## Integration Branch "
                "section and run /fix-bug again",
            )
        if branch is not None and branch != epic_branch:
            raise CoordinatorError(
                f"the ticket is a child of epic {parent['ticket']} with branch {epic_branch}; "
                f"--target names {branch}",
                remedy=f"drop --target or pass integration={epic_branch}; a bug is never "
                "re-attached to another epic",
            )
        return epic_branch, {"ticket": parent["ticket"], "attach": False}, []
    if branch is None:
        raise CoordinatorError(
            "the bug has no parent epic, so its integration branch is unknown",
            remedy="pass --target integration=<branch> of the epic the bug belongs to",
        )
    epics = snapshot.get("epics")
    found = [
        str(epic["ticket"])
        for epic in (epics if isinstance(epics, list) else [])
        if _is_open_specs_epic(epic)
        and epic_integration_branch(str(epic["body"])) == branch
    ]
    if len(found) != 1:
        listed = ", ".join(found) or "none"
        raise CoordinatorError(
            f"exactly one open {SPECS_LABEL} epic must name {branch} in its ## Integration "
            f"Branch section; found: {listed}",
            remedy="fix the epics' ## Integration Branch sections or attach the bug to its epic "
            "by hand, then run /fix-bug again",
        )
    epic = found[0]
    actions: list[JsonObject] = [
        {"action": "link-parent", "epic": epic},
        {
            "action": "append-section",
            "text": f"## Integration Branch\n\n- Branch: {branch}\n",
        },
    ]
    return branch, {"ticket": epic, "attach": True}, actions


def select_bugfix_target(
    snapshot: JsonObject,
    request: str | None,
    released_tags: list[str],
    remote_branches: list[str],
) -> JsonObject:
    """The target of the bugfix ticket ``snapshot`` and the actions a human confirms first.

    ``request`` is ``/fix-bug --target``: ``None``, ``hotfix``, ``hotfix=X.Y`` or
    ``integration=<branch>``. ``released_tags`` and ``remote_branches`` are the tag and branch
    names on the remote. A request against the label plans a label change."""
    current = _type_label(list(snapshot["labels"]))
    kind, value = _parse_request(request)
    if kind is None:
        kind = "hotfix" if current == HOTFIX_LABEL else "integration"
    required = HOTFIX_LABEL if kind == "hotfix" else BUG_LABEL
    confirmation: list[str] = []
    actions: list[JsonObject] = []
    if current != required:
        confirmation.append("target-override")
        actions.append({"action": "replace-label", "from": current, "to": required})
    release_branch: JsonObject | None = None
    if kind == "hotfix":
        line, tag = latest_line_tag(released_tags, value)
        target = f"{RELEASE_PREFIX}{line}"
        release_branch = {
            "name": target,
            "exists": target in remote_branches,
            "tag": tag,
        }
        parent = snapshot.get("parent")
        epic: JsonObject = {
            "ticket": parent["ticket"] if isinstance(parent, dict) else None,
            "attach": False,
        }
        if not release_branch["exists"]:
            confirmation.append("release-branch-create")
    else:
        target, epic, epic_actions = _integration_target(snapshot, value)
        if epic["attach"]:
            confirmation.append("epic-attach")
        actions.extend(epic_actions)
    return {
        "target_ref": target,
        "target_kind": kind,
        "label": {"current": current, "required": required},
        "epic": epic,
        "release_branch": release_branch,
        "confirmation_required": confirmation,
        "tracker_actions": actions,
    }


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _valid_snapshot(document: object) -> bool:
    if not isinstance(document, dict):
        return False
    parent = document.get("parent")
    epics = document.get("epics")
    return (
        set(document) == {"ticket", "labels", "body", "parent", "epics"}
        and isinstance(document["ticket"], str)
        and _strings(document["labels"])
        and isinstance(document["body"], str)
        and (
            parent is None
            or (
                isinstance(parent, dict)
                and set(parent) == {"ticket", "body"}
                and all(isinstance(parent[key], str) for key in parent)
            )
        )
        and isinstance(epics, list)
        and all(
            isinstance(epic, dict)
            and set(epic) == {"ticket", "body", "labels", "state"}
            and isinstance(epic["ticket"], str)
            and isinstance(epic["body"], str)
            and _strings(epic["labels"])
            and isinstance(epic["state"], str)
            for epic in epics
        )
    )


def read_ticket_snapshot(path: str, ticket: str) -> JsonObject:
    """The ticket snapshot the session wrote from the tracker for ``ticket``."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CoordinatorError(
            f"--ticket-file {path} is not a readable JSON file: {exc}",
            remedy=f"write {SNAPSHOT_SHAPE} from the tracker and run batch preflight again",
        ) from exc
    if not _valid_snapshot(document):
        raise CoordinatorError(
            f"--ticket-file {path} must be {SNAPSHOT_SHAPE}",
            remedy="write the ticket, its labels and body, its parent epic and the open "
            f"{SPECS_LABEL} epics from the tracker",
        )
    if document["ticket"] != ticket:
        raise CoordinatorError(
            f"--ticket-file {path} describes {document['ticket']}, not {ticket}",
            remedy=f"write the snapshot of {ticket} and run batch preflight again",
        )
    return cast(JsonObject, document)


def _ls_remote(repo: Path, remote: str, kind: str, pattern: str) -> list[str]:
    """The ref names under ``pattern`` on ``remote``, without their ``refs/<kind>/`` prefix."""
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "ls-remote", f"--{kind}", remote, pattern],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=REMOTE_TIMEOUT_SECONDS,
            env=git_environment(),
        )
    except subprocess.TimeoutExpired as exc:
        raise CoordinatorError(
            f"remote {remote!r} did not answer within {REMOTE_TIMEOUT_SECONDS} seconds",
            remedy=f"check connectivity to {remote!r} and retry",
        ) from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise git_failure(
            f"could not list {kind} of {remote!r}: {detail or 'unknown error'}",
            detail,
            remedy=f"check access to {remote!r} and retry",
        )
    prefix = f"refs/{kind}/"
    names: list[str] = []
    for line in result.stdout.splitlines():
        ref = line.split("\t", 1)[-1].strip()
        if ref.endswith("^{}") or not ref.startswith(prefix):
            continue
        names.append(ref.removeprefix(prefix))
    return names


def _released_tags(repo: Path, remote: str) -> list[str]:
    return _ls_remote(repo, remote, "tags", "refs/tags/v*")


def _release_branches(repo: Path, remote: str) -> list[str]:
    return _ls_remote(repo, remote, "heads", f"refs/heads/{RELEASE_PREFIX}*")


def create_release_branch(args: argparse.Namespace) -> JsonObject:
    """``batch release-branch``: create the missing ``release/X.Y`` on the remote from the newest
    tag of the line, after the human ``--confirmed-by`` said yes. An existing branch never moves.

    The push leases an empty ref: a branch someone created after the check is not overwritten."""
    repo = _repo(args)
    line = str(getattr(args, "line", "") or "")
    confirmed_by = getattr(args, "confirmed_by", None)
    remote = str(getattr(args, "remote", None) or DEFAULT_REMOTE)
    if not _LINE.match(line):
        raise CoordinatorError(
            f"--line {line!r} is not a release line X.Y",
            remedy="pass --line <X.Y>, the line of the hotfix target release/<X.Y>",
        )
    if not _non_empty(confirmed_by):
        raise CoordinatorError(
            "batch release-branch needs the human who confirmed the release branch",
            remedy="ask the human to confirm the branch and its tag, then pass --confirmed-by",
        )
    if remote.startswith("-"):
        raise CoordinatorError(
            f"--remote {remote!r} must not start with '-'", remedy="pass a remote name"
        )
    _, tag = latest_line_tag(_released_tags(repo, remote), line)
    branch = f"{RELEASE_PREFIX}{line}"
    existing = _remote_branch_tip(repo, remote, branch)
    if existing is not None:
        return {"branch": branch, "created": False, "sha": existing, "tag": tag}
    _git(repo, "fetch", remote, "--no-tags", "--", f"+refs/tags/{tag}:refs/tags/{tag}")
    sha = _git(repo, "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}")
    _git(
        repo,
        "push",
        f"--force-with-lease=refs/heads/{branch}:",
        remote,
        f"{sha}:refs/heads/{branch}",
    )
    return {
        "branch": branch,
        "confirmed_by": str(confirmed_by).strip(),
        "created": True,
        "sha": sha,
        "tag": tag,
    }


def bugfix_target_preflight(args: argparse.Namespace) -> JsonObject | None:
    """The ``bugfix_target`` section of ``batch preflight --kind bugfix``, or ``None`` without
    the kind. The bugfix flags never pass silently without it."""
    kind = getattr(args, "kind", None)
    request = getattr(args, "bugfix_target", None)
    ticket_file = getattr(args, "ticket_file", None)
    if kind is None:
        if request is not None or ticket_file is not None:
            raise CoordinatorError(
                "--bugfix-target and --ticket-file describe a bugfix batch and need --kind bugfix",
                remedy="pass --kind bugfix, or drop --bugfix-target and --ticket-file",
            )
        return None
    if not _non_empty(ticket_file):
        raise CoordinatorError(
            "batch preflight --kind bugfix needs --ticket-file",
            remedy=f"write {SNAPSHOT_SHAPE} from the tracker and pass it as --ticket-file",
        )
    snapshot = read_ticket_snapshot(str(ticket_file), str(args.ticket).strip())
    # The label and the request stop before the remote is read.
    _type_label(list(snapshot["labels"]))
    _parse_request(request)
    repo = _repo(args)
    return select_bugfix_target(
        snapshot,
        request,
        _released_tags(repo, DEFAULT_REMOTE),
        _release_branches(repo, DEFAULT_REMOTE),
    )
