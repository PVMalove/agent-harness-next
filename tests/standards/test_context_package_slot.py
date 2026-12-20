import importlib
import hashlib
import json
import socket
import subprocess
from pathlib import Path

import pytest

from harness.context_builder import context_builder as builder
from harness.standards.model import LOCAL_PRIORITY_MARKER


def rule(repo: Path, key: str, role: str, tier: str = "core", mode: str = "") -> Path:
    root = repo / ".harness/standards"
    base = root / "common" / f"{key}.md"
    path = root / "local" / base.name if mode else base
    path.parent.mkdir(parents=True, exist_ok=True)
    extra = ""
    if mode:
        digest = hashlib.sha256(base.read_bytes()).hexdigest()
        extra = f"overrides: {{id: {key}, mode: {mode}, base_sha256: {digest}}}\n"
    path.write_text(f"""---
id: {key}
title: Validate input
audience: [{role}]
languages: [any]
technologies: []
tier: {tier}
maturity: theory-only
evidence: []
{extra}---
## Additional Rules
Validate {mode or 'base'} input.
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
    monkeypatch.setattr(
        importlib.import_module("harness.memory.search"), "search_candidates", forbidden
    )
    slot = build(repo).standards
    assert slot == build(repo).standards
    for role, key in zip(
        ("architect", "developer", "code-review", "test-author"), "ADRT", strict=True
    ):
        view = builder.project_standards(slot, role)
        assert list(view["documents"]) == [key]
        body = view["documents"][key]["effective_markdown"]
        if key == "A":
            assert (
                body.index("base input")
                < body.index(LOCAL_PRIORITY_MARKER)
                < body.index("extend input")
            )
        if key == "D":
            assert "replace input" in body and "base input" not in body


def test_budget(repo: Path) -> None:
    (repo / ".harness/standards.json").write_text('{"scale_profile":"highload"}')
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
