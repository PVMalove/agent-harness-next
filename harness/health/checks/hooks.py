"""Проверка `hooks.policy`: профиль hooks, наличие, исполняемость, проводка и дрейф hooks проекта."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from harness.json_types import JsonObject

from ..context import HealthContext
from ..hook_settings import (
    ADAPTERS,
    HOOK_CATALOG,
    HOOKS_DIR,
    HOOKS_PATH_KEY,
    HookSpec,
    RuntimeAdapter,
    critical_wiring,
    envelope_hook_ids,
    git_settings,
    installed_bindings,
    is_wired,
    matcher_covers,
    merge_hooks,
    script_envelope_id,
    script_name,
    supported_tools,
    template_digests,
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
from ..runtime_contract import OBSERVED_HOOK_RUNTIMES, RUNTIME_HOOK_DRIVER_BY_RUNTIME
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

GROUP = "hooks"
CHECK_ID = "hooks.policy"
HOOK_CAPABILITIES = ("engineering-suite", BACKEND_ORCHESTRATION_CAPABILITY)
# Git-hooks, которые запрещают коммит и push в защищённую ветку (`git_hook.py`).
GIT_GUARDS = ("pre-commit", "pre-merge-commit", "pre-push", "reference-transaction")
ENVELOPE_REL = f"{HOOKS_DIR}/hook_response.py"
ENVELOPE_SOURCE_REL = f"{HOOKS_DIR}/hook-envelope.sh"
TEST_AUTHOR_AGENT = ".claude/agents/test-author.md"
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


def unregistered_envelope_scripts(repo: Path) -> tuple[str, ...] | None:
    """Скрипты `.claude/hooks/*.sh`, чей hook_id не зарегистрирован в установленном конверте.

    Нет конверта — `()`: скрипты тогда работают без него. Конверт не разбирается — None."""
    hooks_dir = repo / HOOKS_DIR
    envelope = repo / ENVELOPE_REL
    if not envelope.is_file():
        return ()
    try:
        known = envelope_hook_ids(envelope.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        known = None
    if known is None:
        return None
    unknown: list[str] = []
    for script in sorted(hooks_dir.glob("*.sh")):
        try:
            hook_id = script_envelope_id(script.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        if hook_id is not None and hook_id not in known:
            unknown.append(script.name)
    return tuple(unknown)


def _result(
    context: HealthContext,
    fails: list[str],
    warns: list[str],
    advisory: list[str],
    notes: list[str],
    fix: Fix | None = None,
) -> CheckResult:
    """Собрать результат: fail важнее warn, warn важнее ok; части сообщения разделены `; `.

    `fix` заменяет общую подсказку `harness update`, когда находку чинит другая команда.

    `advisory` — предупреждения, которые `harness update` не исправляет (у runtime нет события):
    они дают статус warn, но не подсказку исправления. Первая заметка — профиль. Символ без
    UTF-8 формы (одиночный суррогат из project.json) попадает в сообщение как escape `\\udXXX`,
    чтобы вывод отчёта не падал."""
    status: Status = "fail" if fails else "warn" if warns or advisory else "ok"
    if fix is None and (fails or warns):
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
        message="; ".join([notes[0], *fails, *warns, *advisory, *notes[1:]])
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


def _script_problem(repo: Path, script: str) -> str | None:
    """Причина, по которой скрипт hook-а непригоден: нет файла или нет бита исполнения."""
    relative = f"{HOOKS_DIR}/{script}"
    path = repo / relative
    if not path.is_file():
        return f"{relative}: файл отсутствует"
    if os.name != "nt" and not os.access(path, os.X_OK):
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
        _script_problem(checkout, name)
        for checkout in (repo, directory.parents[1])
        for name in GIT_GUARDS
    ]
    return "; ".join(dict.fromkeys(filter(None, problems))) or None


def _agent_wiring_problem(repo: Path, spec: HookSpec) -> str | None:
    """Подключён ли hook во frontmatter установленного агента; None — подключён или агента нет."""
    agent = repo / TEST_AUTHOR_AGENT
    if not agent.is_file():
        return None
    try:
        text = agent.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return f"{TEST_AUTHOR_AGENT} не читается"
    frontmatter = text.split("---", 2)[1] if text.startswith("---") else ""
    if spec.script not in frontmatter:
        return (
            f"не подключён критический hook {spec.hook_id} (агент {TEST_AUTHOR_AGENT})"
        )
    return None


def _lacking(adapter: RuntimeAdapter) -> tuple[list[str], list[str]]:
    """(без проверки вне hook, остальные): hooks, чьих событий или payload у runtime нет."""
    unprotected: list[str] = []
    others: list[str] = []
    for spec in HOOK_CATALOG:
        if spec.wiring == "agent" or adapter.runtime not in spec.runtimes:
            continue  # hook не поставляется этому runtime: не применимо
        delivered = supported_tools(spec, adapter.support)
        missing = tuple(tool for tool in spec.tools if tool not in delivered)
        if not missing:
            continue
        detail = [] if not delivered else [", ".join(missing)]
        if spec.out_of_hook is not None:
            detail.append(f"вне hook: {spec.out_of_hook}")
        elif spec.critical:
            detail.append("нет проверки вне hook")
        text = spec.hook_id + (f" ({'; '.join(detail)})" if detail else "")
        if spec.critical and spec.out_of_hook is None:
            unprotected.append(text)
        else:
            others.append(text)
    return unprotected, others


def _runtime_parts(
    context: HealthContext,
    adapter: RuntimeAdapter,
    fails: list[str],
    warns: list[str],
    advisory: list[str],
    notes: list[str],
) -> None:
    """Проводка, нехватка событий и дрейф файла hooks одного runtime."""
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
    wired, total, missing = critical_wiring(
        document, adapter.support, runtime=adapter.runtime
    )
    notes.append(f"{adapter.runtime}: критических hooks подключено {wired}/{total}")
    for spec in HOOK_CATALOG:
        if spec.wiring == "agent":
            if adapter.runtime == "claude" and (
                problem := _agent_wiring_problem(repo, spec)
            ):
                fails.append(problem)
            continue
        tools = supported_tools(spec, adapter.support, adapter.runtime)
        if not tools or all(
            is_wired(document, spec, tool, runtime=adapter.runtime) for tool in tools
        ):
            continue
        if spec.critical:
            problem = (
                f"не подключён критический hook {spec.hook_id} ({adapter.runtime})"
            )
            if problem not in fails:
                fails.append(problem)
        elif (
            text := f"не подключён hook {spec.hook_id} ({adapter.runtime})"
        ) not in warns:
            warns.append(text)  # hook нескольких событий называется один раз

    unprotected, others = _lacking(adapter)
    lacking = [*unprotected, *others]
    if lacking:
        notes.append(
            f"{adapter.runtime}: нет события или payload: {', '.join(lacking)}"
        )
    if unprotected:
        advisory.append(
            f"ограничение адаптера {adapter.runtime}: критический hook без события "
            "и без проверки вне hook: "
            + ", ".join(item.split(" (")[0] for item in unprotected)
        )
    if context.hook_templates is None:
        return
    template = context.hook_templates.get(adapter.config)
    if template is None:
        return
    template_document = json.loads(template.decode("utf-8"))
    baseline = set(template_digests(template_document)) | set(
        recorded_managed_entries(repo, adapter.integration_id) or []
    )
    merge = merge_hooks(document, template_document, baseline)
    if merge.conflicts:
        warns.append(
            f"дрейф: конфликтов managed hooks {len(merge.conflicts)} ({adapter.runtime})"
        )
    if merge.added or merge.replaced:
        warns.append(
            "дрейф: managed hooks отличаются от шаблона: "
            f"добавить {merge.added}, заменить {merge.replaced} ({adapter.runtime})"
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


def _wired_scripts(repo: Path) -> set[str]:
    """Имена скриптов `.claude/hooks/`, подключённых в любом файле hooks runtime."""
    wired: set[str] = set()
    for adapter in ADAPTERS:
        try:
            document: object = json.loads(
                (repo / adapter.config).read_text(encoding="utf-8")
            )
        except JSON_READ_ERRORS:
            continue
        hooks = document.get("hooks") if isinstance(document, dict) else None
        for groups in hooks.values() if isinstance(hooks, dict) else []:
            for group in groups if isinstance(groups, list) else []:
                handlers = group.get("hooks") if isinstance(group, dict) else None
                for handler in handlers if isinstance(handlers, list) else []:
                    if (name := script_name(handler)) is not None:
                        wired.add(name)
    return wired


def _envelope_files_part(repo: Path, fails: list[str], warns: list[str]) -> None:
    """Файлы конверта, которых нет, хотя скрипты hooks его вызывают: такой скрипт молча отвечает
    без JSON-конверта и политики hooks. `hook_response.py` нужен каждому скрипту с hook_id,
    `hook-envelope.sh` — скриптам, которые его подключают. Подключённый скрипт даёт fail."""
    users: dict[str, list[str]] = {ENVELOPE_REL: [], ENVELOPE_SOURCE_REL: []}
    for script in sorted((repo / HOOKS_DIR).glob("*.sh")):
        try:
            source = script.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if script_envelope_id(source) is None:
            continue
        users[ENVELOPE_REL].append(script.name)
        if '/hook-envelope.sh"' in source:
            users[ENVELOPE_SOURCE_REL].append(script.name)
    wired = _wired_scripts(repo)
    for relative, scripts in users.items():
        if not scripts or (repo / relative).is_file():
            continue
        text = (
            f"{relative}: файл отсутствует, скрипты hooks ({len(scripts)}) отвечают "
            "без JSON-конверта"
        )
        (fails if wired.intersection(scripts) else warns).append(text)


def _envelope_part(
    context: HealthContext, fails: list[str], warns: list[str]
) -> Fix | None:
    """Скрипты hooks, чей hook_id не регистрирует установленный конверт; Fix — его замена."""
    repo = context.repo
    unknown = unregistered_envelope_scripts(repo)
    if unknown == ():
        return None
    if unknown is None:
        fails.append("hook_response.py: HOOKS не читается")
    else:
        wired = _wired_scripts(repo)
        for script in unknown:
            hook_id = script_envelope_id(
                (repo / HOOKS_DIR / script).read_text(encoding="utf-8")
            )
            text = f"{ENVELOPE_REL} не регистрирует hook_id {hook_id} ({script}"
            if script in wired:
                fails.append(f"{text}, подключён)")
            else:
                warns.append(f"{text})")
    return Fix(
        text=f"замените конверт шаблоном: {ENVELOPE_REL} перезапишется, прежние байты "
        "сохранятся в .harness/.sandboxes/seed-backups/<UTC-время>/, затем update подключит hooks",
        command=context.harness_command(
            "update", str(repo), "--force-seed-file", ENVELOPE_REL
        ),
    )


OBSERVED_RUNTIMES = OBSERVED_HOOK_RUNTIMES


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
        "runtime": runtime if runtime in OBSERVED_RUNTIMES else None,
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


def describe_hook(repo: Path, hook_id: str) -> JsonObject:
    """Show a single managed hook's source, configured bindings and observed verdict."""
    specs = tuple(spec for spec in HOOK_CATALOG if spec.hook_id == hook_id)
    if not specs:
        raise ValueError(f"неизвестный hook_id: {hook_id}")
    spec = specs[0]
    runtimes: JsonObject = {}
    for adapter in ADAPTERS:
        declared = {
            item.event: supported_tools(item, adapter.support, adapter.runtime)
            for item in specs
        }
        bindings: list[JsonObject] = []
        config = repo / adapter.config
        config_state = "missing"
        if spec.wiring == "agent":
            config_state = "unsupported"
            if adapter.runtime == "claude":
                config = repo / TEST_AUTHOR_AGENT
                config_state = "available" if config.is_file() else "missing"
                if config_state == "available" and not _agent_wiring_problem(
                    repo, spec
                ):
                    bindings = [
                        {"event": event, "matcher": tool, "tools": [tool]}
                        for event, tools in declared.items()
                        for tool in tools
                    ]
        elif config.is_file():
            try:
                document = json.loads(config.read_text(encoding="utf-8"))
                if not isinstance(document, dict):
                    raise ValueError("hook settings must be an object")
                configured = installed_bindings(document, spec.script)
            except JSON_READ_ERRORS:
                config_state = "invalid"
                configured = []
            else:
                config_state = "available"
            managed = set(recorded_managed_entries(repo, adapter.integration_id) or ())
            driver = RUNTIME_HOOK_DRIVER_BY_RUNTIME.get(adapter.runtime)
            for event, matcher, digest in configured:
                tools = [
                    tool
                    for canonical_event, declared_tools in declared.items()
                    for tool in declared_tools
                    if (
                        (
                            native := driver.native_event_tool(canonical_event, tool)
                            if driver is not None
                            else (canonical_event, tool)
                        )
                        and native[0] == event
                        and matcher_covers(matcher, native[1])
                    )
                ]
                if (
                    adapter.runtime == "codex"
                    and (event, "apply_patch") in (adapter.support or ())
                    and any(item.event == event and item.apply_patch for item in specs)
                    and (
                        any(tool in ("Write", "Edit") for tool in tools)
                        or matcher_covers(matcher, "apply_patch")
                    )
                ):
                    tools.append("apply_patch")
                bindings.append(
                    {
                        "event": event,
                        "matcher": matcher,
                        "tools": tools,
                        "managed": digest in managed,
                    }
                )
        runtimes[adapter.runtime] = {
            "config": config.relative_to(repo).as_posix(),
            "config_state": config_state,
            "integration": adapter.integration_id,
            "supported": {event: list(tools) for event, tools in declared.items()},
            "bindings": bindings,
        }
    profile, problem = _profile_part(repo)
    script = f"{HOOKS_DIR}/{spec.script}"
    installed = (repo / script).is_file()
    observation = last_hook_observation(repo, hook_id)
    if observation is not None:
        observation["stale"] = observation_stale(observation, installed, runtimes)
    return {
        "hook_id": hook_id,
        "source": f"harness/project/hooks/{spec.script}",
        "script": script,
        "installed": installed,
        "profile": profile,
        "profile_problem": problem,
        "runtimes": runtimes,
        "last_observation": observation,
    }


def check_policy(context: HealthContext) -> CheckResult:
    """Профиль hooks и его источник, эскалации, скрипты, проводка по runtime, нехватка событий и дрейф."""
    if context.lock is None:
        return CheckResult(
            id=CHECK_ID,
            group=GROUP,
            status="skipped",
            message=context.no_lock_message(),
        )
    if not set(context.lock.get("capabilities") or []) & set(HOOK_CAPABILITIES):
        return CheckResult(
            id=CHECK_ID,
            group=GROUP,
            status="skipped",
            message="hooks проекта не ставились (нет engineering-suite и backend-orchestration)",
        )
    fails: list[str] = []
    warns: list[str] = []
    advisory: list[str] = []
    notes: list[str] = []

    profile, problem = _profile_part(context.repo)
    if problem:
        fails.append(problem)
    notes.append(profile)

    checked: set[str] = set()
    for spec in HOOK_CATALOG:
        if spec.wiring == "agent" and not (context.repo / TEST_AUTHOR_AGENT).is_file():
            continue
        if spec.script in checked:
            continue  # один скрипт на нескольких событиях проверяется один раз
        checked.add(spec.script)
        script_problem = _script_problem(context.repo, spec.script)
        if script_problem is None:
            continue
        (fails if spec.critical else warns).append(script_problem)

    for adapter in ADAPTERS:
        _runtime_parts(context, adapter, fails, warns, advisory, notes)

    if context.hook_templates is None:
        notes.append("дрейф не проверен (нет шаблонов проекта)")
    else:
        _script_drift(context, warns)
    _policy_file(context, problem is not None, fails, warns)
    _envelope_files_part(context.repo, fails, warns)
    envelope_fix = _envelope_part(context, fails, warns)
    return _result(context, fails, warns, advisory, notes, envelope_fix)
