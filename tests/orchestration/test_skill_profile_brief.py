"""Снимок профиля скиллов роли в brief и его digest (issue #1316)."""

from __future__ import annotations

import copy
import json
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import pytest

from harness import skill_profiles
from harness.orchestration import operational_guards
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow import recovery

_GOLDEN = (
    Path(__file__).resolve().parents[2]
    / "native/harness-runtime/crates/supervisor/tests/fixtures/skill_profile_golden.json"
)


def _skill(name: str, body: str = "") -> str:
    return f"---\nname: {name}\ndescription: The {name} skill.\n---\n\n# {name}\n{body}"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _profiles_repo(tmp_path: Path, worker: dict[str, object]) -> Path:
    for skill in ("alpha", "beta"):
        _write(tmp_path / ".harness/skills" / skill / "SKILL.md", _skill(skill))
    for role in ("architect", "developer"):
        _write(tmp_path / ".harness/orchestration/roles" / f"{role}.md", f"# {role}\n")
    _config(tmp_path, worker)
    return tmp_path


def _config(repo: Path, worker: dict[str, object]) -> None:
    _write(
        repo / skill_profiles.CONFIG_REL,
        json.dumps(
            {"profiles": {"lean": {"skills": ["beta", "alpha"]}}, "worker": worker}
        ),
    )


def _lock(repo: Path) -> dict[str, object]:
    data: dict[str, object] = json.loads(
        (repo / skill_profiles.LOCK_REL).read_text(encoding="utf-8")
    )
    return data


# --- brief_snapshot -------------------------------------------------------------------------


def test_a_role_with_a_profile_gets_the_snapshot_of_the_resolved_file(
    tmp_path: Path,
) -> None:
    repo = _profiles_repo(tmp_path, {"roles": {"architect": "lean"}})
    skill_profiles.build(repo, orchestration_enabled=True)
    profile = _lock(repo)["profiles"]["lean"]  # type: ignore[index]

    snapshot = skill_profiles.brief_snapshot(repo, "architect")

    assert snapshot == {
        "skill_profile": {
            "name": "lean",
            "skills": [
                {"name": entry["name"], "sha256": entry["sha256"]}
                for entry in profile["skills"]
            ],
        },
        "skill_profile_sha256": profile["skill_profile_sha256"],
    }
    assert [entry["name"] for entry in snapshot["skill_profile"]["skills"]] == [
        "alpha",
        "beta",
    ]


def test_a_role_without_a_profile_and_default_gets_no_snapshot(tmp_path: Path) -> None:
    repo = _profiles_repo(tmp_path, {"roles": {"architect": "lean"}})
    skill_profiles.build(repo, orchestration_enabled=True)

    assert skill_profiles.brief_snapshot(repo, "developer") is None


def test_the_worker_default_applies_to_a_role_without_its_own_profile(
    tmp_path: Path,
) -> None:
    repo = _profiles_repo(tmp_path, {"default": "lean"})
    skill_profiles.build(repo, orchestration_enabled=True)

    snapshot = skill_profiles.brief_snapshot(repo, "developer")

    assert snapshot is not None
    assert snapshot["skill_profile"]["name"] == "lean"


def test_without_a_configuration_a_leftover_lock_is_ignored(tmp_path: Path) -> None:
    repo = _profiles_repo(tmp_path, {"roles": {"architect": "lean"}})
    skill_profiles.build(repo, orchestration_enabled=True)
    (repo / skill_profiles.CONFIG_REL).unlink()

    assert skill_profiles.brief_snapshot(repo, "architect") is None


def test_a_configuration_changed_without_a_rebuild_is_refused(tmp_path: Path) -> None:
    repo = _profiles_repo(tmp_path, {"roles": {"architect": "lean"}})
    skill_profiles.build(repo, orchestration_enabled=True)
    _config(repo, {"roles": {"developer": "lean"}})

    with pytest.raises(skill_profiles.SkillProfileError) as error:
        skill_profiles.brief_snapshot(repo, "developer")
    assert error.value.remedy == skill_profiles.REBUILD_REMEDY


def test_a_missing_lock_is_refused(tmp_path: Path) -> None:
    repo = _profiles_repo(tmp_path, {"roles": {"architect": "lean"}})

    with pytest.raises(skill_profiles.SkillProfileError) as error:
        skill_profiles.brief_snapshot(repo, "architect")
    assert error.value.remedy == skill_profiles.REBUILD_REMEDY


def test_a_lock_built_without_orchestration_is_refused(tmp_path: Path) -> None:
    repo = _profiles_repo(tmp_path, {"roles": {"architect": "lean"}})
    skill_profiles.build(repo, orchestration_enabled=False)

    with pytest.raises(skill_profiles.SkillProfileError):
        skill_profiles.brief_snapshot(repo, "architect")


def test_a_lock_with_a_tampered_profile_digest_is_refused(tmp_path: Path) -> None:
    repo = _profiles_repo(tmp_path, {"roles": {"architect": "lean"}})
    skill_profiles.build(repo, orchestration_enabled=True)
    lock = _lock(repo)
    lock["profiles"]["lean"]["skill_profile_sha256"] = "0" * 64  # type: ignore[index]
    (repo / skill_profiles.LOCK_REL).write_text(json.dumps(lock), encoding="utf-8")

    with pytest.raises(skill_profiles.SkillProfileError):
        skill_profiles.brief_snapshot(repo, "architect")


def test_an_invalid_configuration_is_refused_with_the_schema_remedy(
    tmp_path: Path,
) -> None:
    _write(tmp_path / skill_profiles.CONFIG_REL, "{not json")

    with pytest.raises(skill_profiles.SkillProfileError) as error:
        skill_profiles.brief_snapshot(tmp_path, "architect")
    assert error.value.remedy == skill_profiles.SCHEMA_REMEDY


# --- snapshot_problems ----------------------------------------------------------------------


def _snapshot() -> tuple[dict[str, object], str]:
    skills = [
        {"name": "alpha", "sha256": "a" * 64},
        {"name": "beta", "sha256": "b" * 64},
    ]
    return {"name": "lean", "skills": skills}, skill_profiles.skill_profile_sha256(
        "lean", skills
    )


def test_a_consistent_snapshot_has_no_problems() -> None:
    snapshot, pinned = _snapshot()

    assert skill_profiles.snapshot_problems(snapshot, pinned) == []


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s["skills"][0].update(sha256="c" * 64),
        lambda s: s.update(name="other"),
        lambda s: s["skills"].pop(),
        lambda s: s["skills"][0].update(path=".harness/skills/alpha"),
        lambda s: s.update(skills=[]),
        lambda s: s["skills"].append(dict(s["skills"][0])),
        lambda s: s["skills"][0].update(sha256="A" * 64),
        lambda s: s.update(extra=True),
    ],
)
def test_a_changed_snapshot_has_problems(mutate: object) -> None:
    snapshot, pinned = _snapshot()
    changed = copy.deepcopy(snapshot)
    mutate(changed)  # type: ignore[operator]

    assert skill_profiles.snapshot_problems(changed, pinned)


@pytest.mark.parametrize("pinned", [None, "0" * 63, "G" * 64, 7])
def test_a_malformed_pinned_digest_is_a_problem(pinned: object) -> None:
    snapshot, _ = _snapshot()

    assert skill_profiles.snapshot_problems(snapshot, pinned)


def test_a_missing_snapshot_is_a_problem() -> None:
    _, pinned = _snapshot()

    assert skill_profiles.snapshot_problems(None, pinned)


# --- approval binding -----------------------------------------------------------------------


def _bound_dispatch() -> dict[str, object]:
    snapshot, pinned = _snapshot()
    transition = operational_guards.build_transition(
        batch_id="batch-1",
        previous_dispatch_id=None,
        previous_role=None,
        reason_category=None,
        next_role="architect",
        next_action="architect",
        purpose="work",
        candidate_sha=None,
        base_sha="0" * 40,
        review_scope=[],
        verification_commands=[],
        context_package_id=None,
        required_gates=[],
    )
    brief = {"skill_profile": snapshot, "skill_profile_sha256": pinned}
    transition = operational_guards.bind_transition(transition, brief)
    digest = operational_guards.transition_digest(transition)
    return {
        **brief,
        "role": "architect",
        "purpose": "work",
        "candidate_commit": None,
        "verification_commands": [],
        "context_package_id": None,
        "required_gates": [],
        "transition": transition,
        "transition_digest": digest,
        "coordinator_approval": {"transition_digest": digest},
        "retry_idempotency_key": operational_guards.transition_key(transition),
    }


def test_the_transition_binds_the_pinned_skill_profile_digest() -> None:
    dispatch = _bound_dispatch()

    operational_guards.validate_binding(dispatch, "batch-1")
    transition = dispatch["transition"]
    assert isinstance(transition, dict)
    assert transition["skill_profile_sha256"] == dispatch["skill_profile_sha256"]


def test_a_substituted_skill_profile_digest_breaks_the_approval_binding() -> None:
    dispatch = _bound_dispatch()
    dispatch["skill_profile_sha256"] = "f" * 64

    with pytest.raises(operational_guards.GuardError, match="pinned skill profile"):
        operational_guards.validate_binding(dispatch, "batch-1")


def test_a_brief_without_a_profile_keeps_its_transition_digest() -> None:
    transition = {"batch_id": "batch-1"}

    assert operational_guards.bind_transition(transition, {}) == transition


# --- dispatch record ------------------------------------------------------------------------


def test_the_dispatch_record_refuses_a_substituted_snapshot() -> None:
    from harness.orchestration.workflow import history

    dispatch = _bound_dispatch()
    dispatch["skill_profile"]["skills"][0]["sha256"] = "c" * 64  # type: ignore[index]

    with pytest.raises(CoordinatorError, match="skill_profile"):
        history._validate_skill_profile(dispatch)
    history._validate_skill_profile(_bound_dispatch())
    history._validate_skill_profile({})


# --- environment restart --------------------------------------------------------------------


def _restart(original: dict[str, str], renewed: dict[str, str]) -> None:
    batch = {"environmental_restart": {"dispatch_id": "dispatch-1"}}
    with mock.patch.object(recovery, "_load_dispatch", return_value=original):
        recovery.require_restart_contract(Path("."), batch, renewed)


def test_an_environment_restart_keeps_the_pinned_skill_profile() -> None:
    pinned = {"skill_profile_sha256": "a" * 64}

    _restart(pinned, dict(pinned))
    with pytest.raises(CoordinatorError, match="skill_profile_sha256"):
        _restart(pinned, {"skill_profile_sha256": "b" * 64})
    with pytest.raises(CoordinatorError, match="skill_profile_sha256"):
        _restart(pinned, {})


def test_an_environment_restart_of_a_brief_without_a_profile_may_gain_one() -> None:
    _restart({}, {"skill_profile_sha256": "a" * 64})


# --- golden vector shared with the Rust supervisor ------------------------------------------


def test_python_hashes_the_rust_golden_vectors() -> None:
    """``supervisor::skill_profile`` recomputes the same digests in
    ``crates/supervisor/tests/skill_profile.rs``."""
    golden = json.loads(_GOLDEN.read_text(encoding="utf-8"))
    assert golden["cases"]
    for case in golden["cases"]:
        snapshot = case["snapshot"]
        assert (
            skill_profiles.skill_profile_sha256(snapshot["name"], snapshot["skills"])
            == case["sha256"]
        ), case["name"]
        assert skill_profiles.snapshot_problems(snapshot, case["sha256"]) == []
    for refused in golden["refused"]:
        assert skill_profiles.snapshot_problems(refused, "0" * 64)


# --- coordinator CLI ------------------------------------------------------------------------


def _git_repo(tmp_path: Path) -> tuple[Path, Path]:
    from tests.core.test_uninstall import git, harness

    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", str(origin))
    repo = tmp_path / "project"
    repo.mkdir()
    git(repo, "init", "-b", "master")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "user.name", "Test")
    initialized = harness("init", str(repo), "--capability", "backend-orchestration")
    assert initialized.returncode == 0, initialized.stderr
    _write(repo / ".harness/skills/lean-one/SKILL.md", _skill("lean-one"))
    _config_cli(repo, {"roles": {"architect": "lean"}})
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "seed")
    git(repo, "remote", "add", "origin", str(origin))
    # The Git hooks of the project stop an AI that pushes `master`, and an AI may run this test.
    git(repo, "-c", "core.hooksPath=/dev/null", "push", "origin", "master")
    return repo, origin


def _config_cli(repo: Path, worker: dict[str, object]) -> None:
    _write(
        repo / skill_profiles.CONFIG_REL,
        json.dumps({"profiles": {"lean": {"skills": ["lean-one"]}}, "worker": worker}),
    )
    skill_profiles.build(repo, orchestration_enabled=True)


def _architect_brief(tmp_path: Path, repo: Path, issue: int) -> dict[str, object]:
    from harness.orchestration import coordinator
    from tests.core.test_uninstall import git

    branch = f"feature/issue-{issue}-thing"
    worktree = tmp_path / f"worktree-{issue}"
    git(repo, "worktree", "add", "-b", branch, str(worktree), "master")
    state = {"repo": str(repo), "state_dir": str(tmp_path / "state")}
    approval = {
        "approved_by": "Malove",
        "approved_at": datetime.now(timezone.utc).isoformat(),
    }
    batch = coordinator.create_batch(
        Namespace(
            **state,
            ticket=f"#{issue}",
            goal=None,
            branch=branch,
            worktree=str(worktree),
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
    )
    coordinator.approve_batch(Namespace(**state, batch=batch["batch_id"], **approval))
    fields = {
        **state,
        "batch": batch["batch_id"],
        "role": "architect",
        "runtime": "claude",
        "purpose": "work",
        "candidate_commit": None,
        "delta_review_of": None,
        "model": "sonnet",
        "effort": "high",
    }
    proposal = coordinator.create_dispatch(Namespace(propose=True, **fields))
    brief: dict[str, object] = coordinator.create_dispatch(
        Namespace(transition_digest=proposal["transition_digest"], **approval, **fields)
    )["brief"]
    return brief


def test_dispatch_create_pins_the_role_profile_and_keeps_it_after_a_profile_change(
    tmp_path: Path,
) -> None:
    from harness.orchestration.ledger.ledger_ops import _load_dispatch
    from tests.orchestration.legacy_state import seed_file_ledger

    repo, _ = _git_repo(tmp_path)
    seed_file_ledger(tmp_path / "state")
    lock = _lock(repo)["profiles"]["lean"]  # type: ignore[index]

    pinned = _architect_brief(tmp_path, repo, 1316)

    assert pinned["skill_profile"] == {
        "name": "lean",
        "skills": [{"name": "lean-one", "sha256": lock["skills"][0]["sha256"]}],
    }
    assert pinned["skill_profile_sha256"] == lock["skill_profile_sha256"]
    assert pinned["transition"]["skill_profile_sha256"] == lock["skill_profile_sha256"]  # type: ignore[index]

    _write(repo / ".harness/skills/lean-one/SKILL.md", _skill("lean-one", "changed\n"))
    _config_cli(repo, {"roles": {"developer": "lean"}})
    unpinned = _architect_brief(tmp_path, repo, 1317)

    assert "skill_profile" not in unpinned
    assert "skill_profile_sha256" not in unpinned
    assert "skill_profile_sha256" not in unpinned["transition"]  # type: ignore[operator]
    recorded = _load_dispatch(tmp_path / "state", str(pinned["dispatch_id"]))
    assert recorded["skill_profile"] == pinned["skill_profile"]
    assert recorded["skill_profile_sha256"] == pinned["skill_profile_sha256"]
    with pytest.raises(CoordinatorError, match="skill_profile_sha256"):
        _restart(pinned, unpinned)  # type: ignore[arg-type]
