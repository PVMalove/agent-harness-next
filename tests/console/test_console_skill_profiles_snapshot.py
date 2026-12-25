"""The `skill_profiles.snapshot` reply of «Настройка» (ADR 0044): the profile file, its lock sync
state, the installed skills with their resolver dependencies, the role assignments and the
start-context estimate of `harness context-budget --json`; paged, cached until forced, read only."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import cast

from harness import context_budget, skill_profiles
from harness.console.backend import composition
from harness.console.backend.api.protocol.screens import respond
from harness.console.backend.api.schemas import REPLIES, ScreenSnapshotReply
from harness.console.backend.application.screens import ScreenService
from harness.console.kernel.protocol import MESSAGE_LIMIT
from harness.console.kernel.skill_profiles_snapshot import collect_skill_profiles

CONFIG = {
    "profiles": {
        "core": {"skills": ["alpha", "beta"]},
        "review": {"skills": ["gamma"], "ignore_mentions": ["alpha"]},
    },
    "interactive": "core",
    "worker": {"default": "core", "roles": {"qa": "review"}},
    "budget": {"total_tokens": 5000, "profiles": {"review": 100}},
    "context_window_tokens": 200000,
}


def _skill(repo: Path, name: str, body: str) -> None:
    root = repo / ".harness/skills" / name
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: The {name} skill does one thing.\n---\n{body}\n",
        encoding="utf-8",
    )


def _project(tmp_path: Path, config: object | None = CONFIG) -> Path:
    repo = tmp_path / "project"
    (repo / ".harness/orchestration/roles").mkdir(parents=True)
    (repo / ".harness/harness.lock").write_text(
        json.dumps({"capabilities": ["engineering-suite", "backend-orchestration"]}),
        encoding="utf-8",
    )
    for role in ("common", "developer", "qa"):
        (repo / f".harness/orchestration/roles/{role}.md").write_text(f"# {role}\n")
    _skill(repo, "alpha", "Read ../beta/SKILL.md first, then run /gamma.")
    _skill(repo, "beta", "No links.")
    _skill(repo, "gamma", "Mentions /alpha only.")
    (repo / "CLAUDE.md").write_text("# Claude\n\nRules.\n", encoding="utf-8")
    (repo / "AGENTS.md").write_text("# Agents\n\nRules for agents.\n", encoding="utf-8")
    (repo / ".claude/rules").mkdir(parents=True)
    (repo / ".claude/rules/style.md").write_text(
        "Write short sentences.\n", encoding="utf-8"
    )
    if config is not None:
        (repo / ".harness/skill-profiles.json").write_text(
            json.dumps(config) if not isinstance(config, str) else config,
            encoding="utf-8",
        )
    return repo


def _whole(service: ScreenService) -> tuple[dict[str, object], dict[str, object]]:
    async def scenario() -> tuple[dict[str, object], dict[str, object]]:
        raw = await respond(
            json.dumps({"id": 1, "type": "skill_profiles.snapshot"}), service
        )
        assert len(raw.encode("utf-8")) < MESSAGE_LIMIT
        first = json.loads(raw)
        assert first["ok"] is True, first
        text, done, offset = first["text"], first["done"], first["next"]
        while not done:
            page = json.loads(
                await respond(
                    json.dumps(
                        {
                            "id": 2,
                            "type": "snapshot.page",
                            "snapshot_id": first["snapshot_id"],
                            "offset": offset,
                        }
                    ),
                    service,
                )
            )
            text += page["text"]
            done, offset = page["done"], page["next"]
        return first, json.loads(text)

    return asyncio.run(scenario())


def test_a_valid_profile_file_is_served_with_its_dependencies_and_estimate(
    tmp_path: Path,
) -> None:
    repo = _project(tmp_path)
    before = sorted(path.relative_to(repo) for path in repo.rglob("*"))
    service = composition.screen_service(repo, skill_profiles=collect_skill_profiles)

    first, payload = _whole(service)

    assert isinstance(REPLIES.validate_python(first), ScreenSnapshotReply)
    assert sorted(path.relative_to(repo) for path in repo.rglob("*")) == before
    config = cast(dict[str, object], payload["config"])
    assert config["path"] == ".harness/skill-profiles.json"
    assert config["exists"] is True and config["document"] == CONFIG
    assert config["problems"] == [] and len(cast(str, config["sha256"])) == 64
    assert payload["errors"] == []
    assert payload["warnings"] == [
        "profile 'core': skill 'alpha' mentions /gamma outside the profile; "
        "add 'gamma' or list it in ignore_mentions"
    ]
    lock = cast(dict[str, object], payload["lock"])
    assert lock["state"] == "stale" and lock["exists"] is False
    assert ".harness/skill-profiles.lock.json" in cast(list[str], lock["drift"])
    assert payload["orchestration_installed"] is True
    assert payload["roles"] == ["developer", "qa"]
    assert payload["assignments"] == [
        {"scope": "interactive", "role": None, "profile": "core", "effective": "core"},
        {
            "scope": "worker.default",
            "role": None,
            "profile": "core",
            "effective": "core",
        },
        {
            "scope": "worker.roles.developer",
            "role": "developer",
            "profile": None,
            "effective": "core",
        },
        {
            "scope": "worker.roles.qa",
            "role": "qa",
            "profile": "review",
            "effective": "review",
        },
    ]
    skills = {
        item["name"]: item for item in cast(list[dict[str, object]], payload["skills"])
    }
    assert list(skills) == ["alpha", "beta", "gamma"]
    assert (skills["alpha"]["hard"], skills["alpha"]["soft"]) == (["beta"], ["gamma"])
    assert (skills["gamma"]["hard"], skills["gamma"]["soft"]) == ([], ["alpha"])
    measured = context_budget.to_json(
        context_budget.measure(repo, orchestration_enabled=True, home=None)
    )
    cells = cast(list[dict[str, object]], measured["cells"])
    context = cast(dict[str, object], payload["context"])
    served = cast(list[dict[str, object]], context["cells"])
    assert [
        (
            cell["runtime"],
            cell["scope"],
            cell["profile"],
            cell["total_tokens"],
            cell["budget_tokens"],
        )
        for cell in served
    ] == [
        (
            cell["runtime"],
            cell["scope"],
            cell["profile"],
            cell["total_tokens"],
            cell["budget_tokens"],
        )
        for cell in cells
    ]
    assert all("sources" not in cell for cell in served)
    full = next(
        cell
        for cell in served
        if cell["runtime"] == "claude" and cell["scope"] == "full"
    )
    by_kind = cast(dict[str, int], full["by_kind"])
    assert sum(by_kind.values()) == full["total_tokens"] and by_kind["skill"] > 0
    base = cast(dict[str, dict[str, int]], context["base"])["claude"]
    tokens = {
        name: cast(dict[str, int], item["tokens"])["claude"]
        for name, item in skills.items()
    }
    assert sum(base.values()) + sum(tokens.values()) == full["total_tokens"]
    assert context["context_window_tokens"] == 200000


def test_the_lock_state_follows_the_built_profiles(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    skill_profiles.build(repo, orchestration_enabled=True)

    payload = collect_skill_profiles(repo)

    assert cast(dict[str, object], payload["lock"])["state"] == "synced"
    assert cast(dict[str, object], payload["lock"])["exists"] is True
    (repo / ".harness/skill-profiles.json").unlink()
    leftover = cast(dict[str, object], collect_skill_profiles(repo)["lock"])
    assert leftover["state"] == "leftover"


def test_a_missing_hard_dependency_is_a_resolver_error(tmp_path: Path) -> None:
    config = {
        **CONFIG,
        "profiles": {"core": {"skills": ["alpha"]}, "review": {"skills": ["gamma"]}},
    }
    repo = _project(tmp_path, config)

    payload = collect_skill_profiles(repo)

    assert payload["errors"] == [
        "profile 'core': skill 'alpha' references ../beta/ but 'beta' is not in the profile"
    ]
    assert cast(dict[str, object], payload["lock"])["state"] == "unchecked"
    cells = cast(
        list[dict[str, object]], cast(dict[str, object], payload["context"])["cells"]
    )
    assert {cell["scope"] for cell in cells} == {"full"}


def test_without_a_profile_file_the_full_set_is_measured(tmp_path: Path) -> None:
    repo = _project(tmp_path, None)

    payload = collect_skill_profiles(repo)

    assert cast(dict[str, object], payload["config"])["exists"] is False
    assert cast(dict[str, object], payload["config"])["document"] is None
    assert cast(dict[str, object], payload["lock"])["state"] == "absent"
    assert payload["assignments"] == [
        {"scope": "interactive", "role": None, "profile": None, "effective": None},
        {"scope": "worker.default", "role": None, "profile": None, "effective": None},
        {
            "scope": "worker.roles.developer",
            "role": "developer",
            "profile": None,
            "effective": None,
        },
        {"scope": "worker.roles.qa", "role": "qa", "profile": None, "effective": None},
    ]
    assert len(cast(list[object], payload["skills"])) == 3


def test_an_unparsable_profile_file_reports_its_problem(tmp_path: Path) -> None:
    repo = _project(tmp_path, "{broken")

    payload = collect_skill_profiles(repo)

    config = cast(dict[str, object], payload["config"])
    assert config["exists"] is True and config["document"] is None
    assert len(cast(list[str], config["problems"])) == 1
    assert payload["errors"] == config["problems"]
    assert cast(dict[str, object], payload["lock"])["state"] == "unchecked"


def test_the_reply_is_cached_until_forced(tmp_path: Path) -> None:
    calls: list[Path] = []

    def collect(repo: Path) -> dict[str, object]:
        calls.append(repo)
        return {}

    service = composition.screen_service(tmp_path, skill_profiles=collect)

    async def scenario() -> list[dict[str, object]]:
        replies = []
        for request in (
            {"type": "skill_profiles.snapshot"},
            {"type": "skill_profiles.snapshot"},
            {"type": "skill_profiles.snapshot", "force": True},
            {"type": "skill_profiles.snapshot", "online": True},
        ):
            replies.append(
                json.loads(await respond(json.dumps({"id": 1, **request}), service))
            )
        return replies

    first, second, forced, unknown = asyncio.run(scenario())

    assert (first["cached"], second["cached"], forced["cached"]) == (False, True, False)
    assert len(calls) == 2
    assert cast(dict[str, object], unknown["error"])["code"] == "bad_request"
