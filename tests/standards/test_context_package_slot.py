import argparse
import hashlib
import importlib
import json
import shutil
import socket
import subprocess
import urllib.request
import uuid
from pathlib import Path
from typing import cast

import pytest

from harness.context_builder import context_builder as builder
from harness.memory.policy import parse_policy
from harness.orchestration import coordinator
from harness.orchestration.core.constants import (
    CONTEXT_PACKAGE_FIELDS,
    ContextPackageFreshness,
)
from harness.orchestration.core.utils import CoordinatorError, JsonObject, _canonical
from harness.orchestration.ledger.ledger_ops import (
    _load_batch,
    _load_dispatch,
    _write_record,
)
from harness.orchestration.ledger.lifecycle import (
    BatchRecord,
    DispatchRecord,
    PlanRecord,
)
from harness.orchestration.workflow import history
from harness.orchestration.workflow.context_package import (
    _persist_context_package,
    show_context_package,
)
from harness.standards.model import LOCAL_PRIORITY_MARKER
from tests.orchestration.legacy_state import seed_file_ledger


def rule(
    repo: Path,
    key: str,
    role: str,
    tier: str = "core",
    mode: str = "",
    *,
    category: str = "common",
    languages: list[str] | None = None,
    technologies: list[str] | None = None,
    implements: list[str] | None = None,
    related: list[str] | None = None,
) -> Path:
    root = repo / ".harness/standards"
    base = root / category / f"{key}.md"
    path = root / "local" / base.name if mode else base
    path.parent.mkdir(parents=True, exist_ok=True)
    extra = ""
    if mode:
        digest = hashlib.sha256(base.read_bytes()).hexdigest()
        extra += f"overrides: {{id: {key}, mode: {mode}, base_sha256: {digest}}}\n"
    if implements is not None:
        extra += f"implements: [{', '.join(implements)}]\n"
    if related is not None:
        extra += f"related: [{', '.join(related)}]\n"
    langs = ", ".join(languages or ["any"])
    techs = ", ".join(technologies or [])
    path.write_text(f"""---
id: {key}
title: Validate input
audience: [{role}]
languages: [{langs}]
technologies: [{techs}]
tier: {tier}
maturity: theory-only
evidence: []
{extra}---
## Additional Rules
Validate {mode or "base"} input.
""")
    return path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "sample.py").write_text("value = 1")
    for args in (
        ["init", "-q"],
        ["add", "sample.py"],
        [
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "commit",
            "--allow-empty",
            "-qm",
            "init",
        ],
    ):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)
    rule(tmp_path, "A", "architect")
    rule(tmp_path, "A", "architect", mode="extend")
    rule(tmp_path, "D", "developer")
    rule(tmp_path, "D", "developer", mode="replace")
    rule(tmp_path, "R", "code-review")
    rule(tmp_path, "T", "test-author")
    (tmp_path / ".harness/project.json").write_text(
        json.dumps({"memory": {"enabled": False}})
    )
    (tmp_path / ".harness/standards.json").write_text(
        json.dumps({"languages": ["any"]})
    )
    return tmp_path


def build(repo: Path) -> builder.ContextPackage:
    return builder.build_context_package(repo, "HEAD", "HEAD", min_starting_files=1)


def test_offline(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("unexpected network or memory search")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(
        importlib.import_module("harness.memory.search"), "search_candidates", forbidden
    )
    rule(repo, "P1", "developer", tier="production")
    rule(repo, "CS", "developer", category="csharp", languages=["csharp"])
    rule(repo, "PG", "developer", technologies=["postgresql"])
    first = build(repo)
    second = build(repo)
    slot = first.standards
    assert slot == second.standards
    assert first.to_json() == second.to_json()
    assert set(slot["documents"]) == set("ADRT")
    assert builder.project_standards({}, "developer") == {}
    for role, key in zip(
        ("architect", "developer", "code-review", "test-author"), "ADRT", strict=True
    ):
        view = builder.project_standards(slot, role)
        assert list(view["documents"]) == [key]
        assert view["excluded_ids"] == []
        body = view["documents"][key]["effective_markdown"]
        if key == "A":
            assert (
                body.index("base input")
                < body.index(LOCAL_PRIORITY_MARKER)
                < body.index("extend input")
            )
        if key == "D":
            assert (
                LOCAL_PRIORITY_MARKER in body
                and "replace input" in body
                and "base input" not in body
            )

    policy = parse_policy(
        {
            "memory": {"enabled": False},
            "memory_policy": {
                "source_types": [
                    "adr",
                    "glossary",
                    "task_archive",
                    "qa_finding",
                    "ledger",
                    "completion_report",
                ],
                "allow_paths": ["docs/adr/*.md"],
                "redact_rules": [],
                "min_similarity": 0.0,
                "top_k": 5,
                "max_tokens": 1000,
            },
        }
    )
    assert not policy.active
    with pytest.raises(ValueError, match="unsupported source type"):
        parse_policy(
            {
                "memory": {"enabled": False},
                "memory_policy": {
                    "source_types": ["standards"],
                    "allow_paths": [".harness/standards/**/*.md"],
                    "redact_rules": [],
                    "min_similarity": 0.0,
                    "top_k": 5,
                    "max_tokens": 1000,
                },
            }
        )

    shutil.rmtree(repo / ".harness/standards")
    without_standards = build(repo)
    assert without_standards.standards == {}
    assert first.size_bytes > without_standards.size_bytes
    assert first.estimated_tokens > without_standards.estimated_tokens


def test_persist_and_show_context_package_projects_after_hash_check(
    repo: Path, tmp_path: Path
) -> None:
    snapshot = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True
    ).strip()
    root = tmp_path / "state"
    ledger = seed_file_ledger(root)
    batch_id = f"batch-{uuid.uuid4()}"
    batch: JsonObject = {
        "batch_id": batch_id,
        "state": "planned",
        "base_commit": snapshot,
        "goal": "standards slot",
        "definition_of_done": [],
        "context_packages": [],
    }
    package = _persist_context_package(
        repo,
        root,
        ledger,
        batch,
        role="shared",
        snapshot=snapshot,
        inclusion_reason="test",
    )
    assert set(package) == CONTEXT_PACKAGE_FIELDS | {"standards"}
    _write_record(ledger, PlanRecord.from_dict({"batch_id": batch_id}))
    _write_record(ledger, BatchRecord.from_dict(batch))
    package_sha = hashlib.sha256(_canonical(package).encode("utf-8")).hexdigest()
    for role, expected_id in (
        ("architect", "A"),
        ("developer", "D"),
        ("code-review", "R"),
    ):
        dispatch_id = f"dispatch-{uuid.uuid4()}"
        _write_record(
            ledger,
            DispatchRecord.from_dict(
                {
                    "dispatch_id": dispatch_id,
                    "batch_id": batch_id,
                    "state": "working",
                    "role": role,
                    "context_package_id": package["context_package_id"],
                    "context_package_sha256": package_sha,
                }
            ),
        )
        full = show_context_package(
            argparse.Namespace(
                repo=str(repo),
                state_dir=str(root),
                dispatch=dispatch_id,
                section=None,
            )
        )
        section = show_context_package(
            argparse.Namespace(
                repo=str(repo),
                state_dir=str(root),
                dispatch=dispatch_id,
                section="standards",
            )
        )
        assert list(full["standards"]["documents"]) == [expected_id]
        assert section["standards"] == full["standards"]
    bad_dispatch_id = f"dispatch-{uuid.uuid4()}"
    _write_record(
        ledger,
        DispatchRecord.from_dict(
            {
                "dispatch_id": bad_dispatch_id,
                "batch_id": batch_id,
                "state": "working",
                "role": "developer",
                "context_package_id": package["context_package_id"],
                "context_package_sha256": "0" * 64,
            }
        ),
    )
    with pytest.raises(CoordinatorError, match="hash does not match"):
        show_context_package(
            argparse.Namespace(
                repo=str(repo),
                state_dir=str(root),
                dispatch=bad_dispatch_id,
                section="standards",
            )
        )

    shutil.rmtree(repo / ".harness/standards")
    root_empty = tmp_path / "state-empty"
    ledger_empty = seed_file_ledger(root_empty)
    empty_batch: JsonObject = {
        "batch_id": "batch-empty",
        "base_commit": snapshot,
        "goal": "no standards",
        "definition_of_done": [],
        "context_packages": [],
    }
    plain = _persist_context_package(
        repo,
        root_empty,
        ledger_empty,
        empty_batch,
        role="shared",
        snapshot=snapshot,
        inclusion_reason="test",
    )
    assert set(plain) == CONTEXT_PACKAGE_FIELDS


def test_budget(repo: Path) -> None:
    (repo / ".harness/standards.json").write_text('{"scale_profile":"highload"}')
    for key, tier, repeats in (
        ("H", "highload", 500),
        ("P", "production", 250),
        ("Z", "core", 250),
    ):
        path = rule(repo, key, "developer", tier)
        with path.open("a") as stream:
            stream.write("validate input " * repeats)
    partial = build(repo).standards
    assert partial["excluded_ids"] == ["H"]
    assert {"P", "Z"}.issubset(partial["documents"])
    dev_view = builder.project_standards(partial, "developer")
    assert dev_view["excluded_ids"] == ["H"]
    assert "H" not in dev_view["documents"]
    assert {"P", "Z"}.issubset(dev_view["documents"])

    for key, tier in zip("HPZ", ("highload", "production", "core"), strict=True):
        path = rule(repo, key, "developer", tier)
        with path.open("a") as stream:
            stream.write("validate input " * 3000)
    slot = build(repo).standards
    assert slot["excluded_ids"] == ["H", "P", "Z"]
    assert set(slot["documents"]) == set("ADRT")
    (repo / ".harness/standards.json").write_text(
        '{"context_package":{"max_tokens":1}}'
    )
    with pytest.raises(builder.ContextPackageError, match="local"):
        build(repo)


def test_freshness(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from harness.orchestration.workflow import history
    from harness.token_estimator import TOKEN_ESTIMATOR_VERSION

    def make_batch(pkg: JsonObject) -> JsonObject:
        raw = _canonical(pkg)
        return {
            "batch_id": "b",
            "base_commit": "HEAD",
            "context_packages": [
                {
                    "base_commit": "HEAD",
                    "candidate_commit": "HEAD",
                    "context_package_id": "p",
                    "record_sha256": hashlib.sha256(raw.encode()).hexdigest(),
                }
            ],
        }

    entry: JsonObject = {
        "base_commit": "HEAD",
        "candidate_commit": "HEAD",
        "context_package_id": "p",
    }
    package: JsonObject = dict.fromkeys(CONTEXT_PACKAGE_FIELDS, None) | {
        **entry,
        "batch_id": "b",
        "role": "shared",
        "memory": {},
        "standards": build(repo).standards,
        "token_estimator_version": TOKEN_ESTIMATOR_VERSION,
    }
    original = _canonical(package)
    batch = make_batch(package)
    monkeypatch.setattr(history, "_load_context_package", lambda *_: package)
    monkeypatch.setattr(history, "_current_developer_candidate", lambda *_: "HEAD")
    assert (
        history._reusable_context_package(repo, repo, batch, "HEAD", "HEAD") == package
    )
    with (repo / ".harness/standards/local/A.md").open("a") as stream:
        stream.write("Reject invalid values.\n")
    evidence = history._context_package_freshness(repo, repo, batch)
    assert evidence and evidence["status"] == ContextPackageFreshness.STALE
    assert evidence["standards_mismatch"] == {"id": "A", "reason": "effective_sha256"}
    assert history._reusable_context_package(repo, repo, batch, "HEAD", "HEAD") is None
    assert _canonical(package) == original

    # Re-freeze after body edit, then change only audience metadata in local extend.
    package["standards"] = build(repo).standards
    batch = make_batch(package)
    local_a = repo / ".harness/standards/local/A.md"
    local_a.write_text(
        local_a.read_text().replace(
            "audience: [architect]", "audience: [architect, developer]"
        )
    )
    audience_evidence = history._context_package_freshness(repo, repo, batch)
    assert (
        audience_evidence
        and audience_evidence["status"] == ContextPackageFreshness.STALE
    )
    assert audience_evidence["standards_mismatch"] == {
        "reason": "standards projection changed"
    }
    assert history._reusable_context_package(repo, repo, batch, "HEAD", "HEAD") is None

    # Re-freeze, then delete a selected source document.
    package["standards"] = build(repo).standards
    batch = make_batch(package)
    (repo / ".harness/standards/common/R.md").unlink()
    deleted_evidence = history._context_package_freshness(repo, repo, batch)
    assert (
        deleted_evidence and deleted_evidence["status"] == ContextPackageFreshness.STALE
    )
    assert deleted_evidence["standards_mismatch"] == {"id": "R", "reason": "selection"}
    assert history._reusable_context_package(repo, repo, batch, "HEAD", "HEAD") is None

    # Null standards slot is handled safely without crashing.
    null_package: JsonObject = {**package, "standards": None}
    null_batch = make_batch(null_package)
    monkeypatch.setattr(history, "_load_context_package", lambda *_: null_package)
    null_evidence = history._context_package_freshness(repo, repo, null_batch)
    assert null_evidence and null_evidence["status"] == ContextPackageFreshness.STALE
    assert null_evidence["standards_mismatch"] == {"id": "A", "reason": "selection"}

    # Legacy record without standards slot stays readable, stale when standards are enabled,
    # and fresh when standards are absent.
    legacy_package: JsonObject = {
        key: value for key, value in package.items() if key != "standards"
    }
    legacy_batch = make_batch(legacy_package)
    monkeypatch.setattr(history, "_load_context_package", lambda *_: legacy_package)
    history._validate_context_package(repo, legacy_batch, legacy_package)
    legacy_stale = history._context_package_freshness(repo, repo, legacy_batch)
    assert legacy_stale and legacy_stale["status"] == ContextPackageFreshness.STALE
    assert legacy_stale["standards_mismatch"] == {"id": "A", "reason": "selection"}
    assert (
        history._reusable_context_package(repo, repo, legacy_batch, "HEAD", "HEAD")
        is None
    )

    shutil.rmtree(repo / ".harness/standards")
    legacy_fresh = history._context_package_freshness(repo, repo, legacy_batch)
    assert legacy_fresh and legacy_fresh["status"] == ContextPackageFreshness.FRESH
    assert "standards_mismatch" not in legacy_fresh
    assert (
        history._reusable_context_package(repo, repo, legacy_batch, "HEAD", "HEAD")
        == legacy_package
    )


def test_build_standards_enforces_catalog_validation_rules(repo: Path) -> None:
    long_doc = rule(repo, "LONG", "developer")
    with long_doc.open("a", encoding="utf-8") as stream:
        stream.write("\n".join(f"- rule line {index}" for index in range(125)) + "\n")
    with pytest.raises(builder.ContextPackageError, match="exceeding maximum 120"):
        build(repo)
    long_doc.unlink()
    assert set(build(repo).standards["documents"]) == set("ADRT")

    broken_ref = rule(repo, "REF", "developer", implements=["UNKNOWN-STD"])
    with pytest.raises(
        builder.ContextPackageError, match="references unknown standard id"
    ):
        build(repo)

    rule(repo, "REF", "developer", related=["REF"])
    with pytest.raises(builder.ContextPackageError, match="must not self-reference"):
        build(repo)
    broken_ref.unlink()
    assert set(build(repo).standards["documents"]) == set("ADRT")


def test_create_dispatch_and_validate_dispatch_project_standards_by_role(
    tmp_path: Path,
) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    roles_src = repo_root / "harness" / "orchestration" / "roles"
    skill_src = (
        repo_root / "skills" / "first-party" / "engineering" / "developer" / "SKILL.md"
    )
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-q", str(origin)], check=True)
    work = tmp_path / "work"
    work.mkdir()
    for args in (
        ["init", "-q"],
        ["config", "user.name", "Test"],
        ["config", "user.email", "test@example.org"],
    ):
        subprocess.run(["git", *args], cwd=work, check=True)
    (work / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    (work / "README.md").write_text("# Readme\n", encoding="utf-8")
    (work / ".harness").mkdir()
    (work / ".harness" / "project.json").write_text(
        json.dumps({"memory": {"enabled": False}, "qa_gate_commands": ["true"]}),
        encoding="utf-8",
    )
    roles_dst = work / ".harness" / "orchestration" / "roles"
    roles_dst.mkdir(parents=True)
    for role_name in ("architect", "developer", "code-review", "qa"):
        shutil.copyfile(roles_src / f"{role_name}.md", roles_dst / f"{role_name}.md")
    skill_dst = work / ".harness" / "skills" / "developer" / "SKILL.md"
    skill_dst.parent.mkdir(parents=True)
    shutil.copyfile(skill_src, skill_dst)
    for args in (
        ["add", "-A"],
        ["commit", "-qm", "seed"],
        ["branch", "-M", "master"],
        ["remote", "add", "origin", str(origin)],
        ["push", "-q", "origin", "master"],
    ):
        subprocess.run(["git", *args], cwd=work, check=True)

    # Active offline standards catalog (untracked/local runtime config, memory disabled).
    (work / ".harness" / "standards.json").write_text(
        json.dumps({"languages": ["any"]}), encoding="utf-8"
    )
    rule(work, "A", "architect")
    rule(work, "A", "architect", mode="extend")
    rule(work, "D", "developer")
    rule(work, "D", "developer", mode="replace")
    rule(work, "R", "code-review")
    rule(work, "T", "test-author")

    state_dir = tmp_path / "state"
    seed_file_ledger(state_dir)
    worktree = tmp_path / "worktree"
    branch = "feature/issue-1466-slot-dispatch"
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", branch, str(worktree), "master"],
        cwd=work,
        check=True,
    )
    approval = {"approved_by": "Tester", "approved_at": "2026-12-20T00:00:00+00:00"}

    def ns(**values: object) -> argparse.Namespace:
        return argparse.Namespace(repo=str(work), state_dir=str(state_dir), **values)

    batch = coordinator.create_batch(
        ns(
            ticket="#1466",
            branch=branch,
            worktree=str(worktree),
            allowed_path=["**"],
            integration_ref="master",
            definition_of_done=["project standards into dispatch summaries"],
            prohibited_change=["secrets"],
            required_gate=None,
            dependency=None,
            expected_file=["services/x.py"],
            expected_service=["core"],
            expected_changed_lines=10,
            expected_context_tokens=None,
        )
    )
    batch_id = batch["batch_id"]
    coordinator.approve_batch(ns(batch=batch_id, **approval))

    def create_role_dispatch(role: str, *, candidate: str | None = None) -> JsonObject:
        fields: JsonObject = {
            "batch": batch_id,
            "role": role,
            "runtime": "claude",
            "purpose": "work",
            "candidate_commit": candidate,
            "delta_review_of": None,
            "model": "sonnet",
            "effort": "high",
        }
        proposal = coordinator.create_dispatch(ns(propose=True, **fields))
        created = coordinator.create_dispatch(
            ns(
                transition_digest=proposal["transition_digest"],
                **fields,
                **approval,
            )
        )
        return cast(JsonObject, created["brief"])

    def assert_valid_and_tamper_rejected(dispatch_id: str) -> None:
        loaded_batch = _load_batch(state_dir, batch_id)
        loaded_dispatch = _load_dispatch(state_dir, dispatch_id)
        config = coordinator._config(work)
        history._validate_dispatch(
            work, config, state_dir, loaded_batch, loaded_dispatch
        )

        for mutated_summary in (
            {
                key: value
                for key, value in loaded_dispatch["context_package_summary"].items()
                if key != "standards"
            },
            {
                **loaded_dispatch["context_package_summary"],
                "standards": {"documents": {}, "excluded_ids": ["forged"]},
            },
        ):
            forged_dispatch = {
                **loaded_dispatch,
                "context_package_summary": mutated_summary,
            }
            forged_batch = json.loads(json.dumps(loaded_batch))
            for entry in forged_batch["dispatches"]:
                if entry["dispatch_id"] == dispatch_id:
                    entry["brief_sha256"] = hashlib.sha256(
                        _canonical(forged_dispatch).encode("utf-8")
                    ).hexdigest()
            with pytest.raises(
                CoordinatorError, match="summary does not match its immutable package"
            ):
                history._validate_dispatch(
                    work, config, state_dir, forged_batch, forged_dispatch
                )

    def start_dispatch(brief: JsonObject) -> None:
        launched = coordinator.send_dispatch(
            ns(
                dispatch=brief["dispatch_id"],
                adapter=None,
                adapter_arg=None,
                checkout=None,
            )
        )
        coordinator.self_report_dispatch(
            ns(
                dispatch=brief["dispatch_id"],
                model="sonnet",
                worktree=launched["worker_worktree"],
            )
        )

    def submit_and_accept(brief: JsonObject, report: JsonObject) -> None:
        staging = Path(brief["report_staging_path"])
        staging.parent.mkdir(parents=True, exist_ok=True)
        staging.write_text(json.dumps(report), encoding="utf-8")
        coordinator.submit_report(ns(file=str(staging)))
        coordinator.decide_batch(
            ns(batch=batch_id, decision="accept", note=None, **approval)
        )

    architect_brief = create_role_dispatch("architect")
    architect_standards = architect_brief["context_package_summary"]["standards"]
    assert list(architect_standards["documents"]) == ["A"]
    assert architect_standards["excluded_ids"] == []
    architect_body = architect_standards["documents"]["A"]["effective_markdown"]
    assert (
        architect_body.index("base input")
        < architect_body.index(LOCAL_PRIORITY_MARKER)
        < architect_body.index("extend input")
    )
    assert_valid_and_tamper_rejected(architect_brief["dispatch_id"])

    start_dispatch(architect_brief)
    submit_and_accept(
        architect_brief,
        {
            "dispatch_id": architect_brief["dispatch_id"],
            "ticket": architect_brief["ticket"],
            "role": "architect",
            "outcome": "completed",
            "output": "plan ready",
            "commit_sha": "not applicable — read-only role",
            "changed_files": [],
            "checks_run": [
                {"command": command, "result": "pass", "evidence": "n/a"}
                for command in architect_brief["verification_commands"]
            ],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
            "next_coordinator_action": "accept",
            "report_language": "ru",
            "commit_plan": [
                {
                    "id": "impl",
                    "summary": "implement change",
                    "expected_paths": ["services/x.py"],
                    "covers": [1],
                }
            ],
        },
    )

    developer_brief = create_role_dispatch("developer")
    developer_standards = developer_brief["context_package_summary"]["standards"]
    assert list(developer_standards["documents"]) == ["D"]
    assert developer_standards["excluded_ids"] == []
    developer_body = developer_standards["documents"]["D"]["effective_markdown"]
    assert (
        LOCAL_PRIORITY_MARKER in developer_body
        and "replace input" in developer_body
        and "base input" not in developer_body
    )
    assert_valid_and_tamper_rejected(developer_brief["dispatch_id"])

    start_dispatch(developer_brief)
    service_file = worktree / "services" / "x.py"
    service_file.parent.mkdir(parents=True, exist_ok=True)
    service_file.write_text("value = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "services/x.py"], cwd=worktree, check=True)
    subprocess.run(
        ["git", "commit", "-qm", "feat: add service"], cwd=worktree, check=True
    )
    candidate = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=worktree, text=True
    ).strip()
    submit_and_accept(
        developer_brief,
        {
            "dispatch_id": developer_brief["dispatch_id"],
            "ticket": developer_brief["ticket"],
            "role": "developer",
            "outcome": "completed",
            "output": "implemented",
            "commit_sha": candidate,
            "changed_files": ["services/x.py"],
            "commit_map": [{"commit_sha": candidate, "plan_entry_id": "impl"}],
            "checks_run": [
                {"command": command, "result": "pass", "evidence": "n/a"}
                for command in developer_brief["verification_commands"]
            ],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
            "next_coordinator_action": "accept",
            "report_language": "ru",
        },
    )
    coordinator.assess_risk(
        ns(
            batch=batch_id,
            candidate_commit=candidate,
            base_commit=None,
            changed_file=["services/x.py"],
            developer_trigger=["transactions"],
        )
    )

    review_brief = create_role_dispatch("code-review", candidate=candidate)
    assert review_brief["context_package_summary"]["review_focus"] is True
    review_standards = review_brief["context_package_summary"]["standards"]
    assert list(review_standards["documents"]) == ["R"]
    assert review_standards["excluded_ids"] == []
    assert_valid_and_tamper_rejected(review_brief["dispatch_id"])
