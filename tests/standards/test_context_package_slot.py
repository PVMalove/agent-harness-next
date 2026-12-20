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

import pytest

from harness.context_builder import context_builder as builder
from harness.memory.policy import parse_policy
from harness.orchestration.core.constants import (
    CONTEXT_PACKAGE_FIELDS,
    ContextPackageFreshness,
)
from harness.orchestration.core.utils import CoordinatorError, JsonObject, _canonical
from harness.orchestration.ledger.ledger_ops import _write_record
from harness.orchestration.ledger.lifecycle import (
    BatchRecord,
    DispatchRecord,
    PlanRecord,
)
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
) -> Path:
    root = repo / ".harness/standards"
    base = root / category / f"{key}.md"
    path = root / "local" / base.name if mode else base
    path.parent.mkdir(parents=True, exist_ok=True)
    extra = ""
    if mode:
        digest = hashlib.sha256(base.read_bytes()).hexdigest()
        extra = f"overrides: {{id: {key}, mode: {mode}, base_sha256: {digest}}}\n"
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
        ("P", "production", 350),
        ("Z", "core", 350),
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
        deleted_evidence
        and deleted_evidence["status"] == ContextPackageFreshness.STALE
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
