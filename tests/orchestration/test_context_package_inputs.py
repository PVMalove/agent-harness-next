"""Explicit read inputs for an architect whose implementation files do not exist yet."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections.abc import Iterator

import pytest

from harness.orchestration.core.utils import JsonObject
from tests.orchestration import test_recovery as recovery_support
from tests.orchestration.test_coordinator import ORCHESTRATION_ROOT, _git

Planning = tuple[recovery_support.RecoveryTests, JsonObject]


@pytest.fixture
def planning() -> Iterator[Planning]:
    fixture = recovery_support.RecoveryTests()
    fixture.setUp()
    try:
        document = fixture.repo / "docs/adr/0030-server.md"
        document.parent.mkdir(parents=True)
        document.write_text("# Server contract\nLoopback only.\n", newline="\n")
        _git(fixture.repo, "add", "docs/adr/0030-server.md")
        _git(fixture.repo, "commit", "-m", "docs: server contract")
        _git(fixture.repo, "push", "origin", "master")
        batch = fixture._create_batch()
        yield fixture, batch
    finally:
        fixture.tearDown()


def test_explicit_context_inputs_replace_an_incomplete_package_before_coding(
    planning: Planning,
) -> None:
    fixture, batch = planning
    original = fixture._propose(batch["batch_id"], "architect")
    snapshot = batch["base_commit"]
    command = [
        sys.executable,
        str(ORCHESTRATION_ROOT / "coordinator.py"),
        "--repo",
        str(fixture.repo),
        "context-package",
        "register",
        "--batch",
        batch["batch_id"],
        "--candidate-commit",
        snapshot,
        "--min-starting-files",
        "1",
        "--starting-file",
        "docs/adr/0030-server.md",
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    package = json.loads(result.stdout)
    paths = [entry["path"] for entry in package["starting_files"]]
    assert "docs/adr/0030-server.md" in paths
    expected = hashlib.sha256(
        (fixture.repo / "docs/adr/0030-server.md").read_bytes()
    ).hexdigest()
    assert package["file_hashes"]["docs/adr/0030-server.md"] == expected
    assert package["context_package_id"] != original["transition"]["context_package_id"]
    reused = fixture._propose(batch["batch_id"], "architect")
    assert reused["transition"]["context_package_id"] == package["context_package_id"]
    repeated = subprocess.run(command, capture_output=True, text=True, check=False)
    assert repeated.returncode == 0, repeated.stderr
    assert (
        json.loads(repeated.stdout)["context_package_id"]
        == package["context_package_id"]
    )


@pytest.mark.parametrize("path", ["../outside.md", "/outside.md", "docs/missing.md"])
def test_explicit_context_input_must_exist_in_the_pinned_snapshot(
    planning: Planning, path: str
) -> None:
    fixture, batch = planning
    result = subprocess.run(
        [
            sys.executable,
            str(ORCHESTRATION_ROOT / "coordinator.py"),
            "--repo",
            str(fixture.repo),
            "context-package",
            "register",
            "--batch",
            batch["batch_id"],
            "--candidate-commit",
            batch["base_commit"],
            "--min-starting-files",
            "1",
            "--starting-file",
            path,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "starting file" in result.stderr
    assert not fixture._batch_record(batch["batch_id"]).get("context_packages")


def _write_project_memory(
    fixture: recovery_support.RecoveryTests,
    *,
    enabled: bool,
    source_types: list[str],
    allow_paths: list[str],
) -> None:
    project_path = fixture.repo / ".harness/project.json"
    project = json.loads(project_path.read_text(encoding="utf-8"))
    project["memory"] = {"enabled": enabled}
    project["memory_policy"] = {
        "source_types": source_types,
        "allow_paths": allow_paths,
        "redact_rules": [],
        "min_similarity": 0,
        "top_k": 5,
        "max_tokens": 1000,
    }
    project_path.write_text(json.dumps(project, indent=2) + "\n", encoding="utf-8")


def _seed_adrs_and_source(fixture: recovery_support.RecoveryTests) -> JsonObject:
    src = fixture.repo / "pkg/server_router.py"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("VALUE = 1\n", encoding="utf-8", newline="\n")
    for idx in range(1, 7):
        adr = fixture.repo / f"docs/adr/000{idx}-server-rule-{idx}.md"
        adr.parent.mkdir(parents=True, exist_ok=True)
        adr.write_text(
            f"# Server rule {idx}\n\nServer router policy decision {idx}.\n",
            encoding="utf-8",
            newline="\n",
        )
    _git(fixture.repo, "add", "pkg/server_router.py", "docs/adr")
    _git(fixture.repo, "commit", "-m", "feat: add server router and adrs")
    _git(fixture.repo, "push", "origin", "master")
    return fixture._create_batch()


def test_adr_memory_contract_disables_heuristic_cards_strictly() -> None:
    from unittest.mock import patch

    from harness.orchestration.ledger.ledger_ops import _ledger_lock, _load_batch
    from harness.orchestration.ledger.lifecycle import LifecycleLedger
    from harness.orchestration.workflow.context_package import _persist_context_package

    fresh = recovery_support.RecoveryTests()
    fresh.setUp()
    try:
        batch = _seed_adrs_and_source(fresh)
        snapshot = batch["base_commit"]
        base_cmd = [
            sys.executable,
            str(ORCHESTRATION_ROOT / "coordinator.py"),
            "--repo",
            str(fresh.repo),
            "context-package",
            "register",
            "--batch",
            batch["batch_id"],
            "--candidate-commit",
            snapshot,
            "--min-starting-files",
            "1",
            "--starting-file",
            "pkg/server_router.py",
        ]

        # 1) Active memory covering "adr" with missing index -> still [] (no silent fallback)
        _write_project_memory(
            fresh, enabled=True, source_types=["adr"], allow_paths=["docs/adr/**"]
        )
        missing_res = subprocess.run(
            base_cmd, capture_output=True, text=True, check=False
        )
        assert missing_res.returncode == 0, missing_res.stderr
        missing_pkg = json.loads(missing_res.stdout)
        assert missing_pkg["memory"]["status"] == "index_missing"
        assert missing_pkg["precedent_cards"] == []

        # 2) Active memory covering "adr" with status="ok" -> []
        root = fresh.repo / ".harness/orchestration/state"
        ledger = LifecycleLedger(root)
        with _ledger_lock(ledger):
            loaded_batch = _load_batch(root, batch["batch_id"])
            loaded_batch["context_packages"] = []
            with patch(
                "harness.orchestration.workflow.context_package.search_candidates",
                return_value={"status": "ok", "diagnostic": "", "pointers": []},
            ):
                ok_pkg = _persist_context_package(
                    fresh.repo,
                    root,
                    ledger,
                    loaded_batch,
                    role="shared",
                    snapshot=snapshot,
                    inclusion_reason="test ok memory",
                    min_starting_files=1,
                    starting_files=["pkg/server_router.py"],
                )
        assert ok_pkg["memory"]["status"] == "ok"
        assert ok_pkg["precedent_cards"] == []

        # 3) --no-memory -> heuristic cards built within max_precedent_cards (default 5)
        bypass_res = subprocess.run(
            [*base_cmd, "--no-memory"], capture_output=True, text=True, check=False
        )
        assert bypass_res.returncode == 0, bypass_res.stderr
        bypass_pkg = json.loads(bypass_res.stdout)
        assert bypass_pkg["memory"]["status"] == "bypass"
        assert 1 <= len(bypass_pkg["precedent_cards"]) <= 5
    finally:
        fresh.tearDown()

    # 4) Active memory without "adr" (only "glossary") -> cards built within policy limits
    glossary_fixture = recovery_support.RecoveryTests()
    glossary_fixture.setUp()
    try:
        batch_glossary = _seed_adrs_and_source(glossary_fixture)
        _write_project_memory(
            glossary_fixture,
            enabled=True,
            source_types=["glossary"],
            allow_paths=["docs/**"],
        )
        orch_path = glossary_fixture.repo / ".harness/orchestration.json"
        orch: JsonObject = (
            json.loads(orch_path.read_text(encoding="utf-8"))
            if orch_path.exists()
            else {
                "provider_profiles": {},
                "assignment_plans": {},
                "concurrency_budget": 1,
                "verification_commands": ["true"],
            }
        )
        policy = orch.get("context_package_policy")
        policy_obj: JsonObject = dict(policy) if isinstance(policy, dict) else {}
        policy_obj["max_precedent_cards"] = 2
        orch["context_package_policy"] = policy_obj
        orch_path.write_text(json.dumps(orch, indent=2) + "\n", encoding="utf-8")
        glossary_res = subprocess.run(
            [
                sys.executable,
                str(ORCHESTRATION_ROOT / "coordinator.py"),
                "--repo",
                str(glossary_fixture.repo),
                "context-package",
                "register",
                "--batch",
                batch_glossary["batch_id"],
                "--candidate-commit",
                batch_glossary["base_commit"],
                "--min-starting-files",
                "1",
                "--starting-file",
                "pkg/server_router.py",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert glossary_res.returncode == 0, glossary_res.stderr
        glossary_pkg = json.loads(glossary_res.stdout)
        assert len(glossary_pkg["precedent_cards"]) == 2
    finally:
        glossary_fixture.tearDown()


def test_context_package_register_propagates_fmea_from_builder_error(
    planning: Planning,
) -> None:
    from harness.fmea.ids import FmeaId

    fixture, batch = planning
    result = subprocess.run(
        [
            sys.executable,
            str(ORCHESTRATION_ROOT / "coordinator.py"),
            "--repo",
            str(fixture.repo),
            "context-package",
            "register",
            "--batch",
            batch["batch_id"],
            "--candidate-commit",
            batch["base_commit"],
            "--min-starting-files",
            "1",
            "--max-package-tokens",
            "1",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert f"FMEA: {FmeaId.CONTEXT_PACKAGE_BUDGET_EXCEEDED}" in result.stderr
