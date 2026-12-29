"""Контракт `.harness/flows.json`: валидатор, выбор flow и зеркало JSON Schema (`harness/flows.py`)."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import cast

import pytest

from harness import flows, skill_profiles
from harness.json_types import JsonObject

_REPO_ROOT = Path(__file__).resolve().parents[2]
ROLES = frozenset({"architect", "developer", "code-review"})


def _stage(role: str, purpose: str | None = None, **on: str) -> JsonObject:
    stage: JsonObject = {"kind": "role", "role": role, "on": on}
    return stage if purpose is None else {**stage, "purpose": purpose}


_GUARDED_FLOW: JsonObject = {
    "dev": _stage("developer", completed="mutate"),
    "mutate": _stage("mutation-qa", completed="ship", changes_requested="dev"),
    "ship": _stage("developer", "publish", completed="end"),
}


@pytest.mark.parametrize(
    ("start", "changes", "unguarded"),
    [
        pytest.param("dev", {}, [], id="guarded"),
        pytest.param("ship", {}, ["ship"], id="starts-with-publish"),
        pytest.param(
            "dev",
            {"dev": _stage("developer", completed="mutate", blocked="ship")},
            ["ship"],
            id="blocked-edge",
        ),
        pytest.param(
            "dev",
            {"dev": _stage("developer", completed="mutate", failed="ship")},
            ["ship"],
            id="failed-edge",
        ),
        pytest.param(
            "dev",
            {
                "mutate": _stage("mutation-qa", completed="ship", failed="hotfix"),
                "hotfix": _stage("developer", completed="ship_fix"),
                "ship_fix": _stage("developer", "publish", completed="end"),
            },
            ["ship_fix"],
            id="only-the-unguarded-one-of-two",
        ),
        pytest.param(
            "dev",
            {
                "ship": _stage("developer", "publish", completed="end", failed="repair"),
                "repair": _stage("developer", completed="ship"),
            },
            ["ship"],
            id="fix-after-publish",
        ),
        pytest.param(
            "dev",
            {
                "mutate": _stage("mutation-qa", completed="note"),
                "note": _stage("code-review", completed="ship"),
            },
            [],
            id="read-only-stage-after-the-guard",
        ),
        pytest.param(
            "dev",
            {"mutate": _stage("mutation-qa", completed="ship", failed="ship")},
            ["ship"],
            id="failed-guard",
        ),
        pytest.param(
            "dev",
            {
                "mutate": _stage("mutation-qa", completed="ship", changes_requested="waive"),
                "waive": {
                    "kind": "gate",
                    "gate": "human-approval",
                    "on": {"approved": "ship", "rejected": "dev"},
                },
            },
            ["ship"],
            id="red-guard-waived-by-a-human",
        ),
    ],
)
def test_unguarded_publish_stages(start: str, changes: JsonObject, unguarded: list[str]) -> None:
    stages = cast(dict[str, JsonObject], {**_GUARDED_FLOW, **changes})

    assert flows.unguarded_publish_stages(start, stages, "mutation-qa", {"developer"}) == unguarded


@pytest.mark.parametrize(
    ("stage_id", "on_cycle"),
    [("plan", False), ("dev", True), ("mutate", True), ("ship", False)],
)
def test_is_on_cycle(stage_id: str, on_cycle: bool) -> None:
    stages = cast(
        dict[str, JsonObject], {"plan": _stage("architect", completed="dev"), **_GUARDED_FLOW}
    )

    assert flows.is_on_cycle(stage_id, stages) is on_cycle


def test_flows_rejects_unslop_profile_isolation_violations() -> None:
    roles = {"frontend-developer", "review-standards", "review-spec", "review-unslop"}

    def _base(
        *,
        dev_profile: str = "dev_prof",
        fix_profile: str = "dev_prof",
        fix_unslop_profile: str = "fix_unslop_prof",
        changes_requested_unslop: str | None = "fix_unslop",
    ) -> JsonObject:
        gate_on: dict[str, str] = {
            "approved": "end",
            "changes_requested": "fix",
            "blocked": "halt",
        }
        if changes_requested_unslop is not None:
            gate_on["changes_requested_unslop"] = changes_requested_unslop
        stages: JsonObject = {
            "dev": {"kind": "role", "role": "frontend-developer", "profile": dev_profile, "on": {"completed": "std"}, "max_visits": 3},
            "fix": {"kind": "role", "role": "frontend-developer", "profile": fix_profile, "on": {"completed": "std"}, "max_visits": 3},
            "std": {"kind": "role", "role": "review-standards", "on": {"completed": "spec"}, "max_visits": 3},
            "spec": {"kind": "role", "role": "review-spec", "on": {"completed": "unslop"}, "max_visits": 3},
            "unslop": {"kind": "role", "role": "review-unslop", "profile": "ui_prof", "on": {"completed": "gate"}, "max_visits": 3},
            "gate": {"kind": "gate", "gate": "review-gate", "on": gate_on, "max_visits": 3},
        }
        if changes_requested_unslop == "fix_unslop":
            stages["fix_unslop"] = {
                "kind": "role",
                "role": "frontend-developer",
                "profile": fix_unslop_profile,
                "on": {"completed": "std"},
                "max_visits": 3,
            }
        return {
            "version": 1,
            "default_flow": "ui",
            "resources": {
                "unslop": {"kind": "skill", "source": {"type": "installed", "name": "unslop"}},
                "mwg": {"kind": "skill", "source": {"type": "installed", "name": "modern-web-guidance"}},
            },
            "profiles": {
                "dev_prof": {"resources": ["mwg"]},
                "dev_with_unslop": {"resources": ["mwg", "unslop"]},
                "fix_unslop_prof": {"resources": ["mwg", "unslop"]},
                "ui_prof": {"resources": ["unslop"]},
            },
            "flows": {"ui": {"start": "dev", "stages": stages}},
        }

    assert flows.validate_config(_base(), roles) == []
    # (a) same stage
    assert any("separate" in p or "distinct" in p for p in flows.validate_config(_base(changes_requested_unslop="fix"), roles))
    # (b) same profile
    assert any("profile" in p for p in flows.validate_config(_base(fix_profile="fix_unslop_prof", fix_unslop_profile="fix_unslop_prof"), roles))
    # (c) missing skill:unslop in fix_unslop profile
    assert any("unslop" in p for p in flows.validate_config(_base(fix_unslop_profile="dev_prof"), roles))
    # (d) regular dev profile contains skill:unslop
    assert any("unslop" in p for p in flows.validate_config(_base(dev_profile="dev_with_unslop"), roles))
    # (e) missing changes_requested_unslop when review-unslop is present
    assert any("changes_requested_unslop" in p for p in flows.validate_config(_base(changes_requested_unslop=None), roles))

    # (f) fix loop skipping a required review axis must be rejected
    skip_cfg = _base()
    skip_cfg["flows"]["ui"]["stages"]["fix_unslop"]["on"]["completed"] = "unslop"
    skip_problems = flows.validate_config(skip_cfg, roles)
    assert any("review-standards" in p and "review-spec" in p for p in skip_problems)

    direct_gate_cfg = _base()
    direct_gate_cfg["flows"]["ui"]["stages"]["fix"]["on"]["completed"] = "gate"
    direct_problems = flows.validate_config(direct_gate_cfg, roles)
    assert any("skips required review axis" in p for p in direct_problems)


def test_flows_rejects_axis_skip_without_unslop_or_profile_maps() -> None:
    roles = {"frontend-developer", "review-standards", "review-spec", "review-unslop"}

    no_unslop_direct_cfg: JsonObject = {
        "version": 1,
        "default_flow": "ui",
        "flows": {
            "ui": {
                "start": "dev",
                "stages": {
                    "dev": {"kind": "role", "role": "frontend-developer", "on": {"completed": "std"}, "max_visits": 3},
                    "fix": {"kind": "role", "role": "frontend-developer", "on": {"completed": "gate"}, "max_visits": 3},
                    "std": {"kind": "role", "role": "review-standards", "on": {"completed": "spec"}, "max_visits": 3},
                    "spec": {"kind": "role", "role": "review-spec", "on": {"completed": "gate"}, "max_visits": 3},
                    "gate": {
                        "kind": "gate",
                        "gate": "review-gate",
                        "on": {"approved": "end", "changes_requested": "fix", "blocked": "halt"},
                        "max_visits": 3,
                    },
                },
            }
        },
    }
    no_unslop_problems = flows.validate_config(no_unslop_direct_cfg, roles)
    assert any(
        "skips required review axis" in p
        and "review-standards" in p
        and "review-spec" in p
        for p in no_unslop_problems
    )

    no_profiles_flow: JsonObject = {
        "start": "dev",
        "stages": {
            "dev": {"kind": "role", "role": "frontend-developer", "on": {"completed": "std"}, "max_visits": 3},
            "fix": {"kind": "role", "role": "frontend-developer", "on": {"completed": "gate"}, "max_visits": 3},
            "fix_unslop": {"kind": "role", "role": "frontend-developer", "on": {"completed": "unslop"}, "max_visits": 3},
            "std": {"kind": "role", "role": "review-standards", "on": {"completed": "spec"}, "max_visits": 3},
            "spec": {"kind": "role", "role": "review-spec", "on": {"completed": "unslop"}, "max_visits": 3},
            "unslop": {"kind": "role", "role": "review-unslop", "on": {"completed": "gate"}, "max_visits": 3},
            "gate": {
                "kind": "gate",
                "gate": "review-gate",
                "on": {
                    "approved": "end",
                    "changes_requested": "fix",
                    "changes_requested_unslop": "fix_unslop",
                    "blocked": "halt",
                },
                "max_visits": 3,
            },
        },
    }
    no_profiles_problems = flows._validate_flow(
        "ui",
        no_profiles_flow,
        roles,
        frozenset(),
        profile_resources=None,
        resource_kinds=None,
    )
    assert any(
        "changes_requested" in p
        and "skips required review axis" in p
        and "review-standards" in p
        and "review-spec" in p
        and "review-unslop" in p
        for p in no_profiles_problems
    )
    assert any(
        "changes_requested_unslop" in p
        and "skips required review axis" in p
        and "review-standards" in p
        and "review-spec" in p
        for p in no_profiles_problems
    )


def _valid() -> JsonObject:

    return {
        "$schema": "./flows.schema.json",
        "version": 1,
        "default_flow": "standard",
        "resources": {
            "tdd": {"kind": "skill", "source": {"type": "local", "path": ".harness/skills/tdd"}},
        },
        "profiles": {"backend": {"resources": ["tdd"]}},
        "flows": {
            "standard": {
                "start": "architect",
                "stages": {
                    "architect": {
                        "kind": "role",
                        "role": "architect",
                        "profile": "backend",
                        "max_visits": 3,
                        "on": {"completed": "approve"},
                    },
                    "approve": {
                        "kind": "gate",
                        "gate": "human-approval",
                        "max_visits": 3,
                        "on": {"approved": "developer", "rejected": "architect"},
                    },
                    "developer": {
                        "kind": "role",
                        "role": "developer",
                        "max_visits": 3,
                        "on": {"completed": "review"},
                    },
                    "review": {
                        "kind": "role",
                        "role": "code-review",
                        "max_visits": 3,
                        "on": {"completed": "end", "changes_requested": "developer"},
                    },
                },
            },
            "quick": {
                "start": "developer",
                "stages": {
                    "developer": {"kind": "role", "role": "developer", "on": {"completed": "halt"}},
                },
            },
        },
    }


def _stages(config: JsonObject) -> JsonObject:
    stages: JsonObject = config["flows"]["standard"]["stages"]
    return stages


def test_validate_config_accepts_the_reference_file() -> None:
    assert flows.validate_config(_valid(), ROLES) == []


def _mutated(change) -> dict[str, object]:  # type: ignore[no-untyped-def]
    config = copy.deepcopy(_valid())
    change(config)
    return config


def test_validate_config_accepts_an_explicitly_empty_profile() -> None:
    config = _mutated(lambda c: c["profiles"].update(bare={"resources": []}))
    assert flows.validate_config(config, ROLES) == []


@pytest.mark.parametrize(
    ("resources", "expected"),
    [
        pytest.param(["tdd", "tdd"], "profiles.backend.resources: duplicate 'tdd'", id="duplicate"),
        pytest.param("tdd", "profiles.backend.resources: must be an array of resource ids", id="string"),
    ],
)
def test_validate_config_still_rejects_a_malformed_resource_list(
    resources: object, expected: str
) -> None:
    config = _mutated(lambda c: c["profiles"]["backend"].update(resources=resources))
    assert expected in flows.validate_config(config, ROLES)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        pytest.param(
            lambda c: _stages(c)["developer"].update(role="tester"),
            "flows.standard.stages.developer.role: unknown role 'tester'",
            id="unknown-role",
        ),
        pytest.param(
            lambda c: _stages(c)["architect"].update(profile="frontend"),
            "flows.standard.stages.architect.profile: unknown profile 'frontend'",
            id="unknown-profile",
        ),
        pytest.param(
            lambda c: c["profiles"]["backend"].update(resources=["tdd", "lint"]),
            "profiles.backend.resources: unknown resource 'lint'",
            id="unknown-resource",
        ),
        pytest.param(
            lambda c: _stages(c)["review"]["on"].update(merged="end"),
            "flows.standard.stages.review.on: invalid transition 'merged' "
            "(allowed: blocked, changes_requested, completed, failed)",
            id="invalid-transition-outcome",
        ),
        pytest.param(
            lambda c: _stages(c)["review"]["on"].update(completed="deploy"),
            "flows.standard.stages.review.on.completed: invalid transition target 'deploy'",
            id="invalid-transition-target",
        ),
        pytest.param(
            lambda c: _stages(c)["developer"].update(on={"failed": "halt"}),
            "flows.standard.stages.developer.on: success outcome 'completed' requires a transition",
            id="missing-success-transition",
        ),
        pytest.param(
            lambda c: c["flows"]["standard"].update(start="planner"),
            "flows.standard.start: invalid start stage 'planner'",
            id="invalid-start",
        ),
        pytest.param(
            lambda c: _stages(c)["developer"].pop("max_visits"),
            "flows.standard.stages.developer: stage on a cycle requires max_visits",
            id="missing-loop-limit",
        ),
        pytest.param(
            lambda c: _stages(c)["developer"].update(max_visits=0),
            "flows.standard.stages.developer.max_visits: max_visits must be an integer 1..100",
            id="zero-loop-limit",
        ),
        pytest.param(
            lambda c: _stages(c)["developer"].update(max_visits=101),
            "flows.standard.stages.developer.max_visits: max_visits must be an integer 1..100",
            id="too-large-loop-limit",
        ),
        pytest.param(
            lambda c: _stages(c)["developer"].update(max_visits=True),
            "flows.standard.stages.developer.max_visits: max_visits must be an integer 1..100",
            id="bool-loop-limit",
        ),
        pytest.param(
            lambda c: _stages(c).update(
                orphan={"kind": "role", "role": "developer", "on": {"completed": "end"}}
            ),
            "flows.standard.stages.orphan: unreachable stage",
            id="unreachable-stage",
        ),
        pytest.param(
            lambda c: c.update(version=2),
            "version: unsupported version 2 (supported: 1)",
            id="unsupported-version",
        ),
        pytest.param(
            lambda c: c.update(version=True),
            "version: unsupported version true (supported: 1)",
            id="bool-version",
        ),
        pytest.param(
            lambda c: c.pop("version"),
            "version: missing (supported: 1)",
            id="missing-version",
        ),
        pytest.param(
            lambda c: c.pop("default_flow"),
            "default_flow: missing",
            id="missing-default",
        ),
        pytest.param(
            lambda c: c.update(default_flow="nightly"),
            "default_flow: unknown flow 'nightly'",
            id="unknown-default",
        ),
        pytest.param(
            lambda c: c.update(extra=1),
            "flows.json: unexpected key 'extra'",
            id="unexpected-top-level-key",
        ),
        pytest.param(
            lambda c: c["resources"]["tdd"].update(kind="hook"),
            "resources.tdd.kind: must be one of agent, rule, skill",
            id="unknown-resource-kind",
        ),
        pytest.param(
            lambda c: c["resources"]["tdd"]["source"].update(path="../outside"),
            "resources.tdd.source.path: must be a relative path inside the project",
            id="resource-path-escape",
        ),
        pytest.param(
            lambda c: c["resources"]["tdd"]["source"].update(path="/etc/skills"),
            "resources.tdd.source.path: must be a relative path inside the project",
            id="resource-path-absolute",
        ),
        pytest.param(
            lambda c: c["resources"]["tdd"]["source"].update(type="http"),
            "resources.tdd.source.type: must be one of git, installed, local",
            id="resource-source-unknown-type",
        ),
        pytest.param(
            lambda c: _stages(c)["approve"].update(gate="auto-approval"),
            "flows.standard.stages.approve.gate: unknown gate 'auto-approval' "
            "(allowed: human-approval, review-gate)",
            id="unknown-gate",
        ),
        pytest.param(
            lambda c: _stages(c)["approve"]["on"].update(completed="end"),
            "flows.standard.stages.approve.on: invalid transition 'completed' "
            "(allowed: approved, rejected)",
            id="role-outcome-on-gate",
        ),
        pytest.param(
            lambda c: _stages(c).update(end={"kind": "role", "role": "developer"}),
            "flows.standard.stages: reserved name 'end'",
            id="reserved-stage-name",
        ),
    ],
)
def test_validate_config_rejects_each_invalid_rule(change, expected: str) -> None:  # type: ignore[no-untyped-def]
    assert expected in flows.validate_config(_mutated(change), ROLES)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        pytest.param(
            lambda c: c.update(default_flow=["standard"]),
            'default_flow: unknown flow ["standard"]',
            id="default-flow",
        ),
        pytest.param(
            lambda c: c["flows"]["standard"].update(start=["architect"]),
            'flows.standard.start: invalid start stage ["architect"]',
            id="start",
        ),
        pytest.param(
            lambda c: _stages(c)["developer"].update(role=["developer"]),
            'flows.standard.stages.developer.role: unknown role ["developer"]',
            id="role",
        ),
        pytest.param(
            lambda c: _stages(c)["architect"].update(profile=["backend"]),
            'flows.standard.stages.architect.profile: unknown profile ["backend"]',
            id="profile",
        ),
        pytest.param(
            lambda c: _stages(c)["developer"]["on"].update(completed=["review"]),
            'flows.standard.stages.developer.on.completed: invalid transition target ["review"]',
            id="transition-target",
        ),
        pytest.param(
            lambda c: _stages(c)["developer"].update(kind=["role"]),
            "flows.standard.stages.developer.kind: must be one of gate, role",
            id="stage-kind",
        ),
        pytest.param(
            lambda c: _stages(c)["approve"].update(gate=["human-approval"]),
            'flows.standard.stages.approve.gate: unknown gate ["human-approval"] '
            "(allowed: human-approval, review-gate)",
            id="gate",
        ),
        pytest.param(
            lambda c: c["resources"]["tdd"].update(kind=["skill"]),
            "resources.tdd.kind: must be one of agent, rule, skill",
            id="resource-kind",
        ),
    ],
)
def test_validate_config_rejects_non_string_values(change, expected: str) -> None:  # type: ignore[no-untyped-def]
    assert expected in flows.validate_config(_mutated(change), ROLES)


_COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _with_source(source: JsonObject) -> dict[str, object]:
    return _mutated(lambda c: c["resources"]["tdd"].update(source=source))


def _git(**overrides: object) -> JsonObject:
    source: JsonObject = {
        "type": "git",
        "url": "https://example.com/team/skills.git",
        "commit": _COMMIT,
        "path": "skills/tdd",
    }
    source.update(overrides)
    return source


@pytest.mark.parametrize(
    "source",
    [
        pytest.param({"type": "installed", "name": "tdd"}, id="installed"),
        pytest.param(_git(), id="git-https"),
        pytest.param(_git(commit="ab" * 32), id="git-sha256"),
        pytest.param(_git(url="ssh://git@example.com/team/skills.git"), id="git-ssh"),
        pytest.param(_git(url="git@example.com:team/skills.git"), id="git-scp"),
        pytest.param(_git(url="file:///srv/git/skills.git"), id="git-file"),
    ],
)
def test_validate_config_accepts_installed_and_pinned_git_sources(source: JsonObject) -> None:
    assert flows.validate_config(_with_source(source), ROLES) == []


_URL_FIELD = "resources.tdd.source.url"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            _git(commit="0123abc"),
            "resources.tdd.source.commit: must be a full 40- or 64-character lowercase hex commit ID",
            id="short-commit",
        ),
        pytest.param(
            _git(commit=_COMMIT.upper()),
            "resources.tdd.source.commit: must be a full 40- or 64-character lowercase hex commit ID",
            id="uppercase-commit",
        ),
        pytest.param(
            _git(commit="main"),
            "resources.tdd.source.commit: must be a full 40- or 64-character lowercase hex commit ID",
            id="branch-commit",
        ),
        pytest.param(
            _git(path="../skills"),
            "resources.tdd.source.path: must be a relative path inside the repository",
            id="git-path-escape",
        ),
        pytest.param(
            _git(path="."),
            "resources.tdd.source.path: must be a relative path inside the repository",
            id="git-path-root",
        ),
        pytest.param(
            _git(path="/skills"),
            "resources.tdd.source.path: must be a relative path inside the repository",
            id="git-path-absolute",
        ),
        pytest.param(
            _git(url="ext::sh -c touch% /tmp/pwned"),
            f"{_URL_FIELD}: must use https://, ssh://, file:// or user@host:path",
            id="ext-transport",
        ),
        pytest.param(
            _git(url="-oProxyCommand=touch /tmp/pwned"),
            f"{_URL_FIELD}: must use https://, ssh://, file:// or user@host:path",
            id="option-url",
        ),
        pytest.param(
            _git(url="http://example.com/skills.git"),
            f"{_URL_FIELD}: must use https://, ssh://, file:// or user@host:path",
            id="plain-http",
        ),
        pytest.param(
            _git(url="https://ghp_secret@example.com/skills.git"),
            f"{_URL_FIELD}: credentials are not allowed in the URL",
            id="https-token",
        ),
        pytest.param(
            _git(url="https://user:pass@example.com/skills.git"),
            f"{_URL_FIELD}: credentials are not allowed in the URL",
            id="https-password",
        ),
        pytest.param(
            _git(url="ssh://git:pass@example.com/skills.git"),
            f"{_URL_FIELD}: credentials are not allowed in the URL",
            id="ssh-password",
        ),
        pytest.param(
            _git(url="https://example.com/skills.git?token=secret"),
            f"{_URL_FIELD}: query and fragment are not allowed in the URL",
            id="query",
        ),
        pytest.param(
            _git(url="https://example.com/skills.git#main"),
            f"{_URL_FIELD}: query and fragment are not allowed in the URL",
            id="fragment",
        ),
        pytest.param(
            {**_git(), "branch": "main"},
            "resources.tdd.source: unexpected key 'branch'",
            id="git-extra-key",
        ),
        pytest.param(
            {"type": "installed", "name": "Bad Name"},
            "resources.tdd.source.name: must match ^[a-z0-9][a-z0-9_-]*$",
            id="installed-bad-name",
        ),
        pytest.param(
            {"type": "installed", "name": "tdd", "path": "x"},
            "resources.tdd.source: unexpected key 'path'",
            id="installed-extra-key",
        ),
        pytest.param(
            {"type": "local", "path": "skills/tdd", "commit": _COMMIT},
            "resources.tdd.source: unexpected key 'commit'",
            id="local-extra-key",
        ),
    ],
)
def test_validate_config_rejects_an_unsafe_resource_source(source: JsonObject, expected: str) -> None:
    assert expected in flows.validate_config(_with_source(source), ROLES)


def test_validate_config_never_repeats_url_credentials() -> None:
    problems = flows.validate_config(
        _with_source(_git(url="https://ghp_secret@example.com/skills.git")), ROLES
    )
    assert problems and all("ghp_secret" not in problem for problem in problems)


def test_validate_config_collects_every_problem_at_once() -> None:
    config = _valid()
    config["version"] = 3
    _stages(config)["developer"]["role"] = "tester"
    config["flows"]["standard"]["start"] = "planner"
    problems = flows.validate_config(config, ROLES)
    assert "version: unsupported version 3 (supported: 1)" in problems
    assert "flows.standard.stages.developer.role: unknown role 'tester'" in problems
    assert "flows.standard.start: invalid start stage 'planner'" in problems


def test_validate_config_names_missing_role_manifests_once() -> None:
    problems = flows.validate_config(_valid(), frozenset())
    assert problems.count(flows.NO_ROLES_PROBLEM) == 1
    assert "flows.quick.stages.developer.role: unknown role 'developer'" in problems


def test_validate_config_rejects_a_non_object() -> None:
    assert flows.validate_config(["flows"], ROLES) == ["flows.json: must be a JSON object"]


def _write(repo: Path, config: object) -> None:
    (repo / ".harness").mkdir(parents=True, exist_ok=True)
    (repo / flows.CONFIG_REL).write_text(json.dumps(config), encoding="utf-8")


def _install_roles(repo: Path) -> None:
    roles = repo / ".harness/orchestration/roles"
    roles.mkdir(parents=True)
    for name in (*ROLES, "common"):
        (roles / f"{name}.md").write_text("# role\n", encoding="utf-8")


def test_select_flow_without_a_file_keeps_the_builtin_pipeline(tmp_path: Path) -> None:
    assert flows.select_flow(tmp_path, None) is None
    assert flows.check(tmp_path) is None


def test_select_flow_without_a_file_rejects_an_explicit_flow(tmp_path: Path) -> None:
    with pytest.raises(flows.FlowConfigError, match="quick"):
        flows.select_flow(tmp_path, "quick")


def test_select_flow_prefers_the_explicit_flow_over_the_default(tmp_path: Path) -> None:
    _install_roles(tmp_path)
    _write(tmp_path, _valid())
    default = flows.select_flow(tmp_path, None)
    explicit = flows.select_flow(tmp_path, "quick")
    assert default is not None and (default.name, default.selected_by) == ("standard", "default")
    assert explicit is not None and (explicit.name, explicit.selected_by) == ("quick", "explicit")
    assert explicit.flow["start"] == "developer"


def test_select_flow_validates_the_file_even_with_an_explicit_flow(tmp_path: Path) -> None:
    _install_roles(tmp_path)
    config = _valid()
    config["default_flow"] = "nightly"
    _write(tmp_path, config)
    with pytest.raises(flows.FlowConfigError, match="default_flow: unknown flow 'nightly'"):
        flows.select_flow(tmp_path, "quick")


def test_select_flow_rejects_an_unknown_explicit_flow(tmp_path: Path) -> None:
    _install_roles(tmp_path)
    _write(tmp_path, _valid())
    with pytest.raises(flows.FlowConfigError, match="unknown flow 'nightly'"):
        flows.select_flow(tmp_path, "nightly")


def test_check_reports_invalid_json(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    (tmp_path / flows.CONFIG_REL).write_text("{", encoding="utf-8")
    problems = flows.check(tmp_path)
    assert problems is not None and problems[0].startswith("flows.json: invalid JSON")


def test_hand_written_validator_mirrors_the_json_schema() -> None:
    schema = json.loads(
        (_REPO_ROOT / "harness/project/flows.schema.json").read_text(encoding="utf-8")
    )
    definitions = schema["definitions"]
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == flows.TOP_LEVEL_KEYS
    assert set(schema["required"]) == {"version", "default_flow", "flows"}
    assert schema["properties"]["version"]["const"] == flows.SUPPORTED_VERSION
    assert definitions["name"]["pattern"] == skill_profiles.NAME_PATTERN.pattern
    assert set(definitions["resource"]["properties"]["kind"]["enum"]) == flows.RESOURCE_KINDS
    variants = definitions["resource"]["properties"]["source"]["oneOf"]
    sources = {
        variant["properties"]["type"]["const"]: variant for variant in variants
    }
    assert set(sources) == set(flows.SOURCE_KEYS)
    for source_type, variant in sources.items():
        assert variant["additionalProperties"] is False
        assert set(variant["properties"]) == flows.SOURCE_KEYS[source_type]
        assert set(variant["required"]) == flows.SOURCE_KEYS[source_type]
    assert sources["git"]["properties"]["commit"]["pattern"] == flows.COMMIT_PATTERN.pattern
    assert sources["installed"]["properties"]["name"]["$ref"] == "#/definitions/name"
    assert "minItems" not in definitions["profile"]["properties"]["resources"]
    assert {definitions["gateStage"]["properties"]["gate"]["enum"][0], definitions["reviewGateStage"]["properties"]["gate"]["const"]} == flows.GATES
    assert set(definitions["roleStage"]["properties"]["on"]["propertyNames"]["enum"]) == set(
        flows.ROLE_OUTCOMES
    )
    assert set(definitions["gateStage"]["properties"]["on"]["propertyNames"]["enum"]) == set(
        flows.GATE_OUTCOMES
    )
    assert set(definitions["reviewGateStage"]["properties"]["on"]["propertyNames"]["enum"]) == set(
        flows.REVIEW_GATE_OUTCOMES
    )
    assert set(definitions["roleStage"]["properties"]) == flows.ROLE_STAGE_KEYS
    assert set(definitions["roleStage"]["properties"]["purpose"]["enum"]) == flows.STAGE_PURPOSES
    assert set(definitions["gateStage"]["properties"]) == flows.GATE_STAGE_KEYS
    assert set(definitions["flow"]["properties"]) == flows.FLOW_KEYS
    assert definitions["flow"]["properties"]["stages"]["maxProperties"] == flows.MAX_STAGES
    visits = definitions["maxVisits"]
    assert (visits["minimum"], visits["maximum"]) == (1, flows.MAX_VISITS)
    assert set(definitions["target"]["anyOf"][1]["enum"]) == flows.TERMINALS
    reserved_flow_names = set(schema["properties"]["flows"]["propertyNames"]["allOf"][1]["not"]["enum"])
    assert reserved_flow_names == flows.RESERVED_FLOW_NAMES
    assert "blocked" in definitions["roleStage"]["properties"]["on"]["description"]
    assert "resolution" in definitions["roleStage"]["properties"]["on"]["description"]
    assert ".harness/roles/" in definitions["roleStage"]["properties"]["role"]["description"]


def test_validate_config_accepts_stage_purpose_and_rejects_invalid_values() -> None:
    for purpose in ("work", "publish"):
        config = _mutated(lambda c, p=purpose: _stages(c)["developer"].update(purpose=p))
        assert flows.validate_config(config, ROLES) == []

    bad_purpose = _mutated(lambda c: _stages(c)["developer"].update(purpose="deploy"))
    assert (
        "flows.standard.stages.developer.purpose: must be one of publish, work"
        in flows.validate_config(bad_purpose, ROLES)
    )

    gate_purpose = _mutated(lambda c: _stages(c)["approve"].update(purpose="publish"))
    assert (
        "flows.standard.stages.approve: unexpected key 'purpose'"
        in flows.validate_config(gate_purpose, ROLES)
    )


def test_validate_config_rejects_reserved_builtin_flow_name() -> None:
    config = _mutated(
        lambda c: (
            c["flows"].update(
                {
                    "builtin-backend": {
                        "start": "developer",
                        "stages": {
                            "developer": {
                                "kind": "role",
                                "role": "developer",
                                "on": {"completed": "end"},
                            }
                        },
                    }
                }
            ),
            c.update(default_flow="builtin-backend"),
        )
    )
    problems = flows.validate_config(config, ROLES)
    assert "flows: reserved built-in flow name 'builtin-backend'" in problems


def _install_backend_roles(repo: Path) -> None:
    _install_roles(repo)
    (repo / ".harness/orchestration/roles/qa.md").write_text("# role\n", encoding="utf-8")


def test_select_flow_builtin_backend_without_file(tmp_path: Path) -> None:
    assert flows.select_flow(tmp_path, None) is None

    with pytest.raises(flows.FlowConfigError) as exc_info:
        flows.select_flow(tmp_path, "builtin-backend")
    assert flows.NO_ROLES_PROBLEM in exc_info.value.message

    _install_backend_roles(tmp_path)
    selected = flows.select_flow(tmp_path, "builtin-backend")
    assert selected is not None
    assert (selected.name, selected.selected_by, selected.source) == (
        "builtin-backend",
        "explicit",
        "builtin",
    )
    assert selected.flow["start"] == "architect"
    stages = selected.flow["stages"]
    assert list(stages) == ["architect", "developer", "code-review", "qa", "publish"]
    assert stages["publish"]["purpose"] == "publish"
    assert stages["publish"]["on"] == {"completed": "end"}
    assert stages["developer"]["max_visits"] == 4
    assert stages["code-review"]["on"] == {"completed": "qa", "changes_requested": "developer"}
    assert stages["qa"]["on"] == {"completed": "publish", "changes_requested": "developer"}


def test_select_flow_builtin_backend_with_project_flows_file(tmp_path: Path) -> None:
    _install_backend_roles(tmp_path)
    _write(tmp_path, _valid())
    default = flows.select_flow(tmp_path, None)
    assert default is not None and (default.name, default.source) == ("standard", "file")

    selected = flows.select_flow(tmp_path, "builtin-backend")
    assert selected is not None
    assert (selected.name, selected.selected_by, selected.source) == (
        "builtin-backend",
        "explicit",
        "builtin",
    )
    assert selected.flow["start"] == "architect"


def _builtin_default() -> JsonObject:
    return {**_valid(), "default_flow": "builtin-backend"}


def test_validate_config_accepts_builtin_backend_as_the_default() -> None:
    assert flows.validate_config(_builtin_default(), ROLES) == []


def test_select_flow_uses_builtin_backend_as_the_default(tmp_path: Path) -> None:
    _install_backend_roles(tmp_path)
    _write(tmp_path, _builtin_default())

    default = flows.select_flow(tmp_path, None)
    explicit = flows.select_flow(tmp_path, "builtin-backend")
    assert default is not None and explicit is not None
    assert (default.name, default.selected_by, default.source) == (
        "builtin-backend",
        "default",
        "builtin",
    )
    assert explicit.selected_by == "explicit"
    assert default.flow == explicit.flow

    project = flows.select_flow(tmp_path, "standard")
    assert project is not None
    assert (project.name, project.selected_by, project.source) == ("standard", "explicit", "file")


def test_builtin_default_does_not_bypass_the_file_validation(tmp_path: Path) -> None:
    _install_backend_roles(tmp_path)
    _write(tmp_path, {**_builtin_default(), "version": 2})
    with pytest.raises(flows.FlowConfigError, match="version: unsupported version 2"):
        flows.select_flow(tmp_path, None)


def test_check_reports_the_roles_the_builtin_default_misses(tmp_path: Path) -> None:
    _write(tmp_path, _builtin_default())
    problems = flows.check(tmp_path)
    assert problems is not None and problems.count(flows.NO_ROLES_PROBLEM) == 1

    _install_roles(tmp_path)
    problems = flows.check(tmp_path)
    assert problems == ["flows.builtin-backend.stages.qa.role: unknown role 'qa'"]

    (tmp_path / ".harness/orchestration/roles/qa.md").write_text("# role\n", encoding="utf-8")
    assert flows.check(tmp_path) == []


def _documented_frontend_config(page: str) -> JsonObject:
    text = (_REPO_ROOT / "site/docs/guides" / page).read_text(encoding="utf-8")
    block = text.split("{#frontend}", 1)[1].split("```json\n", 1)[1].split("```", 1)[0]
    config: JsonObject = json.loads(block)
    return config


def test_documented_frontend_flow_is_valid_and_publishes_a_verified_candidate(
    tmp_path: Path,
) -> None:
    """`integration prepare` needs an accepted publish and a green QA of the same candidate."""
    config = _documented_frontend_config("custom-flows.md")
    assert config == _documented_frontend_config("custom-flows.en.md")
    shutil.copytree(
        _REPO_ROOT / "harness/orchestration/roles", tmp_path / ".harness/orchestration/roles"
    )
    _write(tmp_path, config)
    assert flows.check(tmp_path) == []

    stages = config["flows"]["frontend"]["stages"]
    assert stages["review-gate"]["on"]["approved"] == "qa"
    assert stages["qa"]["role"] == "qa"
    assert stages["qa"]["on"] == {
        "completed": "pr-preparation",
        "changes_requested": "fix",
        "failed": "fix",
    }
    assert stages["pr-confirm"]["on"]["approved"] == "publish"
    assert stages["publish"]["purpose"] == "publish"
    assert stages["publish"]["role"] == stages["dev"]["role"]
    assert stages["publish"]["on"] == {"completed": "end"}


def test_documented_frontend_flow_takes_the_mutation_stage_the_guide_describes() -> None:
    flow = _documented_frontend_config("custom-flows.md")["flows"]["frontend"]
    stages = flow["stages"]

    def unguarded() -> list[str]:
        return flows.unguarded_publish_stages(
            flow["start"], stages, "mutation-qa", {"frontend-developer"}
        )

    assert unguarded() == ["publish"]
    stages["qa"]["on"]["completed"] = "mutation-qa"
    stages["mutation-qa"] = {
        **_stage("mutation-qa", completed="pr-preparation", changes_requested="fix"),
        "max_visits": 3,
    }
    assert unguarded() == []


def _write_role(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def test_project_role_validates_required_resources_and_kind(tmp_path: Path) -> None:
    _write_role(
        tmp_path / ".harness/orchestration/roles/developer.md",
        "---\nname: developer\nmode: write\nrequired_capabilities:\n  - backend-development\n---\n",
    )
    _write_role(
        tmp_path / ".harness/roles/auditor.md",
        "---\n"
        "name: auditor\n"
        "mode: read-only\n"
        "tools:\n"
        "  - Read\n"
        "  - Bash\n"
        "required_resources:\n"
        "  - skill:sec-scan\n"
        "  - my-rule\n"
        "---\n",
    )
    cfg = {
        "version": 1,
        "default_flow": "main",
        "resources": {
            "sec-scan": {"kind": "skill", "source": {"type": "installed", "name": "sec-scan"}},
            "my-rule": {"kind": "rule", "source": {"type": "installed", "name": "my-rule"}},
            "wrong-kind": {"kind": "rule", "source": {"type": "installed", "name": "sec-scan"}},
        },
        "profiles": {
            "full": {"resources": ["sec-scan", "my-rule"]},
            "partial": {"resources": ["my-rule"]},
            "mismatch": {"resources": ["my-rule"]},
        },
        "flows": {
            "main": {
                "start": "audit",
                "stages": {
                    "audit": {"kind": "role", "role": "auditor", "profile": "full", "on": {"completed": "end"}}
                },
            }
        },
    }
    (tmp_path / flows.CONFIG_REL).write_text(json.dumps(cfg), encoding="utf-8")
    assert flows.check(tmp_path) == []

    # Missing profile on stage with required_resources
    no_prof = json.loads(json.dumps(cfg))
    del no_prof["flows"]["main"]["stages"]["audit"]["profile"]
    (tmp_path / flows.CONFIG_REL).write_text(json.dumps(no_prof), encoding="utf-8")
    problems = flows.check(tmp_path)
    assert problems and any("requires a profile" in p for p in problems)

    # Missing required resource in profile
    partial = json.loads(json.dumps(cfg))
    partial["flows"]["main"]["stages"]["audit"]["profile"] = "partial"
    (tmp_path / flows.CONFIG_REL).write_text(json.dumps(partial), encoding="utf-8")
    problems = flows.check(tmp_path)
    assert problems and any("sec-scan" in p for p in problems)

    # Kind mismatch
    mismatch = json.loads(json.dumps(cfg))
    mismatch["resources"]["sec-scan"]["kind"] = "rule"
    (tmp_path / flows.CONFIG_REL).write_text(json.dumps(mismatch), encoding="utf-8")
    problems = flows.check(tmp_path)
    assert problems and any("kind" in p and "sec-scan" in p for p in problems)


def test_project_role_collision_and_symlink_escape_are_rejected(tmp_path: Path) -> None:
    _write_role(
        tmp_path / ".harness/orchestration/roles/developer.md",
        "---\nname: developer\nmode: write\nrequired_capabilities:\n  - backend-development\n---\n",
    )
    _write_role(
        tmp_path / ".harness/roles/developer.md",
        "---\nname: developer\nmode: read-only\ntools:\n  - Read\n---\n",
    )
    cfg = {
        "version": 1,
        "default_flow": "main",
        "flows": {
            "main": {
                "start": "dev",
                "stages": {"dev": {"kind": "role", "role": "developer", "on": {"completed": "end"}}},
            }
        },
    }
    (tmp_path / flows.CONFIG_REL).write_text(json.dumps(cfg), encoding="utf-8")
    problems = flows.check(tmp_path)
    assert problems and any("collides with built-in" in p for p in problems)

    # Replace colliding file with escaping symlink
    (tmp_path / ".harness/roles/developer.md").unlink()
    outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
    outside.write_text("---\nname: evil\nmode: read-only\ntools:\n  - Read\n---\n", encoding="utf-8")
    try:
        (tmp_path / ".harness/roles/evil.md").symlink_to(outside)
        problems = flows.check(tmp_path)
        assert problems and any("outside the project" in p for p in problems)
    finally:
        outside.unlink(missing_ok=True)


def test_legacy_role_without_required_resources_is_compatible(tmp_path: Path) -> None:
    _write_role(
        tmp_path / ".harness/orchestration/roles/developer.md",
        "---\nname: developer\nmode: write\nrequired_capabilities:\n  - backend-development\n---\n",
    )
    cfg = {
        "version": 1,
        "default_flow": "main",
        "flows": {
            "main": {
                "start": "dev",
                "stages": {"dev": {"kind": "role", "role": "developer", "on": {"completed": "end"}}},
            }
        },
    }
    (tmp_path / flows.CONFIG_REL).write_text(json.dumps(cfg), encoding="utf-8")
    assert flows.check(tmp_path) == []


def test_pr_preparation_topology_requires_human_approval_and_forbids_publish() -> None:
    roles = frozenset({"developer", "pr-preparation"})

    def _cfg(
        *,
        prep_purpose: str | None = None,
        prep_on: dict[str, str] | None = None,
        include_confirm: bool = True,
        extra_stages: dict[str, object] | None = None,
    ) -> JsonObject:
        prep_stage: dict[str, object] = {
            "kind": "role",
            "role": "pr-preparation",
            "on": prep_on or {"completed": "pr_confirm" if include_confirm else "end"},
        }
        if prep_purpose is not None:
            prep_stage["purpose"] = prep_purpose
        stages: JsonObject = {
            "dev": {"kind": "role", "role": "developer", "on": {"completed": "pr_prep"}},
            "pr_prep": prep_stage,
        }
        if include_confirm:
            stages["pr_confirm"] = {
                "kind": "gate",
                "gate": "human-approval",
                "on": {"approved": "end", "rejected": "halt"},
            }
        if extra_stages:
            stages.update(extra_stages)
        return {
            "version": 1,
            "default_flow": "delivery",
            "flows": {"delivery": {"start": "dev", "stages": stages}},
        }

    # Valid: dev -> pr_prep -> pr_confirm (human-approval) -> end
    assert flows.validate_config(_cfg(), roles) == []

    # Valid: halt without human-approval is permitted because it does not reach end
    assert flows.validate_config(_cfg(prep_on={"completed": "pr_confirm", "failed": "halt"}), roles) == []

    # Invalid: pr-preparation with purpose: publish
    publish_problems = flows.validate_config(_cfg(prep_purpose="publish"), roles)
    assert any("publish" in p and "pr-preparation" in p for p in publish_problems)

    # Invalid: direct transition pr_prep -> end bypassing human-approval
    direct_end_problems = flows.validate_config(_cfg(include_confirm=False), roles)
    assert any("human-approval" in p and "pr_prep" in p for p in direct_end_problems)

    # Invalid: indirect bypass pr_prep -> dev2 -> end bypassing human-approval
    indirect_problems = flows.validate_config(
        _cfg(
            prep_on={"completed": "after_prep"},
            include_confirm=False,
            extra_stages={
                "after_prep": {"kind": "role", "role": "developer", "on": {"completed": "end"}}
            },
        ),
        roles,
    )
    assert any("human-approval" in p and "pr_prep" in p for p in indirect_problems)

    # Regular flow without pr-preparation remains valid
    regular_cfg: JsonObject = {
        "version": 1,
        "default_flow": "main",
        "flows": {
            "main": {
                "start": "dev",
                "stages": {"dev": {"kind": "role", "role": "developer", "on": {"completed": "end"}}},
            }
        },
    }
    assert flows.validate_config(regular_cfg, roles) == []

