"""Одобрение: отказ hook-а, который человек снимает один раз.

Отказ с причиной из `guard_rules.APPROVABLE` оставляет запрос: отпечаток действия, его текст без
секретов и причину.
Человек отвечает на запрос командой `harness allow <код>` в своём терминале или в Console.
Разрешение действует 10 минут, один раз и только для того же действия той же сессии ИИ в том же
каталоге: код — это начало отпечатка, а сверяется отпечаток целиком. ИИ, который читает и свои
настройки, и настройки Claude Code, проверяет один вызов дважды: разрешение тратит вызов, а не
проверка.

Запросы лежат в каталоге состояния пользователя, а не проекта: песочница ИИ туда не пишет. Без
песочницы агент работает под тем же пользователем ОС, поэтому `protect-hook-policy` запрещает ему и
команду, и этот каталог, а процесс, который запустил ИИ, ответить не может.

Модулем пользуются ядро (`guard.py`), `harness allow` и Console. Только стандартная библиотека,
Python 3.9+.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from itertools import chain
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Dict,
    Iterable,
    Iterator,
    List,
    Mapping,
    NamedTuple,
    Optional,
    Sequence,
    Set,
    Tuple,
)

if TYPE_CHECKING:
    from harness.project.hooks import adapters, checkouts, powershell, secret_patterns
    from harness.project.hooks.adapters.base import (
        BLOCKING_EVENTS,
        POWERSHELL,
        SHELL,
        Event,
    )
elif __package__:
    from . import adapters, checkouts, powershell, secret_patterns
    from .adapters.base import BLOCKING_EVENTS, POWERSHELL, SHELL
else:
    import adapters
    import checkouts
    import powershell
    import secret_patterns
    from adapters.base import BLOCKING_EVENTS, POWERSHELL, SHELL

REQUEST_SECONDS = 24 * 3600
ANSWER_SECONDS = 600
# Столько вопрос, который ИИ задаёт сам, ждёт человека вместе с командой.
GRANT_SECONDS = 3600
POLL_SECONDS = 0.5
SHOWN_CHARS = 4000
# Так runtime помечает процесс worker-а, а container executor — контейнер.
DISPATCH = "HARNESS_DISPATCH_ID"
CONTAINER = "HARNESS_EXECUTOR"
# Поля, в которых ИИ описывает действие: само действие от них не меняется.
PROSE = frozenset(
    {"description", "explanation", "instruction", "run_in_background", "timeout"}
)
# Управляющие символы и смена направления письма могут показать человеку не ту команду.
INVISIBLE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]"
)


class ApprovalError(ValueError):
    """Ответить на запрос нельзя; сообщение объясняет, почему."""


class Request(NamedTuple):
    """Запрос на одно действие."""

    action: str
    runtime: str
    tool: str
    text: str
    reason: str
    cwd: str
    dispatch: str
    # Вызов инструмента, который остановлен: ИИ даёт каждому свой номер; "" — не даёт.
    call: str
    created: float
    # ИИ повторил действие после отказа.
    repeated: bool = False
    # Когда запрос появился в Console; 0 — worker о нём ещё не спрашивал.
    asked: float = 0

    @property
    def code(self) -> str:
        """Код запроса: его набирает человек."""
        text = base64.b32encode(bytes.fromhex(self.action)[:5]).decode().lower()
        return f"{text[:4]}-{text[4:]}"


def state(env: Mapping[str, str]) -> Path:
    """Каталог состояния harness у этого пользователя."""
    named = env.get("XDG_STATE_HOME") or (os.name == "nt" and env.get("LOCALAPPDATA"))
    return (Path(named) if named else Path.home() / ".local" / "state") / "harness"


def directory(env: Mapping[str, str]) -> Optional[Path]:
    """Каталог запросов; None — человек их не увидит, потому что это контейнер."""
    return None if env.get(CONTAINER) else state(env) / "approvals"


# --- запрос ---


def _fields(event: Event) -> Dict[str, object]:
    given = event.payload.get("tool_input")
    fields = dict(given) if isinstance(given, dict) else {}
    if event.profile == SHELL:
        return {"command": event.field("command")}
    return {key: value for key, value in fields.items() if key not in PROSE}


def fingerprint(event: Event, dispatch: str) -> str:
    """Отпечаток действия: кто его выполняет, что выполняется, в каком каталоге и проекте."""
    who = [event.text("session_id"), dispatch]
    where = [event.root, os.path.realpath(event.text("cwd"))]
    action = [*who, *where, event.tool, event.dialect, _fields(event)]
    text = json.dumps(action, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _masked(event: Event, text: str) -> str:
    """Текст о действии без секретов, в том числе без тех, что называет сама команда."""
    command = event.field("command") if event.profile == SHELL else ""
    if event.dialect == POWERSHELL:
        command = powershell.to_posix(command)
    return secret_patterns.hide(text, command)


def shown(event: Event) -> str:
    """Действие, каким его увидит человек."""
    text = _masked(event, event.field("command"))
    if event.profile != SHELL:
        fields = secret_patterns.masked(_fields(event))
        text = json.dumps(fields, ensure_ascii=False, default=str)
    text = INVISIBLE.sub("\N{REPLACEMENT CHARACTER}", text)
    rest = len(text) - SHOWN_CHARS
    return text if rest <= 0 else f"{text[:SHOWN_CHARS]}… и ещё {rest} символов"


def _read(path: Path) -> Dict[str, object]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def _write(path: Path, document: Mapping[str, object]) -> None:
    partial = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(document, stream, ensure_ascii=False)
    os.replace(partial, path)


def _load(path: Path) -> Optional[Request]:
    """Запрос из файла; None — его нет, он устарел или не читается."""
    try:
        found = Request(**_read(path))  # type: ignore[arg-type]
        fresh = time.time() - float(found.created) < REQUEST_SECONDS
        return found if fresh and path.stem == found.code else None
    except (TypeError, ValueError):
        return None


def _prune(folder: Path) -> None:
    for path in folder.iterdir():
        try:
            if time.time() - path.stat().st_mtime > REQUEST_SECONDS:
                path.unlink()
        except OSError:
            continue


def request(event: Event, reason: str, env: Mapping[str, str]) -> Optional[Request]:
    """Записать запрос на остановленное действие; None — человек не сможет на него ответить."""
    folder = directory(env)
    if folder is None:
        return None
    dispatch = env.get(DISPATCH, "")
    found = Request(
        fingerprint(event, dispatch),
        event.runtime,
        event.tool,
        shown(event),
        _masked(event, reason),
        event.text("cwd"),
        dispatch,
        event.text("tool_use_id"),
        time.time(),
    )
    path = folder / f"{found.code}.json"
    previous = _load(path)
    if previous is not None and previous.action == found.action:
        again = previous.repeated or not found.call or previous.call != found.call
        found = previous._replace(repeated=again, reason=found.reason, call=found.call)
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _prune(folder)
        _write(path, found._asdict())
    except OSError:
        return None
    return found


# --- ответ ---


def _answer_path(folder: Path, found: Request) -> Path:
    return folder / f"{found.code}.answer.json"


def _given(folder: Path, found: Request) -> Tuple[bool, float]:
    """Последний ответ человека на этот запрос: разрешил ли он и до какого времени это действует."""
    answer = _read(_answer_path(folder, found))
    until = answer.get("until")
    if answer.get("action") != found.action or not isinstance(until, float):
        return False, 0
    return answer.get("allow") is True, until


def _taken(source: Path, target: Path) -> bool:
    """Забрать файл под другим именем; False — его уже забрал другой процесс."""
    try:
        os.replace(source, target)
    except OSError:
        return False
    return True


def decision(found: Request, env: Mapping[str, str]) -> Optional[bool]:
    """Что решил человек; None — ещё ничего. Разрешение при этом тратит вызов `found.call`."""
    folder = directory(env)
    if folder is None:
        return None
    allowed, until = _given(folder, found)
    answered = time.time() < until
    if answered and not allowed:
        return False
    spent = folder / f"{found.code}.{_digest(found.action, found.call)}.spent"
    if not (answered and _taken(_answer_path(folder, found), spent)):
        # Разрешение мог уже потратить этот же вызов.
        if not (found.call and spent.exists()):
            return None
    (folder / f"{found.code}.json").unlink(missing_ok=True)
    return True


# --- разрешённая команда ---


def _digest(*parts: str) -> str:
    text = "\0".join(parts).encode("utf-8", "surrogatepass")
    return hashlib.sha256(text).hexdigest()[:16]


def _grants(project: Path) -> str:
    return f"granted-{_digest(str(checkouts.main(project)))}"


def _grant(event: Event, env: Mapping[str, str]) -> Optional[Path]:
    """Файл с разрешением, по которому работает команда этого ИИ."""
    folder = directory(env)
    session = [event.text(name) for name in ("session_id", "agent_id")]
    who = _digest(*session, env.get(DISPATCH, ""))
    return folder and folder / f"{_grants(Path(event.root))}-{who}.json"


def grant(event: Event, reasons: Iterable[str], env: Mapping[str, str]) -> None:
    """Команду ИИ разрешил человек, или ИИ спросит его перед запуском.

    Команда запускает и другие программы: их видят Git-hooks и обёртки `git`, `gh`, `glab`. Пока она
    работает, об этих причинах они второй раз не спрашивают."""
    path = _grant(event, env)
    if path is not None:
        document = {
            "reasons": sorted(reasons),
            "until": time.time() + GRANT_SECONDS,
            "runtime": event.runtime,
            "session": event.text("session_id"),
            "dispatch": env.get(DISPATCH, ""),
            "call": event.text("tool_use_id"),
        }
        try:
            _write(path, document)
        except OSError:
            pass  # Тогда команду остановит обёртка.


def _still_works(event: Event, path: Path) -> bool:
    """Работает ли разрешённая команда после этого события: оно пришло о другом вызове, или команда
    осталась в фоне."""
    if event.name in BLOCKING_EVENTS:
        return False
    given = event.payload.get("tool_input")
    if isinstance(given, dict) and given.get("run_in_background") is True:
        return True
    call = event.text("tool_use_id")
    return bool(call) and _read(path).get("call", "") not in ("", call)


def settle(event: Event, env: Mapping[str, str]) -> None:
    """Команда закончилась, или ИИ начинает следующую: разрешение прежней больше не действует."""
    path = _grant(event, env)
    if path is not None and not _still_works(event, path):
        try:
            path.unlink()
        except OSError:
            pass  # Обычно разрешения и не было.


def _belongs(grant: Mapping[str, object], nearest: Sequence[Mapping[str, str]]) -> bool:
    """Запущен ли процесс из сессии, которой дано разрешение; `nearest` — окружения процесса и его
    предков. Одно окружение бывает помечено двумя ИИ: Claude Code запустил `codex exec`."""

    def value(name: str) -> str:
        return next((env[name] for env in nearest if env.get(name)), "")

    runtime = str(grant.get("runtime"))
    if runtime not in adapters.names() or value(DISPATCH) != grant.get("dispatch"):
        return False
    ai, session = adapters.get(runtime), grant.get("session")
    # Не каждый ИИ сообщает командам номер сессии: тогда решают его метка и dispatch.
    known = value(ai.session_id_variable) if session else ""
    return any(map(value, ai.session_variables)) and known in ("", session)


def granted(project: Path, env: Mapping[str, str]) -> Set[str]:
    """Причины отказа, которые человек снял для команды, внутри которой работает этот процесс."""
    folder = directory(env)
    found: Set[str] = set()
    nearest: List[Mapping[str, str]] = []
    for path in folder.glob(f"{_grants(project)}-*.json") if folder else ():
        document = _read(path)
        until, reasons = document.get("until"), document.get("reasons")
        if not isinstance(until, float) or time.time() >= until:
            continue
        nearest = nearest or [env, *_ancestors()]
        if _belongs(document, nearest):
            found.update(map(str, reasons if isinstance(reasons, list) else ()))
    return found


# --- worker и Console ---


def wait(found: Request, env: Mapping[str, str], seconds: float) -> Optional[bool]:
    """Показать запрос worker-а в Console и дождаться решения; None — человек не ответил.

    Если он не ответил этому worker-у и раньше, запрос только появляется в Console: иначе каждый
    отказ останавливал бы работу на всё время ожидания."""
    folder = directory(env)
    if folder is None:
        return None
    now = time.time()
    unanswered = [item for item in waiting(env) if item.dispatch == found.dispatch]
    if found.action not in {item.action for item in unanswered}:
        shown_now = found._replace(asked=now)
        _write(folder / f"{found.code}.json", shown_now._asdict())
    if any(now - item.asked > seconds for item in unanswered):
        seconds = 0
    end = time.monotonic() + seconds
    while True:
        decided = decision(found, env)
        if decided is not None or time.monotonic() >= end:
            return decided
        time.sleep(POLL_SECONDS)


def waiting(env: Mapping[str, str]) -> List[Request]:
    """Запросы worker-ов, на которые человек ещё не ответил, начиная со старых."""
    folder = directory(env)
    if folder is None or not folder.is_dir():
        return []
    found = [item for item in map(_load, folder.glob("????-????.json")) if item]
    return sorted(
        (item for item in found if item.asked > _given(folder, item)[1]),
        key=lambda item: item.asked,
    )


def find(code: str, env: Mapping[str, str]) -> Request:
    """Запрос по коду, который набрал человек."""
    folder = directory(env)
    letters = re.sub(r"[^a-z2-7]", "", code.lower())
    path = folder / f"{letters[:4]}-{letters[4:]}.json" if folder else None
    found = _load(path) if path else None
    if found is None:
        raise ApprovalError(
            f"запроса с кодом {code} нет: проверьте код, а если прошли сутки или разрешение уже "
            "использовано, попросите ИИ повторить действие"
        )
    return found


def _ancestors() -> Iterator[Mapping[str, str]]:
    """Окружения процессов-предков, начиная с ближайшего. Их видно только в Linux.

    Переменную сессии команда может убрать из своего окружения, но не из окружения предка."""
    process = os.getppid()
    while process > 1:
        try:
            raw = Path(f"/proc/{process}/environ").read_bytes()
            stat = Path(f"/proc/{process}/stat").read_text(encoding="utf-8")
            process = int(stat.rpartition(")")[2].split()[1])
        except (OSError, ValueError, IndexError):
            return
        pairs = (item.partition("=") for item in os.fsdecode(raw).split("\0"))
        yield {name: value for name, _, value in pairs}


def started_by(env: Mapping[str, str]) -> str:
    """ИИ, из сессии которого запущен этот процесс; "" — его запустил человек."""
    return next(filter(None, map(adapters.session, chain([env], _ancestors()))), "")


def answer(found: Request, allow: bool, env: Mapping[str, str]) -> None:
    """Записать ответ человека на запрос."""
    runtime = started_by(env)
    if runtime:
        raise ApprovalError(
            f"эту команду запустил ИИ ({runtime}), а отвечает на запрос только человек: "
            "выполните её в терминале, который открыли сами"
        )
    folder = directory(env)
    if folder is None:
        raise ApprovalError("в контейнере на запрос не ответить")
    until = time.time() + ANSWER_SECONDS
    document = {"action": found.action, "allow": allow, "until": until}
    try:
        _write(_answer_path(folder, found), document)
    except OSError as exc:
        raise ApprovalError(f"ответ не записан: {exc}") from exc
