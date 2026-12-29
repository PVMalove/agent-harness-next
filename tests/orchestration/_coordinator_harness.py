"""Shared fixtures and test bases for coordinator integration test suites.

Split out of ``test_coordinator.py`` so thematic coordinator suites can run in parallel
without duplicating setup or triggering duplicate test collection.
"""

from __future__ import annotations
import argparse
import atexit
import contextlib
import errno
import hashlib
import io
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar, cast
from unittest import mock
from harness.orchestration import (
    contract,
    coordinator,
    operational_guards,
    qa_lane,
)
from harness.orchestration.core import config, constants, git_utils, utils, workspace
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.ledger import (
    BatchRecord,
    DispatchStatusRecord,
    LifecycleLedger,
    PlanRecord,
    ledger_ops,
)
from harness.orchestration.workflow import (
    carried_items,
    commit_plan,
    decisions,
    dispatch,
    history,
)
from tests.core.test_uninstall import copy_installed_repo
from .legacy_state import runs_on_file_ledger, seed_file_ledger
from .runtime_store_support import (
    StoreRecords,
    bind_store_view_for,
    serve_new_project_for,
)

ORCHESTRATION_ROOT = Path(__file__).resolve().parents[2] / "harness" / "orchestration"

# The structured evidence of a tool that blocked a legitimate role action (issue #500).
TOOLING_BLOCKER = {
    "tool": "PreToolUse:Bash hook block-scratch-outside-docs-tasks.sh",
    "command": "python -m pytest -q tests/orchestration/test_coordinator.py",
    "message": "Blocked: writes outside docs/tasks are not allowed",
}


def with_spec_criteria(brief: JsonObject, review: object) -> object:
    """A full review whose Spec axis states no criteria meets each brief criterion.

    Tests that are not about the criteria get the required rows; a test that states its own
    criteria, or a delta review, keeps its review as written."""
    spec = review.get("spec") if isinstance(review, dict) else None
    if (
        not isinstance(review, dict)
        or not isinstance(spec, dict)
        or "criteria" in spec
        or brief.get("delta_review_of") is not None
        or not brief.get("definition_of_done")
    ):
        return review
    rows = [
        {"criterion": criterion, "status": "met", "evidence": "verified by the test"}
        for criterion in cast(list[str], brief["definition_of_done"])
    ]
    return {**review, "spec": {**spec, "criteria": rows}}


# One brief item a read-only role left undone (issue #501).
INCOMPLETE_ITEM = {
    "brief_item": "Map the rollback path into the commit plan",
    "reason": "The rollback module was out of the Context Package",
    "target_role": "developer",
}


def _git(repo: Path, *arguments: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(arguments)} failed: {result.stderr or result.stdout}"
        )
    return result.stdout.strip()


def _ns(**values: object) -> argparse.Namespace:
    return argparse.Namespace(**values)


DEVELOPER_SKILL_SOURCE = (
    Path(__file__).resolve().parents[2]
    / "skills"
    / "first-party"
    / "engineering"
    / "developer"
    / "SKILL.md"
)


def _install_developer_skill(repo: Path) -> Path:
    """The developer skill installed where engineering-suite puts it; a developer send needs it."""
    installed = repo / ".harness" / "skills" / "developer" / "SKILL.md"
    installed.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DEVELOPER_SKILL_SOURCE, installed)
    return installed


def _init_repo(tmp: Path) -> Path:
    """A minimal git repository with an 'origin' remote, a zero-config `.harness/project.json`, a
    real architect role manifest and the seed files the context builder needs -- everything
    ``create_batch``/``create_dispatch`` touch for real, with no mocked git or filesystem calls."""
    origin = tmp / "origin.git"
    _git(tmp, "init", "--bare", str(origin))

    repo = tmp / "work"
    repo.mkdir()
    _git(repo, "init")
    # A detached auto maintenance after a push or commit writes maintenance.lock while setUp
    # copies the template, and copytree fails on the vanished file.
    for path in (origin, repo):
        _git(path, "config", "maintenance.auto", "false")
        _git(path, "config", "gc.auto", "0")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    (repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    (repo / "README.md").write_text("# Readme\n", encoding="utf-8")
    (repo / ".harness").mkdir()
    (repo / ".harness" / "project.json").write_text(
        json.dumps({"qa_gate_commands": ["true"]}),
        encoding="utf-8",
    )
    roles_dst = repo / ".harness" / "orchestration" / "roles"
    roles_dst.mkdir(parents=True)
    architect_manifest = (ORCHESTRATION_ROOT / "roles" / "architect.md").read_text(
        encoding="utf-8"
    )
    (roles_dst / "architect.md").write_text(architect_manifest, encoding="utf-8")
    _install_developer_skill(repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "seed")
    _git(repo, "branch", "-M", "master")
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "origin", "master")
    return repo


# A routing-table row the coordinator refuses: a read-only stage whose report proves no code
# defect never sends a developer back (``UnprovenFailureError``). The first element is the failure
# domain the refusal carries.
REFUSED = "refused"

REFUSED_UNKNOWN = ("unknown", None, None, REFUSED)

REFUSED_NOT_CODE = ("infrastructure", None, None, REFUSED)


class CoordinatorLedgerMigrationBase(unittest.TestCase):
    """TDD seeds for the #195 migration, run against real git + a real LifecycleLedger.

    The file ledger is the subject, so the state is a ledger of installation 1.x (ADR 0036)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp = Path(self._tmp.name)
        self.repo = _init_repo(self.tmp)
        self.state_dir = self.tmp / "state"
        seed_file_ledger(self.state_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _records_root(self) -> Path:
        root = ledger_ops._state_root(
            _ns(repo=str(self.repo), state_dir=str(self.state_dir)), self.repo
        )
        return LifecycleLedger(root).records_root()

    def _create_batch(
        self,
        ticket: str = "#195",
        branch: str = "feature/issue-195-thing",
        goal: str | None = None,
    ) -> JsonObject:
        worktree_path = self.tmp / "worktree"
        if not worktree_path.exists():
            _git(
                self.repo, "worktree", "add", "-b", branch, str(worktree_path), "master"
            )
        args = _ns(
            repo=str(self.repo),
            state_dir=str(self.state_dir),
            ticket=ticket,
            goal=goal,
            branch=branch,
            worktree=str(worktree_path),
            allowed_path=["**"],
            integration_ref="master",
            definition_of_done=["do the thing"],
            prohibited_change=["secrets"],
            required_gate=None,
            dependency=None,
            expected_file=["services/x.py"],
            expected_service=["core"],
            expected_changed_lines=10,
            expected_context_tokens=None,
        )
        return coordinator.create_batch(args)

    def _approve_batch(self, batch_id: str) -> JsonObject:
        return coordinator.approve_batch(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                batch=batch_id,
                approved_by="Malove",
                approved_at="2026-09-17T00:00:00+00:00",
            )
        )

    def _create_architect_dispatch(self, batch_id: str) -> JsonObject:
        fields = {
            "repo": str(self.repo),
            "state_dir": str(self.state_dir),
            "batch": batch_id,
            "role": "architect",
            "runtime": "claude",
            "purpose": "work",
            "candidate_commit": None,
            "delta_review_of": None,
            "model": "sonnet",
            "effort": "high",
        }
        proposal = coordinator.create_dispatch(_ns(propose=True, **fields))
        return coordinator.create_dispatch(
            _ns(
                transition_digest=proposal["transition_digest"],
                approved_by="Malove",
                approved_at="2026-09-17T00:00:00+00:00",
                **fields,
            )
        )

    def _telemetry_payload(
        self,
        dispatch_id: str,
        *,
        max_context_tokens: int | None = None,
        recorded_at: str = "2026-09-18T00:00:00+00:00",
        session_kind: str = "worker",
    ) -> JsonObject:
        return {
            "dispatch_id": dispatch_id,
            "session_kind": session_kind,
            "input_tokens": 100,
            "output_tokens": 50,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "max_context_tokens": max_context_tokens,
            "tool_calls": 1,
            "tool_output_bytes": 10,
            "poll_turns": 1,
            "restart_reason": "none",
            "recorded_at": recorded_at,
        }

    def _record_telemetry(self, payload: JsonObject) -> JsonObject:
        path = self.tmp / f"telemetry-{uuid.uuid4()}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return coordinator.record_telemetry(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                file=str(path),
            )
        )

    def _pinned_compact_submit(
        self, snapshot_entry: str
    ) -> tuple[list[str], list[str]]:
        """The worker's compact submit and the command that re-runs it on a pinned snapshot whose
        coordinator entry point is ``snapshot_entry``."""
        (self.repo / ".harness" / "orchestration" / "coordinator.py").write_text(
            snapshot_entry, encoding="utf-8"
        )
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch_id = self._create_architect_dispatch(batch["batch_id"])["dispatch_id"]
        payload = workspace._prepare_agent_inbox(self.repo) / f"{dispatch_id}.json"
        payload.write_text(json.dumps({"dispatch_id": dispatch_id}), encoding="utf-8")
        (
            self.repo / ".harness" / "orchestration" / "roles" / "architect.md"
        ).write_text("reinstalled\n", encoding="utf-8")
        submit = ["--repo", str(self.repo), "report", "submit", "--compact"]
        submit += ["--file", str(payload)]
        args = _ns(
            repo=str(self.repo),
            state_dir=str(self.state_dir),
            file=str(payload),
            compact=True,
        )
        with mock.patch.object(sys, "argv", ["coordinator.py", *submit]):
            command = coordinator.pinned_runtime_command(args)
        assert command is not None
        return submit, command[4:]

    @staticmethod
    def _scoped_write_report(changed: list[str]) -> tuple[JsonObject, JsonObject]:
        report: JsonObject = {
            "dispatch_id": "dispatch-123",
            "ticket": "#633",
            "role": "developer",
            "outcome": "completed",
            "output": "done",
            "commit_sha": "a" * 40,
            "changed_files": changed,
            "checks_run": [{"command": "true", "result": "pass", "evidence": "passed"}],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
            "next_coordinator_action": "accept",
            "report_language": "ru",
        }
        dispatch: JsonObject = {
            "dispatch_id": "dispatch-123",
            "ticket": "#633",
            "role": "developer",
            "verification_commands": ["true"],
            "write_paths": ["services/a.py", "docs/**"],
        }
        return report, dispatch

    def _configure_project(self, **extra: object) -> None:
        """Turn the zero-config test repository into a configured one: a real `.harness/orchestration.json`
        (architect + the mandatory code-review assignment) plus the role manifests it validates against."""
        roles_dir = self.repo / ".harness" / "orchestration" / "roles"
        (roles_dir / "code-review.md").write_text(
            (ORCHESTRATION_ROOT / "roles" / "code-review.md").read_text(
                encoding="utf-8"
            ),
            encoding="utf-8",
        )
        runtime = {"claude": {"profiles": ["p"], "model": "sonnet", "effort": "high"}}
        config = {
            "provider_profiles": {
                "p": {
                    "capabilities": ["architecture-analysis", "code-review"],
                    "fallback": [],
                    "known_limitations": ["none"],
                }
            },
            "assignment_plans": {
                "architect": {"zone": "repository", "runtimes": runtime},
                "code-review": {"zone": "repository", "runtimes": runtime},
            },
            "backend_zones": {"repository": {"paths": ["**"]}},
            "concurrency_budget": 1,
            "verification_commands": ["true"],
            **extra,
        }
        (self.repo / ".harness" / "orchestration.json").write_text(
            json.dumps(config), encoding="utf-8"
        )
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "configure orchestration")
        _git(self.repo, "push", "origin", "master")

    def _rewritten_brief_validation(
        self,
        batch_id: str,
        dispatch_id: str,
        drop: set[str],
        **replace: object,
    ) -> None:
        """Rewrite a stored brief the way an older coordinator wrote it (fields dropped or replaced, integrity
        hash recomputed) and run the real `_validate_dispatch` against it."""
        root = ledger_ops._state_root(
            _ns(repo=str(self.repo), state_dir=str(self.state_dir)), self.repo
        )
        record = coordinator._read_object(
            self._records_root() / "dispatches" / f"{dispatch_id}.json", "dispatch"
        )
        brief = {key: value for key, value in record.items() if key not in drop}
        brief.update(replace)
        # An older coordinator pinned no hook policy and bound neither it nor the tool list.
        brief.pop("hook_policy_sha256", None)
        transition = {
            field: value
            for field, value in brief["transition"].items()
            if field not in {"hook_policy_sha256", "allowed_tools_sha256"}
        }
        digest = operational_guards.transition_digest(transition)
        brief["transition"] = transition
        brief["transition_digest"] = digest
        brief["coordinator_approval"] = {
            **brief["coordinator_approval"],
            "transition_digest": digest,
        }
        batch = ledger_ops._load_batch(root, batch_id)
        entry = next(
            item for item in batch["dispatches"] if item["dispatch_id"] == dispatch_id
        )
        entry["brief_sha256"] = hashlib.sha256(
            utils._canonical(brief).encode("utf-8")
        ).hexdigest()
        coordinator._validate_dispatch(
            self.repo, coordinator._config(self.repo), root, batch, brief
        )

    def _set_project_hook_policy(self, value: object) -> None:
        path = self.repo / ".harness" / "project.json"
        project = json.loads(path.read_text(encoding="utf-8"))
        project["hook_policy"] = value
        path.write_text(json.dumps(project), encoding="utf-8")

    def _architect_dispatch_fields(self, batch_id: str) -> JsonObject:
        return {
            "repo": str(self.repo),
            "state_dir": str(self.state_dir),
            "batch": batch_id,
            "role": "architect",
            "runtime": "claude",
            "purpose": "work",
            "candidate_commit": None,
            "delta_review_of": None,
            "model": "sonnet",
            "effort": "high",
        }

    def _tool_policy_health(self, tool_policy: object) -> list[str]:
        path = self.tmp / "orchestration.json"
        path.write_text(
            json.dumps(
                {
                    "provider_profiles": {},
                    "assignment_plans": {},
                    "backend_zones": {},
                    "concurrency_budget": 1,
                    "verification_commands": [],
                    "tool_policy": tool_policy,
                }
            ),
            encoding="utf-8",
        )
        return contract.health_problems(path, ORCHESTRATION_ROOT / "roles")

    def _operational_health(self, **sections: object) -> list[str]:
        path = self.tmp / "orchestration.json"
        path.write_text(
            json.dumps(
                {
                    "provider_profiles": {},
                    "assignment_plans": {},
                    "backend_zones": {},
                    "concurrency_budget": 1,
                    "verification_commands": [],
                    **sections,
                }
            ),
            encoding="utf-8",
        )
        return contract.health_problems(path, ORCHESTRATION_ROOT / "roles")

    def _ledger(self) -> LifecycleLedger:
        return LifecycleLedger(
            ledger_ops._state_root(
                _ns(repo=str(self.repo), state_dir=str(self.state_dir)), self.repo
            )
        )

    def _create_batch_args(self, **overrides: object) -> argparse.Namespace:
        values: dict[str, object] = {
            "repo": str(self.repo),
            "state_dir": str(self.state_dir),
            "ticket": "#195",
            "branch": "feature/issue-195-thing",
            "worktree": str(self.tmp / "worktree"),
            "allowed_path": ["**"],
            "integration_ref": "master",
            "definition_of_done": ["do the thing"],
            "prohibited_change": ["secrets"],
            "required_gate": None,
            "dependency": None,
            "expected_file": ["services/x.py"],
            "expected_service": ["core"],
            "expected_changed_lines": 10,
            "expected_context_tokens": None,
        }
        values.update(overrides)
        return _ns(**values)

    def _self_report(self, dispatch_id: str, **overrides: object) -> JsonObject:
        values: dict[str, object] = {
            "repo": str(self.repo),
            "state_dir": str(self.state_dir),
            "dispatch": dispatch_id,
            "model": "sonnet",
            "worktree": str(self.tmp / "worktree"),
        }
        values.update(overrides)
        return coordinator.self_report_dispatch(_ns(**values))

    def _approved_architect_dispatch(self) -> JsonObject:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])
        status_path = (
            self._records_root() / "dispatch-status" / f"{dispatch['dispatch_id']}.json"
        )
        status = json.loads(status_path.read_text(encoding="utf-8"))
        status["state"] = "dispatched"
        status_path.write_text(json.dumps(status), encoding="utf-8")
        return coordinator._read_object(
            self._records_root() / "dispatches" / f"{dispatch['dispatch_id']}.json",
            "dispatch",
        )


class CoordinatorRetryRoutingBase(unittest.TestCase):
    """``batch decide --decision retry|abandon`` routing, against a real ledger and real git.

    Every stage is reached through the coordinator's public functions (architect -> developer ->
    risk assessment -> code-review -> QA -> publish). Only the clean-room QA lane and the publish
    boundary never run as a worker session here, so their reports are staged the way those two
    components persist them.
    """

    # The case runs on a file ledger of installation 1.x instead of the runtime store when
    # true (ADR 0036, section 5); set it before setUp, or mark the test `@file_ledger_source`.
    file_ledger: bool = False

    APPROVED_AT = "2026-09-17T00:00:00+00:00"

    _template: ClassVar[Path | None] = None

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._template_root()

    @classmethod
    def _template_root(cls) -> Path:
        """``origin.git`` and ``work`` with the seed and roles commits, built once per process.

        Other test modules call ``setUp`` on a bare instance without ``setUpClass``, so the
        template is also built on first use; it is removed when the process exits.
        """
        if cls._template is None:
            root = Path(tempfile.mkdtemp(prefix="routing-template-"))
            atexit.register(shutil.rmtree, root, ignore_errors=True)
            repo = _init_repo(root)
            roles = repo / ".harness" / "orchestration" / "roles"
            for name in ("developer", "verification", "code-review", "qa", "mutation-qa"):
                (roles / f"{name}.md").write_text(
                    (ORCHESTRATION_ROOT / "roles" / f"{name}.md").read_text(
                        encoding="utf-8"
                    ),
                    encoding="utf-8",
                )
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "roles")
            _git(repo, "push", "origin", "master")
            cls._template = root
        return cls._template

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp = Path(self._tmp.name)
        template = self._template_root()
        for name in ("origin.git", "work"):
            copy_installed_repo(template / name, self.tmp / name)
        self.repo = self.tmp / "work"
        # Git spells the path in its config its own way (forward slashes on Windows), so the
        # origin of the copy is set through Git rather than by rewriting the config text.
        _git(self.repo, "remote", "set-url", "origin", str(self.tmp / "origin.git"))
        # The copied index still holds the template files' inode and ctime stat data.
        _git(self.repo, "update-index", "-q", "--refresh")
        # A new project works on the runtime store (ADR 0036): a copy of the store `init` makes,
        # its own `serve`, and one read view bound for the test. A test of publish or of the file
        # ledger itself runs on a ledger of installation 1.x (`file_ledger_source`).
        self.state_dir = self.repo / ".harness" / "orchestration" / "state"
        self._store_records: StoreRecords | None = None
        # Its own stack, not addCleanup: `_reset` and the fixtures of other modules call tearDown
        # by hand, and the patches a test made before `_reset` must outlive it.
        self._store_stack = contextlib.ExitStack()
        if runs_on_file_ledger(self):
            self.state_dir = self.tmp / "state"
            seed_file_ledger(self.state_dir)
        else:
            register = self._store_stack.callback
            serve_new_project_for(self, self.repo, register=register)
            self._store_records = bind_store_view_for(
                self, self.repo, register=register
            )
        self.worktree = self.tmp / "worktree"
        self.branch = "feature/issue-244-routing"

    def tearDown(self) -> None:
        # The runtime of the store and the bound view stop here.
        self._store_stack.close()
        self._tmp.cleanup()

    def _reset(self) -> None:
        """A clean repository for the next ``subTest``."""
        self.tearDown()
        self.setUp()

    # -- plumbing -----------------------------------------------------------------------------

    def _args(self, **values: object) -> argparse.Namespace:
        return _ns(repo=str(self.repo), state_dir=str(self.state_dir), **values)

    def _approval(self) -> JsonObject:
        return {"approved_by": "Malove", "approved_at": self.APPROVED_AT}

    def _records(self) -> Path:
        if self._store_records is None:
            return LifecycleLedger(
                ledger_ops._state_root(self._args(), self.repo)
            ).records_root()
        return self._store_records()

    def _stored(self, path: Path | str) -> Path:
        """The file of ``path``, a record path a coordinator answer names."""
        if self._store_records is None:
            return Path(path)
        return self._store_records.stored(path)

    def _batch_record(self, batch_id: str) -> JsonObject:
        return coordinator._read_object(
            self._records() / "batches" / f"{batch_id}.json", "batch"
        )

    def _batch_plan(self) -> JsonObject:
        return {
            "ticket": "#244",
            "branch": self.branch,
            "worktree": str(self.worktree),
            "allowed_path": ["**"],
            "integration_ref": "master",
            "definition_of_done": ["route retries by cause"],
            "prohibited_change": ["secrets"],
            "required_gate": None,
            "dependency": None,
            "expected_file": ["services/x.py"],
            "expected_service": ["core"],
            "expected_changed_lines": 10,
            "expected_context_tokens": None,
        }

    def _create_batch(
        self,
        *,
        definition_of_done: list[str] | None = None,
        integration_ref: str | None = None,
        expected_files: list[str] | None = None,
    ) -> JsonObject:
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            self.branch,
            str(self.worktree),
            "master",
        )
        plan = self._batch_plan()
        if integration_ref is not None:
            plan["integration_ref"] = integration_ref
        if expected_files is not None:
            plan["expected_file"] = expected_files
        if definition_of_done is not None:
            plan["definition_of_done"] = definition_of_done
        batch = coordinator.create_batch(self._args(**plan))
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )
        self.batch_id = batch["batch_id"]
        return batch

    def _proposal_fields(
        self, batch_id: str, role: str, purpose: str, candidate: str | None
    ) -> JsonObject:
        return {
            "batch": batch_id,
            "role": role,
            "runtime": "claude",
            "purpose": purpose,
            "candidate_commit": candidate,
            "delta_review_of": None,
            "model": "sonnet",
            "effort": "high",
        }

    def _propose(
        self,
        batch_id: str,
        role: str,
        *,
        purpose: str = "work",
        candidate: str | None = None,
    ) -> JsonObject:
        """The dry run a human approves: the canonical transition and its digest, no brief written."""
        return coordinator.create_dispatch(
            self._args(
                propose=True,
                **self._proposal_fields(batch_id, role, purpose, candidate),
            )
        )

    def _dispatch(
        self,
        batch_id: str,
        role: str,
        *,
        purpose: str = "work",
        candidate: str | None = None,
        digest: str | None = None,
    ) -> JsonObject:
        fields = self._proposal_fields(batch_id, role, purpose, candidate)
        if digest is None:
            digest = self._propose(
                batch_id, role, purpose=purpose, candidate=candidate
            )["transition_digest"]
        return coordinator.create_dispatch(
            self._args(transition_digest=digest, **fields, **self._approval())
        )

    @contextlib.contextmanager
    def _read_only(self, directory: Path) -> Iterator[None]:
        """Stand in for a sandbox mount: creating a file in ``directory`` fails with EROFS.

        A real read-only mount is unavailable here, and chmod does not stop root.
        """
        real = tempfile.mkstemp

        def mkstemp(*args: object, **kwargs: object) -> tuple[int, str]:
            target = kwargs.get("dir")
            if target is not None and Path(str(target)).resolve() == directory:
                raise OSError(errno.EROFS, "Read-only file system", str(target))
            return real(*args, **kwargs)  # type: ignore[call-overload,no-any-return]

        with mock.patch.object(tempfile, "mkstemp", mkstemp):
            yield

    def _assert_write_refusal(
        self, refused: coordinator.CoordinatorError, directory: Path
    ) -> None:
        self.assertIn(str(directory), refused.message)
        self.assertIn("cannot write", refused.message)
        self.assertIn("main checkout", refused.remedy)
        self.assertIn("single-session route", refused.remedy)
        self.assertNotIn("allowWrite", refused.remedy)

    def _send(self, dispatch_id: str) -> JsonObject:
        return coordinator.send_dispatch(
            self._args(
                dispatch=dispatch_id, adapter=None, adapter_arg=None, checkout=None
            )
        )

    def _accept_architect_report(
        self, batch_id: str, brief: JsonObject, launched: JsonObject
    ) -> None:
        coordinator.self_report_dispatch(
            self._args(
                dispatch=brief["dispatch_id"],
                model="sonnet",
                worktree=launched["worker_worktree"],
            )
        )
        self._submit(brief["dispatch_id"], self._base_report(brief, "architect"))
        self._decide(batch_id, "accept")

    def _start(self, dispatch_id: str, *, checkout: Path | None = None) -> None:
        launched = coordinator.send_dispatch(
            self._args(
                dispatch=dispatch_id,
                adapter=None,
                adapter_arg=None,
                checkout=str(checkout) if checkout else None,
            )
        )
        coordinator.self_report_dispatch(
            self._args(
                dispatch=dispatch_id,
                model="sonnet",
                worktree=launched["worker_worktree"],
            )
        )

    def _submit(self, dispatch_id: str, report: JsonObject) -> JsonObject:
        path = workspace._prepare_agent_inbox(self.repo) / f"{dispatch_id}.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        return coordinator.submit_report(self._args(file=str(path)))

    def _checks(self, brief: JsonObject, result: str = "pass") -> list[JsonObject]:
        return [
            {"command": command, "result": result, "evidence": "n/a"}
            for command in brief["verification_commands"]
        ]

    def _base_report(
        self, brief: JsonObject, role: str, **overrides: object
    ) -> JsonObject:
        report = {
            "dispatch_id": brief["dispatch_id"],
            "ticket": brief["ticket"],
            "role": role,
            "outcome": "completed",
            "output": "done",
            "commit_sha": "not applicable — read-only role",
            "changed_files": [],
            "checks_run": self._checks(brief),
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
            "next_coordinator_action": "decide",
            "report_language": "ru",
        }
        report.update(overrides)
        if role == "code-review" and "review" in report:
            report["review"] = with_spec_criteria(brief, report["review"])
        return report

    def _decide(self, batch_id: str, decision: str, **extra: object) -> JsonObject:
        return coordinator.decide_batch(
            self._args(
                batch=batch_id,
                decision=decision,
                **{"note": None, **self._approval(), **extra},
            )
        )

    def _accepted_architect(self, batch_id: str) -> None:
        brief = self._dispatch(batch_id, "architect")["brief"]
        self._start(brief["dispatch_id"])
        self._submit(brief["dispatch_id"], self._base_report(brief, "architect"))
        self._decide(batch_id, "accept")

    # -- context_seeds of an architect report (issue #1425) ------------------------------------

    def _live_architect_brief(self) -> JsonObject:
        batch_id = self._create_batch()["batch_id"]
        brief = cast(JsonObject, self._dispatch(batch_id, "architect")["brief"])
        self._start(brief["dispatch_id"])
        return brief

    def _context_seeds_report(self, brief: JsonObject, paths: list[str]) -> JsonObject:
        return self._base_report(
            brief,
            "architect",
            context_seeds={"paths": paths, "reason": "the developer reads these files"},
        )

    def _developer_after_accepted_plan(
        self, context_seeds: JsonObject | None
    ) -> tuple[JsonObject, JsonObject]:
        """The architect and developer briefs of a batch whose architect report carried a
        commit plan, and ``context_seeds`` when given, and was accepted."""
        architect = self._live_architect_brief()
        plan = [
            {
                "id": "first",
                "summary": "implement first",
                "expected_paths": [
                    ".harness/orchestration/roles/architect.md",
                    "services/**",
                ],
                "covers": [1],
            }
        ]
        extra: JsonObject = {"commit_plan": plan}
        if context_seeds is not None:
            extra["context_seeds"] = context_seeds
        self._submit(
            architect["dispatch_id"],
            self._base_report(architect, "architect", **extra),
        )
        self._decide(architect["batch_id"], "accept")
        developer = cast(
            JsonObject, self._dispatch(architect["batch_id"], "developer")["brief"]
        )
        return architect, developer

    def _assert_skipped_check_is_recorded(self, result: str) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit("skipped-check-result")
        report = self._developer_report(
            brief, candidate, changed, checks_run=self._checks(brief, result)
        )
        submitted = self._submit(brief["dispatch_id"], report)
        recorded = json.loads(
            self._stored(submitted["report"]).read_text(encoding="utf-8")
        )
        self.assertEqual(recorded["checks_run"], self._checks(brief, "not_run"))
        self.assertFalse(submitted.get("auto_accepted", False))

    def _auto_failed_qa(self, diagnostics: str) -> tuple[str, JsonObject]:
        """An auto batch whose QA gate failed with ``diagnostics``, as ``qa run`` records it."""
        self._patch_config(approval_policy="auto")
        plan = self._batch_plan()
        plan["definition_of_done"] = ["add simple marker"]
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            self.branch,
            str(self.worktree),
            "master",
        )
        batch = coordinator.create_batch(self._args(**plan))
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )
        self.batch_id = batch["batch_id"]
        architect = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )
        developer_id = self._batch_record(batch["batch_id"])["dispatches"][-1][
            "dispatch_id"
        ]
        developer = coordinator._read_object(
            self._records() / "dispatches" / f"{developer_id}.json", "dispatch"
        )
        self._start(developer_id)
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer_id, self._developer_report(developer, candidate, changed)
        )
        qa_id = self._batch_record(batch["batch_id"])["dispatches"][-1]["dispatch_id"]
        qa = coordinator._read_object(
            self._records() / "dispatches" / f"{qa_id}.json", "dispatch"
        )
        first, *rest = qa["verification_commands"]
        gate = {
            "stage": "gate",
            "command": first,
            "result": "fail",
            "exit_code": 2,
            "diagnostics": diagnostics,
        }
        report = qa_lane._qa_report(
            qa,
            [{"command": first, "result": "fail", "evidence": "exit 2"}],
            self._records() / "qa-artifacts" / f"{'0' * 64}.log",
            "0" * 64,
            {
                "stages": [gate],
                "failed_stage": "gate",
                "code_checks_started": "started",
            },
        )
        self._stage_report(batch["batch_id"], qa_id, report, via_qa_lane=True)
        return batch["batch_id"], coordinator.auto_decide(
            self._args(batch=batch["batch_id"])
        )

    def _developer_commit(self, name: str) -> tuple[str, list[str]]:
        path = self.worktree / "services" / f"{name}.py"
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"VALUE = {name!r}\n", encoding="utf-8")
        _git(self.worktree, "add", "-A")
        _git(self.worktree, "commit", "-m", f"feat: {name}")
        candidate = _git(self.worktree, "rev-parse", "HEAD")
        base = self._batch_record(self.batch_id)["base_commit"]
        return candidate, git_utils._changed_files_between(self.repo, base, candidate)

    def _developer_report(
        self, brief: JsonObject, candidate: str, changed: list[str], **overrides: object
    ) -> JsonObject:
        defaults: JsonObject = {
            "commit_sha": candidate,
            "changed_files": changed,
            "commit_map": [
                {"commit_sha": candidate, "plan_entry_id": entry["id"]}
                for entry in brief["commit_plan"]
            ],
        }
        carried = carried_items.section_item_ids(brief.get("carried_items") or {})
        if commit_plan.is_developer_retry(brief) and carried:
            # A developer-retry brief that carried items owes their closure (issue #503).
            defaults["carried_item_closure"] = [
                {"item_id": item_id, "commits": [candidate]} for item_id in carried
            ]
        defaults.update(overrides)
        return self._base_report(brief, "developer", **defaults)

    def _accepted_candidate(self, batch_id: str, name: str = "x") -> str:
        """A developer commit that was accepted and risk-assessed as review-required."""
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit(name)
        self._submit(
            brief["dispatch_id"], self._developer_report(brief, candidate, changed)
        )
        self._decide(batch_id, "accept")
        self._assess(batch_id, candidate, changed)
        return candidate

    def _retried_developer_candidate(
        self, batch_id: str, *names: str
    ) -> tuple[JsonObject, list[str], list[str]]:
        """A clean developer report, one commit per name, retried for a code defect, never accepted."""
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        commits = [self._developer_commit(name)[0] for name in names]
        changed = git_utils._changed_files_between(
            self.repo, self._batch_record(batch_id)["base_commit"], commits[-1]
        )
        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                commits[-1],
                changed,
                commit_map=[
                    {"commit_sha": sha, "plan_entry_id": entry["id"]}
                    for sha, entry in zip(commits, brief["commit_plan"])
                ],
            ),
        )
        self._decide(batch_id, "retry", reason_category="code")
        return brief, commits, changed

    def _assess(self, batch_id: str, candidate: str, changed: list[str]) -> None:
        coordinator.assess_risk(
            self._args(
                batch=batch_id,
                candidate_commit=candidate,
                base_commit=None,
                changed_file=changed,
                developer_trigger=["transactions"],
            )
        )

    def _rerun_batch_candidate(self) -> tuple[str, str, list[str]]:
        """A batch started on a branch that an earlier batch of the ticket left one commit on
        (issue #686), with a developer report of its own single commit submitted: the files and the
        commit map of the report name only that commit. The earlier commit's message carries a risk
        trigger, so a risk assessment that counted it would match the trigger."""
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            self.branch,
            str(self.worktree),
            "master",
        )
        (self.worktree / "services").mkdir()
        (self.worktree / "services" / "old.py").write_text(
            "OLD = 1\n", encoding="utf-8"
        )
        _git(self.worktree, "add", "-A")
        _git(self.worktree, "commit", "-m", "feat: old transactions")
        plan = {**self._batch_plan(), "allowed_path": ["services/new.py"]}
        batch = coordinator.create_batch(self._args(**plan))
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )
        self.batch_id = batch_id = batch["batch_id"]
        self._accepted_architect(batch_id)
        record = self._batch_record(batch_id)
        self.assertNotEqual(
            record["branch_start_commit"], record["integration_base_commit"]
        )
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, _ = self._developer_commit("new")
        changed = ["services/new.py"]
        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                candidate,
                changed,
                commit_map=[
                    {"commit_sha": candidate, "plan_entry_id": entry["id"]}
                    for entry in brief["commit_plan"]
                ],
            ),
        )
        return batch_id, candidate, changed

    def _assess_with(
        self,
        batch_id: str,
        candidate: str,
        changed: list[str],
        base_commit: str | None = None,
        triggers: list[str] | None = None,
    ) -> JsonObject:
        return coordinator.assess_risk(
            self._args(
                batch=batch_id,
                candidate_commit=candidate,
                base_commit=base_commit,
                changed_file=changed,
                developer_trigger=triggers,
            )
        )

    def _coordinator_cli(self, *argv: str) -> tuple[int, str, str]:
        """One coordinator CLI command: its exit code, stdout and stderr."""
        command = [
            "coordinator.py", "--repo", str(self.repo),
            "--state-dir", str(self.state_dir), *argv,
        ]  # fmt: skip
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(sys, "argv", command),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = coordinator.main()
        return code, out.getvalue(), err.getvalue()

    def _batch_create_cli(
        self, *extra: str, allowed_path: str = "**"
    ) -> tuple[int, str, str]:
        return self._coordinator_cli(
            "batch", "create", "--ticket", "#244", "--branch", self.branch,
            "--worktree", str(self.worktree), "--allowed-path", allowed_path,
            "--integration-ref", "master",
            "--definition-of-done", "route retries by cause",
            "--prohibited-change", "secrets", "--expected-file", "services/x.py",
            "--expected-service", "core", "--expected-changed-lines", "10",
            *extra,
        )  # fmt: skip

    def _configure_specialist_writers(
        self, write_paths: dict[str, list[str]] | None = None
    ) -> None:
        """Install real role manifests and a test assignment configuration.

        Args:
            write_paths: Optional scope ceilings by role. Other roles use the shipped example.
        """
        roles = self.repo / ".harness" / "orchestration" / "roles"
        for manifest in (ORCHESTRATION_ROOT / "roles").glob("*.md"):
            shutil.copyfile(manifest, roles / manifest.name)
        config = json.loads(
            (ORCHESTRATION_ROOT.parent / "orchestration.example.json").read_text()
        )
        config.update(
            approval_policy="manual_all",
            verification_commands=["true"],
            developer_verification_commands=["true"],
            review_verification_commands=["true"],
        )
        config.pop("approval_ttl_seconds", None)
        for plan in config["assignment_plans"].values():
            plan["runtimes"]["claude"]["model"] = "sonnet"
        for role, paths in (write_paths or {}).items():
            config["assignment_plans"][role]["write_paths"] = paths
        (self.repo / ".harness" / "orchestration.json").write_text(
            json.dumps(config), encoding="utf-8"
        )

    def _axes(
        self,
        standards: tuple[str, list[JsonObject]],
        spec: tuple[str, list[JsonObject]],
    ) -> dict[str, JsonObject]:
        return {
            axis: {
                "severity": severity,
                "findings": findings,
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
            }
            for axis, (severity, findings) in (("standards", standards), ("spec", spec))
        }

    def _reported_review(
        self,
        batch_id: str,
        candidate: str,
        *,
        outcome: str = "completed",
        blockers: JsonObject | None = None,
        standards: tuple[str, list[JsonObject]] = ("clean", []),
        spec: tuple[str, list[JsonObject]] = ("clean", []),
        carried: object = None,
        tooling_blocker: object = None,
        incomplete_items: object = None,
    ) -> JsonObject:
        """``carried``, a dict, maps a carried item id to the status the review gives it (issue
        #499). It is typed ``object`` so the axis keyword dicts other tests unpack still check.
        ``tooling_blocker``, a dict, is the structured tool evidence of the report (issue #500).
        ``incomplete_items``, a list, names the brief items the review left undone (issue #501)."""
        brief: JsonObject = self._dispatch(
            batch_id, "code-review", candidate=candidate
        )["brief"]
        self._start(brief["dispatch_id"], checkout=self.worktree)
        review: JsonObject = {
            "candidate_commit": candidate,
            "scope": brief["review_scope"],
            **self._axes(standards, spec),
        }
        if isinstance(carried, dict):
            review["carried_items"] = [
                {"item_id": item_id, "status": status, "evidence": "services/x.py:1"}
                for item_id, status in carried.items()
            ]
        self._submit(
            brief["dispatch_id"],
            self._base_report(
                brief,
                "code-review",
                outcome=outcome,
                blockers=blockers
                if blockers is not None
                else {"status": "none", "details": ""},
                checks_run=self._checks(
                    brief, "pass" if outcome == "completed" else "not_run"
                ),
                review=review,
                **(
                    {"tooling_blocker": tooling_blocker}
                    if isinstance(tooling_blocker, dict)
                    else {}
                ),
                **(
                    {"incomplete_items": incomplete_items}
                    if isinstance(incomplete_items, list)
                    else {}
                ),
            ),
        )
        return brief

    def _tooling_review(self, batch_id: str, candidate: str) -> JsonObject:
        return self._reported_review(
            batch_id,
            candidate,
            outcome="blocked",
            blockers={
                "status": "present",
                "details": "a hook blocked a legitimate check command",
            },
            standards=("none", []),
            spec=("none", []),
            tooling_blocker=dict(TOOLING_BLOCKER),
        )

    def _infra_review(self, batch_id: str, candidate: str) -> JsonObject:
        return self._reported_review(
            batch_id,
            candidate,
            outcome="blocked",
            blockers={
                "status": "present",
                "details": "Bash/WSL wrapper unavailable; checks could not run",
            },
            standards=("none", []),
            spec=("none", []),
        )

    def _blocked_developer_without_evidence(self, batch_id: str) -> JsonObject:
        """A blocked developer report with no tooling_blocker, finding or failed check: nothing
        structured names its cause, so its failure domain is the fail-closed ``unknown``."""
        developer: JsonObject = self._dispatch(batch_id, "developer")["brief"]
        self._start(developer["dispatch_id"])
        candidate, changed = self._developer_commit("unproven")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer,
                candidate,
                changed,
                outcome="blocked",
                blockers={"status": "present", "details": "the worker stopped"},
            ),
        )
        return developer

    def _stage_report(
        self, batch_id: str, dispatch_id: str, report: JsonObject, *, via_qa_lane: bool
    ) -> None:
        """Persist a report for a role that never runs as a worker session in this suite."""
        root = ledger_ops._state_root(self._args(), self.repo)
        ledger = LifecycleLedger(root)
        with ledger_ops._ledger_lock(ledger):
            batch = ledger_ops._load_batch(root, batch_id)
            entry = next(
                item
                for item in batch["dispatches"]
                if item["dispatch_id"] == dispatch_id
            )
            entry["state"] = "dispatched"
            ledger_ops._replace_record(ledger, BatchRecord.from_dict(batch))
            status = ledger_ops._load_dispatch_status(root, dispatch_id)
            status.update(
                {
                    "state": "working" if via_qa_lane else "dispatched",
                    "updated_at": coordinator._now(),
                }
            )
            ledger_ops._replace_record(ledger, DispatchStatusRecord.from_dict(status))
            dispatch = ledger_ops._load_dispatch(root, dispatch_id)
            if via_qa_lane:
                qa_lane._record_report(
                    ledger, root, self.repo, dispatch, report, coordinator
                )
            else:
                coordinator._persist_report(
                    ledger,
                    root,
                    ledger_ops._load_batch(root, batch_id),
                    dispatch,
                    report,
                )

    def _reported_qa(
        self,
        batch_id: str,
        candidate: str,
        *,
        outcome: str = "completed",
        check_result: str = "pass",
    ) -> JsonObject:
        brief: JsonObject = self._dispatch(batch_id, "qa", candidate=candidate)["brief"]
        self._stage_report(
            batch_id,
            brief["dispatch_id"],
            self._base_report(
                brief,
                "qa",
                outcome=outcome,
                checks_run=self._checks(brief, check_result),
                blockers={"status": "none", "details": ""}
                if outcome == "completed"
                else {"status": "present", "details": "QA could not complete"},
            ),
            via_qa_lane=True,
        )
        return brief

    def _reported_publish(
        self, batch_id: str, candidate: str, blockers: str
    ) -> JsonObject:
        brief: JsonObject = self._dispatch(
            batch_id, "developer", purpose="publish", candidate=candidate
        )["brief"]
        base = self._batch_record(batch_id)["base_commit"]
        self._stage_report(
            batch_id,
            brief["dispatch_id"],
            self._developer_report(
                brief,
                candidate,
                git_utils._changed_files_between(self.repo, base, candidate),
                outcome="blocked",
                blockers={"status": "present", "details": blockers},
                checks_run=self._checks(brief, "not_run"),
            ),
            via_qa_lane=False,
        )
        return brief

    def _accepted_review_and_qa(self, batch_id: str, candidate: str) -> None:
        self._reported_review(batch_id, candidate)
        self._decide(batch_id, "accept")
        self._reported_qa(batch_id, candidate)
        self._decide(batch_id, "accept")

    def _dispatch_ids(self, batch_id: str) -> list[str]:
        return [
            item["dispatch_id"] for item in self._batch_record(batch_id)["dispatches"]
        ]

    def _routing(self, batch: JsonObject) -> JsonObject:
        return cast(JsonObject, batch["coordinator_decisions"][-1]["routing"])

    def _assert_route(
        self,
        batch: JsonObject,
        *,
        role: str,
        action: str,
        category: str,
        candidate: str | None,
        route: str,
    ) -> JsonObject:
        routing = self._routing(batch)
        self.assertEqual(
            (
                routing["next_role"],
                routing["next_action"],
                routing["reason_category"],
                routing["candidate_commit"],
                routing["route"],
            ),
            (role, action, category, candidate, route),
        )
        self.assertEqual(batch["next_action"], action)
        self.assertTrue(routing["rationale"].strip())
        # Every retry names exactly one ADR 0019 domain and the evidence that shows it.
        failure = routing["failure"]
        self.assertEqual(set(failure), {"domain", "method", "matched", "source"})
        self.assertIn(failure["domain"], [str(d) for d in constants.FailureDomain])
        self.assertTrue(failure["matched"].strip() and failure["source"].strip())
        self.assertEqual(
            failure["method"] == "fallback", failure["domain"] == "unknown"
        )
        self.assertNotEqual(
            (failure["domain"], failure["method"]), ("code_test", "heuristic")
        )
        return routing

    def _publish_brief_under(
        self, access_policy: JsonObject | None
    ) -> tuple[str, JsonObject, str]:
        """An accepted QA candidate and an approved publish brief pinned under ``access_policy``."""
        batch = self._create_batch()
        batch_id = batch["batch_id"]
        self._accepted_architect(batch_id)
        candidate = self._accepted_candidate(batch_id)
        self._accepted_review_and_qa(batch_id, candidate)
        if access_policy is not None:
            (self.repo / ".harness/orchestration.json").write_text(
                json.dumps({"access_policy": access_policy}), encoding="utf-8"
            )
        brief = self._dispatch(
            batch_id, "developer", purpose="publish", candidate=candidate
        )["brief"]
        return batch_id, brief, candidate

    def _assert_nothing_published(
        self, brief: JsonObject, remote: str, candidate: str
    ) -> None:
        self.assertEqual(
            coordinator._load_dispatch_status(
                ledger_ops._state_root(self._args(), self.repo),
                brief["dispatch_id"],
            )["state"],
            "approved",
        )
        self.assertNotIn(
            candidate,
            subprocess.run(
                ["git", "-C", str(self.repo), "ls-remote", "--heads", remote],
                capture_output=True,
                text=True,
                check=False,
            ).stdout,
        )

    def _reported_qa_preparation_failure(
        self,
        batch_id: str,
        candidate: str,
        *,
        category: str,
        started: str = "not_started",
    ) -> JsonObject:
        """A real QA report whose preparation stage failed, validated like ``qa run`` validates it."""
        brief: JsonObject = self._dispatch(batch_id, "qa", candidate=candidate)["brief"]
        outcome = "failed" if category == "project-defect" else "blocked"
        self._stage_report(
            batch_id,
            brief["dispatch_id"],
            self._base_report(
                brief,
                "qa",
                outcome=outcome,
                output="QA environment preparation failed; code was not verified",
                checks_run=self._checks(brief, "not_run"),
                risks={
                    "status": "present",
                    "details": "the candidate code was not verified",
                },
                blockers={
                    "status": "present",
                    "details": "preparation failed before any code check",
                },
                qa_stages={
                    "stages": [
                        {
                            "stage": "preparation",
                            "command": "uv sync --locked",
                            "result": "fail",
                            "exit_code": 1,
                            "diagnostics": "registry unreachable",
                        },
                        *(
                            [
                                {
                                    "stage": "environment-probe",
                                    "command": "curl -sI https://pypi.org",
                                    "result": "fail",
                                    "exit_code": 6,
                                    "diagnostics": "could not resolve host",
                                },
                                {
                                    "stage": "project-file-check",
                                    "command": "uv lock --check",
                                    "result": "pass",
                                    "exit_code": 0,
                                },
                            ]
                            if category == "infrastructure"
                            else []
                        ),
                    ],
                    "failed_stage": "preparation",
                    "code_checks_started": started,
                    "diagnosis": {
                        "category": category,
                        "signals": ["exit-code:1"],
                        "basis": "test",
                    },
                },
            ),
            via_qa_lane=True,
        )
        return brief

    def _qa_batch(self) -> tuple[str, str]:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._reported_review(batch["batch_id"], candidate)
        self._decide(batch["batch_id"], "accept")
        return batch["batch_id"], candidate

    def _developer_preflight(self, batch_id: str) -> JsonObject:
        planned = config._config
        with (
            mock.patch.object(dispatch, "_configured", return_value=True),
            mock.patch.object(
                config,
                "_config",
                lambda repo: {
                    **planned(repo),
                    "assignment_plans": {"developer": {"runtimes": {"claude": {}}}},
                },
            ),
        ):
            return coordinator.preflight_dispatch(
                self._args(
                    batch=batch_id,
                    role="developer",
                    purpose="work",
                    runtime="claude",
                    candidate_commit=None,
                )
            )

    # -- supersede (issue #506) ------------------------------------------------------------------

    def _abandoned_batch(self, *, review: bool = True) -> tuple[str, str]:
        """A batch abandoned after a dead end: architect and developer accepted, a code-review
        that cannot be decided otherwise. Returns the batch and its last accepted candidate."""
        batch_id = cast(str, self._create_batch()["batch_id"])
        self._accepted_architect(batch_id)
        candidate = self._accepted_candidate(batch_id)
        if review:
            self._infra_review(batch_id, candidate)
        self._decide(batch_id, "abandon", reason="review dead end")
        return batch_id, candidate

    def _superseding_plan(self, source: str | None, **overrides: object) -> JsonObject:
        return {
            **self._batch_plan(),
            "supersedes": source,
            **self._approval(),
            **overrides,
        }

    def _supersede(self, source: str, **overrides: object) -> JsonObject:
        batch = coordinator.create_batch(
            self._args(**self._superseding_plan(source, **overrides))
        )
        self.batch_id = batch["batch_id"]
        return batch

    def _ledger_bytes(self) -> dict[Path, bytes]:
        return {
            path: path.read_bytes()
            for path in self._records().rglob("*")
            if path.is_file() and path.parent.name != "audit"
        }

    def _decide_abandon_after_candidate(self, batch_id: str) -> str:
        candidate = self._accepted_candidate(batch_id)
        self._infra_review(batch_id, candidate)
        self._decide(batch_id, "abandon", reason="review dead end")
        return candidate

    def _abandon_after_a_blocked_developer(self, batch_id: str) -> JsonObject:
        """Abandon ``batch_id`` after its next developer stops before any commit: nothing of
        that developer is accepted. Returns the blocked developer brief."""
        brief: JsonObject = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                brief["snapshot_commit"],
                [],
                commit_map=[],
                outcome="blocked",
                blockers={
                    "status": "present",
                    "details": "the developer cannot continue",
                },
            ),
        )
        self._decide(batch_id, "abandon", reason="developer dead end")
        return brief

    def _abandoned_with_pinned_plan(self) -> tuple[str, str, list[JsonObject]]:
        """An abandoned batch whose architect accept pinned a commit plan (#478)."""
        batch_id = cast(str, self._create_batch()["batch_id"])
        self._reported_architect(batch_id)
        entries = [self._plan_entry("route-retries", [1])]
        self._decide(batch_id, "accept", commit_plan_file=self._plan_file(entries))
        candidate = self._accepted_candidate(batch_id)
        self._infra_review(batch_id, candidate)
        self._decide(batch_id, "abandon", reason="review dead end")
        return batch_id, candidate, entries

    # -- a confirmed architect report that was never accepted (issue #1052) ----------------------

    def _abandoned_with_unaccepted_architect(
        self,
        allowed: list[str] | None = None,
        entries: list[JsonObject] | None = None,
        *,
        decided: bool = True,
    ) -> tuple[str, JsonObject, list[JsonObject]]:
        """A batch abandoned after its architect reported a commit plan nobody accepted.
        Returns the batch, its architect dispatch entry and the reported plan.

        ``decided`` abandons it by a decision on that report (``batch decide``); otherwise
        ``batch abandon`` closes the batch and the report never gets a decision (issue #1685)."""
        items = self._batch_plan()["definition_of_done"]
        batch_id = cast(str, self._plan_batch(items, allowed)["batch_id"])
        brief = self._dispatch(batch_id, "architect")["brief"]
        self._start(brief["dispatch_id"])
        entries = entries or [self._plan_entry("route-retries", [1])]
        self._submit(
            brief["dispatch_id"],
            {**self._base_report(brief, "architect"), "commit_plan": entries},
        )
        reason = "the architect plan left the scope"
        if decided:
            self._decide(batch_id, "abandon", reason=reason)
        else:
            coordinator.abandon_batch(
                self._args(batch=batch_id, reason=reason, **self._approval())
            )
        architect = next(
            item
            for item in self._batch_record(batch_id)["dispatches"]
            if item["role"] == "architect"
        )
        return batch_id, architect, entries

    def _architect_confirmation(
        self, architect: JsonObject, **overrides: object
    ) -> JsonObject:
        return {
            "carry_architect": architect["dispatch_id"],
            "architect_report_sha256": architect["report_sha256"],
            "architect_confirmed_by": "Reviewer",
            "architect_confirmed_at": self.APPROVED_AT,
            **overrides,
        }

    def _superseding_initial_report(
        self, brief: JsonObject, candidate: str, fix: str, changed: list[str]
    ) -> JsonObject:
        """The initial report of a superseding batch's first developer: the map covers every
        commit after the integration base, the start commit's too (startup recovery)."""
        entry = brief["commit_plan"][0]["id"]
        return self._developer_report(
            brief,
            fix,
            changed,
            commit_map=[
                {"commit_sha": candidate, "plan_entry_id": entry},
                {"commit_sha": fix, "plan_entry_id": entry},
            ],
            dod_coverage=[{"dod_item": 1, "commits": [candidate, fix]}],
            divergence_justification="the start commit and the fix both close the one entry",
        )

    def _decision_audits(self, batch_id: str) -> list[JsonObject]:
        """The ``decision`` detail of every batch transition audit record, oldest first."""
        records = sorted(
            (
                json.loads(path.read_text(encoding="utf-8"))
                for path in (self._records() / "audit").glob("*.json")
            ),
            key=lambda record: record["at"],
        )
        return [
            record["details"]["decision"]
            for record in records
            if record["action"] == "transition"
            and record["details"].get("path") == f"batches/{batch_id}.json"
            and "decision" in record["details"]
        ]

    def _report_evidence(self, batch_id: str, dispatch_id: str) -> JsonObject:
        entry = next(
            item
            for item in self._batch_record(batch_id)["dispatches"]
            if item["dispatch_id"] == dispatch_id
        )
        return {
            "dispatch_id": dispatch_id,
            "report": entry["report"],
            "report_sha256": entry["report_sha256"],
        }

    # -- parallel batches with explicit scope (issue #531) --------------------------------------

    def _second_batch(
        self,
        slug: str,
        *,
        ticket: str,
        allowed: list[str] | None = None,
        approve: bool = True,
    ) -> JsonObject:
        """A second batch in its own issue branch and worktree, planned beside the first."""
        worktree = self.tmp / slug
        branch = f"feature/issue-{ticket.lstrip('#')}-{slug}"
        _git(self.repo, "worktree", "add", "-b", branch, str(worktree), "master")
        plan = {
            **self._batch_plan(),
            "ticket": ticket,
            "branch": branch,
            "worktree": str(worktree),
            "allowed_path": allowed or ["**"],
        }
        batch = coordinator.create_batch(self._args(**plan))
        if approve:
            coordinator.approve_batch(
                self._args(batch=batch["batch_id"], **self._approval())
            )
        return batch

    def _legacy_twin(self, batch: JsonObject) -> JsonObject:
        """The same batch as an earlier runtime wrote it: a zone label and no explicit scope."""
        legacy = {key: value for key, value in batch.items() if key != "allowed_paths"}
        legacy.update(
            batch_id=f"batch-{uuid.uuid4()}", ticket="#246", zone="repository"
        )
        ledger = LifecycleLedger(ledger_ops._state_root(self._args(), self.repo))
        with ledger_ops._ledger_lock(ledger):
            ledger_ops._write_record(
                ledger,
                PlanRecord.from_dict(
                    {
                        **{
                            field: legacy[field]
                            for field in constants.PRE_SCOPE_PLAN_FIELDS
                        },
                        "goal": legacy["goal"],
                    }
                ),
            )
            ledger_ops._write_record(ledger, BatchRecord.from_dict(legacy))
        coordinator.approve_batch(
            self._args(batch=legacy["batch_id"], **self._approval())
        )
        return legacy

    # -- operational guards (issue #250) -------------------------------------------------------

    def _patch_config(self, **policy: object) -> None:
        """Layer project policy over the zero-config defaults for the rest of the test."""
        original = config._config
        patcher = mock.patch.object(
            config, "_config", lambda repo: {**original(repo), **policy}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def _later(seconds: int) -> str:
        return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()

    def _attention(self, batch_id: str, *, after: int = 0) -> JsonObject:
        with mock.patch.object(utils, "_now", return_value=self._later(after)):
            return coordinator.attention_check(self._args(batch=batch_id))

    def _resolve_attention(self, batch_id: str) -> JsonObject:
        return coordinator.attention_resolve(
            self._args(
                batch=batch_id, note="reviewed by the operator", **self._approval()
            )
        )

    def _evidence(self, dispatch_id: str) -> list[bytes]:
        records = self._records()
        return [
            (records / "dispatches" / f"{dispatch_id}.json").read_bytes(),
            (records / "reports" / f"{dispatch_id}.json").read_bytes(),
            (records / "reports" / f"{dispatch_id}.md").read_bytes(),
        ]

    def _pressure(
        self, dispatch_id: str, observed: int, source: str = "provider-usage"
    ) -> JsonObject:
        return coordinator.record_context_pressure(
            self._args(dispatch=dispatch_id, observed_tokens=observed, source=source)
        )

    def _infra_blocked_and_retried(
        self,
        batch_id: str,
        candidate: str,
        category: str = "verification-infrastructure",
    ) -> JsonObject:
        first = self._infra_review(batch_id, candidate)
        self._decide(batch_id, "retry", reason_category=category)
        return first

    def _edit_batch(self, batch_id: str, **fields: object) -> None:
        root = ledger_ops._state_root(self._args(), self.repo)
        ledger = LifecycleLedger(root)
        with ledger_ops._ledger_lock(ledger):
            batch = ledger_ops._load_batch(root, batch_id)
            batch.update(fields)
            ledger_ops._replace_record(ledger, BatchRecord.from_dict(batch))

    def _age_heartbeat(self, dispatch_id: str, seconds: int) -> None:
        root = ledger_ops._state_root(self._args(), self.repo)
        ledger = LifecycleLedger(root)
        with ledger_ops._ledger_lock(ledger):
            status = ledger_ops._load_dispatch_status(root, dispatch_id)
            old = self._later(-seconds)
            status.update({"heartbeat_at": old, "updated_at": old})
            ledger_ops._replace_record(ledger, DispatchStatusRecord.from_dict(status))

    def _live_architect(self, batch_id: str) -> JsonObject:
        brief: JsonObject = self._dispatch(batch_id, "architect")["brief"]
        self._start(brief["dispatch_id"])
        return brief

    def _checkpoint_writer(
        self, brief: JsonObject, candidate: str, changed: list[str]
    ) -> JsonObject:
        package_id = self._batch_record(brief["batch_id"])["context_packages"][-1][
            "context_package_id"
        ]
        checkpoint: JsonObject = {
            "dispatch_id": brief["dispatch_id"],
            "commit_sha": candidate,
            "changed_files": changed,
            "remaining_definition_of_done": [brief["definition_of_done"][-1]],
            "passing_checks": self._checks(brief),
            "risks": {"status": "present", "details": "preserve prior commit evidence"},
            "blockers": {"status": "none", "details": ""},
            "context_package_id": package_id,
        }
        path = workspace._prepare_agent_inbox(self.repo) / "checkpoint.json"
        path.write_text(json.dumps(checkpoint), encoding="utf-8")
        coordinator.checkpoint_dispatch(self._args(file=str(path)))
        return checkpoint

    def _resume_writer(self, brief: JsonObject, checkpoint: JsonObject) -> None:
        facts = {
            "dispatch_id": brief["dispatch_id"],
            "remaining_definition_of_done": checkpoint["remaining_definition_of_done"],
            "risks": checkpoint["risks"],
            "dependencies": brief["dependencies"],
        }
        path = workspace._prepare_agent_inbox(self.repo) / "continuation-facts.json"
        path.write_text(json.dumps(facts), encoding="utf-8")
        coordinator.resume_dispatch(
            self._args(
                dispatch=brief["dispatch_id"],
                termination_reason=None,
                trigger="vertical-slice",
                measured_value=None,
                file=str(path),
                note="resume the recorded green slice",
                **self._approval(),
            )
        )

    def _attested_checkpoint(self) -> tuple[JsonObject, JsonObject]:
        self._patch_config(worker_attestation_required=True)
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit("checkpoint")
        return brief, self._checkpoint_writer(brief, candidate, changed)

    # 2b. a busy ledger lock while the coordinator polls (#498)

    @contextlib.contextmanager
    def _ledger_held(self, release: threading.Event) -> Iterator[None]:
        """Hold the real ledger lock from a concurrent thread until ``release`` is set."""
        holding = threading.Event()

        def hold() -> None:
            with LifecycleLedger(self.state_dir).lock():
                holding.set()
                release.wait(30)

        holder = threading.Thread(target=hold)
        holder.start()
        try:
            self.assertTrue(holding.wait(10))
            yield
        finally:
            release.set()
            holder.join()

    def _architect_reported(self) -> JsonObject:
        batch = self._create_batch()
        brief = self._live_architect(batch["batch_id"])
        self._submit(brief["dispatch_id"], self._base_report(brief, "architect"))
        return brief

    def _wait_busy(self, dispatch_id: str, timeout: int) -> JsonObject:
        return coordinator.wait_dispatch(
            self._args(
                dispatch=dispatch_id, timeout=timeout, poll_interval=1, stale_after=900
            )
        )

    # 2c. completing a recorded report's stopped policy chain (#498)

    def _ledger_files(self) -> dict[str, bytes]:
        records = self._records()
        return {
            path.relative_to(records).as_posix(): path.read_bytes()
            for path in sorted(records.rglob("*"))
            if path.is_file()
        }

    def _complete(self, dispatch_id: str) -> JsonObject:
        return coordinator.complete_report(self._args(dispatch=dispatch_id))

    def _completion_command(self, dispatch_id: str) -> str:
        return (
            "python .harness/orchestration/coordinator.py --repo . report complete "
            f"--dispatch {dispatch_id} --state-dir {shlex.quote(str(self.state_dir))}"
        )

    def _architect_report_under_attention(self) -> tuple[JsonObject, JsonObject]:
        """A low_risk architect report whose batch raised attention before it was submitted:
        the policy decision is recorded, then the next dispatch is refused on attention."""
        self._patch_config(approval_policy="low_risk", low_risk_paths=["**"])
        batch = self._create_batch()
        brief = self._live_architect(batch["batch_id"])
        self._age_heartbeat(brief["dispatch_id"], 7200)
        self.assertEqual(
            self._wait_busy(brief["dispatch_id"], timeout=1)["event"], "stale"
        )
        submitted = self._submit(
            brief["dispatch_id"], self._base_report(brief, "architect")
        )
        return brief, submitted

    def _memory_dispatch_fixture(self) -> tuple[JsonObject, Path]:
        from harness.memory import build

        project_path = self.repo / ".harness/project.json"
        project = json.loads(project_path.read_text(encoding="utf-8"))
        project.update(
            {
                "memory": {"enabled": True},
                "memory_policy": {
                    "source_types": ["glossary"],
                    "allow_paths": ["CONTEXT.md"],
                    "redact_rules": [],
                    "min_similarity": 0,
                    "top_k": 5,
                    "max_tokens": 1000,
                },
            }
        )
        project_path.write_text(json.dumps(project))
        source_path = self.repo / "CONTEXT.md"
        source_path.write_text("# Memory\nroute retries")
        build(self.repo)
        batch = self._create_batch()
        return self._proposal_fields(
            batch["batch_id"], "architect", "work", None
        ), source_path

    # -- commit plan pinning and divergence (issue #478) --------------------------------------

    def _plan_batch(
        self, items: list[str], allowed: list[str] | None = None
    ) -> JsonObject:
        plan = self._batch_plan()
        plan["definition_of_done"] = items
        if allowed is not None:
            plan["allowed_path"] = allowed
        with mock.patch.object(self, "_batch_plan", return_value=plan):
            return self._create_batch()

    def _reported_architect(self, batch_id: str) -> None:
        brief = self._dispatch(batch_id, "architect")["brief"]
        self._start(brief["dispatch_id"])
        self._submit(brief["dispatch_id"], self._base_report(brief, "architect"))

    @staticmethod
    def _plan_entry(entry_id: str, covers: list[int]) -> JsonObject:
        return {
            "id": entry_id,
            "summary": f"implement {entry_id}",
            "expected_paths": ["services/**"],
            "covers": covers,
        }

    def _plan_file(self, entries: list[JsonObject]) -> str:
        path = workspace._prepare_agent_inbox(self.repo) / "commit-plan.json"
        path.write_text(json.dumps({"commit_plan": entries}), encoding="utf-8")
        return str(path)

    def _pinned(self, items: list[str], entries: list[JsonObject]) -> str:
        batch_id = cast(str, self._plan_batch(items)["batch_id"])
        self._reported_architect(batch_id)
        self._decide(batch_id, "accept", commit_plan_file=self._plan_file(entries))
        return batch_id

    def _commit_map(self, pairs: list[tuple[str, JsonObject]]) -> list[JsonObject]:
        return [
            {"commit_sha": sha, "plan_entry_id": entry["id"]} for sha, entry in pairs
        ]

    def _assert_plan_refused(
        self, entries: list[JsonObject], message: str, remedy: str
    ) -> None:
        batch_id = self._plan_batch(["one", "two", "three"])["batch_id"]
        self._reported_architect(batch_id)

        with self.assertRaisesRegex(coordinator.CoordinatorError, message) as caught:
            self._decide(batch_id, "accept", commit_plan_file=self._plan_file(entries))

        self.assertIn(remedy, caught.exception.remedy)
        record = self._batch_record(batch_id)
        self.assertNotIn("commit_plan", record)
        self.assertNotIn("decision", record["dispatches"][-1])
        self.assertEqual(record["dispatches"][-1]["state"], "reported")

    FIVE_ITEMS = ["one", "two", "three", "four", "five"]

    def _commits(self, *names: str) -> tuple[list[str], list[str]]:
        commits = [self._developer_commit(name)[0] for name in names]
        changed = git_utils._changed_files_between(
            self.repo, self._batch_record(self.batch_id)["base_commit"], commits[-1]
        )
        return commits, changed

    def _history(self) -> str:
        return _git(self.worktree, "rev-list", "HEAD")

    def _issue_443_divergence(
        self, brief: JsonObject, commits: list[str]
    ) -> JsonObject:
        """Three commits for the five default plan entries: two commits each close two entries."""
        first, second, third = commits
        owners = [first, first, second, third, third]
        return {
            "commit_map": self._commit_map(list(zip(owners, brief["commit_plan"]))),
            "dod_coverage": [
                {"dod_item": item, "commits": [sha]}
                for item, sha in enumerate(owners, start=1)
            ],
            "divergence_justification": (
                "step-1 and step-2 share one schema change; step-4 and step-5 share one "
                "validator, so splitting them would leave a commit that does not pass on its own"
            ),
        }

    def _auto_developer(self, items: list[str]) -> JsonObject:
        """A batch under the patched policy whose clean architect report prepared the developer."""
        batch_id = self._plan_batch(items)["batch_id"]
        architect = self._dispatch(batch_id, "architect")["brief"]
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )
        developer_id = self._batch_record(batch_id)["dispatches"][-1]["dispatch_id"]
        brief = coordinator._read_object(
            self._records() / "dispatches" / f"{developer_id}.json", "dispatch"
        )
        self.assertEqual(brief["role"], "developer")
        self._start(developer_id)
        return brief

    def _manual_developer(
        self, items: list[str], allowed: list[str] | None = None
    ) -> JsonObject:
        batch_id = self._plan_batch(items, allowed)["batch_id"]
        self._accepted_architect(batch_id)
        brief: JsonObject = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        return brief

    def _override(self, note: str | None) -> JsonObject:
        return coordinator.decide_batch(
            self._args(
                batch=self.batch_id,
                decision="override-warning",
                note=note,
                **self._approval(),
            )
        )

    def _not_covered_report(self, brief: JsonObject) -> JsonObject:
        """Two commits for three plan entries: the third item is reported as not covered."""
        commits, changed = self._commits("a", "b")
        plan = brief["commit_plan"]
        return self._developer_report(
            brief,
            commits[-1],
            changed,
            commit_map=self._commit_map(list(zip(commits, plan))),
            dod_coverage=[
                {"dod_item": 1, "commits": [commits[0]]},
                {"dod_item": 2, "commits": [commits[1]]},
                {"dod_item": 3, "not_covered": "needs a product decision first"},
            ],
            divergence_justification="step-3 waits for a product decision",
        )

    def _divergent_report(self, brief: JsonObject) -> tuple[JsonObject, list[str]]:
        commits, changed = self._commits("a", "b", "c")
        return (
            self._developer_report(
                brief,
                commits[-1],
                changed,
                **self._issue_443_divergence(brief, commits),
            ),
            commits,
        )

    def _expected_divergence(self, brief: JsonObject, commits: list[str]) -> JsonObject:
        first, _, third = commits
        return {
            "developer_dispatch_id": brief["dispatch_id"],
            "justification": self._issue_443_divergence(brief, commits)[
                "divergence_justification"
            ],
            "merged_commits": [
                {"commit_sha": first, "plan_entry_ids": ["step-1", "step-2"]},
                {"commit_sha": third, "plan_entry_ids": ["step-4", "step-5"]},
            ],
            "split_entries": [],
            "unclosed_entries": [],
        }

    def _out_of_scope_report(self, brief: JsonObject) -> tuple[JsonObject, str]:
        """A clean one-commit report whose change, services/b.py, lies outside services/a.py."""
        commits, changed = self._commits("b")
        self.assertEqual(changed, ["services/b.py"])
        return self._developer_report(brief, commits[-1], changed), commits[-1]

    def _architect_accept_with_plan(
        self, allowed: list[str], entries: list[JsonObject]
    ) -> tuple[JsonObject, JsonObject]:
        batch_id = self._plan_batch(["one", "two", "three"], allowed)["batch_id"]
        self._reported_architect(batch_id)
        packet = coordinator.decision_packet(
            self._args(
                batch=batch_id, dispatch=None, commit_plan_file=self._plan_file(entries)
            )
        )
        decided = self._decide(
            batch_id, "accept", commit_plan_file=self._plan_file(entries)
        )
        return packet, decided

    # -- carried items (issue #499) -----------------------------------------------------------

    FINDING: JsonObject = {
        "summary": "the retry counter is never reset after a clean run",
        "files": ["services/x.py"],
        "expected_evidence": "a test that runs twice and sees the counter at zero",
    }

    def _findings_file(self, *findings: JsonObject) -> str:
        path = (
            workspace._prepare_agent_inbox(self.repo)
            / f"findings-{uuid.uuid4().hex[:8]}.json"
        )
        document = {"findings": list(findings) or [self.FINDING]}
        path.write_text(json.dumps(document), encoding="utf-8")
        return str(path)

    def _reported_developer(
        self, batch_id: str, name: str = "x"
    ) -> tuple[JsonObject, str, list[str]]:
        brief: JsonObject = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit(name)
        self._submit(
            brief["dispatch_id"], self._developer_report(brief, candidate, changed)
        )
        return brief, candidate, changed

    def _assess_without_triggers(
        self, batch_id: str, candidate: str, changed: list[str]
    ) -> None:
        coordinator.assess_risk(
            self._args(
                batch=batch_id,
                candidate_commit=candidate,
                base_commit=None,
                changed_file=changed,
                developer_trigger=[],
            )
        )

    def _carried(self, brief: JsonObject) -> list[JsonObject]:
        """The flattened items of a brief's carried-items section, in channel order."""
        return [item for items in brief["carried_items"].values() for item in items]

    def _carry_over(self, batch_id: str) -> JsonObject:
        return coordinator.carry_over_findings(
            self._args(batch=batch_id, findings_file=self._findings_file())
        )

    def _auto_accepted_developer(self) -> tuple[str, JsonObject, str]:
        """A trigger-free developer report the patched policy accepted and risk-assessed."""
        brief = self._auto_developer(["add simple marker"])
        candidate, changed = self._developer_commit("x")
        self._submit(
            brief["dispatch_id"], self._developer_report(brief, candidate, changed)
        )
        stored = self._batch_record(self.batch_id)
        developer = next(
            item
            for item in stored["dispatches"]
            if item["dispatch_id"] == brief["dispatch_id"]
        )
        self.assertEqual(
            developer["decision"]["approved_by"], f"policy:{stored['approval_policy']}"
        )
        return self.batch_id, brief, candidate

    def _carried_review_candidate(self) -> str:
        """A developer report accepted by hand with one finding, assessed for review."""
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        _, candidate, changed = self._reported_developer(batch["batch_id"])
        self._decide(batch["batch_id"], "accept", findings_file=self._findings_file())
        self._assess(batch["batch_id"], candidate, changed)
        return candidate

    # -- fix-forward: the closed list of a developer-retry (issue #503) ------------------------

    REVIEW_WARNING = {
        "severity": "warning",
        "summary": "the reset path has no test",
        "evidence": "tests/test_x.py:1",
    }

    RETRY_ITEMS = ["coordinator-finding-1", "review-finding-1"]

    def _reported_review_with_items(self) -> str:
        """A review of a candidate carrying one coordinator finding, which it leaves open, with
        one Standards warning: a retry routes both items to the developer. Returns the candidate."""
        candidate = self._carried_review_candidate()
        self._reported_review(
            self.batch_id,
            candidate,
            standards=("warning", [dict(self.REVIEW_WARNING)]),
            carried={"coordinator-finding-1": "open"},
        )
        return candidate

    def _fix_forward_brief(self) -> tuple[str, JsonObject]:
        """The developer-retry brief of a retried review with items, and the reviewed candidate."""
        candidate = self._reported_review_with_items()
        self._decide(self.batch_id, "retry")
        return candidate, self._dispatch(self.batch_id, "developer")["brief"]

    def _fix_report(
        self, brief: JsonObject, **overrides: object
    ) -> tuple[str, JsonObject]:
        """One fix commit on top of the brief's snapshot and the developer-retry report mapping it
        to the first plan entry; by default it closes every carried item on that commit."""
        fix, _ = self._developer_commit("fix")
        base = self._batch_record(self.batch_id)["base_commit"]
        return fix, self._developer_report(
            brief,
            fix,
            git_utils._changed_files_between(self.repo, base, fix),
            commit_map=self._commit_map([(fix, brief["commit_plan"][0])]),
            **overrides,
        )

    def _pending_auto_policy(self) -> str | None:
        """The policy an ``auto`` approval policy would accept the pending report under."""
        root = ledger_ops._state_root(self._args(), self.repo)
        batch = self._batch_record(self.batch_id)
        entry = batch["dispatches"][-1]
        return decisions._auto_accept_policy(
            {"approval_policy": "auto"},
            {**batch, "approval_policy": "auto"},
            ledger_ops._load_dispatch(root, entry["dispatch_id"]),
            history._pending_report(root, batch, entry),
        )

    def _second_retry_brief(self) -> tuple[str, JsonObject]:
        """The second developer-retry brief of a fix-forward chain (issue #1265): the first retry
        closed the coordinator finding with one commit, left the review finding not_closed, and a
        human retried it. Returns that commit and the brief."""
        self._patch_config(retry_policy={"max_developer_retries": 2})
        _, brief = self._fix_forward_brief()
        self._start(brief["dispatch_id"])
        fix, report = self._fix_report(brief)
        report["carried_item_closure"] = [
            {"item_id": "coordinator-finding-1", "commits": [fix]},
            {"item_id": "review-finding-1", "not_closed": "history below the snapshot"},
        ]
        self._submit(brief["dispatch_id"], report)
        self._decide(self.batch_id, "retry", reason_category="requirements")
        again = self._dispatch(self.batch_id, "developer")["brief"]
        self.assertEqual(again["snapshot_commit"], fix)
        self._start(again["dispatch_id"])
        return fix, again

    def _no_commit_report(
        self, brief: JsonObject, closure: list[JsonObject]
    ) -> JsonObject:
        """A developer-retry report on the brief's snapshot: the retry created no commit."""
        head = brief["snapshot_commit"]
        base = self._batch_record(self.batch_id)["base_commit"]
        return self._developer_report(
            brief,
            head,
            git_utils._changed_files_between(self.repo, base, head),
            commit_map=[],
            carried_item_closure=closure,
        )

    def _failed_check_report(self, outcome: str) -> JsonObject:
        """A developer report with one failed check that the environment, not the diff, caused."""
        self._create_batch()
        self._accepted_architect(self.batch_id)
        brief = self._dispatch(self.batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit("x")
        failed = outcome == "completed"
        return self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                candidate,
                changed,
                outcome=outcome,
                checks_run=self._checks(brief, "fail" if failed else "not_run"),
                **(
                    {}
                    if failed
                    else {
                        "blockers": {
                            "status": "present",
                            "details": "the check passed once the worker sandbox was fixed",
                        }
                    }
                ),
            ),
        )

    # -- legacy stale-base records (base_rebase_required, before ADR 0014 removed the check) ----

    def _push_upstream(self, name: str = "upstream") -> str:
        """One commit pushed to origin/master after the batch pinned its integration base."""
        (self.repo / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", name)
        _git(self.repo, "push", "origin", "master")
        return _git(self.repo, "rev-parse", "HEAD")

    def _stale_base_rebase_report(self) -> tuple[str, str, JsonObject, list[str]]:
        """An accepted two-commit candidate on a legacy stale-base record (written before ADR 0014
        removed the base freshness check), and the developer rebase report onto the recorded tip,
        not decided yet. Returns the batch, the tip, the rebase brief and the rebased commits."""
        batch_id = cast(str, self._plan_batch(["one", "two"])["batch_id"])
        self._accepted_architect(batch_id)
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        commits, changed = self._commits("a", "b")
        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                commits[-1],
                changed,
                commit_map=self._commit_map(list(zip(commits, brief["commit_plan"]))),
            ),
        )
        self._decide(batch_id, "accept")
        self._assess(batch_id, commits[-1], changed)
        upstream = self._push_upstream()
        self._edit_batch(
            batch_id,
            next_action="developer",
            required_next_role="developer",
            retry_candidate_required=True,
            base_rebase_required=True,
            rebase_target_commit=upstream,
        )
        rebase = self._dispatch(batch_id, "developer")["brief"]
        self._start(rebase["dispatch_id"])
        _git(self.worktree, "rebase", "master")
        rebased = _git(
            self.worktree, "rev-list", "--reverse", f"{upstream}..HEAD"
        ).splitlines()
        plan = rebase["commit_plan"]
        self._submit(
            rebase["dispatch_id"],
            self._developer_report(
                rebase,
                rebased[-1],
                git_utils._changed_files_between(self.repo, upstream, rebased[-1]),
                commit_map=self._commit_map(list(zip(rebased, plan))),
            ),
        )
        return batch_id, upstream, rebase, rebased

    # -- the rebase-fix-forward route (issue #504) --------------------------------------------

    def _moved_base_retry(self) -> tuple[str, str, str, str]:
        """A two-commit developer report retried after origin/master moved past the batch base,
        with no developer-retry dispatch yet. Returns the batch, the retried candidate, the pinned
        integration base and the tip."""
        batch_id = cast(str, self._plan_batch(["one", "two"])["batch_id"])
        self._accepted_architect(batch_id)
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        commits, changed = self._commits("a", "b")
        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                commits[-1],
                changed,
                commit_map=self._commit_map(list(zip(commits, brief["commit_plan"]))),
            ),
        )
        pinned = self._batch_record(batch_id)["integration_base_commit"]
        upstream = self._push_upstream()
        self._decide(batch_id, "retry", reason_category="code")
        return batch_id, commits[-1], pinned, upstream

    def _rebase_onto(self, snapshot: str, target: str) -> list[str]:
        """Rebase the worktree's commits above the old base onto ``target``, as the developer
        contract prescribes, and return the rebased copies."""
        old_base = _git(self.worktree, "merge-base", snapshot, target)
        _git(self.worktree, "rebase", "--onto", target, old_base)
        return _git(
            self.worktree, "rev-list", "--reverse", f"{target}..HEAD"
        ).splitlines()

    @staticmethod
    def _rebased_map(originals: list[str], copies: list[str]) -> list[JsonObject]:
        return [
            {"commit_sha": copy, "rebased_from": original}
            for original, copy in zip(originals, copies, strict=True)
        ]

    def _developer_briefs(self, batch_id: str) -> list[JsonObject]:
        root = ledger_ops._state_root(self._args(), self.repo)
        return [
            ledger_ops._load_dispatch(root, item["dispatch_id"])
            for item in self._batch_record(batch_id)["dispatches"]
            if item["role"] == "developer"
        ]

    def _packet(self, **flags: object) -> JsonObject:
        return coordinator.decision_packet(
            self._args(batch=self.batch_id, dispatch=None, **flags)
        )

    # -- the rebase route and the rebaser role (issue #1010) ----------------------------------

    def _install_rebaser(self) -> None:
        """Ship the rebaser manifest before the batch pins its runtime snapshot."""
        roles = self.repo / ".harness" / "orchestration" / "roles"
        (roles / "rebaser.md").write_text(
            (ORCHESTRATION_ROOT / "roles" / "rebaser.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "rebaser role")
        _git(self.repo, "push", "origin", "master")

    def _push_conflicting_upstream(self) -> str:
        """An upstream commit that rewrites the file the candidate of ``_accepted_candidate``
        changed, so the rebase stops on a textual conflict."""
        path = self.repo / "services" / "x.py"
        path.parent.mkdir(exist_ok=True)
        path.write_text("UPSTREAM = 1\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "upstream")
        _git(self.repo, "push", "origin", "master")
        return _git(self.repo, "rev-parse", "HEAD")

    def _reviewed_candidate(self, *, rebaser: bool = True) -> str:
        """An accepted, risk-assessed developer candidate with a clean review not decided yet."""
        if rebaser:
            self._install_rebaser()
        batch_id = cast(str, self._create_batch()["batch_id"])
        self._accepted_architect(batch_id)
        candidate = self._accepted_candidate(batch_id)
        self._reported_review(batch_id, candidate)
        return candidate

    def _rebased(self, brief: JsonObject, *, conflict: bool) -> str:
        """Run the rebaser's work in the issue worktree and return the rebased HEAD."""
        target = brief["rebase_target_commit"]
        base = brief["rebaser"]["previous_base_commit"]
        if not conflict:
            _git(self.worktree, "rebase", "--onto", target, base)
        else:
            with self.assertRaises(RuntimeError):
                _git(self.worktree, "rebase", "--onto", target, base)
            (self.worktree / "services" / "x.py").write_text(
                "UPSTREAM = 1\nVALUE = 'x'\n", encoding="utf-8"
            )
            _git(self.worktree, "add", "-A")
            _git(self.worktree, "-c", "core.editor=true", "rebase", "--continue")
        return _git(self.worktree, "rev-parse", "HEAD")

    def _rebase_check(
        self, brief: JsonObject, head: str, **overrides: object
    ) -> JsonObject:
        original = brief["rebaser"]["previous_commits"][0]
        match = git_utils._patch_id(self.repo, original) == git_utils._patch_id(
            self.repo, head
        )
        check: JsonObject = {
            "rebase_target_commit": brief["rebase_target_commit"],
            "previous_base_commit": brief["rebaser"]["previous_base_commit"],
            "rebased": [
                {"rebased_from": original, "commit_sha": head, "patch_id_match": match}
            ],
            "dropped": [],
            "patch_id_mismatches": []
            if match
            else [{"rebased_from": original, "commit_sha": head}],
            "resolved_conflicts": [] if match else ["services/x.py"],
            "generated_files": [],
            "range_diff": None if match else "1:  aaa ! 1:  bbb feat: x",
        }
        check.update(overrides)
        return check

    def _rebaser_report(
        self, brief: JsonObject, head: str, **overrides: object
    ) -> JsonObject:
        defaults: JsonObject = {
            "commit_sha": head,
            "changed_files": git_utils._changed_files_between(
                self.repo, brief["rebase_target_commit"], head
            ),
            "rebase_check": self._rebase_check(brief, head),
        }
        defaults.update(overrides)
        return self._base_report(brief, "rebaser", **defaults)

    def _run_rebaser(self, *, conflict: bool) -> tuple[JsonObject, str, str]:
        """A reviewed candidate whose base moved, accepted into the rebase route, and the rebaser
        report submitted. Returns the rebaser brief, the previous candidate and the rebased HEAD."""
        candidate = self._reviewed_candidate()
        upstream = (
            self._push_conflicting_upstream() if conflict else self._push_upstream()
        )
        self._decide(self.batch_id, "accept")
        brief = self._dispatch(self.batch_id, "rebaser")["brief"]
        self.assertEqual(
            (brief["snapshot_commit"], brief["rebase_target_commit"]),
            (candidate, upstream),
        )
        self._start(brief["dispatch_id"])
        head = self._rebased(brief, conflict=conflict)
        self._submit(brief["dispatch_id"], self._rebaser_report(brief, head))
        return brief, candidate, head

    def _retried_rebaser_head(self) -> tuple[str, str, JsonObject, JsonObject]:
        """A reviewed candidate rebased by the rebaser onto a moved base, the rebaser report blocked
        on a failed check after the rebase, and the developer retry started (issue #1306).
        Returns the upstream tip, the rebased HEAD, the retry decision and the retry brief."""
        self._reviewed_candidate()
        upstream = self._push_upstream()
        self._decide(self.batch_id, "accept")
        brief = self._dispatch(self.batch_id, "rebaser")["brief"]
        self._start(brief["dispatch_id"])
        head = self._rebased(brief, conflict=False)
        self._submit(
            brief["dispatch_id"],
            self._rebaser_report(
                brief,
                head,
                outcome="blocked",
                checks_run=self._checks(brief, "fail"),
                blockers={"status": "present", "details": "a check failed"},
            ),
        )
        decided = self._decide(self.batch_id, "retry", reason_category="code")
        retry = self._dispatch(self.batch_id, "developer")["brief"]
        self._start(retry["dispatch_id"])
        return upstream, head, decided, retry

    # -- delta-review after a fix-forward (issue #625) -----------------------------------------

    SPEC_WARNING = {
        "severity": "warning",
        "summary": "the marker value is not pinned by a test",
        "evidence": "services/x.py:1",
    }

    def _commit_file(self, path: str, message: str, line: str = "FIXED = 1\n") -> str:
        """One commit that appends ``line`` to ``path`` in the worktree; returns its SHA."""
        target = self.worktree / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(line)
        _git(self.worktree, "add", "-A")
        _git(self.worktree, "commit", "-m", message)
        return _git(self.worktree, "rev-parse", "HEAD")

    def _fix_forward_candidate(
        self,
        path: str,
        message: str,
        *,
        standards: tuple[str, list[JsonObject]] = ("clean", []),
    ) -> tuple[JsonObject, JsonObject, str, str]:
        """A reviewed candidate whose Spec warning was retried as a fix-forward, and the accepted,
        assessed developer-retry with one fix commit on ``path``. Returns the retried review brief,
        the developer-retry brief, the reviewed candidate and the fix."""
        batch_id = cast(str, self._plan_batch(["add simple marker"])["batch_id"])
        self._accepted_architect(batch_id)
        _, candidate, changed = self._reported_developer(batch_id)
        self._decide(batch_id, "accept")
        self._assess_without_triggers(batch_id, candidate, changed)
        review = self._reported_review(
            batch_id,
            candidate,
            standards=standards,
            spec=("warning", [dict(self.SPEC_WARNING)]),
        )
        self.assertEqual(
            self._routing(self._decide(batch_id, "retry"))["route"], "fix-forward"
        )
        retry = self._dispatch(batch_id, "developer")["brief"]
        self._start(retry["dispatch_id"])
        fix = self._commit_file(path, message)
        base = self._batch_record(batch_id)["base_commit"]
        fixed = git_utils._changed_files_between(self.repo, base, fix)
        self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                fix,
                fixed,
                commit_map=self._commit_map([(fix, retry["commit_plan"][0])]),
            ),
        )
        self._decide(batch_id, "accept")
        self._assess_without_triggers(batch_id, fix, fixed)
        return review, retry, candidate, fix

    def _review_fields(self, candidate: str, delta_review_of: str | None) -> JsonObject:
        return {
            **self._proposal_fields(self.batch_id, "code-review", "work", candidate),
            "delta_review_of": delta_review_of,
        }

    def _explicit_delta_review(self, candidate: str, prior: str) -> JsonObject:
        """The code-review brief ``dispatch create --delta-review-of <prior>`` creates."""
        fields = self._review_fields(candidate, prior)
        digest = coordinator.create_dispatch(self._args(propose=True, **fields))[
            "transition_digest"
        ]
        return cast(
            JsonObject,
            coordinator.create_dispatch(
                self._args(transition_digest=digest, **fields, **self._approval())
            )["brief"],
        )

    def _entry(self, dispatch_id: str) -> JsonObject:
        return cast(
            JsonObject,
            next(
                item
                for item in self._batch_record(self.batch_id)["dispatches"]
                if item["dispatch_id"] == dispatch_id
            ),
        )

    def _review_report(
        self, brief: JsonObject, carried: dict[str, str] | None = None
    ) -> JsonObject:
        """A clean composite review of ``brief``; ``carried`` maps an item id to its status."""
        review: JsonObject = {
            "candidate_commit": brief["candidate_commit"],
            "scope": brief["review_scope"],
            **self._axes(("clean", []), ("clean", [])),
        }
        if carried is not None:
            review["carried_items"] = [
                {"item_id": item_id, "status": status, "evidence": "services/x.py:2"}
                for item_id, status in carried.items()
            ]
        return self._base_report(brief, "code-review", review=review)

    def _accept_review_then_qa(
        self, brief: JsonObject, carried: dict[str, str] | None = None
    ) -> tuple[JsonObject, JsonObject]:
        """Accept a clean review of ``brief``; return the batch and the QA brief that follows."""
        self._start(brief["dispatch_id"], checkout=self.worktree)
        self._submit(brief["dispatch_id"], self._review_report(brief, carried))
        accepted = self._decide(self.batch_id, "accept")
        qa = self._dispatch(self.batch_id, "qa", candidate=brief["candidate_commit"])
        return accepted, cast(JsonObject, qa["brief"])

    def _rebased_fix_forward(
        self, *, conflict: bool = False, fixed: bool = True, dropped: bool = False
    ) -> tuple[JsonObject, str, str, list[str], str | None]:
        """A reviewed one-commit candidate whose Spec warning was retried as a rebase-fix-forward
        after origin/master moved, rebased (with ``conflict``, through a conflict resolved with
        changes; with ``dropped``, without carrying the reviewed commit, which the report maps as
        dropped) and, with ``fixed``, fixed by one commit inside the reviewed file; accepted and
        assessed. Returns the review brief, the reviewed candidate, the tip, the rebased copies and
        the fix (``None`` without one)."""
        batch_id = cast(str, self._plan_batch(["add simple marker"])["batch_id"])
        self._accepted_architect(batch_id)
        _, candidate, changed = self._reported_developer(batch_id)
        self._decide(batch_id, "accept")
        self._assess_without_triggers(batch_id, candidate, changed)
        review = self._reported_review(
            batch_id, candidate, spec=("warning", [dict(self.SPEC_WARNING)])
        )
        if conflict:
            (self.repo / "services").mkdir(exist_ok=True)
            (self.repo / "services" / "x.py").write_text(
                "VALUE = 'upstream'\n", encoding="utf-8"
            )
        upstream = self._push_upstream()
        self.assertEqual(
            self._routing(self._decide(batch_id, "retry"))["route"],
            "rebase-fix-forward",
        )
        retry = self._dispatch(batch_id, "developer")["brief"]
        self._start(retry["dispatch_id"])
        if conflict:
            with self.assertRaises(RuntimeError):
                _git(self.worktree, "rebase", upstream)
            (self.worktree / "services" / "x.py").write_text(
                "VALUE = 'x'\nUPSTREAM = 'upstream'\n", encoding="utf-8"
            )
            _git(self.worktree, "add", "services/x.py")
            _git(self.worktree, "-c", "core.editor=true", "rebase", "--continue")
            copies = _git(
                self.worktree, "rev-list", "--reverse", f"{upstream}..HEAD"
            ).splitlines()
        elif dropped:
            _git(self.worktree, "reset", "--hard", upstream)
            copies = []
        else:
            copies = self._rebase_onto(candidate, upstream)
        fix = (
            self._commit_file("services/x.py", "fix: pin the marker value")
            if fixed
            else None
        )
        head = fix or copies[-1]
        commit_map = (
            [{"rebased_from": candidate, "dropped": "the fix replaces the marker"}]
            if dropped
            else self._rebased_map([candidate], copies)
        )
        closure: JsonObject = {
            "item_id": "review-finding-1",
            "not_closed": "the finding needs a product decision",
        }
        if fix is not None:
            commit_map += self._commit_map([(fix, retry["commit_plan"][0])])
            closure = {"item_id": "review-finding-1", "commits": [fix]}
        head_changed = git_utils._changed_files_between(self.repo, upstream, head)
        self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                head,
                head_changed,
                commit_map=commit_map,
                carried_item_closure=[closure],
            ),
        )
        if fix is not None:
            self._decide(batch_id, "accept")
        else:
            self._decide(batch_id, "override-warning", note=closure["not_closed"])
        self._assess_without_triggers(batch_id, head, head_changed)
        return review, candidate, upstream, copies, fix

    # -- incomplete items of a read-only role (issue #501) -------------------------------------

    def _reported_architect_with_items(
        self, *items: JsonObject, batch_id: str | None = None
    ) -> JsonObject:
        """An architect report that left ``items`` (default: one developer item) undone."""
        if batch_id is None:
            batch_id = cast(str, self._create_batch()["batch_id"])
        brief: JsonObject = self._dispatch(batch_id, "architect")["brief"]
        self._start(brief["dispatch_id"])
        self._submit(
            brief["dispatch_id"],
            self._base_report(
                brief,
                "architect",
                incomplete_items=list(items) or [dict(INCOMPLETE_ITEM)],
            ),
        )
        return brief

    def _root(self) -> Path:
        return ledger_ops._state_root(self._args(), self.repo)

    def _incomplete(self, brief: JsonObject, *items: JsonObject) -> JsonObject:
        """The incomplete-item section a decision recorded for ``brief``'s report, as a later
        brief carries it; ``items`` pairs each item id with its ``source`` overrides."""
        report_sha256 = self._report_evidence(self.batch_id, brief["dispatch_id"])[
            "report_sha256"
        ]
        rows = []
        for item in items:
            target = item["target_role"]
            rows.append(
                {
                    "item_id": item["item_id"],
                    "source": {
                        "kind": "incomplete-item",
                        "dispatch_id": brief["dispatch_id"],
                        "report_sha256": report_sha256,
                        "role": brief["role"],
                        "target_role": target,
                        "route": item["route"],
                        "reason": INCOMPLETE_ITEM["reason"],
                        "reason_category": item.get("reason_category"),
                    },
                    "summary": INCOMPLETE_ITEM["brief_item"],
                    "files": [],
                    "expected_evidence": f"The {target} completion report shows this "
                    "brief item done.",
                }
            )
        return {"incomplete-item": rows}

    # -- approval_policy: auto (issue #643) ---------------------------------------------------

    AUTO_POLICY: ClassVar[JsonObject] = {
        "approval_policy": "auto",
        "worker_attestation_required": True,
    }

    def _auto_batch(self, **plan: object) -> str:
        """A batch planned and approved under ``approval_policy: auto``, without a human."""
        self._patch_config(**self.AUTO_POLICY)
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            self.branch,
            str(self.worktree),
            "master",
        )
        batch = coordinator.create_batch(self._args(**{**self._batch_plan(), **plan}))
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], approved_by=None, approved_at=None)
        )
        self.batch_id = batch["batch_id"]
        return cast(str, batch["batch_id"])

    def _auto_dispatch(
        self, role: str, *, purpose: str = "work", candidate: str | None = None
    ) -> JsonObject:
        """``dispatch create`` without ``--approved-by``: the policy approves the transition."""
        return cast(
            JsonObject,
            coordinator.create_dispatch(
                self._args(
                    transition_digest=None,
                    approved_by=None,
                    approved_at=None,
                    **self._proposal_fields(self.batch_id, role, purpose, candidate),
                )
            )["brief"],
        )

    def _auto_records(self, kind: str | None = None) -> list[JsonObject]:
        records = self._batch_record(self.batch_id).get("auto_decisions", [])
        return [item for item in records if kind is None or item["kind"] == kind]

    def _auto_decide(self, **inputs: object) -> JsonObject:
        return coordinator.auto_decide(
            self._args(
                batch=self.batch_id,
                **{
                    "findings_file": None,
                    "commit_plan_file": None,
                    "bug_ticket": None,
                    "block_bypass": False,
                    "note": None,
                    **inputs,
                },
            )
        )

    def _auto_developer_brief(self, **plan: object) -> JsonObject:
        """The developer brief the chain dispatched after a clean architect report."""
        self._auto_batch(**plan)
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )
        developer_id = self._batch_record(self.batch_id)["dispatches"][-1][
            "dispatch_id"
        ]
        self._start(developer_id)
        return coordinator._read_object(
            self._records() / "dispatches" / f"{developer_id}.json", "dispatch"
        )

    def _narrowed_architect_round(self, item: JsonObject) -> JsonObject:
        """One architect dispatch that reports ``item`` again, then batch auto-decide on it."""
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"],
            self._base_report(architect, "architect", incomplete_items=[item]),
        )
        return self._auto_decide()

    def _assert_stopped(self, result: JsonObject, category: str, reason: str) -> None:
        """The stop and the final report are recorded once, in one valid batch write."""
        stored = self._batch_record(self.batch_id)
        self.assertEqual(result["outcome"], "stopped")
        self.assertEqual(
            (stored["auto_stop"]["category"], stored["auto_stop"]["reason"]),
            (category, reason),
        )
        self.assertEqual(
            (stored["auto_report"]["outcome"], stored["auto_report"]["stop"]),
            ("stopped", stored["auto_stop"]),
        )
        history._validate_batch_integrity(
            ledger_ops._state_root(self._args(), self.repo), stored
        )
        rendered = coordinator.auto_report(self._args(batch=self.batch_id))
        self.assertEqual(
            (rendered["recorded"], rendered["report"]), (True, stored["auto_report"])
        )

    def _auto_architect_report(self) -> None:
        """A pending architect report that the policy does not accept by itself."""
        self._auto_batch()
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"],
            self._base_report(
                architect,
                "architect",
                risks={"status": "present", "details": "a wide plan"},
            ),
        )
