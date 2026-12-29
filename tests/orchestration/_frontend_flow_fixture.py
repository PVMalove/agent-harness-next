"""Shared deterministic test fixture for controlled frontend-flow acceptance (#1177)."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import shutil
import subprocess
import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from harness import flows
from harness.adapters import modern_web_guidance as mwg
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.ledger import (
    BatchRecord,
    DispatchStatusRecord,
    LifecycleLedger,
    ledger_ops,
)
from harness.orchestration.workflow import (
    auto_policy,
    batch as batch_workflow,
    dispatch as dispatch_workflow,
    flow_execution,
    pr_preparation,
    reports,
)
from tests.orchestration.legacy_state import seed_file_ledger

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLE_FILES = (
    "frontend-developer",
    "review-standards",
    "review-spec",
    "review-unslop",
    "pr-preparation",
    "architect",
    "developer",
    "code-review",
    "qa",
    "conflict-resolver",
)
NONE_EVIDENCE: JsonObject = {"status": "none", "details": ""}
DEFAULT_DOD = [
    "Render the updated primary action button in src/Button.tsx.",
    "Preserve accessible labels and keyboard focus states.",
]
DEFAULT_PROHIBITED = [
    "Do not auto-merge PRs or bypass human confirmation.",
    "Do not override project requirements with skill aesthetic rules.",
]


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def git_cmd(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, f"git {' '.join(args)} failed in {cwd}: {result.stderr}"
    return result.stdout.strip()


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def copy_role_manifests(repo: Path, roles: tuple[str, ...] = ROLE_FILES) -> None:
    src_dir = REPO_ROOT / "harness/orchestration/roles"
    dst_dir = repo / ".harness/orchestration/roles"
    dst_dir.mkdir(parents=True, exist_ok=True)
    for role in roles:
        shutil.copy2(src_dir / f"{role}.md", dst_dir / f"{role}.md")


def make_mwg_pin_and_tarball(tmp_path: Path) -> tuple[Path, dict[str, object]]:
    """Build an offline fixture tarball and matching pin for modern-web-guidance@1.0.5."""
    tgz = tmp_path / "mwg-1.0.5.tgz"
    lic = b"Apache License 2.0 fixture for controlled acceptance\n"
    notices = b"Third-party notices fixture\n"
    entry = (
        "const args = process.argv.slice(2);\n"
        'if (args[0] === "--version") { console.log("1.0.5"); process.exit(0); }\n'
        'console.log(JSON.stringify({ version: "1.0.5", args }));\n'
    ).encode("utf-8")
    pkg = json.dumps(
        {
            "name": "modern-web-guidance",
            "version": "1.0.5",
            "engines": {"node": ">=22.0.0"},
        }
    ).encode("utf-8")

    with tarfile.open(tgz, "w:gz") as tf:
        for rel, content in (
            ("package/package.json", pkg),
            ("package/LICENSE", lic),
            ("package/THIRD_PARTY_NOTICES", notices),
            ("package/skills/modern-web-guidance/modern-web.mjs", entry),
        ):
            info = tarfile.TarInfo(rel)
            info.size = len(content)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(content))

    raw = tgz.read_bytes()
    pin: dict[str, object] = {
        "schema_version": 1,
        "id": "modern-web-guidance",
        "license": "Apache-2.0",
        "license_sha256": hashlib.sha256(lic).hexdigest(),
        "notices_sha256": hashlib.sha256(notices).hexdigest(),
        "git": {
            "url": "https://github.com/GoogleChrome/modern-web-guidance",
            "commit": "f86bda736bdb4cf7391e097b74adb0c2c8b700d0",
            "source_ref": "refs/tags/v1.0.5",
            "path": "skills/modern-web-guidance",
            "skill_sha256": "a" * 64,
        },
        "cli": {
            "package": "modern-web-guidance",
            "version": "1.0.5",
            "tarball_url": "https://registry.npmjs.org/modern-web-guidance/-/modern-web-guidance-1.0.5.tgz",
            "integrity": "sha512-"
            + base64.b64encode(hashlib.sha512(raw).digest()).decode("ascii"),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "shasum": hashlib.sha1(raw).hexdigest(),
            "entrypoint": "package/skills/modern-web-guidance/modern-web.mjs",
            "entrypoint_sha256": hashlib.sha256(entry).hexdigest(),
            "license_path": "package/LICENSE",
            "notices_path": "package/THIRD_PARTY_NOTICES",
            "min_node_major": 22,
        },
    }
    return tgz, pin


def create_bare_skill_git_repo(
    tmp_path: Path,
    repo_name: str,
    *,
    skill_path: str,
    skill_name: str,
    description: str,
    license_text: str,
) -> tuple[str, str, Path]:
    """Create a local bare Git repository with LICENSE and SKILL.md for `file://` pinning."""
    work = (tmp_path / f"{repo_name}-src").resolve()
    work.mkdir(parents=True, exist_ok=True)
    git_cmd(work, "init", "-b", "main")
    git_cmd(work, "config", "user.name", "Fixture")
    git_cmd(work, "config", "user.email", "fixture@example.invalid")
    (work / "LICENSE").write_text(license_text, encoding="utf-8")
    skill_file = work / skill_path / "SKILL.md"
    skill_file.parent.mkdir(parents=True, exist_ok=True)
    skill_file.write_text(
        f"---\nname: {skill_name}\ndescription: {description}\n---\n\n# {skill_name}\n",
        encoding="utf-8",
    )
    git_cmd(work, "add", ".")
    git_cmd(work, "commit", "-m", f"feat: seed {skill_name} fixture")
    commit = git_cmd(work, "rev-parse", "HEAD")

    bare = (tmp_path / f"{repo_name}.git").resolve()
    git_cmd(tmp_path, "clone", "--bare", str(work), str(bare))
    return bare.as_uri(), commit, bare


def build_frontend_flows_config(
    *,
    mwg_url: str,
    mwg_commit: str,
    unslop_url: str,
    unslop_commit: str,
    ui_rule_path: str = ".harness/rules/ui-design-system.md",
    ui_agent_path: str = ".harness/agents/ui-helper.md",
) -> JsonObject:
    return {
        "version": 1,
        "default_flow": "frontend",
        "resources": {
            "modern-web-guidance": {
                "kind": "skill",
                "source": {
                    "type": "git",
                    "url": mwg_url,
                    "commit": mwg_commit,
                    "path": "skills/modern-web-guidance",
                },
            },
            "unslop": {
                "kind": "skill",
                "source": {
                    "type": "git",
                    "url": unslop_url,
                    "commit": unslop_commit,
                    "path": "skills/unslop",
                },
            },
            "ui-rule": {
                "kind": "rule",
                "source": {"type": "local", "path": ui_rule_path},
            },
            "ui-agent": {
                "kind": "agent",
                "source": {"type": "local", "path": ui_agent_path},
            },
        },
        "profiles": {
            "frontend_dev": {
                "resources": ["modern-web-guidance", "ui-rule", "ui-agent"],
            },
            "review_unslop_prof": {
                "resources": ["unslop"],
            },
            "frontend_fix_unslop": {
                "resources": ["modern-web-guidance", "unslop", "ui-rule"],
            },
        },
        "flows": {
            "frontend": {
                "start": "dev",
                "stages": {
                    "dev": {
                        "kind": "role",
                        "role": "frontend-developer",
                        "profile": "frontend_dev",
                        "on": {"completed": "rev_standards"},
                        "max_visits": 3,
                    },
                    "rev_standards": {
                        "kind": "role",
                        "role": "review-standards",
                        "on": {"completed": "rev_spec"},
                        "max_visits": 4,
                    },
                    "rev_spec": {
                        "kind": "role",
                        "role": "review-spec",
                        "on": {"completed": "rev_unslop"},
                        "max_visits": 4,
                    },
                    "rev_unslop": {
                        "kind": "role",
                        "role": "review-unslop",
                        "profile": "review_unslop_prof",
                        "on": {"completed": "review_gate"},
                        "max_visits": 4,
                    },
                    "review_gate": {
                        "kind": "gate",
                        "gate": "review-gate",
                        "on": {
                            "approved": "qa",
                            "changes_requested": "fix",
                            "changes_requested_unslop": "fix_unslop",
                            "blocked": "halt",
                        },
                        "max_visits": 4,
                    },
                    "fix": {
                        "kind": "role",
                        "role": "frontend-developer",
                        "profile": "frontend_dev",
                        "on": {"completed": "rev_standards"},
                        "max_visits": 3,
                    },
                    "fix_unslop": {
                        "kind": "role",
                        "role": "frontend-developer",
                        "profile": "frontend_fix_unslop",
                        "on": {"completed": "rev_standards"},
                        "max_visits": 3,
                    },
                    "qa": {
                        "kind": "role",
                        "role": "qa",
                        "on": {
                            "completed": "pr_prep",
                            "changes_requested": "fix",
                            "failed": "fix",
                        },
                        "max_visits": 4,
                    },
                    "pr_prep": {
                        "kind": "role",
                        "role": "pr-preparation",
                        "on": {"completed": "pr_confirm"},
                        "max_visits": 3,
                    },
                    "pr_confirm": {
                        "kind": "gate",
                        "gate": "human-approval",
                        "on": {"approved": "publish", "rejected": "halt"},
                        "max_visits": 3,
                    },
                    "publish": {
                        "kind": "role",
                        "role": "frontend-developer",
                        "profile": "frontend_dev",
                        "purpose": "publish",
                        "on": {"completed": "end"},
                    },
                },
            }
        },
    }


@dataclass
class ControlledEnv:
    repo: Path
    origin: Path
    worktree: Path
    root: Path
    base_commit: str
    ticket: str
    branch: str
    integration_branch: str | None
    mwg_tgz: Path
    mwg_pin: dict[str, object]
    mwg_installed: mwg.InstalledCli
    flows_config: JsonObject
    mwg_url: str
    mwg_commit: str
    unslop_url: str
    unslop_commit: str


def setup_controlled_repo(
    tmp_path: Path,
    *,
    with_flows_file: bool = True,
    approval_policy: str = "auto",
    ticket: str = "#1177",
    branch: str = "feature/issue-1177-frontend-acceptance",
    integration_branch: str | None = "integration/frontend",
) -> ControlledEnv:
    """Create an isolated repo, bare origin, linked worktree, ledger, MWG CLI and resource repos."""
    repo = (tmp_path / "repo").resolve()
    repo.mkdir()
    git_cmd(repo, "init", "-b", "main")
    git_cmd(repo, "config", "user.name", "Acceptance Test")
    git_cmd(repo, "config", "user.email", "acceptance@example.invalid")
    (repo / ".gitignore").write_text(
        "/.harness/\n/.agents/\n/.claude/*\n", encoding="utf-8"
    )
    (repo / "README.md").write_text("controlled acceptance fixture\n", encoding="utf-8")
    git_cmd(repo, "add", ".")
    git_cmd(repo, "commit", "-m", "test: initial commit")
    base_commit = git_cmd(repo, "rev-parse", "HEAD")

    origin = (tmp_path / "origin.git").resolve()
    git_cmd(tmp_path, "init", "--bare", str(origin))
    git_cmd(repo, "remote", "add", "origin", str(origin))
    git_cmd(repo, "push", "-u", "origin", "main")

    if integration_branch is not None:
        git_cmd(repo, "branch", integration_branch, "main")
        git_cmd(repo, "push", "-u", "origin", integration_branch)

    wt = (tmp_path / "wt").resolve()
    base_ref = integration_branch or "main"
    git_cmd(repo, "worktree", "add", "-b", branch, str(wt), base_ref)

    write_json(
        repo / ".harness/project.json",
        {
            "base_branch": "main",
            "branch_pattern": r"^feature/issue-[0-9]+-.+",
            "language": "ru",
            "tracker": {
                "type": "github",
                "host": "github.com",
                "project": "org/acceptance-fixture",
            },
        },
    )
    capabilities = [
        "architecture-analysis",
        "backend-development",
        "frontend-development",
        "code-review",
        "independent-verification",
        "conflict-resolution",
    ]
    write_json(
        repo / ".harness/orchestration.json",
        {
            "concurrency_budget": 2,
            "approval_policy": approval_policy,
            "approval_ttl_seconds": 14400,
            "worker_attestation_required": True,
            "retry_policy": {"max_developer_retries": 3},
            "verification_commands": ["true"],
            "provider_profiles": {
                "claude-profile": {
                    "capabilities": capabilities,
                    "fallback": [],
                    "known_limitations": [],
                },
                "codex-profile": {
                    "capabilities": capabilities,
                    "fallback": [],
                    "known_limitations": [],
                },
            },
            "assignment_plans": {
                role: {
                    "default_runtime": "codex",
                    "transport": "external",
                    "write_paths": ["**"],
                    "runtimes": {
                        "claude": {
                            "model": "test-claude-model",
                            "effort": "high",
                            "profiles": ["claude-profile"],
                        },
                        "codex": {
                            "model": "test-codex-model",
                            "effort": "low",
                            "profiles": ["codex-profile"],
                        },
                    },
                }
                for role in ROLE_FILES
            },
        },
    )
    copy_role_manifests(repo)

    # Local project rule and agent resources referenced by flows.json.
    ui_rule = repo / ".harness/rules/ui-design-system.md"
    ui_rule.parent.mkdir(parents=True, exist_ok=True)
    ui_rule.write_text("# UI Design System\n\nProject tokens take precedence.\n", encoding="utf-8")
    ui_agent = repo / ".harness/agents/ui-helper.md"
    ui_agent.parent.mkdir(parents=True, exist_ok=True)
    ui_agent.write_text(
        "---\nname: ui-helper\ndescription: Helps inspect UI tokens.\n---\n",
        encoding="utf-8",
    )

    mwg_url, mwg_commit, _ = create_bare_skill_git_repo(
        tmp_path,
        "mwg-skill",
        skill_path="skills/modern-web-guidance",
        skill_name="modern-web-guidance",
        description="Modern Web Guidance fixture skill.",
        license_text="Apache-2.0 fixture license for modern-web-guidance.\n",
    )
    unslop_url, unslop_commit, _ = create_bare_skill_git_repo(
        tmp_path,
        "unslop-skill",
        skill_path="skills/unslop",
        skill_name="unslop",
        description="Unslop visual craft fixture skill.",
        license_text="MIT fixture license for unslop.\n",
    )
    flows_config = build_frontend_flows_config(
        mwg_url=mwg_url,
        mwg_commit=mwg_commit,
        unslop_url=unslop_url,
        unslop_commit=unslop_commit,
    )
    if with_flows_file:
        write_json(repo / flows.CONFIG_REL, flows_config)

    mwg_tgz, mwg_pin = make_mwg_pin_and_tarball(tmp_path)
    mwg_installed = mwg.prepare_cli(repo, tarball_path=mwg_tgz, pin=mwg_pin)

    root = ledger_ops._state_root(argparse.Namespace(state_dir=None), repo)
    seed_file_ledger(root)

    return ControlledEnv(
        repo=repo,
        origin=origin,
        worktree=wt,
        root=root,
        base_commit=base_commit,
        ticket=ticket,
        branch=branch,
        integration_branch=integration_branch,
        mwg_tgz=mwg_tgz,
        mwg_pin=mwg_pin,
        mwg_installed=mwg_installed,
        flows_config=flows_config,
        mwg_url=mwg_url,
        mwg_commit=mwg_commit,
        unslop_url=unslop_url,
        unslop_commit=unslop_commit,
    )


def create_batch(
    env: ControlledEnv,
    *,
    flow: str | None = None,
    integration_ref: str | None = None,
    auto_approve: bool = True,
    definition_of_done: list[str] | None = None,
    prohibited_change: list[str] | None = None,
    required_gate: list[str] | None = None,
) -> JsonObject:
    created = batch_workflow.create_batch(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            ticket=env.ticket,
            branch=env.branch,
            worktree=str(env.worktree),
            writer_role="frontend-developer" if flow != "builtin-backend" else None,
            allowed_path=["**"],
            zone=None,
            integration_ref=(
                integration_ref if integration_ref is not None else env.integration_branch
            ),
            goal="Verify controlled frontend flow end-to-end acceptance.",
            auto_retry_min_severity=None,
            definition_of_done=definition_of_done or list(DEFAULT_DOD),
            prohibited_change=prohibited_change or list(DEFAULT_PROHIBITED),
            required_gate=required_gate,
            dependency=None,
            expected_file=["src/Button.tsx"],
            expected_service=["web-console"],
            expected_changed_lines=30,
            expected_context_tokens=1000,
            supersedes=None,
            approved_by=None,
            approved_at=None,
            carry_architect=None,
            architect_report_sha256=None,
            architect_confirmed_by=None,
            architect_confirmed_at=None,
            flow=flow,
        )
    )
    if auto_approve:
        batch_workflow.approve_batch(
            argparse.Namespace(
                repo=str(env.repo),
                state_dir=None,
                batch=created["batch_id"],
                approved_by="human-reviewer",
                approved_at=now_iso(),
                note="approved",
            )
        )
    return ledger_ops._load_batch(env.root, str(created["batch_id"]))


def dispatch_stage(
    env: ControlledEnv,
    batch_id: str,
    role: str,
    *,
    runtime: str = "codex",
    purpose: str = "work",
    candidate_commit: str | None = None,
) -> JsonObject:
    batch_now = ledger_ops._load_batch(env.root, batch_id)
    for entry in reversed(cast(list[dict[str, object]], batch_now.get("dispatches") or [])):
        if (
            isinstance(entry, dict)
            and entry.get("role") == role
            and entry.get("state") == "approved"
        ):
            brief = ledger_ops._load_dispatch(env.root, str(entry["dispatch_id"]))
            if candidate_commit is None or brief.get("candidate_commit") == candidate_commit:
                return brief
    model = "test-claude-model" if runtime == "claude" else "test-codex-model"
    effort = "high" if runtime == "claude" else "low"
    proposal = dispatch_workflow.create_dispatch(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            batch=batch_id,
            role=role,
            runtime=runtime,
            purpose=purpose,
            candidate_commit=candidate_commit,
            delta_review_of=None,
            model=model,
            effort=effort,
            propose=True,
            transition_digest=None,
            approved_by=None,
            approved_at=None,
            no_memory=True,
        )
    )
    created = dispatch_workflow.create_dispatch(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            batch=batch_id,
            role=role,
            runtime=runtime,
            purpose=purpose,
            candidate_commit=candidate_commit,
            delta_review_of=None,
            model=model,
            effort=effort,
            propose=False,
            transition_digest=proposal["transition_digest"],
            approved_by="human-reviewer",
            approved_at=now_iso(),
            no_memory=True,
        )
    )
    return ledger_ops._load_dispatch(env.root, str(created["dispatch_id"]))


def mark_working(env: ControlledEnv, batch_id: str, dispatch_id: str) -> None:
    batch_now = ledger_ops._load_batch(env.root, batch_id)
    batch_now["state"] = "active"
    batch_now["dispatches"][-1]["state"] = "dispatched"
    ledger_ops._replace_record(LifecycleLedger(env.root), BatchRecord.from_dict(batch_now))
    status_path = ledger_ops._records_root(env.root) / "dispatch-status" / f"{dispatch_id}.json"
    status = json.loads(status_path.read_text(encoding="utf-8"))
    dispatch = ledger_ops._load_dispatch(env.root, dispatch_id)
    expected_model = dispatch["resolved_model"]
    status["state"] = "working"
    status["model_self_report"] = {
        "reported_model": expected_model,
        "expected_model": expected_model,
        "match": True,
        "recorded_at": now_iso(),
    }
    status["worktree_attestation"] = {
        "reported_worktree": str(env.worktree),
        "expected_worktree": str(env.worktree),
        "match": True,
        "recorded_at": now_iso(),
    }
    ledger_ops._replace_record(
        LifecycleLedger(env.root), DispatchStatusRecord.from_dict(status)
    )


def submit_report(
    env: ControlledEnv,
    batch_id: str,
    dispatch_id: str,
    payload: JsonObject,
    *,
    already_working: bool = False,
) -> JsonObject:
    if not already_working:
        mark_working(env, batch_id, dispatch_id)
    report_path = env.repo / ".harness/.sandboxes/scratch/inbox" / f"{dispatch_id}.json"
    write_json(report_path, payload)
    return reports.submit_report(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            file=str(report_path),
            compact=True,
        )
    )


def auto_decide(env: ControlledEnv, batch_id: str) -> JsonObject:
    return auto_policy.auto_decide(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            batch=batch_id,
            findings_file=None,
            commit_plan_file=None,
            bug_ticket=None,
            block_bypass=False,
            note=None,
            ticket_rca_file=None,
        )
    )


def has_pending_report(env: ControlledEnv, batch_id: str) -> bool:
    batch = ledger_ops._load_batch(env.root, batch_id)
    return any(
        item.get("state") == "reported" and "decision" not in item
        for item in cast(list[dict[str, object]], batch.get("dispatches") or [])
        if isinstance(item, dict)
    )


def settle_pending_auto(env: ControlledEnv, batch_id: str) -> JsonObject | None:
    if has_pending_report(env, batch_id):
        return auto_decide(env, batch_id)
    return None


def decide_human_gate(
    env: ControlledEnv,
    batch_id: str,
    *,
    outcome: str = "approved",
    candidate_commit: str | None = None,
    approved_by: str = "human-reviewer",
    note: str = "confirmed after inspection",
) -> JsonObject:
    return flow_execution.decide_flow_gate(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            batch=batch_id,
            outcome=outcome,
            candidate_commit=candidate_commit,
            approved_by=approved_by,
            approved_at=now_iso(),
            note=note,
        )
    )


def run_pr_handoff(
    env: ControlledEnv,
    batch_id: str,
    *,
    candidate_commit: str | None = None,
    stage_body_file: bool = False,
) -> JsonObject:
    return pr_preparation.pr_handoff(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            batch=batch_id,
            candidate_commit=candidate_commit,
            stage_body_file=stage_body_file,
        )
    )


def commit_ui_change(env: ControlledEnv, content: str, message: str) -> str:
    target = env.worktree / "src/Button.tsx"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git_cmd(env.worktree, "add", "src/Button.tsx")
    git_cmd(env.worktree, "commit", "-m", message)
    return git_cmd(env.worktree, "rev-parse", "HEAD")


def write_screenshot(env: ControlledEnv, rel_path: str, payload: bytes) -> str:
    full = env.worktree / rel_path
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(payload)
    # Keep worktree clean by ignoring screenshot artifacts only in local git info/exclude.
    exclude = Path(git_cmd(env.worktree, "rev-parse", "--git-path", "info/exclude"))
    if not exclude.is_absolute():
        exclude = (env.worktree / exclude).resolve()
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if rel_path not in existing:
        exclude.write_text(existing + f"{rel_path}\n", encoding="utf-8")
    return hashlib.sha256(payload).hexdigest()


def make_screenshot_evidence(
    env: ControlledEnv,
    revision: str,
    rel_path: str = ".playwright/button-desktop.png",
    payload: bytes = b"\x89PNG\r\n\x1a\ncontrolled-screenshot",
) -> JsonObject:
    digest = write_screenshot(env, rel_path, payload)
    return {
        "source": "screenshot-artifact",
        "inspected_screens": ["desktop /button 1440x900"],
        "revision": revision,
        "artifact_path": rel_path,
        "artifact_sha256": digest,
    }


def base_report(
    brief: JsonObject,
    *,
    commit_sha: str,
    outcome: str = "completed",
    changed_files: list[str] | None = None,
    blockers: JsonObject | None = None,
    output: str = "Отчёт о выполнении этапа.",
    checks_run: list[JsonObject] | None = None,
) -> JsonObject:
    if checks_run is None:
        raw_cmds = brief.get("verification_commands")
        cmds = list(raw_cmds) if isinstance(raw_cmds, list) else []
        checks = [
            {
                "command": str(cmd),
                "result": "not_run" if outcome == "blocked" else "pass",
                "evidence": "controlled fixture check",
            }
            for cmd in cmds
        ]
    else:
        checks = checks_run
    return {
        "dispatch_id": brief["dispatch_id"],
        "ticket": brief["ticket"],
        "role": brief["role"],
        "outcome": outcome,
        "output": output,
        "commit_sha": commit_sha,
        "changed_files": changed_files if changed_files is not None else [],
        "checks_run": checks,
        "risks": dict(NONE_EVIDENCE),
        "blockers": blockers if blockers is not None else dict(NONE_EVIDENCE),
        "next_coordinator_action": "Продолжить выполнение flow.",
        "report_language": "ru",
    }


def record_qa_report(
    env: ControlledEnv, batch_id: str, brief: JsonObject, *, outcome: str = "completed"
) -> None:
    """Persist a QA report the way the clean-room runner does; `submit_report` refuses the role."""
    dispatch_id = str(brief["dispatch_id"])
    mark_working(env, batch_id, dispatch_id)
    report = base_report(
        brief, commit_sha="not applicable — read-only role", outcome=outcome
    )
    if outcome == "failed":
        for check in cast(list[JsonObject], report["checks_run"]):
            check["result"] = "fail"
    reports._persist_report(
        LifecycleLedger(env.root),
        env.root,
        ledger_ops._load_batch(env.root, batch_id),
        ledger_ops._load_dispatch(env.root, dispatch_id),
        report,
        auto_accept_policy=None,
        report_relay=None,
    )


def make_axis_report(
    brief: JsonObject,
    *,
    axis: str,
    candidate_commit: str,
    severity: str = "clean",
    findings: list[JsonObject] | None = None,
    criteria: list[JsonObject] | None = None,
    applicability: JsonObject | None = None,
    visual_evidence: list[JsonObject] | None = None,
    recommendation: str | None = None,
    outcome: str = "completed",
    blockers: JsonObject | None = None,
) -> JsonObject:
    scope = list(cast(list[object], brief.get("review_scope") or []))
    review_axis: JsonObject = {
        "axis": axis,
        "candidate_commit": candidate_commit,
        "scope": scope,
        "severity": severity,
        "findings": list(findings) if findings is not None else [],
        "risks": dict(NONE_EVIDENCE),
        "blockers": blockers if blockers is not None else dict(NONE_EVIDENCE),
    }
    if recommendation is not None:
        review_axis["recommendation"] = recommendation
    if axis == "spec":
        dod = list(cast(list[str], brief.get("definition_of_done") or []))
        review_axis["criteria"] = (
            criteria
            if criteria is not None
            else [
                {"criterion": item, "status": "met", "evidence": f"verified at {candidate_commit}"}
                for item in dod
            ]
        )
    elif axis == "unslop":
        review_axis["applicability"] = applicability or {
            "suggested": True,
            "confirmed": True,
            "skip_justification": None,
        }
        review_axis["visual_evidence"] = (
            list(visual_evidence) if visual_evidence is not None else []
        )
    report = base_report(
        brief,
        commit_sha="not applicable — read-only role",
        outcome=outcome,
        changed_files=[],
        blockers=blockers,
        output=f"Проверка оси {axis} для {candidate_commit}.",
    )
    report["review_axis"] = review_axis
    return report


def make_pr_report(
    brief: JsonObject,
    *,
    candidate_commit: str,
    target_branch: str,
    description: str,
    title: str = "feat: update primary action button",
    extra_payload: dict[str, object] | None = None,
) -> JsonObject:
    payload: JsonObject = {
        "title": title,
        "description": description,
        "branch": brief["branch"],
        "target_branch": target_branch,
        "candidate_commit": candidate_commit,
        "ticket": brief["ticket"],
    }
    if extra_payload:
        payload.update(extra_payload)
    report = base_report(
        brief,
        commit_sha="not applicable — read-only role",
        changed_files=[],
        checks_run=[],
        output="Подготовлены метаданные PR для ручного подтверждения.",
    )
    report["pr_preparation"] = payload
    return report
