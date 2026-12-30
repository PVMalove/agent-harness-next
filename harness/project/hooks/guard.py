#!/usr/bin/env python3
"""Ядро hooks: одно событие ИИ — один процесс, одна таблица правил и одно решение.

`guard.py <ИИ> <событие>` читает событие из stdin. Адаптер (`adapters/<ИИ>.py`) переводит его в общий
вид, правила таблицы `guard_rules.py` проверяют действие, ядро выбирает самое строгое решение, а
адаптер отвечает на языке ИИ. Если hooks из чужих настроек запустил другой ИИ, ядро узнаёт его по
самому событию и отвечает ему. Запускает модуль `guard.sh`. Тот, кто его запустил, может пообещать
подождать ответа человека (`--wait <секунды>`) или спросить его сам (`--ask`).

- `block` — действие запрещено; `ask` — его подтверждает человек, а ИИ без такого вопроса получает
  запрет; `warn` — разрешено с предупреждением; `allow` — разрешено, вывода нет.
- Отказ по причине из `APPROVABLE` человек может снять один раз (`approvals.py`): ответ называет, как
  его спросить. Если ИИ повторил остановленное действие, он спрашивает человека сам, а hook worker-а ждёт
  ответа из Console.
- Все отказы попадают в один ответ. Последняя строка stderr — вердикт первого из них: JSON с полями
  `ENVELOPE_FIELDS`.
- Правило, которое упало или зависло, не открывает проход: критичное запрещает действие, остальные
  предупреждают. Сторож отвечает раньше, чем истечёт время, которое ИИ отводит hook-у: сам ИИ после
  этого выполнил бы действие.
- Учёт и подсказки выполняются, только если действие не запрещено.
- Каждое решение попадает в журнал (`journal.py`); сбой записи на него не влияет.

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

if TYPE_CHECKING:
    from harness.project.hooks import (
        adapters,
        approvals,
        checkouts,
        guard_rules,
        hook_fmea,
        journal,
    )
    from harness.project.hooks.adapters.base import (
        BLOCKING_EVENTS,
        MCP,
        POWERSHELL,
        SHELL,
        Adapter,
        Answer,
        Decision,
        Event,
        PayloadError,
        acting,
        parse,
    )
    from harness.project.hooks.guard_rules import Finding, Rule
else:
    _HERE = str(Path(__file__).resolve().parent)
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    import adapters
    import approvals
    import checkouts
    import guard_rules
    import hook_fmea
    import journal
    from adapters.base import (
        BLOCKING_EVENTS,
        MCP,
        POWERSHELL,
        SHELL,
        Answer,
        Decision,
        Event,
        PayloadError,
        acting,
        parse,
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
# Запас сторожа до тайм-аута ИИ: успеть ответить и записать решение.
WATCHDOG_MARGIN_SECONDS = 5
JOURNAL_SECONDS = 1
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
# То же для ИИ, который обрезает причину отказа.
BRIEF = "Нужно именно это — попроси человека: `harness allow {code}`, затем повтори."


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
        # Действие, каким его назвал ИИ, и сам этот ИИ; None — событие ещё не прочитано.
        self.event: Optional[Event] = None
        self.sender: Optional[Adapter] = None
        # Код запроса на одобрение и ответ человека для журнала.
        self.code = self.human = ""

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
    """Событие, которое понимают правила: команда PowerShell — в записи Bash, вызов MCP или
    инструмент без описания — равнозначным действием. Вызов, действия которого правила не
    проверяют, остаётся как есть."""
    fields = event.payload.get("tool_input")
    if not isinstance(fields, dict):
        return event
    if event.profile == MCP:
        translate = importlib.import_module("mcp_calls").action
        found = translate(str(fields["tool"]), fields["arguments"])
        if found is None:
            return event
        payload = {
            **acting(event.payload, found.tool, found.tool_input),
            "arguments": fields["arguments"],
        }
        return event._replace(tool=found.tool, profile=found.profile, payload=payload)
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


def run(rule: Rule, event: Event, profile: str, asks: bool) -> Verdict:
    """Вердикт одного правила."""
    if profile not in rule.profiles:
        return Verdict(rule.hook_id, executed=False)
    module, _, name = rule.check.partition(":")
    try:
        finding: Optional[Finding] = getattr(importlib.import_module(module), name)(
            event
        )
        if finding is None:
            return Verdict(rule.hook_id)
        # Файл проекта понятен и без пути к самому проекту.
        inside = os.path.join(event.project, "")
        finding = finding._replace(message=finding.message.replace(inside, ""))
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
            progress.verdicts.append(run(rule, event, profile, asks))
            progress.waiting.remove(rule)
    if progress.refused:
        appeal(progress)
    for rule in list(progress.waiting):
        if not progress.refused:
            progress.verdicts.append(run(rule, event, profile, asks))
        progress.waiting.remove(rule)
    return progress.verdicts


# --- одобрение человеком ---


def ask_human(
    adapter: Adapter,
    event: Event,
    env: Mapping[str, str],
    caller: Caller,
    progress: Progress,
) -> None:
    """Отказ, который снимает человек: учесть его ответ или объяснить, как его спросить."""
    refused = progress.refused
    if any(verdict.reason not in guard_rules.APPROVABLE for verdict in refused):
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
    decision, progress.code = "block", found.code
    if decided:
        decision, note, progress.human = "warn", APPROVED, "allowed"
    elif decided is False:
        note, progress.human = DENIED, "denied"
    elif due and asks:
        decision, note, progress.human = "ask", "", "asked"
    elif due and patience:
        note = f"{SILENCE} {command}"
    elif adapter.reason_limit:
        note = BRIEF.format(code=found.code)
    else:
        how = ASKS if asks else WAITS if patience else TELLS
        note = f"{how.format(ai=adapter.title)} {command}"
    if decided or decision == "ask":
        approvals.grant(event, {verdict.reason for verdict in refused}, env)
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


def strictest(verdicts: List[Verdict]) -> str:
    """Самое строгое решение правил."""
    return max((v.decision for v in verdicts), key=DECISIONS.index, default="allow")


def explain(verdicts: List[Verdict], limit: int) -> str:
    """Причины решения и что делать дальше.

    ИИ покажет модели `limit` символов (0 — все). Длинный текст ядро сокращает по шагам: сначала
    убирает сценарии каталога FMEA, затем оставляет их вместо причин. Ответ человека или способ его
    спросить остаётся целиком."""
    note = "".join(f"\n{v.note}" for v in verdicts if v.note)
    room = limit - len(note) if limit else sys.maxsize
    causes = [v.message for v in verdicts]
    steps = [v.recovery for v in verdicts]
    told = ""
    for lines in (
        [f"{c}\nremedy: {s}" if s else c for c, s in zip(causes, steps)],
        causes,
        [f"[{v.reason}] {v.recovery}" if v.recovery else v.message for v in verdicts],
    ):
        told = "\n".join(lines)
        if len(told) <= room:
            return told + note
    return f"{told[: room - 1]}…{note}"


def decide(verdicts: List[Verdict], profile: str, limit: int = 0) -> Decision:
    """Самое строгое решение; его причины — не длиннее `limit` символов (0 — любые)."""
    action = strictest(verdicts)
    context = "\n".join(filter(None, (v.context for v in verdicts)))
    notice = "\n".join(filter(None, (v.notice for v in verdicts)))
    if action == "allow":
        return Decision(context=context, notice=notice)
    named = [v for v in verdicts if v.decision == action]
    return Decision(
        action,
        explain(named, limit),
        json.dumps(
            record(named[0], profile), ensure_ascii=False, separators=(",", ":")
        ),
        context,
        notice,
    )


def reply(ai: Adapter, event: Event, verdicts: List[Verdict], profile: str) -> Answer:
    """Ответ на языке ИИ."""
    limit = ai.reason_limit if event.name in BLOCKING_EVENTS else 0
    return ai.answer(event, decide(verdicts, profile, limit))


def unreadable(name: str, detail: str) -> List[Verdict]:
    """Событие нельзя проверить целиком: запрет, если действие ещё можно остановить."""
    rule = next(rule for rule in guard_rules.RULES if rule.critical)
    if name not in BLOCKING_EVENTS:
        rule = next(rule for rule in guard_rules.RULES if not rule.critical)
    return [failed(rule, detail)]


# --- журнал ---


def note(
    event: Event,
    verdicts: List[Verdict],
    profile: str,
    env: Mapping[str, str],
    code: str = "",
    human: str = "",
) -> None:
    """Записать решение о действии: какие правила его остановили и что ответил человек.

    Разрешённое действие журнал не описывает. Сбой записи на решение не влияет."""
    kept = ("hook_id", "decision", "reason_code", "evidence_ref")
    try:
        findings = [
            {name: value for name, value in record(v, profile).items() if name in kept}
            for v in verdicts
            if v.decision != "allow"
        ]
        source = journal.Source(
            event.runtime,
            event.name,
            event.tool if event.profile else "",
            event.text("session_id"),
            event.text("agent_id"),
            env.get(approvals.DISPATCH, ""),
            event.text("cwd") if findings else "",
            approvals.shown(event) if findings and event.tool else "",
            code,
            human,
        )
        checkout = checkouts.main(Path(event.root))
        journal.observe(checkout, source, verdicts, profile)
        journal.log(checkout, source, strictest(verdicts), findings)
    except Exception:
        return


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
    """Ответ ИИ на событие и вердикты правил; `adapter` — ИИ, которого назвала команда запуска."""
    profile = read_profile(root)
    progress.event = _unread(adapter, name, root)
    try:
        given = parse(raw)
        adapter = progress.sender = adapters.sender(given, adapter)
        progress.event = _unread(adapter, name, root)
        native = adapter.event(name, given, env, str(root), _project(root))
        progress.event = native
        if name in BLOCKING_EVENTS and native.profile == SHELL:
            approvals.settle(native, env)
        event = general(native)
        # Человек одобряет действие таким, каким его выполнит ИИ, а не его перевод для правил.
        appeal = partial(ask_human, adapter, native, env, caller)
        asks = caller.asks or adapter.asks(env, native.payload)
        verdicts = evaluate(event, profile, asks, progress, appeal)
    except PayloadError as error:
        verdicts = unreadable(name, str(error))
    answer = reply(adapter, progress.event, verdicts, profile)
    note(progress.event, verdicts, profile, env, progress.code, progress.human)
    return answer, verdicts


def _unread(adapter: Adapter, name: str, root: Path) -> Event:
    """Событие, о котором известно только имя."""
    return Event(adapter.runtime, name, "", "", {}, "", str(root))


def late(
    adapter: Adapter, event: Event, progress: Progress
) -> Tuple[Answer, List[Verdict]]:
    """Ответ сторожа: что решено к этому моменту и сбой правила, которое не ответило.

    Срок задаёт ИИ, чьи настройки запустили hook (`adapter`), а отвечает сторож тому, кто прислал
    событие."""
    seconds = adapter.timeout_seconds - WATCHDOG_MARGIN_SECONDS
    detail = f"проверка не закончилась за {seconds} с"
    if progress.waiting is None:
        verdicts = unreadable(event.name, detail)
    else:
        waiting = [rule for rule in progress.waiting if rule.critical]
        verdicts = [
            *progress.verdicts,
            *(failed(rule, detail) for rule in waiting or progress.waiting[:1]),
        ]
    ai = progress.sender or adapter
    return reply(ai, event, verdicts, read_profile(ROOT)), verdicts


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
        event = progress.event or _unread(adapter, name, ROOT)
        answer, verdicts = late(adapter, event, progress)
        _write(answer)
        # Если завис диск, запись не должна задержать ответ.
        writer = threading.Thread(
            target=note,
            args=(event, verdicts, read_profile(ROOT), os.environ),
            daemon=True,
        )
        writer.start()
        writer.join(JOURNAL_SECONDS)
        os._exit(answer.code)

    threading.Thread(target=expire, daemon=True).start()
    raw = sys.stdin.buffer.read()
    answer, _ = handle(adapter, name, raw, os.environ, progress, ROOT, caller)
    answering.acquire()
    _write(answer)
    return answer.code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
