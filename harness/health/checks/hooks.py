"""Проверка `hooks.policy`: профиль hooks, наличие, исполняемость, проводка и дрейф hooks проекта."""

from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from harness.json_types import JsonObject

from .. import git_hooks
from ..context import HealthContext
from ..hook_catalog import (
    HOOKS_DIR,
    HooksUnavailable,
    rule as find_rule,
    rules,
    runtimes,
    settings,
)
from ..hook_settings import (
    HOOKS_PATH_KEY,
    bindings,
    critical_wiring,
    delivered,
    entry_digest,
    git_settings,
    matcher_covers,
    merge_hooks,
    template_digests,
    undelivered,
    unwired,
)
from ..model import CheckResult, Fix, Status
from ..project_files import (
    BACKEND_ORCHESTRATION_CAPABILITY,
    HOOK_POLICY_REL,
    HOOK_PROFILES,
    INTEGRATIONS_REL,
    JSON_READ_ERRORS,
    hook_policy_problems,
)
from .test_author import (
    ISOLATED_AUTHOR_RUNTIMES as ISOLATED_AUTHOR_RUNTIMES,
    check_test_author as check_test_author,
    check_test_author_config as check_test_author_config,
    check_test_author_guard as check_test_author_guard,
    check_test_author_probe as check_test_author_probe,
    check_test_author_root as check_test_author_root,
    check_test_author_runner as check_test_author_runner,
    check_test_author_trust as check_test_author_trust,
    fix_test_author_config as fix_test_author_config,
)

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Adapter
    from harness.project.hooks.guard_rules import Rule

GROUP = "hooks"
CHECK_ID = "hooks.policy"
HOOK_CAPABILITIES = ("engineering-suite", BACKEND_ORCHESTRATION_CAPABILITY)
# Git-hooks, которые запрещают коммит и push в защищённую ветку (`git_hook.py`).
GIT_GUARDS = git_hooks.GIT_HOOKS
# Единый вход hooks и его ядро: без них не работает ни одно правило.
GUARD = ("guard.sh", "guard.py")
# Без этого файла Git-hooks останавливают каждый commit и push.
NEEDED = (*GUARD, "find_python.sh")
DEFAULT_SOURCE = "по умолчанию"
PROJECT_JSON_SOURCE = ".harness/project.json"


def recorded_managed_entries(repo: Path, identifier: str) -> list[str] | None:
    """Отпечатки managed hook-записей из .harness/integrations.json; None — поля нет или файл не читается."""
    try:
        data = json.loads((repo / INTEGRATIONS_REL).read_text(encoding="utf-8"))
    except JSON_READ_ERRORS:
        return None
    entries = data.get("integrations") if isinstance(data, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and entry.get("id") == identifier:
            recorded = entry.get("managed_entries")
            if isinstance(recorded, list) and all(
                isinstance(item, str) for item in recorded
            ):
                return recorded
    return None


def _result(
    context: HealthContext,
    fails: list[str],
    switched: list[str],
    warns: list[str],
    advisory: list[str],
    notes: list[str],
) -> CheckResult:
    """Собрать результат: fail важнее warn, warn важнее ok; части сообщения разделены `; `.

    `advisory` — предупреждения, которые `harness update` не исправляет (у runtime нет события):
    они дают статус warn, но не подсказку исправления. `switched` — настройки, которые выключают hooks:
    это fail, но и их update не меняет. Первая заметка — профиль. Символ без UTF-8 формы (одиночный
    суррогат из project.json) попадает в сообщение как escape `\\udXXX`, чтобы вывод отчёта не
    падал."""
    status: Status = (
        "fail" if fails or switched else "warn" if warns or advisory else "ok"
    )
    fix = None
    if switched:
        fix = Fix(
            text="уберите из названных файлов настройку, которая выключает hooks, и перезапустите "
            "сессию ИИ: harness update эту настройку не меняет"
        )
    if fails or warns:
        fix = Fix(
            text="верните managed hooks: harness update восстановит недостающие файлы и записи; "
            "изменённый файл после просмотра заменяет --force-seed-file <путь>, "
            "прежние байты сохраняются в .harness/.sandboxes/seed-backups/<UTC-время>/",
            command=context.harness_command("update", str(context.repo)),
        )
    return CheckResult(
        id=CHECK_ID,
        group=GROUP,
        status=status,
        message="; ".join([notes[0], *switched, *fails, *warns, *advisory, *notes[1:]])
        .encode("utf-8", "backslashreplace")
        .decode("utf-8"),
        fix=fix,
    )


def _profile_part(repo: Path) -> tuple[str, str | None]:
    """(описание профиля, причина fail). Профиль читают только из hook_policy в project.json."""
    path = repo / ".harness/project.json"
    if not path.is_file():
        return f"профиль standard ({DEFAULT_SOURCE})", None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except JSON_READ_ERRORS:
        data = None
    if not isinstance(data, dict):
        return "профиль не определён", (
            "project.json не читается или не объект: hooks применяют strict"
        )
    if "hook_policy" not in data:
        return f"профиль standard ({DEFAULT_SOURCE})", None
    policy = data["hook_policy"]
    problems = hook_policy_problems(policy)
    if problems:
        return "профиль не определён", (
            f"hook_policy некорректен ({'; '.join(problems)}): hooks применяют strict"
        )
    base = str(policy["profile"])
    escalations = policy.get("escalations", [])
    effective = max(
        [base, *(str(item["profile"]) for item in escalations)],
        key=HOOK_PROFILES.index,
    )
    source = PROJECT_JSON_SOURCE
    if effective != base:
        source += f"; базовый {base}"
    text = f"профиль {effective} ({source})"
    if escalations:
        text += "; эскалации: " + " | ".join(
            _escalation_text(item) for item in escalations
        )
    return text, None


def _escalation_text(item: JsonObject) -> str:
    """`<профиль>: roles=...; paths=...` — только заданные поля эскалации."""
    parts = [
        f"{key}={','.join(item[key])}" for key in ("roles", "paths") if key in item
    ]
    return f"{item['profile']}: {'; '.join(parts)}"


def _file_problem(repo: Path, name: str, *, executable: bool = False) -> str | None:
    """Причина, по которой файл hooks непригоден: его нет или у него нет бита исполнения."""
    relative = f"{HOOKS_DIR}/{name}"
    path = repo / relative
    if not path.is_file():
        return f"{relative}: файл отсутствует"
    if executable and os.name != "nt" and not os.access(path, os.X_OK):
        return f"{relative}: нет бита исполнения"
    return None


def _git_hooks_problem(repo: Path, document: JsonObject) -> str | None:
    """Почему Git агента не запустит hooks, запрещающие коммит и push в защищённую ветку."""
    env = document.get("env")
    settings = git_settings(env) if isinstance(env, dict) else []
    paths = [value for key, value in settings or [] if key.lower() == HOOKS_PATH_KEY]
    if not paths:
        return "Git-hooks не подключены: в env нет core.hooksPath"
    directory = Path(paths[-1])
    if not directory.is_absolute() or not (directory / "git_hook.py").is_file():
        return f"Git-hooks не подключены: core.hooksPath указывает на '{paths[-1]}'"
    # Git пропускает файл без бита исполнения, и защита веток молча отключается.
    # Настройки worktree могут вести к hooks основного checkout: проверяются оба каталога.
    problems = [
        _file_problem(checkout, name, executable=True)
        for checkout in (repo, directory.parents[1])
        for name in GIT_GUARDS
    ]
    return "; ".join(dict.fromkeys(filter(None, problems))) or None


def _repository_hooks(repo: Path, warns: list[str], notes: list[str]) -> None:
    """Git-hooks в `.git/hooks`: их получают остальные ИИ, скрипты и человек."""
    found = git_hooks.state(repo)
    if found is None:
        return
    if found.stale:
        names = ", ".join(path.name for path in found.stale)
        warns.append(f"Git-hooks в {found.folder} не установлены или устарели: {names}")
    if gap := found.gap:
        (warns if found.unanswered else notes).append(gap)


def _agent_matcher(repo: Path, rule: Rule) -> str | None:
    """Matcher, с которым frontmatter агента запускает своё правило; None — правило не подключено."""
    try:
        text = (repo / rule.agent).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    frontmatter = text.split("---", 2)[1] if text.startswith("---") else ""
    if rule.module not in frontmatter:
        return None
    found = re.search(r'matcher:\s*"?([^"\n]*)', frontmatter)
    return found.group(1).strip() if found else ""


def _files_part(context: HealthContext, fails: list[str], warns: list[str]) -> None:
    """Файлы hooks: единый вход, ядро, модули правил и, если известны шаблоны, всё остальное.

    Модули импортируют друг друга, поэтому отсутствие любого из них — fail: правило без него
    отвечает отказом. Модуль, который нужен только некритичным правилам, и остальные файлы —
    warn."""
    repo = context.repo
    absent = {
        rule.module
        for rule in rules()
        if rule.agent and not (repo / rule.agent).is_file()
    }
    entries = {"guard.sh", *(rule.module for rule in rules() if rule.agent)}
    needed = dict.fromkeys(NEEDED, True)
    for rule in rules():
        needed[rule.module] = needed.get(rule.module, False) or rule.critical
    for relative in context.hook_templates or {}:
        if relative.startswith(HOOKS_DIR + "/"):
            name = relative.removeprefix(HOOKS_DIR + "/")
            needed.setdefault(name, name.endswith(".py"))
    for name, critical in needed.items():
        if name in absent:
            continue
        # Без бита исполнения оболочка молча возьмёт из PATH саму программу, а не обёртку.
        runs = name in entries or name.startswith("wrappers/")
        if problem := _file_problem(repo, name, executable=runs):
            (fails if critical else warns).append(problem)


def _wiring_part(
    adapter: Adapter, document: JsonObject, fails: list[str], warns: list[str]
) -> None:
    """Действия, о которых настройки ИИ не сообщают `guard.sh`, и правила, которые из-за этого
    не работают."""
    lost: dict[tuple[str, tuple[str, ...]], list[Rule]] = {}
    for rule in rules():
        for name, tools in unwired(document, adapter, rule).items():
            lost.setdefault((name, tools), []).append(rule)
    for (name, tools), stopped in lost.items():
        critical = any(rule.critical for rule in stopped)
        where = f"{adapter.events[name]} ({', '.join(tools)})" if tools else name
        (fails if critical else warns).append(
            f"{adapter.config}: {where} не подключён к guard.sh, не работают "
            f"{'критические ' if critical else ''}hooks: "
            + ", ".join(rule.hook_id for rule in stopped)
        )


def _switched_off(repo: Path, adapter: Adapter) -> tuple[list[str], list[str]]:
    """Настройки проекта, которые выключают hooks этого ИИ, и файлы, где их не прочитать.

    Файл с самими hooks разбирает `_runtime_parts`."""
    switched: list[str] = []
    unread: list[str] = []
    for switch in adapter.switches:
        for path in sorted(repo.glob(switch.file)):
            relative = path.relative_to(repo).as_posix()
            read = tomllib.loads if path.suffix == ".toml" else json.loads
            try:
                text = path.read_text(encoding="utf-8")
                found: object = read(text) if text.strip() else None
            except JSON_READ_ERRORS:
                if relative != adapter.config:
                    unread.append(
                        f"{relative} не читается: неизвестно, не выключает ли он hooks"
                    )
                continue
            for key in switch.keys:
                found = found.get(key) if isinstance(found, dict) else None
            if found == switch.value:
                switched.append(
                    f"{relative}: настройка {'.'.join(switch.keys)} = {json.dumps(found)} "
                    f"выключает все hooks {adapter.title}, уберите её"
                )
    return switched, list(dict.fromkeys(unread))


def _runtime_parts(
    context: HealthContext,
    adapter: Adapter,
    fails: list[str],
    warns: list[str],
    advisory: list[str],
    notes: list[str],
) -> None:
    """Проводка, нехватка событий и дрейф файла hooks одного ИИ."""
    repo = context.repo
    path = repo / adapter.config
    if not path.is_file():
        if adapter.runtime == "claude":
            fails.append(
                f"{adapter.config} отсутствует: критические hooks не подключены"
            )
        else:
            warns.append(
                f"{adapter.config} отсутствует: критические hooks runtime {adapter.runtime} "
                "не подключены, защиту дают только проверки Rust runtime и coordinator"
            )
        return
    try:
        document: object = json.loads(path.read_text(encoding="utf-8"))
    except JSON_READ_ERRORS:
        document = None
    if not isinstance(document, dict):
        fails.append(f"{adapter.config} не читается как JSON-объект")
        return

    if adapter.runtime == "claude" and (problem := _git_hooks_problem(repo, document)):
        fails.append(f"{adapter.config}: {problem}")
    wired, total, _ = critical_wiring(document, adapter)
    notes.append(f"{adapter.runtime}: критических hooks подключено {wired}/{total}")
    _wiring_part(adapter, document, fails, warns)

    unprotected: list[str] = []
    others: list[str] = []
    for rule in rules():
        lacking = undelivered(rule, adapter)
        if not lacking:
            continue
        detail = f"{rule.hook_id} ({', '.join(lacking)}; вне hook: "
        detail += f"{rule.out_of_hook or 'нет проверки'})"
        if rule.critical and not rule.out_of_hook and not delivered(rule, adapter):
            unprotected.append(rule.hook_id)
        others.append(detail)
    if others:
        notes.append(
            f"{adapter.runtime}: нет события или действия: {', '.join(others)}"
        )
    if unprotected:
        advisory.append(
            f"ограничение адаптера {adapter.runtime}: критический hook без события "
            f"и без проверки вне hook: {', '.join(unprotected)}"
        )

    template = settings(adapter, repo)
    baseline = set(template_digests(template, adapter)) | set(
        recorded_managed_entries(repo, adapter.integration_id) or []
    )
    merge = merge_hooks(document, adapter, template, baseline)
    if merge.conflicts:
        warns.append(
            f"дрейф: конфликтов managed hooks {len(merge.conflicts)} ({adapter.runtime})"
        )
    if merge.added or merge.replaced or merge.retired:
        warns.append(
            "дрейф: managed hooks отличаются от настроек harness: добавить "
            f"{merge.added}, заменить {merge.replaced}, убрать {merge.retired} "
            f"({adapter.runtime})"
        )


def _script_drift(context: HealthContext, warns: list[str]) -> None:
    """Скрипты `.claude/hooks/` проекта, отличающиеся от шаблона."""
    for relative, expected in sorted((context.hook_templates or {}).items()):
        if not relative.startswith(HOOKS_DIR + "/"):
            continue
        path = context.repo / relative
        if path.is_file() and path.read_bytes() != expected:
            warns.append(
                f"дрейф: {relative} отличается от шаблона (после просмотра: "
                f"--force-seed-file {relative})"
            )


def _policy_file(
    context: HealthContext, policy_reported: bool, fails: list[str], warns: list[str]
) -> None:
    """Сгенерированный `.harness/hook-policy.json`: отказ резолвера, отсутствие и дрейф.

    Health только сообщает, файл пишет установка (`harness init|adopt|update`). При шаблонах hooks
    политику считает тот же резолвер, что и установка; его `PolicyError` даёт fail с текстом
    ошибки, если `_profile_part` не сообщил о hook_policy сам (`policy_reported` ложно: так
    проходит, например, путь эскалации без UTF-8 формы), и сверка тогда пропускается. Содержимое
    сверяется по разобранному JSON (CRLF после клона — не дрейф)."""
    path = context.repo / HOOK_POLICY_REL
    relative = HOOK_POLICY_REL.as_posix()
    expected: dict[str, object] | None = None
    if context.hook_templates is not None:
        from harness.errors import PolicyError
        from harness.orchestration.hook_policy import effective_policy, load_policy

        try:
            expected = effective_policy(
                load_policy(context.repo), context.hook_templates
            )
        except PolicyError as exc:
            if not policy_reported:
                fails.append(
                    f"резолвер политики отклоняет hook_policy ({exc.message}): "
                    "harness init|adopt|update и dispatch create отказывают"
                )
    if not path.is_file():
        warns.append(f"{relative} отсутствует: effective policy hooks не записана")
        return
    if expected is None:
        return
    try:
        actual: object = json.loads(path.read_text(encoding="utf-8"))
    except JSON_READ_ERRORS:
        actual = None
    if actual != expected:
        warns.append(
            f"дрейф: {relative} не совпадает с effective policy текущей конфигурации"
        )


def last_hook_observation(repo: Path, hook_id: str) -> JsonObject | None:
    """Return the latest local envelope verdict, if available."""
    path = repo / f".harness/.sandboxes/logs/hook-observations/{hook_id}.json"
    try:
        if path.resolve() != path:
            return None
        with path.open("rb") as stream:
            data = json.loads(stream.read(2048))
    except (*JSON_READ_ERRORS, RuntimeError):
        return None
    if not isinstance(data, dict) or data.get("hook_id") != hook_id:
        return None
    decision = data.get("decision")
    profile = data.get("profile")
    reason = data.get("reason_code")
    when = data.get("observed_at")
    executed = data.get("body_executed")
    event = data.get("event")
    tool = data.get("tool")
    runtime = data.get("runtime")
    if (
        decision not in ("allow", "warn", "ask", "block")
        or profile not in HOOK_PROFILES
        or not isinstance(reason, str)
        or not re.fullmatch(r"[a-z0-9-]{1,80}", reason)
        or not isinstance(when, str)
        or not re.fullmatch(r"[0-9T:.+\-]{20,40}", when)
        or not isinstance(executed, bool)
    ):
        return None
    return {
        "observed_at": when,
        "profile": profile,
        "decision": decision,
        "reason_code": reason,
        "body_executed": executed,
        "event": event
        if isinstance(event, str) and re.fullmatch(r"[A-Za-z]+", event)
        else None,
        "tool": tool
        if isinstance(tool, str) and re.fullmatch(r"[A-Za-z_]+", tool)
        else None,
        # A record written before the field existed names no runtime.
        "runtime": runtime
        if runtime in {item.runtime for item in runtimes()}
        else None,
    }


def observation_stale(
    observation: JsonObject, installed: bool, runtimes: JsonObject
) -> bool:
    """An observation of wiring that is gone: the script, or every binding of its runtime and event.

    A record without a known runtime is current while any runtime still binds the hook.
    """
    if not installed:
        return True
    runtime = observation.get("runtime")
    names = (
        [runtime]
        if isinstance(runtime, str) and runtime in runtimes
        else list(runtimes)
    )
    event = observation.get("event")
    for name in names:
        part = runtimes[name]
        bindings = part.get("bindings") if isinstance(part, dict) else None
        if isinstance(bindings, list) and any(
            isinstance(binding, dict)
            and (event is None or binding.get("event") == event)
            for binding in bindings
        ):
            return False
    return True


def _described(repo: Path, rule: Rule, adapter: Adapter) -> JsonObject:
    """Подключение одного правила у одного ИИ."""
    config = repo / adapter.config
    declared = delivered(rule, adapter)
    state = "missing"
    found: list[JsonObject] = []
    if rule.agent:
        # Правило субагента подключает его frontmatter, и только у ИИ, которым оно поставляется.
        state = "unsupported"
        if adapter.runtime in rule.runtimes:
            config = repo / rule.agent
            state = "available" if config.is_file() else "missing"
            matcher = _agent_matcher(repo, rule)
            declared = {
                name: tuple(t.name for t in adapter.tools if t.profile in profiles)
                for name, profiles in rule.on.items()
            }
            if matcher is not None:
                tools = matcher.split("|")
                found = [
                    {"event": name, "matcher": matcher, "tools": tools}
                    for name in rule.on
                ]
    elif config.is_file():
        try:
            document = json.loads(config.read_text(encoding="utf-8"))
            if not isinstance(document, dict):
                raise ValueError("hook settings must be an object")
            present = bindings(document, adapter)
        except JSON_READ_ERRORS:
            state, present = "invalid", []
        else:
            state = "available"
        managed = set(recorded_managed_entries(repo, adapter.integration_id) or ())
        for name, matcher, handler in present:
            if name not in declared:
                continue
            tools = [tool for tool in declared[name] if matcher_covers(matcher, tool)]
            if declared[name] and not tools:
                continue
            digest = entry_digest(adapter.events[name], matcher, handler)
            found.append(
                {
                    "event": name,
                    "matcher": matcher,
                    "tools": tools,
                    "managed": digest in managed,
                }
            )
    return {
        "config": config.relative_to(repo).as_posix(),
        "config_state": state,
        "integration": adapter.integration_id,
        "supported": {name: list(tools) for name, tools in declared.items()},
        "bindings": found,
    }


def describe_hook(repo: Path, hook_id: str) -> JsonObject:
    """Источник одного правила, его подключение у каждого ИИ и последнее решение."""
    rule = find_rule(hook_id)
    described: JsonObject = {
        adapter.runtime: _described(repo, rule, adapter) for adapter in runtimes()
    }
    profile, problem = _profile_part(repo)
    script = f"{HOOKS_DIR}/{rule.module}"
    installed = (repo / script).is_file()
    observation = last_hook_observation(repo, hook_id)
    if observation is not None:
        observation["stale"] = observation_stale(observation, installed, described)
    return {
        "hook_id": hook_id,
        "source": f"harness/project/hooks/{rule.module}",
        "script": script,
        "installed": installed,
        "profile": profile,
        "profile_problem": problem,
        "runtimes": described,
        "last_observation": observation,
    }


def not_installed(context: HealthContext, check_id: str) -> CheckResult | None:
    """Пропуск проверки проекта, в который hooks не ставились; None — ставились."""
    if context.lock is None:
        message = context.no_lock_message()
    elif not set(context.lock.get("capabilities") or []) & set(HOOK_CAPABILITIES):
        message = (
            "hooks проекта не ставились (нет engineering-suite и backend-orchestration)"
        )
    else:
        return None
    return CheckResult(id=check_id, group=GROUP, status="skipped", message=message)


def check_policy(context: HealthContext) -> CheckResult:
    """Профиль hooks и его источник, эскалации, файлы, проводка по ИИ, нехватка событий и дрейф."""
    if skipped := not_installed(context, CHECK_ID):
        return skipped
    fails: list[str] = []
    switched: list[str] = []
    warns: list[str] = []
    advisory: list[str] = []
    notes: list[str] = []

    profile, problem = _profile_part(context.repo)
    if problem:
        fails.append(problem)
    notes.append(profile)

    _repository_hooks(context.repo, warns, notes)
    try:
        _files_part(context, fails, warns)
        for rule in rules():
            if (
                rule.agent
                and (context.repo / rule.agent).is_file()
                and _agent_matcher(context.repo, rule) is None
            ):
                fails.append(
                    f"не подключён критический hook {rule.hook_id} (агент {rule.agent})"
                )
        for adapter in runtimes():
            _runtime_parts(context, adapter, fails, warns, advisory, notes)
            off, unread = _switched_off(context.repo, adapter)
            switched += off
            advisory += unread
    except HooksUnavailable as exc:
        fails.append(f"hooks не установлены: {exc}")

    if context.hook_templates is None:
        notes.append("дрейф не проверен (нет шаблонов проекта)")
    else:
        _script_drift(context, warns)
    _policy_file(context, problem is not None, fails, warns)
    return _result(context, fails, switched, warns, advisory, notes)
