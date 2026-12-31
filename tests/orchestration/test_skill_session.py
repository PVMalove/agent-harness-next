"""Профиль роли во внешнем worker-е: каталог сессии и discovery-ссылки issue worktree (ADR 0044 §2).

Поведение Git проверяется на настоящем main checkout и его linked worktree: отслеживаемая ссылка
`.claude/skills` и отсутствующая игнорируемая `.agents/skills`, как в целевом проекте и в
репозитории харнеса.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from harness.adapters import skill_session
from tests.core.hooks.support import install_hooks

TRACKED = ".claude/skills"
IGNORED = ".agents/skills"
# Windows returns an absolute link target with this prefix.
WINDOWS_PREFIX = "\\\\?\\"
DISPATCH = "dispatch-test"

pytestmark = pytest.mark.skipif(
    os.name == "nt", reason="POSIX symlinks without Developer Mode"
)


def git(checkout: Path, *args: str) -> str:
    """Выполнить git в checkout и вернуть stdout."""
    return subprocess.run(
        ["git", "-C", str(checkout), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def skill(main: Path, name: str) -> str:
    """Создать скилл в main checkout и вернуть SHA-256 его SKILL.md."""
    root = main / ".harness/skills" / name
    root.mkdir(parents=True)
    content = f"---\nname: {name}\ndescription: Skill {name}.\n---\nBody.\n".encode()
    (root / "SKILL.md").write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def link_state(worktree: Path) -> dict[str, object]:
    """Цели discovery-ссылок и вывод `git ls-files -v` для них."""
    return {
        "targets": {
            relative: os.readlink(worktree / relative)
            if (worktree / relative).is_symlink()
            else None
            for relative in (TRACKED, IGNORED)
        },
        "index": git(worktree, "ls-files", "-v", "--", TRACKED, IGNORED),
    }


@pytest.fixture
def main(tmp_path: Path) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    ignored = "/.harness/\n/.agents/\n/.claude/hooks/\n"
    (repo / ".gitignore").write_text(ignored, encoding="utf-8")
    (repo / ".claude").mkdir()
    os.symlink("../.harness/skills", repo / TRACKED, target_is_directory=True)
    git(repo, "add", ".")
    git(repo, "commit", "-m", "test: fixture")
    install_hooks(repo)
    return repo


@pytest.fixture
def worktree(main: Path, tmp_path: Path) -> Path:
    path = tmp_path / "issue-worktree"
    git(main, "worktree", "add", "-b", "feature/issue-1-demo", str(path), "main")
    return path.resolve()


@pytest.fixture
def brief(main: Path) -> dict[str, object]:
    alpha = skill(main, "alpha")
    skill(main, "beta")
    return {
        "dispatch_id": DISPATCH,
        "skill_profile": {
            "name": "dev",
            "skills": [{"name": "alpha", "sha256": alpha}],
        },
        "skill_profile_sha256": "0" * 64,
    }


def session_dir(main: Path, dispatch: str = DISPATCH) -> Path:
    return main / skill_session.SESSIONS_REL / dispatch


def test_apply_points_both_links_at_the_session_and_keeps_git_status_clean(
    main: Path, worktree: Path, brief: dict[str, object]
) -> None:
    state = skill_session.apply(main, worktree, brief)

    session = session_dir(main)
    assert state == session / "state.json"
    assert sorted(path.name for path in session.iterdir()) == ["alpha", "state.json"]
    assert os.readlink(session / "alpha") == str(main / ".harness/skills/alpha")
    assert os.readlink(worktree / TRACKED) == str(session)
    assert os.readlink(worktree / IGNORED) == str(session)
    assert git(worktree, "ls-files", "-v", "--", TRACKED).startswith("S ")
    assert git(worktree, "status", "--porcelain") == ""
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["dispatch_id"] == DISPATCH
    assert saved["worktree"] == str(worktree)
    assert saved["links"] == {
        IGNORED: {"target": None, "tracked": False, "skip_worktree": False},
        TRACKED: {
            "target": "../.harness/skills",
            "tracked": True,
            "skip_worktree": False,
        },
    }


def test_a_changed_skill_refuses_the_launch_before_any_write(
    main: Path, worktree: Path, brief: dict[str, object]
) -> None:
    before = link_state(worktree)
    with (main / ".harness/skills/alpha/SKILL.md").open("ab") as handle:
        handle.write(b"edited\n")

    with pytest.raises(skill_session.SkillSessionError) as refused:
        skill_session.apply(main, worktree, brief)

    assert "alpha" in refused.value.message
    assert "dispatch propose" in refused.value.remedy
    assert not session_dir(main).exists()
    assert link_state(worktree) == before


def test_a_brief_without_a_profile_changes_nothing(main: Path, worktree: Path) -> None:
    before = link_state(worktree)

    assert skill_session.apply(main, worktree, {"dispatch_id": DISPATCH}) is None

    assert not (main / skill_session.SESSIONS_REL).exists()
    assert link_state(worktree) == before


@pytest.mark.parametrize("name", ["../alpha", "alpha/beta", ".."])
def test_a_skill_name_outside_the_skills_directory_is_refused(
    main: Path, worktree: Path, brief: dict[str, object], name: str
) -> None:
    profile = brief["skill_profile"]
    assert isinstance(profile, dict)
    profile["skills"] = [{"name": name, "sha256": "0" * 64}]

    with pytest.raises(skill_session.SkillSessionError):
        skill_session.apply(main, worktree, brief)

    assert not session_dir(main).exists()


def test_a_worktree_held_by_another_session_is_refused(
    main: Path, worktree: Path, brief: dict[str, object]
) -> None:
    skill_session.apply(main, worktree, brief)
    held = link_state(worktree)
    saved = (session_dir(main) / "state.json").read_bytes()

    with pytest.raises(skill_session.SkillSessionError) as refused:
        skill_session.apply(main, worktree, {**brief, "dispatch_id": "dispatch-other"})

    assert DISPATCH in refused.value.remedy
    assert not session_dir(main, "dispatch-other").exists()
    assert link_state(worktree) == held
    assert (session_dir(main) / "state.json").read_bytes() == saved


def test_a_repeated_apply_keeps_the_first_saved_state(
    main: Path, worktree: Path, brief: dict[str, object]
) -> None:
    state = skill_session.apply(main, worktree, brief)
    assert state is not None
    saved = state.read_bytes()

    assert skill_session.apply(main, worktree, brief) == state

    assert state.read_bytes() == saved
    assert git(worktree, "status", "--porcelain") == ""


def windows_readlink(monkeypatch: pytest.MonkeyPatch) -> None:
    """Emulate Windows: `os.readlink` returns an absolute target with the `\\\\?\\` prefix."""
    real = os.readlink

    def readlink(path: str | os.PathLike[str]) -> str:
        target = real(path)
        if target.startswith(WINDOWS_PREFIX) or not os.path.isabs(target):
            return target  # a real Windows target already carries the prefix
        return WINDOWS_PREFIX + target

    monkeypatch.setattr(os, "readlink", readlink)


def test_a_repeated_apply_on_windows_rewrites_no_link(
    main: Path,
    worktree: Path,
    brief: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    windows_readlink(monkeypatch)
    state = skill_session.apply(main, worktree, brief)
    assert state is not None
    links = [worktree / TRACKED, worktree / IGNORED, *session_dir(main).iterdir()]
    inodes = {path: path.lstat().st_ino for path in links if path.is_symlink()}

    assert skill_session.apply(main, worktree, brief) == state

    assert {path: path.lstat().st_ino for path in inodes} == inodes


def test_a_worktree_held_by_another_session_is_refused_on_windows(
    main: Path,
    worktree: Path,
    brief: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    windows_readlink(monkeypatch)
    skill_session.apply(main, worktree, brief)

    with pytest.raises(skill_session.SkillSessionError) as refused:
        skill_session.apply(main, worktree, {**brief, "dispatch_id": "dispatch-other"})

    assert DISPATCH in refused.value.remedy
    assert not session_dir(main, "dispatch-other").exists()


def test_a_link_git_neither_tracks_nor_ignores_is_refused(
    main: Path, worktree: Path, brief: dict[str, object]
) -> None:
    (worktree / ".gitignore").write_text("/.harness/\n", encoding="utf-8")
    git(worktree, "commit", "-am", "test: stop ignoring .agents")
    before = link_state(worktree)

    with pytest.raises(skill_session.SkillSessionError) as refused:
        skill_session.apply(main, worktree, brief)

    assert f"/{IGNORED}" in refused.value.remedy
    assert ".gitignore" in refused.value.remedy
    assert not session_dir(main).exists()
    assert link_state(worktree) == before


@pytest.mark.parametrize(
    "changes,environ,applies",
    [
        ({}, {}, True),
        ({"rebase_target_commit": "a" * 40}, {}, False),
        ({"rebase_target_commit": None}, {}, True),
        ({}, {"HARNESS_EXECUTOR": "docker"}, False),
    ],
    ids=["plain", "rebase", "no-rebase-target", "container"],
)
def test_skip_reason_names_a_rebase_or_a_container(
    brief: dict[str, object],
    changes: dict[str, object],
    environ: dict[str, str],
    applies: bool,
) -> None:
    reason = skill_session.skip_reason({**brief, **changes}, environ)

    assert (reason is None) is applies
    if reason is not None:
        assert reason.endswith("the worker sees the full skill set")


def test_skip_reason_is_none_without_a_profile() -> None:
    brief = {"dispatch_id": DISPATCH, "rebase_target_commit": "a" * 40}

    assert skill_session.skip_reason(brief, {"HARNESS_EXECUTOR": "docker"}) is None


def test_restore_returns_the_links_and_index_flags_and_removes_the_session(
    main: Path, worktree: Path, brief: dict[str, object]
) -> None:
    before = link_state(worktree)
    skill_session.apply(main, worktree, brief)

    skill_session.restore_dispatch(main, DISPATCH)

    assert link_state(worktree) == before
    assert not (worktree / IGNORED).is_symlink()
    assert not session_dir(main).exists()
    assert (main / ".harness/skills/alpha/SKILL.md").is_file()
    assert git(worktree, "status", "--porcelain") == ""


def test_restore_keeps_a_skip_worktree_flag_set_before_the_launch(
    main: Path, worktree: Path, brief: dict[str, object]
) -> None:
    git(worktree, "update-index", "--skip-worktree", "--", TRACKED)
    before = link_state(worktree)
    skill_session.apply(main, worktree, brief)

    skill_session.restore_dispatch(main, DISPATCH)

    assert link_state(worktree) == before
    assert str(before["index"]).startswith("S ")


def test_restore_without_a_session_changes_nothing(
    main: Path, worktree: Path, brief: dict[str, object]
) -> None:
    skill_session.apply(main, worktree, brief)
    skill_session.restore_dispatch(main, DISPATCH)
    after = link_state(worktree)

    skill_session.restore_dispatch(main, DISPATCH)
    skill_session.restore_dispatch(main, "dispatch-never-sent")

    assert link_state(worktree) == after
    assert not (main / skill_session.SESSIONS_REL / "dispatch-never-sent").exists()


def test_restore_of_a_removed_worktree_removes_the_session(
    main: Path, worktree: Path, brief: dict[str, object]
) -> None:
    skill_session.apply(main, worktree, brief)
    git(main, "worktree", "remove", "--force", str(worktree))

    skill_session.restore_dispatch(main, DISPATCH)

    assert not session_dir(main).exists()


def test_an_unreadable_state_names_the_manual_restore(
    main: Path, worktree: Path, brief: dict[str, object]
) -> None:
    skill_session.apply(main, worktree, brief)
    (session_dir(main) / "state.json").write_text("{", encoding="utf-8")

    with pytest.raises(skill_session.SkillSessionError) as refused:
        skill_session.restore_dispatch(main, DISPATCH)

    assert "git update-index --no-skip-worktree" in refused.value.remedy
    assert "git restore --source=HEAD --worktree" in refused.value.remedy


def test_a_link_replaced_during_the_session_names_cancel_or_recovery(
    main: Path, worktree: Path, brief: dict[str, object]
) -> None:
    skill_session.apply(main, worktree, brief)
    (worktree / IGNORED).unlink()
    (worktree / IGNORED).mkdir()

    with pytest.raises(skill_session.SkillSessionError) as refused:
        skill_session.restore_dispatch(main, DISPATCH)

    assert "dispatch cancel or recovery" in refused.value.remedy
    assert "send the dispatch" not in refused.value.remedy
    assert (session_dir(main) / "state.json").is_file()


def test_a_failed_link_switch_restores_what_apply_changed(
    main: Path,
    worktree: Path,
    brief: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = link_state(worktree)
    set_link = skill_session._set_link

    def fail_on_the_second_discovery_link(path: Path, target: str | None) -> None:
        if path == worktree / TRACKED and target == str(session_dir(main)):
            raise OSError("disk full")
        set_link(path, target)

    monkeypatch.setattr(skill_session, "_set_link", fail_on_the_second_discovery_link)

    with pytest.raises(OSError, match="disk full"):
        skill_session.apply(main, worktree, brief)

    assert link_state(worktree) == before
    assert not session_dir(main).exists()


def test_a_failure_before_the_state_is_saved_leaves_no_session_directory(
    main: Path,
    worktree: Path,
    brief: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = link_state(worktree)

    def fail(*args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(skill_session, "_write_state", fail)

    with pytest.raises(OSError, match="disk full"):
        skill_session.apply(main, worktree, brief)

    assert link_state(worktree) == before
    assert not session_dir(main).exists()


def test_release_reports_a_failed_restore_instead_of_raising(
    main: Path,
    worktree: Path,
    brief: dict[str, object],
    capsys: pytest.CaptureFixture[str],
) -> None:
    state = skill_session.apply(main, worktree, brief)
    assert state is not None
    state.write_text("{", encoding="utf-8")

    assert skill_session.release(state, "claude worker") is False

    error = capsys.readouterr().err
    assert error.startswith("claude worker: skill session links not restored: ")
    assert "git update-index --no-skip-worktree" in error
    assert skill_session.release(None, "claude worker") is True


def test_the_runtime_repeats_the_adapter_literals() -> None:
    from harness import skill_profiles
    from harness.orchestration.workflow import dispatch, publication

    assert publication.DISCOVERY_LINKS == skill_session.DISCOVERY_LINKS
    assert dispatch.SKILL_SESSIONS_REL == skill_session.SESSIONS_REL
    assert dispatch.SKILL_SESSION_STATE == skill_session.STATE_NAME
    assert dispatch.SKILL_SESSION_MODULE_REL == ".harness/adapters/skill_session.py"
    assert skill_session.NAME_PATTERN.pattern == skill_profiles.NAME_PATTERN.pattern


def test_an_invalid_dispatch_id_is_refused(main: Path) -> None:
    with pytest.raises(skill_session.SkillSessionError):
        skill_session.restore_dispatch(main, "../dispatch-test")


ROOT = Path(__file__).resolve().parents[2]
ADAPTER_FILES = (
    "claude_worker.py",
    "codex_worker.py",
    "gemini_worker.py",
    "worker_common.py",
    "worker_write_probe.py",
    "skill_session.py",
    "worktree_profile_lock.py",
    "modern_web_guidance.py",
    "modern_web_guidance_pin.json",
)
ISOLATED_RUN = """\
import json, runpy, sys
path = sys.argv[1]
sys.argv = [path, *sys.argv[2:]]
code = 0
try:
    runpy.run_path(path, run_name="__main__")
except SystemExit as exc:
    code = exc.code
print(json.dumps({"code": code, "harness": sorted(
    name for name in sys.modules if name == "harness" or name.startswith("harness.")
)}))
"""


def worker_brief(main: Path, worktree: Path, brief: dict[str, object]) -> Path:
    """A full external brief of the fixture dispatch, written next to the main checkout."""
    incoming = main / ".harness/.sandboxes/scratch/inbox"
    incoming.mkdir(parents=True, exist_ok=True)
    payload = {
        **brief,
        "role": "developer",
        "purpose": "work",
        "resolved_transport": "external",
        "resolved_model": "test-model",
        "resolved_effort": "high",
        "allowed_tools": ["Read", "Bash", "Edit"],
        "access": "write",
        "report_staging_path": str(incoming / f"{DISPATCH}.json"),
        "context_package_id": "context-package-test",
        "liveness": {"heartbeat_every_seconds": 300},
        "worktree": str(worktree),
        "snapshot_commit": git(worktree, "rev-parse", "HEAD").strip(),
        "branch": "feature/issue-1-demo",
    }
    path = main.parent / "brief.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_an_installed_adapter_runs_under_isolated_python_without_the_harness_package(
    main: Path, worktree: Path, brief: dict[str, object], tmp_path: Path, runtime: str
) -> None:
    installed = tmp_path / "installed/.harness/adapters"
    installed.mkdir(parents=True)
    for name in ADAPTER_FILES:
        shutil.copyfile(ROOT / "harness/adapters" / name, installed / name)
    path = worker_brief(main, worktree, brief)

    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            ISOLATED_RUN,
            str(installed / f"{runtime}_worker.py"),
            "dispatch",
            "--repo",
            str(main),
            "--brief",
            str(path),
            "--dry-run",
        ],
        cwd=worktree,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    answer = json.loads(result.stdout.splitlines()[-1])
    assert answer == {"code": 0, "harness": []}, result.stderr
    assert not session_dir(main).exists()


SUPERVISED: dict[str, object] = {"execution": {"kind": "process"}}
# The fake runtime records, from the worker checkout, what the worker saw at its start.
RECORD_LINKS = """\
import subprocess as _subprocess
_evidence = Path({evidence!r})
_tmp_evidence = _evidence.with_suffix('.json.tmp')
_tmp_evidence.write_text(json.dumps({{
    'claude': os.readlink('.claude/skills') if os.path.islink('.claude/skills') else None,
    'agents': os.readlink('.agents/skills') if os.path.islink('.agents/skills') else None,
    'index': _subprocess.run(['git', 'ls-files', '-v', '--', '.claude/skills'],
                             capture_output=True, text=True).stdout,
    'status': _subprocess.run(['git', 'status', '--porcelain'],
                              capture_output=True, text=True).stdout,
}}))
_tmp_evidence.replace(_evidence)
"""


def run_adapter(
    main: Path,
    worktree: Path,
    brief: dict[str, object],
    runtime: str,
    *args: str,
    changes: dict[str, object] | None = None,
    environ: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the adapter from the worker checkout in its own group, as the runtime does."""
    process = start_adapter(
        main, worktree, brief, runtime, *args, changes=changes, environ=environ
    )
    stdout, stderr = process.communicate(timeout=60)
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


def start_adapter(
    main: Path,
    worktree: Path,
    brief: dict[str, object],
    runtime: str,
    *args: str,
    changes: dict[str, object] | None = None,
    environ: dict[str, str] | None = None,
) -> subprocess.Popen[str]:
    """Start the adapter as the leader of its own process group and return without waiting."""
    path = worker_brief(main, worktree, {**brief, **(changes or {})})
    return subprocess.Popen(
        [
            sys.executable,
            str(ROOT / f"harness/adapters/{runtime}_worker.py"),
            "dispatch",
            "--repo",
            str(main),
            "--brief",
            str(path),
            *args,
        ],
        cwd=worktree,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
        # A container QA run sets HARNESS_EXECUTOR=docker; the adapter must not inherit it.
        env={
            **{key: value for key, value in os.environ.items() if key != "HARNESS_EXECUTOR"},
            **(environ or {}),
        },
    )


def claude_runtime(main: Path, tail: str) -> Path:
    from tests.orchestration.test_runtime_adapters import CLAUDE_PROBE, fake_runtime

    evidence = main.parent / "seen.json"
    return fake_runtime(
        main.parent, CLAUDE_PROBE + RECORD_LINKS.format(evidence=str(evidence)) + tail
    )


def codex_runtime(main: Path, worktree: Path, tail: str = "") -> Path:
    from tests.orchestration.test_runtime_adapters import fake_app_server

    evidence = main.parent / "seen.json"
    record = "".join(
        "        " + line + "\n"
        for line in RECORD_LINKS.format(evidence=str(evidence)).splitlines()
    )
    return fake_app_server(
        main.parent,
        worktree,
        after_turn=record
        + tail
        + "        note('turn/completed', {'turn': {'status': 'completed'}})\n",
    )


def runtime_binary(
    main: Path, worktree: Path, runtime: str, *, linger: int = 0
) -> list[str]:
    """The adapter flag of a fake runtime that works `linger` seconds after it records the links."""
    if runtime == "claude":
        tail = f"time.sleep({linger})\n" if linger else ""
        return [
            "--claude-bin",
            str(
                claude_runtime(
                    main, tail + "print(json.dumps({'type': 'result'}), flush=True)\n"
                )
            ),
        ]
    tail = f"        time.sleep({linger})\n" if linger else ""
    return ["--codex-bin", str(codex_runtime(main, worktree, tail))]


def seen(main: Path) -> dict[str, str | None]:
    data: dict[str, str | None] = json.loads(
        (main.parent / "seen.json").read_text(encoding="utf-8")
    )
    return data


def wait_for_restore(main: Path) -> None:
    deadline = time.monotonic() + 30
    while session_dir(main).exists() and time.monotonic() < deadline:
        time.sleep(0.1)


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_a_supervised_worker_sees_the_profile_and_the_links_return_after_it_exits(
    main: Path, worktree: Path, brief: dict[str, object], runtime: str
) -> None:
    before = link_state(worktree)

    result = run_adapter(
        main,
        worktree,
        brief,
        runtime,
        *runtime_binary(main, worktree, runtime),
        changes=SUPERVISED,
    )

    assert result.returncode == 0, result.stderr
    during = seen(main)
    assert during["claude"] == during["agents"] == str(session_dir(main))
    assert str(during["index"]).startswith("S ")
    assert during["status"] == ""
    assert link_state(worktree) == before
    assert not session_dir(main).exists()


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_a_supervised_worker_stopped_with_sigterm_gets_its_links_back(
    main: Path, worktree: Path, brief: dict[str, object], runtime: str
) -> None:
    before = link_state(worktree)
    process = start_adapter(
        main,
        worktree,
        brief,
        runtime,
        *runtime_binary(main, worktree, runtime, linger=60),
        changes=SUPERVISED,
    )
    try:
        deadline = time.monotonic() + 30
        while not (main.parent / "seen.json").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert seen(main)["claude"] == str(session_dir(main))

        # The runtime stops a worker by deadline with SIGTERM to its whole process group.
        # pytestmark skips Windows; the platform check only tells mypy os.killpg is POSIX-only.
        if sys.platform != "win32":
            os.killpg(process.pid, signal.SIGTERM)
        _, stderr = process.communicate(timeout=30)
    finally:
        if process.poll() is None and sys.platform != "win32":
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()

    assert process.returncode == 128 + signal.SIGTERM, stderr
    assert not session_dir(main).exists()
    assert link_state(worktree) == before


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_a_detached_worker_restores_the_links_when_it_exits(
    main: Path, worktree: Path, brief: dict[str, object], runtime: str
) -> None:
    before = link_state(worktree)

    result = run_adapter(
        # The fake runtime outlives the post-readiness check, so the start detaches.
        main,
        worktree,
        brief,
        runtime,
        *runtime_binary(main, worktree, runtime, linger=4),
    )

    assert result.returncode == 0, result.stderr
    assert seen(main)["claude"] == str(session_dir(main))
    wait_for_restore(main)
    assert not session_dir(main).exists()
    assert link_state(worktree) == before


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_a_changed_skill_refuses_the_worker_before_it_starts(
    main: Path, worktree: Path, brief: dict[str, object], runtime: str
) -> None:
    before = link_state(worktree)
    with (main / ".harness/skills/alpha/SKILL.md").open("ab") as handle:
        handle.write(b"edited\n")

    result = run_adapter(
        main,
        worktree,
        brief,
        runtime,
        *runtime_binary(main, worktree, runtime),
        changes=SUPERVISED,
    )

    assert result.returncode == 1
    assert "dispatch propose" in result.stderr
    assert not (main.parent / "seen.json").exists()
    assert not session_dir(main).exists()
    assert link_state(worktree) == before


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_a_dry_run_checks_the_snapshot_and_writes_nothing(
    main: Path, worktree: Path, brief: dict[str, object], runtime: str
) -> None:
    before = link_state(worktree)

    result = run_adapter(main, worktree, brief, runtime, "--dry-run")

    assert result.returncode == 0, result.stderr
    assert not (main / skill_session.SESSIONS_REL).exists()
    assert link_state(worktree) == before
    with (main / ".harness/skills/alpha/SKILL.md").open("ab") as handle:
        handle.write(b"edited\n")
    refused = run_adapter(main, worktree, brief, runtime, "--dry-run")
    assert refused.returncode == 1
    assert "dispatch propose" in refused.stderr


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_a_worker_that_fails_before_readiness_gets_its_links_back(
    main: Path, worktree: Path, brief: dict[str, object], runtime: str
) -> None:
    from tests.orchestration.test_runtime_adapters import fake_runtime

    before = link_state(worktree)
    binary = fake_runtime(main.parent, "import sys\nsys.exit(3)\n")

    result = run_adapter(
        main, worktree, brief, runtime, f"--{runtime}-bin", str(binary)
    )

    assert result.returncode != 0
    wait_for_restore(main)
    assert not session_dir(main).exists()
    assert link_state(worktree) == before


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_a_rebasing_worker_runs_without_the_profile(
    main: Path, worktree: Path, brief: dict[str, object], runtime: str
) -> None:
    before = link_state(worktree)
    profile = brief["skill_profile"]
    assert isinstance(profile, dict)
    # A rebasing worker skips the profile, so its snapshot is not checked either.
    profile["skills"] = [{"name": "alpha", "sha256": "f" * 64}]

    result = run_adapter(
        main,
        worktree,
        brief,
        runtime,
        *runtime_binary(main, worktree, runtime),
        changes={**SUPERVISED, "rebase_target_commit": "a" * 40},
    )

    assert result.returncode == 0, result.stderr
    assert (
        f"{runtime} worker: skill profile not applied: the brief rebases"
        in result.stderr
    )
    during = seen(main)
    assert during["claude"] == "../.harness/skills"
    assert during["agents"] is None
    assert not (main / skill_session.SESSIONS_REL).exists()
    assert link_state(worktree) == before


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_the_container_executor_runs_without_the_profile(
    main: Path, worktree: Path, brief: dict[str, object], runtime: str
) -> None:
    profile = brief["skill_profile"]
    assert isinstance(profile, dict)
    profile["skills"] = [{"name": "alpha", "sha256": "f" * 64}]

    result = run_adapter(
        main,
        worktree,
        brief,
        runtime,
        "--dry-run",
        environ={"HARNESS_EXECUTOR": "docker"},
    )

    assert result.returncode == 0, result.stderr
    assert (
        f"{runtime} worker: skill profile not applied: the container executor"
        in result.stderr
    )
    assert not (main / skill_session.SESSIONS_REL).exists()
