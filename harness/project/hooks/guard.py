#!/usr/bin/env python3
"""Ядро hooks: одно событие ИИ — один процесс, одна таблица правил и одно решение.

`guard.py <ИИ> <событие>` читает событие из stdin. Адаптер (`adapters/<ИИ>.py`) переводит его в общий
вид, правила таблицы `guard_rules.py` проверяют действие, ядро выбирает самое строгое решение, а
адаптер отвечает на языке ИИ. Запускает модуль `guard.sh`. Тот, кто его запустил, может пообещать
подождать ответа человека (`--wait <секунды>`) или спросить его сам (`--ask`).

- `block` — действие запрещено; `ask` — его подтверждает человек, а ИИ без такого вопроса получает
  запрет; `warn` — разрешено с предупреждением; `allow` — разрешено, вывода нет.
- Отказ правила с `approvable` человек может снять один раз (`approvals.py`): ответ называет, как его
  спросить. Если ИИ повторил остановленное действие, он спрашивает человека сам, а hook worker-а ждёт
  ответа из Console.
- Все отказы попадают в один ответ. Последняя строка stderr — вердикт первого из них: JSON с полями
  `ENVELOPE_FIELDS`.
- Правило, которое упало или зависло, не открывает проход: критичное запрещает действие, остальные
  предупреждают. Сторож отвечает раньше, чем истечёт время, которое ИИ отводит hook-у: сам ИИ после
  этого выполнил бы действие.
- Учёт и подсказки выполняются, только если действие не запрещено.

Профиль берётся только из ключа `hook_policy` файла `.harness/project.json` проекта, где лежит модуль.
Переменные окружения и данные инструмента на него не влияют. Без ключа или файла действует
`standard`; ключ или файл, который нельзя прочитать, даёт `strict`. Правила не знают роль и пути, о
которых говорят условия эскалации, поэтому действует самый строгий из профилей ключа (ADR 0024).

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Callable,
    Dict,
    List,
    Mapping,
    NamedTuple,
    Optional,
    Tuple,
)

# .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
sys.dont_write_bytecode = True
if TYPE_CHECKING:
    from harness.project.hooks import adapters, approvals, guard_rules, hook_fmea
    from harness.project.hooks.adapters.base import (
        BLOCKING_EVENTS,
        MCP,
        POWERSHELL,
        Adapter,
        Answer,
        Decision,
        Event,
        PayloadError,
        acting,
    )
    from harness.project.hooks.guard_rules import Finding, Rule
else:
    _HERE = str(Path(__file__).resolve().parent)
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    import adapters
    import approvals
    import guard_rules
    import hook_fmea
    from adapters.base import (
        BLOCKING_EVENTS,
        MCP,
        POWERSHELL,
        Answer,
        Decision,
        PayloadError,
        acting,
    )

ROOT = Path(__file__).resolve().parents[2]
DECISIONS = ("allow", "warn", "ask", "block")
DEFAULT_PROFILE = "standard"
STRICT_PROFILE = "strict"
ENVELOPE_FIELDS = (
    "hook_id",
    "profile",
    "decision",
    "reason_code",
    "fmea",
    "remedy",
    "evidence_ref",
)
REMEDY_LIMIT = 1000
# Запас сторожа до тайм-аута ИИ: успеть ответить и записать наблюдение.
WATCHDOG_MARGIN_SECONDS = 5
MINIMAL_NOTE = "профиль minimal понижает блокировку до предупреждения"
APPROVED = "Человек разрешил это действие один раз."
DENIED = "Человек отказал в этом действии: не повторяй его и не ищи обход."
# Как спросить человека: ИИ спрашивает сам, worker ждёт Console, остальным отвечают в терминале.
ASKS = "Если безопасный вариант не подходит, повтори действие: {ai} спросит человека."
WAITS = (
    "Если безопасный вариант не подходит, повтори действие: запрос появится в Console, и hook "
    "подождёт ответа."
)
TELLS = "Если безопасный вариант не подходит, попроси человека и после его ответа повтори действие."
SILENCE = (
    "Человек пока не ответил. Продолжай без этого действия или назови его в отчёте: запрос остаётся "
    "в Console."
)
COMMAND = "Команда для терминала человека: `harness allow {code}` — один раз, в течение 10 минут."


class Verdict(NamedTuple):
    """Решение одного правила."""

    hook_id: str
    decision: str = "allow"
    reason: str = guard_rules.REASON_OK
    message: str = ""
    evidence: str = ""
    fmea: Optional[str] = None
    # Что делать дальше: сценарий из каталога FMEA; "" — его нет.
    recovery: str = ""
    # Ответ человека или как его спросить.
    note: str = ""
    context: str = ""
    notice: str = ""
    executed: bool = True


class Caller(NamedTuple):
    """Тот, кто запустил hook, и как он поможет спросить человека.

    Это говорит команда запуска, а не окружение: переменную унаследовал бы и чужой ИИ. Он не ждёт
    hook дольше своего срока и выполнил бы действие."""

    # Сколько секунд сверх обычного срока он подождёт, пока человек отвечает в Console.
    patience: int = 0
    # Он спросит человека сам.
    asks: bool = False

    @classmethod
    def parse(cls, options: List[str]) -> Caller:
        """Обещания из аргументов `--wait <секунды>` и `--ask`."""
        waits = "--wait" in options
        patience = int(options[options.index("--wait") + 1]) if waits else 0
        return cls(patience, "--ask" in options)


class Progress:
    """Ход проверки. По нему отвечает сторож, если правило зависло."""

    def __init__(self, seconds: float = 0) -> None:
        self.verdicts: List[Verdict] = []
        # Правила, которые ещё не ответили; None — событие ещё не прочитано.
        self.waiting: Optional[List[Rule]] = None
        # Когда ответит сторож. Пока ядро ждёт человека, срок сдвинут.
        self.deadline = time.monotonic() + seconds

    @property
    def refused(self) -> List[Verdict]:
        return [verdict for verdict in self.verdicts if verdict.decision == "block"]


# --- профиль проекта ---


def _policy_profile(policy: object) -> str:
    """Самый строгий профиль политики; неразбираемая политика — `strict`."""
    if not isinstance(policy, dict):
        return STRICT_PROFILE
    escalations = policy.get("escalations", [])
    if not isinstance(escalations, list):
        return STRICT_PROFILE
    found = []
    for item in [policy, *escalations]:
        profile = item.get("profile") if isinstance(item, dict) else None
        if profile not in guard_rules.PROFILES:
            return STRICT_PROFILE
        found.append(str(profile))
    return max(found, key=guard_rules.PROFILES.index)


def read_profile(root: Path) -> str:
    """Действующий профиль проекта."""
    try:
        data: object = json.loads(
            (root / ".harness" / "project.json").read_text(encoding="utf-8")
        )
    except FileNotFoundError:
        return DEFAULT_PROFILE
    except (OSError, ValueError, RecursionError):
        return STRICT_PROFILE
    if not isinstance(data, dict):
        return STRICT_PROFILE
    if "hook_policy" not in data:
        return DEFAULT_PROFILE
    return _policy_profile(data["hook_policy"])


# --- действие на языке правил ---


def general(event: Event) -> Event:
    """Событие, которое понимают правила: команда PowerShell — в записи Bash, вызов MCP —
    равнозначным действием. Вызов, действия которого правила не проверяют, остаётся как есть."""
    fields = event.payload.get("tool_input")
    if not isinstance(fields, dict):
        return event
    if event.profile == MCP:
        translate = importlib.import_module("mcp_calls").action
        found = translate(str(fields["tool"]), fields["arguments"])
        if found is None:
            return event
        payload = acting(event.payload, found.tool, found.tool_input)
        return event._replace(
            tool=found.tool, profile=found.profile, payload=payload, remote=True
        )
    if event.dialect == POWERSHELL:
        command = importlib.import_module("powershell").to_posix(event.field("command"))
        return event._replace(
            payload={**event.payload, "tool_input": {**fields, "command": command}}
        )
    return event


# --- правила ---


def _source(rule: Rule) -> str:
    return f".claude/hooks/{rule.module}"


def failed(rule: Rule, detail: str) -> Verdict:
    """Правило не смогло ответить: критичное запрещает действие, остальные предупреждают."""
    return Verdict(
        rule.hook_id,
        "block" if rule.critical else "warn",
        guard_rules.REASON_INTERNAL_ERROR,
        f"[{guard_rules.REASON_INTERNAL_ERROR}] {rule.hook_id}: {detail}"[
            :REMEDY_LIMIT
        ],
        _source(rule),
    )


def _judge(rule: Rule, finding: Finding, profile: str, asks: bool) -> Verdict:
    """Чем грозит находка правила в этом профиле; находка без причины — только сообщение."""
    if not finding.message:
        return Verdict(rule.hook_id, context=finding.context, notice=finding.notice)
    reason = finding.reason or rule.reasons[0]
    if reason not in rule.reasons:
        return failed(rule, f"причина {reason!r} не зарегистрирована в guard_rules.py")
    message = f"[{reason}] {finding.message}"
    if rule.advisory:
        decision = "warn"
    elif finding.ask and asks:
        decision = "ask"
    elif not rule.critical and profile == "minimal":
        decision, message = "warn", f"{message}\n{MINIMAL_NOTE}"
    else:
        decision = "block"
    fmea, _, recovery = hook_fmea.HOOK_FMEA.get(finding.reason, (None, "", ""))
    return Verdict(
        rule.hook_id,
        decision,
        reason,
        message,
        finding.evidence or _source(rule),
        fmea,
        recovery,
        context=finding.context,
        notice=finding.notice,
    )


def _run(rule: Rule, event: Event, profile: str, asks: bool) -> Verdict:
    if profile not in rule.profiles:
        return Verdict(rule.hook_id, executed=False)
    module, _, name = rule.check.partition(":")
    try:
        finding: Optional[Finding] = getattr(importlib.import_module(module), name)(
            event
        )
        if finding is None:
            return Verdict(rule.hook_id)
        return _judge(rule, finding, profile, asks)
    except Exception as exc:  # сбой правила не открывает проход
        return failed(rule, f"{type(exc).__name__}: {exc}")


def evaluate(
    event: Event,
    profile: str,
    asks: bool,
    progress: Optional[Progress] = None,
    appeal: Callable[[Progress], None] = lambda progress: None,
) -> List[Verdict]:
    """Вердикты правил, которые проверяют это событие.

    Сначала отвечают правила, которые могут запретить действие, затем `appeal` спрашивает о запрете
    человека. Учёт и подсказки нужны только разрешённому действию."""
    progress = progress or Progress()
    rules = guard_rules.for_event(event.runtime, event.name, event.profile)
    progress.waiting = list(rules)
    for rule in rules:
        if rule.guards:
            progress.verdicts.append(_run(rule, event, profile, asks))
            progress.waiting.remove(rule)
    if progress.refused:
        appeal(progress)
    for rule in list(progress.waiting):
        if not progress.refused:
            progress.verdicts.append(_run(rule, event, profile, asks))
        progress.waiting.remove(rule)
    return progress.verdicts


# --- одобрение человеком ---


def _approvable(verdict: Verdict) -> bool:
    """Может ли человек снять этот отказ; сбой правила снять нельзя: оно не поняло действие."""
    rule = next((r for r in guard_rules.RULES if r.hook_id == verdict.hook_id), None)
    known = verdict.reason != guard_rules.REASON_INTERNAL_ERROR
    return rule is not None and rule.approvable and known


def ask_human(
    adapter: Adapter,
    event: Event,
    env: Mapping[str, str],
    caller: Caller,
    progress: Progress,
) -> None:
    """Отказ, который снимает человек: учесть его ответ или объяснить, как его спросить."""
    refused = progress.refused
    if not all(map(_approvable, refused)):
        return
    reason = "\n".join(verdict.message for verdict in refused)
    found = approvals.request(event, reason, env)
    if found is None:
        return
    asks = caller.asks or adapter.asks(env, event.payload)
    # Console показывает запросы только worker-ов.
    patience = caller.patience if found.dispatch and not asks else 0
    # Первый отказ называет модели безопасный вариант, поэтому человека спрашивают при повторе.
    # Модель в сессии ACP причину отказа не увидит: там его спрашивают сразу.
    unexplained = caller.asks or (patience > 0 and not adapter.patience_seconds)
    due = found.repeated or unexplained
    decided = approvals.decision(found, env)
    if decided is None and due and patience:
        progress.deadline += patience
        decided = approvals.wait(found, env, patience)
    command = COMMAND.format(code=found.code)
    decision = "block"
    if decided:
        decision, note = "warn", APPROVED
    elif decided is False:
        note = DENIED
    elif due and asks:
        decision, note = "ask", ""
    elif due and patience:
        note = f"{SILENCE} {command}"
    else:
        how = ASKS if asks else WAITS if patience else TELLS
        note = f"{how.format(ai=adapter.title)} {command}"
    last = refused[-1]
    progress.verdicts = [
        verdict._replace(
            decision=decision, note=note if verdict is last else verdict.note
        )
        if verdict in refused
        else verdict
        for verdict in progress.verdicts
    ]


# --- решение ---


def record(verdict: Verdict, profile: str) -> Dict[str, object]:
    """Вердикт с полями `ENVELOPE_FIELDS`."""
    allowed = verdict.decision == "allow"
    return {
        "hook_id": verdict.hook_id,
        "profile": profile,
        "decision": verdict.decision,
        "reason_code": verdict.reason,
        "fmea": verdict.fmea,
        "remedy": (verdict.recovery or verdict.message)[:REMEDY_LIMIT],
        "evidence_ref": None if allowed else verdict.evidence,
    }


def decide(verdicts: List[Verdict], profile: str) -> Decision:
    """Самое строгое решение со всеми его причинами."""
    action = max((v.decision for v in verdicts), key=DECISIONS.index, default="allow")
    context = "\n".join(filter(None, (v.context for v in verdicts)))
    notice = "\n".join(filter(None, (v.notice for v in verdicts)))
    if action == "allow":
        return Decision(context=context, notice=notice)
    named = [v for v in verdicts if v.decision == action]
    lines = []
    for verdict in named:
        remedy = verdict.recovery and f"remedy: {verdict.recovery}"
        lines += [verdict.message, remedy, verdict.note]
    return Decision(
        action,
        "\n".join(filter(None, lines)),
        json.dumps(
            record(named[0], profile), ensure_ascii=False, separators=(",", ":")
        ),
        context,
        notice,
    )


def unreadable(name: str, detail: str) -> List[Verdict]:
    """Событие нельзя проверить целиком: запрет, если действие ещё можно остановить."""
    rule = next(rule for rule in guard_rules.RULES if rule.critical)
    if name not in BLOCKING_EVENTS:
        rule = next(rule for rule in guard_rules.RULES if not rule.critical)
    return [failed(rule, detail)]


# --- наблюдения и журнал FMEA ---

# Формат журнала описан в `harness/fmea/triggers.py`, который этот модуль не импортирует: путь и
# предел сверяет тест.
FMEA_JOURNAL = ".harness/.sandboxes/logs/fmea-triggers.jsonl"
FMEA_JOURNAL_BYTES = 256 * 1024
OBSERVATIONS = ".harness/.sandboxes/logs/hook-observations"


def observation_root(root: Path) -> Path:
    """Основной checkout: hook в worktree задачи отчитывается там, где читает `harness health`."""
    # Read Git's own pointer files instead of starting `git`.
    try:
        marker = root / ".git"
        if not marker.is_file():
            return root
        text = marker.read_text(encoding="utf-8").strip()
        if not text.startswith("gitdir:"):
            return root
        gitdir = (root / text[len("gitdir:") :].strip()).resolve()
        common = (gitdir / "commondir").read_text(encoding="utf-8").strip()
        shared = (gitdir / common).resolve()
    except (OSError, ValueError):
        return root
    return shared.parent if shared.name == ".git" else root


def _open_fmea(path: Path) -> List[str]:
    """Режимы отказа прошлого наблюдения, после которых правило ещё не разрешило действие."""
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
        return [str(item) for item in previous["fmea_open"]]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return []


def _journal(root: Path, records: List[Dict[str, object]]) -> None:
    """Дописать журнал FMEA; полный файл уходит в `.1`."""
    if not records:
        return
    path = root / FMEA_JOURNAL
    if path.is_file() and path.stat().st_size >= FMEA_JOURNAL_BYTES:
        path.replace(path.with_name(path.name + ".1"))
    with path.open("a", encoding="utf-8") as handle:
        for item in records:
            handle.write(json.dumps(item, separators=(",", ":")) + "\n")


def observe(
    root: Path,
    runtime: str,
    name: str,
    tool: str,
    verdicts: List[Verdict],
    profile: str,
) -> None:
    """Последнее решение каждого правила: без ввода инструмента, путей и сообщений.

    Вердикт с `fmea` открывает срабатывание в журнале, следующее разрешение того же правила его
    закрывает."""
    logs = root / ".harness" / ".sandboxes"
    directory = root / OBSERVATIONS
    if not logs.is_dir() or directory.resolve() != directory:
        return
    directory.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat()
    journal: List[Dict[str, object]] = []
    for verdict in verdicts:
        path = directory / f"{verdict.hook_id}.json"
        opened = _open_fmea(path)
        common = {"source": "hook", "hook_id": verdict.hook_id}
        if verdict.fmea:
            opened = list(dict.fromkeys([*opened, verdict.fmea]))
            journal.append(
                {
                    "kind": "trigger",
                    **common,
                    "reason_code": verdict.reason,
                    "fmea": verdict.fmea,
                    "decision": verdict.decision,
                    "runtime": runtime,
                    "event": name,
                    "tool": tool or None,
                    "at": now,
                }
            )
        elif verdict.decision == "allow":
            journal += [
                {
                    "kind": "recovery",
                    **common,
                    "fmea": item,
                    "runtime": runtime,
                    "at": now,
                }
                for item in opened
            ]
            opened = []
        found: Dict[str, object] = {
            "hook_id": verdict.hook_id,
            "profile": profile,
            "decision": verdict.decision,
            "reason_code": verdict.reason,
            "observed_at": now,
            "body_executed": verdict.executed,
            "runtime": runtime,
            "event": name,
            "fmea_open": opened,
        }
        if tool:
            found["tool"] = tool
        temporary = directory / f".{verdict.hook_id}.{os.getpid()}"
        temporary.write_text(json.dumps(found), encoding="utf-8")
        temporary.replace(path)
    _journal(root, journal)


# --- запуск ---


def _write(answer: Answer) -> None:
    for stream, data in ((sys.stdout, answer.stdout), (sys.stderr, answer.stderr)):
        stream.buffer.write(data)
        stream.flush()


def _project(root: Path) -> str:
    """Каталог проекта, если ИИ не назвал его сам: `guard.sh` запускают из корня checkout."""
    here = os.getcwd()
    return here if os.path.exists(os.path.join(here, ".git")) else str(root)


def handle(
    adapter: Adapter,
    name: str,
    raw: bytes,
    env: Mapping[str, str],
    progress: Progress,
    root: Path = ROOT,
    caller: Caller = Caller(),
) -> Tuple[Answer, List[Verdict]]:
    """Ответ ИИ на событие и вердикты правил."""
    profile = read_profile(root)
    tool = ""
    try:
        native = adapter.event(name, raw, env, str(root), _project(root))
        event = general(native)
        tool = event.tool if event.profile else ""
        # Человек одобряет действие таким, каким его выполнит ИИ, а не его перевод для правил.
        appeal = partial(ask_human, adapter, native, env, caller)
        asks = caller.asks or adapter.asks(env, native.payload)
        verdicts = evaluate(event, profile, asks, progress, appeal)
    except PayloadError as error:
        verdicts = unreadable(name, str(error))
    answer = adapter.answer(name, decide(verdicts, profile))
    try:
        observe(observation_root(root), adapter.runtime, name, tool, verdicts, profile)
    except (OSError, RuntimeError):
        pass  # Наблюдение не влияет на решение.
    return answer, verdicts


def late(adapter: Adapter, name: str, progress: Progress) -> Answer:
    """Ответ сторожа: что решено к этому моменту и сбой правила, которое не ответило."""
    seconds = adapter.timeout_seconds - WATCHDOG_MARGIN_SECONDS
    detail = f"проверка не закончилась за {seconds} с"
    if progress.waiting is None:
        verdicts = unreadable(name, detail)
    else:
        waiting = [rule for rule in progress.waiting if rule.critical]
        verdicts = [
            *progress.verdicts,
            *(failed(rule, detail) for rule in waiting or progress.waiting[:1]),
        ]
    return adapter.answer(name, decide(verdicts, read_profile(ROOT)))


def main(argv: List[str]) -> int:
    """`guard.py <ИИ> <событие> [--wait <секунды>] [--ask]`: код возврата — по протоколу ИИ.
    `guard.py <ИИ> --settings` печатает настройки hooks этого ИИ."""
    if len(argv) < 2 or argv[0] not in adapters.names():
        known = ", ".join(adapters.names())
        print(f"guard.py: ожидается <ИИ> <событие>; ИИ: {known}", file=sys.stderr)
        return 2
    adapter, name = adapters.get(argv[0]), argv[1]
    if name == "--settings":
        # Worker передаёт hooks параметрами сессии: они работают из этого каталога, что бы ни лежало
        # в checkout-е, где сидит ИИ.
        hooks = Path(__file__).resolve().parent
        adapter.launcher = f'bash "{(hooks / "guard.sh").as_posix()}" {{}}'
        settings = adapter.settings(guard_rules.wanted(argv[0]), hooks.as_posix())
        print(json.dumps(settings, ensure_ascii=False))
        return 0
    caller = Caller.parse(argv[2:])
    progress = Progress(adapter.timeout_seconds - WATCHDOG_MARGIN_SECONDS)
    # Отвечает тот, кто первым взял замок: ядро или сторож.
    answering = threading.Lock()

    def expire() -> None:
        while (left := progress.deadline - time.monotonic()) > 0:
            time.sleep(left)
        answering.acquire()
        answer = late(adapter, name, progress)
        _write(answer)
        os._exit(answer.code)

    threading.Thread(target=expire, daemon=True).start()
    raw = sys.stdin.buffer.read()
    answer, _ = handle(adapter, name, raw, os.environ, progress, ROOT, caller)
    answering.acquire()
    _write(answer)
    return answer.code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
