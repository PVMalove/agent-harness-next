"""Role contract and payload validation tests for pr-preparation (#1175)."""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path

import pytest

from harness.orchestration import contract, operational_guards, runtime_attestation
from harness.orchestration.core import constants, role_compatibility, system_fields
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow import recovery

ROOT = Path(__file__).resolve().parents[2]
ROLE_MANIFEST = ROOT / "harness/orchestration/roles/pr-preparation.md"
COMMIT_A = "a" * 40
COMMIT_B = "b" * 40


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_repo(tmp_path: Path, *, base_branch: str = "master") -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", base_branch)
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")
    harness_dir = repo / ".harness"
    harness_dir.mkdir(parents=True)
    (harness_dir / "project.json").write_text(
        json.dumps(
            {
                "base_branch": base_branch,
                "branch_pattern": r"^feature/issue-[0-9]+-.+",
                "language": "ru",
            }
        ),
        encoding="utf-8",
    )
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    head = _git(repo, "rev-parse", "HEAD")
    return repo, head


def _dispatch(
    *,
    role: str = "pr-preparation",
    ticket: str = "#1175",
    branch: str = "feature/issue-1175-pr-prep",
    candidate_commit: str = COMMIT_A,
) -> dict[str, object]:
    return {
        "dispatch_id": "dispatch-00000000-0000-0000-0000-000000000001",
        "batch_id": "batch-00000000-0000-0000-0000-000000000001",
        "ticket": ticket,
        "role": role,
        "purpose": "work",
        "access": "read-only",
        "branch": branch,
        "candidate_commit": candidate_commit,
        "verification_commands": [],
        "write_paths": [],
    }


def _report(
    *,
    role: str = "pr-preparation",
    outcome: str = "completed",
    ticket: str = "#1175",
    commit_sha: str = "not applicable — read-only role",
    changed_files: list[str] | None = None,
    checks_run: list[dict[str, object]] | None = None,
    pr_preparation: dict[str, object] | None = None,
    include_pr_preparation: bool = True,
) -> dict[str, object]:
    data: dict[str, object] = {
        "dispatch_id": "dispatch-00000000-0000-0000-0000-000000000001",
        "ticket": ticket,
        "role": role,
        "outcome": outcome,
        "output": "Подготовлены данные PR.",
        "commit_sha": commit_sha,
        "changed_files": [] if changed_files is None else changed_files,
        "checks_run": [] if checks_run is None else checks_run,
        "risks": {"status": "none", "details": ""},
        "blockers": {"status": "none", "details": ""},
        "next_coordinator_action": "Дождаться подтверждения разработчика.",
        "report_language": "ru",
    }
    if include_pr_preparation:
        data["pr_preparation"] = (
            {
                "title": "feat: add pr-preparation role",
                "description": "Summary of changes.\n\nRelated to #1175",
                "branch": "feature/issue-1175-pr-prep",
                "target_branch": "integration/orchestration",
                "candidate_commit": COMMIT_A,
                "ticket": "#1175",
            }
            if pr_preparation is None
            else pr_preparation
        )
    return data


def test_pr_preparation_role_manifest_and_registrations() -> None:
    manifest = contract.load_role_manifest(ROLE_MANIFEST)
    assert manifest["name"] == "pr-preparation"
    assert manifest["mode"] == "read-only"
    assert manifest["required_capabilities"] == ["code-review"]
    assert contract.validate_role_manifest_data(
        manifest, "pr-preparation", ROLE_MANIFEST.name, source="builtin"
    ) == []

    registry = system_fields.load_registry()
    assert "pr-preparation" in registry.fields["pipeline.role"].values
    assert "pr_preparation" in constants.REPORT_OPTIONAL_FIELDS
    assert "pr-preparation" in constants.WORKER_ROLES_REQUIRING_ISSUE_WORKTREE
    assert "pr-preparation" in constants.BLOCK_BYPASS_STAGES
    assert "pr-preparation" in constants.CARRIED_ITEM_BRIEF_ROLES["incomplete-item"]
    assert constants.INCOMPLETE_ITEM_TARGET_ROLES["pr-preparation"] == ("pr-preparation",)
    assert "pr-preparation" in contract.NO_GATE_WORK_ROLES
    assert "pr-preparation" in operational_guards.KEYED_READ_ONLY_ROLES
    assert "pr-preparation" in role_compatibility.STANDARD_CONTEXT_PACKAGE_ROLES
    assert recovery.STAGE_RANKS["pr-preparation"] == recovery.STAGE_RANKS["publish"]
    assert recovery.STAGE_RANKS["pr-preparation"] > recovery.STAGE_RANKS["mutation-qa"]
    assert runtime_attestation.requires_attestation({"role": "pr-preparation", "access": "read-only"})


def test_pr_preparation_payload_valid_for_integration_and_default_branch() -> None:
    from harness.orchestration.workflow import pr_preparation

    dispatch = _dispatch()
    project = {"base_branch": "master", "branch_pattern": r"^feature/issue-[0-9]+-.+"}
    integration_batch = {"integration_ref": "integration/orchestration"}
    report_int = _report()
    payload = pr_preparation.validate_report(
        report_int, dispatch, batch=integration_batch, project=project
    )
    assert payload is not None
    digest_1 = pr_preparation.pr_payload_sha256(payload)
    digest_2 = pr_preparation.pr_payload_sha256(copy.deepcopy(payload))
    assert digest_1 == digest_2
    assert len(digest_1) == 64

    default_batch = {"integration_ref": "master"}
    report_def = _report(
        pr_preparation={
            "title": "feat: add pr-preparation role",
            "description": "Summary of changes.\n\nCloses #1175",
            "branch": "feature/issue-1175-pr-prep",
            "target_branch": "master",
            "candidate_commit": COMMIT_A,
            "ticket": "#1175",
            "labels": ["orchestration"],
            "body_file": ".harness/.sandboxes/pr_body/pr-body-1175-role.md",
        }
    )
    validated_def = pr_preparation.validate_report(
        report_def, dispatch, batch=default_batch, project=project
    )
    assert validated_def is not None
    assert pr_preparation.pr_payload_sha256(validated_def) != digest_1


def test_pr_preparation_payload_rejects_missing_and_wrong_role() -> None:
    from harness.orchestration.workflow import pr_preparation

    dispatch = _dispatch()
    project = {"base_branch": "master"}
    with pytest.raises(CoordinatorError, match="pr_preparation"):
        pr_preparation.validate_report(
            _report(include_pr_preparation=False), dispatch, project=project
        )

    assert (
        pr_preparation.validate_report(
            _report(outcome="blocked", include_pr_preparation=False),
            dispatch,
            project=project,
        )
        is None
    )

    with pytest.raises(CoordinatorError, match="only pr-preparation"):
        pr_preparation.validate_report(
            _report(role="code-review"), _dispatch(role="code-review"), project=project
        )


@pytest.mark.parametrize(
    "bad_key",
    sorted(
        {
            "auto_merge",
            "automerge",
            "merge",
            "merge_method",
            "auto_publish",
            "auto_open",
            "open_pr",
            "publish_pr",
            "merged",
        }
    ),
)
def test_pr_preparation_payload_rejects_automation_keys_even_false_or_null(
    bad_key: str,
) -> None:
    from harness.orchestration.workflow import pr_preparation

    dispatch = _dispatch()
    project = {"base_branch": "master"}
    for bad_val in (False, None, True):
        report = _report()
        assert isinstance(report["pr_preparation"], dict)
        report["pr_preparation"][bad_key] = bad_val
        with pytest.raises(CoordinatorError, match=bad_key):
            pr_preparation.validate_report(report, dispatch, project=project)


@pytest.mark.parametrize("bad_label", ["auto-merge", "AutoMerge", "merge-when-ready"])
def test_pr_preparation_payload_rejects_auto_merge_labels(bad_label: str) -> None:
    from harness.orchestration.workflow import pr_preparation

    dispatch = _dispatch()
    project = {"base_branch": "master"}
    report = _report()
    assert isinstance(report["pr_preparation"], dict)
    report["pr_preparation"]["labels"] = ["enhancement", bad_label]
    with pytest.raises(CoordinatorError, match="label"):
        pr_preparation.validate_report(report, dispatch, project=project)


def test_pr_preparation_payload_enforces_field_and_branch_bindings(tmp_path: Path) -> None:
    from harness.orchestration.workflow import pr_preparation

    repo, head = _init_repo(tmp_path)
    dispatch = _dispatch(candidate_commit=head)
    batch = {"integration_ref": "integration/orchestration"}
    project = {"base_branch": "master", "branch_pattern": r"^feature/issue-[0-9]+-.+"}

    def _base_payload() -> dict[str, object]:
        return {
            "title": "feat: add pr-preparation",
            "description": "Body\n\nRelated to #1175",
            "branch": "feature/issue-1175-pr-prep",
            "target_branch": "integration/orchestration",
            "candidate_commit": head,
            "ticket": "#1175",
        }

    # Multiline title
    bad_title = _base_payload()
    bad_title["title"] = "line1\nline2"
    with pytest.raises(CoordinatorError, match="title"):
        pr_preparation.validate_report(_report(pr_preparation=bad_title), dispatch, batch=batch, repo=repo, project=project)

    # Candidate mismatch
    bad_sha = _base_payload()
    bad_sha["candidate_commit"] = COMMIT_B
    with pytest.raises(CoordinatorError, match="candidate_commit"):
        pr_preparation.validate_report(_report(pr_preparation=bad_sha), dispatch, batch=batch, repo=repo, project=project)

    # Ticket mismatch
    bad_ticket = _base_payload()
    bad_ticket["ticket"] = "#9999"
    with pytest.raises(CoordinatorError, match="ticket"):
        pr_preparation.validate_report(_report(pr_preparation=bad_ticket), dispatch, batch=batch, repo=repo, project=project)

    # Target branch mismatch against batch
    bad_target = _base_payload()
    bad_target["target_branch"] = "master"
    with pytest.raises(CoordinatorError, match="target_branch"):
        pr_preparation.validate_report(_report(pr_preparation=bad_target), dispatch, batch=batch, repo=repo, project=project)

    # Footer rule: Closes on integration branch rejected
    bad_int_footer = _base_payload()
    bad_int_footer["description"] = "Body\n\nCloses #1175"
    with pytest.raises(CoordinatorError, match="Related to #1175"):
        pr_preparation.validate_report(_report(pr_preparation=bad_int_footer), dispatch, batch=batch, repo=repo, project=project)

    # Footer rule: Related to on default branch rejected
    bad_def_footer = _base_payload()
    bad_def_footer["target_branch"] = "master"
    with pytest.raises(CoordinatorError, match="Closes #1175"):
        pr_preparation.validate_report(
            _report(pr_preparation=bad_def_footer),
            dispatch,
            batch={"integration_ref": "master"},
            repo=repo,
            project=project,
        )

    # Unsafe body_file rejected
    for unsafe_path in (
        "/tmp/pr-body-1175.md",
        ".harness/.sandboxes/pr_body/../evil-pr-body.md",
        ".harness/.sandboxes/other/pr-body-1175.md",
        ".harness/.sandboxes/pr_body/notes.md",
    ):
        bad_body = _base_payload()
        bad_body["body_file"] = unsafe_path
        with pytest.raises(CoordinatorError, match="body_file"):
            pr_preparation.validate_report(
                _report(pr_preparation=bad_body), dispatch, batch=batch, repo=repo, project=project
            )

    # Non-issue branch rejected
    bad_branch_dispatch = _dispatch(branch="release/2.1.0", candidate_commit=head)
    bad_branch = _base_payload()
    bad_branch["branch"] = "release/2.1.0"
    with pytest.raises(CoordinatorError, match="branch"):
        pr_preparation.validate_report(
            _report(pr_preparation=bad_branch),
            bad_branch_dispatch,
            batch=batch,
            repo=repo,
            project=project,
        )


def test_pr_preparation_report_rejects_changed_files_and_commit_sha() -> None:
    from harness.orchestration.workflow import reports

    manifest = contract.load_role_manifest(ROLE_MANIFEST)
    dispatch = _dispatch()
    with pytest.raises(CoordinatorError, match="changed files"):
        reports._validate_report(
            _report(changed_files=["README.md"]),
            dispatch,
            manifest,
            None,
        )
    with pytest.raises(CoordinatorError, match="commit SHA"):
        reports._validate_report(
            _report(commit_sha=COMMIT_A),
            dispatch,
            manifest,
            None,
        )
    # Valid report with empty checks_run passes _validate_report and renders markdown summary.
    valid_report = _report()
    reports._validate_report(valid_report, dispatch, manifest, None)
    md = reports._report_markdown(valid_report)
    assert "pr-preparation" in md.lower() or "PR preparation" in md
    assert "integration/orchestration" in md
    assert COMMIT_A in md
