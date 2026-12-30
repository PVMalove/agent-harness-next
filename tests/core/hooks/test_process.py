"""Hooks настоящим процессом: команда из настроек ИИ, повреждённые файлы, зависшее правило."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from harness.adapters import worker_common
from harness.console.backend.domain.approvals import DecisionItem
from harness.console.backend.infrastructure.ledger import collect_decisions
from harness.fmea.ids import FmeaId
from harness.orchestration import runtime_permissions
from harness.orchestration.contract import ContractError
from harness.orchestration.core.constants import STATE_REL
from harness.orchestration.hook_policy import parse_hook_response
from harness.project.hooks import approvals, guard

from .support import (
    HOOKS,
    ISSUE,
    RULES,
    Action,
    Write,
    RUNTIMES,
    adapter,
    config,
    environment,
    git,
    install_hooks,
    make_project,
    payload,
    rule_module,
    stops,
    tool_call,
)

BASH = shutil.which("bash") or ""
pytestmark = pytest.mark.skipif(not BASH, reason="hooks запускает bash")
Launch = subprocess.CompletedProcess[bytes]


def _install(root: Path) -> Path:
    """Проект с hooks на ветке задачи."""
    make_project(root, {".harness/project.json": config(), "docs/note.md": "x\n"})
    install_hooks(root)
    git(root, "switch", "-q", "-c", ISSUE)
    return root


@pytest.fixture(scope="module")
def installed(environment: None, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _install(tmp_path_factory.mktemp("installed") / "project")


def _event(runtime: str, root: Path, command: str = "", name: str = "") -> bytes:
    call = tool_call(runtime, command, root) if command else None
    return payload(runtime, name or "PreToolUse", str(root), call)


def _launch(
    runtime: str,
    root: Path,
    raw: bytes,
    name: str = "PreToolUse",
    cwd: Path | None = None,
    variables: Mapping[str, str] | None = None,
    settings: str = "",
) -> Launch:
    """Команда hook-а из настроек ИИ (`settings` — из чужих): событие в stdin, каталог сессии —
    рабочий."""
    command = str(adapter(settings or runtime).handler(name)["command"])
    return subprocess.run(
        [BASH, "-c", command],
        cwd=cwd or root,
        env={**os.environ, **environment(runtime, root), **(variables or {})},
        input=raw,
        capture_output=True,
        check=False,
    )


def _stopped(runtime: str, done: Launch) -> bool:
    return stops(runtime, done.returncode, done.stdout)


def _refused_and_released(
    root: Path, variables: Mapping[str, str] | None = None
) -> None:
    """Без работающего ядра действие запрещено, а конец хода проходит — на языке каждого ИИ."""
    for runtime in RUNTIMES:
        raw = _event(runtime, root, "git status")
        before = _launch(runtime, root, raw, variables=variables)
        assert _stopped(runtime, before), (runtime, before)
        assert "[internal-error]" in before.stderr.decode("utf-8")
        end = _event(runtime, root, name="Stop")
        after = _launch(runtime, root, end, "Stop", variables=variables)
        assert after.returncode == 0 and not _stopped(runtime, after), (runtime, after)


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_the_command_of_the_settings_answers_the_ai(
    installed: Path, runtime: str
) -> None:
    raw = _event(runtime, installed, "git push --force origin HEAD:master")
    refused = _launch(runtime, installed, raw)

    assert _stopped(runtime, refused)
    # Названы все причины, а последняя строка — вердикт первой из них.
    told = refused.stderr.decode("utf-8")
    assert "[dangerous-git]" in told and "[direct-commit]" in told
    verdict = parse_hook_response(told)
    assert (verdict["hook_id"], verdict["decision"], verdict["reason_code"]) == (
        "block-dangerous-git",
        "block",
        "dangerous-git",
    )

    if runtime == "cursor":
        # Приложение запускает и hooks Claude Code; ответ ему нужен на его языке.
        assert _stopped(runtime, _launch(runtime, installed, raw, settings="claude"))

    # Чужая кодировка и подкаталог с модулями, которые названы как стандартные.
    shadow = installed / "docs"
    for name in ("ast", "json", "re"):
        (shadow / f"{name}.py").write_text("import no_such_module\n", encoding="utf-8")
    raw = _event(runtime, installed, "git log --grep=Адаптер")
    foreign = {
        "LC_ALL": "en_US.ISO-8859-1",
        "PYTHONIOENCODING": "ascii",
        "PYTHONPATH": str(shadow),
    }
    allowed = _launch(runtime, installed, raw, cwd=shadow, variables=foreign)
    assert allowed.returncode == 0 and not _stopped(runtime, allowed)
    assert b"Error" not in allowed.stderr and b"error" not in allowed.stderr
    # Скомпилированные hooks ускоряют следующий запуск; в Git они не попадают.
    assert list((installed / ".claude/hooks/__pycache__").glob("guard.*.pyc"))
    assert "__pycache__" not in git(installed, "status", "--short", "-uall")


@pytest.mark.parametrize(
    "runtime", [ai for ai in RUNTIMES if ai not in ("claude", "grok")]
)
def test_a_worktree_without_hooks_is_checked_by_the_main_checkout(
    installed: Path, tmp_path: Path, runtime: str
) -> None:
    """Worktree, созданный руками: `.claude/` проекта обычно не в git."""
    worktree = tmp_path / "worktree"
    branch = f"feature/issue-2-{runtime}"
    git(installed, "worktree", "add", "-q", "-b", branch, str(worktree))
    assert not (worktree / ".claude").exists()

    def refused(action: Action) -> bool:
        raw = payload(
            runtime,
            "PreToolUse",
            str(worktree),
            tool_call(runtime, action, worktree),
        )
        done = _launch(runtime, worktree, raw, cwd=worktree / "docs")
        return _stopped(runtime, done)

    assert refused("git reset --hard")
    assert refused(Write("../notes.md"))
    # Каталог проекта — сам worktree, а не checkout, из которого взяты hooks.
    assert not refused(Write("docs/note.md"))
    assert not refused("git commit -m x")


def test_a_managed_worktree_receives_the_hook_settings_of_every_ai() -> None:
    """`worktree create` копирует настройки по своему списку: новый ИИ должен в него попасть."""
    crate = Path(__file__).parents[3] / "native/harness-runtime/crates/ipc/src"
    source = (crate / "worktree.rs").read_text(encoding="utf-8")
    listed = re.search(
        r"const SEEDED_HOOK_SETTINGS: .*?= \[(.*?)\];", source, re.DOTALL
    )
    assert listed is not None
    # Каталог `.claude` копируется отдельным списком.
    others = {adapter(runtime).config for runtime in RUNTIMES if runtime != "claude"}
    assert set(re.findall(r'"([^"]+)"', listed[1])) == others


def test_hooks_that_are_not_there_refuse_the_action(
    environment: None, tmp_path: Path
) -> None:
    root = make_project(tmp_path / "project", {"docs/note.md": "x\n"})
    for runtime in RUNTIMES:
        if adapter(runtime).failure_policy:
            continue  # Действие запрещает сам ИИ.
        done = _launch(runtime, root, _event(runtime, root, "git status"))
        assert _stopped(runtime, done), (runtime, done)


def _cut(text: str) -> str:
    """Файл, оборванный между функциями: он остаётся правильным кодом Python."""
    return text[: text.index("\ndef ", len(text) // 2)]


DAMAGE: dict[str, tuple[str, Callable[[str], str]]] = {
    "core": ("guard.py", lambda text: "def broken(:\n"),
    "exit": ("guard.py", lambda text: "raise SystemExit(3)\n"),
    "table": ("guard_rules.py", lambda text: "raise RuntimeError('x')\n"),
    "adapter": ("adapters/{}.py", lambda text: "ADAPTER = None\n"),
    "rule": ("git_rules.py", lambda text: "raise RuntimeError('x')\n"),
    "cut-commands": ("pr_commands.py", _cut),
    "cut-parser": ("shell_parser.py", _cut),
}


@pytest.mark.parametrize("damage", DAMAGE)
def test_damaged_hooks_refuse_the_action(tmp_path: Path, damage: str) -> None:
    root = _install(tmp_path / "project")
    name, change = DAMAGE[damage]
    for file in {name.format(runtime) for runtime in RUNTIMES}:
        path = root / ".claude/hooks" / file
        path.write_text(change(path.read_text(encoding="utf-8")), encoding="utf-8")
    _refused_and_released(root)


@pytest.mark.skipif(sys.platform == "win32", reason="PATH собран из ссылок")
def test_only_a_python_outside_the_project_decides(
    installed: Path, tmp_path: Path
) -> None:
    """Python в `.venv` проекта может подменить ИИ, а старый правила не выполнит."""
    system, venv = tmp_path / "system", tmp_path / ".venv/bin"
    for folder, name, code in ((system, "python3", 3), (venv, "python3", 0)):
        folder.mkdir(parents=True)
        (folder / name).write_text(f"#!/bin/sh\nexit {code}\n", encoding="utf-8")
        (folder / name).chmod(0o755)
    (venv.parent / "pyvenv.cfg").touch()
    for name in ("bash", "git", "readlink"):
        found = shutil.which(name)
        assert found, f"hook-у нужна программа {name}"
        (system / name).symlink_to(found)
    _refused_and_released(installed, {"PATH": str(system)})

    (system / "python").symlink_to(os.path.realpath(sys.executable))
    path = {"PATH": f"{venv}{os.pathsep}{system}"}
    for runtime in RUNTIMES:
        for command, expected in (("gh pr merge 1", True), ("git status", False)):
            raw = _event(runtime, installed, command)
            done = _launch(runtime, installed, raw, variables=path)
            assert _stopped(runtime, done) == expected, (runtime, command, done)
            assert b"internal-error" not in done.stderr


def test_an_unreadable_event_is_refused(installed: Path) -> None:
    for runtime in RUNTIMES:
        for raw in (b"not json", b"[]", b"{}", b"\xff"):
            assert _stopped(runtime, _launch(runtime, installed, raw)), (runtime, raw)
            after = _launch(runtime, installed, raw, "Stop")
            assert after.returncode == 0, (runtime, raw, after)


HANG = "\nimport time\n\n\ndef check(event):\n    time.sleep(3600)\n"


def _append(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8") as file:
        file.write(text)


def _hurry(hooks: Path) -> None:
    """Сторож отвечает через секунду, а не через минуту."""
    seconds = guard.WATCHDOG_MARGIN_SECONDS + 1
    for ai in RUNTIMES:
        shorter = f"\nADAPTER.timeout_seconds = {seconds}\n"
        _append(hooks / f"adapters/{ai}.py", shorter)


def test_a_hanging_rule_is_refused_before_the_ai_gives_up(tmp_path: Path) -> None:
    """ИИ, который не дождался hook-а, выполнил бы действие."""
    root = _install(tmp_path / "project")
    hooks = root / ".claude/hooks"
    _hurry(hooks)
    _append(hooks / "git_rules.py", HANG)

    def hang(runtime: str) -> Launch:
        return _launch(runtime, root, _event(runtime, root, "git status"))

    def silence(runtime: str) -> Launch:
        """ИИ запустил hook и не прислал событие."""
        reader, writer = os.pipe()
        command = [BASH, str(hooks / "guard.sh"), runtime, "PreToolUse"]
        try:
            return subprocess.run(
                command, stdin=reader, capture_output=True, check=False
            )
        finally:
            os.close(reader)
            os.close(writer)

    with ThreadPoolExecutor() as pool:
        for runtime, done in zip(RUNTIMES, pool.map(hang, RUNTIMES)):
            assert _stopped(runtime, done), (runtime, done)
            assert "не закончилась" in done.stderr.decode("utf-8")
        for runtime, done in zip(RUNTIMES, pool.map(silence, RUNTIMES)):
            assert _stopped(runtime, done), (runtime, done)


def test_a_worker_waits_for_the_answer_from_the_console(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Человек отвечает позже, чем истекает обычный срок hook-а."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    # Тесты может запустить и ИИ.
    monkeypatch.setattr(approvals, "started_by", lambda env: "")
    root = _install(tmp_path / "project")
    _hurry(root / ".claude/hooks")
    adapters = Path(worker_common.__file__).parent
    known = [ai for ai in RUNTIMES if (adapters / f"{ai}_worker.py").exists()]
    workers = {f"dispatch-{index}": ai for index, ai in enumerate(known)}
    status: dict[str, dict[str, object]] = {}
    for dispatch in workers:
        status[dispatch] = {"dispatch_id": dispatch, "state": "working"}
        for kind in ("dispatches", "dispatch-status"):
            path = root / STATE_REL / kind / f"{dispatch}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(status[dispatch]), encoding="utf-8")

    def work(dispatch: str) -> tuple[bool, str]:
        """Остановлено ли действие worker-а и почему."""
        runtime = workers[dispatch]
        call = tool_call(runtime, "git reset --hard", root)
        # Так работает worker Claude Code: вопрос человеку в нём невозможен.
        extra = {"permission_mode": "dontAsk"}
        raw = payload(runtime, "PreToolUse", str(root), call, extra)
        if not adapter(runtime).patience_seconds:
            # Сессия ACP hooks не запускает, их спрашивает harness.
            core = root / worker_common.GUARD_RELATIVE
            said = worker_common.ask_hooks(
                core, runtime, [json.loads(raw)], root, dispatch
            )
            return said.decision != "allow", said.reason
        mine = {"HARNESS_DISPATCH_ID": dispatch}
        assert _stopped(runtime, _launch(runtime, root, raw, variables=mine))
        done = _launch(runtime, root, raw, variables=mine)
        return _stopped(runtime, done), done.stderr.decode("utf-8")

    with ThreadPoolExecutor() as pool:
        running = {name: pool.submit(work, name) for name in workers}
        items: tuple[DecisionItem, ...] = ()
        while len(items) < len(workers):
            assert not any(future.done() for future in running.values())
            time.sleep(0.1)
            items = collect_decisions(root).items
        time.sleep(1)
        for item in items:
            name = str(item.dispatch_id)
            assert "git reset --hard" in str(item.details["input_preview"])
            runtime_permissions.respond(
                root,
                {"dispatch_id": name},
                status[name],
                item.values["request_id"],
                item.values["request_sha256"],
                allow=workers[name] in ("claude", "gemini"),
            )
        for name, runtime in workers.items():
            stopped, why = running[name].result()
            assert stopped == (runtime not in ("claude", "gemini")), why
            assert not stopped or "Человек отказал" in why
    assert not collect_decisions(root).items


def test_the_watchdog_answers_for_every_rule_that_is_left() -> None:
    rules = {rule.hook_id: rule for rule in RULES}
    claude = adapter("claude")
    progress = guard.Progress()

    # Осталось некритичное правило: действие проходит с предупреждением.
    progress.waiting = [rules["require-bounded-check"], rules["count-skill-usage"]]
    event = rule_module("adapters.base").Event(
        "claude", "PreToolUse", "", "", {}, "", ""
    )
    answer, _ = guard.late(claude, event, progress)
    assert answer.code == 0 and "require-bounded-check" in answer.stderr.decode("utf-8")
    # Критичное правило не ответило, а решённое к этому моменту не потеряно.
    progress.waiting.append(rules["block-pr-merge"])
    progress.verdicts = [guard.Verdict("x", "block", "dangerous-git", "уже запрещено")]
    answer, _ = guard.late(claude, event, progress)
    assert answer.code == 2
    for text in ("уже запрещено", "block-pr-merge"):
        assert text in answer.stderr.decode("utf-8")


def test_every_hook_runs_on_python_3_9_with_the_standard_library_only() -> None:
    """`X | None` в подписи не вычисляется, а пакет harness hook видит только при проверке типов."""
    files = [path for path in HOOKS.rglob("*.py") if "__pycache__" not in path.parts]
    known = {path.stem for path in files} | set(sys.stdlib_module_names) | {"adapters"}
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"), feature_version=(3, 9))
        typing = {
            node
            for branch in ast.walk(tree)
            if isinstance(branch, ast.If)
            and "TYPE_CHECKING" in ast.unparse(branch.test)
            for statement in branch.body
            for node in ast.walk(statement)
        }
        found: set[str] = set()
        for node in ast.walk(tree):
            if node in typing:
                continue
            if isinstance(node, ast.Import):
                found |= {alias.name.partition(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                found.add(str(node.module).partition(".")[0])
        assert found <= known, path.name
        assert "__future__" in found or not tree.body[1:], path.name


def test_the_verdict_is_short_and_names_the_strictest_decision() -> None:
    warned = guard.Verdict("a", "warn", "unbounded-check", "предупреждение")
    refused = [guard.Verdict(name, "block", "x", name * 5000) for name in ("b", "c")]

    found = guard.decide([warned, *refused], "standard")

    assert found.action == "block"
    assert "предупреждение" not in found.message
    assert refused[0].message in found.message and refused[1].message in found.message
    remedy = str(guard.record(refused[0], "standard")["remedy"])
    assert len(remedy) == guard.REMEDY_LIMIT


def test_a_verdict_outside_the_contract_is_refused() -> None:
    rule = "check-branch-name"
    known = guard.Verdict(rule, "block", "branch-name", fmea=str(FmeaId.GIT_TIMEOUT))
    record = guard.record(known, "standard")

    assert parse_hook_response(f"текст\n{json.dumps(record)}\n\n") == record
    for bad in (
        {"hook_id": "unknown"},
        {"profile": "lax"},
        {"decision": "approve"},
        {"reason_code": "whatever"},
        {"fmea": "0b6f2a4e-3c1d-4e8a-9f2b-7d5c1a2b3c4d"},
        {"remedy": 1},
        {"evidence_ref": 7},
        {"extra": ""},
    ):
        with pytest.raises(ContractError):
            parse_hook_response(json.dumps({**record, **bad}))
    for text in ("", "not json", "[]"):
        with pytest.raises(ContractError):
            parse_hook_response(text)


def test_the_core_waits_less_than_the_ai_and_longer_than_the_runtime_start() -> None:
    ours = adapter("claude").timeout_seconds - guard.WATCHDOG_MARGIN_SECONDS
    # `harness-runtime ensure` сам ждёт готовности до 40 секунд.
    assert 40 < rule_module("runtime_autostart").RUNTIME_TIMEOUT_SECONDS < ours
    for ai in map(adapter, RUNTIMES):
        # Ждать человека дольше, чем ИИ ждёт hook, нельзя: действие выполнится без ответа.
        entry = ai.handler("PreToolUse")
        promised = re.findall(r" --wait (\d+)", str(entry["command"]))
        patience = max(map(int, promised), default=0)
        assert entry["timeout"] == (ai.timeout_seconds + patience) * ai.timeout_unit
