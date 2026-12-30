#!/usr/bin/env python3
"""Автозапуск runtime в Claude Code: правило `runtime-autostart` (ADR 0031, раздел 5).

- Перед командой `.harness/orchestration/coordinator.py` вызов `harness-runtime ensure` подключает
  сессию (или субагента) к runtime основного checkout и поднимает `harness-runtime serve`, если тот не
  отвечает.
- В конце хода `harness-runtime release` снимает владельца: serve завершается сам, когда владельцев не
  осталось и хранилище простаивает.

Правило ничего не запрещает; сбой — предупреждение агенту и человеку. Serve запускает Rust-бинарник, а
не Python (ADR 0021). Бинарник берётся только из основного checkout проекта сессии
(`CLAUDE_PROJECT_DIR`): `cwd` события агент меняет через `cd`, поэтому путь coordinator другого
репозитория чужой бинарник не запускает. В Windows и в песочнице агента serve запускают вручную.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Dict, List, NamedTuple, Optional, Tuple

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.guard_rules import Finding
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    from guard_rules import Finding

REASON = "runtime-autostart-failed"
COORDINATOR = re.compile(
    r"""(?:^|[\s"'=(;&|])([^\s"';&|()]*\.harness/orchestration/coordinator\.py)(?=$|[\s"';&|)])"""
)
OWNER_PART = re.compile(r"[A-Za-z0-9._:-]{1,120}")
PROJECT_VARIABLE = "CLAUDE_PROJECT_DIR"
# Переменные, которые Claude Code добавляет только hook-ам: serve и его задачи получают окружение
# самого приложения. CLAUDE_PID становится `--owner-pid`.
HOOK_VARIABLES = (
    "AI_AGENT",
    "CLAUDECODE",
    "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_SESSION_ATTENDED",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_EFFORT",
    "CLAUDE_ENV_FILE",
    "CLAUDE_PID",
    "CLAUDE_PLUGIN_DATA",
    "CLAUDE_PLUGIN_ROOT",
    PROJECT_VARIABLE,
    "COLUMNS",
    "LINES",
    "TRACEPARENT",
)
GIT_TIMEOUT_SECONDS = 10
# Меньше тайм-аута hook-а; сам `ensure` ждёт готовности serve до 40 секунд.
RUNTIME_TIMEOUT_SECONDS = 50
MANUAL = (
    "запустите `harness-runtime serve --repo <repo>` вручную вне песочницы агента; "
    "агент serve не запускает"
)


class Owner(NamedTuple):
    """Кто пользуется runtime и checkout, для которого он нужен."""

    session: str
    agent: str
    checkout: Path

    def options(self, main: Path) -> List[str]:
        agent = ["--agent", self.agent] if self.agent else []
        return ["--repo", str(main), "--session", self.session, *agent]


def _runtime_build() -> ModuleType:
    """Единственная проверка свежести сборки: `.harness/health/runtime_build.py` проекта или
    `harness/health/runtime_build.py` исходников."""
    root = Path(__file__).resolve().parents[2]
    for path in (
        root / ".harness" / "health" / "runtime_build.py",
        root / "health" / "runtime_build.py",
    ):
        spec = importlib.util.spec_from_file_location("_harness_runtime_build", path)
        if path.is_file() and spec is not None and spec.loader is not None:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    raise ImportError("runtime_build.py не установлен")


def coordinator_checkout(command: str, cwd: str) -> Optional[Path]:
    """Checkout, чей coordinator вызывает команда: третий родитель `coordinator.py`."""
    found = COORDINATOR.search(command)
    return None if found is None else (Path(cwd) / found.group(1)).parents[2]


def owner(event: Event) -> Optional[Owner]:
    """Владелец runtime; None — событие к runtime не относится."""
    session, agent = event.text("session_id"), event.text("agent_id")
    if not OWNER_PART.fullmatch(session) or (agent and not OWNER_PART.fullmatch(agent)):
        return None
    if event.name == "PreToolUse":
        checkout = coordinator_checkout(event.field("command"), event.text("cwd"))
        return None if checkout is None else Owner(session, agent, checkout)
    # Конец хода главного агента снимает всю сессию, конец хода субагента — только его.
    return Owner(
        session, "" if event.name == "Stop" else agent, Path(event.text("cwd"))
    )


def _main_checkout(checkout: str) -> Optional[Path]:
    """Основной checkout репозитория; None — это не репозиторий."""
    query = ["rev-parse", "--path-format=absolute", "--git-common-dir"]
    try:
        done = subprocess.run(
            ["git", "-C", checkout, *query],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    common = done.stdout.strip()
    return Path(common).parent if done.returncode == 0 and common else None


def _harness_runtime(binary: str, *args: str) -> Tuple[Optional[int], str]:
    """Код и вывод `harness-runtime`; код None — он не запустился или не ответил."""
    environment = {
        name: value for name, value in os.environ.items() if name not in HOOK_VARIABLES
    }
    try:
        done = subprocess.run(
            [binary, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=environment,
            timeout=RUNTIME_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"{type(exc).__name__}: {exc}"
    return done.returncode, done.stdout.decode("utf-8", "replace").strip()


def _warning(reason: str) -> Finding:
    message = f"runtime-autostart: {reason}"
    return Finding(reason, REASON, context=message, notice=message)


def _answered(code: Optional[int], text: str) -> Optional[Finding]:
    """Ответ hook-а на JSON `harness-runtime ensure`."""
    try:
        parsed = json.loads(text.splitlines()[0]) if text else {}
    except ValueError:
        parsed = {}
    answer: Dict[str, object] = parsed if isinstance(parsed, dict) else {}
    status = answer.get("status")
    if code == 0 and status == "reused":
        return None
    if code == 0 and status == "started":
        return Finding(
            "",
            notice="runtime-autostart: harness-runtime serve запущен автоматически "
            f"(pid {answer.get('pid')}, журнал {answer.get('log')})",
        )
    if status == "refused":
        return _warning(
            f"harness-runtime serve отказал при старте (код {answer.get('exit_code')}): "
            f"{answer.get('error')}; REMEDY: {answer.get('remedy')}; журнал {answer.get('log')}"
        )
    if status == "timeout":
        return _warning(
            f"harness-runtime serve не ответил за {answer.get('seconds')} с; "
            f"журнал {answer.get('log')}"
        )
    detail = answer.get("error") or text or "нет вывода"
    remedy = answer.get("remedy")
    return _warning(
        f"harness-runtime ensure завершился кодом {code}: {detail}"
        + (f"; REMEDY: {remedy}" if remedy else "")
    )


def _ensure(found: Owner, main: Path, kind: str, binary: str) -> Optional[Finding]:
    build = _runtime_build()
    if kind == "missing":
        return _warning(
            f"бинарник {build.BINARY} не найден ни в рабочем пространстве, ни в PATH; {MANUAL}"
        )
    if kind == "unbuilt":
        return _warning(f"бинарник {binary} не собран: выполните `{build.BUILD}`")
    pid = os.environ.get("CLAUDE_PID", "")
    options = [
        *found.options(main),
        *(["--owner-pid", pid] if re.fullmatch(r"[0-9]+", pid) else []),
        # Устаревшая сборка подключается к работающему serve, но сама его не запускает.
        *(["--attach-only"] if kind == "stale" else []),
    ]
    code, text = _harness_runtime(binary, "ensure", *options)
    if kind == "stale" and code == 3:
        return _warning(
            f"сборка {binary} устарела и не запускается: выполните `{build.BUILD}`"
        )
    return _answered(code, text)


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: подключить сессию к runtime перед командой coordinator, отключить в конце."""
    if sys.platform in ("win32", "cygwin", "msys"):
        return None
    found = owner(event)
    if found is None:
        return None
    starts = event.name == "PreToolUse"
    if starts and os.environ.get("SANDBOX_RUNTIME") == "1":
        return _warning(
            f"hook исполняется в песочнице агента (SANDBOX_RUNTIME=1); {MANUAL}"
        )
    main = _main_checkout(str(found.checkout))
    session = os.environ.get(PROJECT_VARIABLE)
    if main is None:
        return (
            _warning(f"не найден основной checkout репозитория {found.checkout}")
            if starts
            else None
        )
    if not session or _main_checkout(session) != main:
        return (
            _warning(
                f"coordinator репозитория {main} не относится к основному checkout проекта сессии: "
                f"бинарник этого репозитория не запускается; {MANUAL}"
            )
            if starts
            else None
        )
    kind, *paths = _runtime_build().binary(main)
    binary = paths[0] if paths else ""
    if starts:
        return _ensure(found, main, kind, binary)
    if kind not in ("missing", "unbuilt"):
        _harness_runtime(binary, "release", *found.options(main))
    return None
