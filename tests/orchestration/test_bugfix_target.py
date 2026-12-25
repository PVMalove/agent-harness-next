"""The bugfix target (#1542, R2): ``select_bugfix_target`` chooses the target of a bug or a hotfix
from a ticket snapshot, and ``batch preflight --kind bugfix`` shows it with the tracker actions a
human confirms before ``batch create``."""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

import pytest

from harness.orchestration import coordinator
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.workflow import batch, bugfix_target
from harness.orchestration.workflow.bugfix_target import select_bugfix_target

from ._coordinator_harness import _ns

TAGS = ["v2.0.0", "v2.1.0", "v2.1.3", "v2.2.0", "v2.2.3", "v2.10.0-rc1", "nightly"]
EPIC_BODY = "Epic text.\n\n## Integration Branch\n\n- Branch: integration/epic-x\n"


def _epic(
    ticket: str, branch: str = "integration/epic-x", **overrides: object
) -> JsonObject:
    epic: JsonObject = {
        "ticket": ticket,
        "body": f"## Integration Branch\n\n- Branch: {branch}\n",
        "labels": ["status::specs"],
        "state": "open",
    }
    epic.update(overrides)
    return epic


def _snapshot(labels: list[str], **overrides: object) -> JsonObject:
    snapshot: JsonObject = {
        "ticket": "#7",
        "labels": labels,
        "body": "The parser drops the last line.",
        "parent": None,
        "epics": [],
    }
    snapshot.update(overrides)
    return snapshot


def _select(
    snapshot: JsonObject, request: str | None = None, branches: list[str] | None = None
) -> JsonObject:
    return select_bugfix_target(snapshot, request, TAGS, branches or [])


def test_bugfix_target_hotfix_without_a_line_takes_the_latest_released_line() -> None:
    result = _select(_snapshot(["type::hotfix"]))

    assert result["target_ref"] == "release/2.2"
    assert result["target_kind"] == "hotfix"
    assert result["release_branch"] == {
        "name": "release/2.2",
        "exists": False,
        "tag": "v2.2.3",
    }
    assert result["confirmation_required"] == ["release-branch-create"]
    assert result["tracker_actions"] == []


def test_bugfix_target_hotfix_with_a_line_takes_that_line_and_an_existing_branch() -> (
    None
):
    result = _select(_snapshot(["type::hotfix"]), "hotfix=2.1", ["release/2.1"])

    assert result["target_ref"] == "release/2.1"
    assert result["release_branch"] == {
        "name": "release/2.1",
        "exists": True,
        "tag": "v2.1.3",
    }
    assert result["confirmation_required"] == []


def test_bugfix_target_hotfix_of_an_unreleased_line_stops_with_the_released_lines() -> (
    None
):
    with pytest.raises(CoordinatorError) as stopped:
        _select(_snapshot(["type::hotfix"]), "hotfix=3.0")

    assert "2.0, 2.1, 2.2" in stopped.value.message


def test_bugfix_target_hotfix_without_any_release_tag_stops() -> None:
    with pytest.raises(CoordinatorError):
        select_bugfix_target(_snapshot(["type::hotfix"]), None, ["nightly"], [])


def test_bugfix_target_bug_with_an_epic_takes_its_integration_branch() -> None:
    parent = {"ticket": "#3", "body": EPIC_BODY}
    result = _select(_snapshot(["type::bug"], parent=parent))

    assert result["target_ref"] == "integration/epic-x"
    assert result["target_kind"] == "integration"
    assert result["epic"] == {"ticket": "#3", "attach": False}
    assert result["release_branch"] is None
    assert result["confirmation_required"] == []
    assert result["tracker_actions"] == []


def test_bugfix_target_bug_with_an_epic_refuses_another_integration_branch() -> None:
    parent = {"ticket": "#3", "body": EPIC_BODY}
    with pytest.raises(CoordinatorError) as stopped:
        _select(
            _snapshot(["type::bug"], parent=parent), "integration=integration/other"
        )

    assert "#3" in stopped.value.message


def test_bugfix_target_bug_without_an_epic_and_without_a_target_stops() -> None:
    with pytest.raises(CoordinatorError) as stopped:
        _select(_snapshot(["type::bug"]))

    assert "--target integration=" in stopped.value.remedy


def test_bugfix_target_two_epics_for_the_branch_stop_with_an_enumeration() -> None:
    snapshot = _snapshot(
        ["type::bug"], epics=[_epic("#3"), _epic("#5"), _epic("#6", "integration/y")]
    )
    with pytest.raises(CoordinatorError) as stopped:
        _select(snapshot, "integration=integration/epic-x")

    assert "#3, #5" in stopped.value.message


def test_bugfix_target_no_epic_for_the_branch_stops() -> None:
    snapshot = _snapshot(
        ["type::bug"],
        epics=[_epic("#3", state="closed"), _epic("#5", labels=["status::done"])],
    )
    with pytest.raises(CoordinatorError):
        _select(snapshot, "integration=integration/epic-x")


@pytest.mark.parametrize(
    "labels",
    [
        [],
        ["type::feature"],
        ["type::bug", "type::hotfix"],
        ["type::bug", "type::feature"],
    ],
)
def test_bugfix_target_a_label_other_than_bug_or_hotfix_stops(
    labels: list[str],
) -> None:
    with pytest.raises(CoordinatorError) as stopped:
        _select(_snapshot(labels), "hotfix")

    assert (
        "type::bug" in stopped.value.message and "type::hotfix" in stopped.value.message
    )


def test_bugfix_target_a_target_against_the_label_plans_a_label_change() -> None:
    result = _select(_snapshot(["type::bug"]), "hotfix", ["release/2.2"])

    assert result["label"] == {"current": "type::bug", "required": "type::hotfix"}
    assert result["confirmation_required"] == ["target-override"]
    assert result["tracker_actions"] == [
        {"action": "replace-label", "from": "type::bug", "to": "type::hotfix"}
    ]


@pytest.mark.parametrize(
    "request_value", ["bug", "hotfix=2", "integration=main", "integration="]
)
def test_bugfix_target_an_unknown_request_stops(request_value: str) -> None:
    with pytest.raises(CoordinatorError):
        _select(_snapshot(["type::bug"]), request_value)


class FakeTracker:
    """Applies the ``tracker_actions`` of a selection to a ticket snapshot, as the skill does
    through the tracker CLI."""

    def __init__(self, snapshot: JsonObject) -> None:
        self.snapshot = copy.deepcopy(snapshot)

    def apply(self, actions: list[JsonObject]) -> None:
        for action in actions:
            if action["action"] == "replace-label":
                labels = [
                    label
                    for label in self.snapshot["labels"]
                    if label != action["from"]
                ]
                self.snapshot["labels"] = [*labels, action["to"]]
            elif action["action"] == "link-parent":
                epic = next(
                    e for e in self.snapshot["epics"] if e["ticket"] == action["epic"]
                )
                self.snapshot["parent"] = {
                    "ticket": epic["ticket"],
                    "body": epic["body"],
                }
            elif action["action"] == "append-section":
                self.snapshot["body"] = f"{self.snapshot['body']}\n\n{action['text']}"
            else:  # pragma: no cover - a new action needs a new branch here
                raise AssertionError(action)


def test_bugfix_target_a_confirmed_epic_attach_leaves_a_parent_and_a_section_without_actions() -> (
    None
):
    tracker = FakeTracker(
        _snapshot(["type::bug"], epics=[_epic("#3"), _epic("#6", "integration/y")])
    )
    planned = _select(tracker.snapshot, "integration=integration/epic-x")

    assert planned["confirmation_required"] == ["epic-attach"]
    assert planned["epic"] == {"ticket": "#3", "attach": True}
    tracker.apply(planned["tracker_actions"])

    again = _select(tracker.snapshot, "integration=integration/epic-x")
    assert tracker.snapshot["parent"]["ticket"] == "#3"
    assert (
        "## Integration Branch\n\n- Branch: integration/epic-x"
        in tracker.snapshot["body"]
    )
    assert again["target_ref"] == planned["target_ref"] == "integration/epic-x"
    assert again["tracker_actions"] == []
    assert again["confirmation_required"] == []


def _preflight_args(
    tmp_path: Path, snapshot: JsonObject | None, **overrides: object
) -> argparse.Namespace:
    ticket_file = tmp_path / "ticket.json"
    if snapshot is not None:
        ticket_file.write_text(json.dumps(snapshot), encoding="utf-8")
    values: dict[str, object] = {
        "repo": str(tmp_path),
        "ticket": "#7",
        "kind": "bugfix",
        "bugfix_target": None,
        "ticket_file": str(ticket_file),
    }
    values.update(overrides)
    return _ns(**values)


def test_bugfix_target_preflight_reads_the_snapshot_and_the_remote_facts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bugfix_target, "_released_tags", lambda repo, remote: TAGS)
    monkeypatch.setattr(bugfix_target, "_release_branches", lambda repo, remote: [])
    args = _preflight_args(tmp_path, _snapshot(["type::hotfix"]))

    result = bugfix_target.bugfix_target_preflight(args)

    assert result is not None and result["target_ref"] == "release/2.2"


def test_bugfix_target_preflight_refuses_a_foreign_or_malformed_snapshot(
    tmp_path: Path,
) -> None:
    for snapshot in (_snapshot(["type::bug"], ticket="#8"), {"ticket": "#7"}, None):
        with pytest.raises(CoordinatorError):
            bugfix_target.bugfix_target_preflight(_preflight_args(tmp_path, snapshot))


def test_bugfix_target_flags_without_the_kind_are_refused(tmp_path: Path) -> None:
    for overrides in ({"bugfix_target": "hotfix"}, {"ticket_file": "x.json"}):
        with pytest.raises(CoordinatorError):
            bugfix_target.bugfix_target_preflight(
                _preflight_args(tmp_path, None, kind=None, **overrides)
            )
    assert (
        bugfix_target.bugfix_target_preflight(
            _preflight_args(tmp_path, None, kind=None, ticket_file=None)
        )
        is None
    )


def test_bugfix_target_batch_preflight_parses_the_bugfix_flags() -> None:
    args = coordinator.parser().parse_args(
        [
            "batch",
            "preflight",
            "--ticket",
            "#7",
            "--definition-of-done",
            "x",
            "--kind",
            "bugfix",
            "--bugfix-target",
            "hotfix=2.1",
            "--ticket-file",
            "t.json",
        ]
    )
    assert (args.kind, args.bugfix_target, args.ticket_file) == (
        "bugfix",
        "hotfix=2.1",
        "t.json",
    )
    assert args.handler is coordinator.preflight_batch


def test_bugfix_target_batch_preflight_stops_on_the_label_before_the_scope(
    tmp_path: Path,
) -> None:
    args = _preflight_args(tmp_path, _snapshot(["type::feature"]))
    args.definition_of_done = ["fix"]

    with pytest.raises(CoordinatorError) as stopped:
        batch.preflight_batch(args)

    assert "type::hotfix" in stopped.value.message
