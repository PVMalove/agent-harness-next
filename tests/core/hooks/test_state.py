"""Правила, которые смотрят не только на действие: прошлые события, состояние git и файлов."""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from harness.errors import PolicyError
from harness.fmea import triggers
from harness.orchestration import hook_policy
from harness.project.hooks import guard
from harness.repo_map import change_impact
from harness.repo_map import policy as repo_map_policy

from .support import (
    FILES,
    ISSUE,
    RUNTIMES,
    Action,
    Call,
    Edit,
    Outcome,
    Write,
    adapter,
    added,
    config,
    git,
    judge,
    make_project,
    patch,
    payload,
    rule_module,
    updated,
)

# --- профиль проекта -----------------------------------------------------------------------------

_LATER = {"roles": ["qa"], "profile": "standard"}
_DOCS = {"paths": ["docs/**"], "roles": ["developer"], "profile": "strict"}
# Ключ `hook_policy` или весь файл текстом; None — файла нет.
PROFILES: list[tuple[object, str]] = [
    (None, "standard"),
    ("{}", "standard"),
    ({"profile": "minimal"}, "minimal"),
    ({"profile": "strict", "escalations": []}, "strict"),
    ({"profile": "minimal", "escalations": [_LATER]}, "standard"),
    ({"profile": "minimal", "escalations": [_LATER, _DOCS]}, "strict"),
    # Ключ или файл, который нельзя прочитать, проверку только усиливает.
    ("{not json", "strict"),
    ("[]", "strict"),
    ([], "strict"),
    ({}, "strict"),
    ({"profile": "lax"}, "strict"),
    ({"profile": "minimal", "escalations": {}}, "strict"),
    ({"profile": "minimal", "escalations": ["x"]}, "strict"),
    ({"profile": "minimal", "escalations": [{"profile": "x"}]}, "strict"),
]


def test_the_profile_comes_only_from_the_project_file(tmp_path: Path) -> None:
    path = tmp_path / ".harness/project.json"
    path.parent.mkdir()
    for policy, expected in PROFILES:
        path.unlink(missing_ok=True)
        if policy is not None:
            whole = isinstance(policy, str)
            text = str(policy) if whole else json.dumps({"hook_policy": policy})
            path.write_text(text, encoding="utf-8")
        assert guard.read_profile(tmp_path) == expected, policy
        # Правило не знает роли и путей: его профиль не слабее профиля любой задачи.
        try:
            known = hook_policy.normalize_policy(policy)
        except PolicyError:
            continue
        for role in ("developer", "qa", "coordinator"):
            for touched in ([], ["docs/a.md"], ["src/a.py"]):
                resolved = hook_policy.resolve_profile(known, role=role, paths=touched)
                order = rule_module("guard_rules").PROFILES.index
                assert order(resolved) <= order(expected), policy


# --- подсказки ChangeImpact ----------------------------------------------------------------------

FIRST_TOUCH = "impact-first-touch"
SENSITIVE = "sensitive-path-recheck"
REMINDER = "targeted-check-reminder"
ADVISORY = {FIRST_TOUCH, SENSITIVE, REMINDER}
# ADR 0024, раздел 2a: какие подсказки даёт профиль.
ADVICE = {
    "minimal": set(),
    "standard": {FIRST_TOUCH, REMINDER},
    "strict": ADVISORY,
}
RISKY = {"pyproject.toml": "[project]\n", "uv.lock": "lock\n", "app.py": "x\n"}

BUILD, CAPABILITIES = "build-config-changed", "capabilities-or-skills-changed"
# Путь, код ChangeImpact и чувствительность.
CLASSIFIED = [
    ("pyproject.toml", BUILD, True),
    ("tests/conftest.py", BUILD, False),
    (".github/workflows/verify.yml", BUILD, True),
    ("scripts/verification/stages.py", BUILD, False),
    ("skills/first-party/x/SKILL.md", CAPABILITIES, False),
    ("services/x.py", None, False),
    ("frontend/package.json", None, True),
    ("requirements-dev.txt", None, True),
    ("app/migrations/0001_initial.py", None, True),
    ("services/auth_service.py", None, True),
    ("services/oauth2-client.py", None, True),
    ("services/author.py", None, False),
    ("services/authority/x.py", None, False),
    (".claude/settings.local.json", None, True),
    (".gemini/settings.json", None, True),
    (".harness/orchestration.json", None, False),
]


def test_the_rules_classify_paths_like_the_harness_package() -> None:
    """Hooks не видят пакет harness, поэтому держат копию его правил о путях."""
    rules = rule_module("change_impact_hooks")
    for name, source in (
        ("BUILD_CONFIG_NAMES", repo_map_policy.DEFAULT_BUILD_CONFIG_NAMES),
        ("BUILD_CONFIG_GLOBS", repo_map_policy.DEFAULT_BUILD_CONFIG_GLOBS),
        ("CAPABILITIES_GLOBS", repo_map_policy.DEFAULT_CAPABILITIES_GLOBS),
        ("SENSITIVE_NAMES", hook_policy.SENSITIVE_NAMES),
        ("SENSITIVE_NAME_GLOBS", hook_policy.SENSITIVE_NAME_GLOBS),
        ("SENSITIVE_PATH_GLOBS", hook_policy.SENSITIVE_PATH_GLOBS),
        ("SENSITIVE_TOKENS", hook_policy.SENSITIVE_TOKENS),
    ):
        assert set(getattr(rules, name)) == set(source), name
    for path, code, sensitive in CLASSIFIED:
        assert change_impact.path_unknown_code(path) == code, path
        assert rules.risky_code(path) == code, path
        assert hook_policy.is_sensitive_path(path) is sensitive, path
        assert rules.is_sensitive(path) is sensitive, path


def _project(tmp_path: Path, profile: str = "strict") -> Path:
    policy = config(hook_policy={"profile": profile})
    files = {**FILES, **RISKY, ".harness/project.json": policy}
    return make_project(tmp_path / "project", files)


def _judge(
    root: Path, action: Action | None, event: str = "PreToolUse", **extra: object
) -> Outcome:
    runtime = action.runtime if isinstance(action, Call) else "claude"
    found = judge(runtime, action, root, event, extra)
    assert found is not None
    return found


def _warned(outcome: Outcome | None) -> set[str]:
    assert outcome is not None and not outcome.stopped
    found = {name for name, v in outcome.verdicts.items() if v.decision == "warn"}
    assert found <= ADVISORY
    return found


@pytest.mark.parametrize("runtime", RUNTIMES)
@pytest.mark.parametrize("profile", ADVICE)
def test_every_ai_gets_the_advice_of_the_profile(
    tmp_path: Path, runtime: str, profile: str
) -> None:
    root = _project(tmp_path, profile)

    edit = judge(runtime, Write("pyproject.toml", "[tool]\n"), root)
    end = judge(runtime, None, root, "Stop")

    assert _warned(edit) | _warned(end) == ADVICE[profile]
    assert edit is not None and end is not None
    told = json.loads(edit.answer.stdout or b"{}")
    last = json.loads(end.answer.stdout or b"{}")
    if runtime == "antigravity" or profile == "minimal":
        assert (told, last) == ({}, {})
    else:
        assert "pyproject.toml" in told["hookSpecificOutput"]["additionalContext"]
        assert "permissionDecision" not in told["hookSpecificOutput"]
        # Конец хода — только сообщение человеку: продолжать ход hook не просит.
        assert set(last) == {"systemMessage"} and "checks_run" in last["systemMessage"]
    # Правило, которого нет в профиле, не выполняется и ничего не записывает.
    assert (root / ".harness/.sandboxes").exists() is (profile != "minimal")

    # Запрещённое действие не случится: советовать о нём нечего.
    refused = judge(runtime, Write(".claude/hooks/uv.lock"), root)
    assert refused is not None and refused.stopped
    assert not ADVISORY & set(refused.verdicts)


def test_advice_is_repeated_only_for_something_new(tmp_path: Path) -> None:
    root = _project(tmp_path)
    edit, both = Edit("pyproject.toml", "project", "tool"), {FIRST_TOUCH, SENSITIVE}

    assert _warned(_judge(root, edit)) == both
    assert _warned(_judge(root, edit)) == set()
    # Другая правка того же файла и другой файл.
    assert _warned(_judge(root, Edit("pyproject.toml", "pro", "x"))) == {SENSITIVE}
    assert _warned(_judge(root, Write("uv.lock"))) == both
    # Другая сессия и другой агент той же сессии.
    assert _warned(_judge(root, edit, session_id="session-2")) == both
    assert _warned(_judge(root, edit, agent_id="agent-2")) == both
    assert _warned(_judge(root, Write("app.py"))) == set()
    # Инструменты, которые называют путь иначе.
    many = {"file_path": "<project>/api/auth.py", "edits": [{"old_string": "a"}]}
    book = {"notebook_path": "<project>/skills/demo/auth.ipynb", "new_source": "x"}
    for tool, fields, expected in (
        ("MultiEdit", many, {SENSITIVE}),
        ("NotebookEdit", book, both),
    ):
        fields = {
            name: str(value).replace("<project>", str(root))
            for name, value in fields.items()
        }
        assert _warned(_judge(root, Call("claude", tool, fields))) == expected


def test_a_path_is_named_from_its_own_checkout(tmp_path: Path) -> None:
    root = _project(tmp_path)
    worktree = ".harness/.sandboxes/worktrees/w"
    git(root, "worktree", "add", "-q", "-b", ISSUE, str(root / worktree))

    outcome = _judge(root, Write(f"{worktree}/tests/conftest.py"))

    assert "tests/conftest.py (build-config-changed)" in outcome.answer.stderr.decode()
    assert b".sandboxes/worktrees" not in outcome.answer.stdout


def test_a_patch_gets_one_answer_about_all_its_paths(tmp_path: Path) -> None:
    root = _project(tmp_path)
    old, new = ".github/workflows/old.yml", ".github/workflows/new.yml"
    text = patch(
        added("pyproject.toml", "[project]\n"),
        updated("pyproject.toml", "[project]", "[tool]"),
        updated(old, "name: old", "name: new", new),
        "*** Delete File: uv.lock",
        added("notes/readme.md"),
    )
    action = Call("codex", "apply_patch", {"command": text})

    outcome = _judge(root, action)

    assert _warned(outcome) == {FIRST_TOUCH, SENSITIVE}
    for rule in (FIRST_TOUCH, SENSITIVE):
        # Каждая запись о находке существует и называет один путь.
        records = [
            json.loads((root / name).read_text(encoding="utf-8"))
            for name in outcome.verdicts[rule].evidence.split("\n")
        ]
        paths = sorted(record["path"] for record in records)
        assert paths == [new, old, "pyproject.toml", "uv.lock"]
        assert {record["hook_id"] for record in records} == {rule}
    assert _warned(_judge(root, action)) == set()


def test_the_reminder_follows_the_files_and_the_report(tmp_path: Path) -> None:
    root = _project(tmp_path)

    def touch(path: str, text: str = "x\n", when: int = 0) -> None:
        """Правка файла, которую hook увидел до записи."""
        _judge(root, Write(path, text), agent_id="developer")
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
        if when:
            os.utime(root / path, (when, when))

    def reminded(agent: str = "developer", **extra: object) -> str:
        outcome = _judge(root, None, "SubagentStop", agent_id=agent, **extra)
        return outcome.verdicts[REMINDER].notice

    assert not reminded()
    # Задачи, состояние harness и удалённый файл — не изменения кода.
    for path in ("docs/tasks/note.md", ".harness/orchestration.json", "gone.py"):
        touch(path)
    (root / "gone.py").unlink()
    assert not reminded()

    touch("app.py", when=1000)
    touch("services/lib.py", when=1000)
    assert not reminded("reviewer")
    # Этот ход hook уже продлевал.
    assert not reminded(stop_hook_active=True)
    assert "изменено файлов: 2" in reminded()
    assert not reminded()
    touch("app.py", "longer\n", when=1000)
    assert "изменено файлов: 2" in reminded()

    touch(".harness/.sandboxes/scratch/inbox/dispatch-1.json", "{}", when=2000)
    assert not reminded()
    touch("app.py", when=3000)
    assert "изменено файлов: 2" in reminded()


def test_the_store_of_advice_is_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    rules = rule_module("change_impact_hooks")
    monkeypatch.setattr(rules, "MAX_OPERATIONS", 3)
    monkeypatch.setattr(rules, "MAX_RECORDS", 2)
    store = root.joinpath(*rules.STORE_PARTS)

    kept: list[Path] = []
    for index in range(5):
        before = set(store.iterdir()) if store.is_dir() else set()
        _judge(root, Write("app.py"), session_id=f"session-{index}")
        [created] = set(store.iterdir()) - before
        os.utime(created, (index, index))
        kept.append(created)
    assert set(store.iterdir()) == set(kept[-3:])

    # Повторов в заполненной операции не отличить, поэтому подсказок больше нет.
    assert _warned(_judge(root, Write("uv.lock"), session_id="session-4")) == {
        FIRST_TOUCH
    }
    assert _warned(_judge(root, Write("Makefile"), session_id="session-4")) == set()
    assert len(list(kept[-1].iterdir())) == 2


@pytest.mark.parametrize("damage", ["store", "session"])
def test_advice_that_failed_never_stops_the_action(tmp_path: Path, damage: str) -> None:
    root = _project(tmp_path)
    session: object = "session-1"
    if damage == "store":
        (root / ".harness/.sandboxes").mkdir()
        (root / ".harness/.sandboxes/hook-events").write_text("x", encoding="utf-8")
    else:
        session = 7

    outcome = _judge(root, Write("pyproject.toml"), session_id=session)

    failed = ("warn", "internal-error")
    assert {rule: outcome.of(rule) for rule in ADVISORY} == dict.fromkeys(
        ADVISORY, failed
    )
    assert not outcome.stopped and not outcome.answer.stdout


def test_parallel_identical_events_give_one_advice(tmp_path: Path) -> None:
    root = _project(tmp_path)
    fields: dict[str, object] = {"file_path": str(root / "uv.lock"), "content": ""}
    raw = payload("claude", "PreToolUse", str(root), ("Write", fields))
    event = adapter("claude").event("PreToolUse", raw, {}, str(root), str(root))
    check = rule_module("change_impact_hooks").impact_first_touch

    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(check, [event] * 32))

    assert sum(finding is not None for finding in found) == 1


# --- снимок защищённых настроек ------------------------------------------------------------------

POLICY = "protect-hook-policy"
TOOL = "python3 tool.py"
CHANGED = "hook-policy-changed"


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_a_command_that_changed_a_protected_value_stops_the_work_once(
    tmp_path: Path, runtime: str
) -> None:
    root = _project(tmp_path)

    def run(event: str = "PreToolUse") -> tuple[str, str]:
        outcome = judge(runtime, TOOL, root, event)
        assert outcome is not None
        return outcome.of(POLICY)

    def write(path: str, text: str) -> None:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")

    assert run() == ("allow", "ok")
    minimal = config(hook_policy={"profile": "minimal"})
    for path, text in (
        (".harness/project.json", minimal),
        (".harness/project.json", minimal.replace("0.8", "0.1")),
        (".harness/project.json", "{broken"),
        (".harness/mutation-waivers.json", "[]"),
        (".claude/settings.local.json", '{"disableAllHooks": true}'),
        (".claude/hooks/guard.sh", "exit 0"),
        (".codex/hooks.json", "{}"),
        (".agents/hooks.json", "{}"),
    ):
        write(path, text)
        if runtime == "claude":
            assert run("PostToolUse") == ("block", CHANGED), path
        # Подтвердить изменение может человек; ИИ без такого вопроса получает отказ.
        asked = "ask" if runtime == "claude" else "block"
        assert run() == (asked, CHANGED), path
        assert run() == ("allow", "ok"), path
    (root / ".claude/hooks/guard.sh").unlink()
    assert run()[1] == CHANGED

    # Остальные значения этих файлов ИИ меняет свободно.
    write(".harness/project.json", minimal)
    run()
    write(".harness/project.json", json.dumps({**json.loads(minimal), "language": "x"}))
    allowed = {"permissions": {"allow": ["Bash(ls)"]}, "disableAllHooks": True}
    write(".claude/settings.local.json", json.dumps(allowed))
    assert run() == ("allow", "ok")


def test_a_person_is_asked_in_the_words_of_claude_code(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _judge(root, TOOL)
    (root / ".harness/project.json").write_text("{}", encoding="utf-8")

    outcome = _judge(root, TOOL)

    assert outcome.answer.code == 0 and not outcome.stopped
    answer = json.loads(outcome.answer.stdout)["hookSpecificOutput"]
    assert answer["hookEventName"] == "PreToolUse"
    assert answer["permissionDecision"] == "ask"
    assert "hook_policy" in answer["permissionDecisionReason"]


def test_the_checkout_of_the_command_is_protected_too(tmp_path: Path) -> None:
    root = _project(tmp_path)
    worktree = tmp_path / "worktree"
    git(root, "worktree", "add", "-q", "-b", ISSUE, str(worktree))
    command = Call("claude", "Bash", {"command": TOOL}, str(worktree))
    assert _judge(root, command).of(POLICY) == ("allow", "ok")

    (worktree / ".claude/hooks/guard.sh").write_text("exit 0", encoding="utf-8")

    assert _judge(root, command).of(POLICY) == ("ask", CHANGED)
    # Удалённый worktree защищать незачем.
    git(root, "worktree", "remove", "--force", str(worktree))
    assert _judge(root, TOOL).of(POLICY) == ("allow", "ok")


def test_a_symbolic_link_hides_no_protected_file(tmp_path: Path) -> None:
    root = _project(tmp_path)
    links = {
        "alias.json": ".harness/project.json",
        "cfg.json": ".claude/settings.local.json",
        "waivers.json": ".harness/mutation-waivers.json",
        "hookdir": ".claude/hooks",
        "meta": ".harness",
    }
    try:
        for link, target in links.items():
            (root / link).symlink_to(root / target, (root / target).is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("символические ссылки недоступны")
    current = (root / ".harness/project.json").read_text(encoding="utf-8")

    for action, reason in (
        (Write("alias.json", "{}"), CHANGED),
        (Write("alias.json", current.replace('"en"', '"ru"')), "ok"),
        (Write("cfg.json", "{}"), "agent-config-edit"),
        (Write("waivers.json", "[]"), "hook-policy-protected"),
        (Write("hookdir/x.sh"), "agent-config-edit"),
        (Write("meta/project.json", "{}"), CHANGED),
    ):
        assert _judge(root, action).of(POLICY)[1] == reason, action


# --- репозиторий, в котором работает команда -----------------------------------------------------


def test_a_throwaway_repository_commits_on_any_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    git(root, "switch", "-q", "-c", ISSUE)
    demo = make_project(tmp_path / "demo", {"a.txt": "a\n"})
    fresh = tmp_path / "fresh"
    git(root, "init", "-q", "-b", "master", str(fresh))
    temporary = tmp_path.resolve()
    monkeypatch.setattr(
        rule_module("checkouts"), "temporary", lambda path: temporary in path.parents
    )

    def commit(where: Path, action: str = "commit -m x") -> str:
        command = f"git -C {where.as_posix()} {action}"
        return _judge(root, command).of("block-direct-master")[0]

    assert commit(demo) == "allow"
    assert commit(fresh) == "allow"
    assert commit(fresh, "push") == "block"
    # С remote коммит может уйти с машины, а сам проект временным не бывает.
    git(demo, "remote", "add", "origin", "https://example.invalid/x.git")
    assert commit(demo) == "block"
    git(root, "switch", "-q", "master")
    assert commit(root) == "block"
    # Вне системного каталога временных файлов репозиторий — чья-то работа.
    git(demo, "remote", "remove", "origin")
    temporary = tmp_path.resolve() / "other"
    assert commit(demo) == "block"


def test_a_push_carries_no_signed_commit(tmp_path: Path) -> None:
    root = _project(tmp_path)
    git(root, "switch", "-q", "-c", ISSUE)
    rule, command = "block-public-attribution", "git push -u origin HEAD"

    git(root, "commit", "-q", "--allow-empty", "-m", "fix: support Claude and Codex")
    assert _judge(root, command).of(rule) == ("allow", "ok")
    signature = "Co-Authored-By: Codex <bot@example.invalid>"
    git(root, "commit", "-q", "--allow-empty", "-m", "fix: x", "-m", signature)
    assert _judge(root, command).of(rule) == ("block", "public-attribution")


def test_the_memory_of_the_ai_is_not_a_project_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    home, moved = tmp_path / "home", tmp_path / "moved"
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    memory = "projects/-repo/memory/note.md"

    def written(path: Path) -> str:
        outcome = _judge(root, Write(str(path)))
        return outcome.of("block-scratch-outside-docs-tasks")[0]

    assert written(home / ".claude" / memory) == "allow"
    assert written(home / ".claude/projects/-repo/note.md") == "block"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(moved))
    assert written(moved / memory) == "allow"
    assert written(home / ".claude" / memory) == "block"


def test_a_project_without_a_config_keeps_the_default_branch_names(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    (root / ".harness/project.json").unlink()

    for name, decision in (("task/rel-1-x", "block"), (ISSUE, "allow")):
        found = _judge(root, f"git checkout -b {name}").of("check-branch-name")
        assert found[0] == decision, name


def test_an_unreadable_project_json_opens_nothing(tmp_path: Path) -> None:
    root = _project(tmp_path)
    git(root, "switch", "-q", "-c", ISSUE)
    (root / ".harness/project.json").write_text("{broken", encoding="utf-8")

    for command, rule in (
        ("git switch -c feature/issue-2-next", "check-branch-name"),
        ("git commit -m x", "block-direct-master"),
        ("git push origin HEAD", "block-direct-master"),
    ):
        outcome = _judge(root, command)
        assert outcome.stopped and outcome.of(rule)[0] == "block", command
        assert ".harness/project.json" in outcome.answer.stderr.decode(), command
    assert not _judge(root, "ls").stopped


# --- учёт и журнал -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("runtime", "tool", "field"),
    [("claude", "Skill", "skill"), ("gemini", "activate_skill", "name")],
)
def test_skills_are_counted(
    tmp_path: Path, runtime: str, tool: str, field: str
) -> None:
    root = _project(tmp_path)
    counts = root / ".claude/.skill-usage.json"
    counts.write_text("{broken", encoding="utf-8")

    for skill in ("tdd", "qa-gate", "tdd"):
        assert not _judge(root, Call(runtime, tool, {field: skill})).stopped

    found = json.loads(counts.read_text(encoding="utf-8"))
    assert found == {"tdd": 2, "qa-gate": 1}


BRANCH = "check-branch-name"
BAD_NAME = "git switch -c secret-branch-name"


def test_the_journal_keeps_a_refusal_and_its_recovery_without_the_command(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    (root / ".harness/.sandboxes").mkdir()
    worktree = tmp_path / "worktree"
    git(root, "worktree", "add", "-q", "-b", ISSUE, str(worktree))
    assert guard.FMEA_JOURNAL == triggers.JOURNAL_REL
    assert guard.FMEA_JOURNAL_BYTES == triggers.JOURNAL_BYTES

    # Hook в worktree отчитывается в основном checkout: там его читает `harness health`.
    refused = _judge(worktree, BAD_NAME)
    for _ in range(2):
        _judge(root, "git status")

    text = (root / guard.FMEA_JOURNAL).read_text(encoding="utf-8")
    trigger, recovery = [json.loads(line) for line in text.splitlines()]
    assert {**trigger, "at": ""} == {
        "kind": "trigger",
        "source": "hook",
        "hook_id": BRANCH,
        "reason_code": "branch-name",
        "fmea": refused.verdicts[BRANCH].fmea,
        "decision": "block",
        "runtime": "claude",
        "event": "PreToolUse",
        "tool": "Bash",
        "at": "",
    }
    assert set(recovery) == {"kind", "source", "hook_id", "fmea", "runtime", "at"}
    assert (recovery["kind"], recovery["fmea"]) == ("recovery", trigger["fmea"])
    seen = (root / guard.OBSERVATIONS / f"{BRANCH}.json").read_text(encoding="utf-8")
    assert "secret-branch-name" not in text + seen
    assert json.loads(seen)["decision"] == "allow"


def test_the_journal_is_bounded_and_never_changes_the_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    journal = root / guard.FMEA_JOURNAL
    # Без каталога песочниц harness наблюдений нет.
    assert _judge(root, BAD_NAME).stopped
    assert not (root / ".harness/.sandboxes").exists()

    (root / ".harness/.sandboxes").mkdir()
    monkeypatch.setattr(guard, "FMEA_JOURNAL_BYTES", 10)
    for _ in range(3):
        assert _judge(root, BAD_NAME).stopped
    rotated = journal.with_name(f"{journal.name}.1")
    for path in (journal, rotated):
        assert len(path.read_text(encoding="utf-8").splitlines()) == 1

    journal.unlink()
    journal.mkdir()
    assert _judge(root, BAD_NAME).stopped
